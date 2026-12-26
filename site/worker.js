// Runs FactCov in the browser: Python (Pyodide), the project's own code, and Relate's
// WebAssembly engine. Questions never leave the page. A repository the visitor names is read from
// GitHub's public API, by their own browser and without an account or key.
import { loadPyodide } from "./engine/python/pyodide.mjs";
import startEngine, { RelateDb } from "./engine/relate.js";

const say = (stage) => postMessage({ stage });

const HOUR = 3_600_000;

// GitHub answers 60 requests an hour for each address, so an answer is kept for an hour.
async function fromGitHub(url) {
  const kept = await self.caches?.open("github").catch(() => null);
  const old = await kept?.match(url);
  if (old && Date.now() - Number(old.headers.get("x-kept-at")) < HOUR) return old.text();
  let response;
  try {
    response = await fetch(url);
  } catch {
    throw new Error("GitHub could not be reached. Check the connection and try again.");
  }
  if (response.status === 404 || response.status === 422)
    throw new Error("GitHub has no public repository with that name. Private ones cannot be read here.");
  if (response.status === 403 || response.status === 429) {
    const reset = Number(response.headers.get("x-ratelimit-reset")) * 1000;
    const when = reset > Date.now() ? `after ${new Date(reset).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}` : "in an hour";
    throw new Error(`GitHub’s free hourly limit for your network is used up. Try again ${when}.`);
  }
  if (!response.ok) throw new Error(`GitHub answered with an error (${response.status}). Try again later.`);
  const text = await response.text();
  await kept?.put(url, new Response(text, { headers: { "x-kept-at": String(Date.now()) } })).catch(() => {});
  return text;
}

async function start() {
  say("Loading the graph engine");
  const python = loadPyodide({ packages: ["tiktoken", "pyyaml"] });
  const files = ["engine/factcov.zip", "engine/relate.py"].map(async (path) => {
    const response = await fetch(new URL(path, import.meta.url));
    if (!response.ok) throw new Error(`${path}: ${response.status}`);
    return response.arrayBuffer();
  });
  const graphs = fetch(new URL("graphs.json", import.meta.url)).then((r) => r.text());
  await startEngine();
  say("Loading Python");
  const py = await python;
  say("Loading FactCov");
  const [code, shim] = await Promise.all(files);
  py.registerJsModule("relate_wasm", { open: () => new RelateDb() });
  py.unpackArchive(code, "zip");
  py.FS.writeFile("relate.py", new Uint8Array(shim));
  py.globals.set("graphs_json", await graphs);
  py.globals.set("from_github", fromGitHub);
  py.runPython(`
import json
from factcov import explorer, github
graphs = json.loads(graphs_json)
checking = (None, None)  # the graph and cut links last checked against, and their checker

async def handle(text):
    global checking
    m = json.loads(text)
    if m["type"] in ("repo", "saved"):
        if m["type"] == "repo":
            out = await github.load(m["name"], from_github, pulls=12)  # 4 repositories an hour fit GitHub's limit
        else:
            out = json.loads(m["text"])
        graphs["github"] = out.pop("graph")
        checking = (None, None)
    elif m["type"] == "ask":
        out = explorer.ask(graphs[m["graph"]], m["question"], m["cut"])
    else:
        key = json.dumps([m["graph"], m["cut"]])
        if checking[0] != key:
            checking = (key, explorer.checker(graphs[m["graph"]], m["cut"]))
        out = checking[1].verify(m["answer"]).to_json()["sentences"]
    return json.dumps(out)
`);
  const handle = py.globals.get("handle");
  await handle(JSON.stringify({ type: "ask", graph: "small", question: "Which PR caused INC-88?", cut: [] }));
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
    if (data.type === "saved") {
      const response = await fetch(new URL("repo.json", import.meta.url));
      if (!response.ok) throw new Error("The saved repository could not be loaded.");
      data.text = await response.text();
    }
    const result = JSON.parse(await handle(JSON.stringify(data)));
    postMessage({ id: data.id, result, ms: performance.now() - started });
  } catch (error) {
    // The last line of a Python traceback, without the exception's name.
    postMessage({ id: data.id, error: String(error.message ?? error).trim().split("\n").pop().replace(/^.*Error: /, "") });
  }
};
