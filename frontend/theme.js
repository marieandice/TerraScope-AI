(() => {
  const baseKey = 'terrascope.theme.v1';
  let key = baseKey;
  const defaults = matchMedia('(prefers-color-scheme: light)');
  const options = {dark:'Dark Mode', light:'Light Mode', system:'System Default'};
  const read = value => Object.hasOwn(options, value) ? value : 'dark';
  let preference = 'dark';
  try { preference = read(localStorage.getItem(key)); } catch {}

  function apply() {
    const theme = preference === 'system' ? (defaults.matches ? 'light' : 'dark') : preference;
    document.documentElement.dataset.theme = theme;
    document.querySelector('meta[name="theme-color"]').content = theme === 'light' ? '#F0F5F2' : '#0a1714';
    const button = document.querySelector('#theme-toggle');
    if (button) {
      const label = theme === 'dark' ? 'Switch to Light Mode' : 'Switch to Dark Mode';
      button.setAttribute('aria-label', label);
      button.title = label;
      button.innerHTML = window.icon?.(theme === 'dark' ? 'sun' : 'moon') || '';
    }
    const select = document.querySelector('#theme-preference');
    if (select) select.value = preference;
  }

  function set(value) {
    preference = read(value);
    try { localStorage.setItem(key, preference); } catch {}
    apply();
  }

  window.setThemeWorkspace = owner => {
    key = owner ? `${baseKey}.${owner}` : baseKey;
    try { preference = read(localStorage.getItem(key)); } catch { preference = 'dark'; }
    apply();
  };

  apply();
  defaults.addEventListener('change', () => { if (preference === 'system') apply(); });
  window.addEventListener('storage', event => {
    if (event.key === key) { preference = read(event.newValue); apply(); }
  });
  document.addEventListener('DOMContentLoaded', () => {
    document.querySelector('#theme-toggle').addEventListener('click', () =>
      set(document.documentElement.dataset.theme === 'dark' ? 'light' : 'dark'));
    document.addEventListener('change', event => {
      if (event.target.id === 'theme-preference') set(event.target.value);
    });
    apply();
  });

  window.themeSettings = () => `<section class="panel content-card theme-settings">
    <h2 class="section-title">${window.icon('sun')} Appearance</h2>
    <label for="theme-preference">Color theme</label>
    <select id="theme-preference">${Object.entries(options).map(([id,label]) =>
      `<option value="${id}"${id === preference ? ' selected' : ''}>${label}</option>`).join('')}</select>
  </section>`;
})();
