// Runs RelatePack in the browser: Python (Pyodide), the project's own code, and Relate's
// WebAssembly engine. Nothing the visitor types leaves the page.
import { loadPyodide } from "https://cdn.jsdelivr.net/pyodide/v314.0.8/full/pyodide.mjs";
import startEngine, { RelateDb } from "./engine/relate.js";

const say = (stage) => postMessage({ stage });

async function start() {
  say("Loading the graph engine");
  const python = loadPyodide({ packages: ["tiktoken", "pyyaml"] });
  const files = ["engine/relatepack.zip", "engine/relate.py"].map(async (path) => {
    const response = await fetch(new URL(path, import.meta.url));
    if (!response.ok) throw new Error(`${path}: ${response.status}`);
    return response.arrayBuffer();
  });
  const graphs = fetch(new URL("graphs.json", import.meta.url)).then((r) => r.text());
  await startEngine();
  say("Loading Python");
  const py = await python;
  say("Loading RelatePack");
  const [code, shim] = await Promise.all(files);
  py.registerJsModule("relate_wasm", { open: () => new RelateDb() });
  py.unpackArchive(code, "zip");
  py.FS.writeFile("relate.py", new Uint8Array(shim));
  py.globals.set("graphs_json", await graphs);
  py.runPython(`
import json
from relatepack import explorer
graphs = json.loads(graphs_json)

def handle(text):
    m = json.loads(text)
    if m["type"] == "ask":
        out = explorer.ask(graphs[m["graph"]], m["question"], m["cut"])
    else:
        out = explorer.check(m["answer"], m["compilation"])
    return json.dumps(out)
`);
  const handle = py.globals.get("handle");
  handle(JSON.stringify({ type: "ask", graph: "small", question: "Which PR caused INC-88?", cut: [] }));
  return handle;
}

const ready = start();
ready.then(
  () => postMessage({ ready: true }),
  (error) => postMessage({ failed: String(error) }),
);

onmessage = async ({ data }) => {
  try {
    const handle = await ready;
    const started = performance.now();
    const result = JSON.parse(handle(JSON.stringify(data)));
    postMessage({ id: data.id, result, ms: performance.now() - started });
  } catch (error) {
    postMessage({ id: data.id, error: String(error.message ?? error).trim().split("\n").pop() });
  }
};
