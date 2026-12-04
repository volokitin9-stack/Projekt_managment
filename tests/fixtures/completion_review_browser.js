"use strict";
// Drives the real dashboard in a real (headless) browser against an already-running Штурман server,
// to verify the "Проверка сданных проектов" block actually renders - not just that the API responds.
// Invoked by tests/test_completion_review_frontend.py via subprocess; prints one JSON object to
// stdout describing what it observed, so the Python test can make its own assertions with clear
// failure messages (this script itself does not decide pass/fail).
//
// cdnjs.cloudflare.com (the d3.js CDN the board's tree view loads from) is blocked from this
// sandbox's outbound network, which would otherwise throw a ReferenceError at the top of the page's
// single big inline <script> the moment it touches `d3`, before it even reaches the code that wires
// up any button - including ones unrelated to this test. A minimal stand-in (same idea as a test
// stub for any unavailable external dependency) is injected before navigation purely so the rest of
// the page's own script can run; nothing in this script exercises tree rendering itself.
//
// IMPORTANT: clicks below use Playwright's page.click()/page.check(), which dispatch real pointer
// events (mousedown moves focus, same as an actual user click) - NOT page.evaluate(() => el.click()),
// whose synthetic .click() call does NOT move DOM focus the way a real click does. That distinction
// matters a great deal for this specific bug: it is a focus-preservation guard in the app's own
// render function reacting to which element currently has focus, so a test that does not genuinely
// focus the clicked button (as a real user's click does) would never exercise it at all.
const { chromium } = require("playwright");

const D3_STUB = `
(function(){
  function chain(){
    return new Proxy(function(){}, {
      get: function(t, p){
        if (p === "then" || typeof p === "symbol") return undefined;
        return chain();
      },
      apply: function(){ return chain(); }
    });
  }
  window.d3 = chain();
})();
`;

async function main() {
  const url = process.argv[2];
  const scenario = process.argv[3] || "happy_path";
  const result = { scenario, steps: {} };

  const browser = await chromium.launch();
  const page = await browser.newPage();
  const consoleErrors = [];
  page.on("pageerror", (err) => consoleErrors.push(err.message));
  await page.addInitScript(D3_STUB);

  if (scenario === "api_error") {
    await page.route("**/api/plan-source/completion-review", (route) => {
      route.fulfill({ status: 500, contentType: "application/json", body: JSON.stringify({ error: "forced test failure" }) });
    });
  }

  await page.goto(url);
  await page.click("#tabEngBtn");
  await page.click('.eng-subtab[data-subview="import"]');
  await page.waitForSelector('[data-action="eng-completion-load"]');
  await page.click('[data-action="eng-completion-load"]');

  // engImportHtml() concatenates several ".eng-panel" blocks (file source, this one, the plan-upload
  // form, ...) - always pick out the "Проверка сданных проектов" one specifically, never the first
  // ".eng-panel" on the page.
  const completionPanelText = () => page.$$eval(".eng-panel", (panels) => {
    const p = panels.find((el) => el.textContent.indexOf("Проверка сданных проектов") !== -1);
    return p ? p.textContent : null;
  });

  if (scenario === "api_error") {
    // No table should ever appear; a message should, in the same panel (not a blank block).
    await page.waitForTimeout(1500);
    result.steps.table_appeared = await page.$(".eng-table") !== null;
    result.steps.panel_text = await completionPanelText();
    result.steps.has_error_text = /ошибка/i.test(result.steps.panel_text || "");
    await browser.close();
    console.log(JSON.stringify(Object.assign(result, { console_errors: consoleErrors })));
    return;
  }

  // happy_path / repeat_click / confirm_flow all start the same way: wait for the first real render.
  await page.waitForSelector(".eng-table", { timeout: 10000 });
  result.steps.first_render_headings = await page.$$eval("h4", (hs) => hs.map((h) => h.textContent));
  result.steps.review_row_count = await page.$$eval(
    'tr .eng-completion-check[data-list="review"]', (els) => els.length);
  result.steps.complete_row_count = await page.$$eval(
    'tr .eng-completion-check[data-list="complete"]', (els) => els.length);
  result.steps.wey_row_present = await page.$eval(
    'input.eng-completion-check[data-id="a0bd7e82-36b8-4bda-ae2f-b4a19322daa2"]', () => true).catch(() => false);
  result.steps.moved_section_text = await page.$$eval("h4", (hs) => {
    const h = hs.find((x) => x.textContent.indexOf("Перенесены") !== -1);
    return h ? h.textContent : null;
  });

  // Search filters down to the control project.
  await page.fill("#engCompletionSearchInput", "WEY 9");
  await page.waitForTimeout(150);
  result.steps.search_filtered_count = await page.$$eval(
    "#engImportView .eng-table tr .eng-completion-check", (els) => els.length);
  await page.fill("#engCompletionSearchInput", "");
  await page.waitForTimeout(150);

  if (scenario === "repeat_click") {
    // The actual regression: click the button again ("Обновить") and confirm the panel still
    // reflects a fresh load, not a silently-stale one.
    await page.click('[data-action="eng-completion-load"]');
    await page.waitForTimeout(600);
    result.steps.table_after_second_click = await page.$(".eng-table") !== null;
    result.steps.review_row_count_after_reload = await page.$$eval(
      'tr .eng-completion-check[data-list="review"]', (els) => els.length);
  }

  if (scenario === "confirm_flow") {
    await page.check('input.eng-completion-check[data-id="a0bd7e82-36b8-4bda-ae2f-b4a19322daa2"]');
    await page.check("#engCompletionAckCheck");
    page.once("dialog", (d) => d.accept());
    await page.click('[data-action="eng-completion-confirm"]');
    await page.waitForFunction(() => {
      const panels = Array.from(document.querySelectorAll(".eng-panel"));
      const p = panels.find((el) => el.textContent.indexOf("Проверка сданных проектов") !== -1);
      return !!p && p.textContent.indexOf("Готово") !== -1;
    }, null, { timeout: 15000 });
    result.steps.wey_row_present_after_confirm = await page.$eval(
      'input.eng-completion-check[data-id="a0bd7e82-36b8-4bda-ae2f-b4a19322daa2"]', () => true).catch(() => false);
    result.steps.panel_text_after_confirm = await completionPanelText();
  }

  await browser.close();
  console.log(JSON.stringify(Object.assign(result, { console_errors: consoleErrors })));
}

main().catch((e) => { console.error(e && e.stack || e); process.exit(1); });
