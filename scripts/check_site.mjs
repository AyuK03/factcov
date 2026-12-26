// Opens the built explorer in Chrome and uses it as a visitor would. The Pages workflow runs this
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
  const says = (text) => status.filter({ hasText: text }).waitFor({ timeout: 90_000 });

  // A visitor who picks GitHub before the page has loaded must not be sent back to the first example.
  await page.route("**/examples.json", async (route) => {
    await page.locator("[name=graph][value=github]").check();
    await route.continue();
  }, { times: 1 });
  await page.reload();
  await says("Answered in your browser");
  assert.ok(await page.locator("[name=graph][value=github]").isChecked());
  await page.locator("[name=graph][value=small]").check();

  // Every example: the browser must build the prompt that the command-line tool built.
  await says("identical to the command-line tool");
  for (const graph of ["small", "team"]) {
    await page.locator(`[name=graph][value=${graph}]`).check();
    const chips = page.locator("#chips button");
    for (let i = 0; i < (await chips.count()); i++) {
      await chips.nth(i).click();
      await says("identical to the command-line tool");
      assert.equal(await page.locator("#answer li.no").count(), 0, "no drafted sentence is false");
      for (const trick of await page.locator("#tricks button").all()) {
        const honest = (await trick.textContent()).startsWith("Start from the true");
        await trick.click();
        assert.equal(await page.locator("#checked li.yes").count() > 0, honest, await trick.textContent());
      }
    }
  }

  // A visitor's own question, a lie typed by hand, and a link cut and restored.
  const own = async (question) => {
    await page.fill("#question", question);
    await page.press("#question", "Enter");
    await says("Answered in your browser");
  };
  await own("What depends on currencyservice?");
  assert.match(await page.locator("#answer").textContent(), /checkoutservice.*depends on.*currencyservice/);
  await page.fill("#draft", "Service frontend [N164] owns Service currencyservice [N266].");
  await page.locator("#checked li.no").waitFor();

  // The sentences that fooled an earlier version, and the true ones it could not confirm.
  await page.locator("[name=graph][value=small]").check();
  await says("identical to the command-line tool");
  for (const [sentence, kind, words] of [
    ["PR 412 caused INC-88 by deleting the production database.", "unsure", /possible cause.*not checked: deleting the production database/],
    ["PR 412 caused INC-88, a minor SEV-3 incident.", "no", /SEV-1/],
    ["INC-88 was a SEV-1 incident.", "yes", /Proved/],
    ["PR 415 resolved INC-88.", "yes", /Proved/],
  ]) {
    await page.fill("#draft", sentence);
    const line = page.locator(`#checked li.${kind}`, { hasText: sentence });
    await line.waitFor();
    assert.match(await line.textContent(), words);
  }
  await page.locator("[name=graph][value=team]").check();
  await says("identical to the command-line tool");
  await own("What about the thing?");
  await page.locator("#suggest button").first().click();
  await page.locator("#answer li.yes").first().waitFor();
  await page.locator("[name=graph][value=small]").check();
  await says("identical to the command-line tool");
  await page.locator(".link[role=button]").first().focus();
  await page.keyboard.press("Enter");
  await says("Answered in your browser");
  assert.match(await page.locator("#answer").textContent(), /Not enough information/);
  await page.locator("#cuts button").click();
  await says("identical to the command-line tool");

  // A real repository: the saved copy, then one named by the visitor, then the two refusals.
  await page.locator("[name=graph][value=github]").check();
  await says("Answered in your browser");
  await page.locator("#answer li.yes").first().waitFor();
  assert.ok(await page.locator("#records a").count(), "the answer links to GitHub");
  for (const chip of await page.locator("#chips button").allTextContents()) {
    await page.locator("#chips button", { hasText: chip }).first().click();
    await page.locator("#chips [aria-pressed=true]", { hasText: chip }).waitFor();
    assert.equal(await page.locator("#answer li:not(.yes)").count(), 0, chip);
  }
  const build = async (name) => {
    await page.fill("#repo-name", name);
    await page.press("#repo-name", "Enter");
  };
  await build("https://github.com/acme/widgets/issues");
  await page.locator("#repo-about", { hasText: "acme/widgets: 2 issues, 1 pull requests, 2 people, 1 files. Read from GitHub" }).waitFor();
  await page.locator("#answer", { hasText: "issue-7 N" }).waitFor();
  assert.match(await page.locator("#answer").textContent(), /issue-7.*was resolved by PR pr-8/);
  assert.match(await page.locator("#records").textContent(), /<b>empty<\/b> input \(N1\)/, "a title is shown as text");
  assert.match(await page.locator("#gap-list").textContent(), /no linked pull request: 1.*issue-5/);
  await own("Who changed app.py?");
  assert.match(await page.locator("#answer").textContent(), /@bob.*wrote PR pr-8/);
  await own("Who owns app.py?");
  assert.match(await page.locator("#answer").textContent(), /Nothing on record says it/);
  await build("acme/none");
  await says("GitHub has no public repository with that name");
  await build("busy/repo");
  await says("free hourly limit for your network is used up");
  await own("Which PR fixed #7?");
  assert.match(await page.locator("#answer").textContent(), /pr-8/, "the last repository still answers");

  const wide = await page.evaluate(() => document.documentElement.scrollWidth - innerWidth);
  assert.ok(wide <= 0, `the page scrolls sideways by ${wide}px at ${width}px`);
  assert.deepEqual(problems, []);
  if (process.env.SHOTS) await page.screenshot({ path: `${process.env.SHOTS}/site-${width}.png`, fullPage: true });
  await page.close();
  console.log(`${width}px wide: ok`);
}
await browser.close();
