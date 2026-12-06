// Check phone and tablet dimensions in a desktop browser engine.
const assert = require('node:assert/strict');
const {chromium, webkit} = require('playwright-core');

const origin = process.env.TERRASCOPE_TEST_URL || 'http://127.0.0.1:8000';
const useWebKit = process.argv.includes('--webkit');
const profiles = [
  ['Phone portrait', 390, 844], ['Phone landscape', 844, 390],
  ['Tablet portrait', 820, 1180], ['Tablet landscape', 1180, 820],
];
const pages = [
  ['#dashboard', 'main h1'], ['#explorer', '.explorer-map .leaflet-container, .explorer-map.leaflet-container'],
  ['#analysis', '[data-scanner]'], ['#history', '.history-capacity'], ['#login', '#staff-password'],
];

(async () => {
  const browser = useWebKit ? await webkit.launch() : await chromium.launch({channel:'msedge'});
  try {
    for (const [name, width, height] of profiles) {
      const context = await browser.newContext({isMobile:true,hasTouch:true,viewport:{width,height}});
      try {
        await context.route('**/*', route => route.request().url().startsWith(`${origin}/`) ? route.continue() : route.abort());
        const page = await context.newPage();
        for (const [hash, selector] of pages) {
          await page.goto(origin + '/' + hash);
          await page.locator(selector).first().waitFor({timeout:15000});
          const size = await page.evaluate(() => ({content:document.documentElement.scrollWidth, viewport:innerWidth}));
          assert.ok(size.content <= size.viewport + 1, `${name} ${hash} exceeds its viewport: ${JSON.stringify(size)}`);
        }
        const password = page.locator('#staff-password');
        await password.tap();
        assert.equal(await password.inputValue(), '');
        await password.fill('synthetic-local-input');
        assert.equal(await password.inputValue(), 'synthetic-local-input');
        console.log(`${name} (${width} x ${height}), five routes and password input passed.`);
      } finally {
        await context.close();
      }
    }
  } finally {
    await browser.close();
  }
})().catch(error => { console.error(error.stack); process.exitCode = 1; });
