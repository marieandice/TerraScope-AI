const project = {
  appId: process.env.TERRASCOPE_IOS_BUNDLE_ID || 'org.terrascope.preview',
  appName: 'TerraScope AI',
  webDir: 'web',
  ios: {contentInset: 'automatic', backgroundColor: '#0a1714'},
};

const origin = process.env.TERRASCOPE_IOS_ORIGIN;
if (origin) {
  const url = new URL(origin);
  if (url.protocol !== 'https:' || url.username || url.password || url.pathname !== '/' || url.search || url.hash ||
      !/^[a-z0-9-]+(?:\.[a-z0-9-]+)*\.[a-z][a-z0-9-]*$/i.test(url.hostname) || url.hostname.endsWith('.localhost')) {
    throw new Error('TERRASCOPE_IOS_ORIGIN requires the exact HTTPS origin of the existing private TerraScope gateway.');
  }
  project.server = {url: url.origin, cleartext: false};
}

module.exports = project;
