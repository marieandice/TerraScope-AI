(() => {
  const main = document.querySelector('#main');
  const navigation = document.querySelector('#navigation');
  if (!main || !navigation || document.querySelector('#phone-workspace-nav')) return;

  const style = document.createElement('style');
  style.textContent = `
    .topbar { padding-inline-end: 54px !important; }
    .phone-workspace-nav { display: grid; grid-auto-columns: minmax(0,1fr); grid-auto-flow: column;
      position: fixed; inset: auto 0 0; z-index: 12; padding: 4px max(6px,env(safe-area-inset-right))
      max(4px,env(safe-area-inset-bottom)) max(6px,env(safe-area-inset-left));
      background: var(--surface); border-top: 1px solid var(--line); }
    .phone-workspace-nav[hidden], .phone-map-mode .phone-workspace-nav { display: none; }
    .phone-workspace-nav a, .phone-workspace-nav button { min-height: 46px; display: grid; gap: 2px;
      place-content: center; justify-items: center; border: 0; border-radius: 8px; padding: 4px;
      background: transparent; color: var(--ink); font: inherit; font-size: 11px; white-space: nowrap; }
    .phone-workspace-nav .icon { width: 19px; height: 19px; }
    .phone-workspace-nav [aria-current="page"] { background: var(--accent-soft); color: var(--accent-dark); }
    body.phone-bottom-nav .page-content { padding-block-end: max(74px, calc(60px + env(safe-area-inset-bottom))); }
    body.phone-bottom-nav:not([data-route="history"]) .app-body { padding-block-end: 0; }
    .topbar button.icon-button, .topbar a.icon-button { min-width: 40px; min-height: 40px; }
    #main input:not([type="checkbox"]):not([type="radio"]), #main select, #main textarea { font-size: max(16px, 1em); }
    .phone-map-toggle { margin: 0 0 6px; min-height: 44px; }
    .phone-map-expanded { position: fixed !important; inset: 0 !important; width: auto !important;
      max-width: none !important; height: 100dvh !important; margin: 0 !important; z-index: 70 !important;
      border-radius: 0 !important; background: var(--background); }
    .phone-map-exit { position: fixed; inset-block-start: max(12px, env(safe-area-inset-top)); inset-inline-end: 55px;
      z-index: 71; min-height: 44px; }
    body.phone-map-mode { overflow: hidden; }
  `;
  document.head.append(style);

  const bar = document.createElement('nav');
  bar.id = 'phone-workspace-nav';
  bar.className = 'phone-workspace-nav';
  bar.setAttribute('aria-label', 'iPhone workspace');
  document.body.append(bar);
  const sections = [['dashboard', 'Home'], ['analysis', 'Analyze'], ['explorer', 'Map'], ['studio', 'Studio']];
  const moreIcon = '<svg class="icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" aria-hidden="true"><path d="M4 6h16M4 12h16M4 18h16"/></svg>';

  function usableRoute() {
    return !/^#(?:login|apply|application(?:-status)?|forgot-password|reset-password)(?:[/#?]|$)/.test(location.hash);
  }

  function syncVisibility() {
    const menu = document.querySelector('#menu-toggle');
    const keyboard = window.visualViewport && innerHeight - visualViewport.height > 130 && visualViewport.scale === 1;
    const visible = usableRoute() && !keyboard && menu?.getAttribute('aria-expanded') !== 'true' && bar.childElementCount > 1;
    bar.hidden = !visible;
    document.body.classList.toggle('phone-bottom-nav', Boolean(visible));
  }

  function syncLinks() {
    const buttons = [];
    const links = [...navigation.querySelectorAll('a[href^="#"]')];
    for (const [route, label] of sections) {
      const original = links.find(link => link.hash.slice(1).split('/')[0] === route);
      if (!original) continue;
      const link = document.createElement('a');
      link.href = original.hash;
      if (original.getAttribute('aria-current') === 'page') link.setAttribute('aria-current', 'page');
      const icon = original.querySelector('svg');
      if (icon) link.append(icon.cloneNode(true));
      link.append(label);
      buttons.push(link);
    }
    const more = document.createElement('button');
    more.type = 'button';
    more.innerHTML = moreIcon + 'More';
    more.onclick = () => document.querySelector('#menu-toggle')?.click();
    bar.replaceChildren(...buttons, more);
    syncVisibility();
  }

  let expanded;
  let previousFocus;
  const exit = document.createElement('button');
  exit.type = 'button';
  exit.className = 'button phone-map-exit';
  exit.textContent = 'Exit fullscreen';
  exit.hidden = true;
  document.body.append(exit);

  function closeMap() {
    if (!expanded) return;
    expanded.classList.remove('phone-map-expanded');
    document.body.classList.remove('phone-map-mode');
    expanded = undefined;
    exit.hidden = true;
    if (previousFocus?.isConnected) previousFocus.focus({preventScroll: true});
    window.dispatchEvent(new Event('resize'));
  }
  function openMap(map, source) {
    closeMap();
    expanded = map;
    previousFocus = source;
    expanded.classList.add('phone-map-expanded');
    document.body.classList.add('phone-map-mode');
    exit.hidden = false;
    exit.focus({preventScroll: true});
    window.dispatchEvent(new Event('resize'));
  }
  exit.onclick = closeMap;
  document.addEventListener('keydown', event => { if (event.key === 'Escape') closeMap(); });
  document.addEventListener('click', event => {
    const nativeFullscreen = event.target.closest('[data-map-action="fullscreen"]');
    if (!nativeFullscreen) return;
    const frame = nativeFullscreen.closest('.ph-map-frame');
    if (frame) {
      event.stopImmediatePropagation();
      openMap(frame, nativeFullscreen);
    }
  }, true);
  function addStudioControls() {
    if (expanded && !expanded.isConnected) closeMap();
    for (const map of main.querySelectorAll('.studio-map[data-map], .studio-map[data-job-map], .studio-map[data-library-map]')) {
      if (map.previousElementSibling?.classList.contains('phone-map-toggle')) continue;
      const button = document.createElement('button');
      button.type = 'button';
      button.className = 'button phone-map-toggle';
      button.textContent = 'Fullscreen map';
      button.onclick = () => openMap(map, button);
      map.before(button);
    }
  }

  new MutationObserver(syncLinks).observe(navigation, {childList: true, subtree: true, attributes: true, attributeFilter: ['aria-current']});
  const menu = document.querySelector('#menu-toggle');
  if (menu) new MutationObserver(syncVisibility).observe(menu, {attributes: true, attributeFilter: ['aria-expanded']});
  let update;
  new MutationObserver(records => {
    if (records.some(record => [...record.addedNodes, ...record.removedNodes].some(node => node.nodeType === 1))) {
      cancelAnimationFrame(update);
      update = requestAnimationFrame(addStudioControls);
    }
  }).observe(main, {childList: true, subtree: true});
  window.addEventListener('hashchange', () => { closeMap(); syncLinks(); });
  window.visualViewport?.addEventListener('resize', syncVisibility);
  addStudioControls();
  syncLinks();
})();
