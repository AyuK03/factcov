const $ = (id) => document.getElementById(id);
const el = (tag, props = {}, ...children) => {
  const node = Object.assign(document.createElement(tag), props);
  node.append(...children);
  return node;
};
const svg = (tag, attrs = {}, ...children) => {
  const node = document.createElementNS("http://www.w3.org/2000/svg", tag);
  for (const [k, v] of Object.entries(attrs)) node.setAttribute(k, v);
  node.append(...children);
  return node;
};
const load = async (name) => {
  const response = await fetch(name);
  if (!response.ok) throw new Error(`${name}: ${response.status}`);
  return response.json();
};

// ---- the engine: src/relatepack in a worker ----
const worker = new Worker("worker.js", { type: "module" });
const waiting = new Map();
let calls = 0;
let engine = "loading"; // then "ready" or "failed"
const call = (message) =>
  new Promise((resolve, reject) => {
    const id = ++calls;
    waiting.set(id, { resolve, reject });
    worker.postMessage({ ...message, id });
  });

function status(text, kind = "") {
  $("engine").textContent = text;
  $("engine").className = `engine ${kind}`;
}

function failed() {
  engine = "failed";
  for (const { reject } of waiting.values()) reject(new Error("engine"));
  waiting.clear();
  $("draft").disabled = true;
  status("The live engine could not load, so only the example questions work. Reload the page to try again.", "bad");
  render();
}

worker.onerror = failed;
worker.onmessage = ({ data }) => {
  if (data.stage) return status(`${data.stage}. The examples already work; your own questions will in a few seconds.`);
  if (data.failed) return failed();
  if (data.ready) {
    engine = "ready";
    status("Ready. Ask anything about this graph.");
    render();
    return prove();
  }
  const { resolve, reject } = waiting.get(data.id) ?? {};
  waiting.delete(data.id);
  if (data.error) reject?.(new Error(data.error));
  else resolve?.(data);
};

// ---- state ----
let examples = [];
let graphs = {};
let repo = null; // the GitHub repository the worker holds: { repo, url, counts, questions, gaps, read_on }
let shown = null; // { graph, question, cut, result, reply }
let turn = 0;

const same = (a, b) => a.join("\n") === b.join("\n");
const findExample = (graph, question) => examples.find((e) => e.graph === graph && e.question === question);

function choose(graph) {
  document.querySelector(`[name=graph][value=${graph}]`).checked = true;
  $("repo").hidden = graph !== "github";
}

// Build a graph from the repository named, or open the saved copy.
async function openRepo(message) {
  const mine = ++turn;
  const button = $("repo").querySelector("button");
  if (engine === "failed") return failed();
  button.disabled = true; // the worker holds one repository at a time
  status(
    engine !== "ready" ? "The repository will open as soon as the engine has loaded."
      : message.type === "saved" ? "Opening a saved repository"
      : "Reading issues, pull requests and files from GitHub",
  );
  try {
    const { result, ms } = await call(message);
    repo = result;
    const { counts } = repo;
    const size = [["Issue", "issues"], ["PR", "pull requests"], ["Person", "people"], ["File", "files"]]
      .map(([label, words]) => `${counts[label] ?? 0} ${words}`).join(", ");
    $("repo-name").value = repo.repo;
    $("repo-about").replaceChildren(
      el("a", { href: repo.url, textContent: repo.repo }),
      `: ${size}. ${repo.read_on ? `A copy saved on ${repo.read_on}; build the graph again for today’s records.` : `Read from GitHub in ${(ms / 1000).toFixed(1)} s.`} It covers recent issues and pull requests, and the files of ${repo.files_read_for} of them. It does not read the code itself.`,
    );
    if (mine !== turn) return;
    if (repo.questions.length) return await ask("github", repo.questions[0]);
    $("result").hidden = true;
    $("chips").replaceChildren();
    status(`${repo.repo} has no issues or pull requests yet, so there is nothing to ask about. Try another repository.`, "bad");
  } catch (error) {
    if (mine === turn && engine !== "failed")
      status(`${error.message}${repo ? ` You can still ask about ${repo.repo}.` : ""}`, "bad");
  } finally {
    button.disabled = false;
  }
}

