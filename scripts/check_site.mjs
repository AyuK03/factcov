// Opens the built page in Chrome and uses it as a visitor would. The Pages workflow runs this
// before it publishes.   node scripts/check_site.mjs [address]
import assert from "node:assert/strict";
import { chromium } from "playwright-core";

const address = process.argv[2] ?? "http://127.0.0.1:8765/";

// A small repository in GitHub's own format, so the check needs no network and no request limit.
const user = (login) => ({ login });
const issue = { number: 7, title: "Crash on <b>empty</b> input [N1]", body: "", state: "closed", state_reason: "completed", user: user("ann"), created_at: "2026-01-01T00:00:00Z", closed_at: "2026-01-03T00:00:00Z" };
const pull = { number: 8, title: "Handle empty input", body: "Fixes #7", state: "closed", user: user("bob"), created_at: "2026-01-02T00:00:00Z", closed_at: "2026-01-03T00:00:00Z", pull_request: { merged_at: "2026-01-03T00:00:00Z" } };
const bare = { ...issue, number: 5, title: "Slow start" };
const GITHUB = [
  [/\/repos\/acme\/widgets$/, { full_name: "acme/widgets", html_url: "https://github.com/acme/widgets" }],
  [/\/repos\/acme\/widgets\/issues/, [pull, issue, bare]],
  [/\/search\/issues.*is%3Apr/, { items: [pull] }],
  [/\/search\/issues/, { items: [issue] }],
  [/\/pulls\/8\/files/, [{ filename: "src/app.py" }]],
];
const answerAsGitHub = (route) => {
  const url = route.request().url();
  const cors = { "access-control-allow-origin": "*", "access-control-expose-headers": "x-ratelimit-reset" };
  if (url.includes("/busy/")) return route.fulfill({ status: 403, headers: { ...cors, "x-ratelimit-reset": "1" }, json: {} });
  const found = GITHUB.find(([pattern]) => pattern.test(url));
  return route.fulfill({ status: found ? 200 : 404, headers: cors, json: found?.[1] ?? {} });
};

const browser = await chromium.launch({ channel: "chrome" });

