// Exercise actual map fallback and retry controls with isolated provider fixtures.
const assert = require('node:assert/strict');
const {readFileSync} = require('node:fs');
const path = require('node:path');
const {chromium} = require('playwright-core');

const source = process.env.TERRASCOPE_TEST_URL || 'http://127.0.0.1:8000';
const tile = readFileSync(path.join(__dirname, '..', 'frontend', 'assets', 'philippine-patches', 'Forest.png'));

(async () => {
  const browser = await chromium.launch({channel:process.env.TERRASCOPE_TEST_BROWSER || 'msedge'});
  try {
    const context = await browser.newContext({viewport:{width:1280,height:900}});
    let esriStatus = 429;
    let esriRequests = 0;
    let osmRequests = 0;
    await context.route('**/*', route => {
      const url = new URL(route.request().url());
      if (url.origin === source && url.pathname === '/esri-config.js') {
        return route.fulfill({contentType:'text/javascript',body:"window.TERRASCOPE_WORLD_IMAGERY_KEY='fixture-only';"});
      }
      if (url.origin === source) return route.continue();
      if (url.hostname === 'ibasemaps-api.arcgis.com') {
        esriRequests++;
        return route.fulfill({status:esriStatus,contentType:'image/png',body:esriStatus === 200 ? tile : ''});
      }
      if (url.hostname === 'gibs.earthdata.nasa.gov') return route.fulfill({contentType:'image/png',body:tile});
      if (url.hostname === 'tile.openstreetmap.org') {
        osmRequests++;
        return route.fulfill({status:503,body:''});
      }
      return route.abort();
    });
    const page = await context.newPage();
    await page.goto(`${source}/#explorer`);
    await page.getByText('Esri imagery could not load. Showing NASA imagery.', {exact:true}).waitFor();
    assert.ok(esriRequests > 0);
    assert.match(await page.locator('[data-map-subtitle]').innerText(),/NASA Blue Marble/);
    esriStatus = 200;
    await page.getByRole('button',{name:'Retry imagery',exact:true}).click();
    await page.waitForFunction(() => !document.querySelector('[data-map-subtitle]')?.textContent.includes('NASA') &&
      Array.from(document.querySelectorAll('.terrascope-esri-tiles img')).some(img => img.naturalWidth > 0));
    await page.locator('[data-map-action="street"]').click();
    await page.getByText('Basemap imagery is temporarily unavailable. Country outlines are available.',{exact:true}).waitFor();
    assert.ok(osmRequests > 0);
    await context.close();
    console.log('Esri quota fallback to NASA, imagery retry, and OpenStreetMap outage behavior passed.');
  } finally {
    await browser.close();
  }
})().catch(error => { console.error(error.stack); process.exitCode = 1; });
