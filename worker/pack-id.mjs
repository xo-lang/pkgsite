// The deploy ID of this Worker's inputs (builder/searchpack.py deploy_id:
// the xo release, search.bin and the Worker's own files). build.yml's
// search-worker job writes it before a deploy; live.mjs answers it in the
// x-search-pack header, and the next build skips the deploy when its own
// ID is the same (task #2458). Empty here: a Worker deployed from a
// checkout is always replaced by the next build's.
export default "";
