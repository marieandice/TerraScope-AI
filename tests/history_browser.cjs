// Run against a running TerraScope site with node tests/history_browser.cjs.
const assert = require('node:assert/strict');
const fs = require('node:fs/promises');
const os = require('node:os');
const path = require('node:path');
const { chromium } = require('playwright-core');

const origin = process.env.TERRASCOPE_TEST_URL || 'http://127.0.0.1:8000';
const legacyKey = 'terrascope.analysisHistory.v1';
const initial = Array.from({length: 30}, (_, i) => ({
  id: `analysis-${i + 1}`,
  filename: `Survey ${i + 1}.tif`,
  timestamp: new Date(Date.UTC(2026, 11, 1, 0, 30 - i)).toISOString(),
  predicted_class: 'Forest',
  model_name: 'Fixture model',
  confidence: .82,
}));
initial[27].map_patches = [{row: 0, column: 0, predicted_class: 'Forest', confidence: .82, geographic_footprint: {
  type: 'Polygon', coordinates: [[[121, 14], [121.01, 14], [121.01, 14.01], [121, 14.01], [121, 14]]],
}}];

async function openBrowser(profile) {
  const context = await chromium.launchPersistentContext(profile, {
    channel: process.env.TERRASCOPE_TEST_BROWSER || 'msedge', headless: true, viewport: {width: 1440, height: 900},
  });
  await context.route('**/*', route => route.request().url().startsWith(origin + '/') ? route.continue() : route.abort());
  return context;
}

async function check(profile) {
  const context = await openBrowser(profile);
  const errors = [];
  const at = (page, text) => page.getByText(text, {exact: true}).waitFor();
  try {
    await context.route('**/history-fixture', route => route.fulfill({contentType: 'text/html', body: '<!doctype html><title>Test fixture</title>'}));
    const page = context.pages()[0];
    page.on('pageerror', error => errors.push(error.message));
    await page.goto(`${origin}/history-fixture`);
    await page.evaluate(({key, entries}) => localStorage.setItem(key, JSON.stringify(entries)), {key: legacyKey, entries: initial});
    await page.goto(`${origin}/#history`);
    await at(page, '30 of 100 analyses saved');
    assert.equal(await page.evaluate(key => localStorage.getItem(key), legacyKey), null);
    assert.equal(await page.locator('.history-row').count(), 10);
    await page.getByRole('button', {name: 'Next page'}).click();
    await at(page, 'Showing 11–20 of 30 results');
    await page.getByRole('combobox', {name: 'Results per page'}).selectOption('20');
    await at(page, 'Showing 1–20 of 30 results');
    await page.getByRole('combobox', {name: 'Results per page'}).selectOption('50');
    await at(page, 'Showing 1–30 of 30 results');
    await page.reload();
    await at(page, 'Showing 1–10 of 30 results');
    await page.goto(`${origin}/#history/entry-analysis-28`);
    await at(page, 'Showing 21–30 of 30 results');
    const linked = page.locator('#entry-analysis-28.is-target');
    await linked.waitFor();
    for (const [button, extension] of [['Export JSON', '.json'], ['GeoJSON', '.geojson']]) {
      const request = page.waitForEvent('download');
      await linked.getByRole('button', {name: button, exact: true}).click();
      const download = await request;
      assert.ok(download.suggestedFilename().endsWith(extension));
      const data = JSON.parse(await fs.readFile(await download.path(), 'utf8'));
      if (extension === '.geojson') assert.deepEqual(data.features[0].geometry, initial[27].map_patches[0].geographic_footprint);
      else assert.equal(data.confidence, .82);
    }

    // Individual records exceed the old localStorage capacity without trimming imagery metadata.
    await page.evaluate(async () => {
      for (let i = 0; i < 69; i++) {
        await terraHistoryStorage.add({id: `large-${i}`, filename: `Large survey ${i}`, timestamp: new Date().toISOString(),
          thumbnail: 'data:image/png;base64,' + 'a'.repeat(100_000)});
      }
    });
    await page.reload();
    await at(page, '99 of 100 analyses saved');
    await at(page, 'History is nearing its limit.');
    const other = await context.newPage();
    other.on('pageerror', error => errors.push(error.message));
    await other.goto(`${origin}/#history`);
    await at(other, '99 of 100 analyses saved');
    const record = (target, filename) => target.evaluate(filename => recordAnalysis({filename, timestamp: new Date().toISOString()}), filename);
    const [first, second] = await Promise.all([record(page, 'Concurrent A'), record(other, 'Concurrent B')]);
    assert.equal([first, second].filter(entry => entry.session_only).length, 1);
    assert.match((first.session_only ? first : second).historyWarning, /History is full/);
    await at(page, '100 of 100 analyses saved');
    assert.ok(await page.evaluate(async () => (await terraHistoryStorage.list()).some(entry => entry.id === 'analysis-30')));
    await page.getByRole('checkbox', {name: 'Keep new results in this tab only'}).check();
    assert.equal((await record(page, 'Private tab-only analysis')).session_only, true);
    assert.equal(await other.evaluate(async () => (await terraHistoryStorage.list()).some(entry => entry.filename === 'Private tab-only analysis')), false);

    await page.getByRole('checkbox', {name: 'Select all across all pages'}).check();
    await page.getByRole('button', {name: 'Delete selected'}).click();
    await page.getByRole('button', {name: 'Cancel', exact: true}).click();
    await at(page, '100 of 100 analyses saved');
    await page.getByRole('button', {name: 'Delete Survey 28.tif', exact: true}).click();
    await page.getByRole('button', {name: 'Delete 1 analysis', exact: true}).click();
    await at(page, '99 of 100 analyses saved');
    await at(other, '99 of 100 analyses saved');
    assert.deepEqual(errors, []);
  } finally { await context.close(); }

  const reopened = await openBrowser(profile);
  try {
    const page = reopened.pages()[0];
    await page.goto(`${origin}/#history`);
    await at(page, '99 of 100 analyses saved');
    const records = await page.evaluate(() => terraHistoryStorage.list());
    assert.equal(records.length, 99);
    assert.equal(records.some(entry => entry.session_only || entry.id === 'analysis-28'), false);
    assert.equal(records.find(entry => entry.id === 'large-3').thumbnail.length, 100_022);
    await page.setViewportSize({width: 390, height: 720});
    assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1));
  } finally { await reopened.close(); }
}

(async () => {
  const profile = await fs.mkdtemp(path.join(os.tmpdir(), 'terrascope-history-browser-'));
  try {
    await check(profile);
    console.log('History checks passed for migration, pagination, exports, concurrent capacity, tab-only results, deletion, browser reopen, and mobile layout.');
  } finally { await fs.rm(profile, {recursive: true, force: true, maxRetries: 5, retryDelay: 100}); }
})().catch(error => { console.error(error); process.exitCode = 1; });
