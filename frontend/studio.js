(() => {
  'use strict';

  const tabs = {
    dashboard: 'Dataset Dashboard', collector: 'Automated Batch Collector', labeling: 'AI-Assisted Labeling', review: 'Interactive Review Studio',
    offline: 'Offline Review', library: 'Dataset Library', remapping: 'Class Remapping Manager', split: 'Geographic Split Manager', exports: 'Export Center', history: 'Collection History',
  };
  const session = {areas: [], collectorCenter: null, collection: null, filters: {}};
  const colors = {pending:'#78898c', working:'#66dff4', downloaded:'#87a8f5', accepted:'#70f5b2', rejected:'#f7a56b', duplicate:'#cfb0ec', failed:'#fa8585', cancelled:'#58665e'};
  const statusNames = {pending:'Queued', working:'Downloading', downloaded:'Downloaded', accepted:'Quality accepted', rejected:'Quality rejected', duplicate:'Duplicate', failed:'Failed', cancelled:'Cancelled'};
  const escape = value => window.escapeHTML(value ?? '');
  const number = value => Number(value || 0).toLocaleString();
  const percent = value => Number.isFinite(value) ? `${(value * 100).toFixed(1)}%` : '—';
  const dateText = value => value ? window.formatDate(value) : '—';
  const api = path => window.apiURL(`/api/studio${path}`);
  const wordReviewURL = batch => `#studio/review-word${batch ? `?batch=${encodeURIComponent(batch)}` : ''}`;
  const asOptions = (values, selected, empty = 'Select') => (empty ? `<option value="">${escape(empty)}</option>` : '') + values.map(item => {
    const [value, label] = Array.isArray(item) ? item : [item, item];
    return `<option value="${escape(value)}"${String(value) === String(selected) ? ' selected' : ''}>${escape(label)}</option>`;
  }).join('');
  const taxonomyOptions = selected => asOptions([['original','Original 10 classes'],['remapped','Remapped 8 classes']], selected, '');
  const statuses = ['Pending', 'Accepted', 'Uncertain', 'Rejected', 'Needs Further Review'];
  const reviewStatus = status => ({Accepted:'Verified','Needs Further Review':'Further Review'})[status] || status;
  const confirmJobCancellation = (trigger, collection = true) => window.confirmTerraScope({
    title:collection ? 'Cancel collection job?' : 'Cancel dataset job?', message:'Stop this job’s pending work.',
    confirmLabel:'Cancel Job', cancelLabel:'Keep Job', icon:'x', danger:true, trigger,
  });
  const jobText = status => String(status).replaceAll('_', ' ');
  const img = (patch, extra = '') => `<img data-patch-image="${escape(`/patches/${encodeURIComponent(patch.patch_id)}/image`)}" data-image-key="${escape(patch.file_sha256 || patch.patch_id)}" alt="Satellite patch ${escape(patch.patch_id)}" ${extra}>`;
  const localKey = key => `terrascope.studio.${window.terraStaff.user()?.id}.${key}`;
  const setLocal = (key, value) => { try { localStorage.setItem(localKey(key), JSON.stringify(value)); } catch {} };
  const getLocal = (key, fallback) => { try { return JSON.parse(localStorage.getItem(localKey(key))) ?? fallback; } catch { return fallback; } };

  let view = null;
  const scrollByTab = new Map();
  const tabCache = new Map();
  const thumbnails = new Map();
  const changes = typeof BroadcastChannel === 'function' ? new BroadcastChannel('terrascope-studio-changes') : null;
  let cacheRevision = 0;
  function invalidateTabCache() {
    cacheRevision++;
    tabCache.clear();
  }
  changes?.addEventListener('message', invalidateTabCache);

  function removeThumbnail(key) {
    URL.revokeObjectURL(thumbnails.get(key).url);
    thumbnails.delete(key);
  }

  window.clearDatasetStudioCache = () => {
    invalidateTabCache();
    for (const key of thumbnails.keys()) removeThumbnail(key);
  };

  function observeThumbnails(scope, active) {
    const pending = new Map();
    const signal = active.abort.signal;
    async function load(image) {
      const {patchImage, imageKey} = image.dataset;
      let saved = thumbnails.get(imageKey);
      if (saved && saved.until <= performance.now()) { removeThumbnail(imageKey); saved = null; }
      try {
        if (!saved) {
          if (!pending.has(imageKey)) {
            pending.set(imageKey, request(patchImage, {signal}).then(response => response.blob()).then(blob => {
              if (signal.aborted) return null;
              saved = {url: URL.createObjectURL(blob), until: performance.now() + 60_000};
              thumbnails.set(imageKey, saved);
              if (thumbnails.size > 128) removeThumbnail(thumbnails.keys().next().value);
              return saved;
            }).finally(() => pending.delete(imageKey)));
          }
          saved = await pending.get(imageKey);
        }
        if (saved && !signal.aborted && scope.contains(image)) image.src = saved.url;
      } catch { /* Keep the image's alt text if the request is canceled or unavailable. */ }
    }
    const visible = new IntersectionObserver(entries => {
      for (const {target, isIntersecting} of entries) if (isIntersecting) {
        visible.unobserve(target);
        if (scope.contains(target)) load(target);
      }
    }, {rootMargin:'120px'});
    function observe(node, method) {
      if (node.nodeType !== Node.ELEMENT_NODE) return;
      if (node.matches('img[data-patch-image]')) visible[method](node);
      node.querySelectorAll('img[data-patch-image]').forEach(image => visible[method](image));
    }
    const thumbnailsChanged = new MutationObserver(records => {
      for (const {addedNodes, removedNodes} of records) {
        removedNodes.forEach(node => observe(node, 'unobserve'));
        addedNodes.forEach(node => observe(node, 'observe'));
      }
    });
    thumbnailsChanged.observe(scope, {childList:true, subtree:true});
    signal.addEventListener('abort', () => { thumbnailsChanged.disconnect(); visible.disconnect(); }, {once:true});
  }

  async function request(path, options) {
    const response = await window.terraStaff.request(`/api/studio${path}`, options);
    if (!response.ok) {
      const problem = await response.json().catch(() => ({}));
      const detail = Array.isArray(problem.detail) ? problem.detail.map(item => item.msg).join(' ') : problem.detail;
      throw Object.assign(new Error(detail || `Studio request returned ${response.status}.`), {status:response.status});
    }
    if (options?.method && options.method !== 'GET') {
      invalidateTabCache();
      changes?.postMessage('changed');
    }
    return response;
  }

  async function read(path, {cacheMs = 0, signal = view?.abort.signal} = {}) {
    const saved = cacheMs && tabCache.get(path);
    if (saved && saved.until > performance.now()) return saved.data;
    const revision = cacheRevision;
    const data = await (await request(path, {signal})).json();
    if (cacheMs && revision === cacheRevision && !signal?.aborted) {
      tabCache.delete(path);
      tabCache.set(path, {data, until: performance.now() + cacheMs});
      if (tabCache.size > 24) tabCache.delete(tabCache.keys().next().value);
    }
    return data;
  }
  const send = async (path, data, method = 'POST') => (await request(path, {method, headers: {'Content-Type': 'application/json'}, body: JSON.stringify(data)})).json();
  const print = (area, message, error = false) => {
    if (!area) return;
    area.classList.toggle('studio-error', error);
    area.textContent = message;
  };

  async function action(form, fn, target = form.querySelector('[data-message]')) {
    const buttons = [...form.querySelectorAll('button')].filter(button => !button.disabled);
    buttons.forEach(button => { button.disabled = true; });
    print(target, 'Working…');
    try { await fn(); }
    catch (error) { print(target, error.message, true); }
    finally { buttons.forEach(button => { button.disabled = false; }); }
  }

  function headline(text, explanation = '') {
    return `<header class="studio-section-heading"><h2>${escape(text)}</h2>${explanation ? `<p>${escape(explanation)}</p>` : ''}</header>`;
  }

  function bars(data, maximum = 0, label = '') {
    const entries = Object.entries(data || {});
    const scale = Math.max(1, maximum, ...entries.map(([, count]) => count));
    return `<div class="studio-bars" aria-label="${escape(label)}">${entries.map(([name, count]) => `<div><span>${escape(name)}</span><meter min="0" max="${scale}" value="${count}" aria-label="${escape(name)}"></meter><strong>${number(count)}</strong></div>`).join('')}</div>`;
  }

  function dashboard(scope, overview) {
    if (overview.researcher) {
      const data = overview.personal;
      const metrics = [['My Collected Patches',data.collected],['My Verified Patches',data.verified],['My Pending Reviews',data.pending_reviews],
        ['Awaiting Administrator Approval',data.submitted],['My Approved Contributions',data.approved],['My Rejected Contributions',data.declined],
        ['My Collection Jobs',data.jobs],['My Dataset Exports',data.exports]];
      scope.innerHTML = `${headline('Dataset Dashboard','Your collection, verification and contribution activity.')}
        <div class="studio-metrics">${metrics.map(([label,count]) => `<article class="panel"><span>${label}</span><strong>${number(count)}</strong></article>`).join('')}</div>
        <div class="studio-columns"><article class="panel studio-card"><h3>My Verified Class Distribution</h3>${bars(data.by_class,0,'My verified counts by original class')}</article>
          <article class="panel studio-card"><h3>Recent Collection Activity</h3>
          ${overview.jobs.filter(job => job.kind === 'collection').map(job => `<p><a href="#studio/history?job=${encodeURIComponent(job.id)}">${escape(job.name)}</a> · ${escape(jobText(job.status))} · ${number(job.counts.accepted)} accepted</p>`).join('') || '<p class="quiet">Start a collection to see its progress here.</p>'}
          <a class="button" href="#studio/collector">Open Collector</a></article></div>`;
      return;
    }
    const {totals, review_counts: counts, by_original: original, by_remapped: remapped, agreement} = overview;
    const metrics = [['Generated candidates',totals.generated],['Quality accepted',totals.stored],['Single-label verified',counts.Accepted],['Single-label pending',counts.Pending],
      ['Single-label uncertain',counts.Uncertain],['Single-label rejected',counts.Rejected],['Single-label needs further review',counts['Needs Further Review']],['Geographic locations',totals.geographic_locations],
      ['Collection batches',totals.collections],['Duplicates',overview.quality_outcomes.filter(row => row.state === 'duplicate').reduce((sum,row) => sum + row.count,0)]];
    scope.innerHTML = `${headline('Dataset Dashboard', 'See collection and review progress from actual stored records.')}
      <div class="studio-metrics">${metrics.map(([label, count]) => `<article class="panel"><span>${label}</span><strong>${number(count)}</strong></article>`).join('')}</div>
      <div class="studio-columns"><article class="panel studio-card"><h3>Original ten-class labels</h3>${bars(original, 0, 'Verified counts by original class')}</article>
        <article class="panel studio-card"><h3>Remapped eight-class labels</h3>${bars(remapped, 0, 'Verified counts by training class')}</article>
        <article class="panel studio-card"><h3>Review progress</h3><progress max="${Math.max(totals.stored, 1)}" value="${totals.reviewed}"></progress>
          <p>${number(totals.reviewed)} reviewed · ${totals.stored ? percent(totals.reviewed / totals.stored) : '0%'} complete</p><p>Image storage · ${(totals.image_bytes / 1048576).toFixed(1)} MiB</p>${bars(overview.reviewer_activity,0,'Patches by reviewer')}
          <p>AI agreement with remapped human labels · ${agreement.compared ? `${number(agreement.matches)} of ${number(agreement.compared)}` : 'No comparisons yet'}</p>${bars(overview.confidence_buckets,0,'AI suggestions by confidence band')}</article>
        <article class="panel studio-card"><h3>Quality and collection</h3>${overview.quality_outcomes.length ? `<ul class="studio-reasons">${overview.quality_outcomes.slice(0,12).map(item => `<li>${escape(item.reason || item.state)} <strong>${number(item.count)}</strong></li>`).join('')}</ul>` : '<p class="quiet">Quality results appear after a collection or import.</p>'}
          ${bars(Object.fromEntries(overview.jobs.filter(item => ['collection','import'].includes(item.kind)).slice(0, 8).reverse().map(item => [`${item.name} · ${item.started.slice(0,10)}`,item.counts.accepted])),0,'Recent collection yields')}</article></div>
      <form class="panel studio-card studio-inline" data-target><label>Verified target per original class <input name="target" type="number" min="1" max="100000" value="${overview.target}" required></label><button class="button">Save target</button><p data-message role="status"></p></form>`;
    const form = scope.querySelector('[data-target]');
    form.onsubmit = event => { event.preventDefault(); action(form, async () => {
      const value = Number(new FormData(form).get('target'));
      await send(`/target/${value}`, {}, 'PUT');
      overview.target = value;
      print(form.querySelector('[data-message]'), 'Target saved.');
    }); };
  }

  function mapAt(container, state, center = [12.9,122.5], zoom = 5) {
    if (!window.L || !container) return null;
    const L = window.L;
    const map = L.map(container, {preferCanvas: true, zoomSnap:.5}).setView(center, zoom);
    const layers = {Street: L.tileLayer('https://tile.openstreetmap.org/{z}/{x}/{y}.png', {attribution:'© OpenStreetMap contributors'})};
    if (state.esriKey) layers.Satellite = L.tileLayer(`https://ibasemaps-api.arcgis.com/arcgis/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}?token=${encodeURIComponent(state.esriKey)}`, {attribution:'Imagery © Esri and contributors'});
    (layers.Satellite || layers.Street).addTo(map);
    L.control.layers(layers, {}, {collapsed:false}).addTo(map);
    view.maps.push(map);
    const observer = new ResizeObserver(() => {
      if (container.isConnected && container.clientWidth) map.invalidateSize({debounceMoveend:true});
    });
    observer.observe(container);
    map.once('unload', () => observer.disconnect());
    return map;
  }

  function searchableMap(container, state, onPlaceSelected, {showMarker = true} = {}) {
    const map = mapAt(container,state);
    if (!map || !window.bindPlaceSearch) return map;
    const search = document.createElement('div');
    search.className = 'place-search studio-place-search';
    search.innerHTML = `<label for="studio-place-query">Find a Philippine place</label>
      <input type="search" id="studio-place-query" data-place-search role="combobox" aria-autocomplete="list"
        aria-expanded="false" aria-controls="studio-place-options" aria-describedby="studio-place-status"
        placeholder="Search a city, municipality, or province…" autocomplete="off">
      <ul class="place-options" id="studio-place-options" role="listbox" aria-label="Matching Philippine places" hidden></ul>
      <small class="place-search-hint" id="studio-place-status" data-place-status role="status"></small>`;
    container.before(search);
    let marker;
    window.bindPlaceSearch(search, place => {
      const {latitude, longitude} = place;
      const center = [latitude,longitude];
      onPlaceSelected?.(place);
      map.setView(center,12,{animate:false});
      if (!showMarker) return;
      if (marker) marker.setLatLng(center);
      else marker = window.L.circleMarker(center,{
        radius:6, color:'#86f4ba', weight:2, fillColor:'#173c2e', fillOpacity:1, interactive:false,
      }).addTo(map);
    }, {
      selected:'Map centered on the selected place.',
      suggestions:'Choose a place to center the map.',
      empty:'No matching place. Try a nearby city or municipality.',
      error:'Place suggestions could not load. You can still pan and zoom the map.',
    });
    return map;
  }

  function showGrid(map, features, fit = false) {
    if (!map) return;
    map.studioGrid?.remove();
    map.studioRenderer ||= window.L.canvas({padding:.25});
    map.studioGrid = window.L.geoJSON({type:'FeatureCollection', features}, {renderer:map.studioRenderer,
      style: item => {
        const color = colors[item.properties.state] || '#70f5b2';
        return {color, fillColor:color, fillOpacity:.2, weight:1.15};
      },
      onEachFeature(item, layer) {
        const {patch_id, reason, state} = item.properties;
        layer.bindPopup(`<strong>${escape(patch_id || statusNames[state] || state)}</strong>${reason ? `<p>${escape(reason)}</p>` : ''}`);
      },
    }).addTo(map);
    if (fit && map.studioGrid.getBounds().isValid()) map.fitBounds(map.studioGrid.getBounds(), {maxZoom:15, padding:[20,20]});
  }

  function collectionCellColor(state) {
    const color = colors[state] || colors.pending;
    return {color, fillColor:color};
  }

  function drawCollectionGrid(map, features, fit) {
    const paths = new Map();
    map.studioGrid?.remove();
    map.studioCollectionRenderer ||= window.L.svg({padding:.25});
    map.studioGrid = window.L.geoJSON({type:'FeatureCollection',features},{
      renderer:map.studioCollectionRenderer, interactive:false,
      style: item => ({...collectionCellColor(item.properties.state),className:'studio-collection-cell',fillOpacity:.2,weight:1.15}),
      onEachFeature: (item,path) => paths.set(item.properties.item_id,{path,state:item.properties.state}),
    }).addTo(map);
    if (fit && map.studioGrid.getBounds().isValid()) map.fitBounds(map.studioGrid.getBounds(), {maxZoom:15,padding:[20,20]});
    return paths;
  }

  function bindPatchReference(card, state, patch) {
    const container = card.querySelector('[data-context-map]');
    const center = [patch.latitude,patch.longitude];
    const map = mapAt(container,state,center,16);
    const compare = card.querySelector('[data-compare-imagery]');
    if (!map) {
      compare.disabled = true;
      container.textContent = 'Map imagery is unavailable.';
      return null;
    }
    const bounds = patch.footprint ? window.L.geoJSON(patch.footprint, {
      interactive:false, style:{color:colors.accepted,weight:2,fill:false},
    }).addTo(map).getBounds() : null;
    const fit = () => {
      map.invalidateSize({pan:false});
      if (bounds?.isValid()) map.fitBounds(bounds,{maxZoom:18,padding:[18,18],animate:false});
      else map.setView(center,16,{animate:false});
    };
    fit();
    const inline = container.parentNode;
    const dialog = card.querySelector('[data-reference-dialog]');
    const expanded = dialog.querySelector('[data-expanded-map]');
    compare.onclick = () => {
      dialog.showModal();
      expanded.append(container);
      fit();
    };
    dialog.querySelector('[data-fit-patch]').onclick = fit;
    dialog.addEventListener('close', () => {
      if (!dialog.isConnected) return;
      inline.append(container);
      fit();
      compare.focus({preventScroll:true});
    });
    return map;
  }

  function collectionHistory(scope, overview, state, jobId) {
    if (jobId) session.collection = jobId;
    scope.innerHTML = `${headline('Collection History', 'Track background collection jobs, imports and AI label batches.')}
      <div class="studio-collector"><article class="panel studio-card"><h3>Jobs</h3><div class="studio-job-list">${overview.jobs.length ? overview.jobs.map(job => `<button type="button" class="button studio-job-row" data-job="${job.id}"><strong>${escape(job.name)}</strong><span>${escape(job.kind)} · ${escape(jobText(job.status))} · ${number(job.total)} items</span></button>`).join('') : '<p class="quiet">No collection or labeling jobs yet.</p>'}</div>
        ${overview.researcher ? '<button type="button" class="button" data-more-history>Load completed collections</button><p class="quiet" data-history-status role="status"></p>' : ''}</article>
      <article class="panel studio-card"><div data-status role="status">Select a job to see its progress.</div><div class="studio-map" data-job-map aria-label="Collection coverage"></div></article></div>`;
    const map = searchableMap(scope.querySelector('[data-job-map]'), state);
    const list = scope.querySelector('.studio-job-list');
    list.onclick = event => {
      const button = event.target.closest('[data-job]');
      if (button) { session.collection = button.dataset.job; watchJob(scope,map,session.collection); }
    };
    const more = scope.querySelector('[data-more-history]');
    if (more) {
      let page = 1;
      const loaded = new Set(overview.jobs.map(job => job.id));
      more.onclick = async () => {
        more.disabled = true;
        try {
          const data = await read(`/collection-history?page=${page}&page_size=25`);
          if (!more.isConnected) return;
          for (const job of data.jobs) {
            if (loaded.has(job.id)) continue;
            loaded.add(job.id);
            const button = document.createElement('button');
            button.type = 'button';
            button.className = 'button studio-job-row';
            button.dataset.job = job.id;
            button.textContent = `${job.name} · ${jobText(job.status)} · ${number(job.accepted)} accepted`;
            list.append(button);
          }
          more.hidden = page * data.page_size >= data.total;
          page++;
        } catch (error) { scope.querySelector('[data-history-status]').textContent = error.message; }
        finally { more.disabled = false; }
      };
    }
    if (jobId || overview.jobs.some(job=>job.id===session.collection)) watchJob(scope, map, session.collection);
  }

  function subscribeJob(active, jobId, onStatus, onError) {
    let source, timer, closed = false;
    const stop = () => {
      closed = true; source?.close(); clearTimeout(timer);
      active.subscriptions.delete(stop);
    };
    active.subscriptions.add(stop);
    const report = job => {
      if (closed || view !== active) return;
      onStatus(job);
      if (job.status !== 'running') {
        invalidateTabCache();
        window.terraContributions?.invalidate(window.terraStaff.user()?.id);
        stop();
      }
    };
    async function poll() {
      if (closed || view !== active) return;
      try { report(await read(`/jobs/${encodeURIComponent(jobId)}`)); }
      catch (error) {
        if (!closed) onError(error);
        if (error.status === 404) stop();
      }
      if (!closed) timer = setTimeout(poll, 2200);
    }
    if (window.EventSource) {
      source = new EventSource(api(`/jobs/${encodeURIComponent(jobId)}/events`));
      source.onmessage = event => report(JSON.parse(event.data));
      source.onerror = () => { source.close(); poll(); };
    } else poll();
    return stop;
  }

  function jobOutcomeStats(job) {
    const outcomes = [['Requested',job.requested],['Generated',job.total],['Downloaded',job.downloaded],
      [job.kind === 'suggestions' ? 'Suggestions saved' : 'Quality accepted',job.counts.accepted],['Quality rejected',job.counts.rejected],
      ['Duplicates',job.counts.duplicate],['Failed',job.counts.failed],['Pending',job.counts.pending + job.counts.working]];
    return `<dl class="studio-mini-stats">${outcomes.map(([label,count]) => `<div><dt>${label}</dt><dd>${number(count)}</dd></div>`).join('')}</dl>`;
  }

  function jobProgressMarkup(job, {collection = false, mapButton = ''} = {}) {
    const controls = [
      ['pause','Pause',job.status === 'running'],['resume','Resume',job.status === 'paused'],
      ['cancel','Cancel',job.status === 'running' || job.status === 'paused'],['retry','Retry failed',job.counts.failed && ['paused','completed_with_errors'].includes(job.status)],
    ];
    return `<div class="studio-job-title"><h3>${escape(job.name)}</h3><span class="pill">${escape(jobText(job.status))}</span></div>
      ${collection ? `<p class="quiet">${escape([...(job.sites || []), job.area_count ? `${number(job.area_count)} ${job.area_count===1 ? 'area' : 'areas'}` : '', dateText(job.started)].filter(Boolean).join(' · '))}</p>` : ''}
      ${job.stage ? `<p class="quiet">${escape([job.stage,...(job.active_locations || [])].join(' · '))}</p>` : ''}
      <progress max="1" value="${job.progress}" aria-label="Job progress"></progress><p class="quiet">${percent(job.progress)} · ${number(job.elapsed_seconds)} s elapsed${job.estimated_seconds == null ? '' : ` · about ${number(job.estimated_seconds)} s remaining`}${job.downloads_per_second == null ? '' : ` · ${job.downloads_per_second} patches/s downloaded`}</p>
      ${jobOutcomeStats(job)}
      ${job.kind === 'import' ? '' : `<div class="studio-actions">${mapButton}${controls.filter(([, , available]) => available).map(([value,label]) => `<button class="button" data-job-action="${value}">${label}</button>`).join('')}</div>`}
      ${job.artifact && job.status === 'completed' ? `<a class="button" href="${escape(api(`/jobs/${job.id}/artifact`))}">Download ${escape(job.artifact.filename)}</a>` : ''}
      ${job.errors?.length ? `<ul class="studio-reasons">${job.errors.map(item => `<li>${escape(item.reason)} <strong>${number(item.count)}</strong></li>`).join('')}</ul>` : ''}`;
  }

  function watchJob(scope, map, jobId, onGrid = (features, fit) => showGrid(map,features,fit)) {
    const active = view;
    const container = scope.querySelector('[data-status]');
    let lastState = '';
    active.unwatch?.();
    const currentWatch = active.watch = {};
    const watching = () => view === active && active.watch === currentWatch;
    let updatingGrid = false;
    async function update(job) {
      try {
        if (!watching()) return;
        const stateKey = JSON.stringify([job.counts, job.downloaded]);
        if (stateKey !== lastState && map && (!updatingGrid || job.status !== 'running')) {
          updatingGrid = true;
          const initialGrid = !lastState;
          lastState = stateKey;
          read(`/jobs/${jobId}?grid=true`).then(full => {
            if (watching() && lastState === stateKey) onGrid(full.grid,initialGrid);
          }).catch(error => {
            if (watching()) print(container,error.message,true);
          }).finally(() => { updatingGrid = false; });
        }
        container.innerHTML = jobProgressMarkup(job);
        for (const button of container.querySelectorAll('[data-job-action]')) button.onclick = async () => {
          if (button.dataset.jobAction === 'cancel') {
            const confirmed = await confirmJobCancellation(button, job.kind === 'collection');
            if (!confirmed || !watching()) return;
          }
          try {
            await send(`/jobs/${jobId}/${button.dataset.jobAction}`, {});
            if (watching()) watchJob(scope,map,jobId,onGrid);
          } catch (error) {
            if (watching()) container.insertAdjacentHTML('beforeend', `<p class="studio-error">${escape(error.message)}</p>`);
          }
        };
      } catch (error) { if (watching()) print(container,error.message,true); }
    }
    active.unwatch = subscribeJob(active, jobId, update, error => print(container,error.message,true));
  }


  const collectionStatus = status => ({
    queued:'Queued', running:'Collecting', paused:'Paused', completed:'Completed',
    completed_with_errors:'Failed', failed:'Failed', cancelled:'Cancelled',
  })[status] || jobText(status);
  const collectionPercent = new Intl.NumberFormat(undefined,{style:'percent',minimumFractionDigits:1,maximumFractionDigits:2});
  const collectionPlace = job => job.sites?.length ? job.sites.join(' · ') : job.name;

  function collectionManager(container, activePanel, {map, canUpdateMap, selectMap, classes}) {
    const isResearcher = window.terraStaff.user().role === 'reviewer';
    const active = view;
    const mounted = () => active === view && !active.abort.signal.aborted;
    container.innerHTML = `<header class="studio-collection-heading"><h3>Collection Job Manager</h3>
      <p>Monitor satellite imagery collection.</p></header>
      <dl class="studio-collection-totals" data-job-totals></dl>
      <details class="studio-advanced studio-collection-patch-totals"><summary>Patch totals</summary><dl class="studio-mini-stats" data-patch-totals></dl></details>
      <section class="studio-collection-section">
        <h4>Collection History</h4>
        <div class="studio-history-tabs" aria-label="Collection status filters">
          ${[['all','All Jobs'],['active','Active'],['completed','Completed'],['failed','Failed'],['cancelled','Cancelled']]
            .map(([value,label])=>`<button type="button" data-history-status="${value}" class="button" aria-pressed="${value==='all'}">${label}</button>`).join('')}
        </div>
        <form class="studio-form studio-history-filters" data-history-filters>
          <label>Location or job ID<input name="search" type="search" placeholder="Search collections…" maxlength="150"></label>
          <details class="studio-advanced"><summary>More filters</summary><div class="studio-inline">
            <label>From date (UTC)<input name="start" type="date"></label><label>Through date (UTC)<input name="end" type="date"></label>
            <label>Geographic group<input name="group" maxlength="150"></label><label>Batch name or ID<input name="batch" maxlength="150"></label>
            <label>Target class<select name="target">${asOptions(classes,'','All classes')}</select></label>
          </div></details>
          <div class="studio-inline"><label>Sort by<select name="sort">${asOptions([['newest','Newest'],['oldest','Oldest'],['accepted','Most accepted'],['duration','Longest duration']],'newest','')}</select></label>
            <button class="button" type="submit">Apply filters</button><button class="button" type="reset">Reset</button></div>
          <label class="studio-check" ${isResearcher ? 'hidden' : ''}><input type="checkbox" name="archived" value="true"> Show archived jobs</label>
        </form>
        <div class="studio-history-list" data-history-list aria-label="Collection history entries" tabindex="0"></div>
        <nav class="studio-history-pagination" aria-label="Collection history pages">
          <span class="quiet" data-history-count></span>
          <div class="studio-inline"><label>Per page<select data-history-size>${asOptions([10,25,50,100],10,'')}</select></label>
            <button type="button" class="button" data-history-page="-1" aria-label="Previous history page">Previous</button>
            <button type="button" class="button" data-history-page="1" aria-label="Next history page">Next</button></div>
        </nav>
        <details class="studio-advanced studio-history-tools"><summary>Manage history</summary>
          <div class="studio-actions" ${isResearcher ? 'hidden' : ''}><button type="button" class="button" data-archive-selected disabled>Archive selected</button>
            <button type="button" class="button" data-archive-all>Archive all completed</button>
            <a class="button" data-history-csv>Export CSV</a></div></details>
      </section>
      <p class="studio-collection-message" data-manager-message role="status"></p>`;
    const find = selector => container.querySelector(selector);
    const activeList = activePanel.querySelector('[data-active-jobs]');
    const activeMessage = activePanel.querySelector('[data-active-message]');
    const latestResult = activePanel.querySelector('[data-latest-collection]');
    const resultCard = latestResult.querySelector('[data-collection-result]');
    const historyList = find('[data-history-list]');
    const message = find('[data-manager-message]');
    const filters = find('[data-history-filters]');
    let historyParams = new URLSearchParams({status:'all',sort:'newest'});
    let page = 1, pageSize = 10, total = 0, status = 'all';
    let historyRows = [], historyRequest = 0, historyRevision = '', historyReady = false;
    let expanded = null, detail = null, detailRequest = 0;
    const marked = new Set();
    let selected = session.collectorJob, gridRequest = 0, gridJob = null, gridCursor = 0, gridPaths, loadingGrid;
    let currentJobs = new Map(), pollToken = 0, pendingTimer, overviewAt = 0;
    let managingHistory = false;
    const busyJobs = new Set();
    const loc = job => escape(collectionPlace(job));
    const mapButton = id => map ? `<button class="button" type="button" data-show-collection="${escape(id)}" aria-pressed="${selected===id && canUpdateMap()}">Show on map</button>` : '';
    const statusTag = state => `<span class="pill studio-collection-state" data-state="${escape(state)}">${escape(collectionStatus(state))}</span>`;
    const buttons = job => [
      ['pause','Pause',job.status==='running'], ['resume','Resume',job.status==='paused'],
      ['cancel','Cancel',['running','paused'].includes(job.status)],
      ['retry','Retry failed',job.counts.failed && ['paused','completed_with_errors'].includes(job.status)],
    ].filter(([, , available])=>available).map(([cmd,label])=>`<button type="button" class="button" data-collection-action="${cmd}" data-id="${escape(job.id)}" ${busyJobs.has(job.id) ? 'disabled' : ''}>${label}</button>`).join('');

    function totals(result) {
      for (const [selector, metrics] of [
        ['[data-job-totals]', [['Total jobs','total'],['Active jobs','active'],['Completed jobs','completed'],['Failed jobs','failed'],['Queued jobs','queued']]],
        ['[data-patch-totals]', [['Downloaded','downloaded'],['Quality accepted','accepted'],['Rejected','rejected'],['Duplicates','duplicates']]],
      ]) {
        const list = find(selector);
        if (!list.children.length) list.innerHTML = metrics.map(([label,key])=>`<div><dt>${label}</dt><dd data-stat="${key}"></dd></div>`).join('');
        for (const value of list.querySelectorAll('[data-stat]')) {
          const count = number(result[value.dataset.stat]);
          if (value.textContent !== count) value.textContent = count;
        }
      }
    }

    function renderCollectionCard(card, job, state, terminal = false) {
      const collecting = state === 'running';
      const stage = collecting ? job.stage || 'Collecting imagery' : state === 'queued' ? 'Waiting to start' : 'Collection paused';
      const metadata = [...(job.sites || []), job.area_count ? `${number(job.area_count)} ${job.area_count === 1 ? 'area' : 'areas'}` : '', dateText(job.started)].filter(Boolean);
      const progress = job.progress;
      if (!card.firstElementChild) card.innerHTML = `<div data-collection-meta></div><div class="studio-collection-track">
        <progress max="1" value="0" aria-label="Patches processed"></progress><span aria-hidden="true"></span>
        </div><div data-collection-values></div>`;
      const meta = card.querySelector('[data-collection-meta]');
      const track = card.querySelector('.studio-collection-track');
      const values = card.querySelector('[data-collection-values]');
      const heading = `<div class="studio-job-title"><strong>${escape(job.name)}</strong>${statusTag(state)}</div>
        <p class="studio-collection-metadata">${escape(metadata.join(' · '))}</p>
        ${terminal ? '' : `<small class="studio-job-id">${escape(job.id)}</small>`}`;
      if (meta.rendered !== heading) meta.innerHTML = meta.rendered = heading;
      track.hidden = terminal && state !== 'completed';
      const meter = track.querySelector('progress');
      if (meter.value !== progress) {
        meter.value = progress;
        track.querySelector('span').style.width = `${100 * meter.position}%`;
      }
      const markup = `<p class="studio-collection-metadata">${track.hidden ? '' : `${collectionPercent.format(progress)} · `}${number(job.elapsed_seconds)} s elapsed${job.downloads_per_second == null ? '' : ` · ${number(job.downloads_per_second)} patches/s downloaded`}${terminal ? '' : ` · ${escape(stage)}`}</p>
        ${jobOutcomeStats(job)}
        <div class="studio-actions">${mapButton(job.id)}${buttons(job)}</div>`;
      if (markup===values.rendered) return;
      const focused = values.contains(document.activeElement) ? document.activeElement : null;
      values.innerHTML = values.rendered = markup;
      if (focused) [...values.querySelectorAll('button')].find(control =>
        control.dataset.collectionAction === focused.dataset.collectionAction && control.dataset.showCollection === focused.dataset.showCollection
      )?.focus({preventScroll:true});
    }

    function renderActive() {
      if (!currentJobs.size) {
        if (!activeList.querySelector('[data-no-active-jobs]')) activeList.innerHTML = '<p class="quiet" data-no-active-jobs>No active collection jobs.</p>';
        return;
      }
      activeList.querySelector(':scope > p')?.remove();
      for (const card of [...activeList.children]) if (!currentJobs.has(card.dataset.collectionJob)) card.remove();
      let index = 0;
      for (const job of currentJobs.values()) {
        let card = [...activeList.children].find(item=>item.dataset.collectionJob===job.id);
        if (!card) {
          card = document.createElement('article');
          card.className = 'studio-collection-progress-card';
          card.dataset.collectionJob = job.id;
        }
        if (activeList.children[index] !== card) activeList.insertBefore(card,activeList.children[index] || null);
        index++;
        renderCollectionCard(card,job,job.collection_status);
      }
    }

    function renderLatestResult(job) {
      latestResult.hidden = !job;
      if (!job) return;
      renderCollectionCard(resultCard,job,job.status,true);
    }

    function renderDetails() {
      const body = historyList.querySelector('[data-history-details]');
      if (!body || !detail) return;
      const points = detail.coordinates || [];
      const coordinates = points.map(point=>`${point.latitude}, ${point.longitude}${point.type==='Point' ? '' : ' (first vertex)'}`);
      body.innerHTML = `${jobOutcomeStats(detail)}
        <p>${detail.downloads_per_second == null ? '—' : number(detail.downloads_per_second)} patches/s · ${escape(detail.name)}</p>
        <p class="studio-job-id">Job ID ${escape(detail.id)}</p>
        <p>Coordinates (lat, lon) ${coordinates.length ? escape(coordinates[0]) : 'Unavailable'}</p>
        ${coordinates.length>1 ? `<details><summary>All ${number(coordinates.length)} recorded areas</summary><ul>${coordinates.map(point=>`<li>${escape(point)}</li>`).join('')}</ul></details>` : ''}
        ${detail.errors?.length ? `<ul class="studio-reasons">${detail.errors.map(item=>`<li>${escape(item.reason)} <strong>${number(item.count)}</strong></li>`).join('')}</ul>` : ''}
        <div class="studio-actions">${buttons(detail)}</div>`;
    }

    function syncSelection() {
      const control = find('[data-archive-selected]');
      control.disabled = managingHistory || !marked.size;
      control.textContent = `${historyParams.has('archived') ? 'Restore' : 'Archive'} selected${marked.size ? ` (${number(marked.size)})` : ''}`;
    }

    function renderHistory() {
      const scroll = historyList.scrollTop;
      const focus = historyList.contains(document.activeElement) ? document.activeElement.dataset : {};
      historyList.innerHTML = historyRows.map(job=>`<article class="studio-history-row">
        <div class="studio-history-row-main">
          ${!isResearcher && status!=='active' ? `<input type="checkbox" value="${escape(job.id)}" data-mark-job="${escape(job.id)}" aria-label="Select ${loc(job)}, ${escape(job.id)}" ${marked.has(job.id) ? 'checked' : ''}>` : ''}
          <button class="studio-history-expand" type="button" data-expand-job="${escape(job.id)}"
            aria-expanded="${expanded===job.id}" aria-controls="collection-detail-${escape(job.id)}"><strong>${loc(job)}</strong>
            <small>${escape(dateText(job.started))} · ${number(job.accepted)} accepted · ${number(job.elapsed_seconds)} s</small></button>
          ${statusTag(currentJobs.get(job.id)?.collection_status || job.status)}
        </div><div class="studio-history-map">${mapButton(job.id)}</div>
        <div id="collection-detail-${escape(job.id)}" ${expanded===job.id ? 'data-history-details' : 'hidden'}>Loading details…</div></article>`
      ).join('') || '<p class="quiet">No collection jobs match these filters.</p>';
      renderDetails();
      historyList.scrollTop = scroll;
      for (const control of historyList.querySelectorAll('[data-expand-job],[data-show-collection],[data-mark-job],[data-collection-action]')) {
        const data = control.dataset;
        if (Object.keys(data).length && Object.keys(data).every(key=>data[key]===focus[key])) control.focus({preventScroll:true});
      }
      print(find('[data-history-count]'), total ? `${number((page-1)*pageSize+1)}–${number(Math.min(page*pageSize,total))} of ${number(total)} jobs` : '0 matching jobs');
      find('[data-history-page="-1"]').disabled = page<=1;
      find('[data-history-page="1"]').disabled = page*pageSize>=total;
      find('[data-history-csv]').href = api(`/collection-history.csv?${historyParams}`);
      find('[data-archive-all]').hidden = historyParams.has('archived');
      syncSelection();
    }

    async function loadDetail(id) {
      const token = ++detailRequest;
      try {
        const job = await read(`/jobs/${encodeURIComponent(id)}`);
        if (!mounted() || expanded!==id || detailRequest!==token) return;
        detail = job;
        renderDetails();
      } catch (error) {
        if (mounted() && expanded===id && detailRequest===token) print(historyList.querySelector('[data-history-details]'),error.message,true);
      }
    }

    async function loadHistory({reset = false, revision = historyRevision} = {}) {
      const token = ++historyRequest;
      if (reset) {
        marked.clear();
        historyList.scrollTop = 0;
      }
      const query = new URLSearchParams(historyParams);
      query.set('page',page);
      query.set('page_size',pageSize);
      try {
        const result = await read(`/collection-history?${query}`);
        if (!mounted() || token!==historyRequest) return;
        historyReady = true;
        historyRevision = revision;
        const previous = historyRows.find(job=>job.id===expanded);
        historyRows = result.jobs;
        page = result.page;
        total = result.total;
        const open = historyRows.find(job=>job.id===expanded);
        if (!open) { expanded = null; detail = null; }
        if (open && previous?.updated!==open.updated) loadDetail(open.id);
        renderHistory();
      } catch(error) {
        if (mounted() && token===historyRequest) print(message,error.message,true);
      }
    }

    function applyFilters() {
      historyParams = new URLSearchParams([...new FormData(filters)].filter(([,value])=>String(value).trim()));
      historyParams.set('status',status);
      page = 1;
      expanded = null;
      detail = null;
      loadHistory({reset:true});
    }

    async function updateGrid(fit = false) {
      if (!map || !selected || !canUpdateMap()) return;
      const id = selected;
      if (!fit && (gridJob===id || loadingGrid===id)) return;
      const token = ++gridRequest;
      loadingGrid = id;
      try {
        const {grid,grid_cursor:cursor} = await read(`/jobs/${encodeURIComponent(id)}?grid=true`);
        if (!mounted() || token!==gridRequest || selected!==id || !canUpdateMap()) return;
        gridPaths = drawCollectionGrid(map,grid,fit);
        gridJob = id;
        gridCursor = cursor ?? 0;
      } catch (error) {
        if (mounted() && token===gridRequest) print(activeMessage,error.message,true);
      } finally {
        if (token===gridRequest) loadingGrid = null;
      }
    }

    function updateGridColors(changes, after) {
      if (!changes || changes.job_id!==selected || changes.job_id!==gridJob || gridCursor!==after || !canUpdateMap()) return;
      const states = new Map();
      for (const event of changes.events) if (event.item_id) states.set(event.item_id,event.state);
      for (const [key,state] of states) {
        const cell = gridPaths.get(key);
        if (!cell || state===cell.state) continue;
        cell.path.setStyle(collectionCellColor(state));
        cell.state = state;
      }
      gridCursor = changes.cursor;
    }

    async function poll({fit = false} = {}) {
      if (!mounted()) return;
      clearTimeout(pendingTimer);
      const token = ++pollToken;
      let delay = 5000;
      try {
        const overview = fit || Date.now()-overviewAt>=2400;
        const params = new URLSearchParams({active_only:'true',overview:String(overview)});
        const after = gridCursor;
        if (selected && selected===gridJob && !loadingGrid && canUpdateMap()) {
          params.set('grid_job',selected);
          params.set('after',after);
        }
        const {jobs,summary,history_revision:revision,latest_result:last,grid_updates:changes} = await read(`/collection-progress?${params}`);
        if (!mounted() || token!==pollToken) return;
        const priorJobs = currentJobs;
        currentJobs = new Map(jobs.map(job=>[job.id,job]));
        if (jobs.some(job=>job.status==='running')) delay = 160;
        else if (jobs.length) delay = 2400;
        if (!selected && jobs.length && canUpdateMap()) { selected = session.collectorJob = jobs[0].id; fit = true; }
        renderActive();
        updateGridColors(changes,after);
        if (selected) updateGrid(fit);
        if (summary) {
          const revisionKey = JSON.stringify(revision);
          if (session.collectionRevision !== revisionKey) {
            session.collectionRevision = revisionKey;
            invalidateTabCache();
            window.terraContributions?.invalidate(window.terraStaff.user()?.id);
          }
          overviewAt = Date.now();
          totals(summary);
          renderLatestResult(last);
          const version = JSON.stringify(status==='active' ? jobs.map(job=>[job.id,job.updated,job.collection_status,job.counts.accepted]) : revision);
          if (!historyReady || version!==historyRevision) loadHistory({revision:version});
        } else if ([...priorJobs.keys()].some(id=>!currentJobs.has(id))) {
          overviewAt = 0;
          delay = 0;
        }
      } catch (error) {
        if (mounted() && token===pollToken) print(activeMessage,error.message,true);
      } finally {
        if (mounted() && token===pollToken) pendingTimer = setTimeout(poll,delay);
      }
    }

    async function archive(allCompleted, trigger) {
      if (managingHistory) return;
      const archived = historyParams.has('archived');
      const ids = allCompleted ? [] : [...marked];
      if (!archived) {
        const confirmed = await window.confirmTerraScope({
          title:allCompleted ? 'Archive completed jobs?' : `Archive ${number(ids.length)} selected ${ids.length === 1 ? 'job' : 'jobs'}?`,
          message:'Move these jobs to the archived view in Collection History.',
          confirmLabel:'Archive Jobs', icon:'folder-open', trigger,
        });
        if (!confirmed || !mounted()) return;
      }
      managingHistory = true;
      syncSelection();
      find('[data-archive-all]').disabled = true;
      try {
        const {changed} = await send('/collection-history/archive',{
          action:archived?'restore':'archive', all_completed:allCompleted, ids,
        });
        if (!mounted()) return;
        print(message,`${number(changed)} ${changed===1?'job':'jobs'} ${archived?'restored':'archived'}.`);
        marked.clear();
        await loadHistory();
        poll();
      } catch (error) { if (mounted()) print(message,error.message,true); }
      finally {
        managingHistory = false;
        if (mounted()) {
          syncSelection();
          find('[data-archive-all]').disabled = false;
        }
      }
    }

    filters.onsubmit = event => { event.preventDefault(); applyFilters(); };
    filters.onreset = () => queueMicrotask(applyFilters);
    filters.elements.archived.onchange = applyFilters;
    filters.elements.sort.onchange = applyFilters;
    find('[data-history-size]').onchange = event => { pageSize = Number(event.target.value); page = 1; loadHistory({reset:true}); };
    historyList.onchange = event => {
      if (event.target.dataset.markJob) {
        if (event.target.checked) marked.add(event.target.dataset.markJob);
        else marked.delete(event.target.dataset.markJob);
        syncSelection();
      }
    };
    container.onclick = activePanel.onclick = async event => {
      const button = event.target.closest('button');
      if (!button) return;
      const data = button.dataset;
      if (data.historyStatus) {
        status = data.historyStatus;
        container.querySelectorAll('[data-history-status]').forEach(tab=>tab.setAttribute('aria-pressed',String(tab===button)));
        applyFilters();
      } else if (data.historyPage) {
        page = Math.max(1,Math.min(Math.ceil(total/pageSize),page + Number(data.historyPage)));
        loadHistory({reset:true});
      } else if (data.expandJob) {
        expanded = expanded===data.expandJob ? null : data.expandJob;
        detail = null;
        renderHistory();
        if (expanded) loadDetail(expanded);
      } else if (data.showCollection) {
        selected = session.collectorJob = data.showCollection;
        selectMap();
        for (const panel of [container,activePanel]) {
          for (const control of panel.querySelectorAll('[data-show-collection]')) {
            control.setAttribute('aria-pressed',String(control.dataset.showCollection===selected));
          }
        }
        updateGrid(true);
      } else if (data.collectionAction) {
        if (busyJobs.has(data.id)) return;
        if (data.collectionAction==='cancel') {
          const confirmed = await confirmJobCancellation(button);
          if (!confirmed || !mounted()) return;
        }
        const feedback = activePanel.contains(button) ? activeMessage : message;
        busyJobs.add(data.id);
        button.disabled = true;
        try {
          await send(`/jobs/${encodeURIComponent(data.id)}/${data.collectionAction}`,{});
          if (mounted()) print(feedback,'Collection job updated.');
        } catch (error) {
          if (mounted()) print(feedback,error.message,true);
        } finally {
          busyJobs.delete(data.id);
          button.disabled = false;
          if (mounted()) poll();
        }
      } else if (button.hasAttribute('data-archive-all')) archive(true, button);
      else if (button.hasAttribute('data-archive-selected')) archive(false, button);
    };
    historyList.innerHTML = '<p class="quiet">Loading history…</p>';
    find('[data-history-page="-1"]').disabled = find('[data-history-page="1"]').disabled = true;
    active.abort.signal.addEventListener('abort',()=>clearTimeout(pendingTimer),{once:true});
    poll({fit:true});
    return id => {
      session.collectorJob = id;
      if (!mounted()) return;
      selected = id;
      poll({fit:true});
    };
  }

  function collector(scope, overview, state) {
    const active = view;
    const today = new Date().toISOString().slice(0,10);
    const start = new Date(Date.now() - 180 * 86400000).toISOString().slice(0,10);
    const scarce = Object.entries(overview.by_original).sort((a,b) => (a[1] - b[1])).slice(0,3).map(([name,count]) => `${name} (${number(count)}/${number(overview.target)})`);
    scope.innerHTML = `${headline('Automated Batch Collector', 'Draw or import Philippine areas. Sentinel-2 supplies the dataset imagery at 10 m resolution.')}
      <div class="studio-collector"><div class="studio-collector-sidebar"><form class="panel studio-card studio-form" data-collector>
      <label>Dataset name<input name="name" required maxlength="100" value="Philippine Sentinel-2 collection"></label>
      <label>Candidate class<select name="candidate_label">${asOptions(overview.taxonomy.original_classes, '', 'Unassigned candidate')}</select></label>
      <small class="quiet">Lowest verified counts · ${escape(scarce.join(' · '))}</small>
      <details class="studio-advanced"><summary>Collection preferences</summary>
        <label>Prioritize areas<select name="sampling">${asOptions([['queued','Queue order'],['diverse','Geographic diversity'],['shortages','Verified class shortages']],'queued','')}</select></label>
      </details>
      <div class="studio-inline"><label>Draw mode<select name="draw_mode">${asOptions([['point','Grid center'],['rectangle','Rectangle corners'],['polygon','Polygon vertices'],['highway','Highway route'],['river','River route']], 'point','')}</select></label><label>Region or site<input name="region" maxlength="150" placeholder="Optional geographic group"></label></div>
      <div class="studio-actions"><button class="button" type="button" data-finish>Finish shape</button><button class="button" type="button" data-clear>Clear shapes</button></div>
      <details class="studio-advanced"><summary>Coordinates and OpenStreetMap corridors</summary>
        <div class="studio-inline"><label>Latitude<input data-lat type="number" step="any" min="4" max="23" placeholder="14.5995"></label><label>Longitude<input data-lon type="number" step="any" min="115" max="128" placeholder="120.9842"></label></div>
        <div class="studio-actions"><button class="button" type="button" data-add-point>Use coordinates</button><button class="button" type="button" data-osm="highway">Find highways nearby</button><button class="button" type="button" data-osm="river">Find rivers nearby</button></div>
        <div class="studio-inline" data-ways hidden><label>OpenStreetMap routes<select data-way></select></label><button class="button" type="button" data-queue-way>Queue route</button></div>
        <small class="quiet">Route data © OpenStreetMap contributors · ODbL.</small>
      </details>
      <label>Import areas<input type="file" data-area-file accept=".geojson,.json,.csv,.kml"></label>
      <p class="quiet" data-queued></p>
      <label>Point grid preset<select name="preset">${asOptions((overview.researcher ? [4,8,16] : [4,8,16,32,64]).map(n => [n,`${n} × ${n} · up to ${number(n*n)} patches`]).concat([['custom','Custom']]),4,'')}</select></label>
      <div class="studio-inline"><label>Grid rows<input type="number" name="rows" min="1" max="64" value="4" required></label><label>Grid columns<input type="number" name="columns" min="1" max="64" value="4" required></label><label>Requested maximum<input type="number" name="max_patches" min="1" max="${overview.researcher ? 256 : 10000}" value="16" required></label></div>
      ${overview.researcher ? '<p class="quiet">Up to 256 patches and 32 areas per job. Two unfinished collection jobs per account.</p>' : ''}
      <div class="studio-inline"><label>Start date<input type="date" name="start_date" max="${today}" value="${start}" required></label><label>End date<input type="date" name="end_date" max="${today}" value="${today}" required></label></div>
      <details class="studio-advanced"><summary>Acquisition and quality settings</summary><div class="studio-inline">
      <label>Spacing (m)<input type="number" name="spacing_m" min="640" max="5120" value="640" required></label><label>Corridor width (m)<input type="number" name="corridor_width_m" min="40" max="4000" value="320" required></label>
      <label>Polygon coverage (%)<input type="number" name="minimum_coverage" min="1" max="100" value="85" required></label><label>Scene cloud limit (%)<input type="number" name="max_cloud" min="0" max="95" value="35" required></label>
      <label>Minimum quality (%)<input type="number" name="min_quality" min="0" max="100" value="8" required></label><label>Overlap tolerance (%)<input type="number" name="max_overlap" min="0" max="50" value="0" required></label>
      <label>Near-duplicate tolerance<input type="number" name="duplicate_sensitivity" min="0" max="8" value="3" required></label><label>Concurrent requests<input type="number" name="concurrency" min="1" max="4" value="2" required></label>
      <label>Scene preference<select name="acquisition">${asOptions([['clearest','Lowest cloud cover first'],['newest','Newest first']], 'clearest','')}</select></label></div></details>
      <div class="studio-actions"><button class="button" type="button" data-plan>Preview grid</button><button class="button button-primary" type="submit">Start collection</button></div><p data-message role="status"></p></form>
      <section class="panel studio-card studio-collection-manager" data-collection-manager aria-label="Collection Job Manager"></section></div>
      <div class="studio-collector-main">
        <article class="panel studio-card"><div class="studio-map" data-map aria-label="Draw a Philippine collection area"></div>
          <div class="studio-actions studio-center-selection"><output data-grid-center aria-live="polite"></output><button class="button" type="button" data-queue-center hidden>Add center to batch</button></div>
          <div class="studio-legend">${Object.entries(statusNames).filter(([key]) => key !== 'cancelled').map(([key,label]) => `<span><i style="--studio-swatch:${colors[key]}"></i>${label}</span>`).join('')}</div></article>
        <div class="panel studio-card studio-collection-jobs" data-collection-jobs>
          <section aria-labelledby="studio-active-collection-heading">
            <h3 id="studio-active-collection-heading">Active collection jobs</h3>
            <div class="studio-active-jobs" data-active-jobs><p class="quiet">Loading collection jobs…</p></div>
          </section>
          <section class="studio-collection-section" data-latest-collection hidden aria-label="Latest collection result">
            <h4>Latest collection result</h4>
            <div class="studio-collection-progress-card" data-collection-result></div>
          </section>
          <p class="studio-collection-message" data-active-message role="status"></p>
        </div>
      </div></div>`;
    const form = scope.querySelector('form');
    const message = form.querySelector('[data-message]');
    const latitudeInput = form.querySelector('[data-lat]');
    const longitudeInput = form.querySelector('[data-lon]');
    const centerOutput = scope.querySelector('[data-grid-center]');
    const queueCenter = scope.querySelector('[data-queue-center]');
    let points = [], drawing = null, queued = null, centerMarker = null;
    let planning = Boolean(session.collectorCenter || session.areas.length);
    let viewingCollection = false;
    let draftRevision = 0;
    let searchedPlace;
    const mapContainer = scope.querySelector('[data-map]');
    const map = searchableMap(mapContainer, state, place => {
      searchedPlace = place;
      latitudeInput.value = place.latitude;
      longitudeInput.value = place.longitude;
      if (form.elements.draw_mode.value === 'point') selectCenter(place.latitude,place.longitude);
      else changeDraft();
    },{showMarker:false});
    const searchInput = scope.querySelector('.studio-place-search [data-place-search]');
    const searchStatus = scope.querySelector('.studio-place-search [data-place-status]');
    function beginDraft() {
      if (planning && !viewingCollection) return;
      planning = true;
      viewingCollection = false;
      map?.studioGrid?.remove();
      scope.querySelectorAll('[data-show-collection][aria-pressed="true"]').forEach(control=>control.setAttribute('aria-pressed','false'));
    }
    function changeDraft() {
      draftRevision++;
      beginDraft();
      map?.studioGrid?.remove();
    }
    const trackCollection = collectionManager(scope.querySelector('[data-collection-manager]'),scope.querySelector('[data-collection-jobs]'),{
      map,
      classes:overview.taxonomy.original_classes,
      canUpdateMap:()=>!planning || viewingCollection,
      selectMap:() => {
        viewingCollection = true;
        draftRevision++;
        mapContainer.scrollIntoView?.({block:'nearest'});
      },
    });
    const redraw = () => {
      print(form.querySelector('[data-queued]'), `${session.areas.length} queued areas for the next collection${points.length ? ` · ${points.length} drawing points` : ''}`);
      const center = session.collectorCenter;
      queueCenter.hidden = !center;
      const guidance = form.elements.draw_mode.value === 'point' ? 'Click the map or select a place to set the grid center.' : 'Use the map to draw the collection area.';
      centerOutput.textContent = center
        ? `Grid center · ${center.label ? `${center.label} · ` : ''}${center.latitude.toFixed(5)}, ${center.longitude.toFixed(5)}`
        : guidance;
      if (!map) return;
      queued?.remove(); drawing?.remove(); centerMarker?.remove();
      queued = window.L.geoJSON(session.areas.map(area => ({type:'Feature',geometry:area.geometry})), {
        interactive:false, style:{color:'#8bfaaf',weight:2,fillOpacity:.04},
        pointToLayer:(_, point)=>window.L.circleMarker(point,{interactive:false,radius:4,color:'#9db3aa',weight:2,fillOpacity:.4}),
      }).addTo(map);
      if (center) centerMarker = window.L.circleMarker([center.latitude,center.longitude],{
        interactive:false,radius:6,color:'#a3edff',weight:2,fillColor:'#173c2e',fillOpacity:.9,
      }).addTo(map);
      if (points.length) drawing = window.L.polyline(points.map(([lon,lat]) => [lat,lon]), {
        interactive:false,color:'#a3edff',dashArray:'6 5',
      }).addTo(map);
    };
    const area = (geometry, mode, label = '') => ({
      geometry, candidate_label:form.elements.candidate_label.value || ({highway:'Highway',river:'River'})[mode] || null,
      region:form.elements.region.value.trim() || label.slice(0,150), reference:`Drawn ${mode} on navigation map`,
    });
    const centerArea = center => area({type:'Point',coordinates:[center.longitude,center.latitude]},'point',center.label);
    function selectCenter(latitude,longitude) {
      if (!Number.isFinite(latitude) || !Number.isFinite(longitude) || latitude < 4 || latitude > 23 || longitude < 115 || longitude > 128) {
        print(message,'Choose coordinates within the Philippine collection area.',true);
        return;
      }
      changeDraft();
      const label = searchedPlace?.latitude === latitude && searchedPlace?.longitude === longitude ? searchedPlace.label : '';
      session.collectorCenter = {latitude,longitude,label};
      latitudeInput.value = latitude;
      longitudeInput.value = longitude;
      if (!label && searchInput) {
        searchInput.value = '';
        searchStatus.textContent = '';
      }
      print(message,'');
      redraw();
    }
    const append = geometry => {
      changeDraft();
      session.areas.push(area(geometry,form.elements.draw_mode.value));
      points = [];
      redraw();
    };
    map?.on('click', event => {
      const mode = form.elements.draw_mode.value;
      if (mode === 'point') { selectCenter(event.latlng.lat,event.latlng.lng); return; }
      changeDraft();
      points.push([event.latlng.lng,event.latlng.lat]);
      if (mode === 'rectangle' && points.length === 2) {
        const [[west,north],[east,south]] = points;
        append({type:'Polygon',coordinates:[[[west,north],[east,north],[east,south],[west,south],[west,north]]]});
      } else redraw();
    });
    form.elements.draw_mode.onchange = () => {
      if (form.elements.draw_mode.value!=='point') session.collectorCenter = null;
      points = [];
      redraw();
    };
    form.querySelector('[data-finish]').onclick = () => {
      const mode = form.elements.draw_mode.value;
      if (mode === 'polygon' && points.length >= 3) append({type:'Polygon',coordinates:[[...points,points[0]]]});
      else if (['highway','river'].includes(mode) && points.length >= 2) append({type:'LineString',coordinates:points});
      else print(message,'Choose at least three polygon vertices or two corridor points.',true);
    };
    form.addEventListener('input',changeDraft);
    form.querySelector('[data-clear]').onclick = () => {
      changeDraft();
      session.areas = [];
      session.collectorCenter = null;
      points = [];
      latitudeInput.value = longitudeInput.value = '';
      if (searchInput) {
        searchInput.value = '';
        searchStatus.textContent = '';
      }
      redraw();
    };
    queueCenter.onclick = () => {
      if (!session.collectorCenter) return;
      changeDraft();
      session.areas.push(centerArea(session.collectorCenter));
      session.collectorCenter = null;
      redraw();
    };
    form.querySelector('[data-add-point]').onclick = () => {
      if (!latitudeInput.value || !longitudeInput.value || !latitudeInput.checkValidity() || !longitudeInput.checkValidity()) {
        print(message,'Enter Philippine latitude and longitude.',true);
        return;
      }
      const latitude = Number(latitudeInput.value), longitude = Number(longitudeInput.value);
      selectCenter(latitude,longitude);
      map?.setView([latitude,longitude],12,{animate:false});
    };
    let ways = [];
    for (const button of form.querySelectorAll('[data-osm]')) button.onclick = () => action(form, async () => {
      if (!map) throw new Error('Open the map before looking up routes.');
      const center = map.getCenter();
      const response = await read(`/corridors?${new URLSearchParams({latitude:center.lat,longitude:center.lng,kind:button.dataset.osm})}`);
      ways = response.areas;
      form.querySelector('[data-ways]').hidden = !ways.length;
      form.querySelector('[data-way]').innerHTML = asOptions(ways.map((way,index) => [index,way.region]),0,'');
      print(message,ways.length ? `Found ${number(ways.length)} route segments near this map center.` : 'No matching route segments nearby. Move the map center or draw a route.');
    });
    form.querySelector('[data-queue-way]').onclick = () => {
      const way = ways[Number(form.querySelector('[data-way]').value)];
      if (!way) return;
      changeDraft();
      session.areas.push(way); redraw();
      map?.fitBounds(window.L.geoJSON(way.geometry).getBounds(), {maxZoom:14,padding:[20,20]});
    };
    form.elements.preset.onchange = () => {
      const size = Number(form.elements.preset.value);
      if (size) { form.elements.rows.value = size; form.elements.columns.value = size; form.elements.max_patches.value = size ** 2; }
    };
    form.querySelector('[data-area-file]').onchange = event => action(form, async () => {
      if (!event.target.files[0]) return;
      const data = new FormData(); data.append('file',event.target.files[0]);
      const result = await (await request('/areas/import',{method:'POST',body:data})).json();
      if (view !== active) return;
      changeDraft();
      session.areas.push(...result.areas); redraw();
      if (queued?.getBounds().isValid()) map.fitBounds(queued.getBounds(), {padding:[20,20],maxZoom:13});
      print(message,`Added ${number(result.areas.length)} areas.`);
    });
    function payload(center = session.collectorCenter) {
      if (points.length) throw new Error('Finish or clear the current shape before continuing.');
      const areas = center ? [centerArea(center), ...session.areas] : [...session.areas];
      if (!areas.length) throw new Error('Click the map, choose a place, or import an area file.');
      const data = Object.fromEntries(new FormData(form));
      for (const key of ['rows','columns','max_patches','spacing_m','corridor_width_m','max_cloud','duplicate_sensitivity','concurrency']) data[key] = Number(data[key]);
      for (const key of ['minimum_coverage','min_quality','max_overlap']) data[key] = Number(data[key]) / 100;
      return {...data, areas, candidate_label:data.candidate_label || null};
    }
    form.querySelector('[data-plan]').onclick = () => action(form,async () => {
      const draft = payload();
      beginDraft();
      viewingCollection = false;
      const revision = draftRevision;
      const result = await send('/plan',draft);
      if (view !== active || revision !== draftRevision) return;
      if (map) {
        centerMarker?.remove();
        drawCollectionGrid(map,result.grid,true);
      }
      print(message, `${number(result.patches)} planned patches across ${number(result.blocks)} imagery ${result.blocks === 1 ? 'block' : 'blocks'} · ${number(result.effective_spacing_m)} m spacing.`);
    });
    form.onsubmit = event => { event.preventDefault(); action(form,async () => {
      const center = session.collectorCenter;
      const submitted = payload(center);
      const revision = draftRevision;
      const result = await send('/jobs',submitted);
      session.collection = result.id;
      const submittedAreas = new Set(submitted.areas);
      session.areas = session.areas.filter(area => !submittedAreas.has(area));
      if (session.collectorCenter === center) session.collectorCenter = null;
      if (view !== active) { trackCollection(result.id); return; }
      if (revision === draftRevision) {
        planning = false;
        viewingCollection = false;
        map?.studioGrid?.remove();
      }
      redraw();
      print(message,'Collection started. You can queue and preview a new area while it runs.');
      trackCollection(result.id);
    }); };
    if (session.collectorCenter) {
      const {latitude,longitude,label} = session.collectorCenter;
      latitudeInput.value = latitude;
      longitudeInput.value = longitude;
      if (searchInput) searchInput.value = label;
      map?.setView([latitude,longitude],12,{animate:false});
    }
    redraw();
  }

  function collectionValues(overview) {
    return overview.collection_options || overview.jobs.filter(job => ['collection','import'].includes(job.kind)).map(job => [job.id,job.name]);
  }

  function labeling(scope, overview) {
    scope.innerHTML = `${headline('AI-Assisted Labeling', 'Batch inference uses the deployed Philippine eight-class model. Suggestions go to the human review queue.')}
      <div class="studio-columns"><form class="panel studio-card studio-form" data-suggest><label>Collection<select name="collection">${asOptions(collectionValues(overview),'','All collections')}</select></label>
      <div class="studio-inline"><label>High confidence threshold (%)<input name="high" type="number" min="1" max="100" value="90" required></label><label>Medium threshold (%)<input name="medium" type="number" min="0" max="99" value="70" required></label></div>
      <p class="quiet">By default, the job scores patches with missing or outdated predictions.</p>
      <label class="studio-check"><input type="checkbox" name="rescore"> Also recalculate current suggestions</label>
      <button class="button button-primary" type="submit">Generate suggestions</button><p data-message role="status"></p></form>
      <article class="panel studio-card"><h3>Review broader suggestions</h3><dl class="studio-definition"><div><dt>Cropland</dt><dd>AnnualCrop or PermanentCrop</dd></div><div><dt>Grassland</dt><dd>HerbaceousVegetation or Pasture</dd></div></dl><p>Use the image and location evidence to choose the original class. Confidence bands help prioritize review.</p><a class="button" href="#studio/review">Open Review Studio</a><div data-status role="status"></div></article></div>`;
    const form = scope.querySelector('form');
    form.onsubmit = event => { event.preventDefault(); action(form,async () => {
      const values = new FormData(form);
      const output = await send('/suggestions',{collection: values.get('collection') || null, high:Number(values.get('high'))/100,medium:Number(values.get('medium'))/100,rescore:values.has('rescore')});
      session.collection = output.id;
      print(form.querySelector('[data-message]'), 'Inference queued. Review labels stay pending until a reviewer confirms them.');
      watchJob(scope,null,output.id);
    }); };
  }

  const aiSorts = [['newest','Newest collected'],['oldest','Oldest collected'],['confidence','Highest AI confidence'],
    ['low','Lowest AI confidence'],['selected','Highest selected-class probability'],['random','Random order'],
    ['diversity','Geographic diversity first'],['priority','Disagreement and low confidence'],['quality','Image quality'],
    ['location','Geographic location'],['shortage','Classes with shortages']];
  const confidenceChoices = [['','All confidence levels'],['very_high','90–100%'],['high','80–89.99%'],
    ['moderate','70–79.99%'],['low','50–69.99%'],['very_low','Below 50%'],['custom','Custom range']];
  const reviewModes = [['manual','Manual class filtering'],['balance','Automatic class balancing'],['geography','Geographic diversity']];

  function filtersForm(overview, scopeName, wordBatch, library) {
    const data = session.filters[scopeName] || {};
    const sortOptions = [...aiSorts];
    if (wordBatch) sortOptions.unshift(['word','Word document order']);
    const selected = (data.ai_classes || data.ai_class || '').split(',').filter(Boolean);
    const confidenceBand = data.ai_band || (data.ai_min != null || data.ai_max != null ? 'custom' : '');
    const displayConfidence = value => value == null ? '' : Number((value * 100).toFixed(2));
    const status = `<label>Review status<select name="status">${asOptions(statuses.map(value=>[value,reviewStatus(value)]),data.status,'All statuses')}</select></label>`;
    const sort = `<label>Sort by<select name="sort">${asOptions(sortOptions,data.sort || 'newest','')}</select></label>`;
    return `<form class="panel studio-card studio-form studio-review-filters" data-filter>
      ${library ? '' : `<h3>AI-Assisted Review Filters</h3>
      <span>AI Predicted Class</span>
      <div class="studio-class-choices" role="group" aria-label="AI Predicted Class">
        <button class="button studio-class-choice" type="button" data-ai-choice="" aria-pressed="${!selected.length}">All classes</button>
        ${overview.taxonomy.classes.map(label=>`<button class="button studio-class-choice" type="button" data-ai-choice="${escape(label)}" aria-pressed="${selected.includes(label)}">${escape(label)}</button>`).join('')}
      </div>
      <input type="hidden" name="ai_classes" value="${escape(selected.join(','))}">
      <input type="hidden" name="seed" value="${escape(data.seed)}">
      <div class="studio-filter">
        ${status}${sort}
        <label>Prediction match<select name="ai_match">${asOptions([['top1','Top-1 prediction'],['top3','Top-3 predictions'],
          ['any','Any selected class (primary)']],data.ai_match || 'top1','')}</select></label>
        <label>AI confidence<select name="ai_band">${asOptions(confidenceChoices,confidenceBand,'')}</select></label>
        <label>Review priority<select name="queue_mode">${asOptions(reviewModes,data.queue_mode || 'manual','')}</select></label>
      </div>
      <div class="studio-filter" data-ai-range ${confidenceBand==='custom' ? '' : 'hidden'}>
        <label>Minimum AI confidence (%)<input type="number" name="ai_min" min="0" max="100" step=".01" value="${displayConfidence(data.ai_min)}"></label>
        <label>Maximum AI confidence (%)<input type="number" name="ai_max" min="0" max="100" step=".01" value="${displayConfidence(data.ai_max)}"></label>
      </div>
      <p class="quiet">Uses original model scores. Top-3 includes competing predictions. Select more than one class to match any of them.</p>
      <details data-extra-filters><summary>Location, review history and other filters</summary>`}
      <div class="studio-filter">
      <label>Find patch<input name="search" value="${escape(data.search)}" placeholder="Patch ID"></label>
      <label>Candidate class<select name="candidate">${asOptions(overview.taxonomy.original_classes,data.candidate,'All candidate classes')}</select></label>
      <label>Human class<select name="label">${asOptions(overview.taxonomy.original_classes,data.label,'All human classes')}</select></label>
      ${library ? `<label>AI class<select name="ai_class">${asOptions(overview.taxonomy.classes,data.ai_class,'All AI classes')}</select></label>${status}${sort}` : ''}
      <label>Collection<select name="collection">${asOptions(collectionValues(overview),data.collection,'All collections')}</select></label>
      <label>Region<input name="region" value="${escape(data.region)}" placeholder="Province or site"></label>
      ${library ? '' : `<label>Geographic group<input name="geo_group" list="studio-geo-groups" maxlength="160" value="${escape(data.geo_group)}" placeholder="All groups"><datalist id="studio-geo-groups"></datalist></label>`}
      <label>Reviewed by<input name="reviewer" value="${escape(data.reviewer)}" placeholder="Any saved reviewer"></label>
      <label>Geographic split<select name="split">${asOptions(['train','validation','test'],data.split,'All splits')}</select></label>
      <label>From date<input type="date" name="from_date" value="${escape(data.from_date)}"></label><label>Through date<input type="date" name="to_date" value="${escape(data.to_date)}"></label>
      <label class="studio-check"><input type="checkbox" name="disagreement"${data.disagreement ? ' checked' : ''}> AI disagreement only</label>
      <label class="studio-check"><input type="checkbox" name="needs_review"${data.needs_review ? ' checked' : ''}> Flagged conflicts only</label>
      </div>${library ? '' : '</details>'}
      <div class="studio-actions"><button class="button button-primary" type="submit">Apply filters</button><button class="button" type="button" data-clear-filters>Clear filters</button>
      ${library ? '' : '<a class="button" data-export-queue href="#studio/offline?queue=1">Export filtered Word batch</a>'}</div>
      ${library ? '' : '<p class="studio-active-queue" data-queue-summary role="status"></p>'}</form>`;
  }

  function aiDetails(patch) {
    const ai = patch.ai;
    if (!ai) return '<p class="quiet">Run AI-Assisted Labeling to generate a suggestion.</p>';
    return `<div class="studio-suggestion"><strong>${escape(ai.label)}</strong> <span class="pill">${percent(ai.confidence)} original confidence</span>
      ${Number.isFinite(ai.calibrated_confidence) ? `<span class="pill">${percent(ai.calibrated_confidence)} calibrated</span>` : ''}
      <p>${escape(ai.model_name)} · eight-class AI suggestion</p>
      ${patch.ai_current===false ? '<p class="quiet">Saved prediction from a different model version. Refresh it in AI-Assisted Labeling.</p>' : ''}
      ${ai.compatible_labels?.length > 1 ? `<p>Original classes to check · ${escape(ai.compatible_labels.join(' or '))}</p>` : ''}
      <p class="quiet">Ranked predictions compete for one label.</p>
      <ol class="studio-score-list">${(ai.top_three || []).map(row => `<li>${escape(row.class_name)} <strong>${percent(row.confidence)}</strong></li>`).join('')}</ol>
      ${ai.agreement == null ? '' : `<p>${ai.agreement ? 'Agrees with the remapped candidate class.' : 'Differs from the remapped candidate class.'}</p>`}</div>`;
  }

  const guidelines = {
    AnnualCrop:'Look for seasonal cultivated plots, tillage or field patterns.', Forest:'Look for continuous tree canopy or the texture of a wooded stand.',
    HerbaceousVegetation:'Look for low vegetation without clear cultivation patterns or evidence of managed grazing.',
    Highway:'Look for a recognizable major road corridor and its transport features.', Industrial:'Look for warehouses, industrial facilities or large developed lots.',
    Pasture:'Look for open land consistent with managed grazing and corroborate land use when possible.', PermanentCrop:'Look for orchard rows or perennial plantation patterns.',
    Residential:'Look for housing blocks or neighborhoods dominated by dwellings.', River:'Look for a recognizable flowing channel and its banks.',
    SeaLake:'Look for open sea, coastal water, or a recognizable standing inland water body.',
  };

  function shortcutLegend(classes) {
    const controls = getLocal('shortcuts', {uncertain:'u', reject:'r', skip:'s'});
    return `<details class="panel studio-card studio-guidelines"><summary>Class guide and keyboard shortcuts</summary><dl class="studio-definition panel-scroll" aria-label="Land-cover class guide" tabindex="0">
      ${classes.map((name,index) => `<div><dt><kbd>${(index + 1) % 10}</kbd> ${escape(name)}</dt><dd>${escape(guidelines[name])}</dd></div>`).join('')}</dl>
      <p>Number keys select a class. Enter saves and advances. Space skips. ← and → navigate. Ctrl+Z undoes a review and Ctrl+Y redoes it.</p>
      <form class="studio-inline" data-shortcuts>${['uncertain','reject','skip'].map(key => `<label>${key}<input name="${key}" value="${escape(controls[key] || '')}" maxlength="1" pattern="[a-zA-Z]" required></label>`).join('')}<button class="button">Save shortcuts</button><p data-message role="status"></p></form></details>`;
  }

  function classChoices(classes, selected) {
    return `<div class="studio-class-choices" role="group" aria-label="Land-cover classes">${classes.map((label,index) =>
      `<button class="button studio-class-choice" type="button" data-original="${escape(label)}" data-single-class aria-pressed="${label===selected}">
        <kbd aria-hidden="true">${(index+1)%10}</kbd> ${escape(label)}
      </button>`).join('')}</div>`;
  }

  function singleClassPicker(classes, selected) {
    return `<div class="studio-class-picker">
      <span>Original ten-class label</span>
      <input type="hidden" name="human_verified_label" value="${escape(selected)}">
      ${classChoices(classes,selected)}
    </div>`;
  }

  function bindSingleClassPicker(form) {
    const input = form.elements.human_verified_label;
    const choices = form.querySelectorAll('[data-single-class]');
    function highlight() {
      for (const choice of choices) {
        choice.setAttribute('aria-pressed',String(choice.dataset.original === input.value));
      }
    }
    input.addEventListener('input',highlight);
    for (const choice of choices) {
      choice.onclick = () => {
        input.value = choice.dataset.original;
        input.dispatchEvent(new Event('input',{bubbles:true}));
      };
    }
    highlight();
  }

  function availabilityPanel(classes) {
    return `<section class="panel studio-card studio-form" data-review-availability>
      <h3>Class availability</h3>
      <div class="studio-class-availability" data-class-availability role="region" aria-label="Availability by class"></div>
      <p class="quiet">Candidate statuses use the primary AI prediction. Verified totals use human labels remapped to eight classes.</p>
      <details><summary>Balance Dataset targets</summary>
        <form class="studio-form" data-balance-targets>
          <div class="studio-inline"><label>Target per class<select name="preset">${asOptions([100,200,300,500,1000,['custom','Custom']],100,'')}</select></label>
            <label data-custom-target hidden>Custom default<input type="number" name="default" min="1" max="100000" value="100"></label></div>
          <div class="studio-filter">${classes.map(label=>`<label>${escape(label)}<input name="${escape(label)}" type="number" min="1" max="100000" placeholder="Use default"></label>`).join('')}</div>
          <div class="studio-actions"><button class="button" type="submit">Save targets</button></div><p data-message role="status"></p>
        </form>
      </details>
      <div data-prediction-job role="status"></div>
    </section>`;
  }

  function reviewWorkspace(scope, overview, state, library = false, wordBatch) {
    const user = window.terraStaff.user();
    const admin = user.role === 'administrator';
    const reviewer = `<p class="quiet">Reviewing as <strong>${escape(user.full_name)}</strong></p>`;
    const pageKey = wordBatch ? `review.word.${wordBatch.id}` : library ? 'library' : 'review';
    const progressKey = `progress.${pageKey}`;
    const legacyDraftKey = `draft.${pageKey}`;
    const draftKey = patchId => `draft.patch.${patchId}`;
    const defaultFilters = {sort:wordBatch ? 'word' : 'newest'};
    const resumed = getLocal(progressKey,{});
    session.filters[pageKey] ||= resumed.filters || defaultFilters;
    const active = view;
    const classes = overview.taxonomy.original_classes;
    const statusFor = patch => patch.review_status;
    const labelsFor = patch => patch.human_verified_label;
    const title = wordBatch ? `Word ${wordBatch.batch_number} · ${wordBatch.filename}` : library ? 'Dataset Library' : 'Interactive Review Studio';
    const description = wordBatch ? `${wordBatch.reviewer} · ${dateText(wordBatch.created)} · ${number(wordBatch.patch_count)} imported patches`
      : library ? (admin ? 'Import reviewed archives and inspect original images, source metadata and coverage.' :
        'Browse authorized patches and submit your verified contributions for approval.') : 'Choose the dominant or defining land-cover class. Mark ambiguous patches Uncertain or Further Review.';
    scope.innerHTML = `${headline(title,description)}
      ${wordBatch ? `<div class="studio-actions"><a class="button" href="${wordReviewURL()}">Back to Word batches</a></div>`
        : library ? '' : `<div class="studio-actions"><a class="button" href="${wordReviewURL()}">Word Reviews</a></div>`}
      ${library && admin ? `<form class="panel studio-card studio-form" data-import><div class="studio-inline"><label>Collection name<input name="name" maxlength="100" placeholder="Imported Philippine patches" required></label><label>Image ZIP<input name="archive" type="file" accept=".zip" required></label><label>CSV or Excel manifest<input name="manifest" type="file" accept=".csv,.xlsx"></label><button type="submit" class="button">Preview dataset import</button></div><p data-message role="status"></p><div data-import-preview></div></form>` : library ? '<div data-research-contributions></div>' : shortcutLegend(classes)}
      ${filtersForm(overview,pageKey,wordBatch,library)}
      ${library || wordBatch ? '' : availabilityPanel(overview.taxonomy.classes)}
      <div class="studio-toolbar" data-toolbar></div>
      <div data-review-layout>
        ${library ? '' : `<aside class="panel studio-card studio-patch-browser" data-patch-browser aria-labelledby="studio-jump-title" hidden>
          <h3 id="studio-jump-title">Jump to patch</h3>
          <div class="studio-actions" role="group" aria-label="Review status">
            <button class="button" type="button" data-patch-status="">All statuses</button>
            <button class="button" type="button" data-patch-status="Accepted">Verified</button>
            <button class="button" type="button" data-patch-status="Pending">Pending</button>
          </div>
          <form class="studio-form" data-jump-search><label>Find by patch ID<input name="patch_search" type="search" placeholder="Full or partial ID"></label>
            <div class="studio-actions"><button class="button" type="submit">Find</button><button class="button" type="button" data-clear-patch-search hidden>Clear</button></div>
          </form>
          ${wordBatch ? '' : `<form class="studio-form studio-pending-confirm" data-pending-confirm hidden>
            <h4>Confirm pending patches</h4>
            ${reviewer}
            <label>Class for checked patches<select name="human_verified_label" required>${asOptions(classes,'','Choose class')}</select></label>
            <div class="studio-actions"><button class="button button-primary" type="submit" data-confirm-checked disabled>Confirm selected</button>
              <button class="button" type="button" data-select-all-pending disabled>Select all on this page</button>
              <button class="button" type="button" data-clear-checked disabled>Clear</button></div>
            <p data-message role="status"></p>
          </form>`}
          <div class="studio-patch-list" data-patch-list></div>
          <small class="quiet" data-patch-count role="status"></small>
        </aside>`}
        <div data-results role="region" aria-label="Dataset patches"></div>
      </div><p data-review-message role="status"></p>`;
    if (!admin) {
      scope.querySelector('[data-balance-targets]')?.closest('details')?.remove();
      scope.querySelector('[data-export-queue]')?.remove();
    }
    const filterForm = scope.querySelector('[data-filter]');
    const toolbar = scope.querySelector('[data-toolbar]');
    const results = scope.querySelector('[data-results]');
    const message = scope.querySelector('[data-review-message]');
    const patchBrowser = scope.querySelector('[data-patch-browser]');
    const patchList = patchBrowser?.querySelector('[data-patch-list]');
    const jumpSearch = patchBrowser?.querySelector('[data-jump-search]');
    const pendingForm = patchBrowser?.querySelector('[data-pending-confirm]');
    const aiInput = filterForm.elements.ai_classes;
    const targetForm = scope.querySelector('[data-balance-targets]');
    const availability = scope.querySelector('[data-class-availability]');
    const predictionJob = scope.querySelector('[data-prediction-job]');
    const queueSummary = scope.querySelector('[data-queue-summary]');
    let cache = [], total = 0, requestNumber = 0, focusMap = null, working = false, loadingQueue = false;
    const reviewVersions = new Map();
    let queueRequest;
    let availabilityRequest = 0, stopPrediction, predictionActive = false, targetsLoaded = false;
    let mode = resumed.mode || (wordBatch ? 'focus' : 'grid');
    let page = resumed.page || 1, pageSize = resumed.size || 24;
    let focus = resumed.focus;
    let auto = getLocal(`auto.${pageKey}`,true);
    let editForm = null;
    let browsedPage = '';
    const selected = new Set(resumed.selected || []);
    const saveProgress = () => setLocal(progressKey,{focus,page,size:pageSize,mode,filters:session.filters[pageKey],selected:[...selected]});
    const hasFilters = () => Object.entries(session.filters[pageKey]).some(([key,value]) => !['sort','seed','ai_match','queue_mode'].includes(key) && value);
    const pendingQueue = () => {
      const {status,queue_mode: queueMode} = session.filters[pageKey];
      return Boolean(pendingForm) && (status==='Pending' || (!status && queueMode==='balance'));
    };

    function syncReviewSelection() {
      const count = selected.size;
      for (const checkbox of scope.querySelectorAll('[data-select],[data-pending-select]')) {
        checkbox.checked = selected.has(checkbox.dataset.select || checkbox.dataset.pendingSelect);
      }
      const bulkCount = results.querySelector('[data-bulk] h3');
      if (bulkCount) bulkCount.textContent = `${number(count)} selected`;
      if (pendingForm && !pendingForm.hidden) {
        const submit = pendingForm.querySelector('[data-confirm-checked]');
        submit.textContent = count ? `Confirm ${number(count)}${count===1 ? ' patch' : ' patches'}` : 'Confirm selected';
        submit.disabled = working || !count;
        pendingForm.querySelector('[data-select-all-pending]').disabled = working || !patchList.querySelector('[data-pending-select]:not(:checked)');
        pendingForm.querySelector('[data-clear-checked]').disabled = working || !count;
      }
      saveProgress();
    }

    function syncChoices() {
      if (!aiInput) return;
      const classes = aiInput.value.split(',').filter(Boolean);
      for (const button of filterForm.querySelectorAll('[data-ai-choice]')) {
        button.setAttribute('aria-pressed',String(button.dataset.aiChoice ? classes.includes(button.dataset.aiChoice) : !classes.length));
      }
      const range = filterForm.querySelector('[data-ai-range]');
      range.hidden = filterForm.elements.ai_band.value!=='custom';
      filterForm.elements.ai_min.disabled = range.hidden;
      filterForm.elements.ai_max.disabled = range.hidden;
    }

    function activeSummary(response) {
      if (!queueSummary) return;
      const filters = session.filters[pageKey];
      const matches = filters.ai_classes || filters.ai_class;
      const confidenceRange = filters.ai_band==='custom' || (!filters.ai_band && (filters.ai_min != null || filters.ai_max != null))
        ? `${Math.round((filters.ai_min ?? 0)*10000)/100}%–${Math.round((filters.ai_max ?? 1)*10000)/100}% confidence`
        : confidenceChoices.find(([key])=>key && key===filters.ai_band)?.[1];
      const parts = [matches ? matches.split(',').join(', ') : 'All AI classes',
        matches ? (filters.ai_match==='top3' ? 'Top 3' : 'Primary prediction') : '',
        reviewStatus(filters.status) || (filters.queue_mode==='balance' ? 'Pending' : 'All statuses'),
        confidenceRange,
        filters.geo_group && `Group ${filters.geo_group}`,
        filters.region && `Region ${filters.region}`,
        filters.search && `Patch ID ${filters.search}`,
        filters.candidate && `Candidate ${filters.candidate}`,
        filters.label && `Human class ${filters.label}`,
        filters.reviewer && `Reviewed by ${filters.reviewer}`,
        filters.collection && (collectionValues(overview).find(([id])=>id===filters.collection)?.[1] || 'Selected collection'),
        filters.split && `Split ${filters.split}`,
        filters.from_date && `From ${filters.from_date}`,
        filters.to_date && `Through ${filters.to_date}`,
        filters.disagreement && 'AI disagreement only',
        filters.needs_review && 'Flagged conflicts only',
        `${number(response.count)} matching`, `${number(response.pending)} pending`,
        `${number(response.groups)} geographic groups`];
      if (filters.queue_mode && filters.queue_mode!=='manual') parts.push(reviewModes.find(([key])=>key===filters.queue_mode)?.[1]);
      print(queueSummary,parts.filter(Boolean).join(' · '));
      const exportLink = filterForm.querySelector('[data-export-queue]');
      if (exportLink) exportLink.onclick = () => {
        session.wordQueue = {filters:{...filters,...(wordBatch ? {word_batch:wordBatch.id} : {})},summary:queueSummary.textContent};
        setLocal('wordQueue',session.wordQueue);
      };
    }

    async function updateAvailability(refresh=false) {
      const groupList = filterForm.querySelector('#studio-geo-groups');
      if (!groupList) return;
      const sequence = ++availabilityRequest;
      try {
        const data = await read(`/review-availability${refresh ? '?refresh=true' : ''}`, {cacheMs: refresh ? 0 : 8000});
        if (view!==active || sequence!==availabilityRequest) return;
        groupList.innerHTML = data.groups.map(group=>`<option value="${escape(group)}"></option>`).join('');
        if (!availability) return;
        availability.innerHTML = data.classes.map(item=>`<button type="button" class="button studio-availability-card"
            data-availability-class="${escape(item.label)}">
          <strong>${escape(item.label)}</strong>
          <span>${number(item.candidates)} candidates · ${number(item.pending)} pending</span>
          <span>${number(item.uncertain)} uncertain · ${number(item.rejected)} rejected</span>
          <span>${number(item.groups)} candidate groups · ${number(item.verified_groups)} verified groups</span>
          <progress max="${item.target}" value="${Math.min(item.target,item.verified)}" aria-label="Verified progress"></progress>
          <span>${number(item.verified)} / ${number(item.target)} verified · ${number(item.remaining)} needed</span>
        </button>`).join('');
        for (const button of availability.querySelectorAll('[data-availability-class]')) button.onclick = () => {
          if (working) return;
          aiInput.value = button.dataset.availabilityClass;
          filterForm.elements.ai_match.value = 'top1';
          filterForm.requestSubmit();
        };
        if (targetForm && !targetsLoaded) {
          const {default:target,overrides} = data.targets;
          targetForm.elements.preset.value = [100,200,300,500,1000].includes(target) ? String(target) : 'custom';
          targetForm.elements.default.value = target;
          targetForm.elements.preset.onchange();
          for (const label of overview.taxonomy.classes) targetForm.elements[label].value = overrides[label] ?? '';
          targetsLoaded = true;
        }
        if (!predictionActive) {
          predictionJob.replaceChildren();
          if (data.missing || data.stale) {
            const notice = document.createElement('p');
            notice.textContent = `${number(data.missing)} missing predictions · ${number(data.stale)} from a different model version.`;
            predictionJob.append(notice);
            const button = document.createElement('button');
            button.type = 'button';
            button.className = 'button';
            button.textContent = 'Update missing or outdated predictions';
            button.disabled = !data.model_version;
            button.onclick = async () => {
              button.disabled = true;
              try {
                const result = await send('/suggestions',{});
                followPrediction(result.id);
              } catch(error) { print(predictionJob,error.message,true); }
            };
            predictionJob.append(button);
          }
        }
      } catch(error) {
        if (view===active && availability) print(availability,error.message,true);
      }
    }

    function followPrediction(id) {
      if (!predictionJob) return;
      stopPrediction?.();
      predictionActive = true;
      stopPrediction = subscribeJob(active,id,job => {
        if (job.status!=='running') {
          predictionActive = false;
          print(predictionJob,`Prediction job ${jobText(job.status)}.`);
          updateAvailability(true);
          load({anchor:focus});
          return;
        }
        print(predictionJob,`Saving AI suggestions · ${number(job.counts.accepted)} of ${number(job.total)} complete.`);
        const cancel = document.createElement('button');
        cancel.className = 'button';
        cancel.type = 'button';
        cancel.textContent = 'Cancel prediction job';
        cancel.onclick = async () => {
          cancel.disabled = true;
          try { await send(`/jobs/${id}/cancel`,{}); }
          catch(error) { print(predictionJob,error.message,true); }
        };
        predictionJob.append(' ',cancel);
      },error=>print(predictionJob,error.message,true));
    }

    if (aiInput) {
      for (const button of filterForm.querySelectorAll('[data-ai-choice]')) button.onclick = () => {
        if (working) return;
        const chosen = new Set(aiInput.value.split(',').filter(Boolean));
        const name = button.dataset.aiChoice;
        if (!name) chosen.clear();
        else if (chosen.has(name)) chosen.delete(name);
        else chosen.add(name);
        aiInput.value = [...chosen].join(',');
        syncChoices();
        filterForm.requestSubmit();
      };
      filterForm.elements.ai_band.onchange = syncChoices;
      filterForm.elements.queue_mode.onchange = () => {
        if (filterForm.elements.queue_mode.value==='balance') filterForm.elements.status.value = 'Pending';
        filterForm.requestSubmit();
      };
      syncChoices();
    }
    if (targetForm) {
      targetForm.elements.preset.onchange = () => {
        targetForm.querySelector('[data-custom-target]').hidden = targetForm.elements.preset.value!=='custom';
      };
      targetForm.onsubmit = event => {
        event.preventDefault();
        action(targetForm,async () => {
          const data = new FormData(targetForm);
          const overrides = Object.fromEntries(overview.taxonomy.classes.filter(label=>data.get(label)).map(label=>[label,Number(data.get(label))]));
          const target = Number(data.get('preset')==='custom' ? data.get('default') : data.get('preset'));
          await send('/review-targets',{default:target,overrides},'PUT');
          print(targetForm.querySelector('[data-message]'),'Review targets saved.');
          await updateAvailability(true);
          if (session.filters[pageKey].queue_mode==='balance') await load({anchor:focus});
        });
      };
    }
    const activeJob = overview.jobs?.find(job => job.kind === 'suggestions' && job.status === 'running');
    if (activeJob) followPrediction(activeJob.id);
    updateAvailability();

    function clearFilters() {
      session.filters[pageKey] = {...defaultFilters};
      for (const control of filterForm.elements) {
        if (control.type === 'checkbox') control.checked = false;
        else if (control.name) control.value = defaultFilters[control.name] || '';
      }
      if (jumpSearch) jumpSearch.elements.patch_search.value = '';
      if (aiInput) {
        filterForm.elements.ai_match.value = 'top1';
        filterForm.elements.queue_mode.value = 'manual';
        syncChoices();
      }
      selected.clear();
      page = 1;
      focus = null;
    }
    filterForm.querySelector('[data-clear-filters]').onclick = () => {
      if (working) return;
      clearFilters();
      load();
    };

    function browseBy(field, value) {
      if (working) return;
      filterForm.elements[field].value = value;
      filterForm.requestSubmit();
    }

    if (patchBrowser) {
      for (const button of patchBrowser.querySelectorAll('[data-patch-status]')) {
        button.onclick = () => browseBy('status',button.dataset.patchStatus);
      }
      jumpSearch.onsubmit = event => {
        event.preventDefault();
        browseBy('search',jumpSearch.elements.patch_search.value.trim());
      };
      jumpSearch.querySelector('[data-clear-patch-search]').onclick = () => {
        jumpSearch.elements.patch_search.value = '';
        browseBy('search','');
      };
      patchList.onclick = event => {
        const button = event.target.closest('button[data-jump-patch]');
        if (!button || working || loadingQueue || (mode==='focus' && button.dataset.jumpPatch === focus)) return;
        focus = button.dataset.jumpPatch;
        mode = 'focus';
        render();
        results.querySelector('[data-focus-patch]')?.focus({preventScroll:true});
      };
      patchList.onchange = event => {
        const id = event.target.dataset.pendingSelect;
        if (!id) return;
        if (!working && !loadingQueue) {
          if (event.target.checked) selected.add(id);
          else selected.delete(id);
          print(pendingForm.querySelector('[data-message]'),'');
        }
        syncReviewSelection();
      };
    }
    if (pendingForm) {
      pendingForm.querySelector('[data-select-all-pending]').onclick = () => {
        if (working || loadingQueue) return;
        for (const checkbox of patchList.querySelectorAll('[data-pending-select]')) selected.add(checkbox.dataset.pendingSelect);
        print(pendingForm.querySelector('[data-message]'),'');
        syncReviewSelection();
      };
      pendingForm.querySelector('[data-clear-checked]').onclick = () => {
        selected.clear();
        print(pendingForm.querySelector('[data-message]'),'');
        syncReviewSelection();
      };
      pendingForm.onsubmit = event => {
        event.preventDefault();
        if (pendingQueue() && !pendingForm.hidden) save(pendingForm,[...selected],'Accepted',{bulk:true,pendingOnly:true});
      };
    }

    function renderPatchBrowser() {
      if (!patchBrowser) return;
      const checking = pendingQueue() && ['focus','grid'].includes(mode);
      const showing = mode === 'focus' || checking;
      patchBrowser.hidden = !showing;
      scope.querySelector('[data-review-layout]').classList.toggle('studio-review-layout--focus',showing);
      if (pendingForm) pendingForm.hidden = !checking;
      if (!showing) return;
      const filters = session.filters[pageKey] || {};
      for (const button of patchBrowser.querySelectorAll('[data-patch-status]')) {
        button.setAttribute('aria-pressed',String(button.dataset.patchStatus === (checking ? 'Pending' : filters.status || '')));
      }
      const search = jumpSearch.elements.patch_search;
      if (document.activeElement !== search) search.value = filters.search || '';
      jumpSearch.querySelector('[data-clear-patch-search]').hidden = !filters.search;
      const pageKeyForList = JSON.stringify([page,pageSize,filters]);
      const scroll = browsedPage === pageKeyForList ? patchList.scrollTop : 0;
      browsedPage = pageKeyForList;
      if (checking) {
        const visibleIDs = new Set(cache.filter(patch=>statusFor(patch)==='Pending').map(patch=>patch.patch_id));
        for (const id of selected) if (!visibleIDs.has(id)) selected.delete(id);
      }
      patchList.classList.toggle('studio-patch-checklist',checking);
      patchList.innerHTML = cache.length ? cache.map(patch => {
        const id = escape(patch.patch_id);
        const jump = `<button class="button studio-patch-jump" type="button" data-jump-patch="${id}"${mode==='focus' && patch.patch_id===focus ? ' aria-current="true"' : ''}>
          ${img(patch,'aria-hidden="true"')}<span><code>${id}</code><small>${escape(reviewStatus(statusFor(patch)))} · ${escape(labelsFor(patch) || patch.candidate_label || 'Unlabeled')}</small></span>
        </button>`;
        return checking && statusFor(patch)==='Pending'
          ? `<div class="studio-patch-check-row"><input type="checkbox" data-pending-select="${id}" aria-label="Select pending patch ${id}" ${selected.has(patch.patch_id) ? 'checked' : ''}>${jump}</div>`
          : jump;
      }).join('') : '<p class="quiet">No patches match these filters.</p>';
      patchList.scrollTop = scroll;
      patchBrowser.querySelector('[data-patch-count]').textContent = `${number(total)} matching ${total === 1 ? 'patch' : 'patches'}`;
      if (checking) syncReviewSelection();
    }

    function navControls() {
      toolbar.innerHTML = `<div class="studio-actions"><button class="button" data-view="grid" aria-pressed="${mode === 'grid'}">Grid</button>
        <button class="button" data-view="focus" aria-pressed="${mode === 'focus'}">Focus</button>
        ${library ? '<button class="button" data-view="coverage">Coverage map</button>' : '<button class="button" data-view="comparison">Split comparison</button>'}
        ${pendingForm ? `<button class="button" type="button" data-open-pending aria-pressed="${pendingQueue()}">Pending</button>` : ''}</div>
        <div class="studio-actions"><label>Images per page <select data-page-size>${asOptions([12,24,48,96],pageSize,'')}</select></label>
        <button class="button" data-page="previous" ${page <= 1 ? 'disabled' : ''}>Previous</button><span>${number(page)} of ${number(Math.max(1,Math.ceil(total/pageSize)))}</span><button class="button" data-page="next" ${page * pageSize >= total ? 'disabled' : ''}>Next</button></div>
        ${library ? '' : `<label class="studio-check"><input type="checkbox" data-auto ${auto ? 'checked' : ''}> Auto-advance after saving</label><div class="studio-actions"><button class="button" data-undo="undo">Undo</button><button class="button" data-undo="redo">Redo</button></div>`}`;
      toolbar.querySelector('[data-page-size]').onchange = event => { pageSize = Number(event.target.value); page = 1; load(); };
      toolbar.querySelector('[data-auto]')?.addEventListener('change', event => { auto = event.target.checked; setLocal(`auto.${pageKey}`,auto); });
      toolbar.querySelector('[data-open-pending]')?.addEventListener('click',() => {
        if (working) return;
        if (mode==='comparison') mode = 'focus';
        browseBy('status','Pending');
      });
      for (const button of toolbar.querySelectorAll('[data-view]')) button.onclick = () => { mode = button.dataset.view; render(); };
      for (const button of toolbar.querySelectorAll('[data-page]')) button.onclick = () => { page += button.dataset.page === 'next' ? 1 : -1; focus = null; load(); };
      for (const button of toolbar.querySelectorAll('[data-undo]')) button.onclick = () => undo(button.dataset.undo);
    }

    function queueURL({at=page,anchor}={}) {
      const params = new URLSearchParams({...session.filters[pageKey],page:String(at),size:String(pageSize)});
      if (wordBatch) params.set('word_batch',wordBatch.id);
      if (anchor) params.set('anchor',anchor);
      return `/patches?${params}`;
    }

    async function load({anchor,edge}={}) {
      const token = ++requestNumber;
      queueRequest?.abort();
      queueRequest = new AbortController();
      const signal = AbortSignal.any([active.abort.signal, queueRequest.signal]);
      loadingQueue = true;
      results.setAttribute('aria-busy','true');
      try {
        const response = await read(queueURL({anchor}), {cacheMs:8000, signal});
        if (view !== active || token !== requestNumber) return;
        page = response.page || page;
        if (page > 1 && !response.rows.length) {
          page = Math.max(1,Math.ceil(response.count/pageSize));
          return load();
        }
        total = response.count; cache = response.rows;
        cache.forEach(patch => reviewVersions.set(patch.patch_id, patch.review_timestamp ?? null));
        const next = anchor || focus;
        focus = cache.some(row => row.patch_id === next) ? next : (edge==='last' ? cache.at(-1) : cache[0])?.patch_id;
        activeSummary(response);
        render();
        restoreScroll(active);
      } catch (error) { if (view === active && token===requestNumber) print(queueSummary || message,error.message,true); }
      finally {
        if (token===requestNumber) {
          loadingQueue = false;
          results.setAttribute('aria-busy','false');
        }
      }
    }

    function bulkForm() {
      return `<form class="panel studio-card studio-form" data-bulk><div class="studio-inline"><h3>${number(selected.size)} selected</h3><button type="button" class="button" data-select-visible>Select all visible</button><button class="button" type="button" data-clear-selection>Clear selection</button></div>
        <div class="studio-inline">${reviewer}<label>Human confidence (%)<input name="human_confidence" type="number" min="0" max="100"></label></div>
        ${singleClassPicker(classes)}
        <label>Optional notes for selected patches<input name="review_notes" maxlength="4000"></label>
        <div class="studio-actions"><button class="button" name="submit" value="Accepted">Classify selected</button><button class="button" name="submit" value="ai">Accept unambiguous AI suggestions</button><button class="button" name="submit" value="Uncertain">Mark uncertain</button><button class="button" name="submit" value="Rejected">Reject</button><button class="button" name="submit" value="edit">Save reviewer, confidence or notes</button></div><p data-message role="status"></p></form>`;
    }

    function render() {
      if (view !== active) return;
      if (focusMap) { focusMap.remove(); active.maps = active.maps.filter(item => item !== focusMap); focusMap = null; }
      navControls(); renderPatchBrowser(); editForm = null;
      saveProgress();
      if (!cache.length) {
        const reason = hasFilters() ? 'No patches match these filters.' :
          wordBatch ? 'This batch has no saved Word reviews.' : 'Collect or import patches to start reviewing.';
        results.innerHTML = `<div class="panel studio-card studio-empty">${escape(reason)}</div>`;
        return;
      }
      if (mode === 'grid') {
        results.innerHTML = `${library ? '' : bulkForm()}<p class="quiet">${number(total)} matching patches</p><div class="studio-patch-grid">${cache.map((patch,index) => `<article class="panel studio-patch-card">
          <button type="button" class="studio-patch-image" data-open="${escape(patch.patch_id)}">${img(patch)}</button><div class="studio-patch-copy"><span class="quiet">${number((page - 1)*pageSize + index + 1)}</span> <span class="pill">${escape(reviewStatus(statusFor(patch)))}</span>${patch.offline_assigned ? '<small class="quiet">Assigned for offline review</small>' : ''}
          <code>${escape(patch.patch_id)}</code><span>Candidate · ${escape(patch.candidate_label || '—')}</span><span>AI · ${escape(patch.ai?.label || '—')}${patch.ai ? ` · ${percent(patch.ai.confidence)}` : ''}</span>
          <span>Human · ${escape(labelsFor(patch) || '—')}</span><small class="quiet">${escape(patch.metadata?.seed_area || (patch.latitude != null ? `${patch.latitude.toFixed(4)}, ${patch.longitude.toFixed(4)}` : 'Location unavailable'))}</small>
          ${library ? '' : `<label class="studio-check"><input type="checkbox" data-select="${escape(patch.patch_id)}" ${selected.has(patch.patch_id) ? 'checked' : ''}> Select patch</label><button class="button" data-open="${escape(patch.patch_id)}">Quick review</button>`}</div></article>`).join('')}</div>`;
        for (const button of results.querySelectorAll('[data-open]')) button.onclick = () => { focus = button.dataset.open; mode = 'focus'; render(); };
        for (const checkbox of results.querySelectorAll('[data-select]')) checkbox.onchange = () => {
          if (!working && !loadingQueue) {
            if (checkbox.checked) selected.add(checkbox.dataset.select);
            else selected.delete(checkbox.dataset.select);
          }
          syncReviewSelection();
        };
        const form = results.querySelector('[data-bulk]');
        if (form) {
          bindSingleClassPicker(form);
          form.querySelector('[data-select-visible]').onclick = () => { cache.forEach(patch => selected.add(patch.patch_id)); render(); };
          form.querySelector('[data-clear-selection]').onclick = () => { selected.clear(); render(); };
          form.onsubmit = event => { event.preventDefault(); save(form,[...selected],event.submitter?.value || 'Accepted',{bulk:true}); };
        }
      } else if (mode === 'comparison') {
        const options = asOptions(cache.map(patch => [patch.patch_id,`${patch.patch_id} · ${patch.human_verified_label || patch.candidate_label || 'Unassigned'}`]),null,'');
        results.innerHTML = `<div class="studio-columns">${[0,1].map(index => `<article class="panel studio-card studio-form"><label>Compare patch ${index + 1}<select data-compare="${index}">${options}</select></label><div data-comparison></div></article>`).join('')}</div>`;
        for (const selector of results.querySelectorAll('[data-compare]')) {
          selector.selectedIndex = Math.min(Number(selector.dataset.compare),cache.length - 1);
          const card = selector.closest('article').querySelector('[data-comparison]');
          const update = () => { const patch = cache.find(row => row.patch_id === selector.value); if (patch) card.innerHTML = `<div class="studio-large-preview">${img(patch)}</div><p><code>${escape(patch.patch_id)}</code></p>${aiDetails(patch)}<p>Human label · ${escape(patch.human_verified_label || 'Pending')}</p><button class="button" data-choose-focus>Review this patch</button>`; card.querySelector('[data-choose-focus]')?.addEventListener('click',()=>{ focus=patch.patch_id; mode='focus'; render(); }); };
          selector.onchange = update; update();
        }
      } else if (mode === 'coverage') {
        results.innerHTML = `<div class="panel studio-card"><div class="studio-map" data-library-map aria-label="Dataset coverage for the current filters"></div><p data-coverage-status class="quiet" role="status">Loading coverage…</p></div>`;
        focusMap = searchableMap(results.querySelector('[data-library-map]'),state);
        if (focusMap) {
          const map = focusMap;
          const status = results.querySelector('[data-coverage-status]');
          let sequence = 0;
          let markers = null;
          const display = async () => {
            const token = ++sequence;
            const extent = map.getBounds();
            const params = new URLSearchParams({...session.filters[pageKey],west:Math.max(-180,extent.getWest()),east:Math.min(180,extent.getEast()),
              south:Math.max(-90,extent.getSouth()),north:Math.min(90,extent.getNorth()),zoom:Math.round(map.getZoom())});
            try {
              const response = await read(`/coverage?${params}`);
              if (focusMap !== map || view !== active || token !== sequence) return;
              markers?.remove(); showGrid(map,response.grid);
              markers = window.L.layerGroup(response.points.map(point => window.L.circleMarker([point.latitude,point.longitude], {
                renderer:map.studioRenderer, radius:Math.min(17,4+Math.log2(point.count)),color:'#70f5b2',fillColor:'#498e75',fillOpacity:.7,
              }).bindTooltip(`${number(point.count)} patches`))).addTo(map);
              print(status,`${number(response.total)} matching patches in view.${response.points.length ? ' Zoom in to inspect footprints.' : ''}`);
            } catch (error) { if (view === active && focusMap === map) print(status,error.message,true); }
          };
          map.on('moveend',display); display();
        }
      } else {
        const patch = cache.find(row => row.patch_id === focus) || cache[0];
        const hasLocation = Number.isFinite(patch.latitude) && Number.isFinite(patch.longitude);
        const referenceSource = state.esriKey ? 'Satellite reference' : 'Map reference';
        const referenceNote = String(patch.metadata?.footprint_source || '').startsWith('nominal')
          ? 'The outline is estimated from the recorded patch center.'
          : patch.footprint ? 'The outline shows the saved patch footprint.' : 'The map is centered on the recorded patch location.';
        focus = patch.patch_id;
        results.innerHTML = `<div class="studio-columns studio-focus"><article class="panel studio-card" data-focus-patch tabindex="-1" aria-label="Current patch"><div class="studio-actions"><button class="button" data-move="-1">Previous</button><button class="button" data-move="1">Next</button><span class="pill">${escape(reviewStatus(statusFor(patch)))}</span></div>
          <div class="studio-reference-heading"><h3>Saved patch</h3><span class="quiet">64 × 64 pixels</span></div>
          <label>Image zoom (scroll to pan) <input type="range" min="1" max="12" value="4" data-image-zoom></label>
          <div class="studio-large-preview studio-focus-preview studio-zoom-preview" tabindex="0">${img(patch)}</div><code>${escape(patch.patch_id)}</code>
          <p>Candidate · ${escape(patch.candidate_label || 'Unassigned')} · Human · ${escape(labelsFor(patch) || '—')}</p>
          <p>Training label · ${escape(patch.remapped_landcover_label || '—')}</p>
          ${hasLocation ? `<section class="studio-reference">
            <div class="studio-reference-heading"><h3>${referenceSource}</h3><button class="button" type="button" data-compare-imagery>Compare imagery</button></div>
            <p class="quiet">${referenceNote} ${patch.latitude.toFixed(6)}, ${patch.longitude.toFixed(6)}${patch.review_group ? ` · ${escape(patch.review_group)}` : ''}</p>
            <div><div class="studio-map studio-context" data-context-map role="region" aria-label="Patch reference map"></div></div>
          </section>
          <dialog class="panel studio-reference-dialog" data-reference-dialog aria-labelledby="studio-reference-title">
            <div class="studio-reference-heading"><h2 id="studio-reference-title">Compare imagery</h2>
              <form method="dialog"><button type="submit" class="button" autofocus>Close</button></form>
            </div>
            <div class="studio-reference-comparison">
              <div><h3>Saved patch</h3><div class="studio-large-preview studio-focus-preview">${img(patch)}</div>
                <p class="quiet">64 × 64 pixels${patch.metadata?.acquisition_date ? ` · ${escape(dateText(patch.metadata.acquisition_date))}` : ''}</p><code>${escape(patch.patch_id)}</code>
              </div>
              <div><div class="studio-reference-heading"><h3>${referenceSource}</h3><button type="button" class="button" data-fit-patch>Fit patch</button></div>
                <div data-expanded-map></div><p class="quiet">${referenceNote}${state.esriKey ? ' Reference imagery may be from a different date.' : ''}</p>
              </div>
            </div>
          </dialog>` : '<p class="quiet">Geographic coordinates unavailable.</p>'}
          <details><summary>Source metadata</summary><pre>${escape(JSON.stringify(patch.metadata,null,2))}</pre></details><details data-review-history><summary>Review history</summary><div></div></details></article>
          <article class="panel studio-card"><h3>Eight-class AI suggestion</h3>
          ${aiDetails(patch)}
          ${library ? '' : patch.researcher_readonly ? '<p class="quiet">This patch is available for reference. Changes require an administrator.</p>' : `<form class="studio-form" data-focus-form>
            ${reviewer}${patch.review_status === 'Accepted' && patch.reviewer ? `<p class="quiet">Verified by ${escape(patch.reviewer)}</p>` : ''}${singleClassPicker(classes,patch.human_verified_label)}
            ${patch.review_followup ? '<p class="quiet">Flagged for review because earlier annotations disagreed. Check the image before confirming.</p>' : ''}
            <label>Human confidence (%)<input type="number" name="human_confidence" min="0" max="100" step="0.01" value="${patch.human_confidence == null ? '' : Number((patch.human_confidence*100).toFixed(2))}"></label>
            <label>Review notes<textarea name="review_notes" maxlength="4000" rows="3">${escape(patch.review_notes)}</textarea></label>
            <div class="studio-actions"><button class="button button-primary" name="submit" value="Accepted">Confirm class</button><button class="button" name="submit" value="ai"${patch.ai?.compatible_labels.length === 1 ? '' : ' disabled'}>Accept AI suggestion</button>
            <button class="button" name="submit" value="Uncertain">Uncertain</button><button class="button" name="submit" value="Rejected">Reject</button><button class="button" name="submit" value="Needs Further Review">Further review</button><button class="button" name="submit" value="Pending">Reopen</button><button type="button" class="button" data-skip>Skip</button></div><p data-message role="status"></p></form>`}</article></div>`;
        for (const button of results.querySelectorAll('[data-move]')) button.onclick = () => move(Number(button.dataset.move));
        results.querySelector('[data-skip]')?.addEventListener('click',() => move(1));
        const zoom = results.querySelector('[data-image-zoom]');
        if (zoom) zoom.oninput = () => zoom.closest('label').nextElementSibling.style.setProperty('--patch-zoom',zoom.value);
        const history = results.querySelector('[data-review-history]');
        history.addEventListener('toggle', async () => {
          if (!history.open) return;
          try { const id = encodeURIComponent(patch.patch_id); const data = await read(`/patches/${id}/reviews`);
            history.querySelector('div').innerHTML = data.length ? `<ul>${data.map(row => `<li>${escape(row.reviewer)} · ${escape(dateText(row.timestamp))} · ${escape(row.change.after.review_status)}${row.undone ? ' · undone' : ''}</li>`).join('')}</ul>` : '<p>No Studio edits yet.</p>'; }
          catch (error) { print(history.querySelector('div'),error.message,true); }
        });
        if (hasLocation) focusMap = bindPatchReference(results.querySelector('[data-focus-patch]'),state,patch);
        editForm = results.querySelector('[data-focus-form]');
        if (editForm) {
          const form = editForm;
          const base = JSON.stringify([patch.review_status,patch.human_verified_label,patch.review_timestamp,patch.reviewer,patch.review_notes,patch.human_confidence]);
          const key = draftKey(patch.patch_id);
          const saved = getLocal(key,getLocal(legacyDraftKey,{}));
          const restored = saved.patchId === patch.patch_id && saved.base === base;
          if (restored) {
            for (const [name,value] of Object.entries(saved.fields)) {
              if (form.elements[name]) form.elements[name].value = value;
            }
          }
          bindSingleClassPicker(form);
          const status = form.querySelector('[data-message]');
          if (restored) print(status, 'Unsaved draft restored. Confirm to save your review.');
          form.addEventListener('input', () => {
            setLocal(key,{patchId:patch.patch_id,base,fields:Object.fromEntries(new FormData(form))});
          });
          editForm.onsubmit = event => {
            event.preventDefault();
            const status = event.submitter?.value || 'Accepted';
            save(editForm,[focus],status,{advance:auto});
          };
        }
      }
    }

    function move(direction) {
      if (working || loadingQueue || !cache.length) return;
      const current = cache.findIndex(row => row.patch_id === focus);
      const position = current + direction;
      if (position >= 0 && position < cache.length) { focus = cache[position].patch_id; render(); }
      else if (position < 0 && page > 1) { page--; focus = null; load({edge:'last'}); }
      else if (position >= cache.length && page*pageSize < total) { page++; focus = null; load(); }
    }

    async function save(form, ids, status, {bulk = false, advance = auto, pendingOnly = false} = {}) {
      if (working || loadingQueue) return;
      const output = form.querySelector('[data-message]');
      if (!ids.length) { print(output,'Select at least one patch.',true); return; }
      const data = new FormData(form);
      if (bulk && !pendingOnly) {
        const confirmed = await window.confirmTerraScope({
          title:`Update ${number(ids.length)} selected ${ids.length === 1 ? 'patch' : 'patches'}?`,
          message:'Apply the selected review action to these patches.',
          confirmLabel:'Apply Changes', icon:'layers',
        });
        if (!confirmed || view !== active || working || loadingQueue) return;
      }
      const payload = {ids, action:status === 'ai' ? 'accept_ai' : status === 'edit' ? 'edit' : 'review', confirmed:bulk,
        review_status:status, human_verified_label:data.get('human_verified_label') || null};
      if (pendingOnly) payload.pending_only = true;
      else payload.expected_reviews = Object.fromEntries(ids.filter(id => reviewVersions.has(id)).map(id => [id, reviewVersions.get(id)]));
      if (!bulk || data.get('review_notes')) payload.review_notes = data.get('review_notes') || '';
      if (!bulk || data.get('human_confidence')) payload.human_confidence = data.get('human_confidence') ? Number(data.get('human_confidence'))/100 : null;
      working = true;
      if (pendingOnly) {
        syncReviewSelection();
        print(output,'Saving…');
      }
      try {
        const current = cache.findIndex(row => row.patch_id === focus);
        let next = advance && !bulk ? cache[current+1]?.patch_id : null;
        if (!next && advance && !bulk && page * pageSize < total) {
          const nextPage = await read(queueURL({at:page+1}), {signal:null});
          next = nextPage.rows[0]?.patch_id;
        }
        const result = await send('/review',payload);
        ids.forEach(id => setLocal(draftKey(id),null));
        if (ids.includes(getLocal(legacyDraftKey,{})?.patchId)) setLocal(legacyDraftKey,null);
        if (bulk) selected.clear();
        if (view !== active) return;
        await load({anchor:next || focus});
        updateAvailability(true);
        print(pendingOnly ? output : message,`Saved ${number(result.updated)} ${result.updated === 1 ? 'review' : 'reviews'}.`);
      } catch (error) { print(output,error.message,true); }
      finally {
        working = false;
        if (pendingOnly && view === active) syncReviewSelection();
      }
    }

    async function undo(command) {
      try { const result = await send(`/review/${command}`,{}); await load({anchor:focus}); updateAvailability(true); print(message,`${command === 'undo' ? 'Undid' : 'Redid'} ${number(result.updated)} reviews.`); }
      catch (error) { print(message,error.message,true); }
    }

    filterForm.addEventListener('invalid',event => {
      if (event.target.matches('[name="ai_min"],[name="ai_max"]')) {
        print(queueSummary,'Enter AI confidence between 0 and 100 percent, with up to two decimal places.',true);
      }
    },true);
    filterForm.onsubmit = event => {
      event.preventDefault();
      if (working) return;
      const filters = Object.fromEntries([...new FormData(filterForm)].map(([key,value]) => [key,value.trim()]).filter(([,value]) => value));
      for (const key of ['ai_min','ai_max']) if (filters[key]!==undefined) filters[key] = Number(filters[key])/100;
      if (filters.ai_min!==undefined && filters.ai_max!==undefined && filters.ai_min>filters.ai_max) {
        print(queueSummary,'Minimum AI confidence must be at or below the maximum.',true);
        return;
      }
      for (const key of ['disagreement','needs_review']) if (filters[key]) filters[key] = 'true';
      if (filters.sort==='random' && !filters.seed) {
        filters.seed = String(Math.floor(Math.random()*1000000)+1);
        if (filterForm.elements.seed) filterForm.elements.seed.value = filters.seed;
      }
      session.filters[pageKey] = filters;
      syncChoices();
      selected.clear();
      page = 1; focus = null; load();
    };
    const shortcuts = scope.querySelector('[data-shortcuts]');
    if (shortcuts) shortcuts.onsubmit = event => {
      event.preventDefault(); const keys = Object.fromEntries([...new FormData(shortcuts)].map(([key,value])=>[key,value.toLowerCase()]));
      if (new Set(Object.values(keys)).size !== 3) { print(shortcuts.querySelector('[data-message]'),'Choose three different shortcut keys.',true); return; }
      setLocal('shortcuts',keys); print(shortcuts.querySelector('[data-message]'),'Shortcuts saved.');
    };
    const researchPanel = scope.querySelector('[data-research-contributions]');
    if (researchPanel) window.terraResearchDataset.library(researchPanel,classes);
    const importForm = scope.querySelector('[data-import]');
    if (importForm) {
      const previewPane = importForm.querySelector('[data-import-preview]');
      const status = importForm.querySelector('[data-message]');
      let revision = 0;
      importForm.addEventListener('input', () => { revision++; previewPane.replaceChildren(); });
      importForm.onsubmit = event => { event.preventDefault(); action(importForm, async () => {
        const submittedRevision = revision;
        const payload = new FormData(importForm);
        if (!payload.get('manifest').size) payload.delete('manifest');
        payload.set('preview', 'true');
        const {counts, rows} = await (await request('/import', {method:'POST', body:payload})).json();
        if (revision !== submittedRevision || view !== active) return;
        const issues = rows.filter(row => row.status !== 'ready' || row.detail);
        previewPane.innerHTML = `<div class="stack"><p>${number(counts.ready)} ready · ${number(counts.duplicate)} duplicates · ${number(counts.rejected)} rejected · ${number(counts.warnings)} ready with warnings</p>
          ${issues.length ? `<details open><summary>Review ${number(issues.length)} flagged rows</summary><ul>${issues.slice(0,20).map(row => `<li>Row ${row.row} · ${escape(row.patch_id || 'Unknown ID')} · ${escape(row.detail || row.status)}</li>`).join('')}</ul>${issues.length > 20 ? '<p>Download the report to see every row.</p>' : ''}</details>` : ''}
          <div class="studio-actions"><button class="button button-primary" type="button" data-confirm-import ${counts.ready ? '' : 'disabled'}>Import ${number(counts.ready)} ready patches</button><button class="button" type="button" data-import-report>Download full row report</button></div></div>`;
        previewPane.querySelector('[data-import-report]').onclick = () => window.downloadTerraScopeFile(
          JSON.stringify({counts, rows}, null, 2), 'application/json', 'terrascope-import-preview.json');
        previewPane.querySelector('[data-confirm-import]').onclick = async event => {
          const button = event.currentTarget;
          button.disabled = true;
          if (submittedRevision !== revision) return;
          print(status, 'Rechecking and importing the selected files…');
          try {
            payload.set('preview', 'false');
            const received = await (await request('/import', {method:'POST', body:payload})).json();
            const job = await read(`/jobs/${encodeURIComponent(received.id)}`);
            if (view !== active) return;
            session.collection = received.id;
            await load();
            const link = document.createElement('a');
            link.href = `#studio/history?job=${encodeURIComponent(received.id)}`;
            link.textContent = 'Open this import job';
            previewPane.replaceChildren(link);
            print(status, `${number(job.counts.accepted)} imported · ${number(job.counts.duplicate)} duplicate · ${number(job.counts.rejected)} rejected.`);
          } catch (error) { print(status, error.message, true); button.disabled = false; }
        };
      }); };
    }
    if (!library) window.addEventListener('keydown',event => {
      if (event.defaultPrevented || event.isComposing || !cache.length) return;
      if (results.querySelector('[data-reference-dialog][open]') || event.target.closest?.('.leaflet-container')) return;
      const key = event.key.toLowerCase();
      const control = event.target.closest?.('input,textarea,select,button,a[href],summary,[role="button"],[contenteditable=true]');
      const classControl = editForm && control?.form===editForm && control.matches('[data-single-class]');
      const confirmationControl = key === 'enter' && editForm && control?.form === editForm && (
        control.matches('[name="human_verified_label"],[name="human_confidence"],button[value="Accepted"]') || classControl
      );
      if (control && !confirmationControl && !(classControl && key !== ' ')) return;
      if ((event.ctrlKey || event.metaKey) && key === 'z') { event.preventDefault(); undo(event.shiftKey ? 'redo' : 'undo'); return; }
      if ((event.ctrlKey || event.metaKey) && key === 'y') { event.preventDefault(); undo('redo'); return; }
      if (key === 'backspace') { event.preventDefault(); undo('undo'); return; }
      if (key === 'arrowleft' || key === 'arrowright') { event.preventDefault(); move(key === 'arrowleft' ? -1 : 1); return; }
      if (mode !== 'focus' || !editForm || event.ctrlKey || event.metaKey || event.altKey) return;
      const keys = getLocal('shortcuts',{uncertain:'u',reject:'r',skip:'s'});
      if (/^\d$/.test(key)) {
        event.preventDefault();
        if (working || event.repeat) return;
        const label = classes[(Number(key) + 9) % 10];
        editForm.elements.human_verified_label.value = label;
        editForm.elements.human_verified_label.dispatchEvent(new Event('input',{bubbles:true}));
        print(editForm.querySelector('[data-message]'), `${label} selected. Press Enter to save and advance.`);
      } else if (key === 'enter') {
        event.preventDefault();
        if (event.repeat) return;
        if (!editForm.elements.human_verified_label.value) {
          print(editForm.querySelector('[data-message]'), 'Choose an original class before saving.', true);
          return;
        }
        save(editForm,[focus],'Accepted',{advance:true});
      } else if (key === ' ') { event.preventDefault(); if (!event.repeat) move(1); }
      else if (key === keys.uncertain) { event.preventDefault(); save(editForm,[focus],'Uncertain'); }
      else if (key === keys.reject) { event.preventDefault(); save(editForm,[focus],'Rejected'); }
      else if (key === keys.skip) { event.preventDefault(); move(1); }
    },{signal:active.abort.signal});
    load();
  }

  async function wordReviews(scope, overview, state, batchId) {
    const active = view;
    scope.innerHTML = `${headline('Word Reviews')}<div class="studio-actions"><a class="button" href="#studio/review">Back to Interactive Review Studio</a></div>
      <section class="panel studio-card" data-word-batches aria-label="Imported Word batches" role="status">Loading Word batches…</section>`;
    const list = scope.querySelector('[data-word-batches]');
    try {
      const {batches} = await read('/offline/review-batches');
      if (active !== view) return;
      const selected = batches.find(batch=>batch.id===batchId);
      if (selected) { reviewWorkspace(scope,overview,state,false,selected); return; }
      list.innerHTML = `${batchId ? '<p>This batch has no saved reviews.</p>' : ''}
        ${batches.length ? `<div class="table-wrap"><table class="data-table">
          <thead><tr><th>Batch</th><th>Document</th><th>Reviewer</th><th>Imported</th><th>Patches</th></tr></thead>
          <tbody>${batches.map(batch=>`<tr><td><a class="button" href="${wordReviewURL(batch.id)}">Word ${number(batch.batch_number)}</a></td>
          <td>${escape(batch.filename)}</td><td>${escape(batch.reviewer)}</td><td>${escape(dateText(batch.created))}</td><td>${number(batch.patch_count)}</td></tr>`).join('')}</tbody></table></div>`
          : '<p>Import and confirm a Word document to start.</p><a class="button" href="#studio/offline">Import Word reviews</a>'}`;
      restoreScroll(active);
    } catch (error) { if (active===view) print(list,error.message,true); }
  }

  function remapping(scope, overview) {
    const {taxonomy, by_original: original, by_remapped: remapped} = overview;
    scope.innerHTML = `${headline('Class Remapping Manager', 'The mapping comes from the Philippine Kaggle workflow and the deployed model configuration.')}
      <div class="studio-columns"><article class="panel studio-card"><h3>Ten-class review → eight-class training</h3><dl class="studio-definition">${taxonomy.original_classes.map(name => `<div><dt>${escape(name)}</dt><dd>${escape(taxonomy.remap[name])}</dd></div>`).join('')}</dl>
      <p>Accepted reviews write the derived label to <code>remapped_landcover_label</code>. The original candidate and reviewer’s original class have their own fields.</p></article>
      <article class="panel studio-card"><h3>Original reviewed classes</h3>${bars(original,0,'Original verified counts')}<h3>Remapped training classes</h3>${bars(remapped,0,'Remapped verified counts')}
      <div class="studio-actions"><a class="button" href="#studio/split">Create geographic split</a><a class="button button-primary" href="#studio/exports">Open Export Center</a></div></article></div>`;
  }

  function splitManager(scope, overview) {
    const active = view;
    const chosen = getLocal('taxonomy','original');
    scope.innerHTML = `${headline('Geographic Split Manager', 'Assign whole geographic components to train, validation or test.')}
      <div class="studio-columns"><form class="panel studio-card studio-form" data-split><label>Training taxonomy<select name="taxonomy">${taxonomyOptions(chosen)}</select></label>
       <p>Each class needs at least 10 training, 5 validation and 10 test patches. The solver aims for 70/15/15 after meeting these requirements.</p>
       <p>Nearby patches, shared source groups, near duplicates and archived test locations constrain the assignment.</p><button class="button button-primary">Generate strict split</button><p data-message role="status"></p></form>
       <article class="panel studio-card" data-split-result aria-live="polite"></article></div>`;
    const form = scope.querySelector('[data-split]');
    const jobKey = taxonomy => `splitJob.${taxonomy}`;
    const output = scope.querySelector('[data-split-result]');
    function show(result) {
      if (view !== active) return;
      if (!result) { output.innerHTML = '<h3>No current verified split</h3><p class="quiet">Generate a split from the currently accepted patches.</p>'; return; }
      const totals = Object.entries(result.counts_by_class || {});
      output.innerHTML = `<h3>${result.feasible ? 'Strict split saved' : 'Split needs more evidence'}</h3>
        ${result.reason ? `<p>${escape(result.reason)}</p>` : ''}
        <p>${number(result.eligible)} located accepted patches · ${number(result.components)} components · ${number(result.protected_test_components)} pinned to test.</p>
        ${result.missing_coordinates.length ? `<details><summary>${number(result.missing_coordinates.length)} excluded for missing coordinates</summary><p>${escape(result.missing_coordinates.join(', '))}</p></details>` : ''}
        ${result.feasible ? `<p>${['train','validation','test'].map(key => `${key} ${number(result.split_total[key])}`).join(' · ')}</p>` : ''}
        <div class="table-wrap"><table class="data-table"><thead><tr><th scope="col">Class</th><th scope="col">Patches</th><th scope="col">Components</th>${result.feasible ? '<th scope="col">Train</th><th scope="col">Val</th><th scope="col">Test</th>' : '<th scope="col">Example shortfalls</th>'}</tr></thead><tbody>
        ${totals.map(([name,count]) => `<tr><th scope="row">${escape(name)}</th><td>${number(count)}</td><td>${number(result.components_by_class?.[name])}</td>${result.feasible ? ['train','validation','test'].map(key=>`<td>${number(result.split_counts[key][name])}</td>`).join('') : `<td>${escape(Object.entries(result.example_shortfalls?.[name] || {}).filter(([,value])=>value).map(([key,value])=>`${key} ${value}`).join(' · ') || (result.blocked_classes?.includes(name) ? 'More samples or locations' : '—'))}</td>`}</tr>`).join('')}</tbody></table></div>
        ${result.feasible ? '<a class="button" href="#studio/exports">Open Export Center</a>' : ''}`;
    }
    const current = async () => {
      const chosen = form.elements.taxonomy.value;
      try { const body = await read(`/split/${chosen}`); if (chosen === form.elements.taxonomy.value) show(body.result); }
      catch (error) { print(output,error.message,true); }
    };
    const message = form.querySelector('[data-message]');
    let unsubscribe;
    function follow(taxonomy, id, justStarted = false) {
      unsubscribe?.();
      unsubscribe = subscribeJob(active, id, job => {
        if (taxonomy !== form.elements.taxonomy.value) return;
        if (job.status === 'running') { justStarted = true; print(message,job.stage || 'Geographic split queued.'); return; }
        if (job.status === 'completed') {
          if (justStarted && !job.result?.feasible) {
            show(job.result);
            print(message,'See shortages and components.');
          } else {
            current();
            print(message,'Split job finished.');
          }
        } else print(message,job.errors?.[0]?.reason || jobText(job.status),true);
      }, error => print(message,error.message,true));
    }
    async function changeSplit() {
      unsubscribe?.();
      const taxonomy = form.elements.taxonomy.value;
      setLocal('taxonomy',taxonomy);
      await current();
      const id = getLocal(jobKey(taxonomy),null);
      if (id && view === active && taxonomy === form.elements.taxonomy.value) follow(taxonomy,id,false);
    }
    form.elements.taxonomy.onchange = changeSplit;
    form.onsubmit = event => { event.preventDefault(); action(form,async () => {
      const taxonomy = form.elements.taxonomy.value;
      const {id} = await send('/split-jobs',{taxonomy});
      setLocal(jobKey(taxonomy),id);
      if (view === active && taxonomy === form.elements.taxonomy.value) follow(taxonomy,id,true);
    }); };
    changeSplit();
  }

  function exports(scope, overview) {
    const active = view;
    const chosen = getLocal('taxonomy','original');
    scope.innerHTML = `${headline('Export Center', overview.researcher ? 'Download archives and reports for your own collection contributions.' : 'Create independent Kaggle archives for the original ten-class and remapped eight-class datasets.')}
      <form class="panel studio-card studio-form" data-export><div class="studio-filter">
      <label>Export taxonomy<select name="taxonomy">${taxonomyOptions(chosen)}</select></label>
      <label>Training or candidate class<select name="label"></select></label>
      <label>Collection<select name="collection">${asOptions(collectionValues(overview),'','All collections')}</select></label>
      <label>Review status<select name="status">${asOptions(statuses,'','All statuses')}</select></label>
      <label>Reviewer<input name="reviewer" placeholder="All reviewers"></label><label>Region<input name="region" placeholder="All regions"></label>
      <label>Minimum human confidence (%)<input name="min_confidence" type="number" min="0" max="100" placeholder="Any confidence"></label>
      ${overview.researcher ? '' : `<label>Geographic split<select name="split">${asOptions(['train','validation','test'],'','All splits')}</select></label>`}
      <label>From date<input name="from_date" type="date"></label><label>Through date<input name="to_date" type="date"></label>
      </div>${overview.researcher ? '' : '<label class="studio-check"><input type="checkbox" name="strict" checked> Require a current strict geographic split in Kaggle ZIP</label>'}
      <div class="studio-actions"><button class="button button-primary" type="submit" value="zip">${overview.researcher ? 'Verified Contributions ZIP' : 'Kaggle ZIP'}</button><button class="button" type="submit" value="excluded">Excluded images ZIP</button><button class="button" type="submit" value="csv">Full manifest CSV</button><button class="button" type="submit" value="reviewed">Verified labels CSV</button>
      <button class="button" type="submit" value="xlsx">Excel review workbook</button><button class="button" type="submit" value="docx">Word review report</button>
      ${overview.researcher ? '' : '<button class="button" type="submit" value="split">Geographic split CSV</button>'}<button class="button" type="submit" value="quality">Quality report CSV</button></div>
      <p class="quiet">${overview.researcher ? 'ZIP files contain your verified patches and contribution statuses.' : 'Kaggle ZIP contains human-confirmed images. Clear the split requirement for an exploratory archive.'}</p><p data-message role="status"></p></form>
      ${overview.researcher ? '<section class="panel studio-card"><h3>My Export History</h3><div data-export-history aria-live="polite"></div></section>' : ''}`;
    const form = scope.querySelector('[data-export]');
    const message = form.querySelector('[data-message]');
    const history = scope.querySelector('[data-export-history]');
    let exportOffset = 0;
    let historyRequest = 0;
    async function loadHistory() {
      if (!history) return;
      const request = ++historyRequest;
      const offset = exportOffset;
      try {
        const rows = await read(`/jobs?kind=export&limit=21&offset=${offset}`);
        if (view !== active || request !== historyRequest) return;
        history.innerHTML = rows.length ? `<ul class="studio-reasons">${rows.slice(0,20).map(job =>
          `<li><span>${escape(job.name)} · ${escape(dateText(job.started))} · ${escape(jobText(job.status))}</span>
            ${job.artifact && job.status === 'completed' ? `<a class="button" download href="${api('/jobs/' + encodeURIComponent(job.id) + '/artifact')}">Download</a>` : ''}</li>`).join('')}</ul>
          <div class="staff-pagination"><button type="button" class="button" data-export-offset="-20" ${offset ? '' : 'disabled'}>Previous</button>
          <button type="button" class="button" data-export-offset="20" ${rows.length > 20 ? '' : 'disabled'}>Next</button></div>` :
          '<p class="quiet">No personal exports yet.</p>';
        history.querySelectorAll('[data-export-offset]').forEach(button => button.onclick = () => {
          exportOffset = offset + Number(button.dataset.exportOffset);
          loadHistory();
        });
      } catch (error) { if (view === active && request === historyRequest) print(history,error.message,true); }
    }
    let unsubscribe;
    function follow(id, automatic) {
      unsubscribe?.();
      unsubscribe = subscribeJob(active,id,job => {
        if (job.status === 'running') {
          const progress = job.processing_total ? ` · ${number(job.processed)}/${number(job.processing_total)}` : '';
          print(message,(job.stage || 'Export queued.') + progress);
          return;
        }
        loadHistory();
        if (job.artifact && job.status === 'completed') {
          const link = document.createElement('a');
          link.href = api(`/jobs/${id}/artifact`);
          link.download = job.artifact.filename;
          link.textContent = `Download ${job.artifact.filename}`;
          message.replaceChildren(link);
          if (automatic) link.click();
        } else print(message,job.errors?.[0]?.reason || jobText(job.status),true);
      }, error => print(message,error.message,true));
    }
    function syncClasses() {
      const taxonomy = form.elements.taxonomy.value;
      form.elements.label.innerHTML = asOptions(taxonomy==='original' ? overview.taxonomy.original_classes : overview.taxonomy.classes, '', 'All classes');
      setLocal('taxonomy',taxonomy);
    }
    form.elements.taxonomy.onchange = syncClasses;
    form.onsubmit = event => { event.preventDefault(); action(form,async () => {
      const kind = event.submitter?.value || 'zip';
      const data = new FormData(form);
      const filters = Object.fromEntries([...data].filter(([key,value]) => value && !['taxonomy','strict','min_confidence'].includes(key)));
      if (data.get('min_confidence')) filters.min_confidence = Number(data.get('min_confidence')) / 100;
      const strict = kind==='zip' && data.has('strict');
      const {id} = await send('/export-jobs',{format:kind,taxonomy:data.get('taxonomy'),filters,strict});
      setLocal('exportJob.single',id);
      exportOffset = 0;
      loadHistory();
      if (view === active) follow(id,true);
    }); };
    syncClasses();
    loadHistory();
    const existing = getLocal('exportJob.single',null);
    if (existing) follow(existing,false);
  }

  function offlineReview(scope, overview, _state, useQueue = false) {
    const active = view;
    const savedQueue = useQueue ? session.wordQueue || getLocal('wordQueue',null) : null;
    const reviewer = getLocal('offlineReviewer','');
    const statusName = status => ({Accepted:'Verified','Needs Further Review':'Further Review'})[status] || status || 'Pending';
    const wordStatuses = [['Pending','Pending'],['Verified','Verified'],['Uncertain','Uncertain'],['Rejected','Rejected'],
      ['Further Review','Further Review'],['Skipped','Skipped']];
    scope.innerHTML = `${headline('Offline Review','Review satellite patches in Word or WPS Office, then upload the completed cards.')}
      <div class="studio-actions"><a class="button" href="#studio/review">Interactive Human Review</a></div>
      <div class="studio-columns">
        <form class="panel studio-card studio-form" data-offline-export>
          <h3>Export Unreviewed Images</h3>
          ${savedQueue ? `<label class="studio-check"><input type="checkbox" data-use-review-queue checked> Use the current review queue</label>
            <p class="studio-active-queue">${escape(savedQueue.summary)}</p>` : ''}
          <div class="studio-inline">
            <label>Reviewer<input name="reviewer" required maxlength="80" value="${escape(reviewer)}"></label>
            <label>Document filename<input name="filename" maxlength="100" value="TerraScope Word Review" required></label>
            <label>Quantity<select name="quantity">${asOptions([10,25,50,100,200,500,['custom','Custom quantity'],['all','All matching images']],25,'')}</select></label>
            <label data-quantity hidden>Custom quantity<input name="custom_quantity" type="number" value="25" min="1" max="20000"></label>
            <label>Images per page<select name="per_page" aria-describedby="offline-page-size">${asOptions([1,2,4,6,20,30,40,50],4,'')}</select></label>
            <label>Review status<select name="status">${asOptions([['unreviewed','All unreviewed'],['Pending','Pending'],['Uncertain','Uncertain'],['Needs Further Review','Further Review'],['Accepted','Verified for re-review'],['all','Any status']],'unreviewed','')}</select></label>
            <label>Collection batch<select name="collection">${asOptions(collectionValues(overview),'','All batches')}</select></label>
            <label>Collection location<input name="location" maxlength="160" placeholder="Province or site"></label>
            <label>Model reference class<select name="ai_class">${asOptions([...new Set([...overview.taxonomy.original_classes,...overview.taxonomy.classes])],'','Any class')}</select></label>
          </div>
          <p id="offline-page-size" class="quiet" hidden>20–50 images per page use A3 landscape.</p>
          <label>Selected patch IDs<textarea name="ids" rows="2" placeholder="Paste patch IDs separated by commas or new lines"></textarea></label>
          <details><summary>Word and assignment options</summary>
            ${[['coordinates','Include coordinates'],['include_ai','Include model reference'],['include_previous','Include previous annotations'],
              ['guide','Include class reference guide',true],
              ['assign','Assign these patches for offline review'],['include_assigned','Include already assigned patches']].map(([key,label,checked]) =>
                `<label class="studio-check"><input type="checkbox" name="${key}" ${checked ? 'checked' : ''}> ${label}</label>`).join('')}
          </details>
          <button class="button button-primary" type="submit">Export Word review batch</button><p data-message role="status"></p>
        </form>
        <form class="panel studio-card studio-form" data-offline-upload>
          <h3>Import Completed Reviews</h3>
          <label>Reviewer<input name="reviewer" required maxlength="80" value="${escape(reviewer)}"></label>
          <label>Reviewed Word document or ZIP<input name="file" type="file" accept=".docx,.zip" required></label>
          <button class="button button-primary" type="submit">Preview imported reviews</button><p data-message role="status"></p>
        </form>
      </div>
      <section class="panel studio-card studio-form" data-offline-preview hidden aria-label="Import preview"></section>
      <section class="panel studio-card studio-form"><h3>Export and Import History</h3><div data-offline-history role="status"></div></section>`;
    const exporter = scope.querySelector('[data-offline-export]');
    const uploader = scope.querySelector('[data-offline-upload]');
    const history = scope.querySelector('[data-offline-history]');
    const preview = scope.querySelector('[data-offline-preview]');
    const changes = new Map();
    let batch, page = 1, filter = 'all', selectAll = true, previewRequest = 0, stopFollowing;
    const queueChoice = exporter.querySelector('[data-use-review-queue]');
    function syncQueue() {
      for (const key of ['status','collection','location','ai_class']) exporter.elements[key].disabled = Boolean(queueChoice?.checked);
    }
    if (queueChoice) queueChoice.onchange = syncQueue;
    syncQueue();

    exporter.elements.quantity.onchange = () => { exporter.querySelector('[data-quantity]').hidden = exporter.elements.quantity.value!=='custom'; };
    exporter.elements.per_page.onchange = () => {
      exporter.querySelector('#offline-page-size').hidden = Number(exporter.elements.per_page.value)<20;
    };

    function followExport(id) {
      const message = exporter.querySelector('[data-message]');
      stopFollowing?.();
      stopFollowing = subscribeJob(active,id,job => {
        if (job.status==='running') {
          print(message,job.stage || 'Word export queued.');
        } else {
          if (job.artifact) {
            const link = document.createElement('a');
            link.href = api(`/jobs/${id}/artifact`);
            link.textContent = `Download ${job.artifact.filename}`;
            message.replaceChildren(link);
          } else print(message,job.errors?.[0]?.reason || jobText(job.status),true);
          refreshHistory();
        }
      },error=>print(message,error.message,true));
    }

    async function startExport(options) {
      const {id} = await send('/offline/exports',options);
      setLocal('offlineReviewer',options.reviewer);
      followExport(id);
      refreshHistory();
    }
    exporter.onsubmit = event => {
      event.preventDefault();
      action(exporter,async () => {
        const values = new FormData(exporter);
        const options = Object.fromEntries(['reviewer','filename','status','collection','location','ai_class']
          .filter(key=>values.has(key)).map(key=>[key,String(values.get(key)).trim()]));
        if (queueChoice?.checked) options.queue = savedQueue.filters;
        const quantity = values.get('quantity');
        options.quantity = quantity==='all' ? null : Number(quantity==='custom' ? values.get('custom_quantity') : quantity);
        options.per_page = Number(values.get('per_page'));
        options.ids = [...new Set(String(values.get('ids')).split(/[\s,]+/).filter(Boolean))];
        for (const key of ['coordinates','include_ai','include_previous','guide','assign','include_assigned']) options[key] = values.has(key);
        await startExport(options);
      });
    };

    function showBatch(id) {
      batch = id;
      page = 1;
      filter = 'all';
      selectAll = true;
      changes.clear();
      loadPreview();
    }
    uploader.onsubmit = event => {
      event.preventDefault();
      action(uploader,async () => {
        const form = new FormData(uploader);
        const {id} = await (await request('/offline/imports',{method:'POST',body:form})).json();
        setLocal('offlineReviewer',String(form.get('reviewer')).trim());
        print(uploader.querySelector('[data-message]'),'Upload parsed. Review the preview before saving.');
        showBatch(id);
        refreshHistory();
      });
    };

    const countsText = counts => [
      ['imported','Imported'],['valid','Ready'],['pending','Pending'],['conflicting','Conflicts'],['invalid','Invalid'],
      ['skipped','Skipped'],['undone','Undone'],['later_edits','Later edits kept'],
    ].filter(([key])=>counts[key] != null).map(([key,label])=>`${label} ${number(counts[key])}`).join(' · ');
    async function refreshHistory() {
      try {
        const data = await read('/offline/history');
        if (view!==active) return;
        history.innerHTML = `<h4>Word exports</h4>${data.exports.length ? `<ul>${data.exports.map(row=>`<li>
          <strong>${escape(row.filename || 'Word review batch')}</strong> · ${escape(row.reviewer)} · ${escape(dateText(row.started))} · ${escape(jobText(row.status))}
          ${row.patch_count==null ? '' : ` · ${number(row.patch_count)} images`}
          ${row.error ? `<p>${escape(row.error)}</p>` : ''}
          ${row.status==='completed' && row.payload?.artifact ? `<div class="studio-actions">
            <a class="button" href="${escape(api(`/jobs/${row.id}/artifact`))}">Download</a>
            <a class="button" href="${escape(api(`/offline/exports/${row.id}/manifest`))}" download="review_manifest.json">Patch manifest</a>
            <button class="button" type="button" data-repeat-export="${escape(row.id)}">Re-export</button>
            ${row.assigned ? `<button class="button" type="button" data-release-export="${escape(row.id)}">Release assignment</button>` : ''}
          </div>` : ''}
        </li>`).join('')}</ul>` : '<p class="quiet">No Word review batches yet.</p>'}
          <h4>Word imports</h4>${data.imports.length ? `<ul>${data.imports.map(row=>`<li>
            <strong>${escape(row.filename)}</strong> · ${escape(row.reviewer)} · ${escape(dateText(row.created))} · ${escape(row.state)}
            <p>${countsText(row.counts)}</p>
            ${row.state==='preview' ? `<button class="button" type="button" data-resume-import="${escape(row.id)}">Open preview</button>` : ''}
            ${['applied','partially undone'].includes(row.state) && row.counts.imported ? `<div class="studio-actions">
              <a class="button" href="${wordReviewURL(row.id)}">Re-review this batch</a>
              <button class="button" type="button" data-undo-import="${escape(row.id)}">Undo import</button></div>` : ''}
          </li>`).join('')}</ul>` : '<p class="quiet">No uploads yet.</p>'}`;
        for (const button of history.querySelectorAll('[data-resume-import]')) button.onclick = () => showBatch(button.dataset.resumeImport);
        for (const button of history.querySelectorAll('[data-repeat-export]')) button.onclick = () => action(exporter,async () => {
          const row = data.exports.find(item=>item.id===button.dataset.repeatExport);
          const reviewer = exporter.elements.reviewer.value.trim() || row.reviewer;
          await startExport({reexport:row.id,reviewer,filename:row.filename,quantity:null});
        });
        for (const button of history.querySelectorAll('[data-release-export]')) button.onclick = async () => {
          try { await send(`/offline/exports/${button.dataset.releaseExport}/release`,{}); await refreshHistory(); }
          catch(error) { print(history,error.message,true); }
        };
        for (const button of history.querySelectorAll('[data-undo-import]')) button.onclick = async () => {
          const confirmed = await window.confirmTerraScope({
            title:'Undo imported reviews?', message:'Undo reviews applied by this import. Later edits take priority.',
            confirmLabel:'Undo Import', icon:'rotate-ccw', danger:true, trigger:button,
          });
          if (!confirmed || view !== active) return;
          try { await send(`/offline/imports/${button.dataset.undoImport}/undo`,{}); await refreshHistory(); }
          catch(error) { print(history,error.message,true); }
        };
      } catch(error) {
        if (view===active) print(history,error.status===404 ? 'Restart TerraScope to load Offline Review.' : error.message,true);
      }
    }

    const originalNames = new Map(overview.taxonomy.original_classes.flatMap((label,index) => [[label.toLowerCase(),label],[String((index+1)%10),label]]));
    function reviewLabel(text) {
      const tokens = String(text).trim().split(/[,;/\n+&|]+/).filter(part=>part.trim());
      return tokens.length===1 ? originalNames.get(tokens[0].replace(/[\s_-]+/g,'').toLowerCase()) : undefined;
    }
    async function loadPreview() {
      const token = ++previewRequest;
      preview.hidden = false;
      print(preview,'Loading import preview…');
      try {
        const data = await read(`/offline/imports/${batch}?page=${page}&show=${filter}`);
        if (view!==active || token!==previewRequest) return;
        if (data.state!=='preview') { print(preview,countsText(data.counts)); return; }
        const pages = Math.max(1,Math.ceil(data.total/25));
        const rows = data.rows.map(row => {
          const draft = changes.get(row.number);
          const original = draft?.label ?? row.label;
          const label = reviewLabel(original);
          const proposed = draft?.status || (row.proposed ? statusName(row.proposed) : row.status) || 'Pending';
          const status = wordStatuses.some(([value])=>value===proposed) ? proposed : statusName(proposed);
          return `<tr data-offline-row="${row.number}">
            <td>${row.matched ? img(row) : '—'}</td><td><code>${escape(row.patch_id || 'Missing patch ID')}</code></td>
            <td>${escape(row.previous?.human_verified_label || '—')}<br><small>${escape(statusName(row.previous?.review_status))}</small></td>
            <td><input data-review-label aria-label="Primary classification" maxlength="400" value="${escape(original)}">
              <small>Training label · <span data-remapped>${escape(overview.taxonomy.remap[label] || '—')}</span></small></td>
            <td><select data-proposed aria-label="Proposed review status">${asOptions([...wordStatuses,...(wordStatuses.some(([value])=>value===status) ? [] : [[status,status]])],status,'')}</select></td>
            <td>${row.problems.length ? `<p>${escape(row.problems.join(' '))}</p>` : row.conflict ? '' : `<p>${row.valid ? 'Ready for confirmation' : escape(statusName(row.proposed))}</p>`}
              ${row.conflict ? `<p>Review changed since export.</p><select data-resolution aria-label="Resolve review conflict">${asOptions([['keep','Keep existing'],['accept','Use imported or edited review'],['further','Mark for further review']],draft?.resolution || 'keep','')}</select>` : ''}
              <label class="studio-check"><input type="checkbox" data-apply ${draft ? (draft.resolution!=='keep' ? 'checked' : '') : selectAll && row.valid ? 'checked' : ''}> Apply</label></td>
          </tr>`;
        }).join('');
        preview.innerHTML = `<h3>Import preview</h3><p>Check the proposed reviews before saving. Changes you make here apply only after confirmation.</p>
          <p>${countsText(data.counts)}</p>
          <div class="studio-inline"><label>Show<select data-offline-filter>${asOptions([['all','All rows'],['ready','Ready'],['issues','Invalid and conflicting'],['pending','Pending or skipped']],filter,'')}</select></label>
          <div class="studio-actions"><button class="button" type="button" data-offline-page="-1" ${page<=1 ? 'disabled' : ''}>Previous</button>
            <span>${page} of ${pages}</span><button class="button" type="button" data-offline-page="1" ${page>=pages ? 'disabled' : ''}>Next</button></div></div>
          <div class="table-wrap"><table class="data-table studio-offline-table">
            <thead><tr><th>Image</th><th>Patch ID</th><th>Previous review</th><th>Primary classification</th><th>Review status</th><th>Validation and conflicts</th></tr></thead>
            <tbody>${rows || '<tr><td colspan="6">No rows in this view.</td></tr>'}</tbody>
          </table></div>
          <label class="studio-check"><input type="checkbox" data-accept-all ${selectAll ? 'checked' : ''}> Accept all valid records across pages</label>
          <div class="studio-actions"><button class="button button-primary" type="button" data-confirm-offline>Confirm and apply</button>
            <button class="button" type="button" data-cancel-offline>Cancel import</button><button class="button" type="button" data-refresh-offline>Refresh preview</button></div>
          <p data-preview-message role="status"></p>`;
        for (const element of preview.querySelectorAll('[data-offline-row]')) {
          const row = data.rows.find(item=>item.number===Number(element.dataset.offlineRow));
          const apply = element.querySelector('[data-apply]');
          const choice = element.querySelector('[data-resolution]');
          const input = element.querySelector('[data-review-label]');
          const capture = () => {
            changes.set(row.number,{number:row.number,version:row.version,label:input.value,
              status:element.querySelector('[data-proposed]').value,resolution:apply.checked ? choice?.value || 'accept' : 'keep'});
          };
          element.addEventListener('input',event => {
            if (event.target===choice) apply.checked = choice.value!=='keep';
            else if (event.target!==apply && !row.conflict) apply.checked = true;
            element.querySelector('[data-remapped]').textContent = overview.taxonomy.remap[reviewLabel(input.value)] || '—';
            capture();
          });
        }
        preview.querySelector('[data-accept-all]').onchange = event => { selectAll = event.target.checked; loadPreview(); };
        preview.querySelector('[data-offline-filter]').onchange = event => { filter = event.target.value; page = 1; loadPreview(); };
        for (const button of preview.querySelectorAll('[data-offline-page]')) button.onclick = () => { page+=Number(button.dataset.offlinePage); loadPreview(); };
        preview.querySelector('[data-refresh-offline]').onclick = () => { changes.clear(); loadPreview(); };
        const message = preview.querySelector('[data-preview-message]');
        preview.querySelector('[data-confirm-offline]').onclick = () => action(preview,async () => {
          const importedBatch = batch;
          const counts = await send(`/offline/imports/${importedBatch}/confirm`,{all_valid:selectAll,decisions:[...changes.values()]});
          if (batch !== importedBatch) { refreshHistory(); return; }
          print(preview,countsText(counts));
          if (counts.imported) {
            const link = document.createElement('a');
            link.className = 'button';
            link.href = wordReviewURL(importedBatch);
            link.textContent = 'Re-review this batch';
            const actions = document.createElement('div');
            actions.className = 'studio-actions';
            actions.append(link);
            preview.append(actions);
          }
          refreshHistory();
        },message);
        preview.querySelector('[data-cancel-offline]').onclick = () => action(preview,async () => {
          await send(`/offline/imports/${batch}/cancel`,{});
          print(preview,'Import cancelled.');
          refreshHistory();
        },message);
      } catch(error) { if (view===active && token===previewRequest) print(preview,error.message,true); }
    }
    refreshHistory();
  }

  window.destroyDatasetStudio = () => {
    if (!view) return;
    if (view.ready) scrollByTab.set(view.route, window.scrollY);
    for (const unsubscribe of view.subscriptions) unsubscribe();
    view.abort.abort();
    view.maps.forEach(map => map.remove());
    view = null;
  };

  window.renderDatasetStudio = (root, state, route) => {
    const user = window.terraStaff.user();
    if (!user) return;
    route ||= user.role === 'administrator' ? 'dashboard' : 'review';
    const owner = `${user.id}:${user.role}`;
    if (view?.route === route && view.owner === owner) return;
    window.destroyDatasetStudio();
    const [section, query] = route.split('?',2);
    const word = section === 'review-word';
    const tab = word ? 'review' : Object.hasOwn(tabs,section) ? section : 'dashboard';
    if (session.owner !== owner) {
      Object.assign(session, {owner, areas:[], collectorCenter:null, collection:null, collectorJob:null, collectionRevision:null, filters:{}});
      window.clearDatasetStudioCache();
      scrollByTab.clear();
    }
    const choices = user.role === 'administrator' ? Object.entries(tabs) : Object.entries(tabs).filter(([id]) => !['remapping','split'].includes(id));
    const current = view = {route, owner, maps:[], subscriptions:new Set(), watch:null, abort:new AbortController()};
    if (root.firstElementChild?.dataset.studioOwner !== owner) {
      root.innerHTML = `<div class="studio-shell" data-studio-owner="${escape(owner)}"><header class="page-heading"><div><h1>Dataset Studio</h1><p>Collect, review and export Philippine training patches.</p></div></header>
        <nav class="studio-tabs" aria-label="Dataset Studio">${choices.map(([id,label])=>`<a href="#studio/${id}" data-studio-tab="${id}">${escape(label)}</a>`).join('')}</nav><div data-studio-pane></div></div>`;
    }
    for (const link of root.querySelectorAll('[data-studio-tab]')) {
      if (link.dataset.studioTab === tab) link.setAttribute('aria-current', 'page');
      else link.removeAttribute('aria-current');
    }
    const scope = root.querySelector('[data-studio-pane]');
    if (['review','library','offline'].includes(tab)) observeThumbnails(scope, current);
    scope.innerHTML = `<div class="studio-loading" role="status">Loading ${escape(word ? 'Word Reviews' : tabs[tab])}…</div>`;
    scope.setAttribute('aria-busy','true');
    const renderers = {dashboard,collector,labeling,review:reviewWorkspace,offline:offlineReview,library:(pane,data,state) => reviewWorkspace(pane,data,state,true),remapping,split:splitManager,exports,history:collectionHistory};
    const overviewPath = {dashboard:'/overview', collector:'/overview?scope=labels', remapping:'/overview?scope=labels', history:'/overview?scope=history&hide_archived_collections=true'}[tab] || '/overview?scope=options';
    const queryParams = new URLSearchParams(query);
    const data = tab === 'split' ? Promise.resolve(null) : read(overviewPath, {cacheMs:8000});
    data.then(async overview => {
      if (view !== current) return;
      if (word) await wordReviews(scope,overview,state,queryParams.get('batch'));
      else if (tab === 'offline') offlineReview(scope,overview,state,queryParams.get('queue') === '1');
      else if (tab === 'history') collectionHistory(scope,overview,state,queryParams.get('job'));
      else renderers[tab](scope,overview,state);
      // Review pages restore after their paginated results are rendered.
      if (view === current && tab !== 'library' && tab !== 'review') restoreScroll(current);
    }).catch(error => {
      if (view === current) scope.innerHTML = `<div class="panel studio-card studio-error" role="alert">${escape(error.message)}</div>`;
    }).finally(() => { if (view === current) scope.removeAttribute('aria-busy'); });
  };

  function restoreScroll(active) {
    if (active.ready || view !== active) return;
    active.ready = true;
    window.scrollTo(0, scrollByTab.get(active.route) || 0);
  }
})();
