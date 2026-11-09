// Runs the Python scheduling engine (docs/engine/*.py) in the browser
// using Pyodide, in a background thread so the page never freezes.

const PYODIDE = "https://cdn.jsdelivr.net/pyodide/v0.26.4/full/";
const VERSION = new URL(self.location.href).searchParams.get("v") || "1";
const FILES = ["settings.py", "csvio.py", "attendance.py", "grouping.py", "season.py", "export.py", "api.py"];

importScripts(PYODIDE + "pyodide.js");

let excelReady = null;

const engine = (async () => {
  const py = await loadPyodide({ indexURL: PYODIDE });
  py.FS.mkdirTree("/engine");
  for (const f of FILES) {
    const res = await fetch(`engine/${f}?v=${VERSION}`);
    if (!res.ok) throw new Error(`Couldn't load engine/${f} (${res.status})`);
    py.FS.writeFile(`/engine/${f}`, await res.text());
  }
  py.runPython("import sys; sys.path.insert(0, '/engine')");
  const api = py.pyimport("api");
  return { py, api };
})();

engine.then(
  () => postMessage({ type: "ready" }),
  (err) => postMessage({ type: "fatal", error: String(err && err.message || err) })
);

async function loadExcelSupport(py) {
  if (!excelReady) {
    excelReady = (async () => {
      await py.loadPackage("micropip");
      await py.pyimport("micropip").install("openpyxl");
    })();
  }
  return excelReady;
}

onmessage = async (event) => {
  const { id, fn, args } = event.data;
  try {
    const { py, api } = await engine;
    if (fn === "export_xlsx") {
      await loadExcelSupport(py);
      const bytes = api.export_xlsx(...args);
      const arr = bytes.toJs();
      bytes.destroy();
      postMessage({ id, ok: true, value: arr }, [arr.buffer]);
    } else {
      const out = api[fn](...args);
      postMessage({ id, ok: true, value: JSON.parse(out) });
    }
  } catch (err) {
    postMessage({ id, ok: false, error: String(err && err.message || err) });
  }
};
