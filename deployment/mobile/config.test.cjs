const assert = require('node:assert/strict');
const test = require('node:test');

function config(value) {
  const previous = process.env.TERRASCOPE_IOS_ORIGIN;
  if (value === undefined) delete process.env.TERRASCOPE_IOS_ORIGIN;
  else process.env.TERRASCOPE_IOS_ORIGIN = value;
  const file = require.resolve('./capacitor.config.js');
  delete require.cache[file];
  try { return require(file); }
  finally {
    if (previous === undefined) delete process.env.TERRASCOPE_IOS_ORIGIN;
    else process.env.TERRASCOPE_IOS_ORIGIN = previous;
  }
}

test('local setup screen starts with no server override', () => {
  assert.equal(config().server, undefined);
});

test('the pilot can use one private HTTPS origin', () => {
  assert.deepEqual(config('https://terrascope.example.test:8443/').server,
    {url:'https://terrascope.example.test:8443', cleartext:false});
});

test('blocks cleartext, loopback, credentials and paths', () => {
  for (const origin of ['http://terrascope.example.test', 'https://localhost', 'https://127.0.0.1',
    'https://name:secret@terrascope.example.test', 'https://terrascope.example.test/map', 'https://terrascope.example.test/?debug']) {
    assert.throws(() => config(origin), /requires the exact HTTPS origin/);
  }
});