for (const width of [1280, 375]) {
  const page = await browser.newPage({ viewport: { width, height: 900 } });
  const problems = [];
  page.on("pageerror", (error) => problems.push(error.message));
  // The browser itself logs the refused requests that the last part below asks for.
  page.on("console", (line) => line.type() === "error" && !line.location().url.startsWith("https://api.github.com/") && problems.push(line.text()));
  // Everything the page needs comes with it. The only other site it may ask is GitHub's API.
  await page.context().route((url) => url.origin !== new URL(address).origin && url.protocol.startsWith("http"), (route) => {
    problems.push(`asked another site: ${route.request().url()}`);
    return route.abort();
  });
  await page.context().route("https://api.github.com/**", answerAsGitHub);
  await page.goto(address);
  const status = page.locator("#engine");
  const says = (text) => status.filter({ hasText: text }).waitFor({ timeout: 40_000 });

  const sentence = (text) => page.locator(".sentence", { hasText: text });
  const pressed = (text) => page.locator(".sentence[aria-pressed=true]", { hasText: text }).waitFor();
  const link = (text) => page.locator(`#graph .link[aria-label="${text}"]`);
  const colours = (text) => sentence(text).locator("span").evaluateAll((all) => all.map((s) => `${s.className.slice(7)}: ${s.textContent.trim()}`));

  // Load fully before the reload: Python's test server refuses connections while many are dropped.
  await says("the same result as the command-line tool");
  // A visitor who picks GitHub before the page has loaded must not be sent back to the sample.
  await page.route("**/sample.json", async (route) => {
    await page.locator("[name=graph][value=github]").check();
    await route.continue();
  }, { times: 1 });
  await page.reload();
  await says("Checked in your browser");
  assert.ok(await page.locator("[name=graph][value=github]").isChecked());

  // The sample is coloured at once, and the browser reaches the command-line tool's result.
  await page.reload();
  await sentence("Outage 7 affected").waitFor();
  await says("the same result as the command-line tool");
  await pressed("Update 12 caused"); // the longest chain
  await sentence("30 minutes").click();
  assert.match(await page.locator("#proof").textContent(), /Contradicted30 minutes is not the new value \(15 minutes\)\. The rest/);
  assert.equal(await page.locator("#facts mark").first().textContent(), "15 minutes");
  assert.deepEqual(await colours("nobody had"), ["yes: Update 12 cut the time to pay from 10 minutes to 1 minute, and", "unsure: nobody had tested", "yes: it."]);
  assert.deepEqual(await colours("30 minutes"), ["none: Update 15 fixed Outage 7 by raising the time to pay to", "no: 30 minutes", "none: ."]);
  const score = await page.locator("#percent").textContent();

  // Remove a link: the picture stays, the page says what lost its proof, and one press undoes it.
  await sentence("Update 12 caused").press("Enter");
  assert.match(await page.locator("#verdict").textContent(), /Partly proved.*no record says “caused”/);
  const boxes = await page.locator("#graph .node").count();
  assert.equal(boxes, 4);
  await link("Remove the link: Update 12 modified time to pay").press("Enter");
  await says("Checked again without that link");
  assert.equal(await page.locator("#graph .node").count(), boxes, "the picture must not vanish");
  assert.equal(await page.locator("#graph .wire.cut").count(), 1);
  assert.match(await page.locator("#broke").textContent(), /Update 12 modified time to pay”, 2 sentences change:.*is now not on record/);
  assert.match(await page.locator("#verdict").textContent(), /Not on record.*No record links/);
  assert.equal(await page.locator(".sentence.changed").count(), 2);
  assert.notEqual(await page.locator("#percent").textContent(), score);
  await page.getByRole("button", { name: "Put it back" }).click();
  await says("back, and so is the result");
  assert.equal(await page.locator("#graph .wire.cut, .sentence.changed").count(), 0);
  assert.equal(await page.locator("#percent").textContent(), score);
  await link("Remove the link: payment page reads time to pay").click();
  await says("Checked again without that link");
  await link("Put back the link: payment page reads time to pay").click(); // the picture undoes it too
  await says("back, and so is the result");

  // Change a fact: the sentence loses its proof here, and each checker's recorded answer is shown.
  const rows = page.locator("#checkers tr");
  assert.equal(await rows.count(), 5);
  assert.equal(await page.locator("#true-report .report-yes").count(), 5, "the report must start out true");
  const buttons = page.locator("#changes button");
  for (const button of await buttons.all()) {
    await button.click();
    await page.locator("#ours", { hasText: /FactCov, just now in your browser: (contradicted|not on record|partly proved|not checked)/ }).waitFor();
    assert.equal(await page.locator("#changes [aria-pressed=true]").count(), 1);
    assert.equal(await page.locator("#true-report .hit").count(), 1);
    assert.equal(await page.locator("#true-report > span:not(.hit) > .report-no").count(), 0, "only one sentence becomes untrue");
    for (const cell of await rows.locator("td:nth-child(2)").allTextContents()) assert.match(cell, /^(Noticed|Missed it|Rejected the true one too)$/);
  }
  assert.match(await page.locator("#ours").textContent(), /Of the five checks below, \d noticed\.$/);
  await buttons.last().click(); // a second press puts the fact back
  assert.equal(await page.locator("#changes [aria-pressed=true], #true-report .hit").count(), 0);
  assert.equal(await page.locator("#true-report .report-yes").count(), 5);
  await buttons.last().click();
  await page.locator("#ours", { hasText: "just now in your browser" }).waitFor();
  assert.match(await buttons.first().textContent(), /Outage 7 started2026-11-27 → 2026-11-24$/);
  assert.match(await buttons.nth(1).textContent(), /Outage 7 started18:00 UTC → 17:23 UTC$/);
  await page.locator("#h-true").evaluate((h) => new Promise((done) => setTimeout(() => done(h), 600)));
  assert.ok(await page.locator("#ours").evaluate((e) => e.getBoundingClientRect().top < innerHeight), "the result must be in view");
  for (const table of await page.locator(".scroll").all())
    assert.ok(await table.evaluate((t) => t.scrollWidth <= t.clientWidth), "a table must not hide a column");
  assert.equal(await page.locator("#percent").textContent(), score, "the report above stays as it was");

  // A sentence that is wrong either way still says that its result changed.
  await sentence("30 minutes").click();
  await link("Remove the link: Outage 7 resolved by Update 15").click();
  await says("Checked again without that link");
  assert.match(await page.locator("#broke").textContent(), /one sentence changes:.*30 minutes.*is now not on record/);
  await link("Remove the link: Update 15 modified time to pay").click();
  await says("Checked again without those links");
  await page.getByRole("button", { name: "Put them back" }).click();
  await says("back, and so is the result");

  // Every sentence can be explained, whatever its result.
  for (const s of await page.locator(".sentence").all()) {
    await s.click();
    assert.equal(await page.locator("#said").textContent(), await s.textContent());
  }

  // A pasted report, with markup that must stay text.
  const paste = async (text) => {
    await page.click("#edit");
    await page.fill("#draft", text);
    await page.click("#editor button[type=submit]");
  };
  await page.click("#edit");
  const shade = await page.locator("#editor .go").evaluate((b) => [getComputedStyle(b).color, getComputedStyle(b).backgroundColor]);
  assert.deepEqual(shade, ["rgb(255, 255, 255)", "rgb(18, 24, 31)"], "the button must be readable");
  await page.fill("#draft", "");
  await page.click("#editor .go");
  await says("There is nothing to check yet");
  await page.fill("#draft", "half a report");
  await page.click("#cancel");
  await page.click("#edit");
  assert.equal(await page.inputValue("#draft"), "half a report", "cancel keeps what was typed");
  await page.click("#cancel");
  await paste("# Outage\n\n- Leo wrote Update 12, a small change.\n- Update 15 resolved Outage 7.\n- <b>Outage 7</b> was bad.");
  await says("Checked in your browser");
  assert.deepEqual(await colours("small change"), ["no: Leo wrote", "none: Update 12, a small change."]);
  assert.deepEqual(await colours("Update 15 resolved"), ["yes: Update 15 resolved Outage 7."]);
  assert.match(await page.locator("#report").textContent(), /# Outage\n\n- Leo wrote.*<b>Outage 7<\/b> was bad/s);
  await sentence("# Outage").click();
  assert.match(await page.locator("#proof").textContent(), /Not checkedNames no record/);
  assert.ok(await page.locator("#evidence").isHidden());
  await paste("Outage 7 affected the payment page. The outage is still open.");
  await says("Checked in your browser");
  await sentence("The outage is still open").click();
  assert.match(await page.locator("#proof").textContent(), /says resolved\..*“The outage” was read as Outage 7\./);
  assert.deepEqual(await page.locator("#facts mark").allTextContents(), ["resolved"]);
  await paste("The weather was nice.");
  await says("No sentence is about the invented shop");
  await paste("https://example.com/report");
  await says("That is a link");
  await page.click("#cancel");
  await page.click("#edit");
  await page.click("#reset");
  await says("the same result as the command-line tool");
  await page.click("#all-size");
  await page.locator("#all-list li").nth(9).waitFor();
  assert.equal(await page.locator("#all-list li").count(), 10);

  // The visitor's own incidents: the example, other ones, a line that cannot be read, and a prompt.
  await page.click("#mine");
  assert.ok(await page.locator("[name=graph][value=own]").isChecked());
  await page.click("#editor .go");
  await says("Checked in your browser");
  assert.deepEqual(await colours("removing"), ["yes: PR 412 caused INC-42 by", "unsure: removing a password check", "yes: ."]);
  assert.deepEqual((await colours("13:00")).slice(1, 2), ["no: 13:00 UTC"]);
  await sentence("affected Login").click();
  assert.match(await page.locator("#facts").textContent(), /INC-42 incident“Customers could not log in”/);
  await page.click("#edit");
  await page.fill("#records", "OPS-9: Slow search\nstarted: yesterday");
  await page.fill("#draft", "OPS-9 affected Search. OPS-9 is resolved.");
  await page.click("#editor .go");
  await says("Line 2 of the records, “started: yesterday”: write a time as");
  assert.equal(await page.inputValue("#records"), "OPS-9: Slow search\nstarted: yesterday", "an error keeps what was typed");
  await page.fill("#records", "OPS-9: Slow search\nstatus: monitoring\nservices: Search");
  await page.click("#editor .go");
  await says("Checked in your browser");
  assert.deepEqual(await colours("affected Search"), ["yes: OPS-9 affected Search."]);
  assert.deepEqual(await colours("is resolved"), ["none: OPS-9", "no: is resolved", "none: ."]);
  await page.click("#edit");
  await page.fill("#draft", "The weather was nice.");
  await page.click("#editor .go");
  await says("such as “OPS-9”");
  await page.context().grantPermissions(["clipboard-read", "clipboard-write"]);
  await page.click("#edit");
  await page.click("#prompt");
  await says("Copied. Paste it into any AI");
  assert.match(await page.evaluate(() => navigator.clipboard.readText()), /call the incident OPS-9, never[^]*Records:\n\nOPS-9: Slow search\nstatus: monitoring/);
  await page.click("#reset");
  assert.match(await page.inputValue("#records"), /^INC-42\n/);

  // A real repository: the saved copy, then one named by the visitor, then the two refusals.
  await page.locator("[name=graph][value=github]").check();
  await says("Checked in your browser");
  assert.match(await page.locator("#about").textContent(), /mistakes put in.*saved on/);
  const build = async (name) => {
    await page.fill("#repo-name", name);
    await page.press("#repo-name", "Enter");
  };
  await build("https://github.com/acme/widgets/issues");
  await page.locator("#about", { hasText: "acme/widgets: 2 issues, 1 pull requests, 2 people, 1 files, read from GitHub just now" }).waitFor();
  assert.deepEqual(await colours("PR 8 resolved issue 7"), ["yes: PR 8 resolved issue 7."]);
  assert.deepEqual(await colours("same day"), ["yes: @bob wrote PR 8, and it was", "unsure: released the same day", "yes: ."]);
  assert.deepEqual(await colours("still open"), ["none: Issue 7", "no: is still open", "none: ."]);
  await sentence("PR 8 resolved issue 7").click();
  assert.match(await page.locator("#facts").textContent(), /<b>empty<\/b> input \(N1\)/, "a title is shown as text");
  assert.equal(await page.locator('#facts a[href="https://github.com/acme/widgets/issues/7"]').count(), 1);
  await build("acme/none");
  await says("GitHub has no public repository with that name");
  await build("busy/repo");
  await says("free hourly limit for your network is used up");
  await paste("@bob wrote pr-8.");
  await says("Checked in your browser");
  assert.deepEqual(await colours("@bob"), ["yes: @bob wrote pr-8."], "the last repository is still there");
  // A fact changed while the checker loads is checked later, and the sample is still compared.
  await page.route("**/engine/factcov.zip", async (route) => { await new Promise((r) => setTimeout(r, 1500)); await route.continue(); }, { times: 1 });
  await page.reload();
  await page.locator("#changes button").first().click();
  await page.locator("#ours", { hasText: "still loading" }).waitFor();
  assert.equal(await page.locator("#true-report .hit .report-yes").count(), 0, "not proved until it is checked");
  await page.locator("#ours", { hasText: "just now in your browser" }).waitFor({ timeout: 40_000 });
  await says("the same result as the command-line tool");
  // The report above does not need the new part.
  await page.route("**/facts.json", (route) => route.fulfill({ status: 200, body: "broken" }), { times: 1 });
  await page.reload();
  await says("the same result as the command-line tool");
  assert.ok(await page.locator("#change").isHidden());
  // What is typed while the checker loads is kept, and the sample's own message does not appear.
  await page.route("**/engine/factcov.zip", async (route) => { await new Promise((r) => setTimeout(r, 1500)); await route.continue(); }, { times: 1 });
  await page.reload();
  await page.click("#edit");
  await page.fill("#draft", "Update 20 caused Outage 8.");
  await says("Checked again in your browser");
  assert.equal(await page.inputValue("#draft"), "Update 20 caused Outage 8.");
  await page.click("#editor .go");
  await says("Checked in your browser");
  assert.deepEqual(await colours("Update 20"), ["yes: Update 20 caused Outage 8."]);

  const wide = await page.evaluate(() => document.documentElement.scrollWidth - innerWidth);
  assert.ok(wide <= 0, `the page scrolls sideways by ${wide}px at ${width}px`);
  assert.deepEqual(problems, []);
  if (process.env.SHOTS) {
    await page.reload();
    await says("the same result as the command-line tool");
  }
  if (process.env.SHOTS) await page.screenshot({ path: `${process.env.SHOTS}/site-${width}.png`, fullPage: true });
  await page.close();
  console.log(`${width}px wide: ok`);
}
await browser.close();
