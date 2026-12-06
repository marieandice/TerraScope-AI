const assert = require('node:assert/strict');
const fs = require('node:fs/promises');
const path = require('node:path');
const { chromium } = require('playwright-core');

async function signIn(page, username, secret) {
  await page.getByRole('textbox', {name:'Email or username'}).fill(username);
  await page.locator('#staff-password').focus();
  await page.locator('#staff-password').fill(secret);
  await page.getByRole('button', {name:'Sign In', exact:true}).click();
  await page.locator('.staff-nav-profile summary').waitFor();
}

async function checkProfile(page, origin, username, secret, role) {
  const profilePhoto = page.locator('.staff-profile-avatar img');
  const topPhoto = page.locator('.staff-nav-profile summary img');
  const menu = page.locator('.staff-nav-profile summary');
  const fixture = name => path.join(__dirname, '..', 'frontend', 'assets', 'philippine-patches', name + '.png');
  await page.goto(`${origin}/#profile`);
  await page.getByRole('heading', {name:'Profile Settings', exact:true}).waitFor();
  assert.equal(await page.getByLabel('Username', {exact:true}).inputValue(), username);
  assert.equal(await page.getByLabel('Email address', {exact:true}).getAttribute('readonly'), '');
  assert.equal(await page.getByLabel('Account role', {exact:true}).inputValue(), role);
  assert.equal(await page.getByText('Last login', {exact:true}).locator('+ dd').innerText() === 'No login recorded', false);
  assert.equal(await page.locator('.staff-profile-avatar').innerText(), 'BT');
  assert.equal(await page.getByRole('button', {name:'Save Changes'}).isEnabled(), false);
  await page.getByLabel('Display name', {exact:true}).fill(`Updated ${role}`);
  await page.getByRole('button', {name:'Save Changes'}).click();
  await page.getByRole('heading', {name:`Updated ${role}`}).waitFor();
  assert.equal(await page.getByRole('button', {name:'Save Changes'}).isEnabled(), false);
  assert.equal(await page.locator('.staff-profile-avatar').innerText(), role === 'Administrator' ? 'UA' : 'UR');

  const dialog = page.getByRole('dialog', {name:'Profile Photo'});
  await page.getByRole('button', {name:'Edit profile photo'}).click();
  const choose = dialog.getByLabel('Choose a photo');
  await choose.setInputFiles({name:'large.png', mimeType:'image/png', buffer:Buffer.alloc(5 * 1024 ** 2 + 1)});
  await dialog.getByText('Choose a profile photo of 5 MB or less.').waitFor();
  assert.equal(await dialog.getByRole('button', {name:'Save Photo'}).isEnabled(), false);
  await choose.setInputFiles(fixture('Cropland'));
  const crop = dialog.getByRole('group', {name:'Reposition profile photo'});
  await crop.waitFor();
  const zoom = dialog.getByRole('slider', {name:'Zoom'});
  await zoom.fill('2.5');
  const left = await crop.locator('img').evaluate(img => img.style.left);
  await crop.press('ArrowRight');
  assert.notEqual(await crop.locator('img').evaluate(img => img.style.left), left);
  await dialog.getByRole('button', {name:'Save Photo'}).click();
  await dialog.waitFor({state:'hidden'});
  await page.waitForFunction(() => document.querySelector('.staff-profile-avatar img')?.naturalWidth === 256);
  const firstPhoto = await profilePhoto.getAttribute('src');
  assert.equal(await topPhoto.getAttribute('src'), firstPhoto);
  await menu.click();
  assert.equal(await page.locator('.staff-dropdown-identity img').getAttribute('src'), firstPhoto);
  await menu.click();

  await page.reload();
  await profilePhoto.waitFor();
  assert.equal(await profilePhoto.getAttribute('src'), firstPhoto);
  await page.getByRole('button', {name:'Change Photo'}).click();
  await choose.setInputFiles(fixture('Forest'));
  await crop.waitFor();
  await dialog.getByRole('button', {name:'Save Photo'}).click();
  await dialog.waitFor({state:'hidden'});
  await page.waitForFunction(previous => document.querySelector('.staff-profile-avatar img')?.getAttribute('src') !== previous, firstPhoto);
  const secondPhoto = await profilePhoto.getAttribute('src');
  assert.equal(await topPhoto.getAttribute('src'), secondPhoto);

  await menu.click();
  await page.getByRole('button', {name:'Log out'}).click();
  await page.getByRole('heading', {name:'Sign in to TerraScope AI'}).waitFor();
  assert.equal(new URL(page.url()).hash, '#login');
  await signIn(page, username, secret);
  await page.goto(`${origin}/#profile`);
  await profilePhoto.waitFor();
  assert.equal(await profilePhoto.getAttribute('src'), secondPhoto);
  await page.getByRole('button', {name:'Remove Photo'}).click();
  const remove = page.getByRole('dialog', {name:'Remove profile photo?'});
  await checkCenteredDialog(remove);
  await remove.getByRole('button', {name:'Cancel',exact:true}).click();
  assert.equal(await profilePhoto.getAttribute('src'), secondPhoto);
  await page.getByRole('button', {name:'Remove Photo'}).click();
  await remove.getByRole('button', {name:'Remove Photo',exact:true}).click();
  await page.getByRole('button', {name:'Upload Photo'}).waitFor();
  assert.equal(await profilePhoto.count(), 0);
  assert.equal(await topPhoto.count(), 0);
  await page.reload();
  await page.getByRole('button', {name:'Upload Photo'}).waitFor();
  assert.equal(await profilePhoto.count(), 0);

  const current = page.getByLabel('Current password', {exact:true});
  const next = page.getByLabel('New password', {exact:true});
  const confirmation = page.getByLabel('Confirm new password', {exact:true});
  for (const field of [current, next, confirmation]) assert.equal(await field.inputValue(), '');
  await page.getByRole('button', {name:'Show current password'}).click();
  assert.equal(await current.getAttribute('type'), 'text');
  await page.getByRole('button', {name:'Hide current password'}).click();
  await current.focus();
  await current.fill('incorrect-fixture-password');
  const newSecret = process.env.TERRASCOPE_TEST_UPDATED_PASSWORD;
  await next.focus();
  await next.fill(newSecret);
  await page.getByText('Strong', {exact:true}).waitFor();
  await confirmation.focus();
  await confirmation.fill('mismatched-fixture-password');
  await page.getByRole('button', {name:'Update Password'}).click();
  assert.equal(await confirmation.evaluate(input => input.validationMessage), 'The new passwords must match.');
  await confirmation.fill(newSecret);
  await page.getByRole('button', {name:'Update Password'}).click();
  await page.getByText('The current password is incorrect.').waitFor();
  await current.fill(secret);
  await page.getByRole('button', {name:'Update Password'}).click();
  await page.getByText('Password changed. Sign in with your new password.').waitFor();
  await signIn(page, username, newSecret);
  await page.goto(`${origin}/#profile`);
  await page.getByRole('heading', {name:`Updated ${role}`}).waitFor();
  assert.equal(await current.inputValue(), '');
  const dimensions = await page.locator('body').evaluate(body => ({
    content: body.scrollWidth, viewport: body.clientWidth,
    overflow: [...document.querySelectorAll('main *, .topbar *')].filter(el => {
      const rect = el.getBoundingClientRect();
      return rect.width && rect.right > body.clientWidth + 1;
    }).slice(0, 8).map(el => el.id || el.className),
  }));
  assert.ok(dimensions.content <= dimensions.viewport + 1, `${role} profile overflow at ${dimensions.viewport}px: ${JSON.stringify(dimensions)}`);
  assert.ok(await page.locator('.staff-profile').evaluate(profile => {
    const content = profile.getBoundingClientRect(), workspace = profile.closest('main').getBoundingClientRect();
    return Math.abs((content.left + content.right) - (workspace.left + workspace.right)) <= 2;
  }), 'Profile is centered within the workspace');
}

