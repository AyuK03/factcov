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

// ---- the engine: src/factcov in a worker ----
const worker = new Worker("worker.js", { type: "module" });
const waiting = new Map();
let calls = 0;
let engine = "loading"; // then "ready" or "failed"
// `aside` is a question that does not replace the report on screen.
const call = (message, aside = false) =>
  new Promise((resolve, reject) => {
    const id = ++calls;
    waiting.set(id, { resolve, reject, aside });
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
  status("The checker could not load here, so this page only shows the sample result. Reload the page to try again.", "bad");
  if (shown) render();
}

worker.onerror = failed;
worker.onmessage = ({ data }) => {
  if (data.stage) return shown?.result.saved ? status(`${data.stage}. The result above was prepared earlier; you can edit the report in a few seconds.`) : undefined;
  if (data.failed) return failed();
  if (data.ready) {
    engine = "ready";
    render();
    return [...waiting.values()].every((w) => w.aside) ? prove() : undefined; // else the visitor has already asked for something else
  }
  const { resolve, reject } = waiting.get(data.id) ?? {};
  waiting.delete(data.id);
  if (data.error) reject?.(new Error(data.error));
  else resolve?.(data);
};

// ---- state ----
let sample = null; // { text, result }, checked by the command-line tool when the page was built
let graphs = {};
let ownRecords = null; // the visitor's own incidents, as they typed them
let facts = null; // the true report, the facts a visitor can change, and the recorded answers
let repo = null; // the GitHub repository the worker holds: { repo, url, counts, graph, report, read_on }
// What is on screen. `whole` is the result with every record, `result` the one without the links
// in `cut`; they are the same object while nothing is removed.
let shown = null; // { graph, text, whole, result, cut, picked }
let turn = 0;
let editing = false;
const drafts = {}; // what the visitor typed and has not checked yet, for each set of records

const VERDICTS = {
  SUPPORTED: ["yes", "Proved"],
  PARTIAL: ["unsure", "Partly proved"],
  CONTRADICTED: ["no", "Contradicted"],
  UNSUPPORTED: ["no", "Not on record"],
  UNDETERMINED: ["unsure", "Not checked"],
};
const sentences = (result) => result.parts.filter((p) => typeof p !== "string");
const same = (a, b) => a.join("\n") === b.join("\n");
const canCut = () => engine !== "failed";
// The sentence to explain first: the one with the longest chain of records behind it.
const first = (result) => {
  const chains = sentences(result).map((s) => Math.max(0, ...s.paths.map((p) => p.length)));
  return Math.max(0, chains.indexOf(Math.max(...chains)));
};

function show(graph, text, result) {
  editing = false;
  shown = { graph, text, whole: result, result, cut: [], picked: first(result) };
  render();
}

// Check a text against a graph, with every record in place.
async function check(graph, text) {
  const mine = ++turn;
  if (engine === "failed") return failed();
  if (/^\s*https?:\/\/\S+\s*$/.test(text)) return status("That is a link, and this page does not open links. Copy the text of the report and paste it here.", "bad");
  status(engine === "ready" ? "Checking" : "The report will be checked as soon as the checker has loaded.");
  try {
    const { result, ms } = await call({ type: "check", graph, text, cut: [] });
    if (mine !== turn) return;
    delete drafts[graph];
    show(graph, text, result);
    const known = sentences(result).some((s) => s.named.length);
    if (known) status(`Checked in your browser in ${Math.max(1, Math.round(ms))} ms.`, "ok");
    else status(
      graph === "sample" ? "No sentence is about the invented shop, so there was nothing to compare. To check a report about something else, choose “Your own incidents” at the top."
        : `No sentence names one of the records, so there was nothing to compare. The report must call them by name, such as “${called(graphOf().nodes[0].id)}”.`, "bad");
  } catch (error) {
    if (mine === turn && engine !== "failed") status(`The report could not be checked: ${error.message}`, "bad");
  }
}

// The sample result was made with the command-line tool. Check it again here and compare.
async function prove() {
  if (!shown?.result.saved) return status("");
  const mine = turn;
  try {
    const { result, ms } = await call({ type: "check", graph: "sample", text: sample.text, cut: [] });
    if (mine !== turn) return;
    const equal = JSON.stringify(result) === JSON.stringify({ ...sample.result, saved: undefined });
    status(
      equal
        ? `Checked again in your browser in ${Math.max(1, Math.round(ms))} ms: the same result as the command-line tool.`
        : "Your browser gave a different result from the command-line tool. Please report this on GitHub.",
      equal ? "ok" : "bad",
    );
  } catch (error) {
    if (mine === turn && engine !== "failed") status(`Your browser could not check the sample: ${error.message}`, "bad");
  }
}

// Take a link out of the records, or put it back, and check the same report again.
async function setCut(cut) {
  const mine = ++turn;
  const { graph, text } = shown;
  if (engine !== "ready") status("The link will be removed as soon as the checker has loaded.");
  try {
    const { result, ms } = cut.length ? await call({ type: "check", graph, text, cut }) : { result: shown.whole, ms: 0 };
    if (mine !== turn) return;
    shown = { ...shown, cut, result };
    render();
    status(cut.length ? `Checked again without ${cut.length > 1 ? "those links" : "that link"} in ${Math.max(1, Math.round(ms))} ms.` : "Everything is back, and so is the result.", "ok");
    ($("graph").querySelector(cut.length ? ".link.cut" : ".link[role=button]") ?? $("report").querySelector("[aria-pressed=true]"))?.focus({ preventScroll: true });
  } catch (error) {
    if (mine === turn && engine !== "failed") status(`The link could not be removed: ${error.message}`, "bad");
  }
}

// ---- names and facts ----
const kindOf = (node) => node.labels.find((l) => l !== "Entity") ?? "Record";
const KIND = { ADR: "Rule", PR: "Code change", Config: "Setting" };
const WORDS = {
  AFFECTED: "affected", CAUSED_BY: "caused by", DEPENDS_ON: "depends on", GOVERNS: "governs", MODIFIED: "modified",
  OWNS: "owns", READS: "reads", REPORTED: "reported", RESOLVED_BY: "resolved by", SUPERSEDES: "supersedes", WROTE: "wrote",
};
const tail = (path, n) => (path.length > n ? `…${path.slice(1 - n)}` : path);
const cut = (text, n) => (text.length > n ? `${text.slice(0, n - 1).trimEnd()}…` : text);

const graphOf = () => (shown.graph === "github" ? repo.graph : graphs[shown.graph]);
const nodeOf = (id) => graphOf().nodes.find((n) => n.id === id);
// A record as the report calls it: "checkout-api", not "svc-checkout".
const called = (id) => {
  const { key, name } = nodeOf(id)?.props ?? {};
  if (kindOf(nodeOf(id) ?? { labels: [] }) === "Person" || kindOf(nodeOf(id) ?? { labels: [] }) === "File") return id;
  return key ?? name ?? id.replace(/^pr-(\d+)$/, "PR $1").replace(/^issue-(\d+)$/, "issue $1")
    .replace(/^(outage|update|rule)-(\d+)$/, (_, word, n) => `${word[0].toUpperCase()}${word.slice(1)} ${n}`); // the sample
};
const says = (e) => WORDS[e.rel] ?? e.rel.toLowerCase().replaceAll("_", " ");
const linkText = (e) => `${called(e.src)} ${says(e)} ${called(e.dst)}`;
const FACTS = { sev: "severity", occurred_at: "started", merged_at: "merged", updated_at: "updated", decided_at: "decided", opened_at: "opened", closed_at: "closed", resolved_at: "resolved", prev_value: "before that", rule_text: "rule", oncall_channel: "on call" };
const value = (v) => String(v).replace(/^(\d{4}-\d\d-\d\d)T(\d\d:\d\d).*$/, "$1 $2 UTC");
const LEAD = ["prev_value", "value", "title", "summary"]; // these come first, the last of them at the front
const details = (props) =>
  Object.entries(props).filter(([k]) => !["id", "name", "key", "number"].includes(k))
    .sort(([a], [b]) => LEAD.indexOf(b) - LEAD.indexOf(a))
    .map(([k, v]) => (k === "title" || k === "summary" ? `“${v}”` : `${FACTS[k] ?? k} ${value(v)}`)).join(", ");
// The words in which a record contradicts the sentence, marked where the record says them.
const marked = (text, words) => {
  const at = words ? text.indexOf(words) : -1;
  return at < 0 ? [text] : [text.slice(0, at), el("mark", { textContent: words }), text.slice(at + words.length)];
};

function factOf(node, words) {
  const kind = KIND[kindOf(node)] ?? kindOf(node);
  const number = node.id.match(/^(?:issue|pr)-(\d+)$/)?.[1];
  const name = called(node.id);
  return el("li", {},
    shown.graph === "github" && number ? el("a", { href: `${repo.url}/issues/${number}`, textContent: name }) : el("strong", { textContent: name }),
    ` ${kind.toLowerCase()}`, el("span", { className: "facts-soft" }, ...marked(details(node.props), words)));
}
const linkFact = (e, words) => {
  const more = details(e.props).replace("diff ", "from ").replace(" -> ", " to ");
  return el("li", {}, el("strong", { textContent: linkText(e) }), ...marked(more ? `, ${more}` : "", words));
};

// Why a sentence got its verdict, in the words of the report.
function why({ verdict, reason, paths, phrases }) {
  const plain = nodesIn(reason).reduce((t, id) => t.replaceAll(id, called(id)), reason);
  if (verdict === "SUPPORTED") return "Every word that carries meaning matches a record.";
  if (verdict === "PARTIAL") {
    const other = plain.match(/not checked: (.*)$/s)?.[1];
    const lines = [];
    if (reason.startsWith("possible cause")) lines.push(`The links and dates make it possible, but no record says “caused”.${paths.length ? " The picture below shows the chain." : ""}`);
    if (other) lines.push(`The checker found no record that confirms “${other.split("; ").join("” or “")}”.`);
    return lines.join(" ");
  }
  if (reason.endsWith("as the opposite")) return "The records join these two the other way: one is the cause and the other is the fix.";
  const pair = plain.match(/: no such path, (.*) to (.*)$/s);
  if (pair) return `No record links ${pair[2]} and ${pair[1]} in this way.`;
  if (reason.endsWith("the direction is wrong")) return "The records say it the other way round.";
  const rest = phrases.some(([, colour]) => !colour) ? " The rest of the sentence is not counted as proved." : "";
  return `${plain[0].toUpperCase()}${plain.slice(1)}.${rest}`;
}
const nodesIn = (text) => graphOf().nodes.map((n) => n.id).filter((id) => text.includes(id)).sort((a, b) => b.length - a.length);

// ---- the picture ----
const edgesOn = (paths) => {
  const pairs = paths.flatMap((p) => p.slice(1).map((b, i) => [p[i], b]));
  return graphOf().edges.filter((e) => pairs.some(([a, b]) => (e.src === a && e.dst === b) || (e.src === b && e.dst === a)));
};

function levels(ids, edges, on) {
  // Distance from the first record of the sentence, along the links that carry it first.
  const depth = new Map([[ids[0], 0]]);
  for (const links of [on, edges]) {
    for (let grew = true; grew; ) {
      grew = false;
      const next = [];
      for (const e of links)
        for (const [a, b] of [[e.src, e.dst], [e.dst, e.src]])
          if (depth.has(a) && !depth.has(b)) next.push([b, depth.get(a) + 1]);
      for (const [id, d] of next.sort((x, y) => x[1] - y[1]))
        if (!depth.has(id)) { depth.set(id, d); grew = true; }
    }
  }
  for (const id of ids) if (!depth.has(id)) depth.set(id, 0);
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

// The picture always shows the records as they are. A removed link stays in it, dashed, so that
// the visitor sees what is missing and can put it back.
function draw() {
  const box = $("graph");
  const whole = sentences(shown.whole)[shown.picked], now = sentences(shown.result)[shown.picked];
  const on = edgesOn([...whole.paths, ...now.paths]);
  const ids = [...new Set([...(whole.paths[0] ?? []), ...whole.named, ...on.flatMap((e) => [e.src, e.dst])])];
  const edges = graphOf().edges.filter((e) => ids.includes(e.src) && ids.includes(e.dst));
  const nodes = ids.map(nodeOf);
  const onIds = new Set(on.flatMap((e) => [e.src, e.dst]));
  const width = box.clientWidth;
  const depth = levels(ids, edges, on);
  const narrow = !fits(depth, width);
  const order = (e) => Math.min(depth.get(e.src), depth.get(e.dst));
  const seen = edges.filter((e) => !narrow || on.includes(e)).sort((a, b) => order(a) - order(b));
  const { at, width: w, height: h } = place(nodes, depth, onIds, narrow, width);
  const picture = svg("svg", { width: w, height: h, viewBox: `0 0 ${w} ${h}`, role: "group", "aria-label": "Records and the links between them" });
  const back = svg("g"), wires = svg("g"), boxes = svg("g"), labels = svg("g");
  picture.append(back, wires, boxes, labels);

  let step = 0;
  const drawn = new Map(); // links between the same two records sit under each other
  for (const e of seen) {
    const link = [e.src, e.rel, e.dst];
    const gone = shown.cut.some((c) => same(c, link));
    const isOn = on.includes(e) && !gone;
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
    wires.append(svg("path", { class: `wire ${gone ? "cut" : isOn ? "on" : ""}`, d: line }));
    // The arrow in the label shows which way the fact reads.
    const forward = a === e.src;
    const word = gone ? "removed" : says(e);
    const text = narrow ? (forward ? `↓ ${word}` : `↑ ${word}`) : ax === bx ? `${(ay < by) === forward ? "↓" : "↑"} ${word}` : forward ? `${word} →` : `← ${word}`;
    const size = text.length * 6.4 + 14;
    const label = svg("g", { class: `link ${gone ? "cut" : isOn ? "on" : ""}`, transform: `translate(${lx - size / 2} ${ly - 12})` },
      svg("rect", { width: size, height: 24, rx: 4 }),
      svg("text", { x: size / 2, y: 16, "text-anchor": "middle" }, text));
    if ((isOn || gone) && canCut()) {
      const toggle = () => setCut(gone ? shown.cut.filter((c) => !same(c, link)) : [...shown.cut, link]);
      label.setAttribute("role", "button");
      label.setAttribute("tabindex", "0");
      label.setAttribute("aria-label", `${gone ? "Put back" : "Remove"} the link: ${linkText(e)}`);
      label.addEventListener("click", toggle);
      label.addEventListener("keydown", (k) => {
        if (k.key === "Enter" || k.key === " ") { k.preventDefault(); toggle(); }
      });
    }
    labels.append(label);
  }
  for (const n of nodes) {
    const [x, y] = at.get(n.id);
    const name = called(n.id);
    const what = n.props.title ?? n.props.summary ?? "";
    const kind = KIND[kindOf(n)] ?? kindOf(n);
    boxes.append(svg("g", { class: `node ${onIds.has(n.id) || !on.length ? "on" : ""} ${n.id === ids[0] ? "start" : ""}`, transform: `translate(${x} ${y})` },
      svg("title", {}, `${kind} ${name}${what ? `: ${what}` : ""}`),
      svg("rect", { width: W, height: H, rx: 6 }),
      svg("text", { class: "id", x: 11, y: 21 }, kindOf(n) === "File" ? tail(name, 16) : cut(name, 16)),
      svg("text", { class: "what", x: 11, y: 39 }, cut(what || kind, 22))));
  }
  box.replaceChildren(picture);
  return on.length;
}

// ---- the page ----
function pick(index, scroll) {
  shown.picked = index;
  render();
  $("report").querySelector("[aria-pressed=true]")?.focus({ preventScroll: true });
  if (scroll && matchMedia("(max-width: 860px)").matches) $("proof").scrollIntoView({ block: "start" });
}

function renderReport() {
  let index = 0;
  const before = sentences(shown.whole);
  $("report").replaceChildren(
    ...shown.result.parts.map((part) => {
      if (typeof part === "string") return part;
      const i = index++;
      const [, word] = VERDICTS[part.verdict];
      const changed = part.verdict !== before[i].verdict;
      const node = el("span", { className: `sentence ${changed ? "changed" : ""}`, role: "button", tabIndex: 0, ariaPressed: String(i === shown.picked) },
        ...part.phrases.map(([words, colour]) => el("span", { className: `report-${colour || "none"}`, textContent: words })));
      node.setAttribute("aria-description", word);
      node.addEventListener("click", () => pick(i, true));
      node.addEventListener("keydown", (k) => {
        if (k.key === "Enter" || k.key === " ") { k.preventDefault(); pick(i, true); }
      });
      return node;
    }),
  );
  const percent = `${Math.round(shown.result.coverage * 100)}%`;
  $("percent").textContent = percent;
  $("bar").style.width = percent;
}

function renderProof() {
  const whole = sentences(shown.whole)[shown.picked], now = sentences(shown.result)[shown.picked];
  $("proof").hidden = $("evidence").hidden = !now || editing;
  if (!now || editing) return;
  const [kind, word] = VERDICTS[now.verdict];
  $("said").textContent = now.sentence;
  $("verdict").className = kind;
  $("verdict").replaceChildren(el("strong", { textContent: word }), why(now), ...now.meant.map(([said, id]) => ` “${said}” was read as ${called(id)}.`));
  const gone = (e) => shown.cut.some((c) => same(c, [e.src, e.rel, e.dst]));
  const links = edgesOn(whole.paths).filter((e) => !gone(e));
  const words = now.verdict === "CONTRADICTED" ? now.reason.match(/(?:\(| says:? )([^()]+?)\)?$/)?.[1] : null;
  $("facts").replaceChildren(...links.map((e) => linkFact(e, words)), ...now.named.map((id) => factOf(nodeOf(id), words)));
  if (!now.named.length) $("facts").replaceChildren(el("li", { textContent: "Nothing. The sentence names no record." }));
  $("evidence").hidden = !whole.named.length;
  if (!whole.named.length) return;
  const on = draw();
  $("hint").textContent = !on
    ? kind === "yes" ? "The records themselves prove this sentence, so it needs no link." : whole.named.length > 1 ? "No link joins these records in the way the sentence says." : "This sentence is about one record, so no link is needed."
    : `${kind === "no" ? "The yellow links are on record. The sentence goes wrong elsewhere, as explained above." : "The yellow links carry this sentence."}${canCut() ? " Select one to remove it, and see what changes in the report." : ""}`;
}

function renderBroken() {
  if (!shown.cut.length || editing) return $("broke").replaceChildren();
  const removed = graphOf().edges.filter((e) => shown.cut.some((c) => same(c, [e.src, e.rel, e.dst])));
  const now = sentences(shown.result);
  const changed = sentences(shown.whole).flatMap((s, i) => (now[i].verdict !== s.verdict ? [`“${s.sentence}” is now ${VERDICTS[now[i].verdict][1].toLowerCase()}.`] : []));
  const names = removed.map((e) => `“${linkText(e)}”`).join(" and ");
  const many = removed.length > 1;
  $("broke").replaceChildren(
    el("p", { textContent: `Without the ${many ? "links" : "link"} ${names}, ${changed.length ? `${changed.length === 1 ? "one sentence changes" : `${changed.length} sentences change`}:` : "every sentence keeps its result."}` }),
    el("ul", {}, ...changed.map((text) => el("li", { textContent: text }))),
    el("div", { className: "chips" }, el("button", { type: "button", textContent: many ? "Put them back" : "Put it back", onclick: () => setCut([]) })));
}

function render() {
  const { graph } = shown;
  const { nodes } = graphOf();
  document.querySelector(`[name=graph][value=${graph}]`).checked = true;
  $("repo").hidden = graph !== "github";
  $("editor").hidden = !editing;
  const own = graph === "own";
  $("own").hidden = $("prompt").hidden = $("how-own").hidden = !own;
  $("demo").classList.toggle("own", own && editing);
  $("h-report").textContent = own && editing ? "Check your own report" : "The report";
  $("mine").hidden = own || editing;
  $("edit").textContent = own ? "Edit the records or the report" : "Edit this report";
  $("cancel").hidden = own && !shown.result.parts.length; // nothing is checked yet to go back to
  $("reset").textContent = own ? "Bring back the example" : "Bring back the sample";
  $("draft-label").textContent = own ? "2. The report to check" : "Report to check";
  $("draft-help").textContent = own ? "Paste the text of a report, from an AI or a person. It must call each incident by its name in the records."
    : graph === "sample" ? "This can only be about the invented shop. For anything else, choose “Your own incidents” at the top." : "Only the records of this repository can prove or contradict it.";
  $("all").hidden = !nodes.length;
  $("report").hidden = $("score").hidden = $("edit").hidden = $("about").hidden = editing;
  $("edit").disabled = engine === "failed";
  $("about").replaceChildren(...about());
  renderReport();
  renderProof();
  renderBroken();
  $("all-size").textContent = `All ${nodes.length} records it was checked against`;
  if ($("all").open) listAll();
}

function about() {
  if (shown.graph === "own") return ["Your report, compared with your records. Select a sentence to see why.",
    ...(shown.result.coverage < 0.5 ? [" Much of it could not be checked. It helps to name the incident in each sentence, instead of “it” or “the incident”."] : [])];
  const own = shown.text !== (shown.graph === "github" ? repo.report : sample.text);
  const what = own ? "Your text." : shown.graph === "github" ? "Made from the repository’s records, with mistakes put in." : "An online shop gives customers a limited time to pay. One evening, payments fail. This invented report says why, and some of it is wrong.";
  if (shown.graph !== "github") return [`${what} Select a sentence to compare it with the shop’s records.`];
  const { counts, read_on: read } = repo;
  const size = [["Issue", "issues"], ["PR", "pull requests"], ["Person", "people"], ["File", "files"]].map(([k, words]) => `${counts[k] ?? 0} ${words}`).join(", ");
  return [`${what} Select a sentence to see why. Records of `, el("a", { href: repo.url, textContent: repo.repo }),
    `: ${size}, ${read ? `saved on ${read}. Read them again for today’s.` : "read from GitHub just now."} The code itself is not read.`];
}

function listAll() {
  const { nodes, edges } = graphOf();
  $("all-list").replaceChildren(...nodes.map((n) => {
    const item = factOf(n);
    const links = edges.filter((e) => e.src === n.id).map((e) => linkText(e));
    if (links.length) item.append(el("span", { className: "facts-soft", textContent: `${links.join("; ")}` }));
    return item;
  }));
}

function edit() {
  ++turn; // an answer still on its way must not close the editor
  editing = true;
  $("draft").value = drafts[shown.graph] ?? shown.text;
  $("records").value = ownRecords;
  render();
  $(shown.graph === "own" ? "records" : "draft").focus({ preventScroll: true });
}

const chosen = () => document.querySelector("[name=graph]:checked").value;
const original = () => (chosen() === "github" ? openRepo({ type: "saved" }) : chosen() === "own" ? openOwn() : openSample());

const EXAMPLE = {
  records: `INC-42
title: Customers could not log in
severity: major
status: resolved
started: 2026-01-05 09:15
resolved: 2026-01-05 12:00
services: Login
caused by: PR 412
fixed by: PR 415`,
  report: "INC-42 started at 09:15 UTC on 5 January 2026 and affected Login. It was a major incident. PR 412 caused INC-42 by removing a password check. PR 415 fixed INC-42. The incident was resolved at 13:00 UTC.",
};

// The visitor's own incidents. They are checked here in the browser, like everything else.
function openOwn() {
  ownRecords ??= EXAMPLE.records;
  graphs.own ??= { nodes: [], edges: [] };
  show("own", drafts.own ?? EXAMPLE.report, { coverage: 0, parts: [] });
  edit();
  if (engine === "failed") return failed();
  status(engine === "ready" ? "" : "The checker is still loading. You can type already.");
}

async function checkOwn() {
  const mine = ++turn;
  if (engine === "failed") return failed();
  status(engine === "ready" ? "Reading your records" : "Your records will be read as soon as the checker has loaded.");
  try {
    const { result } = await call({ type: "own", text: ownRecords });
    if (mine !== turn) return;
    graphs.own = result.graph;
    await check("own", $("draft").value);
  } catch (error) {
    if (mine === turn && engine !== "failed") status(error.message, "bad");
  }
}

function openSample() {
  ++turn;
  show("sample", sample.text, sample.result);
  if (engine === "ready") return prove();
  if (engine === "failed") return failed();
  status("Loading the checker. The result above was prepared earlier; you can edit the report in a few seconds.");
}

// Read the records of the repository named, or open the saved copy, and check a report about it.
async function openRepo(message) {
  const mine = ++turn;
  const button = $("repo").querySelector("button");
  $("repo").hidden = false;
  if (engine === "failed") return failed();
  if (message.type === "saved" && repo) return check("github", repo.report);
  button.disabled = true; // the worker holds one repository at a time
  status(
    engine !== "ready" ? "The repository will open as soon as the checker has loaded."
      : message.type === "saved" ? "Opening a saved repository"
      : "Reading issues, pull requests and files from GitHub",
  );
  try {
    const { result } = await call(message);
    repo = result;
    $("repo-name").value = repo.repo;
    if (mine !== turn && shown.graph !== "github") return;
    if (repo.report) return await check("github", repo.report);
    show("github", "", { coverage: 0, parts: [] });
    status(`${repo.repo} has no pull requests yet, so there is nothing to check. Try another repository.`, "bad");
  } catch (error) {
    if (mine === turn && engine !== "failed")
      status(`${error.message}${repo ? ` The records of ${repo.repo} are still here.` : ""}`, "bad");
  } finally {
    button.disabled = false;
  }
}

// ---- change a fact: who notices? ----
function openFacts({ result, changes, checkers }) {
  // A sentence that waits for its answer has no colour yet.
  const report = ({ parts }, hit, waits) => $("true-report").replaceChildren(...parts.map((part) =>
    typeof part === "string" ? part : el("span", { className: part === hit ? "hit" : "" },
      ...part.phrases.map(([words, colour]) => el("span", { className: `report-${(!(waits && part === hit) && colour) || "none"}`, textContent: words })))));
  const rows = (i) => $("checkers").replaceChildren(...checkers.map(({ name, said, noticed, approved }) => {
    const [before, after] = said[i] ?? [];
    const [kind, word] = i === undefined ? ["", "–"] : !before ? ["", "Rejected the true one too"] : after ? ["no", "Missed it"] : ["yes", "Noticed"];
    return el("tr", {}, el("th", { scope: "row", textContent: name }), el("td", { className: kind, textContent: word }), el("td", { className: "num", textContent: `${noticed} of ${approved}` }));
  }));
  let picked;
  const reset = () => {
    picked = undefined;
    for (const b of $("changes").children) b.ariaPressed = "false";
    report(result);
    rows();
    $("ours").textContent = "Nothing is changed, and every sentence is proved.";
  };
  const pickFact = async (i) => {
    if (picked === i) return reset(); // a second press puts the fact back
    picked = i;
    [...$("changes").children].forEach((b, n) => { b.ariaPressed = String(n === i); });
    const hit = sentences(result)[changes[i].sentence];
    report(result, hit, true);
    rows(i);
    if (matchMedia("(max-width: 860px)").matches) $("h-true").scrollIntoView({ block: "start" });
    const noticed = checkers.filter(({ said }) => said[i][0] && !said[i][1]).length;
    const others = `Of the five checks below, ${noticed} noticed.`;
    $("ours").textContent = engine === "ready" ? "" : "FactCov is still loading. It will check this change in a few seconds.";
    try {
      if (engine === "failed") throw new Error("engine");
      const { result: now, ms } = await call({ type: "check", graph: `change-${i}`, text: facts.text, cut: [] }, true);
      if (picked !== i) return;
      const after = sentences(now)[changes[i].sentence];
      report(now, after);
      $("ours").textContent = `FactCov, just now in your browser: ${VERDICTS[after.verdict][1].toLowerCase()} (${Math.max(1, Math.round(ms))} ms). Its rules picked these facts, so that is not a score. ${others}`;
    } catch {
      if (picked === i) $("ours").textContent = `FactCov could not check this change here. ${others}`;
    }
  };
  $("changes").replaceChildren(...changes.map(({ record, what, old, new: now }, i) => {
    const link = WORDS[what];
    // Of a time, only the part that changes: the day, or the time of day.
    const part = /^\d{4}-\d\d-\d\dT/.test(old) ? (old.slice(0, 10) === now.slice(0, 10) ? [11] : [0, 10]) : [0];
    const said = (v) => (link ? called(v) : value(v).slice(...part));
    return el("button", { type: "button", ariaPressed: "false", onclick: () => pickFact(i) },
      el("strong", { textContent: `${called(record)} ${link ?? (what === "rule_text" ? "says" : FACTS[what] ?? what)}` }),
      el("span", { textContent: `${said(old)} → ${said(now)}` }));
  }));
  const [quick, slow] = ["qwen3:8b", "qwen3:8b, thinking first"].map((name) => checkers.find((c) => c.name === name));
  const missed = ({ approved, noticed }) => approved - noticed || "none";
  $("lesson").textContent = `In our test, the same small model missed ${missed(quick)} of ${quick.approved} changes when it answered at once, and ${missed(slow)} when it could think first.`;
  $("choice").textContent = `Thinking first took about ${Math.round(slow.seconds)} seconds a sentence. FactCov takes a moment, gives the same answer every time, and leaves more for a person to read.`;
  reset();
}

function numbers({ total: { true: right, false: wrong }, exam }) {
  const cells = ([some, all]) => el("td", { className: "num", textContent: `${some} of ${all}` });
  $("numbers").append(
    el("p", { textContent: "Local AI models wrote reports about invented incidents. An AI assistant that also helped to write the rules labelled each sentence before any checker read it. The rules were committed before any report was opened." }),
    el("div", { className: "scroll" }, el("table", {},
      el("thead", {}, el("tr", {}, ...["Checker", "True sentences approved", "False sentences approved"].map((text, i) => el("th", { scope: "col", className: i ? "num" : "", textContent: text })))),
      el("tbody", {}, ...exam.map((row, i) => el("tr", { className: i ? "" : "ours" }, el("th", { scope: "row", textContent: row.name }), cells(row.true), cells(row.false)))))),
    el("p", { textContent: "FactCov approved nothing false, but it missed more than half of the true sentences. The AI judges find most true ones and let false ones through. The thinking one is slow, so it read only a part of the false ones. Most false sentences add something that no record holds, and some add only a word, such as “swiftly”. qwen3:8b also wrote some of the reports. A test with labels from two people outside the project is prepared, and its result will be published, good or bad." }),
    el("p", { textContent: "An automated reviewer also wrote sentences to fool the rules. Its last two rounds found 19 kinds that got through. They are fixed, but the fixed version has not had another round. Expect more gaps." }),
    el("p", { textContent: `${wrong.sentences + right.sentences} sentences run as a regression test. They keep known mistakes fixed, and they are not an accuracy score.` }),
    el("p", {}, el("a", { href: "https://github.com/AyuK03/factcov#how-well-does-it-work", textContent: "All numbers and known limits" })),
  );
}

$("edit").addEventListener("click", edit);
$("editor").addEventListener("submit", (event) => {
  event.preventDefault();
  if ($("draft").value.trim()) shown.graph === "own" ? checkOwn() : check(shown.graph, $("draft").value);
  else status("There is nothing to check yet. Write or paste a report first.", "bad");
});
$("draft").addEventListener("input", () => { drafts[shown.graph] = $("draft").value; });
$("cancel").addEventListener("click", () => { editing = false; render(); $("edit").focus(); });
$("records").addEventListener("input", () => { ownRecords = $("records").value; });
$("reset").addEventListener("click", () => { delete drafts[shown.graph]; if (shown.graph === "own") ownRecords = null; original(); });
$("mine").addEventListener("click", () => { document.querySelector("[name=graph][value=own]").checked = true; openOwn(); });
// Uses the names of the visitor's own incidents: a made-up example would be copied into the report.
function writePrompt(records) {
  const names = [...records.matchAll(/^\s*([A-Za-z][A-Za-z ]*?[ -]?#?\d+)\s*(?::.*)?$/gm)].map((m) => m[1]);
  return `Write an incident report from the records below. Use plain sentences, without headings, lists or bold text. Put one fact in each sentence. In every sentence, call the incident ${names.join(" or ") || "by its number"}, never by its title, "it" or "the incident". Write dates in full and times in UTC.\n\nRecords:\n\n${records}`;
}
$("prompt").addEventListener("click", async () => {
  const prompt = writePrompt($("records").value);
  try {
    await navigator.clipboard.writeText(prompt);
    status("Copied. Paste it into any AI, then paste the report it writes into box 2.", "ok");
  } catch {
    status("Your browser did not allow copying. Ask any AI to write an incident report from the lines in box 1.", "bad");
  }
});
$("all").addEventListener("toggle", () => { if ($("all").open && shown) listAll(); });
for (const radio of document.querySelectorAll("[name=graph]")) radio.addEventListener("change", () => { if (sample) original(); });
$("repo").addEventListener("submit", (event) => {
  event.preventDefault();
  openRepo({ type: "repo", name: $("repo-name").value });
});
let lastWidth = 0;
new ResizeObserver(([entry]) => {
  if (entry.contentRect.width && shown && !$("evidence").hidden && Math.abs(entry.contentRect.width - lastWidth) > 1) draw();
  lastWidth = entry.contentRect.width;
}).observe($("graph"));

try {
  [sample, graphs] = await Promise.all([load("sample.json"), load("graphs.json")]);
  sample.result.saved = true;
  const wanted = chosen();
  openSample();
  // The demo above works without this part.
  load("facts.json").then((found) => openFacts((facts = found))).catch(() => { $("change").hidden = true; });
  if (wanted === "github") openRepo({ type: "saved" }); // chosen while the page was loading
  if (wanted === "own") openOwn();
  numbers(await load("results.json"));
} catch {
  status("The demo files could not be loaded. Reload the page to try again.", "bad");
}
