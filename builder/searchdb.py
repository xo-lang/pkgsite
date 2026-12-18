"""Search as SQL over SQLite (xo ADR 0832, step 1): the tables a build loads
into D1 and the one statement the search Worker runs, ranked exactly as
the home page's search script ranks the single index
(tests/testdata/search_v1.js): the same six tiers, an exact case match
first within each, then the shorter name, then the path, then the order
in the index; one row per package path and symbol; 50 rows.

Lowercasing happens here, at load time, and in the caller for the query
(Python's str.lower, as JavaScript's toLowerCase): SQLite's lower() folds
ASCII only. Strings compare as SQLite's BINARY (UTF-8 bytes), which orders
as JavaScript's < for every path without a character above U+FFFF.

The statement takes ?1 the lowercased query, ?2 the query as typed, ?3
the end of ?1's prefix range (?1 followed by U+10FFFF) and, for a query
of 3 characters or more, ?4 an FTS5 phrase of ?1 for the trigram index.
Shorter queries walk the symbols for tiers 3 and 4, as the trigram index
cannot answer them.

Every symbol tier reads its exact case matches and the others apart, each
in rank order and only its first 50: the symbols are numbered in rank order
(length, then path, then index order, then list order), and a symbol that
repeats a path's earlier symbol of the same name is not loaded, as rank
would show only the first. So a query reads its 50 rows' neighbourhood, not
every symbol it matches: a 1 character query walks the symbols until each
tier has 50, a longer one reads tier 3's prefix range and tier 4's trigram
postings in rowid order."""

SCHEMA = """
CREATE TABLE pkg (
  id INTEGER PRIMARY KEY,   -- the package's place in the index
  path TEXT NOT NULL,
  lpath TEXT NOT NULL,      -- path, lowercased
  last TEXT NOT NULL,       -- the path's last element
  llast TEXT NOT NULL,      -- last, lowercased
  module TEXT NOT NULL,
  version TEXT NOT NULL,
  summary TEXT NOT NULL,
  lsummary TEXT NOT NULL,
  llen INTEGER NOT NULL,    -- llast's length in UTF-16 units, as JavaScript counts
  plen INTEGER NOT NULL,    -- lpath's length, the same way
  pord INTEGER NOT NULL     -- the package's place in path order (then index order)
);
CREATE INDEX pkg_llast ON pkg (llast);
CREATE TABLE sym (
  id INTEGER PRIMARY KEY,   -- the symbol's place in rank order: len, pord, ord
  pkg INTEGER NOT NULL,
  len INTEGER NOT NULL,     -- name's length in UTF-16 units
  pord INTEGER NOT NULL,    -- its package's pord
  ord INTEGER NOT NULL,     -- the symbol's place in its package's list
  name TEXT NOT NULL,
  lname TEXT NOT NULL,      -- name, lowercased
  llast TEXT NOT NULL       -- name's last dotted part, lowercased
);
CREATE INDEX sym_lname ON sym (lname);
CREATE INDEX sym_llast ON sym (llast);
CREATE TABLE part (
  sym INTEGER NOT NULL,
  lpart TEXT NOT NULL       -- one dotted part of the symbol, lowercased
);
CREATE INDEX part_lpart ON part (lpart, sym);
CREATE INDEX part_sym ON part (sym, lpart);
CREATE VIRTUAL TABLE symtri USING fts5 (lname, content='sym', content_rowid='id', tokenize='trigram');
"""

# tier*2 + (0 for an exact case match, else 1) is the row's key, as in
# search_v1.js's rank; each symbol arm keeps its first 50 in rank order
_PKG = """
  SELECT id, NULL, -1, CASE WHEN last = ?2 THEN 0 ELSE 1 END, llen, pord FROM pkg WHERE llast = ?1
  UNION ALL
  SELECT id, NULL, -1, CASE WHEN instr(path, ?2) > 0 THEN 2 ELSE 3 END, plen, pord
    FROM pkg WHERE llast <> ?1 AND instr(lpath, ?1) > 0
  UNION ALL
  SELECT id, NULL, -1, 11, plen, pord FROM pkg WHERE instr(lsummary, ?1) > 0"""
