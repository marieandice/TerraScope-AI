const assert = require('node:assert/strict');
const test = require('node:test');
const {exportOptions, settings} = require('./build-ios.cjs');

const configured = {
  TERRASCOPE_IOS_ORIGIN:'https://terrascope.example.test', TERRASCOPE_IOS_TEAM_ID:'ABCDE12345',
  TERRASCOPE_IOS_BUNDLE_ID:'org.example.terrascope', TERRASCOPE_IOS_BUILD_NUMBER:'2',
};

test('exports locally using the configured team', () => {
  const options = settings(configured);
  assert.equal(options.method, 'app-store-connect');
  assert.match(exportOptions(options.team, options.method), /<key>destination<\/key><string>export<\/string>/);
  assert.equal(settings({...configured,TERRASCOPE_IOS_EXPORT:'release-testing'}).method, 'release-testing');
});

test('requires real deployment, signing details and a unique build number', () => {
  for (const name of Object.keys(configured)) assert.throws(() => settings({...configured,[name]:''}), new RegExp(name));
  assert.throws(() => settings({...configured,TERRASCOPE_IOS_BUNDLE_ID:'org.terrascope.preview'}), /App ID/);
  assert.throws(() => settings({...configured,TERRASCOPE_IOS_EXPORT:'upload'}), /TERRASCOPE_IOS_EXPORT/);
});