async function checkCenteredDialog(dialog) {
  await dialog.waitFor();
  assert.ok(await dialog.evaluate(el => {
    const bounds = el.getBoundingClientRect();
    return Math.abs(bounds.left + bounds.right - innerWidth) < 3 &&
      Math.abs(bounds.top + bounds.bottom - innerHeight) < 3 &&
      bounds.left >= 0 && bounds.top >= 0 && bounds.right <= innerWidth && bounds.bottom <= innerHeight;
  }), 'Confirmation is centered and fits the viewport');
}

async function checkReviewerDialogs(admin, origin, browser) {
  const guest = await browser.newContext();
  const applicantName = 'Browser pending applicant';
  let reference;
  try {
    const response = await guest.request.post(origin + '/api/staff/reviewer-registration', {
      headers:{'X-TerraScope-Auth':'1'},
      data:{full_name:applicantName, username:'browser-applicant', email:'browser-applicant@example.test',
        password:'isolated-password-123',confirm_password:'isolated-password-123',reason:'Review imagery in this test.',
        organization:'Browser fixture school',agreed:true},
    });
    assert.equal(response.status(),201);
    reference = (await response.json()).id;
  } finally { await guest.close(); }

  const endpoint = origin + '/api/staff/reviewer-applications/' + reference;
  const status = async () => (await (await admin.request.get(endpoint)).json()).account_status;
  await admin.goto(origin + '/#admin/applications/' + reference);
  const application = admin.getByRole('dialog', {name:applicantName,exact:true});
  const prompt = admin.getByRole('dialog', {name:'Approve researcher application?',exact:true});
  const trigger = application.getByRole('button', {name:'Approve Application',exact:true});
  await trigger.click();
  await checkCenteredDialog(prompt);
  console.log('Reviewer approval uses a centered in-app dialog.');
  assert.equal(await prompt.evaluate(el => getComputedStyle(el).backgroundColor),'rgb(14, 32, 27)');
  assert.equal(await prompt.getByRole('button', {name:'Cancel',exact:true}).evaluate(el => el === document.activeElement),true);
  await admin.keyboard.press('Escape');
  await prompt.waitFor({state:'hidden'});
  assert.equal(await trigger.evaluate(el => el === document.activeElement),true);
  assert.equal(await status(),'PENDING');

  await admin.evaluate(() => { location.hash = '#admin/applications'; });
  await application.waitFor({state:'hidden'});
  await admin.getByRole('button', {name:'Switch to Light Mode'}).click();
  await admin.setViewportSize({width:390,height:680});
  await admin.getByRole('button', {name:'View Application',exact:true}).click();
  await application.getByRole('button', {name:'Reject Application',exact:true}).click();
  await application.getByText('Enter a reason for this decision.',{exact:true}).waitFor();
  assert.equal(await admin.locator('.terra-confirm[open]').count(),0);
  await trigger.click();
  await checkCenteredDialog(prompt);
  assert.equal(await prompt.evaluate(el => getComputedStyle(el).backgroundColor),'rgb(255, 255, 255)');
  const saved = admin.waitForResponse(response => response.url() === endpoint + '/approve');
  await prompt.getByRole('button', {name:'Approve Application',exact:true}).click();
  assert.equal((await saved).status(),200);
  await application.waitFor({state:'hidden'});
  assert.equal(await status(),'APPROVED');

  await admin.goto(origin + '/#admin');
  await admin.getByRole('button', {name:'Reset password',exact:true}).first().click();
  const reset = admin.getByRole('dialog', {name:'Issue a password reset code?'});
  await checkCenteredDialog(reset);
  await reset.getByRole('button', {name:'Cancel',exact:true}).click();
  assert.equal(await admin.getByLabel('One-time reset code').count(),0);
  await admin.getByRole('button', {name:'Switch to Dark Mode'}).click();
}