_T2 = """(s.name = ?2 OR (length(s.name) > length(?2) AND substr(s.name, length(s.name) - length(?2)) = '.' || ?2))"""
_PREFIX = "EXISTS (SELECT 1 FROM part WHERE part.sym = s.id AND lpart >= ?1 AND lpart < ?3)"
_ARMS = {
    # tier 2: a whole name or its last part, few rows: read them all
    "t2": ("s.id IN (SELECT id FROM sym WHERE lname = ?1 UNION SELECT id FROM sym WHERE llast = ?1)", _T2, 4),
    # tier 3: a part starts with the query
    "t3walk": ("s.lname <> ?1 AND s.llast <> ?1 AND " + _PREFIX, "instr(s.name, ?2) > 0", 6),
    "t3range": ("s.id IN (SELECT sym FROM part WHERE lpart >= ?1 AND lpart < ?3) AND s.lname <> ?1 AND s.llast <> ?1",
                "instr(s.name, ?2) > 0", 6),
    # tier 4: the name holds the query and no part starts with it
    "t4walk": ("instr(s.lname, ?1) > 0 AND s.lname <> ?1 AND s.llast <> ?1 AND NOT " + _PREFIX, "instr(s.name, ?2) > 0", 8),
    "t4tri": ("s.id IN (SELECT rowid FROM symtri WHERE symtri MATCH ?4) AND instr(s.lname, ?1) > 0"
              " AND s.lname <> ?1 AND s.llast <> ?1 AND NOT " + _PREFIX, "instr(s.name, ?2) > 0", 8),
}


def _arm(name):
    where, exact, key = _ARMS[name]
    out = []
    for e, k in ((exact, key), ("NOT " + exact, key + 1)):
        out.append("""
  SELECT * FROM (SELECT s.pkg, s.id, s.ord, %d, s.len, s.pord FROM sym s
    WHERE %s AND %s ORDER BY s.id LIMIT 50)""" % (k, where, e))
    return "\n  UNION ALL".join(out)


def _query(arms):
    return """
WITH c (pkg, sym, ord, key, len, pord) AS (""" + _PKG + "".join("\n  UNION ALL" + _arm(a) for a in arms) + """
), r AS (
  SELECT c.key, c.len, c.pord, c.ord, p.path, p.module, p.version, p.summary, s.name,
         row_number() OVER (PARTITION BY p.path, coalesce(s.name, '')
                            ORDER BY c.key, c.len, c.pord, c.ord) AS n
    FROM c JOIN pkg p ON p.id = c.pkg LEFT JOIN sym s ON s.id = c.sym
)
SELECT path, module, version, name, key, summary FROM r WHERE n = 1
 ORDER BY key, len, pord, ord LIMIT 50
"""


QUERY_LONG = _query(["t2", "t3range", "t4tri"])
QUERY_SHORT = _query(["t2", "t3walk", "t4walk"])


def _u16(s):
    return len(s.encode("utf-16-le")) // 2


def load(conn, packages):
    """Loads an index's packages (search/index.json's "packages") into a
    connection holding SCHEMA."""
    paths = [e["path"] for e in packages]
    order = sorted(range(len(packages)), key=lambda i: (paths[i].encode("utf-16-be"), i))
    pord = {i: k for k, i in enumerate(order)}
    p_rows, syms, part_rows = [], [], []
    seen = set()
    for i in order:  # path order, so a repeated name keeps its first place
        e = packages[i]
        path = paths[i]
        last = path.rsplit("/", 1)[-1]
        summary = e.get("summary") or ""
        p_rows.append((i, path, path.lower(), last, last.lower(), e["module"], e["version"], summary, summary.lower(),
                       _u16(last.lower()), _u16(path.lower()), pord[i]))
        for j, s in enumerate(e.get("symbols") or []):
            if (path, s) in seen:
                continue
            seen.add((path, s))
            syms.append((_u16(s), pord[i], j, i, s))
    syms.sort()
    s_rows = []
    for sid, (n, po, j, i, s) in enumerate(syms, 1):
        l = s.lower()
        parts = l.split(".")
        s_rows.append((sid, i, n, po, j, s, l, parts[-1]))
        part_rows.extend((sid, x) for x in set(parts))
    conn.executemany("INSERT INTO pkg VALUES (?,?,?,?,?,?,?,?,?,?,?,?)", p_rows)
    conn.executemany("INSERT INTO sym VALUES (?,?,?,?,?,?,?,?)", s_rows)
    conn.executemany("INSERT INTO part VALUES (?,?)", part_rows)
    conn.execute("INSERT INTO symtri (symtri) VALUES ('rebuild')")


def statement(q):
    """The statement and parameters for a query as typed in the box, or
    None for an empty one."""
    t0 = q.strip()
    if not t0:
        return None
    t = t0.lower()
    if len(t) >= 3:
        return QUERY_LONG, (t, t0, t + "\U0010ffff", '"' + t.replace('"', '""') + '"')
    return QUERY_SHORT, (t, t0, t + "\U0010ffff")


def search(conn, q):
    """The rows for a query: (path, module, version, symbol or None, key,
    summary), at most 50."""
    st = statement(q)
    if st is None:
        return []
    return [tuple(r) for r in conn.execute(*st)]
