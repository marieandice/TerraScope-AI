#!/usr/bin/env node

const {spawnSync} = require('node:child_process');
const fs = require('node:fs');
const path = require('node:path');

function settings(env = process.env) {
  const {TERRASCOPE_IOS_ORIGIN: origin, TERRASCOPE_IOS_TEAM_ID: team,
    TERRASCOPE_IOS_BUNDLE_ID: bundle, TERRASCOPE_IOS_BUILD_NUMBER: build,
    TERRASCOPE_IOS_EXPORT: method = 'app-store-connect'} = env;
  if (!origin) throw new Error('Set TERRASCOPE_IOS_ORIGIN to the approved private TerraScope HTTPS URL.');
  if (!/^[A-Z0-9]{10}$/.test(team || '')) throw new Error('Set TERRASCOPE_IOS_TEAM_ID to the authorized 10-character Apple team ID.');
  if (!/^[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+){2,}$/.test(bundle || '') || bundle === 'org.terrascope.preview') {
    throw new Error('Set TERRASCOPE_IOS_BUNDLE_ID to the App ID assigned by your Apple team.');
  }
  if (!/^[1-9]\d{0,8}$/.test(build || '')) throw new Error('Set TERRASCOPE_IOS_BUILD_NUMBER to a new positive integer.');
  if (!['app-store-connect', 'release-testing'].includes(method)) {
    throw new Error('TERRASCOPE_IOS_EXPORT must be app-store-connect or release-testing.');
  }
  return {origin, team, bundle, build, method};
}

function run(command, args, cwd) {
  const result = spawnSync(command, args, {cwd, stdio:'inherit'});
  if (result.error) throw result.error;
  if (result.status !== 0) throw new Error(`${command} failed. See the output above.`);
}

function exportOptions(team, method) {
  return `<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
<key>method</key><string>${method}</string>
<key>destination</key><string>export</string>
<key>signingStyle</key><string>automatic</string>
<key>teamID</key><string>${team}</string>
<key>manageAppVersionAndBuildNumber</key><false/>
</dict></plist>
`;
}

async function buildPreview() {
  if (process.platform !== 'darwin') throw new Error('Building the signed iPhone app requires macOS with Xcode.');
  const options = settings();
  const root = __dirname;
  const app = path.join(root, 'ios', 'App');
  const out = path.resolve(process.argv[2] || path.join(root, 'ios', 'App', 'build', `Preview-${options.build}`));
  if (fs.existsSync(out)) throw new Error('Choose a new output folder or build number.');
  const {server} = require('./capacitor.config.js');
  run('xcodebuild', ['-checkFirstLaunchStatus'], app);
  const health = await fetch(new URL('/api/ready', server.url), {redirect:'error', signal:AbortSignal.timeout(15000)});
  if (!health.ok || (await health.json()).status !== 'ready') {
    throw new Error('The configured TerraScope HTTPS server did not report ready. Verify the URL and certificate.');
  }
  run('npm', ['ci'], root);
  run('npm', ['test'], root);
  run('npm', ['run', 'sync'], root);
  const generated = JSON.parse(fs.readFileSync(path.join(app, 'App', 'capacitor.config.json'), 'utf8'));
  if (generated.server?.url !== server.url || generated.server.cleartext !== false || generated.appId !== options.bundle) {
    throw new Error('The iOS gateway and application ID did not sync.');
  }

  fs.mkdirSync(out, {recursive:true});
  const archive = path.join(out, 'TerraScopeAI.xcarchive');
  const plist = path.join(out, 'ExportOptions.plist');
  const destination = path.join(out, 'export');
  fs.writeFileSync(plist, exportOptions(options.team, options.method));
  run('xcodebuild', ['-project', 'App.xcodeproj', '-scheme', 'App', '-configuration', 'Release',
    '-destination', 'generic/platform=iOS', '-archivePath', archive, '-allowProvisioningUpdates',
    `DEVELOPMENT_TEAM=${options.team}`, `PRODUCT_BUNDLE_IDENTIFIER=${options.bundle}`, 'CODE_SIGN_STYLE=Automatic',
    `CURRENT_PROJECT_VERSION=${options.build}`, 'archive'], app);
  run('xcodebuild', ['-exportArchive', '-archivePath', archive, '-exportOptionsPlist', plist,
    '-exportPath', destination, '-allowProvisioningUpdates'], app);
  const ipa = fs.readdirSync(destination).find(file => file.endsWith('.ipa'));
  if (!ipa) throw new Error('Xcode did not export an IPA. Check signing and provisioning in Xcode.');
  console.log(`Signed IPA: ${path.join(destination, ipa)}`);
}

if (require.main === module) {
  buildPreview().catch(error => { console.error(error.message); process.exitCode = 1; });
}
module.exports = {settings, exportOptions};