async function checkMapPinDialog(page, origin) {
  const fixture = name => path.join(__dirname, '..', 'frontend', 'assets', 'philippine-patches', name + '.png');
  await page.goto(origin + '/#analysis/new');
  const upload = page.locator('[data-file]');
  await upload.setInputFiles(fixture('Cropland'));
  await page.getByRole('button',{name:'Run Single-Patch Analysis'}).waitFor();
  await page.locator('[data-location="latitude"]').fill('14.6');
  await page.locator('[data-location="longitude"]').fill('121.0');
  const prompt = page.getByRole('dialog', {name:'Keep the current map pin?'});
  await upload.setInputFiles(fixture('Forest'));
  await checkCenteredDialog(prompt);
  await prompt.getByRole('button',{name:'Keep Map Pin'}).click();
  await page.getByText(/Manual pin retained/).waitFor();
  assert.equal(await page.locator('[data-location="latitude"]').inputValue(),'14.6');
  await upload.setInputFiles(fixture('River'));
  await prompt.getByRole('button',{name:'Clear Map Pin'}).click();
  await page.waitForFunction(() => document.querySelector('[data-location="latitude"]')?.value === '' &&
    document.querySelector('[data-analyze]')?.disabled === false);
}

async function downloadFile(page, button, pattern, reportName) {
  const pending = page.waitForEvent('download');
  await button.click();
  const download = await pending;
  assert.match(download.suggestedFilename(), pattern);
  const file = await fs.readFile(await download.path());
  if (reportName) {
    assert.equal(file.subarray(0, 5).toString(), '%PDF-');
    const folder = process.env.TERRASCOPE_TEST_REPORTS;
    if (folder) await fs.writeFile(path.join(folder, reportName), file);
  }
  return file;
}

async function checkExplanation(page, origin, multi = false) {
  const workspace = page.locator('.scanner-viewer');
  await workspace.getByRole('button', {name:'Explainable AI · Grad-CAM'}).click();
  if (multi) {
    const options = workspace.getByLabel('Classified patch');
    assert.equal(await options.locator('option').count(), 3);
    await options.selectOption('0:1');
  }
  const score = await workspace.locator('.gradcam-prediction').innerText();
  async function generate(method) {
    const pending = page.waitForResponse(response => response.url() === origin + '/api/predict/grad-cam/stream');
    await workspace.getByRole('button', {name:`Generate ${method}`,exact:true}).click();
    const response = await pending;
    const text = await response.text();
    assert.equal(response.status(), 200, text.slice(0, 250));
    const events = text.trim().split('\n').map(JSON.parse);
    assert.equal(events.at(-1).event, 'done', text.slice(0, 500));
    await workspace.locator('[data-gradcam-overlay]').waitFor();
    return {start:events.find(event => event.event === 'started'),
      tiles:events.filter(event => event.event === 'progress').flatMap(event => event.patches),
      cached:events.filter(event => event.event === 'progress').reduce((sum,event) => sum + event.cached,0)};
  }
  const cam = await generate('Grad-CAM');
  assert.deepEqual(cam.start.feature_map_size, {width:7,height:7});
  assert.equal(cam.tiles[0].column, multi ? 1 : 0);
  const overlay = workspace.locator('[data-gradcam-overlay]');
  assert.equal(await workspace.locator('.gradcam-prediction').innerText(), score);
  await workspace.getByLabel('Overlay opacity').fill('75');
  assert.equal(await workspace.locator('[data-gradcam-opacity] + output').innerText(), '75%');
  await workspace.getByLabel('Zoom', {exact:true}).fill('180');
  assert.equal(await overlay.evaluate(canvas => canvas.style.width), '180%');
  if (multi) {
    await workspace.getByLabel('Explanation mode').selectOption('class');
    await workspace.getByLabel('Predicted land-cover class').selectOption('Forest');
    await workspace.getByLabel('Native feature-map resolution').selectOption('28');
    await workspace.getByLabel('Method', {exact:true}).selectOption('layercam');
    const filtered = await generate('Layer-CAM');
    assert.deepEqual(filtered.start.feature_map_size, {width:28,height:28});
    assert.deepEqual(filtered.tiles.map(tile => [tile.row,tile.column,tile.predicted_class]), [[0,1,'Forest']]);
    await workspace.getByLabel('Explanation mode').selectOption('entire');
    const entire = await generate('Layer-CAM');
    assert.deepEqual(entire.tiles.map(tile => [tile.row,tile.column,tile.predicted_class]),
      [[0,0,'Cropland'],[0,1,'Forest'],[1,0,'Cropland']]);
    assert.ok(entire.cached >= 1);
    assert.notEqual(entire.tiles[0].intensity, entire.tiles[1].intensity);
    await workspace.getByRole('button', {name:'Heatmap',exact:true}).click();
    assert.deepEqual(await overlay.evaluate(canvas =>
      Array.from(canvas.getContext('2d').getImageData(96,96,1,1).data)),[75,85,99,255]);
    await workspace.getByLabel('Class filter').selectOption('Forest');
    assert.deepEqual(await overlay.evaluate(canvas =>
      Array.from(canvas.getContext('2d').getImageData(32,32,1,1).data)),[0,0,0,0]);
    await workspace.getByLabel('Class filter').selectOption('');
    await workspace.getByLabel('Patch boundaries').check();
  }
  const png = await downloadFile(page, workspace.getByRole('button', {name:'Download Heatmap PNG'}), /\.png$/);
  assert.equal(png.subarray(1, 4).toString(), 'PNG');
  assert.deepEqual([png.readUInt32BE(16),png.readUInt32BE(20)],multi ? [128,128] : [64,64]);
  await page.locator('.scanner-export summary').click();
  const format = await downloadFile(page, page.getByRole('button', {name:'Download PDF Report',exact:true}), /\.pdf$/,
                                    multi ? 'multi-live.pdf' : 'single-live.pdf');
  assert.ok(format.length > 1000);
  await page.locator('.scanner-export summary').click();
  await workspace.getByRole('button', {name:'Classification',exact:true}).click();
  if (multi) {
    const excluded = page.locator('.scanner-grid-cell.is-excluded');
    const color = item => item.evaluate(el => getComputedStyle(el,'::before').backgroundColor);
    assert.equal(await color(excluded),'rgb(75, 85, 99)');
    await page.getByRole('button',{name:'Side by side',exact:true}).click();
    await page.getByLabel('Overlay opacity').fill('10');
    assert.equal(await excluded.evaluate(el => getComputedStyle(el,'::before').opacity),'1');
    await page.getByRole('button',{name:'Switch to Light Mode'}).click();
    assert.equal(await color(excluded),'rgb(75, 85, 99)');
    assert.equal(await page.evaluate(() => window.landCoverColor('Highway')),'#b5cddf');
    await page.getByRole('button',{name:'Switch to Dark Mode'}).click();
  }
}

