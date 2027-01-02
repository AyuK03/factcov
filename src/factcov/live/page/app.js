// The page keeps a copy of the server's state. Every change arrives as a numbered log entry, also
// the visitor's own. After a lost connection it asks for the entries after the last one it has.
const $ = (id) => document.getElementById(id);
const el = (tag, props = {}, ...children) => {
  const made = Object.assign(document.createElement(tag), props);
  made.append(...children);
  return made;
};

let seen = null; // number of the newest log entry here
let version = 0; // number of the newest entry that changed a fact
let facts = new Map(); // "inc-42/status" -> fact
let reports = new Map();
let wait = 500;
let work = null; // paragraphs that the newest change made the server look at: { again, reused }
const editing = new Map(); // report id -> { text, based_on, problem }

const sentences = (result) => (result?.parts ?? []).filter((p) => typeof p !== "string");
const look = (s) => JSON.stringify([s.sentence, s.phrases]);
const plural = (n, word) => `${n} ${word}${n === 1 ? "" : "s"}`;
const ORDER = [...document.querySelectorAll("#add option")].map((o) => o.textContent);

function connect() {
  const socket = new WebSocket(`${location.protocol === "https:" ? "wss" : "ws"}://${location.host}/live${seen === null ? "" : `?after=${seen}`}`);
  socket.onopen = () => { wait = 500; $("state").className = "on"; $("state").textContent = "Live"; $("try").disabled = false; };
  socket.onmessage = ({ data }) => { take(JSON.parse(data)); draw(); };
  socket.onclose = () => {
    $("state").className = "";
    $("state").textContent = "Connection lost. Trying again.";
    $("try").disabled = true;
    setTimeout(connect, wait * (1 + Math.random())); // not all pages at the same moment
    wait = Math.min(wait * 2, 15000);
  };
}

function take(entry) {
  if (entry.kind === "everything") {
    facts = new Map(entry.facts.map((f) => [`${f.incident}/${f.field}`, f]));
    reports = new Map(entry.reports.map((r) => [r.id, { ...r, changed: new Set() }]));
    version = entry.version;
    seen = entry.seq;
    return;
  }
  if (entry.seq <= seen) return;
  seen = entry.seq;
  const { body } = entry;
  if (entry.kind === "fact") {
    if (body.value === body.was) return;
    version = entry.seq;
    work = null;
    for (const r of reports.values()) r.changed = new Set();
    if (body.value) facts.set(`${body.incident}/${body.field}`, body);
    else facts.delete(`${body.incident}/${body.field}`);
    tell(`${body.name}, ${body.field}: ${body.was || "nothing"} → ${body.value || "removed"}`);
  } else if (entry.kind === "report") {
    reports.set(body.id, { changed: new Set(), checked_revision: 0, checked_facts: 0, ...reports.get(body.id), ...body });
    work = null;
    tell(`${body.title}: new text`);
  } else {
    for (const { id, revision, result } of body.reports) {
      const report = reports.get(id);
      if (result) {
        const now = sentences(result), before = sentences(report.result).map(look);
        report.changed = new Set(report.checked_revision ? now.filter((s, i) => look(s) !== before[i]) : []);
        report.result = result;
        if (report.changed.size) tell(`${report.title}: ${plural(report.changed.size, "sentence")} changed`);
      }
      report.checked_revision = revision;
      report.checked_facts = body.version;
    }
    // Several workers may share the reports of one change.
    if (body.version === version) work = { again: (work?.again ?? 0) + body.again, reused: (work?.reused ?? 0) + body.reused };
  }
}

function tell(text) {
  $("log").prepend(el("li", { textContent: text }));
  while ($("log").children.length > 12) $("log").lastChild.remove();
}

function draw() {
  const cause = facts.get("inc-42/caused by")?.value;
  $("try").textContent = cause === "PR 409" ? "Change the cause back to PR 412" : "Correct the cause to PR 409";
  $("work").textContent = work ? `Last change: ${work.again} of ${plural(work.again + work.reused, "paragraph")} checked again.` : "";
  drawFacts();
  for (const r of reports.values()) if (!editing.has(r.id)) drawReport(r);
}

