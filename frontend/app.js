(() => {
  'use strict';

  const icons = {
    'layout-dashboard': '<rect width="7" height="9" x="3" y="3" rx="1"/><rect width="7" height="5" x="14" y="3" rx="1"/><rect width="7" height="9" x="14" y="12" rx="1"/><rect width="7" height="5" x="3" y="16" rx="1"/>',
    'home': '<path d="m3 10 9-7 9 7v9a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/><path d="M9 21v-7h6v7"/>',
    'scan': '<path d="M4 7V4h3m10 0h3v3m0 10v3h-3M7 20H4v-3m0-5h16"/>',
    'scan-line': '<path d="M4 7V4h3m10 0h3v3m0 10v3h-3M7 20H4v-3m0-5h16"/>',
    'bar-chart-3': '<path d="M3 3v18h18M8 16v-3m5 3V8m5 8V5"/>',
    'chart-no-axes-column': '<path d="M8 20v-6m4 6V4m4 16v-9m4 9V7"/>',
    'chart-no-axes-column-increasing': '<path d="M6 20v-4m6 4v-9m6 9V4"/>',
    'history': '<path d="M3 12a9 9 0 1 1 2.5 6.2M3 12V6m0 6h6m3-5v5l3 2"/>',
    'clock': '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
    'sun': '<circle cx="12" cy="12" r="4"/><path d="M12 2v2m0 16v2M2 12h2m16 0h2M5 5l1.5 1.5m11 11L19 19M5 19l1.5-1.5m11-11L19 5"/>',
    'moon': '<path d="M21 13.3A9 9 0 0 1 10.7 3 9 9 0 1 0 21 13.3Z"/>',
    'database': '<ellipse cx="12" cy="5" rx="8" ry="3"/><path d="M4 5v14a8 3 0 0 0 16 0V5M4 12a8 3 0 0 0 16 0"/>',
    'info': '<circle cx="12" cy="12" r="9"/><path d="M12 11v5m0-8h.01"/>',
    'settings': '<path d="M10 3h4l.6 2.5 2 .9 2.2-1.3 2.8 2.8-1.3 2.2.9 2 2.5.6v3.9l-2.5.6-.9 2-2.2-1.3-2 .9-.6 2.5h-4l-.6-2.5-2-.9-2.2 1.3-2.8-2.8 1.3-2.2-.9-2-2.5-.6v-3.9l2.5-.6.9-2-1.3-2.2L5.2 5l2.2 1.3 2-.9z" transform="translate(2 1) scale(.83)"/><circle cx="12" cy="12" r="2.8"/>',
    'search': '<circle cx="11" cy="11" r="6"/><path d="m16 16 4 4"/>',
    'layers': '<path d="m12 3 9 5-9 5-9-5 9-5Zm-9 9 9 5 9-5M3 16l9 5 9-5"/>',
    'menu': '<path d="M4 6h16M4 12h16M4 18h16"/>',
    'panel-left-close': '<rect x="3" y="4" width="18" height="16" rx="2"/><path d="M9 4v16m7-5-3-3 3-3"/>',
    'panel-left-open': '<rect x="3" y="4" width="18" height="16" rx="2"/><path d="M9 4v16m4-5 3-3-3-3"/>',
    'arrow-right': '<path d="M4 12h15m-6-6 6 6-6 6"/>',
    'arrow-up-right': '<path d="M7 17 17 7M7 7h10v10"/>',
    'external-link': '<path d="M13 5h6v6m0-6-8 8m7 0v5a1 1 0 0 1-1 1H6a1 1 0 0 1-1-1V7a1 1 0 0 1 1-1h5"/>',
    'chevron-right': '<path d="m9 6 6 6-6 6"/>',
    'chevron-down': '<path d="m6 9 6 6 6-6"/>',
    'chevron-up': '<path d="m6 15 6-6 6 6"/>',
    'chevron-left': '<path d="m15 6-6 6 6 6"/>',
    'check': '<path d="m5 12 4 4L19 6"/>',
    'circle-check': '<circle cx="12" cy="12" r="9"/><path d="m8 12 2.5 2.5L16 9"/>',
    'alert-circle': '<circle cx="12" cy="12" r="9"/><path d="M12 8v4m0 4h.01"/>',
    'triangle-alert': '<path d="M10.3 4.2a2 2 0 0 1 3.4 0l8 14a2 2 0 0 1-1.7 3H4a2 2 0 0 1-1.7-3zM12 9v4m0 4h.01"/>',
    'bell': '<path d="M18 8a6 6 0 0 0-12 0c0 6-3 6-3 8h18c0-2-3-2-3-8m-8 11a2 2 0 0 0 4 0"/>',
    'list': '<path d="M8 5h13M8 12h13M8 19h13M3 5h.01M3 12h.01M3 19h.01"/>',
    'circle-alert': '<circle cx="12" cy="12" r="9"/><path d="M12 8v4m0 4h.01"/>',
    'image': '<rect x="3" y="3" width="18" height="18" rx="2"/><circle cx="8.5" cy="8.5" r="1.5"/><path d="m21 15-5-5L5 21"/>',
    'image-up': '<path d="M10.5 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2v7m-18 4 5-5 4 4m1 3 4-4 4 4m-4-4v8"/><circle cx="8.5" cy="8" r="1.5"/>',
    'folder-open': '<path d="M3 19V6a2 2 0 0 1 2-2h4l2 2h7a2 2 0 0 1 2 2v2m-1 9H5a2 2 0 0 1-2-2l2-6h16z"/>',
    'upload': '<path d="M12 16V4m-5 5 5-5 5 5M4 15v4a1 1 0 0 0 1 1h14a1 1 0 0 0 1-1v-4"/>',
    'upload-cloud': '<path d="M20 16a4 4 0 0 0-1-8h-2A6 6 0 1 0 6 17m6 4V10m-4 4 4-4 4 4"/>',
    'download': '<path d="M12 4v12m-5-5 5 5 5-5M4 16v3a1 1 0 0 0 1 1h14a1 1 0 0 0 1-1v-3"/>',
    'file-text': '<path d="M6 3h8l5 5v12a1 1 0 0 1-1 1H6a1 1 0 0 1-1-1V4a1 1 0 0 1 1-1Zm7 0v6h6M8 13h8m-8 4h6"/>',
    'file-image': '<path d="M6 3h8l5 5v12a1 1 0 0 1-1 1H6a1 1 0 0 1-1-1V4a1 1 0 0 1 1-1Zm7 0v6h6M5 18l4-4 3 3 3-3 4 4"/><circle cx="9" cy="10" r="1"/>',
    'clipboard-list': '<path d="M9 5H6a2 2 0 0 0-2 2v13a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V7a2 2 0 0 0-2-2h-3M9 13h6m-6 4h6"/><rect x="9" y="2" width="6" height="5" rx="1"/>',
    'target': '<circle cx="12" cy="12" r="9"/><circle cx="12" cy="12" r="5"/><circle cx="12" cy="12" r="1"/>',
    'crosshair': '<circle cx="12" cy="12" r="8"/><path d="M12 2v5m0 10v5M2 12h5m10 0h5"/>',
    'focus': '<path d="M4 8V4h4m8 0h4v4m0 8v4h-4m-8 0H4v-4"/><circle cx="12" cy="12" r="3"/>',
    'maximize': '<path d="M4 9V4h5m6 0h5v5m0 6v5h-5m-6 0H4v-5"/>',
    'sparkles': '<path d="M9 2c.5 4.7 2.3 6.5 7 7-4.7.5-6.5 2.3-7 7-.5-4.7-2.3-6.5-7-7 4.7-.5 6.5-2.3 7-7Zm9 11v8m-4-4h8m-3-15v4m-2-2h4"/>',
    'zap': '<path d="m13 2-9 12h7l-1 8 10-12h-7l1-8Z"/>',
    'cpu': '<rect x="5" y="5" width="14" height="14" rx="2"/><rect x="9" y="9" width="6" height="6" rx="1"/><path d="M9 2v3m6-3v3M9 19v3m6-3v3M2 9h3m-3 6h3m14-6h3m-3 6h3"/>',
    'brain': '<path d="M12 18V5m-4-1a3 3 0 0 0-3 4 4 4 0 0 0 0 7 4 4 0 0 0 7 3 4 4 0 0 0 7-3 4 4 0 0 0 0-7 3 3 0 0 0-7-3 3 3 0 0 0-4-1Zm-3 4c2 0 3 1 3 3m11-3c-2 0-3 1-3 3m-8 2c0 1 1 2 2 2m6 0c1 0 2-1 2-2"/>',
    'satellite': '<path d="m12 12 4 4m-8-1 7-7m-8 2-4-4 3-3 4 4m4 10 4 4 3-3-4-4m-8 2-1 4-4 1 1-4Zm7-11 3 3m-1-4 3 3"/>',
    'globe': '<circle cx="12" cy="12" r="9"/><path d="M3 12h18m-9-9a15 15 0 0 1 0 18 15 15 0 0 1 0-18Z"/>',
    'graduation-cap': '<path d="m2 9 10-5 10 5-10 5-10-5Zm4 2v5c3 3 9 3 12 0v-5m4-2v6"/>',
    'orbit': '<circle cx="12" cy="12" r="7.5"/><path d="M4.6 12h14.8m-7.4-7.5a12 12 0 0 1 0 15 12 12 0 0 1 0-15Z"/><ellipse cx="12" cy="12" rx="11" ry="4" transform="rotate(-35 12 12)"/>',
    'map': '<path d="m3 6 6-3 6 3 6-3v15l-6 3-6-3-6 3Zm6-3v15m6-12v15"/>',
    'map-pin': '<path d="M20 9c0 5-8 11-8 11S4 14 4 9a8 8 0 1 1 16 0Z"/><circle cx="12" cy="9" r="2.5"/>',
    'camera': '<path d="M3 7h4l2-3h6l2 3h4a1 1 0 0 1 1 1v10a1 1 0 0 1-1 1H3a1 1 0 0 1-1-1V8a1 1 0 0 1 1-1Z"/><circle cx="12" cy="13" r="3"/>',
    'calendar': '<rect x="4" y="5" width="16" height="16" rx="2"/><path d="M8 3v4m8-4v4M4 10h16"/>',
    'calendar-days': '<rect x="4" y="5" width="16" height="16" rx="2"/><path d="M8 3v4m8-4v4M4 10h16m-12 4h2m4 0h2m-8 3h2m4 0h2"/>',
    'pie-chart': '<path d="M21 12A9 9 0 1 1 12 3v9zM15 3a7 7 0 0 1 6 6h-6z"/>',
    'activity': '<path d="M2 12h5l3-7 4 14 3-7h5"/>',
    'trending-up': '<path d="m3 17 6-6 4 4 7-8m-6 0h6v6"/>',
    'trophy': '<path d="M8 4h8v7a4 4 0 0 1-8 0Zm0 2H4v2a4 4 0 0 0 4 4m8-6h4v2a4 4 0 0 1-4 4m-4 3v5m-4 0h8"/>',
    'tree-pine': '<path d="m12 2 5 7h-3l5 7h-5l1 3H9l1-3H5l5-7H7Zm0 17v3"/>',
    'leaf': '<path d="M20 4C9 3 4 7 4 13a6 6 0 0 0 6 6c6 0 10-5 10-15ZM3 21l11-11"/>',
    'sprout': '<path d="M12 22v-8m0 3c-5 0-8-3-8-8 5 0 8 3 8 8Zm0-3c0-6 3-9 9-9 0 6-3 9-9 9Z"/>',
    'waves': '<path d="M2 8c3 0 3-2 5-2s3 2 5 2 3-2 5-2 2 2 5 2M2 13c3 0 3-2 5-2s3 2 5 2 3-2 5-2 2 2 5 2M2 18c3 0 3-2 5-2s3 2 5 2 3-2 5-2 2 2 5 2"/>',
    'building-2': '<path d="M4 21V7h7v14m0 0V3h9v18M2 21h20M7 11h1m-1 4h1m7-8h2m-2 4h2m-2 4h2"/>',
    'factory': '<path d="M3 21V9l6 4V9l6 4V4h4l2 17Zm4-4h1m4 0h1m4 0h1"/>',
    'route': '<circle cx="6" cy="18" r="2"/><circle cx="18" cy="6" r="2"/><path d="M6 16V7a3 3 0 1 1 6 0v10a3 3 0 1 0 6 0V8"/>',
    'refresh-cw': '<path d="M20 7v5h-5m5 0a8 8 0 0 0-14-5m-2 10v-5h5m-5 0a8 8 0 0 0 14 5"/>',
    'rotate-ccw': '<path d="M3 12a9 9 0 1 1 3 6.7M3 12V5m0 7h7"/>',
    'loader-circle': '<path d="M21 12a9 9 0 1 1-9-9"/>',
    'x': '<path d="m6 6 12 12M6 18 18 6"/>',
    'plus': '<path d="M12 5v14M5 12h14"/>',
    'minus': '<path d="M5 12h14"/>',
    'trash-2': '<path d="M4 7h16m-11 0V4h6v3m3 0-1 13H7L6 7m4 4v5m4-5v5"/>',
    'circle-help': '<circle cx="12" cy="12" r="9"/><path d="M9.1 9a3 3 0 1 1 4.8 2.4c-1.1.8-1.9 1-1.9 2.6m0 3h.01"/>'
  };
  const icon = (name) => `<svg class="icon" aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">${icons[name] || icons.layers}</svg>`;
  const escapeHTML = (value) => String(value ?? '').replace(/[&<>"']/g, (char) => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[char]));

  const classes = [
    ['Cropland', 'Cropland', 'sprout', 'Cultivated land, including annual and permanent crops.'],
    ['Grassland', 'Grassland', 'leaf', 'Land dominated by herbaceous vegetation or pasture.'],
    ['AnnualCrop', 'Annual Crop', 'sprout', 'Fields planted or harvested within a growing season.'],
    ['Forest', 'Forest', 'tree-pine', 'Land dominated by tree canopy.'],
    ['HerbaceousVegetation', 'Herbaceous Vegetation', 'leaf', 'Land dominated by low, non-woody vegetation.'],
    ['Highway', 'Highway', 'route', 'Major road corridors and their immediate surroundings.'],
    ['Industrial', 'Industrial', 'factory', 'Factories, warehouses, and other industrial areas.'],
    ['Pasture', 'Pasture', 'leaf', 'Grassland used for grazing or agricultural management.'],
    ['PermanentCrop', 'Permanent Crop', 'sprout', 'Fields with long-lived crops such as orchards and vineyards.'],
    ['Residential', 'Residential', 'home', 'Built-up areas dominated by housing.'],
    ['River', 'River', 'waves', 'Flowing inland water and adjoining banks.'],
    ['SeaLake', 'Sea / Lake', 'waves', 'Larger open bodies of water.'],
  ];
  const philippineClasses = ['Cropland', 'Forest', 'Grassland', 'Highway', 'Industrial', 'Residential', 'River', 'SeaLake'];
  const formatClass = (name) => classes.find(([raw]) => raw === name)?.[1] ?? name ?? '';
  const describeClass = (name) => classes.find(([raw]) => raw === name)?.[3];
  const formatPercent = (value, digits = 1) => Number.isFinite(value) ? `${(value * 100).toFixed(digits)}%` : '—';
  const formatDate = (value) => {
    const date = new Date(value);
    return value && Number.isFinite(date.getTime()) ? new Intl.DateTimeFormat(undefined, {dateStyle: 'medium', timeStyle: 'short'}).format(date) : '—';
  };

  const navigation = {
    dashboard: ['Executive Dashboard', 'layout-dashboard'], analysis: ['Satellite Analysis', 'scan-line'],
    explorer: ['Geospatial Explorer', 'map'],
    models: ['Model Comparison', 'chart-no-axes-column-increasing'], history: ['Analysis History', 'history'],
    dataset: ['Dataset Explorer', 'database'], studio: ['Dataset Studio', 'layers'], about: ['About TerraScope AI', 'info'], settings: ['Settings', 'settings'],
    login: ['Staff Login', 'lock'], admin: ['Administration', 'settings'], profile: ['Profile settings', 'settings'],
    'review-history': ['Review History', 'history'], 'my-activity': ['My Activity','activity'], denied: ['Access denied', 'info'],
    apply: ['Researcher Registration', 'folder-open'], application: ['Application Status', 'info'], notifications: ['Notifications', 'bell'],
  };
  const historyStorage = window.terraActiveHistory;
  const historyChannel = typeof BroadcastChannel === 'function' ? new BroadcastChannel('terrascope-analysis-history') : null;
  const historySelection = new Set();
  const historyPageSizes = [10, 20, 50];
  let historyPageSize = 10;
  let historyPageIndex = 0;
  let historyQuery = '';
  const imageryKey = 'terrascope.esriWorldImagery.v1';
  const bundledImageryKey = window.TERRASCOPE_WORLD_IMAGERY_KEY || '';
  const main = document.querySelector('#main');
  const toast = document.querySelector('#toast');
  let toastTimeout;

  function scopedKey(key) {
    const account = window.terraStaff.account();
    return account ? `${key}.${account.id}` : key;
  }

  function loadImageryKey() {
    try { return localStorage.getItem(scopedKey(imageryKey)) || ''; }
    catch { return ''; }
  }

  const browserImageryKey = loadImageryKey();
  const state = {models: [], metrics: [], philippineMetrics: [], defaultModel: null, health: null, loading: true, history: [], historyLoading: true, metric: 'accuracy', esriKey: browserImageryKey || bundledImageryKey, customImageryKey: Boolean(browserImageryKey)};

  function notify(message) {
    clearTimeout(toastTimeout);
    toast.textContent = message;
    toast.hidden = false;
    toastTimeout = setTimeout(() => { toast.hidden = true; }, 3600);
  }
  window.notifyTerraScope = notify;

  let historyRead = 0;
  async function refreshHistory() {
    const read = ++historyRead;
    let saved;
    let failed = false;
    try {
      saved = await historyStorage.list();
    } catch {
      failed = true;
      if (state.historyLoading) saved = historyStorage.readLegacy();
    }
    if (read !== historyRead) return;
    const firstLoad = state.historyLoading;
    state.historyLoading = false;
    state.historyLoadFailed = failed;
    if (saved) {
      state.history = [...state.history.filter(entry => entry.session_only), ...saved].sort((a, b) =>
        (Date.parse(b.timestamp) || 0) - (Date.parse(a.timestamp) || 0));
      const ids = new Set(state.history.map(entry => entry.id));
      for (const id of historySelection) if (!ids.has(id)) historySelection.delete(id);
    }
    try {
      const estimate = staff.account() ? null : await navigator.storage?.estimate?.();
      if (read !== historyRead) return;
      state.browserStorageNearLimit = Boolean(estimate?.quota && estimate.usage / estimate.quota >= .9);
    } catch { /* Storage estimates are optional. */ }
    if (read !== historyRead) return;
    window.dispatchEvent(new Event('terra-history-changed'));
    if (['history', 'dashboard', 'explorer'].includes(currentPage)) {
      draw();
      if (firstLoad && currentPage === 'history' && currentTarget) document.getElementById(currentTarget)?.scrollIntoView({block: 'center'});
    }
  }

  async function recordAnalysis(entry, reportAssets, details, original) {
    entry.id = entry.analysis_id ?? window.crypto.randomUUID?.() ?? Array.from(window.crypto.getRandomValues(new Uint32Array(4)), value => value.toString(16)).join('-');
    window.terraContributions?.invalidate(entry.analysis_owner_id);
    let warning = '';
    if (!state.historySessionOnly && (!staff.account() || staff.user())) {
      try {
        if (await historyStorage.add(entry, reportAssets, details, original)) {
          state.historyWriteIssue = '';
          await refreshHistory();
          historyChannel?.postMessage(staff.account()?.id || 'guest');
          const savedCount = state.history.filter(item => !item.session_only).length;
          if (savedCount >= 90) notify(`${savedCount} of ${historyStorage.limit} analyses saved. Manage space in Analysis History.`);
          else if (state.browserStorageNearLimit) notify('Browser storage is nearly full. Manage space in Analysis History.');
          return entry;
        }
        warning = 'History is full. Delete saved analyses to make room, or export this result.';
      } catch (error) {
        warning = error.name === 'QuotaExceededError'
          ? 'Browser storage is full. Free up space or export this result.'
          : 'History could not save this result. Export it to keep a copy.';
        state.historyWriteIssue = warning;
      }
    }
    const temporary = {...entry, session_only: true, reportAssets:{...reportAssets, ...details}};
    state.history.unshift(temporary);
    if (currentPage === 'history') draw();
    if (warning) notify(warning);
    return {...temporary, historyWarning: warning};
  }

  window.countPersonalSavedAnalyses = id => state.historyLoading || state.historyLoadFailed || staff.user()?.id !== id ? null :
    state.history.filter(item => !item.session_only).length;

  function downloadTerraScopeFile(content, type, name) {
    const url = URL.createObjectURL(new Blob([content], {type}));
    const link = document.createElement('a');
    link.href = url;
    link.download = name;
    link.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  }

  async function saveAnalysisExplanation(result, explanation) {
    if (result.session_only) {
      const entry = state.history.find(item => item.id === result.id);
      if (entry?.reportAssets) entry.reportAssets.grad_cam = explanation;
      return;
    }
    try {
      if (await historyStorage.saveExplanation(result.id, explanation)) return;
    } catch { /* The current result can still export its generated explanation. */ }
    notify('The Grad-CAM was generated. Analysis History could not save a copy.');
  }
  window.saveAnalysisExplanation = saveAnalysisExplanation;

  async function exportAnalysis(result, format = 'json') {
    const stem = (result.filename || 'analysis').replace(/\.[^.]+$/, '').replace(/[^a-z0-9_-]+/gi, '-').slice(0, 70);
    const date = /^\d{4}-\d{2}-\d{2}/.exec(result.timestamp || '')?.[0] || 'undated';
    const filename = `terrascope-${stem}-${date}.${format}`;
    if (staff.user()) {
      try {
        if (result.analysis_owner_id !== staff.user().id) throw new Error('This analysis does not belong to your workspace.');
        const exported = await window.terraWorkspaceRequest('/analyses/' + encodeURIComponent(result.id) + '/exports/' + format,
          'POST', {location:result.location});
        window.terraContributions?.invalidate(staff.user().id);
        if (!exported.recorded) {
          if (format === 'json' && exported.analysis_mode === 'multi_patch' && exported.patches) {
            exported.confidence_distribution = {original:window.terraConfidence.distribution(exported.patches)};
          }
          downloadTerraScopeFile(JSON.stringify(exported, null, 2), format === 'geojson' ? 'application/geo+json' : 'application/json', filename);
          return;
        }
      } catch (error) {
        if (error.name !== 'AbortError') notify(error.message);
        return;
      }
    }
    if (format === 'geojson') {
      const features = (result.patches || result.map_patches || []).filter(patch => patch.geographic_footprint).map(patch => ({
        type: 'Feature', geometry: patch.geographic_footprint,
        properties: {row: patch.row + 1, column: patch.column + 1, land_cover: patch.predicted_class, confidence: patch.original_confidence ?? patch.confidence,
          checkpoint_sha256: result.checkpoint_sha256, model_release: result.model_release, date: result.timestamp},
      }));
      downloadTerraScopeFile(JSON.stringify({type:'FeatureCollection', features}), 'application/geo+json', filename);
      return;
    }
    const {preview_data_url, classification_grid_data_url, thumbnail, grad_cam, reportAssets, analysis_owner_id, ...data} = result;
    const confidenceDistribution = data.analysis_mode === 'multi_patch' && data.patches ? {original: window.terraConfidence.distribution(data.patches)} : data.confidence_distribution;
    downloadTerraScopeFile(JSON.stringify({...data, schema_version: 1, displayed_confidence_mode:'original', confidence_distribution:confidenceDistribution}, null, 2),
      'application/json', filename);
  }

  const apiURL = (path) => location.protocol === 'file:'
    ? `http://127.0.0.1:8000${path.startsWith('/') ? path : `/${path}`}`
    : path;

  function renderSavedPatchConfidence(result) {
    const rows = window.patchConfidenceRows?.(result.confidence_summary) || [];
    if (!rows.length) return '';
    const [[meanLabel, mean], ...details] = rows;
    return `<details class="saved-patch-confidence"><summary>${escapeHTML(meanLabel)} <strong>${escapeHTML(mean)}</strong> original</summary>
      <dl class="panel-scroll" tabindex="0" aria-label="Patch confidence details">${details.map(([label, value]) => `<div><dt>${escapeHTML(label)}</dt><dd>${escapeHTML(value)}</dd></div>`).join('')}</dl>
    </details>`;
  }

  Object.assign(window, {icon, escapeHTML, formatClass, describeClass, formatPercent, formatDate, recordAnalysis, apiURL, renderSavedPatchConfidence, downloadTerraScopeFile, exportAnalysis});

  function heading(title, subtitle, action = '') {
    return `<header class="page-heading"><div><h1>${title}</h1><p>${subtitle}</p></div>${action}</header>`;
  }

  const measures = {accuracy: 'Accuracy', precision: 'Macro precision', recall: 'Macro recall', f1: 'Macro F1'};

  function renderCalibrationReport() {
    const confidence = window.terraConfidence;
    const models = state.models.filter(model => model.available || model.calibration);
    if (!models.length) return '';
    const count = value => Number.isInteger(value) ? value.toLocaleString() : '—';
    const decimal = value => Number.isFinite(value) ? value.toFixed(4) : '—';
    const metrics = [
      ['Mean prediction confidence', 'mean_confidence', formatPercent],
      ['Classification accuracy', 'accuracy', formatPercent],
      ['Expected calibration error', 'ece', formatPercent],
      ['Negative log-likelihood', 'nll', decimal],
      ['Brier score', 'brier', decimal],
    ];
    return `<section class="panel content-card" aria-labelledby="calibration-title"><h2 id="calibration-title" class="section-title">${icon('target')} Confidence calibration evaluation</h2>
      <p class="quiet">Temperature scaling adjusts class probabilities during evaluation. Analyses display original confidence scores.</p>
      <div class="calibration-report-list">${models.map(({name, training_domain, calibration}) => {
        const report = calibration?.report;
        const status = confidence.status(calibration);
        const metricRows = report?.original && report?.calibrated ? metrics.map(([label, key, format]) =>
          `<tr><th scope="row">${label}</th><td>${format(report.original[key])}</td><td>${format(report.calibrated[key])}</td></tr>`).join('') : '';
        const classCounts = report?.validation_class_counts ? Object.entries(report.validation_class_counts) : [];
        const originalClasses = Array.isArray(report?.original?.per_class) ? report.original.per_class : [];
        const calibratedClasses = new Map((Array.isArray(report?.calibrated?.per_class) ? report.calibrated.per_class : []).map(row => [row.class_name, row]));
        const changeInterval = report?.evaluation_nll_change_95_interval;
        const sampleInfo = Number.isInteger(report?.validation_count) || Number.isInteger(report?.evaluation_count) || Number.isFinite(calibration?.temperature);
        return `<details class="calibration-report-model"><summary><span>${escapeHTML(name)}</span><strong>${escapeHTML(status)}</strong></summary><div class="panel-scroll" role="region" aria-label="Calibration report for ${escapeHTML(name)}" tabindex="0">
          ${training_domain ? `<p class="quiet">${escapeHTML(training_domain)}</p>` : ''}
          ${calibration?.reason ? `<p class="quiet">${escapeHTML(calibration.reason)}</p>` : ''}
          ${sampleInfo ? `<dl class="detail-list">
            ${Number.isInteger(report?.validation_count) ? `<div><dt>Validation images</dt><dd>${count(report.validation_count)}</dd></div>` : ''}
            ${Number.isInteger(report?.evaluation_count) ? `<div><dt>Evaluation images</dt><dd>${count(report.evaluation_count)}</dd></div>` : ''}
            ${Number.isFinite(calibration?.temperature) ? `<div><dt>Temperature</dt><dd>${decimal(calibration.temperature)}</dd></div>` : ''}
            ${Number.isInteger(report?.validation_geographic_groups) ? `<div><dt>Validation geographic groups</dt><dd>${count(report.validation_geographic_groups)}</dd></div>` : ''}
            ${Number.isInteger(report?.evaluation_geographic_groups) ? `<div><dt>Evaluation geographic groups</dt><dd>${count(report.evaluation_geographic_groups)}</dd></div>` : ''}
            ${typeof report?.evaluation_independent === 'boolean' ? `<div><dt>Evaluation basis</dt><dd>${report.evaluation_independent ? 'Independent set' : 'Exploratory'}</dd></div>` : ''}
          </dl>` : ''}
          ${metricRows ? `<div class="table-wrap"><table class="data-table"><thead><tr><th scope="col">Evaluation metric</th><th scope="col">Original</th><th scope="col">Calibrated</th></tr></thead><tbody>${metricRows}</tbody></table></div>` : ''}
          ${typeof report?.confidence_interpretation === 'string' ? `<p class="quiet">${escapeHTML(report.confidence_interpretation)}</p>` : ''}
          ${Array.isArray(changeInterval) && changeInterval.length === 2 && changeInterval.every(Number.isFinite) ? `<p class="quiet">95% interval for change in negative log-likelihood · ${decimal(changeInterval[0])} to ${decimal(changeInterval[1])}</p>` : ''}
          ${typeof report?.uncertainty_basis === 'string' ? `<p class="quiet">${escapeHTML(report.uncertainty_basis)}</p>` : ''}
          ${classCounts.length ? `<details class="calibration-report-classes"><summary>Validation images by class</summary><dl class="detail-list">${classCounts.map(([label, value]) => `<div><dt>${escapeHTML(formatClass(label))}</dt><dd>${count(value)}</dd></div>`).join('')}</dl></details>` : ''}
          ${originalClasses.length ? `<details class="calibration-report-classes"><summary>Evaluation by class</summary><div class="table-wrap"><table class="data-table"><thead><tr><th scope="col">Class</th><th scope="col">Patches</th><th scope="col">Mean original confidence</th><th scope="col">Mean calibrated confidence</th><th scope="col">Accuracy</th></tr></thead><tbody>${originalClasses.map(row => `<tr><th scope="row">${escapeHTML(formatClass(row.class_name))}</th><td>${count(row.support)}</td><td>${formatPercent(row.mean_confidence)}</td><td>${formatPercent(calibratedClasses.get(row.class_name)?.mean_confidence)}</td><td>${formatPercent(row.accuracy)}</td></tr>`).join('')}</tbody></table></div></details>` : ''}
          ${typeof report?.reliability_url === 'string' && report.reliability_url.startsWith('/api/calibration/') ? `<a class="button" href="${escapeHTML(apiURL(report.reliability_url))}" target="_blank" rel="noopener">Open reliability diagram</a>` : ''}
        </div></details>`;
      }).join('')}</div>
    </section>`;
  }

  function renderPhilippineDatasetSplit() {
    const split = state.philippineMetrics.find(model => model.dataset_split)?.dataset_split;
    if (!split) return '';
    const columns = [['Total patches', 'total'], ['Training', 'train'], ['Validation', 'validation'], ['Test', 'test']];
    return `<dl class="model-dataset-counts" aria-label="Philippine dataset split">${columns.map(([label, key]) =>
      `<div><dt>${label}</dt><dd>${split[key].toLocaleString()}</dd></div>`).join('')}</dl>`;
  }

  function renderPhilippineEvaluation() {
    const details = state.philippineMetrics.find(model => model.id === 'philippines_convnext_tiny')?.evaluation_details;
    if (!details) return '';
    const {class_names: classes, confusion_matrix: matrix, per_class: scores, test_images: total} = details;
    return `<section class="panel content-card" aria-labelledby="patch-evaluation-title">
      <h2 class="section-title" id="patch-evaluation-title">${icon('target')} Philippine ConvNeXt-Tiny class evaluation</h2>
      <p class="quiet">${total.toLocaleString()} held-out patches from the frozen study split. Each row of the matrix shows the verified class. Each column shows the model prediction.</p>
      <details class="calibration-report-model"><summary>Confusion matrix</summary>
        <div class="table-wrap panel-scroll" tabindex="0" aria-label="Scroll confusion matrix">
          <table class="data-table"><caption class="sr-only">Confusion matrix with reference classes in rows and predictions in columns</caption>
            <thead><tr><th scope="col">Verified class</th>${classes.map(label => `<th scope="col">${escapeHTML(formatClass(label))}</th>`).join('')}</tr></thead>
            <tbody>${matrix.map((row,index) => `<tr><th scope="row">${escapeHTML(formatClass(classes[index]))}</th>
              ${row.map((count,column) => `<td>${column === index ? `<strong>${count}</strong>` : count}</td>`).join('')}</tr>`).join('')}</tbody>
          </table></div></details>
      <details class="calibration-report-model"><summary>Per-class precision, recall and F1</summary>
        <div class="table-wrap panel-scroll" tabindex="0" aria-label="Scroll per-class metrics">
          <table class="data-table"><caption class="sr-only">Classification metrics by class on the held-out Philippine test split</caption>
            <thead><tr><th scope="col">Class</th><th scope="col">Precision</th><th scope="col">Recall</th><th scope="col">F1</th><th scope="col">Test patches</th></tr></thead>
            <tbody>${scores.map(row => `<tr><th scope="row">${escapeHTML(formatClass(row.class_name))}</th>
              <td>${formatPercent(row.precision,2)}</td><td>${formatPercent(row.recall,2)}</td><td>${formatPercent(row.f1,2)}</td>
              <td>${row.support.toLocaleString()}</td></tr>`).join('')}</tbody>
          </table></div></details>
    </section>`;
  }

  function modelsPage() {
    const hasPhilippineResults = state.philippineMetrics.length > 0;
    const models = [...(hasPhilippineResults ? state.philippineMetrics : state.metrics)].sort((a, b) => b[state.metric] - a[state.metric]);
    const unverified = state.models.some(model => model.evaluation_verified === false);
    const header = heading('Model Comparison', hasPhilippineResults
      ? 'The fine-tuned model and original EuroSAT baseline evaluated on the same Philippine patches.'
      : 'Performance on the original EuroSAT test set.');
    if (!models.length) return `${header}<div class="stack"><section class="panel empty-state">${icon('bar-chart-3')}<h2>${state.loading ? 'Loading evaluation results' : 'Evaluation results unavailable'}</h2><p class="quiet">${state.loading ? 'Reading the model comparison data.' : 'Check the server connection and try again in Settings.'}</p></section>${renderCalibrationReport()}</div>`;
    const cards = models.map((model, index) => `<article id="model-${escapeHTML(model.id)}" class="panel model-card${index === 0 ? ' model-card--best' : ''}">
      <header><h2>${escapeHTML(model.name)}</h2><span class="pill">${model.id === state.defaultModel ? 'Default' : model.id === 'philippines_eurosat_baseline' || model.id === 'baseline_cnn' ? 'Baseline' : index === 0 ? `Top ${escapeHTML(measures[state.metric])}` : 'Alternative'}</span></header>
      <span class="model-accuracy">${formatPercent(model.accuracy, 2)}</span><span class="quiet">Test accuracy</span>
      <dl>${Object.entries(measures).slice(1).map(([key, label]) => `<div><dt>${label}</dt><dd>${formatPercent(model[key], 2)}</dd></div>`).join('')}</dl>
      <p class="model-source">${escapeHTML(model.source || 'Imported evaluation')} · ${Number(model.test_images).toLocaleString()} test images${model.release_id ? ` · ${escapeHTML(model.release_id)}` : ''}${Array.isArray(model.accuracy_interval) ? ` · 95% interval ${model.accuracy_interval.map(value=>formatPercent(value,2)).join('–')}` : ''}</p>
    </article>`).join('');
    const tabs = Object.entries(measures).map(([key, label]) => `<button type="button" data-metric="${key}" aria-pressed="${key === state.metric}">${label}</button>`).join('');
    const bars = models.map((model) => `<div class="comparison-bar"><span>${escapeHTML(model.name)}</span><span class="bar-track" aria-hidden="true"><span style="width:${Math.min(100, Math.max(0, Number(model[state.metric]) * 100 || 0))}%"></span></span><strong>${formatPercent(model[state.metric], 2)}</strong></div>`).join('');
    const rows = models.map((model, index) => `<tr${index === 0 ? ' class="best-row"' : ''}><th scope="row">${escapeHTML(model.name)}</th>${Object.keys(measures).map((key) => `<td>${formatPercent(model[key], 2)}</td>`).join('')}<td>${Number(model.test_images).toLocaleString()}</td></tr>`).join('');
    const datasetSplit = renderPhilippineDatasetSplit();
    const datasetSection = datasetSplit ? `<section class="panel content-card" aria-labelledby="philippine-split-title">
      <h2 class="section-title" id="philippine-split-title">Philippine dataset split</h2>
      ${datasetSplit}
    </section>` : '';
    const readingNote = hasPhilippineResults
      ? `Both models were evaluated on the same Philippine test set of ${Number(models[0].test_images).toLocaleString()} patches across ${Number(models[0].geographic_groups)} geographic groups.`
      : 'These benchmark results use labeled EuroSAT images from Europe.';
    const historical = hasPhilippineResults && state.metrics.length ? `<section class="panel content-card"><h2 class="section-title">${icon('clipboard-list')} Original EuroSAT benchmark</h2><div class="table-wrap"><table class="data-table"><thead><tr><th scope="col">Model</th><th scope="col">Test accuracy</th><th scope="col">Test images</th></tr></thead><tbody>${state.metrics.map(model => `<tr id="model-${escapeHTML(model.id)}"><th scope="row">${escapeHTML(model.name)}</th><td>${formatPercent(model.accuracy, 2)}</td><td>${Number(model.test_images).toLocaleString()}</td></tr>`).join('')}</tbody></table></div></section>` : '';
    return `${header}<div class="stack">${unverified ? '<p class="panel content-card" role="status">No verified evaluation is linked to the installed Philippine checkpoint. The EuroSAT figures below are historical.</p>' : ''}${datasetSection}<section class="card-grid" aria-label="Model performance">${cards}</section>
      <div class="split"><section class="panel content-card" aria-labelledby="comparison-title"><h2 class="section-title" id="comparison-title">${icon('bar-chart-3')} Test-set performance</h2><div class="comparison-tabs" aria-label="Metric">${tabs}</div><div class="comparison-bars" aria-label="${measures[state.metric]}">${bars}</div></section>
      <section class="panel content-card"><h2 class="section-title">${icon('info')} Reading the results</h2><p class="quiet">${readingNote} Macro precision, recall and F1 give each land-cover class equal weight.</p>${hasPhilippineResults && models[0].evaluation_note ? `<p class="quiet">${escapeHTML(models[0].evaluation_note)}</p>` : ''}</section></div>
      <section class="panel content-card"><h2 class="section-title">${icon('clipboard-list')} Evaluation summary</h2><div class="table-wrap"><table class="data-table"><thead><tr><th scope="col">Model</th>${Object.values(measures).map((label) => `<th scope="col">${label}</th>`).join('')}<th scope="col">Test images</th></tr></thead><tbody>${rows}</tbody></table></div></section>${renderPhilippineEvaluation()}${historical}${renderCalibrationReport()}</div>`;
  }

  function historyCapacity() {
    const limit = historyStorage.limit;
    const saved = state.history.filter(entry => !entry.session_only).length;
    const temporary = state.history.length - saved;
    const room = Math.max(0, limit - saved);
    const nearLimit = saved >= .9 * limit;
    const warning = state.historyLoadFailed ? 'Analysis storage is unavailable. Reload to retry.' :
      state.historyWriteIssue || (state.browserStorageNearLimit ? 'Browser storage is nearly full.' : '');
    return `<section class="panel history-capacity" aria-labelledby="history-capacity-title">
      <div class="history-capacity-heading"><h2 id="history-capacity-title">${icon('database')} History capacity</h2>
        <strong>${state.historyLoading ? 'Loading saved analyses…' : `${saved} of ${limit} analyses saved`}</strong></div>
      ${state.historyLoading ? '' : `<progress aria-labelledby="history-capacity-title" max="${limit}" value="${Math.min(saved, limit)}"></progress>
        <p class="quiet">${Math.round(saved / limit * 100)}% of record capacity used · ${room} remaining</p>`}
      <div class="history-preference"><label><input type="checkbox" data-history-session ${state.historySessionOnly ? 'checked' : ''}> Keep new results in this tab only</label>
        ${temporary ? `<span class="quiet">${temporary} in this tab only</span>` : ''}</div>
      ${nearLimit ? `<p class="history-capacity-warning" role="status">${room ? 'History is nearing its limit.' : 'History is full. Delete saved analyses to make room for future results.'}</p>` : ''}
      ${warning ? `<p class="history-capacity-warning" role="status">${escapeHTML(warning)}</p>` : ''}
    </section>`;
  }

  function historyPage() {
    const filtered = historyQuery ? state.history.filter(entry => [entry.filename,entry.model_name,entry.predicted_class,
      entry.dominant_class,entry.location?.label,entry.id].some(value => String(value || '').toLowerCase().includes(historyQuery.toLowerCase()))) : state.history;
    const total = filtered.length;
    const pageCount = Math.max(1, Math.ceil(total / historyPageSize));
    const linkedRow = currentTarget ? filtered.findIndex(entry => `entry-${entry.id}` === currentTarget) : -1;
    if (linkedRow >= 0) historyPageIndex = Math.floor(linkedRow / historyPageSize);
    historyPageIndex = Math.min(historyPageIndex, pageCount - 1);
    const start = historyPageIndex * historyPageSize;
    const end = Math.min(start + historyPageSize, total);
    const rows = filtered.slice(start, end).map((entry) => {
      const thumb = /^data:image\/(?:jpeg|png|webp);base64,/.test(entry.thumbnail || '') ? `<img class="history-image" src="${escapeHTML(entry.thumbnail)}" alt="">` : '';
      const location = entry.location;
      const multiPatch = entry.analysis_mode === 'multi_patch';
      const coordinates = Number.isFinite(location?.latitude) && Number.isFinite(location?.longitude) ? `${location.latitude.toFixed(4)}, ${location.longitude.toFixed(4)}` : '';
      const place = coordinates ? `<a class="history-map-link" href="#explorer/pin-${encodeURIComponent(entry.id)}" title="View analysis at ${coordinates}">${icon('map-pin')}${escapeHTML(location.label || coordinates)}</a>` : '—';
      const cover = multiPatch ? (entry.class_distribution || []).slice(0, 3).map(item => `${formatClass(item.class_name)} ${formatPercent(item.coverage_share)}`).join(' · ') : formatClass(entry.predicted_class);
      const distributionTitle = multiPatch ? `${entry.distribution_basis || 'Patch-based image coverage estimate.'} ${entry.area_note || ''}` : '';
      const acquisition = entry.imagery_provenance?.scene_date_min;
      const imageSource = acquisition ? `<br><small class="quiet">Sentinel-2 · ${escapeHTML(acquisition)}</small>` : '';
      const confidence = multiPatch
        ? renderSavedPatchConfidence(entry) || '<span class="quiet" title="Run this analysis again to calculate confidence statistics.">Summary unavailable</span>'
        : `<span>${formatPercent(window.terraConfidence.score(entry))} original</span>`;
      const id = escapeHTML(entry.id);
      const name = escapeHTML(entry.filename || 'Satellite image');
      return `<tr id="entry-${id}" class="history-row" role="row">
        <td class="history-select-cell" role="cell"><input type="checkbox" data-history-select="${id}" aria-label="Select ${name}"></td>
        <th class="history-name" scope="row" role="rowheader"><div class="history-image-label">${thumb}<div>${name}${entry.is_sample ? ' <span class="pill">Sample</span>' : ''}${entry.session_only ? ' <span class="pill">Tab only</span>' : ''}${imageSource}</div></div></th>
        <td role="cell" data-label="Location">${place}</td>
        <td role="cell" data-label="Land cover"><span class="pill" title="${escapeHTML(distributionTitle)}">${multiPatch ? 'Multi-patch · ' : ''}${escapeHTML(cover || '—')}</span></td>
        <td role="cell" data-label="Model">${escapeHTML(entry.model_name || '—')}</td>
        <td role="cell" data-label="Confidence">${confidence}</td>
        <td role="cell" data-label="Analyzed" class="history-date">${escapeHTML(formatDate(entry.timestamp))}<div class="history-row-actions"><button type="button" class="button" data-history-open="${id}">Open Analysis</button><button type="button" class="button" data-history-pdf="${id}" aria-label="Download PDF Report for ${name}">Download PDF Report</button><button type="button" class="button" data-history-export="${id}">Export JSON</button>${entry.map_patches?.length ? `<button type="button" class="button" data-history-geojson="${id}">GeoJSON</button>` : ''}<button type="button" class="button" data-history-delete="${id}" aria-label="Delete ${name}">Delete</button></div></td>
      </tr>`;
    }).join('');
    return `${heading('Analysis History', staff.user() ? 'Manage analyses saved in your private workspace.' : 'Manage satellite analyses stored in this browser.')}${historyCapacity()}
      ${state.history.length ? `<form class="history-preference panel content-card" data-history-search><label>Search history <input type="search" name="query" value="${escapeHTML(historyQuery)}" placeholder="File, location, or land cover"></label><button class="button" type="submit">Search</button></form>` : ''}
      ${rows ? `<section class="panel history-panel" aria-label="Saved analyses">
        <div class="history-pagination" role="group" aria-label="History pagination">
          <span class="quiet" role="status">Showing ${start + 1}–${end} of ${total} results</span>
          <label class="sr-only" for="history-page-size">Results per page</label>
          <select id="history-page-size" data-history-size>${historyPageSizes.map(size => `<option value="${size}" ${size === historyPageSize ? 'selected' : ''}>${size} per page</option>`).join('')}</select>
          <div class="history-page-buttons">
            <button type="button" class="button" data-history-page="-1" aria-label="Previous page" ${historyPageIndex === 0 ? 'disabled' : ''}>${icon('chevron-left')}</button>
            <span class="quiet">${historyPageIndex + 1} / ${pageCount}</span>
            <button type="button" class="button" data-history-page="1" aria-label="Next page" ${historyPageIndex >= pageCount - 1 ? 'disabled' : ''}>${icon('chevron-right')}</button>
          </div>
        </div>
        <div class="history-toolbar">
          <label title="Select analyses across all pages"><input type="checkbox" data-history-select-all> Select all<span class="sr-only"> across all pages</span></label>
          <span class="quiet" data-history-selected role="status"></span>
          <button class="button history-delete-button" type="button" data-history-delete-selected disabled>${icon('trash-2')} Delete selected</button>
        </div>
        <div class="table-wrap history-scroll" data-history-scroll role="region" aria-label="Analysis results" tabindex="0">
          <table class="data-table history-table" role="table" aria-label="Saved analyses">
            <thead role="rowgroup"><tr role="row"><th role="columnheader" scope="col" aria-label="Select"></th><th role="columnheader" scope="col">Image</th><th role="columnheader" scope="col">Location</th><th role="columnheader" scope="col">Land cover</th><th role="columnheader" scope="col">Model</th><th role="columnheader" scope="col">Confidence</th><th role="columnheader" scope="col">Analyzed</th></tr></thead>
            <tbody role="rowgroup">${rows}</tbody>
          </table>
        </div>
      </section>` : state.historyLoading ? '' : `<section class="panel empty-state">${icon('history')}<h2>${state.historyLoadFailed ? 'Saved analyses unavailable' : historyQuery ? 'No matching analyses' : 'No analyses yet'}</h2><p class="quiet">${state.historyLoadFailed ? 'Reload the page to retry.' : historyQuery ? 'Try a different search.' : 'Your results will appear here after you classify an image.'}</p><a href="#analysis" class="button button-primary">${icon('scan-line')} Analyze an image</a></section>`}`;
  }

  let datasetTab = 'eurosat';
  const datasetTabs = [['eurosat', 'EuroSAT Dataset'], ['philippines', 'Philippine Satellite Dataset'], ['preparation', 'Data Preparation'], ['categories', 'Classification Categories']];
  const euroClasses = classes.filter(([name]) => !['Cropland', 'Grassland'].includes(name));
  const euroCounts = {AnnualCrop: 3000, Forest: 3000, HerbaceousVegetation: 3000, Highway: 2500, Industrial: 2500, Pasture: 2000, PermanentCrop: 2500, Residential: 3000, River: 2500, SeaLake: 3000};
  const referenceCards = {
    AnnualCrop: ['annual-crop', '#e6dc70', 'Fields cultivated on a seasonal or annual cycle.'],
    Forest: ['forest', '#69ecaf', 'Areas dominated by continuous tree canopy.'],
    HerbaceousVegetation: ['herbaceous', '#b6d976', 'Low-growing vegetation with little woody cover.'],
    Highway: ['highway', '#efae72', 'Major road corridors and their immediate surroundings.'],
    Industrial: ['industrial', '#c2a8f4', 'Industrial facilities, warehouses, and large developed lots.'],
    Pasture: ['pasture', '#92d5ac', 'Managed grasslands used for grazing.'],
    PermanentCrop: ['permanent-crop', '#d6c484', 'Multi-year crops, orchards, and plantations.'],
    Residential: ['residential', '#ef9fb8', 'Built-up areas primarily occupied by housing.'],
    River: ['river', '#69cadf', 'Flowing inland water channels and their banks.'],
    SeaLake: ['sea-lake', '#91a9f0', 'Larger bodies of standing or coastal water.'],
  };

  function datasetPage() {
    const philippine = datasetTab === 'philippines';
    const shownClasses = philippine ? philippineClasses.map(key => classes.find(([raw]) => raw === key)) : euroClasses;
    const cards = shownClasses.map(([raw, name, symbol, description]) => {
      const [asset, color, referenceDescription] = referenceCards[raw] || ['', '#70f5b2', description];
      const image = philippine ? `philippine-patches/${raw}.png` : `figma-gallery/${asset}.webp`;
      const imageDescription = philippine ? 'Philippine satellite patch' : 'reference satellite image';
      const title = raw === 'SeaLake' ? 'Sea/Lake' : name;
      return `<article class="dataset-category dataset-class" id="class-${raw}" data-category="${raw}" style="--category-color:${color}">
        <img src="assets/${image}" alt="${escapeHTML(title)} ${imageDescription}" loading="lazy">
        <div><h3>${icon(symbol)}${escapeHTML(title)}</h3><p>${escapeHTML(philippine ? description : referenceDescription)}</p></div>
      </article>`;
    }).join('');
    const categories = `<section class="panel dataset-category-panel">
      <header class="dataset-panel-header">
        <div class="dataset-gallery-heading"><span>${icon('layers')}</span><div><h2>Land-Cover Categories</h2><p>${philippine ? 'Examples for the Philippine model’s eight classes' : 'Visual references for the ten-class schema'}</p></div></div>
        <select class="dataset-filter" aria-label="Filter category reference images" data-dataset-filter><option value="">All categories</option>${shownClasses.map(([raw, name]) => `<option value="${raw}">${escapeHTML(name)}</option>`).join('')}</select>
      </header>
      <div class="dataset-category-grid">${cards}</div>
      <p class="dataset-caption">${philippine ? 'Philippine reference patches illustrate the eight land-cover classes.' : 'Reference imagery: Esri World Imagery. These patches illustrate visual characteristics. See the Philippine Satellite Dataset tab for Philippine examples.'}</p>
    </section>`;
    const eurosat = `<div class="dataset-overview"><section class="panel dataset-info"><header class="dataset-panel-header"><h2>${icon('satellite')} EuroSAT Dataset</h2></header><div class="dataset-panel-body"><p>European Sentinel-2 land-use and land-cover benchmark.</p><div class="dataset-facts"><div><strong>27,000</strong><span>Published patches</span></div><div><strong>64 × 64</strong><span>Pixels per patch</span></div><div><strong>10</strong><span>Categories</span></div></div><a class="source-link" href="https://github.com/phelber/EuroSAT" target="_blank" rel="noopener">Visit EuroSAT dataset ${icon('external-link')}</a></div></section><section class="panel dataset-info"><header class="dataset-panel-header"><h2>${icon('bar-chart-3')} Published Class Composition</h2></header><div class="dataset-composition">${euroClasses.map(([raw, name]) => `<div><i style="background:${window.landCoverColor?.(raw) || '#65dfaf'}"></i><span>${escapeHTML(name)}</span><strong>${euroCounts[raw].toLocaleString()}</strong></div>`).join('')}</div></section></div>${categories}`;
    const datasetSplit = renderPhilippineDatasetSplit();
    const philippines = `<div class="dataset-overview">
      <section class="panel dataset-info"><header class="dataset-panel-header"><h2>${icon('satellite')} Philippine Satellite Dataset</h2></header>
        <div class="dataset-panel-body">
          <p>Manually reviewed Philippine Sentinel-2 RGB patches used to fine-tune the eight-class model.</p>
          ${datasetSplit || `<p role="status">${state.loading ? 'Loading the verified dataset split…' : 'Verified dataset counts are currently unavailable.'}</p>`}
          <p>64 × 64 pixels per patch at 10 meters per pixel.</p>
        </div>
      </section>
      <section class="panel dataset-info"><header class="dataset-panel-header"><h2>${icon('map')} Geographic Coverage</h2></header>
        <div class="dataset-panel-body"><p>Nearby and related patches stay in the same split. The test split measures performance on held-out Philippine locations.</p><a href="#models" class="source-link">View Model Comparison ${icon('arrow-right')}</a></div>
      </section>
    </div>${categories}`;
    const preparation = `<section class="panel dataset-info"><header class="dataset-panel-header"><h2>${icon('layers')} Image Preparation Workflow</h2></header><div class="dataset-workflow"><div><b>Satellite imagery</b><p>Start with Sentinel-2 RGB patches.</p></div><div><b>Review labels</b><p>Use the reviewed Philippine land-cover labels.</p></div><div><b>Map categories</b><p>Combine crop classes into Cropland and grass classes into Grassland.</p></div><div><b>Geographic split</b><p>Keep related locations together when splitting the dataset.</p></div><div><b>Model input</b><p>Apply the selected checkpoint’s saved image preprocessing.</p></div></div></section>`;
    const content = datasetTab === 'eurosat' ? eurosat : philippine ? philippines : datasetTab === 'preparation' ? preparation : categories;
    return `<div class="dataset-page"><header class="page-heading"><div><span class="eyebrow dataset-eyebrow">Data &amp; provenance</span><h1>Dataset Explorer</h1><p>Explore reference datasets, class definitions, and the image-preparation workflow.</p></div></header><div class="dataset-tabs" role="tablist" aria-label="Dataset sections">${datasetTabs.map(([key, label]) => `<button type="button" role="tab" data-dataset-tab="${key}" aria-selected="${datasetTab === key}">${label}</button>`).join('')}</div><div class="dataset-content">${content}</div></div>`;
  }

  function aboutPage() {
    return window.renderTerraScopeAbout(state.philippineMetrics, state.models, state.health?.database_engine);
  }

  function settingsPage() {
    const appearance = window.themeSettings();
    if (staff.user()?.role !== 'administrator') {
      return `${heading('Settings', 'Manage this browser’s appearance.')}${appearance}`;
    }
    const selected = state.models.find((model) => model.id === state.defaultModel);
    const available = state.models.filter((model) => model.available).length;
    const imageryStatus = state.customImageryKey ? 'Using a key saved in this browser.'
      : state.esriKey ? 'Esri World Imagery is configured in this copy of TerraScope.'
      : 'Satellite view currently uses NASA Blue Marble.';
    return `${heading('Settings', 'Manage your satellite imagery, inference service, and analysis history.')}
      <div class="split"><section class="panel content-card"><h2 class="section-title">${icon('cpu')} Inference service</h2><dl class="detail-list"><div><dt>Connection</dt><dd>${state.loading ? 'Checking' : state.health ? 'Connected' : 'Offline'}</dd></div><div><dt>Default model</dt><dd>${escapeHTML(selected?.name || 'Unavailable')}</dd></div><div><dt>Available models</dt><dd>${available} of ${state.models.length}</dd></div><div><dt>Compute device</dt><dd>${escapeHTML(state.health?.device?.toUpperCase() || '—')}</dd></div></dl><div class="settings-actions"><button class="button" type="button" data-refresh>${icon('refresh-cw')} Check connection</button></div></section>
      <section id="map-imagery" class="panel content-card settings-imagery">
        <h2 class="section-title">${icon('map')} Satellite imagery</h2>
        <p class="quiet">Use Esri World Imagery to see roads, fields, and buildings as you zoom in. An optional replacement key is saved in this browser.</p>
        <form class="settings-imagery-form" method="post" autocomplete="off" data-imagery-form>
          <label for="esri-key">Esri API key</label>
          <input id="esri-key" type="password" autocomplete="off" autocapitalize="none" spellcheck="false" maxlength="4096" required aria-describedby="esri-key-status" placeholder="${state.esriKey ? 'Enter an optional replacement key' : 'Paste your Esri API key'}">
          <div class="settings-actions">
            <button class="button button-primary" type="submit">Test and save key</button>
            ${state.customImageryKey ? '<button class="button" type="button" data-remove-imagery>Remove browser key</button>' : ''}
            ${state.esriKey ? '<a class="source-link" href="#explorer">Open Geospatial Explorer</a>' : ''}
          </div>
          <p id="esri-key-status" class="quiet" role="status">${imageryStatus}</p>
        </form>
      </section>
      <section class="panel content-card"><h2 class="section-title">${icon('history')} Analysis history</h2><p class="quiet">${staff.user() ? 'Your private workspace' : 'This browser'} stores up to ${historyStorage.limit} completed analyses, including result metadata and previews where available.</p><div class="settings-actions"><a class="button" href="#history">Manage history</a></div></section>${appearance}</div>`;
  }

  let testingImageryKey = false;
  async function saveImageryKey(form) {
    if (testingImageryKey) return;
    const input = form.querySelector('#esri-key');
    const key = input.value.trim();
    const status = form.querySelector('[role="status"]');
    if (!key || /\s/.test(key)) {
      status.textContent = 'Enter the API key without spaces or line breaks.';
      input.focus();
      return;
    }
    const buttons = [...form.querySelectorAll('button')];
    testingImageryKey = true;
    buttons.forEach((button) => { button.disabled = true; });
    input.readOnly = true;
    status.textContent = 'Checking the key with Esri…';
    function showError(message) {
      const liveStatus = currentPage === 'settings' && document.querySelector('#esri-key-status');
      if (liveStatus) liveStatus.textContent = message;
      else notify(message);
    }
    try {
      if (!await window.checkWorldImageryKey(key)) {
        showError(`Esri could not load a test tile. Check the key, Static basemap tiles permission, and allowed referrer (${location.origin}).`);
        return;
      }
      localStorage.setItem(scopedKey(imageryKey), key);
      state.esriKey = key;
      state.customImageryKey = true;
      logImagerySetting('saved');
      if (currentPage === 'settings') {
        draw();
        document.querySelector('#esri-key-status').textContent = 'Esri World Imagery is connected and ready to use.';
        main.querySelector('.settings-imagery .source-link')?.focus({preventScroll: true});
      } else if (currentPage === 'explorer' || currentPage === 'dashboard') {
        draw();
      }
      notify('Esri World Imagery connected.');
    } catch {
      showError('The key could not be saved. Check whether browser storage is enabled.');
    } finally {
      testingImageryKey = false;
      buttons.forEach((button) => { button.disabled = false; });
      input.readOnly = false;
    }
  }

  function removeImageryKey() {
    if (testingImageryKey) return;
    try { localStorage.removeItem(scopedKey(imageryKey)); }
    catch {
      notify('The saved key could not be removed. Check whether browser storage is enabled.');
      return;
    }
    state.esriKey = bundledImageryKey;
    state.customImageryKey = false;
    logImagerySetting('removed');
    draw();
    document.querySelector('#esri-key')?.focus({preventScroll: true});
    notify(bundledImageryKey ? 'Browser key removed. Using this copy’s Esri key.' : 'Esri key removed. Satellite view uses NASA Blue Marble.');
  }

  function logImagerySetting(action) {
    staff.request('/api/staff/imagery-settings', {
      method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({action}),
    }).catch(() => {});
  }

  function explorerPage() {
    main.innerHTML = `${heading('Geospatial Explorer', 'Find a location, view mapped predictions, or select a point for satellite analysis.')}<div class="explorer-map" id="map"></div>`;
    window.renderPhilippinesMap(main.querySelector('#map'), state);
  }

  const projectPages = ['about', 'settings', 'admin'];
  const protectedPages = ['studio', 'admin', 'profile', 'review-history', 'my-activity'];
  const reviewerStudio = new Set(['dashboard','collector','labeling','review','review-word','offline','library','exports','history']);
  const staff = window.terraStaff;
  const reviewer = window.terraReviewer;
  const studioSections = new Set(['dashboard','collector','labeling','review','review-word','offline','library','remapping','split','exports','history']);
  const routeAliases = {datasets:'dataset', 'studio/multilabel':'studio/review'};
  let staffReady = false;
  let staffReturnRoute = null;
  let studioAssets;
  const studioLastTab = new Map();
  function loadStudioAssets() {
    studioAssets ??= new Promise((resolve, reject) => {
      const script = document.createElement('script');
      script.src = document.querySelector('meta[name="terrascope-studio-script"]').content;
      script.onload = resolve;
      script.onerror = () => { script.remove(); reject(new Error('Dataset Studio could not load.')); };
      document.head.append(script);
    }).catch(error => { studioAssets = undefined; throw error; });
    return studioAssets;
  }
  function loadStudioPage() {
    const route = currentTarget;
    if (window.renderDatasetStudio) { window.renderDatasetStudio(main, state, route); return; }
    main.innerHTML = '<p class="quiet" role="status">Opening Dataset Studio…</p>';
    const placeholder = main.firstElementChild;
    loadStudioAssets().then(() => {
      if (placeholder.isConnected && currentPage === 'studio' && staff.user()) window.renderDatasetStudio(main, state, route);
    }).catch(() => {
      if (placeholder.isConnected) main.innerHTML = '<section class="panel empty-state"><h1>Dataset Studio could not load</h1><p>Check the connection and reload this page.</p><button class="button" data-reload-page>Reload</button></section>';
    });
  }
  function unavailablePage() {
    return '<section class="panel empty-state"><h1>Page unavailable</h1><p>Check the link or open the current workspace.</p><div class="settings-actions"><a class="button button-primary" href="#dashboard">Open Dashboard</a><a class="button" href="#analysis">Open Satellite Analysis</a></div></section>';
  }
  const needsSignIn = (page, target) => protectedPages.includes(page) || page === 'notifications' ||
    (page === 'application' && target !== 'submitted');
  const pages = {dashboard: () => window.renderDashboard?.(main, state), analysis: () => window.renderAnalysis?.(main, state), explorer: explorerPage, models: modelsPage, history: historyPage, dataset: datasetPage, studio: loadStudioPage, about: aboutPage, settings: settingsPage, missing: unavailablePage,
    login: () => staff.renderLogin(main, currentTarget === 'reset', staff.notice, currentTarget === 'status'),
    profile: () => { staff.renderProfile(main); if (currentTarget === 'password') main.querySelector('[name="current_password"]')?.focus(); },
    'my-activity': () => window.terraContributions.history(main),
    admin: () => {
      if (currentTarget === 'activity') return staff.renderActivity(main);
      if (currentTarget === 'applications') return reviewer.renderApplications(main, location.hash.split('/')[2]);
      if (currentTarget === 'researchers') return window.terraContributions.monitor(main);
      if (currentTarget === 'contributions') return window.terraResearchDataset.admin(main);
      return staff.renderAdmin(main);
    },
    'review-history': () => staff.renderActivity(main),
    denied: () => staff.renderDenied(main),
    apply: () => reviewer.renderRegistration(main),
    application: () => currentTarget === 'submitted' ? reviewer.renderSubmitted(main) : reviewer.renderStatus(main),
    notifications: () => reviewer.renderNotifications(main),
  };
  let currentPage;
  let currentTarget;
  window.takeStaffReturnRoute = () => {
    const route = staffReturnRoute;
    staffReturnRoute = null;
    return route;
  };

  function navigate(focus = false) {
    const path = location.hash.slice(1);
    let [route, target] = (Object.hasOwn(routeAliases, path) ? routeAliases[path] : path).split('/');
    if ((['login','apply'].includes(route) || needsSignIn(route, target)) && location.protocol === 'file:') {
      location.replace(apiURL(`/${location.search}${location.hash}`));
      return false;
    }
    if (route === 'main') { main.focus(); return; }
    if (route && (!Object.hasOwn(pages, route) || (route === 'studio' && target && !studioSections.has(target.split('?')[0])))) {
      route = 'missing';
      target = undefined;
    }
    const user = staff.user();
    if (staffReady && needsSignIn(route, target) && !staff.account()) {
      staffReturnRoute = path;
      location.replace(route === 'application' ? '#login/status' : '#login');
      return navigate(focus);
    }
    if (staffReady && protectedPages.includes(route)) {
      if (!user) { location.replace('#application/status'); return navigate(focus); }
      if (route === 'studio' && !target) {
        target = studioLastTab.get(`${user.id}:${user.role}`) || (user.role === 'administrator' ? 'dashboard' : 'review');
      }
      if (user.role !== 'administrator') {
        if (route === 'admin' || (route === 'studio' && !reviewerStudio.has(target.split('?')[0]))) {
          route = 'denied';
          target = undefined;
        }
      }
      if (route === 'studio') studioLastTab.set(`${user.id}:${user.role}`, target);
    }
    if (route !== 'history') historySelection.clear();
    if (route === 'history' && currentPage !== 'history') historyPageIndex = 0;
    if (route === 'analysis' && target === 'new') {
      state.newAnalysisRequested = true;
      state.sentinelRequest = null;
      state.locationRequested = null;
      window.history.replaceState(window.history.state, '', '#analysis');
      target = undefined;
    }
    currentPage = route || 'dashboard';
    currentTarget = target;
    if (currentPage === 'dataset' && target?.startsWith('class-')) {
      datasetTab = philippineClasses.includes(target.slice(6)) ? 'philippines' : 'eurosat';
    }
    if (currentPage === 'dataset' && datasetTabs.some(([tab]) => tab === target)) datasetTab = target;
    document.body.dataset.route = currentPage;
    document.querySelector('#workspace-group').textContent = currentPage === 'studio' ? 'Datasets' : projectPages.includes(currentPage) ? 'Project' : 'Workspace';
    const title = navigation[currentPage]?.[0] || 'Page unavailable';
    document.querySelector('#workspace-page').textContent = currentPage === 'dashboard' ? 'Overview' : title;
    populateNavigation();
    sidebar.querySelectorAll('[data-nav-page]').forEach((link) => {
      if (link.dataset.navPage === currentPage) link.setAttribute('aria-current', 'page');
      else link.removeAttribute('aria-current');
    });
    document.title = `${title} · TerraScope AI`;
    draw();
    if (focus) {
      main.focus({preventScroll: true});
      if (currentPage !== 'studio') window.scrollTo(0, 0);
      if (target) document.getElementById(target)?.scrollIntoView({block: 'center'});
      if (currentPage === 'dashboard' && target === 'map') main.querySelector('.ph-map-world')?.focus({preventScroll: true});
    }
  }

  function draw() {
    main.querySelector('.staff-photo-dialog[open]')?.close();
    const historyScroll = currentPage === 'history' ? main.querySelector('[data-history-scroll]') : null;
    const historyScrollTop = historyScroll?.scrollTop ?? 0;
    const expandedConfidence = new Set(Array.from(historyScroll?.querySelectorAll('.saved-patch-confidence[open]') || [], details => details.closest('tr').id));
    window.destroyClassificationMap?.();
    if (currentPage !== 'studio' || !staff.user()) window.destroyDatasetStudio?.();
    const markup = !staffReady && needsSignIn(currentPage, currentTarget)
      ? '<section class="panel empty-state" role="status">Checking staff access…</section>'
      : pages[currentPage || 'dashboard']();
    if (typeof markup === 'string') main.innerHTML = markup;
    if (currentPage === 'history') {
      syncHistorySelection();
      const updatedScroll = main.querySelector('[data-history-scroll]');
      if (updatedScroll) {
        updatedScroll.querySelectorAll('.saved-patch-confidence').forEach(details => {
          details.open = expandedConfidence.has(details.closest('tr').id);
        });
        updatedScroll.scrollTop = historyScrollTop;
      }
    }
    main.setAttribute('aria-busy', String(state.loading));
    if (currentTarget) document.getElementById(currentTarget)?.classList.add('is-target');
  }

  async function getJSON(path) {
    const response = await fetch(apiURL(path));
    if (!response.ok) throw new Error(`Request failed with status ${response.status}`);
    return response.json();
  }

  async function refresh() {
    state.loading = true;
    const status = document.querySelector('#model-status');
    status.className = 'model-status';
    status.lastElementChild.textContent = 'Connecting';
    const [health, models, metrics] = await Promise.allSettled(['/api/health', '/api/models', '/api/metrics'].map(getJSON));
    state.health = health.value || null;
    const bundled = window.TERRASCOPE_EVALUATION_RESULTS;
    state.models = models.value?.models || (bundled?.models || []).map((model) => ({
      ...model, available: false, reason: 'Start TerraScope through its local server to run predictions.',
    }));
    state.defaultModel = models.value?.default_model || bundled?.default_model || null;
    state.metrics = metrics.value?.models?.length ? metrics.value.models : (bundled?.models || []);
    state.philippineMetrics = metrics.value?.philippines || [];
    state.loading = false;
    const active = state.models.find((model) => model.id === state.defaultModel);
    status.classList.add(active?.available ? 'model-status--ready' : 'model-status--offline');
    status.lastElementChild.textContent = active?.available ? 'Model ready' : state.health ? 'Models unavailable' : 'Service offline';
    status.title = active?.available ? active.name : '';
    if (!['login', 'profile', 'admin', 'review-history', 'my-activity', 'apply', 'application', 'notifications'].includes(currentPage)) draw();
  }
  window.refreshTerraScope = refresh;

  function navLink([path, label, symbol]) {
    return `<a href="#${path}" data-nav-page="${path}" aria-label="${escapeHTML(label)}">${icon(symbol)}<span>${escapeHTML(label)}</span></a>`;
  }

  function navEntries() {
    const user = staff.user();
    const publicLinks = ['dashboard','analysis','explorer','models','history','dataset'];
    const entries = publicLinks.map(page => [page,...navigation[page]]);
    if (user) entries.push(['studio',...navigation.studio]);
    if (user?.role === 'reviewer') entries.push(['review-history',...navigation['review-history']]);
    return entries;
  }

  let navOwner;
  function applyWorkspacePreferences() {
    const imagery = loadImageryKey();
    state.customImageryKey = Boolean(imagery);
    state.esriKey = imagery || bundledImageryKey;
    try {
      sidebarCollapsed = localStorage.getItem(scopedKey(sidebarPreferenceKey)) === 'collapsed';
      state.historySessionOnly = Boolean(staff.account() && localStorage.getItem(scopedKey('terrascope.history.tabOnly')) === '1');
    } catch {}
    document.body.dataset.sidebar = sidebarCollapsed ? 'collapsed' : 'expanded';
    updateSidebarToggle();
    window.setThemeWorkspace?.(staff.account()?.id);
  }

  function populateNavigation() {
    hideSidebarTooltip();
    const account = staff.account();
    const user = staff.user();
    const owner = JSON.stringify([account?.id, user?.role, account?.username, account?.account_status]);
    if (owner === navOwner) return;
    window.clearDatasetStudioCache?.();
    navOwner = owner;
    document.querySelector('#navigation').innerHTML = navEntries().map(navLink).join('');
    const links = staff.user()?.role === 'administrator' ? projectPages : ['about','settings'];
    document.querySelector('#project-nav').innerHTML = links.map(page => navLink([page, ...navigation[page]])).join('');
    document.querySelector('#staff-nav').innerHTML = staff.navigation();
    reviewer.refreshNotifications();
    if (user) loadStudioAssets().catch(() => {});
  }

  const toggle = document.querySelector('#menu-toggle');
  const sidebar = document.querySelector('#sidebar');
  const scrim = document.querySelector('.mobile-scrim');
  const sidebarClose = document.querySelector('#sidebar-close');
  const appBody = document.querySelector('.app-body');
  const sidebarTooltip = document.querySelector('.sidebar-tooltip');
  const drawerViewport = window.matchMedia('(max-width: 880px)');
  const sidebarPreferenceKey = 'terrascope.sidebar.v1';
  let sidebarCollapsed = false;
  try { sidebarCollapsed = localStorage.getItem(sidebarPreferenceKey) === 'collapsed'; } catch { /* Use the expanded default. */ }

  function updateSidebarToggle() {
    const mobile = drawerViewport.matches;
    const expanded = mobile ? sidebar.classList.contains('is-open') : !sidebarCollapsed;
    const label = mobile ? (expanded ? 'Close navigation' : 'Open navigation') : (expanded ? 'Collapse sidebar' : 'Expand sidebar');
    toggle.setAttribute('aria-expanded', String(expanded));
    toggle.setAttribute('aria-label', label);
    toggle.title = label;
    toggle.innerHTML = icon(mobile ? 'menu' : expanded ? 'panel-left-close' : 'panel-left-open');
  }

  function setDrawer(open, restoreFocus = false) {
    open = open && drawerViewport.matches;
    sidebar.classList.toggle('is-open', open);
    sidebar.inert = drawerViewport.matches && !open;
    scrim.hidden = !open;
    appBody.inert = open;
    updateSidebarToggle();
    if (open) (sidebar.querySelector('[aria-current="page"]') || sidebarClose).focus();
    else if (restoreFocus) toggle.focus();
  }

  function hideSidebarTooltip() {
    sidebarTooltip.hidden = true;
  }

  function showSidebarTooltip(link) {
    if (drawerViewport.matches || !sidebarCollapsed || !link) return;
    sidebarTooltip.textContent = link.getAttribute('aria-label');
    sidebarTooltip.hidden = false;
    const bounds = link.getBoundingClientRect();
    const height = sidebarTooltip.offsetHeight;
    const top = Math.min(window.innerHeight - height - 6, Math.max(6, bounds.top + (bounds.height - height) / 2));
    sidebarTooltip.style.top = `${top}px`;
  }

  const searchInput = document.querySelector('#search-input');
  const searchResults = document.querySelector('#search-results');
  function closeSearch() {
    searchResults.hidden = true;
    searchInput.setAttribute('aria-expanded', 'false');
  }

  function showSearch() {
    const term = searchInput.value.trim().toLowerCase();
    if (!term) { closeSearch(); return; }
    const projects = staff.user()?.role === 'administrator' ? projectPages : ['about','settings'];
    const pages = [...navEntries(), ...projects.map(page => [page,...navigation[page]])];
    const classResults = classes.filter(([raw]) => philippineClasses.includes(raw)).map(([raw, name, symbol]) => [`dataset/class-${raw}`, name, symbol]);
    const analysisResults = state.history.map((entry) => [`history/entry-${entry.id}`, `${entry.location?.label || entry.filename || 'Satellite image'} · ${formatClass(entry.predicted_class)}`, 'history']);
    const modelResults = [...state.philippineMetrics, ...state.metrics].map(({id, name}) => [`models/model-${id}`, name, 'cpu']);
    const matches = [...pages, ...classResults, ...modelResults, ...analysisResults].filter(([, label]) => label.toLowerCase().includes(term)).slice(0, 9);
    searchResults.innerHTML = matches.length ? matches.map(([path, label, symbol]) => `<a href="#${escapeHTML(path)}">${icon(symbol)}${escapeHTML(label)}</a>`).join('') : '<p>No matching results.</p>';
    searchResults.hidden = false;
    searchInput.setAttribute('aria-expanded', 'true');
  }

  function syncHistorySelection() {
    const selectAll = main.querySelector('[data-history-select-all]');
    if (!selectAll) return;
    const checkboxes = main.querySelectorAll('[data-history-select]');
    for (const checkbox of checkboxes) {
      checkbox.checked = historySelection.has(checkbox.dataset.historySelect);
      checkbox.closest('tr').classList.toggle('is-selected', checkbox.checked);
    }
    const selected = historySelection.size;
    selectAll.checked = selected === state.history.length;
    selectAll.indeterminate = selected > 0 && !selectAll.checked;
    main.querySelector('[data-history-delete-selected]').disabled = selected === 0;
    const status = main.querySelector('[data-history-selected]');
    const message = `${selected} of ${state.history.length} selected`;
    if (status.textContent !== message) status.textContent = message;
  }

  function showHistoryPage(focusSelector) {
    currentTarget = undefined;
    draw();
    const scroller = main.querySelector('[data-history-scroll]');
    if (scroller) scroller.scrollTop = 0;
    (main.querySelector(`${focusSelector}:enabled`) || main.querySelector('[data-history-size]'))?.focus({preventScroll: true});
  }

  async function confirmHistoryDeletion(entries, trigger) {
    if (!entries.length) return;
    const ids = new Set(entries.map(entry => entry.id));
    const count = entries.length;
    const label = `${count} ${count === 1 ? 'analysis' : 'analyses'}`;
    const confirmed = await window.confirmTerraScope({
      title:`Delete ${label}?`, message:'Remove the listed results from Analysis History in this browser.',
      confirmLabel:`Delete ${label}`, icon:'trash-2', danger:true, trigger,
      items:entries.map(entry => entry.filename || 'Satellite image'), listLabel:'Analyses to delete',
    });
    if (!confirmed) {
      if (currentPage === 'history' && !trigger.isConnected) main.querySelector('[data-history-select-all]')?.focus({preventScroll:true});
      return;
    }
    try {
      const storedIds = entries.filter(entry => !entry.session_only).map(entry => entry.id);
      if (storedIds.length) await historyStorage.remove(storedIds);
    } catch {
      trigger.focus({preventScroll: true});
      notify('Could not delete the selected analyses from browser storage.');
      return;
    }
    state.history = state.history.filter(entry => !ids.has(entry.id));
    for (const id of ids) historySelection.delete(id);
    state.historyWriteIssue = '';
    await refreshHistory();
    historyChannel?.postMessage(staff.account()?.id || 'guest');
    if (currentPage === 'history') main.querySelector('[data-history-select-all], .empty-state a')?.focus({preventScroll: true});
    notify(`Removed ${label} from history.`);
  }

  for (const [selector, name] of Object.entries({'#search-icon': 'search', '#brand-icon': 'orbit', '#workspace-chevron': 'chevron-right', '#analysis-shortcut': 'plus', '#sidebar-close': 'x'})) {
    document.querySelector(selector).innerHTML = icon(name);
  }

  document.addEventListener('click', (event) => {
    if (event.target.closest('[data-reload-page]')) { location.reload(); return; }
    const historyStep = event.target.closest('[data-history-page]')?.dataset.historyPage;
    if (historyStep) {
      historyPageIndex += Number(historyStep);
      showHistoryPage(`[data-history-page="${historyStep}"]`);
      return;
    }
    const deleteSelected = event.target.closest('[data-history-delete-selected]');
    if (deleteSelected) {
      confirmHistoryDeletion(state.history.filter(entry => historySelection.has(entry.id)), deleteSelected);
      return;
    }
    const historyAction = event.target.closest('[data-history-open],[data-history-pdf],[data-history-export],[data-history-geojson],[data-history-delete]');
    if (historyAction) {
      const data = historyAction.dataset;
      const entry = state.history.find(item => item.id === (data.historyOpen || data.historyPdf || data.historyExport || data.historyGeojson || data.historyDelete));
      if (entry && data.historyDelete) confirmHistoryDeletion([entry], historyAction);
      else if (entry && data.historyPdf) window.downloadAnalysisReport(entry, historyAction);
      else if (entry) {
        historyAction.disabled = true;
        const pending = entry.session_only
          ? Promise.resolve({result:{...entry, ...entry.reportAssets}})
          : historyStorage.details(entry);
        pending.then(({result,hasOriginal}) => {
          if (data.historyOpen && currentPage === 'history') {
            state.savedAnalysisRequested = {result,hasOriginal};
            location.hash = 'analysis';
          } else if (!data.historyOpen) exportAnalysis(result, data.historyGeojson ? 'geojson' : 'json');
        }).catch(error => notify(error.message)).finally(() => { historyAction.disabled = false; });
      }
      return;
    }
    const datasetButton = event.target.closest('[data-dataset-tab]');
    if (datasetButton && currentPage === 'dataset') {
      datasetTab = datasetButton.dataset.datasetTab;
      currentTarget = undefined;
      draw();
      main.querySelector(`[data-dataset-tab="${datasetTab}"]`)?.focus({preventScroll: true});
      return;
    }
    const pageLink = event.target.closest('[data-page]');
    if (pageLink && Object.hasOwn(pages, pageLink.dataset.page)) {
      event.preventDefault();
      const hash = `#${pageLink.dataset.page}`;
      if (location.hash === hash) navigate(true);
      else location.hash = hash;
    }
    if (!searchResults.hidden && !event.target.closest('.topbar')) closeSearch();
    if (event.target.closest('#search-results a')) { searchInput.value = ''; closeSearch(); }
    if (event.target.closest('#sidebar a')) {
      hideSidebarTooltip();
      if (sidebar.classList.contains('is-open')) setDrawer(false, true);
    }
    const metric = event.target.closest('[data-metric]')?.dataset.metric;
    if (metric && Object.hasOwn(measures, metric)) { state.metric = metric; draw(); main.querySelector(`[data-metric="${metric}"]`)?.focus(); }
    if (event.target.closest('[data-remove-imagery]')) removeImageryKey();
    if (event.target.closest('[data-refresh]')) refresh();
    if (event.target.closest('[data-staff-logout]')) staff.logout();
  });

  document.addEventListener('submit', (event) => {
    if (!event.target.matches('[data-imagery-form]')) return;
    event.preventDefault();
    saveImageryKey(event.target);
  });

  document.addEventListener('change', (event) => {
    if (event.target.matches('[data-history-size]')) {
      const size = Number(event.target.value);
      if (!historyPageSizes.includes(size)) return;
      historyPageIndex = Math.floor(historyPageIndex * historyPageSize / size);
      historyPageSize = size;
      showHistoryPage('[data-history-size]');
      return;
    }
    if (event.target.matches('[data-history-session]')) {
      state.historySessionOnly = event.target.checked;
      if (staff.account()) {
        try { localStorage.setItem(scopedKey('terrascope.history.tabOnly'), state.historySessionOnly ? '1' : '0'); } catch {}
      }
      draw();
      main.querySelector('[data-history-session]')?.focus();
      return;
    }
    if (event.target.matches('[data-history-select-all], [data-history-select]')) {
      const selected = event.target.checked;
      const id = event.target.dataset.historySelect;
      if (event.target.hasAttribute('data-history-select-all')) {
        historySelection.clear();
        if (selected) for (const entry of state.history) historySelection.add(entry.id);
      } else if (selected) historySelection.add(id);
      else historySelection.delete(id);
      syncHistorySelection();
      return;
    }
    if (!event.target.matches('[data-dataset-filter]')) return;
    main.querySelectorAll('[data-category]').forEach(card => {
      card.hidden = Boolean(event.target.value && card.dataset.category !== event.target.value);
    });
  });

  document.addEventListener('keydown', (event) => {
    if (event.key === 'Escape') {
      closeSearch();
      hideSidebarTooltip();
      if (sidebar.classList.contains('is-open')) setDrawer(false, true);
    }
    const searchShortcut = (event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 'k';
    if (!appBody.inert && (searchShortcut || (event.key === '/' && !event.target.matches('input,select,textarea,[contenteditable]'))) && !document.querySelector('dialog[open]')) { event.preventDefault(); searchInput.focus(); }
  });
  searchInput.addEventListener('input', showSearch);
  searchInput.addEventListener('focus', showSearch);
  searchInput.addEventListener('keydown', (event) => {
    const first = searchResults.querySelector('a');
    if (!searchResults.hidden && first && event.key === 'Enter') { event.preventDefault(); first.click(); }
    if (!searchResults.hidden && first && event.key === 'ArrowDown') { event.preventDefault(); first.focus(); }
  });
  document.body.dataset.sidebar = sidebarCollapsed ? 'collapsed' : 'expanded';
  setDrawer(false);
  toggle.addEventListener('click', () => {
    if (drawerViewport.matches) { setDrawer(!sidebar.classList.contains('is-open')); return; }
    sidebarCollapsed = !sidebarCollapsed;
    document.body.dataset.sidebar = sidebarCollapsed ? 'collapsed' : 'expanded';
    try { localStorage.setItem(scopedKey(sidebarPreferenceKey), document.body.dataset.sidebar); } catch { /* Keep the in-memory preference. */ }
    hideSidebarTooltip();
    updateSidebarToggle();
  });
  sidebar.addEventListener('pointerover', event => {
    const link = event.target.closest('[data-nav-page]');
    if (link && !link.contains(event.relatedTarget)) showSidebarTooltip(link);
  });
  sidebar.addEventListener('pointerout', event => {
    const link = event.target.closest('[data-nav-page]');
    if (link && !link.contains(event.relatedTarget)) hideSidebarTooltip();
  });
  sidebar.addEventListener('focusin', event => showSidebarTooltip(event.target.closest('[data-nav-page]')));
  sidebar.addEventListener('focusout', hideSidebarTooltip);
  sidebar.addEventListener('scroll', hideSidebarTooltip);
  sidebar.addEventListener('keydown', event => {
    if (!appBody.inert || event.key !== 'Tab') return;
    const links = sidebar.querySelectorAll('a[href], button');
    const first = links[0];
    const last = links[links.length - 1];
    if (event.shiftKey ? event.target === first : event.target === last) {
      event.preventDefault();
      (event.shiftKey ? last : first).focus();
    }
  });
  sidebarClose.addEventListener('click', () => setDrawer(false, true));
  scrim.addEventListener('click', () => setDrawer(false, true));
  drawerViewport.addEventListener('change', () => {
    hideSidebarTooltip();
    setDrawer(false, sidebar.contains(document.activeElement));
  });
  window.addEventListener('hashchange', () => { setDrawer(false); closeSearch(); navigate(true); });
  historyChannel?.addEventListener('message', event => {
    if (staffReady && event.data === (staff.account()?.id || 'guest')) refreshHistory();
  });
  main.addEventListener('submit', event => {
    if (!event.target.matches('[data-history-search]')) return;
    event.preventDefault();
    historyQuery = String(new FormData(event.target).get('query')).trim();
    historyPageIndex = 0;
    draw();
    main.querySelector('[data-history-search] input')?.focus();
  });

  if (navigate(Boolean(location.hash)) !== false) {
    refresh();
    staff.restore(() => { closeSearch(); navigate(); }).then(() => {
      staffReady = true;
      applyWorkspacePreferences();
      refreshHistory();
      if (currentPage === 'login') { populateNavigation(); return; }
      navigate();
    });
  }
})();