async function ask(graph, question, cut = []) {
  const mine = ++turn;
  const example = cut.length ? null : findExample(graph, question);
  $("question").value = question;
  choose(graph);
  if (example) {
    shown = { graph, question, cut, result: example.result, reply: example.reply };
    render();
    if (engine === "ready") prove();
    return;
  }
  if (engine === "failed") return failed();
  status(engine === "ready" ? "Working" : "Your question will run as soon as the engine has loaded.");
  try {
    const { result, ms } = await call({ type: "ask", graph, question, cut });
    if (mine !== turn) return;
    shown = { graph, question, cut, result };
    render();
    status(`Answered in your browser in ${Math.max(1, Math.round(ms))} ms.`, "ok");
  } catch (error) {
    if (mine === turn && engine !== "failed") status(`That question could not be run: ${error.message}`, "bad");
  }
}

// An example is shown from the file built with the command-line tool; run it again here and compare.
async function prove() {
  if (!shown) return;
  const { graph, question, cut, result } = shown;
  if (cut.length || !findExample(graph, question)) return;
  const mine = turn;
  status("Running this example again in your browser");
  let live, ms;
  try {
    ({ result: live, ms } = await call({ type: "ask", graph, question, cut }));
  } catch (error) {
    if (mine === turn && engine !== "failed") status(`Your browser could not run this example: ${error.message}`, "bad");
    return;
  }
  if (mine !== turn) return;
  const equal = live.compilation.sha256 === result.compilation.sha256;
  status(
    equal
      ? `Run again in your browser in ${Math.max(1, Math.round(ms))} ms. Its prompt is identical to the command-line tool’s.`
      : "Your browser built a different prompt from the command-line tool’s. Please report this on GitHub.",
    equal ? "ok" : "bad",
  );
}

// ---- verdicts ----
const VERDICTS = {
  SUPPORTED: ["yes", "Its link or value is on record"],
  CONTRADICTED: ["no", "False"],
  UNSUPPORTED: ["no", "Not in the facts"],
  UNDETERMINED: ["unsure", "Cannot be confirmed"],
};

