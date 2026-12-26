// Opens the built explorer in Chrome and uses it as a visitor would. The Pages workflow runs this
// before it publishes.   node scripts/check_site.mjs [address]
import assert from "node:assert/strict";
import { chromium } from "playwright-core";

const address = process.argv[2] ?? "http://127.0.0.1:8765/";
const browser = await chromium.launch({ channel: "chrome" });

for (const width of [1280, 375]) {
  const page = await browser.newPage({ viewport: { width, height: 900 } });
  const problems = [];
  page.on("pageerror", (error) => problems.push(error.message));
  page.on("console", (line) => line.type() === "error" && problems.push(line.text()));
  await page.goto(address);
  const status = page.locator("#engine");
  const says = (text) => status.filter({ hasText: text }).waitFor({ timeout: 90_000 });

  // Every example: the browser must build the prompt that the command-line tool built.
  await says("identical to the command-line tool");
  for (const graph of ["small", "team"]) {
    await page.locator(`[name=graph][value=${graph}]`).check();
    const chips = page.locator("#chips button");
    for (let i = 0; i < (await chips.count()); i++) {
      await chips.nth(i).click();
      await says("identical to the command-line tool");
      assert.equal(await page.locator("#answer li:not(.yes)").count(), 0, "every drafted sentence is backed");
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

  const wide = await page.evaluate(() => document.documentElement.scrollWidth - innerWidth);
  assert.ok(wide <= 0, `the page scrolls sideways by ${wide}px at ${width}px`);
  assert.deepEqual(problems, []);
  if (process.env.SHOTS) await page.screenshot({ path: `${process.env.SHOTS}/site-${width}.png`, fullPage: true });
  await page.close();
  console.log(`${width}px wide: ok`);
}
await browser.close();