async function checkTheme(page, origin) {
  const theme = () => page.locator('html').getAttribute('data-theme');
  await page.goto(origin + '/#dashboard');
  assert.equal(await theme(), 'dark');
  await page.getByRole('button', {name:'Switch to Light Mode'}).click();
  assert.equal(await theme(), 'light');
  assert.equal(await page.locator('body').evaluate(el => getComputedStyle(el).backgroundColor), 'rgb(240, 245, 242)');
  await page.reload();
  assert.equal(await theme(), 'light');
  await page.goto(origin + '/#settings');
  const select = page.getByLabel('Color theme');
  assert.equal(await select.inputValue(), 'light');
  assert.equal(await page.getByLabel('Esri API key').count(), 0);
  await page.emulateMedia({colorScheme:'dark'});
  await select.selectOption('system');
  assert.equal(await theme(), 'dark');
  await page.emulateMedia({colorScheme:'light'});
  await page.waitForFunction(() => document.documentElement.dataset.theme === 'light');
  await page.goto(origin + '/#login');
  await page.getByRole('heading', {name:'Sign in to TerraScope AI'}).waitFor();
  assert.equal(await page.locator('body').evaluate(el => getComputedStyle(el).colorScheme), 'dark');
  await page.goto(origin + '/#settings');
  await select.selectOption('dark');
  await page.emulateMedia({colorScheme:'dark'});
}

async function checkContributions(page, origin, admin) {
  const endpoint = '**/api/staff/contributions';
  let requests = 0, release;
  const gate = new Promise(resolve => { release = resolve; });
  await page.route(endpoint, async route => { requests++; await gate; await route.continue(); });
  try {
    await page.goto(origin + '/#profile');
    const account = page.getByRole('heading', {name:'Account Security'});
    await account.waitFor();
    await page.getByText('Loading recent activity…').waitFor();
    assert.equal(await page.getByRole('button', {name:'Update Password'}).isEnabled(), true);
  } finally { release(); }
  const stat = id => page.locator(`[data-contribution-stat="${id}"]`);
  await page.waitForFunction(() => document.querySelector('[data-contribution-stat="analyses"]')?.textContent !== '…');
  assert.equal(await stat('analyses').innerText(), admin ? '0' : '1');
  assert.equal(await stat('saved').innerText(), admin ? '0' : '1');
  assert.equal(await stat('reports').innerText(), admin ? '0' : '1');
  assert.equal(await stat('verified').innerText(), admin ? '0' : '1');
  assert.equal(await stat('collected').innerText(), '0');
  assert.equal(await stat('approved').count(), admin ? 1 : 0);
  await page.getByLabel('Period').selectOption('7');
  await page.getByLabel('Activity', {exact:true}).selectOption('analysis');
  await page.getByLabel('Period').selectOption('0');
  if (!admin) {
    const bar = page.locator('.contribution-bars button').first();
    await bar.click();
    await page.getByRole('status').filter({hasText:/\d{4}-\d{2} · 1/}).waitFor();
  }
  const layout = await page.locator('.staff-profile-layout').evaluate(el => getComputedStyle(el).gridTemplateColumns.split(' ').length);
  assert.equal(layout, admin ? 2 : 1);
  await page.getByRole('button', {name:'Switch to Light Mode'}).click();
  assert.equal(await page.locator('.contribution-panel').first().evaluate(el => getComputedStyle(el).backgroundColor), 'rgb(255, 255, 255)');
  const reports = process.env.TERRASCOPE_TEST_REPORTS;
  if (reports) await page.screenshot({path:path.join(reports, admin ? 'profile-admin-light.png' : 'profile-reviewer-light.png'),fullPage:true});
  await page.getByRole('button', {name:'Switch to Dark Mode'}).click();
  assert.equal(requests, 1);
  await page.unroute(endpoint);
  await page.getByRole('link', {name:'View All Activity'}).click();
  await page.getByRole('heading', {name:'My Activity',exact:true}).waitFor();
  assert.equal(await page.getByLabel('User ID').count(), 0);
  if (!admin) await page.getByText('Satellite image analyzed', {exact:true}).waitFor();
}