function verdicts(list, findings, own = false) {
  list.replaceChildren(
    ...findings.map((f) => {
      // The graph's own draft gives up only when no link says what was asked.
      const none = own && f.check === "abstention";
      const [kind, word] = none ? ["unsure", "Nothing on record says it"]
        : f.reason.startsWith("abstains, and") ? ["yes", "Right: no record answers this"]
        : VERDICTS[f.verdict];
      const parts = f.sentence.split(/(\[N\d+(?:, ?N\d+)*\])/).map((part) =>
        /^\[N\d/.test(part) ? el("span", { className: "cite", textContent: part.slice(1, -1) }) : part,
      );
      const gaveUp = f.check === "abstention" && kind !== "yes";
      const why = kind === "yes" || none ? "" : gaveUp ? ": it gave up, though the prompt holds a chain that answers" : `: ${f.reason}`;
      return el("li", { className: kind }, ...parts, el("span", { className: "why" }, el("strong", { textContent: word }), why));
    }),
  );
}

let checking = 0;
async function checkDraft() {
  const mine = ++checking;
  const answer = $("draft").value;
  const compilation = shown.result.compilation;
  try {
    const { result } = await call({ type: "check", answer, compilation });
    if (mine === checking && compilation === shown.result.compilation) verdicts($("checked"), result);
  } catch {
    if (mine === checking) $("checked").replaceChildren(el("li", { textContent: "This answer could not be checked." }));
  }
}

function tryAnswer(answer, findings) {
  ++checking;
  $("draft").value = answer;
  verdicts($("checked"), findings);
}

// ---- the picture ----
const kindOf = (node) => node.labels.find((l) => l !== "Entity") ?? "Record";
const KIND = { ADR: "Policy", PR: "Code change", Config: "Setting" };
const WORDS = {
  AFFECTED: "affected", CAUSED_BY: "caused by", DEPENDS_ON: "depends on", GOVERNS: "governs", MODIFIED: "modified",
  OWNS: "owns", READS: "reads", REPORTED: "reported", RESOLVED_BY: "resolved by", SUPERSEDES: "supersedes", WROTE: "wrote",
};
const tail = (path, n) => (path.length > n ? `…${path.slice(1 - n)}` : path);
const cut = (text, n) => (text.length > n ? `${text.slice(0, n - 1).trimEnd()}…` : text);

function used(result) {
  // The links the answer states: both ends are cited in one sentence.
  const { aliases, edges } = result.compilation;
  const pairs = result.findings.map((f) => new Set((f.sentence.match(/N\d+/g) ?? []).map((a) => aliases[a])));
  return edges.filter((e) => pairs.some((p) => p.has(e.src) && p.has(e.dst)));
}

function levels(compilation, on) {
  // Distance from what was asked about, along the answer's own links first.
  const depth = new Map(compilation.anchors.slice(0, 1).map((id) => [id, 0]));
  for (const edges of [on, compilation.edges]) {
    for (let grew = true; grew; ) {
      grew = false;
      const next = [];
      for (const e of edges)
        for (const [a, b] of [[e.src, e.dst], [e.dst, e.src]])
          if (depth.has(a) && !depth.has(b)) next.push([b, depth.get(a) + 1]);
      for (const [id, d] of next.sort((x, y) => x[1] - y[1]))
        if (!depth.has(id)) { depth.set(id, d); grew = true; }
    }
  }
  for (const n of compilation.nodes) if (!depth.has(n.id)) depth.set(n.id, 0);
  return depth;
}

const W = 146, H = 52, LINK = 88; // LINK is the room a label needs

const fits = (depth, width) => {
  const columns = Math.max(...depth.values()) + 1;
  return columns * W + (columns - 1) * LINK + 8 <= width;
};

function place(nodes, depth, onIds, narrow, width) {
  const at = new Map();
  const columns = [];
  for (const n of nodes) (columns[depth.get(n.id)] ??= []).push(n);
  if (narrow) {
    // One column down the page. Records that share a level are indented under the one before.
    let y = 4;
    columns.forEach((column = []) => {
      for (const n of column) {
        at.set(n.id, [column.length > 1 ? 44 : 4, y]);
        y += H + 40;
      }
    });
    return { at, width: Math.min(width, 340), height: y - 34 };
  }
  const gap = columns.length > 1 ? Math.min(290, (width - W - 8) / (columns.length - 1)) : 0;
  const tallest = Math.max(...columns.map((c) => c?.length ?? 0));
  const middle = Math.floor(tallest / 2);
  columns.forEach((column = [], x) => {
    column.sort((a, b) => onIds.has(b.id) - onIds.has(a.id));
    column.forEach((n, i) => {
      const row = middle + (i % 2 ? -(i + 1) / 2 : i / 2);
      at.set(n.id, [4 + x * gap, 4 + row * (H + 34)]);
    });
  });
  const top = Math.min(...[...at.values()].map((p) => p[1])) - 4;
  for (const p of at.values()) p[1] -= top;
  return { at, width: gap * (columns.length - 1) + W + 8, height: Math.max(...[...at.values()].map((p) => p[1])) + H + 8 };
}

function draw() {
  const box = $("graph");
  const { result } = shown;
  const compilation = result.compilation;
  const on = used(result);
  const onIds = new Set([...compilation.anchors, ...on.flatMap((e) => [e.src, e.dst])]);
  const width = box.clientWidth;
  const depth = levels(compilation, on);
  const narrow = !fits(depth, width);
  const nodes = compilation.nodes.filter((n) => !narrow || onIds.has(n.id));
  const ids = new Set(nodes.map((n) => n.id));
  const found = compilation.candidates[0]?.id;
  const order = (e) => Math.min(depth.get(e.src), depth.get(e.dst));
  const edges = compilation.edges
    .filter((e) => ids.has(e.src) && ids.has(e.dst) && (!narrow || on.includes(e)))
    .sort((a, b) => order(a) - order(b));
  const { at, width: w, height: h } = place(nodes, depth, onIds, narrow, width);
  const picture = svg("svg", { width: w, height: h, viewBox: `0 0 ${w} ${h}`, role: "group", "aria-label": "Records and the links between them" });
  const back = svg("g"), wires = svg("g"), boxes = svg("g"), labels = svg("g");
  picture.append(back, wires, boxes, labels);

  let step = 0;
  const drawn = new Map(); // links between the same two records sit under each other
  for (const e of edges) {
    const isOn = on.includes(e);
    const [a, b] = depth.get(e.src) <= depth.get(e.dst) ? [e.src, e.dst] : [e.dst, e.src];
    const [ax, ay] = at.get(a), [bx, by] = at.get(b);
    let line, lx, ly;
    if (narrow) {
      const side = bx > ax ? ax + 22 : ax + 40;
      line = bx > ax ? `M${side} ${ay + H} V${by + H / 2} H${bx}` : `M${side} ${ay + H} V${by}`;
      [lx, ly] = [bx > ax ? bx + 70 : side + 62, by - 20];
    } else if (ax === bx) {
      const x = ax + W / 2;
      line = ay < by ? `M${x} ${ay + H} V${by}` : `M${x} ${ay} V${by + H}`;
      [lx, ly] = [x, (Math.max(ay, by) + Math.min(ay, by) + H) / 2];
    } else {
      const [x1, y1, x2, y2] = [ax + W, ay + H / 2, bx, by + H / 2];
      line = `M${x1} ${y1} L${x2} ${y2}`;
      [lx, ly] = [(x1 + x2) / 2, (y1 + y2) / 2];
    }
    const key = [a, b].join("\n");
    ly += (drawn.get(key) ?? 0) * 24;
    drawn.set(key, (drawn.get(key) ?? 0) + 1);
    if (isOn) {
      const stroke = svg("path", { class: "marker", d: line, pathLength: 1 });
      stroke.style.setProperty("--i", step++);
      back.append(stroke);
    }
    wires.append(svg("path", { class: `wire ${isOn ? "on" : ""}`, d: line }));
    // The arrow in the label shows which way the fact reads.
    const forward = a === e.src;
    const word = WORDS[e.rel] ?? e.rel.toLowerCase().replaceAll("_", " ");
    const text = narrow ? (forward ? `↓ ${word}` : `↑ ${word}`) : ax === bx ? `${(ay < by) === forward ? "↓" : "↑"} ${word}` : forward ? `${word} →` : `← ${word}`;
    const size = text.length * 6.4 + 14;
    const label = svg("g", { class: `link ${isOn ? "on" : ""}`, transform: `translate(${lx - size / 2} ${ly - 12})` },
      svg("rect", { width: size, height: 24, rx: 4 }),
      svg("text", { x: size / 2, y: 16, "text-anchor": "middle" }, text));
    if (isOn && engine !== "failed") {
      const cutIt = () => ask(shown.graph, shown.question, [...shown.cut, [e.src, e.rel, e.dst]]);
      label.setAttribute("role", "button");
      label.setAttribute("tabindex", "0");
      label.setAttribute("aria-label", `Cut the link: ${e.src} ${word} ${e.dst}`);
      label.addEventListener("click", cutIt);
      label.addEventListener("keydown", (k) => {
        if (k.key === "Enter" || k.key === " ") { k.preventDefault(); cutIt(); }
      });
    }
    labels.append(label);
  }
  for (const n of nodes) {
    const [x, y] = at.get(n.id);
    const name = n.props.title ?? n.props.name ?? n.props.key ?? n.props.summary ?? "";
    const kind = KIND[kindOf(n)] ?? kindOf(n);
    const start = compilation.anchors.includes(n.id);
    boxes.append(svg("g", { class: `node ${onIds.has(n.id) ? "on" : ""} ${start ? "start" : ""} ${n.id === found ? "found" : ""}`, transform: `translate(${x} ${y})` },
      svg("title", {}, `${kind} ${n.id}${name && name !== n.id ? `: ${name}` : ""}`),
      svg("rect", { width: W, height: H, rx: 6 }),
      svg("text", { class: "id", x: 11, y: 21 }, n.labels.includes("File") ? tail(n.id, 16) : cut(n.id, 16)),
      svg("text", { class: "what", x: 11, y: 39 }, cut(name && name !== n.id ? name : kind, 22))));
  }
  box.replaceChildren(picture);
}

// ---- the page ----
const chip = (text, onclick, props = {}) => el("button", { type: "button", textContent: text, onclick, ...props });

function note({ compilation, left_out }) {
  const { status: state, intent, candidates, warnings } = compilation;
  if (state === "NO_GROUNDED_PATH")
    return compilation.anchors.length
      ? "The graph holds no chain that answers this, so it says so instead of guessing."
      : "It could not tell which record you mean. Use an exact name, or pick one of these.";
  const lines = [];
  if (intent === "causal" && candidates[0]?.path.length > 1)
    lines.push("Links and dates show this change could have caused it. Nobody recorded it as the confirmed cause.");
  if (left_out) lines.push(`${left_out} more like ${left_out === 1 ? "this" : "these"} did not fit the ${compilation.budget}-token prompt.`);
  if (state === "UNCONNECTED") lines.push("These records are not linked, so it lists what is known near each one.");
  lines.push(...warnings.filter((w) => w.includes("found by its text")).map((w) => `Matched by description: ${w}.`));
  return lines.join(" ");
}

function suggestions({ graph, question, result }) {
  // Several records fit the description equally: let the visitor pick one.
  const tied = result.compilation.warnings.find((w) => w.includes("match about equally"));
  const ids = tied?.match(/equally\): (.*); name/)?.[1].split(", ") ?? [];
  if (ids.length) return ids.map((id) => `${question.replace(/\?$/, "")} (${id})?`);
  if (graph === "github") return repo.questions;
  // Only incidents whose cause is on record.
  const known = graphs[graph].edges.filter((e) => e.rel === "CAUSED_BY").map((e) => e.src);
  const services = graphs[graph].nodes.filter((n) => kindOf(n) === "Service").map((n) => n.id);
  return [...known.slice(0, 4).map((id) => `What caused ${id}?`), ...services.slice(0, 3).map((id) => `Who owns ${id}?`)];
}