function drawFacts() {
  const incidents = Map.groupBy([...facts.values()].sort((a, b) => ORDER.indexOf(a.field) - ORDER.indexOf(b.field)), (f) => f.name);
  $("facts").replaceChildren(...[...incidents].sort().flatMap(([name, known]) => [
    el("h3", { textContent: name }),
    el("dl", {}, ...known.flatMap((f) => [el("dt", { textContent: f.field }), el("dd", {}, f.value, el("button", { type: "button", className: "plain", textContent: "Remove", ariaLabel: `Remove ${f.field} of ${f.name}`, onclick: () => sendFact(f.name, f.field, "", $("top-problem")) }))])),
  ]));
  if (!incidents.size) $("facts").append(el("p", { className: "about", textContent: "Nothing yet. Add the first fact below." }));
}

function place(report) {
  const id = `report-${report.id}`;
  return document.getElementById(id) ?? $("reports").appendChild(el("article", { id, className: "report" }));
}

function drawReport(report) {
  const fresh = report.checked_revision === report.revision;
  const due = !fresh || report.checked_facts < version;
  const edit = el("button", { type: "button", className: "plain", textContent: "Edit", ariaLabel: `Edit: ${report.title}` });
  edit.onclick = () => openEditor(report);
  const text = el("p", { className: "text" });
  if (!fresh || !report.result) text.textContent = report.text;
  else text.append(...report.result.parts.map((p) => typeof p === "string" ? p : el("span", { className: report.changed.has(p) ? "changed" : ""  },
    ...p.phrases.map(([words, colour]) => el("span", { className: `w-${colour || "none"}`, textContent: words })))));
  place(report).replaceChildren(
    el("div", { className: "head" }, el("h3", { textContent: report.title }), edit),
    text,
    ...(fresh ? sentences(report.result) : []).filter((s) => ["CONTRADICTED", "UNSUPPORTED"].includes(s.verdict))
      .map((s) => el("p", { className: "reason", textContent: `“${s.sentence}” ${s.reason}.` })),
    el("p", { className: "about", textContent: due ? "Checking" : `${Math.round(report.result.coverage * 100)}% proved. Checked against change ${report.checked_facts}.` }),
  );
}

function openEditor(report) {
  const draft = { text: report.text, based_on: report.revision };
  editing.set(report.id, draft);
  const area = el("textarea", { rows: 7, maxLength: 5000, value: draft.text, ariaLabel: report.title });
  const problem = el("p", { className: "problem", role: "alert" });
  const close = () => { editing.delete(report.id); drawReport(reports.get(report.id)); place(report).querySelector("button").focus(); };
  const save = el("button", { type: "button", className: "go", textContent: "Save and check" });
  save.onclick = async () => {
    save.disabled = true;
    problem.textContent = await send("PUT", `api/reports/${encodeURIComponent(report.id)}`, { text: area.value, based_on: draft.based_on });
    save.disabled = false;
    if (!problem.textContent) close();
  };
  const cancel = el("button", { type: "button", className: "plain", textContent: "Cancel", onclick: close });
  place(report).replaceChildren(el("h3", { textContent: report.title }), area, problem, el("div", { className: "head" }, save, cancel));
  area.focus();
}

// Returns what went wrong, or "".
async function send(method, path, body) {
  try {
    const answer = await fetch(path, { method, headers: { "Content-Type": "application/json" }, body: JSON.stringify(body), signal: AbortSignal.timeout(10000) });
    return answer.ok ? "" : (await answer.json()).error;
  } catch {
    return "The server did not answer. Try again.";
  }
}

// The same fact keeps its event id when it is sent again after a lost answer, so it counts once.
let unsent = {};
async function sendFact(incident, field, value, where) {
  const key = JSON.stringify([incident, field, value]);
  if (unsent.key !== key) unsent = { key, id: crypto.randomUUID() };
  for (const p of [$("problem"), $("top-problem")]) p.textContent = "";
  const problem = await send("POST", "api/facts", { event_id: unsent.id, incident, field, value });
  if (problem) where.textContent = problem;
  else unsent = {};
  return !problem;
}

$("try").addEventListener("click", () => sendFact("INC-42", "caused by", facts.get("inc-42/caused by")?.value === "PR 409" ? "PR 412" : "PR 409", $("top-problem")));
$("add").addEventListener("submit", async (event) => {
  event.preventDefault();
  const { incident, field, value } = event.target.elements;
  if (await sendFact(incident.value, field.value, value.value, $("problem"))) value.value = "";
});
connect();
