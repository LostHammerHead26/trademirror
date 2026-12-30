/* Runs the Python calculations in the background, inside this browser.
   Your data lives in the browser's own storage (IndexedDB) and is never sent anywhere. */
const ENGINE = "https://cdn.jsdelivr.net/pyodide/v314.0.8/full/";
// The page asks for this file as worker.js?v=11, and the files below carry the same number, so a browser never
// mixes saved copies from two versions. Raise it in index.html and app.js with each update.
const MODULES = ["strategies", "journal", "audit", "insights", "combos", "commitments", "risk", "simulator", "uploads", "tagging", "playbook", "similar", "habits", "review", "monthly", "replay", "pictures", "home", "web"];

const READS = ["/api/report", "/api/simulate", "/api/check", "/api/similar", "/api/file-kind", "/api/backup", "/api/picture"];   // these change nothing, so there is nothing to save

let py, handle;

// Copy between the browser's storage and the folder Python sees. true = load, false = save.
const sync = load => new Promise((ok, fail) => py.FS.syncfs(load, e => e ? fail(e) : ok()));

async function start() {
  const { loadPyodide } = await import(ENGINE + "pyodide.mjs");
  py = await loadPyodide({ indexURL: ENGINE });
  const get = async (f, tries = 4) => {
    let r;
    try { r = await fetch(f); }
    catch (e) {   // a dropped connection: wait a moment and ask again, so one lost file doesn't stop the app
      if (tries < 2) throw e;
      await new Promise(ok => setTimeout(ok, 300 * (5 - tries)));
      return get(f, tries - 1);
    }
    if (!r.ok) throw new Error(`${f}: ${r.status}`);
    return new Uint8Array(await r.arrayBuffer());
  };
  const files = [...MODULES.map(m => m + ".py"), ...["tradebook.csv", "notes.json", "tags.json"].map(f => "sample/sample_" + f)];
  const data = await Promise.all(files.map(f => get("py/" + f + self.location.search)));
  py.FS.mkdirTree("/app/sample");
  py.FS.mkdirTree("/app/data");
  files.forEach((f, i) => py.FS.writeFile("/app/" + f, data[i]));
  py.FS.mount(py.FS.filesystems.IDBFS, {}, "/app/data");
  py.runPython("import sys; sys.path.insert(0, '/app')");
  handle = py.pyimport("web").handle;
  // Everything is loaded: from here on this worker has no way to contact any server.
  for (const k of ["fetch", "XMLHttpRequest", "WebSocket", "EventSource", "WebTransport"]) {
    try { Object.defineProperty(self, k, { value: undefined, writable: false, configurable: false }); } catch (e) {}
  }
}

const ready = start();
ready.then(() => postMessage({ ready: true }), e => { console.error(e); postMessage({ failed: true }); });

// One request at a time, even with the site open in two tabs, so saves can't overwrite each other.
onmessage = ({ data: { id, path, body, name } }) => {
  const run = async () => {
    await sync(true);
    const args = py.toPy(new Uint8Array(body || 0)), res = handle(path, args, name || "");
    const [ok, text] = res.toJs();
    res.destroy(); args.destroy();
    if (!READS.includes(path)) {
      try { await sync(false); }
      catch (e) {
        console.error(e);
        return [false, JSON.stringify({ error: "Your browser couldn't save that. It may be out of space, or in private mode. Nothing was changed." })];
      }
    }
    return [ok, text];
  };
  ready.then(() => navigator.locks.request("trademirror-data", run))
    .then(([ok, text]) => postMessage({ id, ok, text }))
    .catch(e => {
      console.error(e);
      postMessage({ id, ok: false, text: JSON.stringify({ error: "Something went wrong inside the app. Reload the page and try again. Your saved data hasn't been touched." }) });
    });
};