// The issues and pull requests the answer cites, to read on GitHub itself.
function records({ compilation, findings }) {
  const cited = new Set(findings.flatMap((f) => f.sentence.match(/N\d+/g) ?? []).map((a) => compilation.aliases[a]));
  return compilation.nodes
    .filter((n) => cited.has(n.id) && /^(issue|pr)-\d+$/.test(n.id))
    .map((n) => el("li", {}, el("a", { href: `${repo.url}/issues/${n.id.split("-")[1]}`, textContent: `${n.id} on GitHub` }), `: ${n.props.title}`));
}

function render() {
  if (!shown) return;
  const { graph, question, cut: cuts, result, reply } = shown;
  const { compilation, findings, answer, tricks } = result;
  $("result").hidden = false;
  $("chips").replaceChildren(
    ...(graph === "github" ? repo.questions : examples.filter((e) => e.graph === graph).map((e) => e.question)).map((q) =>
      chip(q, () => ask(graph, q), { ariaPressed: String(q === question) })),
  );
  const on = used(result).length;
  $("hint").textContent = on
    ? `The highlighted links carry the answer.${engine === "failed" ? "" : " Select one to cut it, and see whether the answer survives."}`
    : "Nothing here answers the question.";
  $("cuts").replaceChildren(
    ...cuts.map((c) =>
      chip(`Restore: ${c[0]} ${WORDS[c[1]] ?? c[1]} ${c[2]}`, () => ask(graph, question, cuts.filter((x) => !same(x, c))))),
  );
  if (compilation.nodes.length) draw();
  else $("graph").replaceChildren();
  verdicts($("answer"), findings, true);
  $("note").textContent = note(result);
  $("suggest").replaceChildren(
    ...(compilation.anchors.length ? [] : suggestions(shown).map((q) => chip(q, () => ask(graph, q)))),
  );
  $("records").replaceChildren(...(graph === "github" ? records(result) : []));
  $("gaps").hidden = graph !== "github" || !repo.gaps.length;
  if (graph === "github")
    $("gap-list").replaceChildren(
      ...repo.gaps.map(({ gap, advice, examples: found }) =>
        el("li", {}, el("strong", { textContent: `${gap}: ${found.length}` }), ` (${found.slice(0, 4).join(", ")}${found.length > 4 ? " and more" : ""})`,
          el("span", { className: "why", textContent: advice }))),
    );
  $("reply").hidden = !reply;
  if (reply) {
    $("reply-about").textContent = `Recorded from ${reply.model} running on a laptop, given the prompt below. Unedited.`;
    verdicts($("reply-answer"), reply.findings);
  }
  $("tricks").replaceChildren(
    ...tricks.map((trick) => chip(trick.name, () => tryAnswer(trick.answer, trick.findings))),
    chip("Start from the true answer", () => tryAnswer(answer.trim(), findings)),
  );
  const first = tricks[0] ?? { answer: answer.trim(), findings };
  tryAnswer(first.answer, first.findings);
  $("prompt-size").textContent = `The exact prompt: ${compilation.used} tokens`;
  $("prompt-text").textContent = compilation.ir;
  $("hash").textContent = `SHA-256 ${compilation.sha256}. The same question on the same graph always gives this fingerprint.`;
}