async function checkPrivateWorkspaces(browser, origin, researcherA, admin) {
  const second = await browser.newContext({viewport:{width:1280,height:800}});
  await second.route('**/*', route => route.request().url().startsWith(origin + '/') ? route.continue() : route.abort());
  const researcherB = await second.newPage();
  const secretB = process.env.TERRASCOPE_TEST_SECOND_RESEARCHER_PASSWORD;
  const workspace = '/api/workspace';
  const list = async page => (await (await page.request.get(origin + workspace + '/analyses')).json()).rows;
  const places = async page => (await (await page.request.get(origin + workspace + '/places')).json()).map(item => item.label);
  const writePlace = (page, label, latitude, longitude) => page.evaluate(
    place => window.terraWorkspaceRequest('/places','POST',place),
    {label,latitude,longitude,notes:'Private test annotation for ' + label});
  async function analyze(page, label, fixture, latitude, longitude) {
    await page.goto(origin + '/#analysis/new');
    const buffer = await fs.readFile(path.join(__dirname,'..','frontend','assets','philippine-patches', fixture + '.png'));
    await page.locator('[data-file]').setInputFiles({name:label + '.png',mimeType:'image/png',buffer});
    await page.locator('[data-location="latitude"]').fill(String(latitude));
    await page.locator('[data-location="longitude"]').fill(String(longitude));
    await page.getByRole('button',{name:'Run Single-Patch Analysis'}).click();
    await page.getByText('Classification saved as a map pin').waitFor();
    return (await list(page)).find(entry => entry.filename === label + '.png');
  }
  try {
    await researcherB.goto(origin + '/#login');
    await researcherB.getByRole('link',{name:'Apply for Researcher Access'}).waitFor();
    await signIn(researcherB,'browser-researcher-b',secretB);
    await researcherB.goto(origin + '/#history');
    await researcherB.getByText('0 of 100 analyses saved',{exact:true}).waitFor();
    assert.equal((await list(admin)).length,0);

    const a = await analyze(researcherA,'Isolation Manila','Forest',14.6,120.98);
    const b = await analyze(researcherB,'Isolation Cebu','River',10.32,123.90);
    const c = await analyze(admin,'Isolation Davao','Cropland',7.07,125.6);
    assert.ok(a && b && c);
    for (const [page,own,foreign] of [[researcherA,a,b],[researcherB,b,a],[admin,c,a]]) {
      assert.ok((await list(page)).some(record => record.id === own.id));
      assert.ok(!(await list(page)).some(record => record.id === foreign.id));
      for (const suffix of ['', '/original']) {
        assert.equal((await page.request.get(origin + workspace + '/analyses/' + foreign.id + suffix)).status(),404);
        assert.equal((await page.request.get(origin + workspace + '/analyses/' + own.id + suffix)).status(),200);
      }
      const report = await page.request.post(origin + '/api/analysis/report', {data:{id:foreign.id}});
      assert.equal(report.status(),404);
      const deleted = await page.evaluate(async id => (await window.terraStaff.request('/api/workspace/analyses/delete',
        {method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({ids:[id]})})).status, foreign.id);
      assert.equal(deleted,404);
    }
    await researcherA.goto(origin + '/#explorer');
    await researcherA.locator('.ph-map-world').click({position:{x:95,y:145}});
    await researcherA.getByRole('button',{name:'Save Place or Area'}).click();
    const place = researcherA.getByRole('dialog',{name:'Save private place'});
    await place.getByLabel('Name',{exact:true}).fill('Manila field notes');
    await place.getByLabel('Research notes').fill('Private Manila note.');
    await place.getByRole('button',{name:'Save Place',exact:true}).click();
    await researcherA.getByText('Manila field notes',{exact:true}).waitFor();
    await writePlace(researcherB,'Cebu field notes',10.32,123.90);
    await writePlace(admin,'Davao field notes',7.07,125.6);
    assert.deepEqual(await places(researcherA),['Manila field notes']);
    assert.deepEqual(await places(researcherB),['Cebu field notes']);
    assert.deepEqual(await places(admin),['Davao field notes']);
    const privateNotes = async page => (await (await page.request.get(origin + '/api/staff/notifications')).json());
    const noteA = (await privateNotes(researcherA)).rows.find(item => item.type === 'analysis_saved');
    const unreadB = (await privateNotes(researcherB)).unread;
    await researcherA.evaluate(id => window.terraStaff.api('/notifications/' + id + '/read','POST',{}),noteA.id);
    assert.equal((await privateNotes(researcherB)).unread,unreadB);
    const unreadA = (await privateNotes(researcherA)).unread;
    const deny = await researcherB.evaluate(async id => (await window.terraStaff.request('/api/staff/notifications/' + id, {method:'DELETE'})).status,noteA.id);
    assert.equal(deny,404);
    assert.equal((await privateNotes(researcherA)).unread,unreadA);
    assert.equal((await researcherA.request.get(origin + '/api/staff/researchers')).status(),403);
    await admin.setViewportSize({width:1280,height:800});
    await admin.goto(origin + '/#admin/researchers');
    await admin.getByRole('heading',{name:'Researcher Monitoring'}).waitFor();
    await admin.getByRole('row').filter({hasText:'browser-researcher-b'}).getByRole('button',{name:'View Contributions'}).click();
    await admin.getByRole('dialog',{name:'Researcher Contributions'}).getByText('Satellite image analyzed',{exact:true}).waitFor();
    const monitored = await (await admin.request.get(origin + '/api/staff/researchers?search=browser-researcher-b')).json();
    assert.equal(monitored.users[0].stats.analyses,1);
    assert.equal(monitored.users[0].saved,1);

    await researcherA.goto(origin + '/#history');
    const retainedTab = await researcherA.context().newPage();
    await retainedTab.goto(origin + '/#history');
    await retainedTab.getByText('Isolation Manila.png',{exact:true}).waitFor();
    await researcherA.getByRole('row').filter({hasText:'Isolation Manila'}).getByRole('button',{name:'Open Analysis'}).click();
    await researcherA.getByRole('heading',{name:'Image Workspace'}).waitFor();
    await researcherA.locator('.staff-nav-profile summary').click();
    await researcherA.getByRole('button',{name:'Log out'}).click();
    await researcherA.getByRole('heading',{name:'Sign in to TerraScope AI'}).waitFor();
    await researcherA.goto(origin + '/#history');
    await researcherA.getByText('2 of 100 analyses saved',{exact:true}).waitFor();
    assert.equal(await researcherA.getByText(/Isolation Manila/).count(),0);
    await retainedTab.getByText('2 of 100 analyses saved',{exact:true}).waitFor();
    assert.equal(await retainedTab.getByText(/Isolation Manila/).count(),0);
    assert.equal((await researcherA.request.get(origin + workspace + '/analyses/' + a.id)).status(),401);
    await researcherA.goto(origin + '/#login');
    await signIn(researcherA,'browser-researcher-b',secretB);
    await researcherA.goto(origin + '/#history');
    await researcherA.getByText('1 of 100 analyses saved',{exact:true}).waitFor();
    await researcherA.getByText('Isolation Cebu.png',{exact:true}).waitFor();
    assert.equal(await researcherA.getByText(/Isolation Manila/).count(),0);
    await retainedTab.getByText('Isolation Cebu.png',{exact:true}).waitFor();
    assert.equal(await retainedTab.getByText(/Isolation Manila/).count(),0);
    await retainedTab.close();
    assert.equal((await list(researcherB))[0].id,b.id);
    console.log('Private workspace browser checks passed across Administrator, two Researchers and Guest.');
  } finally {
    await second.close();
  }
}

