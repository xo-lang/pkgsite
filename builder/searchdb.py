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
Shorter queries scan the symbols for tier 4, as the trigram index cannot
answer them."""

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
  lsummary TEXT NOT NULL
);
CREATE INDEX pkg_llast ON pkg (llast);
CREATE TABLE sym (
  id INTEGER PRIMARY KEY,
  pkg INTEGER NOT NULL,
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
# search_v1.js's rank; len is the length it sorts by within a key
_TIER4_LONG = "s.id IN (SELECT rowid FROM symtri WHERE symtri MATCH ?4) AND instr(s.lname, ?1) > 0"
_TIER4_SHORT = "instr(s.lname, ?1) > 0"
_QUERY = """
WITH c (pkg, sym, ord, key, len) AS (
  SELECT id, NULL, -1, CASE WHEN last = ?2 THEN 0 ELSE 1 END, length(llast)
    FROM pkg WHERE llast = ?1
  UNION ALL
  SELECT id, NULL, -1, CASE WHEN instr(path, ?2) > 0 THEN 2 ELSE 3 END, length(lpath)
    FROM pkg WHERE llast <> ?1 AND instr(lpath, ?1) > 0
  UNION ALL
  SELECT s.pkg, s.id, s.ord,
         CASE WHEN s.name = ?2 OR (length(s.name) > length(?2)
              AND substr(s.name, length(s.name) - length(?2)) = '.' || ?2) THEN 4 ELSE 5 END,
         length(s.name)
    FROM sym s WHERE s.id IN (SELECT id FROM sym WHERE lname = ?1 UNION SELECT id FROM sym WHERE llast = ?1)
  UNION ALL
  SELECT s.pkg, s.id, s.ord, CASE WHEN instr(s.name, ?2) > 0 THEN 6 ELSE 7 END, length(s.name)
    FROM sym s WHERE s.id IN (SELECT sym FROM part WHERE lpart >= ?1 AND lpart < ?3)
     AND s.lname <> ?1 AND s.llast <> ?1
  UNION ALL
  SELECT s.pkg, s.id, s.ord, CASE WHEN instr(s.name, ?2) > 0 THEN 8 ELSE 9 END, length(s.name)
    FROM sym s WHERE @TIER4@
     AND s.lname <> ?1 AND s.llast <> ?1
     AND NOT EXISTS (SELECT 1 FROM part WHERE part.sym = s.id AND lpart >= ?1 AND lpart < ?3)
  UNION ALL
  SELECT id, NULL, -1, 11, length(lpath) FROM pkg WHERE instr(lsummary, ?1) > 0
), r AS (
  SELECT c.key, c.len, c.ord, p.id AS pid, p.path, p.module, p.version, p.summary, s.name,
         row_number() OVER (PARTITION BY p.path, coalesce(s.name, '')
                            ORDER BY c.key, c.len, p.path, p.id, c.ord) AS n
    FROM c JOIN pkg p ON p.id = c.pkg LEFT JOIN sym s ON s.id = c.sym
)
SELECT path, module, version, name, key, summary FROM r WHERE n = 1
 ORDER BY key, len, path, pid, ord LIMIT 50
"""
QUERY_LONG = _QUERY.replace("@TIER4@", _TIER4_LONG)
QUERY_SHORT = _QUERY.replace("@TIER4@", _TIER4_SHORT)
# part's index needs the part table to hold every part once per symbol:
# a symbol "a.a" has one part row "a"


def load(conn, packages):
    """Loads an index's packages (search/index.json's "packages") into a
    connection holding SCHEMA."""
    p_rows, s_rows, part_rows = [], [], []
    sid = 0
    for i, e in enumerate(packages):
        path = e["path"]
        last = path.rsplit("/", 1)[-1]
        summary = e.get("summary") or ""
        p_rows.append((i, path, path.lower(), last, last.lower(), e["module"], e["version"], summary, summary.lower()))
        for j, s in enumerate(e.get("symbols") or []):
            sid += 1
            l = s.lower()
            parts = l.split(".")
            s_rows.append((sid, i, j, s, l, parts[-1]))
            part_rows.extend((sid, x) for x in set(parts))
    conn.executemany("INSERT INTO pkg VALUES (?,?,?,?,?,?,?,?,?)", p_rows)
    conn.executemany("INSERT INTO sym VALUES (?,?,?,?,?,?)", s_rows)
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