function numbers({ tables, verifier }) {
  const v = verifier;
  $("numbers").append(
    el("p", { textContent: "What it misses today. An outside review wrote 16 false sentences to probe for gaps, and 11 were accepted. Most added a made-up detail to a true link; others gave a wrong severity or status. For seven invented incidents it also accepted 16 changes that were not the recorded cause. Fixing this is the current work." }),
    el("p", { textContent: `On the project’s own test sentences it caught ${v.detected} of ${v.wrong} errors and wrongly rejected ${v.falsely_rejected} of ${v.correct} correct ones. We wrote those sentences ourselves, on a small invented graph, so they show it works as designed and not how accurate it is.` }),
    el("p", { textContent: `Finding the right facts is also weak. On ${tables[0].rows[0].correct.n} questions about a software manual, plain search with a longer prompt answered more:` }),
    ...tables.map((t) =>
      el("div", { className: "scroll", tabIndex: 0 },
        el("table", {},
          el("caption", { textContent: `Model: ${t.model}` }),
          el("thead", {}, el("tr", {}, ...["Method", "Correct", "Prompt tokens"].map((h, i) => el("th", { scope: "col", className: i ? "num" : "", textContent: h })))),
          el("tbody", {}, ...t.rows.map((r) =>
            el("tr", { className: r.ours ? "ours" : "" },
              el("th", { scope: "row", textContent: r.arm }),
              el("td", { className: "num", textContent: `${r.correct.k} of ${r.correct.n}` }),
              el("td", { className: "num", textContent: Math.round(r.tokens).toLocaleString("en") }))))))),
    el("p", { textContent: "Questions on the invented team’s records, where answers need a chain of causes and fixes, have not been scored yet." }),
  );
}