async function check() {
  const origin = process.env.TERRASCOPE_TEST_URL;
  const password = process.env.TERRASCOPE_TEST_REVIEWER_PASSWORD;
  assert.ok(origin && password, 'Start this test with python -m tests.run_browser_smoke.');
  const browser = await chromium.launch({ channel: process.env.TERRASCOPE_TEST_BROWSER || 'msedge' });
  try {
    const context = await browser.newContext({ viewport: { width: 390, height: 844 } });
    await context.route('**/*', route => route.request().url().startsWith(origin + '/') ? route.continue() : route.abort());
    const page = await context.newPage();
    page.setDefaultTimeout(20000);
    const caught = [];
    const nativeDialogs = [];
    const watchNativeDialogs = page => page.on('dialog', async dialog => {
      nativeDialogs.push(dialog.type());
      await dialog.dismiss();
    });
    watchNativeDialogs(page);
    page.on('pageerror', error => caught.push(error.message));

    await checkTheme(page, origin);
    await page.goto(`${origin}/#unknown-legacy-page`);
    await page.getByRole('heading', { name: 'Page unavailable' }).waitFor();
    await page.getByRole('link', { name: 'Open Satellite Analysis', exact:true }).click();
    await page.getByRole('button', { name: 'Use Sample' }).click();
    const firstPrediction = page.waitForRequest(request => request.url() === `${origin}/api/predict/auto`);
    await page.getByRole('button', { name: 'Run Single-Patch Analysis' }).click();
    const preparedBody = (await firstPrediction).postData();
    assert.match(preparedBody, /name="prepared_image_token"/);
    assert.doesNotMatch(preparedBody, /filename=/);
    await page.getByText('Classification saved to History').waitFor();
    const snapshot = await page.locator('.scanner-confidence-body').innerText();
    await checkExplanation(page, origin);
    await page.route('**/api/predict/auto', route => route.abort());
    await page.getByRole('button', { name: 'Run Single-Patch Analysis' }).click();
    await page.getByText('Showing previous result').waitFor();
    await page.getByText(/Your previous result is still displayed/).waitFor();
    assert.equal(await page.locator('.scanner-confidence-body').innerText(), snapshot);
    await page.unroute('**/api/predict/auto');
    await page.locator('[data-file]').setInputFiles({ name:'invalid.png', mimeType:'image/png', buffer:Buffer.from('invalid') });
    await page.getByText(/could not be read as an image/).waitFor();
    assert.equal(await page.locator('.scanner-confidence-body').innerText(), snapshot);
    await page.goto(`${origin}/#history`);
    await page.getByText('Sample', {exact:true}).waitFor();
    await page.getByText('1 of 100 analyses saved', {exact:true}).waitFor();
    await downloadFile(page, page.getByRole('button', {name:/Download PDF Report for/}), /\.pdf$/, 'single-history.pdf');
    await page.getByLabel('Keep new results in this tab only').check();
    assert.equal(await page.locator('body').evaluate(body => body.scrollWidth <= body.clientWidth + 1), true);
    const sidebar = page.locator('#sidebar');
    await page.getByRole('button', {name:'Open navigation'}).click();
    await sidebar.getByRole('link', {name:'Analysis History'}).waitFor();
    assert.equal(await sidebar.getByRole('link', {name:'Analysis History'}).getAttribute('aria-current'), 'page');
    assert.equal(await sidebar.getByRole('link', {name:'Dataset Studio'}).count(), 0);
    await page.keyboard.press('Escape');
    await page.getByRole('button', {name:'Open navigation'}).waitFor();
    await page.setViewportSize({width:1440,height:900});
    await page.getByRole('button', {name:'Collapse sidebar'}).click();
    await page.reload();
    await page.getByRole('button', {name:'Expand sidebar'}).waitFor();
    assert.equal(await sidebar.getByRole('link', {name:'Analysis History'}).getAttribute('aria-current'), 'page');
    await page.getByLabel('Keep new results in this tab only').uncheck();
    await page.goto(`${origin}/#about`);
    await page.getByRole('heading', {name:'System Architecture'}).waitFor();
    await page.getByText('5,037', {exact:true}).waitFor();
    await page.getByText('Jhanna Candice Marie S. Lauron, Ryvin Lorese A. Chin', {exact:true}).waitFor();
    await page.getByText('Engr. Issa Joyce C. Carsula', {exact:true}).waitFor();
    await page.getByText('Caraga State University - Cabadbaran Campus', {exact:true}).waitFor();
    await page.getByRole('heading', { name: 'Access Levels' }).waitFor();
    await page.getByRole('heading', { name: 'Analysis and Evaluation' }).waitFor();
    assert.equal(await page.locator('.about-showcase section').count(), 12);
    await page.goto(origin + '/#models');
    await page.getByRole('heading',{name:'Philippine ConvNeXt-Tiny class evaluation'}).waitFor();
    await page.getByText('Confusion matrix',{exact:true}).click();
    await page.getByRole('table',{name:/Confusion matrix/}).getByRole('rowheader',{name:'Highway'}).waitFor();
    await page.getByText('Per-class precision, recall and F1',{exact:true}).click();
    await page.getByRole('table',{name:/Classification metrics/}).getByText('85.71%',{exact:true}).first().waitFor();
    assert.equal(await page.locator('body').evaluate(body => body.scrollWidth <= body.clientWidth + 1),true);
    await page.goto(origin + '/#about');
    const reports = process.env.TERRASCOPE_TEST_REPORTS;
    if (reports) await page.screenshot({path:path.join(reports,'about-preview.png')});
    const unsupported = await page.request.post(origin + '/api/predict/grad-cam', {multipart:{
      model:'resnet50', target_class:'Forest', checkpoint_sha256:'0'.repeat(64), row:'0', column:'0',
    }});
    assert.equal(unsupported.status(), 422);
    assert.match((await unsupported.json()).detail, /Philippine ConvNeXt-Tiny/);
    await page.goto(`${origin}/#analysis/new`);
    await page.locator('[data-file]').setInputFiles(process.env.TERRASCOPE_TEST_SCENE);
    await page.getByRole('button', {name:'Run Multi-Patch Analysis'}).click();
    await page.getByText('Classification saved as a map pin').waitFor();
    await checkExplanation(page, origin, true);
    await page.goto(`${origin}/#history`);
    await page.reload();
    await downloadFile(page, page.getByRole('button', {name:/Download PDF Report for analysis-scene/}), /\.pdf$/, 'multi-history.pdf');
    await checkMapPinDialog(page, origin);

    await page.goto(`${origin}/#history`);
    await page.getByLabel('Keep new results in this tab only').check();
    await page.locator('#sidebar a[data-nav-page="analysis"]').click();
    await page.locator('[data-file]').setInputFiles(path.join(__dirname, '..', 'frontend', 'assets', 'philippine-patches', 'Cropland.png'));
    await page.getByRole('button', {name:'Run Single-Patch Analysis'}).click();
    await page.getByText('Classification kept in this tab only', {exact:true}).waitFor();
    await page.locator('#sidebar a[data-nav-page="dashboard"]').click();
    await page.locator('.monitor-donut-center strong').waitFor();
    assert.equal(await page.locator('.monitor-kpi[href="#history"] strong').innerText(), '2');
    assert.equal(await page.locator('.monitor-donut-center strong').innerText(), '1');
    assert.equal(await page.locator('.monitor-recent-table tbody tr').count(), 1);
    assert.equal((await page.locator('.monitor-frequency-fill strong').allTextContents()).map(Number).reduce((total, n) => total + n, 0), 1);
    await page.goto(`${origin}/#history`);
    await page.getByLabel('Keep new results in this tab only').uncheck();

    await page.goto(`${origin}/#studio/review`);
    await page.getByRole('heading', { name:'Sign in to TerraScope AI' }).waitFor();
    const passwordField = page.locator('#staff-password');
    assert.equal(await passwordField.inputValue(), '');
    await page.getByRole('textbox', { name:'Email or username' }).fill('browser-reviewer');
    assert.equal(await page.locator('.staff-login-form [name="role"]').count(), 0);
    await passwordField.focus();
    await passwordField.fill(password);
    await page.getByRole('button', {name:'Sign In', exact:true}).click();
    await page.getByRole('heading', {name:'Interactive Review Studio'}).waitFor();
    await page.getByRole('button', {name:'Collapse sidebar'}).waitFor();
    assert.equal(await sidebar.getByRole('link', {name:'Dataset Studio'}).getAttribute('aria-current'), 'page');
    assert.equal(await page.locator('.studio-tabs a').count(), 8);
    assert.equal(await page.locator('.studio-tabs [href="#studio/split"]').count(),0);
    const navigation = [];
    for (const tab of ['dashboard','collector','labeling','offline','library','exports','history','review']) {
      const begin = performance.now();
      await page.locator(`[data-studio-tab="${tab}"]`).click();
      await page.locator(`[data-studio-tab="${tab}"][aria-current="page"]`).waitFor();
      await page.locator('[data-studio-pane]:not([aria-busy])').waitFor();
      assert.equal(await page.locator('[data-studio-pane] > .studio-error').count(),0,tab);
      navigation.push(`${tab}=${Math.round(performance.now()-begin)}ms`);
      if (tab === 'exports') {
        await page.getByRole('heading', {name:'My Export History'}).waitFor();
        await page.getByText('No personal exports yet.', {exact:true}).waitFor();
      }
    }
    console.log('Researcher tab click to initial content:',navigation.join(', '));
    await page.getByRole('button', {name:'Focus', exact:true}).click();
    await page.waitForFunction(() => document.querySelector('[data-focus-patch] img[data-patch-image]')?.naturalWidth === 64);
    const notes = page.getByRole('textbox', {name:'Review notes', exact:true});
    await notes.fill('Draft survives navigation');
    await page.goto(`${origin}/#dashboard`);
    await page.goto(`${origin}/#studio/review`);
    await page.getByRole('button', {name:'Focus', exact:true}).click();
    assert.equal(await notes.inputValue(), 'Draft survives navigation');
    await page.locator('main').focus();
    await page.keyboard.press('2');
    await page.getByText('Forest selected. Press Enter to save and advance.').waitFor();
    const saving = page.waitForResponse(response => response.url() === `${origin}/api/studio/review` && response.request().method() === 'POST');
    await page.keyboard.press('Enter');
    assert.equal((await saving).status(), 200);
    assert.deepEqual(caught, []);
    await page.goto(origin + '/#analysis/new');
    await page.getByRole('button', {name:'Use Sample'}).click();
    await page.getByRole('button', {name:'Run Single-Patch Analysis'}).click();
    await page.getByText('Classification saved to History').waitFor();
    await page.locator('.scanner-export summary').click();
    for (let i = 0; i < 2; i++) {
      await downloadFile(page, page.getByRole('button', {name:'Download PDF Report',exact:true}), /\.pdf$/);
    }

    const adminContext = await browser.newContext();
    await adminContext.route('**/*', route => route.request().url().startsWith(origin + '/') ? route.continue() : route.abort());
    const admin = await adminContext.newPage();
    watchNativeDialogs(admin);
    await admin.goto(`${origin}/#studio/library`);
    await admin.getByRole('textbox', {name:'Email or username'}).fill('browser-admin');
    const adminSecret = admin.locator('#staff-password');
    await adminSecret.focus();
    await adminSecret.fill(process.env.TERRASCOPE_TEST_ADMIN_PASSWORD);
    await admin.getByRole('button', {name:'Sign In', exact:true}).click();
    await admin.getByRole('heading', {name:'Dataset Library'}).waitFor();
    await admin.getByRole('button', {name:'Collapse sidebar'}).click();
    assert.equal(await admin.locator('#sidebar').getByRole('link', {name:'Dataset Studio'}).getAttribute('aria-current'), 'page');
    assert.equal(await admin.locator('.studio-tabs a').count(), 10);
    await admin.getByRole('textbox', {name:'Collection name'}).fill('Browser import check');
    await admin.getByLabel('Image ZIP').setInputFiles(process.env.TERRASCOPE_TEST_ARCHIVE);
    await admin.getByRole('button', {name:'Preview dataset import'}).click();
    await admin.getByText(/1 ready · 0 duplicates · 1 rejected/).waitFor();
    await admin.getByRole('button', {name:'Import 1 ready patches'}).click();
    await admin.getByRole('link', {name:'Open this import job'}).click();
    await admin.getByRole('heading', {name:'Browser import check'}).waitFor();
    await admin.evaluate(() => L.Map.addInitHook(function () { this.getContainer().testMap = this; }));
    await admin.locator('.studio-tabs').getByRole('link', {name:'Automated Batch Collector'}).click();
    const collectorMap = admin.locator('.studio-map.leaflet-container');
    await collectorMap.waitFor();
    const wideMap = await collectorMap.evaluate(el => el.clientWidth);
    await admin.getByRole('button', {name:'Expand sidebar'}).click();
    await admin.waitForFunction(wide => {
      const element = document.querySelector('.studio-map');
      return element.clientWidth < wide - 100 && element.clientWidth === element.testMap.getSize().x;
    }, wideMap);
    await page.setViewportSize({width:390,height:844});
    await checkContributions(page, origin, false);
    await checkContributions(admin, origin, true);
    await checkProfile(page, origin, 'browser-reviewer', password, 'Researcher');
    await checkProfile(admin, origin, 'browser-admin', process.env.TERRASCOPE_TEST_ADMIN_PASSWORD, 'Administrator');
    await checkReviewerDialogs(admin, origin, browser);
    await checkPrivateWorkspaces(browser, origin, page, admin);
    assert.deepEqual(caught, []);
    assert.deepEqual(nativeDialogs, []);
    console.log('Profile browser checks passed for cropping, photo replacement and removal, refresh and sign-in persistence, display names, and password updates for both staff roles.');
    console.log('Browser checks passed for the sidebar across all roles, collector map resizing, routes, analysis, history, sign-in, review drafts, and dataset import.');
  } finally {
    await browser.close();
  }
}

check().catch(error => { console.error(error.stack); process.exitCode = 1; });