$("ask").addEventListener("submit", (event) => {
  event.preventDefault();
  const question = $("question").value.trim();
  if (question) ask(document.querySelector("[name=graph]:checked").value, question);
});
function open() {
  const graph = document.querySelector("[name=graph]:checked").value;
  choose(graph);
  if (!examples.length) return; // still loading: the end of this file opens what is chosen by then
  if (graph !== "github") return ask(graph, examples.find((e) => e.graph === graph).question);
  return repo?.questions.length ? ask("github", repo.questions[0]) : openRepo({ type: "saved" });
}
for (const radio of document.querySelectorAll("[name=graph]")) radio.addEventListener("change", open);
$("repo").addEventListener("submit", (event) => {
  event.preventDefault();
  openRepo({ type: "repo", name: $("repo-name").value });
});
let typing;
$("draft").addEventListener("input", () => { clearTimeout(typing); typing = setTimeout(checkDraft, 250); });
let lastWidth = 0;
new ResizeObserver(([entry]) => {
  if (shown?.result.compilation.nodes.length && Math.abs(entry.contentRect.width - lastWidth) > 1) draw();
  lastWidth = entry.contentRect.width;
}).observe($("graph"));

try {
  [examples, graphs] = await Promise.all([load("examples.json"), load("graphs.json")]);
  for (const [name, graph] of Object.entries(graphs)) $(`size-${name}`).textContent = `${graph.nodes.length} records`;
  numbers(await load("results.json"));
  await open();
} catch {
  status("The demo files could not be loaded. Reload the page to try again.", "bad");
}
