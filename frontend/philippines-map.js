(() => {
  'use strict';

  const palette = {
    Forest: '#31e872', PermanentCrop: '#a7f43d', AnnualCrop: '#ffe542',
    Pasture: '#e9cc8f', HerbaceousVegetation: '#b9f3a0', Residential: '#ff6073',
    Industrial: '#bc7bff', Highway: '#b5cddf', River: '#169df8', SeaLake: '#1ce9f9',
    Cropland: '#ffe542', Grassland: '#b9f3a0',
  };
  const philippines = [12.65, 122.30];
  const nodataColor = '#4B5563';
  const excludedKey = '@excluded';
  window.terraNoDataColor = nodataColor;
  const esriEndpoint = 'https://ibasemaps-api.arcgis.com/arcgis/rest/services/World_Imagery/MapServer/tile';
  const esriCredentialCheck = 'https://static-map-tiles-api.arcgis.com/arcgis/rest/services/static-basemap-tiles-service/v1/arcgis/imagery/labels/static/tile/5/14/26';
  const esriReferrerPolicy = 'strict-origin-when-cross-origin';
  let activeMap;
  let mapObserver;
  let countryData;

  function esriTileURL(tile, key) {
    return `${esriEndpoint}/${tile}?token=${encodeURIComponent(key)}`;
  }

  window.checkWorldImageryKey = (key) => new Promise((resolve) => {
    // The labels service verifies the Static basemap tiles privilege. The imagery endpoint alone can serve cached imagery.
    const image = new Image();
    const timeout = window.setTimeout(() => finish(false), 10000);
    function finish(loaded) {
      window.clearTimeout(timeout);
      image.onload = image.onerror = null;
      resolve(loaded);
    }
    image.referrerPolicy = esriReferrerPolicy;
    image.onload = () => finish(image.naturalWidth === 256 && image.naturalHeight === 256);
    image.onerror = () => finish(false);
    image.src = `${esriCredentialCheck}?token=${encodeURIComponent(key)}`;
  });

  window.landCoverColor = (name) => Object.hasOwn(palette, name) ? palette[name] : '#69dcea';
  window.destroyClassificationMap = () => {
    mapObserver?.disconnect();
    mapObserver = undefined;
    activeMap?.remove();
    activeMap = undefined;
  };

  function markup(count, overview, state) {
    const today = new Date();
    const since = new Date(today.getTime() - 180 * 86400000);
    const toDate = date => date.toISOString().slice(0, 10);
    const modelOptions = (state.models || []).filter(model => model.available).map(model =>
      `<option value="${window.escapeHTML(model.id)}" ${model.id === state.defaultModel ? 'selected' : ''}>${window.escapeHTML(model.name)}</option>`).join('');
    return `<header class="ph-map-header">
      <span class="ph-map-header-icon">${window.icon('map')}</span>
      <div><h2>${overview ? 'Geospatial Overview' : 'Classification Map'}</h2><p data-map-subtitle>Philippines · Satellite basemap</p></div>
      ${overview ? `<a class="ph-map-explore" href="#explorer">Open Explorer ${window.icon('arrow-up-right')}</a>` : ''}
    </header>
    <div class="ph-map-frame">
      <div class="ph-map-world" tabindex="0" role="region" aria-label="Interactive world map, starting in the Philippines" aria-describedby="ph-map-instructions"></div>
      <div class="ph-map-grid" aria-hidden="true"></div>
      <button type="button" class="button ph-map-home" data-map-action="home" title="Return to the Philippines">${window.icon('map-pin')} Philippines</button>
      <div class="ph-map-toolbar">
        <div class="ph-map-basemaps" role="group" aria-label="Basemap type">
          <button type="button" data-map-action="satellite" aria-pressed="true">${window.icon('layers')} Satellite</button>
          <button type="button" data-map-action="street" aria-pressed="false">Map</button>
        </div>
        <button type="button" class="icon-button" data-map-action="search" aria-expanded="false" aria-controls="map-place-search" aria-label="Search locations">${window.icon('search')}</button>
        <button type="button" class="icon-button" data-map-action="fullscreen" aria-label="Fullscreen map" aria-pressed="false">${window.icon('maximize')}</button>
      </div>
      <div class="ph-map-search-row" id="map-place-search" hidden>
      <div class="place-search ph-map-place-search">
        <label class="sr-only" for="map-place-query">Search Philippine places</label>
        <input id="map-place-query" data-place-search role="combobox" aria-autocomplete="list" aria-expanded="false" aria-controls="map-place-options" aria-describedby="map-place-status" placeholder="Find a Philippine city, municipality, or province…" autocomplete="off">
        <ul class="place-options" id="map-place-options" role="listbox" aria-label="Philippine place suggestions" hidden></ul>
        <small class="sr-only" id="map-place-status" data-place-status role="status"></small>
      </div>
      </div>
      <p id="ph-map-instructions" class="sr-only">Hold the left mouse button and drag to move the map. Drag with one finger on touch screens. Scroll the mouse wheel or pinch to zoom. Use arrow keys to pan and plus or minus to zoom. Press Enter to select the center location.</p>
      <div class="ph-map-camera">
        <button class="icon-button" type="button" data-map-action="home" aria-label="Reset Philippines view">${window.icon('crosshair')}</button>
        ${overview ? '' : `<button class="icon-button" type="button" data-map-action="world" aria-label="Show world">${window.icon('globe')}</button>`}
      </div>
      <div class="ph-map-network-note" role="status" hidden><span data-map-network-message></span><button type="button" data-map-action="retry">Retry imagery</button><a href="#settings/map-imagery" data-map-imagery-settings hidden>Imagery settings</a></div>
    </div>
    <footer class="ph-map-footer">
      <span class="ph-map-coordinates">${window.icon('crosshair')} <span data-map-coordinates></span></span>
      <span class="ph-map-marker-count">${window.icon('globe')} <span data-map-count>${count} analysis ${count === 1 ? 'marker' : 'markers'}</span></span>
      <select aria-label="Filter markers by land-cover class" data-map-filter><option value="">All classes</option>${Object.keys(palette).map(name => `<option value="${name}">${window.escapeHTML(window.formatClass(name))}</option>`).join('')}</select>
    </footer>
    <form class="ph-map-selection-form" data-map-selection-form hidden>
      <div class="ph-map-selection-heading">
        <strong data-selection-name>Selected location</strong>
        <p data-selection-outline role="status">Preparing the projected boundary…</p>
      </div>
      <div class="ph-map-selection-controls">
        <label>Image size<select name="size"><option value="64">64 × 64 · 1 patch</option><option value="128">128 × 128 · 4 patches</option><option value="256" selected>256 × 256 · 16 patches</option><option value="512">512 × 512 · 64 patches</option></select></label>
        <label>From<input type="date" name="start_date" value="${toDate(since)}" max="${toDate(today)}" required></label>
        <label>Through<input type="date" name="end_date" value="${toDate(today)}" max="${toDate(today)}" required></label>
        <label>AI model<select name="model" required>${modelOptions || '<option value="">No model available</option>'}</select></label>
      </div>
      <div class="ph-map-selection-actions"><button class="button button-primary" type="submit" disabled>${window.icon('satellite')} Analyze This Location</button>
        <button class="button" type="button" data-map-action="fit-selection" disabled>${window.icon('focus')} Fit boundary</button>
        <button class="button" type="button" data-map-action="manual">${window.icon('upload')} Use my own image</button>
        ${!overview && window.terraStaff.user() ? '<button class="button" type="button" data-save-personal-place>Save Place or Area</button>' : ''}</div>
      <p>Sentinel‑2 · 10 m pixels. Drag the selection pin or click the map to move the boundary.</p>
    </form>
    ${!overview && window.terraStaff.user() ? '<section class="ph-personal-places"><h3>My Saved Places</h3><div data-personal-places aria-live="polite">Loading saved places…</div></section>' : ''}
    <div class="ph-map-result-controls" data-map-result-controls hidden>
      <label><input type="checkbox" data-map-overlay-visible checked> Patch overlay</label>
      <label><input type="checkbox" data-map-overlay-boundaries checked> Patch boundaries</label>
      <label>Patch color <select data-map-overlay-mode><option value="class">Land-cover class</option><option value="original" disabled>Original confidence</option></select></label>
      <label data-map-imagery-option hidden><input type="checkbox" data-map-show-imagery> Sentinel‑2 preview</label>
      <label>Opacity <input type="range" data-map-overlay-opacity min="0" max="100" value="45" aria-label="Classification overlay opacity"></label>
      <button class="button" type="button" data-map-action="fit-results">${window.icon('focus')} Fit results</button>
      <div class="ph-map-class-legend" aria-label="Patch classes" data-map-class-legend></div>
      <ul class="ph-map-confidence-legend scanner-confidence-legend" data-map-confidence-legend aria-label="Confidence levels" hidden>${window.terraConfidence.levels.map(level => `<li><i style="--confidence-color:${level.color}" aria-hidden="true"></i>${level.label} · ${window.escapeHTML(level.range)}</li>`).join('')}</ul>
    </div>`;
  }

  function pinIcon(color, selected = false) {
    return L.divIcon({
      className: `classification-pin${selected ? ' classification-pin--selected' : ''}`,
      html: `<span style="--pin-color:${color}"></span>`,
      iconSize: [26, 34], iconAnchor: [13, 33], popupAnchor: [0, -30],
    });
  }

  function popupRecord(entry) {
    const escape = window.escapeHTML;
    const provenance = entry.imagery_provenance || entry.imagery_source || entry.provenance;
    const source = provenance?.collection ||
      (entry.location_source === 'geotiff' ? 'GeoTIFF metadata' : entry.location_source === 'manual' ? 'Manual' : '—');
    const geospatialRows = `<div><dt>Source</dt><dd>${escape(source)}</dd></div>${entry.original_crs ? `<div><dt>Original CRS</dt><dd>${escape(entry.original_crs)}</dd></div>` : ''}${entry.ground_resolution_m ? `<div><dt>Resolution</dt><dd>${Number(entry.ground_resolution_m.x).toFixed(2)} × ${Number(entry.ground_resolution_m.y).toFixed(2)} m/pixel</dd></div>` : ''}${provenance?.acquired_at ? `<div><dt>Acquired</dt><dd>${escape(provenance.acquired_at)}</dd></div>` : ''}`;
    if (entry.analysis_mode === 'multi_patch') {
      const rows = (entry.class_distribution || []).slice(0, 5).map((item) => {
        const confidence = Number.isFinite(item.mean_confidence) ? ` · ${window.formatPercent(item.mean_confidence)} mean original confidence` : '';
        return `<li><i class="ph-map-result-swatch" style="--swatch:${window.landCoverColor(item.class_name)}"></i>${escape(window.formatClass(item.class_name))} · ${window.formatPercent(item.coverage_share)} coverage${confidence}</li>`;
      }).join('');
      return `<div class="ph-map-record"><strong>${escape(entry.location.label || 'Multi-patch satellite analysis')}</strong>
        <p>Dominant patch class: ${escape(window.formatClass(entry.dominant_class || '—'))}</p>
        <ul class="ph-map-patch-classes">${rows}</ul>
        ${window.renderSavedPatchConfidence(entry)}
        <p>Patch-based estimated distribution, not pixel-level segmentation. ${escape(entry.distribution_basis || '')} ${escape(entry.area_note || '')}</p>
        <dl class="ph-map-record-details">
          <div><dt>Image</dt><dd>${escape(entry.filename || 'Satellite image')}</dd></div>
          <div><dt>${entry.location_source === 'manual' ? 'Manual pin' : 'Image location'}</dt><dd>${window.formatCoordinates(entry.location)}</dd></div>
          <div><dt>Analyzed</dt><dd>${escape(window.formatDate(entry.timestamp))}</dd></div>
          <div><dt>Model</dt><dd>${escape(entry.model_name || '—')}</dd></div>
          ${geospatialRows}
        </dl><a class="ph-map-history-link" href="#history/entry-${encodeURIComponent(entry.id)}">View in Analysis History ${window.icon('arrow-up-right')}</a></div>`;
    }
    return `<div class="ph-map-record"><strong>${escape(entry.location.label || 'Saved classification')}</strong>
      <p><i class="ph-map-result-swatch" style="--swatch:${window.landCoverColor(entry.predicted_class)}"></i>${escape(window.formatClass(entry.predicted_class))} · ${window.formatPercent(window.terraConfidence.score(entry))} original confidence</p>
      <dl class="ph-map-record-details">
        <div><dt>Image</dt><dd>${escape(entry.filename || 'Satellite image')}</dd></div>
        <div><dt>${entry.location_source === 'manual' ? 'Manual pin' : 'Image location'}</dt><dd>${window.formatCoordinates(entry.location)}</dd></div>
        <div><dt>Analyzed</dt><dd>${escape(window.formatDate(entry.timestamp))}</dd></div>
        <div><dt>Model</dt><dd>${escape(entry.model_name || '—')}</dd></div>
        ${geospatialRows}
      </dl><a class="ph-map-history-link" href="#history/entry-${encodeURIComponent(entry.id)}">View in Analysis History ${window.icon('arrow-up-right')}</a></div>`;
  }

  function bindRecordPopup(layer, record) {
    const content = document.createElement('div');
    content.innerHTML = popupRecord(record);
    layer.bindPopup(content, {maxWidth: 320, maxHeight: 360});
    content.querySelector('.saved-patch-confidence')?.addEventListener('toggle', () => {
      const popup = layer.getPopup();
      if (popup.isOpen()) popup.update();
    });
    return layer;
  }

  function sourceImageLayer(entry) {
    const footprint = (entry.imagery_provenance || entry.imagery_source || entry.provenance)?.footprint;
    const ring = footprint?.coordinates?.[0];
    if (ring?.length !== 5 || !/^data:image\/(?:jpeg|png|webp);base64,/.test(entry.thumbnail || '')) return null;
    const image = new Image();
    const canvas = L.DomUtil.create('canvas', 'ph-map-source-imagery');
    canvas.setAttribute('aria-hidden', 'true');
    const context = canvas.getContext('2d');
    if (!context) return null;
    let map;
    function drawTriangle(topLeft, topRight, bottomLeft, clipCorners) {
      context.save();
      context.beginPath();
      clipCorners.forEach(([x, y], i) => i ? context.lineTo(x, y) : context.moveTo(x, y));
      context.closePath();
      context.clip();
      const [x, y] = topLeft;
      context.transform(
        (topRight[0] - x) / image.width, (topRight[1] - y) / image.width,
        (bottomLeft[0] - x) / image.height, (bottomLeft[1] - y) / image.height, x, y,
      );
      context.drawImage(image, 0, 0);
      context.restore();
    }
    function redraw() {
      if (!map || !image.complete || !image.width) return;
      const origin = map.containerPointToLayerPoint([0, 0]);
      const size = map.getSize();
      canvas.width = size.x;
      canvas.height = size.y;
      L.DomUtil.setPosition(canvas, origin);
      const [tl, tr, br, bl] = ring.slice(0, 4).map(([lng, lat]) => {
        const point = map.latLngToLayerPoint([lat, lng]).subtract(origin);
        return [point.x, point.y];
      });
      const opposite = [tr[0] + bl[0] - br[0], tr[1] + bl[1] - br[1]];
      drawTriangle(tl, tr, bl, [tl, tr, bl]);
      drawTriangle(opposite, tr, bl, [tr, br, bl]);
    }
    image.onload = redraw;
    image.src = entry.thumbnail;
    return new (L.Layer.extend({
      onAdd(layerMap) {
        map = layerMap;
        map.getPane('sourceImagery').append(canvas);
        map.on('zoom moveend resize viewreset', redraw);
        redraw();
      },
      onRemove(layerMap) {
        layerMap.off('zoom moveend resize viewreset', redraw);
        canvas.remove();
        map = null;
      },
    }))();
  }

  function bindPatchPopup(layer, patch, entry) {
    if (patch.status) {
      const card = document.createElement('div');
      card.className = 'ph-map-record';
      card.textContent = `Patch ${patch.row + 1}, ${patch.column + 1} · NoData / Excluded`;
      layer.bindPopup(card);
      return;
    }
    const escape = window.escapeHTML;
    const label = escape(window.formatClass(patch.predicted_class));
    const center = patch.geographic_center;
    const nearest = Array.isArray(patch.probabilities) ? patch.probabilities : [];
    const alternatives = nearest.filter(item => item.class_name !== patch.predicted_class).slice(0, 3)
      .map(item => `${escape(window.formatClass(item.class_name))} ${window.formatPercent(item.confidence)}`).join(' · ');
    const card = document.createElement('div');
    card.className = 'ph-map-record';
    card.innerHTML = `<strong>Patch ${patch.row + 1}, ${patch.column + 1}</strong>
      <p><i class="ph-map-result-swatch" style="--swatch:${window.landCoverColor(patch.predicted_class)}"></i>${label}</p>
      <p>${window.formatPercent(window.terraConfidence.score(patch))} original confidence</p>
      ${patch.uncertain ? '<p class="ph-map-low-confidence">Low confidence</p>' : ''}
      ${center ? `<p>${escape(window.formatCoordinates(center))}</p>` : ''}
      ${Number.isFinite(patch.estimated_area_m2) ? `<p>Estimated footprint ${Math.round(patch.estimated_area_m2).toLocaleString()} m²</p>` : ''}
      ${alternatives ? `<p>Original class alternatives · ${alternatives}</p>` : ''}
      <p>${escape(entry.model_name || '—')}</p>`;
    if (/^data:image\/(?:jpeg|png|webp);base64,/.test(entry.thumbnail || '') &&
        [entry.width, entry.height, patch.x, patch.y, patch.width, patch.height].every(Number.isFinite) &&
        entry.width > 0 && entry.height > 0 && patch.width > 0 && patch.height > 0) {
      layer.once('popupopen', () => {
        const preview = new Image();
        preview.onload = () => {
          const tile = document.createElement('canvas');
          const scaleX = preview.width / entry.width;
          const scaleY = preview.height / entry.height;
          tile.width = 128;
          tile.height = Math.max(1, Math.round(128 * patch.height / patch.width));
          tile.setAttribute('role', 'img');
          tile.setAttribute('aria-label', 'Satellite image patch preview');
          tile.getContext('2d')?.drawImage(preview, patch.x * scaleX, patch.y * scaleY, patch.width * scaleX, patch.height * scaleY, 0, 0, tile.width, tile.height);
          card.append(tile);
          layer.getPopup().update();
        };
        preview.src = entry.thumbnail;
      });
    }
    layer.bindPopup(card, {maxWidth: 300});
  }

  function addCountries(map) {
    countryData ??= window.TERRASCOPE_WORLD_COUNTRIES
      ? Promise.resolve(window.TERRASCOPE_WORLD_COUNTRIES)
      : fetch('assets/world-countries.geojson').then((response) => {
        if (!response.ok) throw new Error('Country boundaries unavailable');
        return response.json();
      }).catch((error) => {
      countryData = undefined;
      throw error;
    });
    countryData.then((data) => {
      if (activeMap !== map) return;
      L.geoJSON(data, {
        pane: 'countryMap',
        interactive: false,
        style: (feature) => ({
          color: feature.properties.code === 'PHL' ? '#6ed8b4' : '#437666',
          fillColor: feature.properties.code === 'PHL' ? '#255d4d' : '#203b32',
          fillOpacity: 1, weight: .7,
        }),
      }).addTo(map);
    }).catch(() => {
      if (activeMap === map) {
        const note = map.getContainer().parentElement.querySelector('.ph-map-network-note');
        note.querySelector('[data-map-network-message]').textContent = 'Country outlines could not load. Open TerraScope through its local server for the full interactive map.';
        note.hidden = false;
      }
    });
  }

  window.renderPhilippinesMap = function (root, state) {
    window.destroyClassificationMap();
    const entries = (state.history || []).filter((entry) => (entry.predicted_class || entry.dominant_class) && window.isValidMapLocation(entry.location));
    root.classList.add('panel', 'philippines-map');
    root.innerHTML = markup(entries.length, root.classList.contains('monitor-map-host'), state);
    if (!window.L) {
      root.querySelector('.ph-map-world').innerHTML = '<p class="quiet">The map library could not load. Refresh the page to try again.</p>';
      return;
    }
    const mapContainer = root.querySelector('.ph-map-world');
    const map = L.map(mapContainer, {
      minZoom: 0, maxZoom: 19, zoomSnap: .5, zoomControl: false,
      dragging: true, touchZoom: true, inertia: true,
      worldCopyJump: true, scrollWheelZoom: true, keyboard: true,
      zoomAnimation: !window.matchMedia?.('(prefers-reduced-motion: reduce)').matches,
      attributionControl: true,
    });
    activeMap = map;
    map.createPane('countryMap').style.zIndex = 180;
    map.createPane('sourceImagery').style.zIndex = 370;
    map.createPane('classificationFootprints').style.zIndex = 430;
    map.attributionControl.setPrefix('<a href="https://leafletjs.com/" target="_blank" rel="noopener">Leaflet</a>');
    map.attributionControl.addAttribution('<a href="https://www.naturalearthdata.com/" target="_blank" rel="noopener">Natural Earth</a>');
    L.control.zoom({position: 'bottomright'}).addTo(map);
    const resetMap = () => map.setView(philippines, mapContainer.clientWidth >= 680 ? 5 : 4.5, {animate: false});
    resetMap();
    addCountries(map);
    const note = root.querySelector('.ph-map-network-note');
    const message = note.querySelector('[data-map-network-message]');
    const imagerySettings = note.querySelector('[data-map-imagery-settings]');
    const nasa = L.tileLayer('https://gibs.earthdata.nasa.gov/wmts/epsg3857/best/BlueMarble_ShadedRelief_Bathymetry/default/GoogleMapsCompatible_Level8/{z}/{y}/{x}.jpg', {
      attribution: '<a href="https://www.earthdata.nasa.gov/data/tools/gibs" target="_blank" rel="noopener">NASA GIBS · Blue Marble</a>',
      maxNativeZoom: 8, maxZoom: 19, className: 'terrascope-satellite-tiles',
    });
    const esri = state.esriKey ? L.tileLayer(esriTileURL('{z}/{y}/{x}', state.esriKey), {
      attribution: '<a href="https://www.esri.com/en-us/arcgis/products/arcgis-living-atlas/overview" target="_blank" rel="noopener">Powered by Esri</a> · Esri, Maxar, Earthstar Geographics, and the GIS User Community',
      maxZoom: 19, referrerPolicy: esriReferrerPolicy, className: 'terrascope-esri-tiles',
    }) : null;
    const basemaps = {
      satellite: esri || nasa,
      street: L.tileLayer('https://tile.openstreetmap.org/{z}/{x}/{y}.png', {
        attribution: '&copy; <a href="https://www.openstreetmap.org/copyright" target="_blank" rel="noopener">OpenStreetMap</a> contributors',
        maxZoom: 19, className: 'terrascope-street-tiles',
      }),
    };
    const labels = L.layerGroup();
    for (const [name, point, kind] of [
      ['Manila', [14.60, 120.98], 'city'], ['Cebu City', [10.32, 123.89], 'city'],
      ['Davao City', [7.07, 125.60], 'city'], ['PHILIPPINES', [12.45, 123.3], 'country'],
      ['South China Sea', [13.6, 116.5], 'sea'], ['Philippine Sea', [16.4, 129.1], 'sea'],
    ]) {
      L.marker(point, {
        icon: L.divIcon({className: `ph-map-label ph-map-label--${kind}`, html: name, iconSize: [0, 0]}),
        interactive: false, keyboard: false,
      }).addTo(labels);
    }
    let basemap;
    const updateCoordinates = () => {
      const center = map.getCenter().wrap();
      root.querySelector('[data-map-coordinates]').textContent =
        `${Math.abs(center.lat).toFixed(4)}° ${center.lat >= 0 ? 'N' : 'S'} · ${Math.abs(center.lng).toFixed(4)}° ${center.lng >= 0 ? 'E' : 'W'}`;
      if (basemap === 'satellite' && map.getZoom() >= 4 && map.getZoom() <= 8) labels.addTo(map);
      else labels.removeFrom(map);
    };
    function monitorLayer(layer) {
      let loadedTiles = 0;
      layer.on('loading', () => { loadedTiles = 0; });
      layer.on('tileload', () => { loadedTiles += 1; });
      layer.on('load', () => {
        if (basemaps[basemap] !== layer) return;
        if (!loadedTiles && layer === esri) {
          // Leaflet still uses the layer's map after dispatching the load event.
          queueMicrotask(() => {
            if (activeMap !== map || basemaps[basemap] !== esri || loadedTiles) return;
            map.removeLayer(esri);
            basemaps.satellite = nasa;
            message.textContent = 'Esri imagery could not load. Showing NASA imagery.';
            imagerySettings.hidden = false;
            note.hidden = false;
            updateBasemapSubtitle();
            nasa.addTo(map);
          });
          return;
        }
        if (layer === nasa && esri && basemaps.satellite === nasa && loadedTiles) return;
        note.hidden = loadedTiles > 0;
        if (!note.hidden) message.textContent = 'Basemap imagery is temporarily unavailable. Country outlines are available.';
      });
    }
    monitorLayer(nasa);
    monitorLayer(basemaps.street);
    if (esri) monitorLayer(esri);

    function updateBasemapSubtitle() {
      const provider = basemaps.satellite === esri ? 'Esri World Imagery' : 'NASA Blue Marble';
      root.querySelector('[data-map-subtitle]').textContent = basemap === 'satellite' ? `Philippines · ${provider}` : 'Philippines · Street map';
    }

    function selectBasemap(name) {
      if (basemap === name) return;
      if (basemap) map.removeLayer(basemaps[basemap]);
      basemap = name;
      note.hidden = true;
      imagerySettings.hidden = true;
      if (name === 'satellite' && esri) basemaps.satellite = esri;
      updateBasemapSubtitle();
      basemaps[name].addTo(map);
      for (const key of Object.keys(basemaps)) {
        root.querySelector(`[data-map-action="${key}"]`).setAttribute('aria-pressed', String(key === name));
      }
      updateCoordinates();
    }
    selectBasemap('satellite');
    map.on('moveend', updateCoordinates);

    let selection;
    let selectionPin;
    let selectionPolygon;
    let selectionRequest;
    const form = root.querySelector('[data-map-selection-form]');
    const selectionName = form.querySelector('[data-selection-name]');
    const selectionStatus = form.querySelector('[data-selection-outline]');
    const submitSelection = form.querySelector('button[type="submit"]');
    const fitSelection = form.querySelector('[data-map-action="fit-selection"]');

    async function projectSelection() {
      selectionRequest?.abort();
      const request = new AbortController();
      selectionRequest = request;
      if (selectionPolygon) map.removeLayer(selectionPolygon);
      selectionPolygon = null;
      submitSelection.disabled = true;
      fitSelection.disabled = true;
      selectionStatus.textContent = 'Preparing the projected boundary…';
      const query = new URLSearchParams({
        latitude: selection.latitude, longitude: selection.longitude, size: form.elements.size.value,
      });
      try {
        const response = await fetch(window.apiURL(`/api/imagery/selection?${query}`), {signal: request.signal});
        const area = await response.json();
        if (!response.ok) throw new Error(typeof area.detail === 'string' ? area.detail : 'Select a location within the supported latitude range.');
        if (request.signal.aborted || activeMap !== map) return;
        selectionPolygon = L.geoJSON(area.footprint, {
          interactive: false, style: {color: '#70f5b2', weight: 2.5, dashArray: '7 5', fillOpacity: .09},
        }).addTo(map);
        selectionStatus.textContent = `${window.formatCoordinates(selection)} · ${area.ground_width_m.toLocaleString()} m square · ${area.crs}`;
        fitSelection.disabled = false;
        submitSelection.disabled = !form.elements.model.value;
        if (map.getZoom() < 11) map.fitBounds(selectionPolygon.getBounds(), {padding: [38, 38], maxZoom: 13});
      } catch (error) {
        if (request.signal.aborted || activeMap !== map) return;
        selectionStatus.textContent = error instanceof Error ? error.message : 'The boundary could not be prepared.';
      }
    }

    function selectLocation(location) {
      if (!window.isValidMapLocation(location)) return;
      map.closePopup();
      selection = location;
      if (selectionPin) map.removeLayer(selectionPin);
      selectionName.textContent = location.label || 'Selected image location';
      form.hidden = false;
      selectionPin = L.marker([location.latitude, location.longitude], {
        icon: pinIcon('#70f5b2', true), title: 'Selected image location', keyboard: true, draggable: true,
      }).addTo(map);
      selectionPin.on('dragend', () => {
        const point = selectionPin.getLatLng().wrap();
        selection = {latitude: Number(point.lat.toFixed(6)), longitude: Number(point.lng.toFixed(6))};
        selectionName.textContent = 'Selected image location';
        projectSelection();
      });
      projectSelection();
    }
    const personalPlaces = root.querySelector('[data-personal-places]');
    if (window.terraStaff.user()) {
      const personalLayer = L.layerGroup().addTo(map);
      const request = window.terraWorkspaceRequest;
      const history = new Map();
      function renderPlaces(places) {
        if (!root.isConnected || activeMap !== map) return;
        history.clear();
        personalLayer.clearLayers();
        for (const place of places) {
          history.set(place.id, place);
          const label = document.createElement('span');
          label.textContent = place.label;
          const marker = L.marker([place.latitude, place.longitude], {icon:pinIcon('#5bc9df'),title:place.label})
            .addTo(personalLayer).bindTooltip(label);
          if (place.bounds) {
            const [south, west, north, east] = place.bounds;
            L.rectangle([[south,west],[north,east]], {color:'#5bc9df', fillOpacity:.08, interactive:false}).addTo(personalLayer);
          }
          marker.on('click', () => focusPlace(place.id));
        }
        if (personalPlaces) personalPlaces.innerHTML = places.length ? `<ul class="panel-scroll" tabindex="0" aria-label="Saved places">${places.map(place =>
          `<li><div><button type="button" class="button" data-focus-personal-place="${place.id}">${window.escapeHTML(place.label)}</button>
          ${place.notes ? `<p>${window.escapeHTML(place.notes)}</p>` : ''}</div>
          <button type="button" class="button" data-edit-personal-place="${place.id}">Edit</button></li>`).join('')}</ul>` :
          '<p class="quiet">Select a location on the map to save a private pin or area.</p>';
      }
      async function loadPlaces() {
        try { renderPlaces(await window.readTerraScopePlaces()); }
        catch (error) { if (personalPlaces?.isConnected) personalPlaces.textContent = error.message; }
      }
      function focusPlace(id) {
        const place = history.get(id);
        if (!place) return;
        if (place.bounds) {
          const [south,west,north,east] = place.bounds;
          map.fitBounds([[south,west],[north,east]],{padding:[24,24]});
        } else map.setView([place.latitude,place.longitude], Math.max(map.getZoom(),12));
        const label = document.createElement('div');
        const title = document.createElement('strong');
        title.textContent = place.label;
        label.append(title);
        if (place.notes) {
          const notes = document.createElement('p');
          notes.textContent = place.notes;
          label.append(notes);
        }
        L.popup().setLatLng([place.latitude,place.longitude]).setContent(label).openOn(map);
      }
      function editPlace(place, trigger) {
        if (!place) return;
        const dialog = document.createElement('dialog');
        dialog.className = 'panel staff-user-dialog ph-place-dialog';
        dialog.setAttribute('aria-labelledby','private-place-title');
        dialog.innerHTML = `<h2 id="private-place-title">${place.id ? 'Edit saved place' : 'Save private place'}</h2>
          <form class="staff-form">
            <label>Name<input name="label" maxlength="120" required autofocus></label>
            <label>Research notes<textarea name="notes" rows="3" maxlength="2000"></textarea></label>
            ${place.bounds ? '<label class="staff-check"><input type="checkbox" name="area" checked> Include the mapped area boundary</label>' : ''}
            <p class="staff-message" data-place-error role="status"></p>
            <div class="staff-actions"><button class="button button-primary" type="submit">Save Place</button>
              <button class="button" type="button" data-close-place>Cancel</button>
              ${place.id ? '<button class="button" type="button" data-delete-place>Delete Place</button>' : ''}</div>
          </form>`;
        const form = dialog.querySelector('form');
        const error = dialog.querySelector('[data-place-error]');
        form.elements.label.value = place.label || '';
        form.elements.notes.value = place.notes || '';
        const close = () => dialog.close();
        window.addEventListener('hashchange',close);
        dialog.addEventListener('close',() => {
          window.removeEventListener('hashchange',close);
          dialog.remove();
          if (trigger.isConnected) trigger.focus();
        },{once:true});
        form.onsubmit = async event => {
          event.preventDefault();
          const submit = form.querySelector('[type="submit"]');
          if (submit.disabled) return;
          submit.disabled = true;
          try {
            const body = {label:form.elements.label.value,notes:form.elements.notes.value,
              latitude:place.latitude,longitude:place.longitude,bounds:form.elements.area?.checked ? place.bounds : null};
            await request(place.id ? '/places/' + place.id : '/places',place.id ? 'PUT' : 'POST',body);
            close();
            loadPlaces();
          } catch (failure) { error.textContent = failure.message; submit.disabled = false; }
        };
        dialog.querySelector('[data-close-place]').onclick = close;
        const remove = dialog.querySelector('[data-delete-place]');
        if (remove) remove.onclick = async () => {
          if (!await window.confirmTerraScope({title:'Delete saved place?', message:place.label,
            confirmLabel:'Delete Place', danger:true, icon:'trash-2', trigger:remove}) || !dialog.open) return;
          try { await request('/places/' + place.id,'DELETE'); close(); loadPlaces(); }
          catch (failure) { error.textContent = failure.message; }
        };
        document.body.append(dialog);
        dialog.showModal();
      }
      if (personalPlaces) personalPlaces.onclick = event => {
        const button = event.target.closest('button');
        if (button?.dataset.focusPersonalPlace) focusPlace(button.dataset.focusPersonalPlace);
        if (button?.dataset.editPersonalPlace) editPlace(history.get(button.dataset.editPersonalPlace),button);
      };
      const save = root.querySelector('[data-save-personal-place]');
      if (save) save.onclick = () => {
        if (!selection) return;
        const bounds = selectionPolygon?.getBounds();
        editPlace({...selection, bounds:bounds?.isValid() ?
          [bounds.getSouth(),bounds.getWest(),bounds.getNorth(),bounds.getEast()] : null},save);
      };
      loadPlaces();
    }
    form.elements.size.addEventListener('change', projectSelection);
    form.addEventListener('submit', (event) => {
      event.preventDefault();
      if (!selection || !selectionPolygon || submitSelection.disabled) return;
      const {size, start_date: start, end_date: end, model} = form.elements;
      if (start.value > end.value) {
        selectionStatus.textContent = 'The end date must be on or after the start date.';
        return;
      }
      state.locationRequested = null;
      state.sentinelRequest = {...selection, size: Number(size.value), start_date: start.value, end_date: end.value, model: model.value};
      window.location.hash = '#analysis';
    });

    const markers = new Map();
    const imageFootprints = new Map();
    const resultControls = root.querySelector('[data-map-result-controls]');
    const resultLegend = root.querySelector('[data-map-class-legend]');
    const overlayVisible = root.querySelector('[data-map-overlay-visible]');
    const overlayBoundaries = root.querySelector('[data-map-overlay-boundaries]');
    const overlayOpacity = root.querySelector('[data-map-overlay-opacity]');
    const overlayMode = root.querySelector('[data-map-overlay-mode]');
    const confidenceLegend = root.querySelector('[data-map-confidence-legend]');
    const sourceImageryToggle = root.querySelector('[data-map-show-imagery]');
    const target = window.location.hash.split('/')[1];
    const selectedSource = entries.find(({id}) => `pin-${encodeURIComponent(id)}` === target)
      || entries.find(entry => (entry.imagery_provenance || entry.imagery_source || entry.provenance)?.footprint);
    const resultClasses = new Set();
    let legendClass = '';
    let markerClass = '';
    const confidence = window.terraConfidence;
    const hasScore = patch => Boolean(confidence.level(confidence.score(patch)));
    const category = patch => patch.status ? excludedKey : patch.predicted_class;
    const patchVisible = patch => overlayMode.value === 'class'
      ? !legendClass || legendClass === category(patch)
      : patch.status || hasScore(patch);
    const patchStyle = (patch) => {
      if (patch.status) {
        return {color: nodataColor, weight: 0, opacity: 0, fillColor: nodataColor,
                fillOpacity: patchVisible(patch) ? 1 : 0};
      }
      const mode = overlayMode.value;
      const score = confidence.score(patch);
      const color = mode === 'class' ? window.landCoverColor(patch.predicted_class) : confidence.level(score)?.color || '#70f5b2';
      const uncertain = patch.uncertain;
      const visible = patchVisible(patch);
      return {
        color: uncertain ? '#ffe26b' : color,
        weight: uncertain ? 2.5 : 1.2,
        opacity: visible && (overlayBoundaries.checked || uncertain) ? 1 : 0,
        fillColor: color, fillOpacity: visible ? Number(overlayOpacity.value) / 100 : 0,
        dashArray: uncertain ? '4 3' : null,
      };
    };

    entries.forEach((entry) => {
      const mapped = [...(entry.map_patches || []), ...(entry.excluded_patches || entry.patch_plan?.excluded_patches || [])]
        .filter((patch) => patch.geographic_footprint);
      const patchFeatures = mapped.map((patch) => ({
        type: 'Feature',
        geometry: patch.geographic_footprint,
        properties: patch,
      }));
      if (mapped.some(hasScore)) overlayMode.querySelector('[value="original"]').disabled = false;
      if (patchFeatures.length) {
        for (const patch of mapped) resultClasses.add(category(patch));
        const layer = L.geoJSON({type: 'FeatureCollection', features: patchFeatures}, {
          pane: 'classificationFootprints',
          style: (feature) => patchStyle(feature.properties),
          onEachFeature: (feature, patchLayer) => bindPatchPopup(patchLayer, feature.properties, entry),
        }).addTo(map);
        imageFootprints.set(entry.id, layer);
      } else if (entry.geographic_footprint) {
        const className = entry.dominant_class || entry.predicted_class;
        resultClasses.add(className);
        const layer = L.geoJSON({type: 'Feature', geometry: entry.geographic_footprint, properties: {predicted_class: className}}, {
          pane: 'classificationFootprints',
          style: (feature) => patchStyle(feature.properties),
        }).addTo(map);
        bindRecordPopup(layer, entry);
        imageFootprints.set(entry.id, layer);
      }
    });
    [...entries].reverse().forEach((entry) => {
      const className = entry.analysis_mode === 'multi_patch' ? entry.dominant_class : entry.predicted_class;
      const label = entry.analysis_mode === 'multi_patch'
        ? `${entry.location.label || window.formatCoordinates(entry.location)} · multi-patch coverage estimate · dominant ${window.formatClass(className)}`
        : `${entry.location.label || window.formatCoordinates(entry.location)} · ${window.formatClass(className)} · ${window.formatPercent(confidence.score(entry))} original confidence`;
      const marker = L.marker([entry.location.latitude, entry.location.longitude], {
        icon: pinIcon(window.landCoverColor(className)),
        title: label, alt: label, keyboard: true, autoPanOnFocus: true,
      }).addTo(map);
      markers.set(entry.id, bindRecordPopup(marker, entry));
    });
    function applyMapFilters() {
      resultLegend.hidden = overlayMode.value !== 'class';
      confidenceLegend.hidden = overlayMode.value === 'class';
      let visible = 0;
      for (const entry of entries) {
        const selected = !markerClass || (entry.dominant_class || entry.predicted_class) === markerClass;
        const marker = markers.get(entry.id);
        const footprint = imageFootprints.get(entry.id);
        if (selected) {
          visible += 1;
          marker.addTo(map);
        } else marker.removeFrom(map);
        if (!footprint) continue;
        if (!selected || !overlayVisible.checked) {
          footprint.removeFrom(map);
          continue;
        }
        footprint.setStyle(feature => patchStyle(feature.properties)).addTo(map);
        footprint.eachLayer(path => {
          const element = path.getElement?.();
          if (element) element.style.pointerEvents = patchVisible(path.feature.properties) ? '' : 'none';
        });
      }
      root.querySelector('[data-map-count]').textContent = `${visible} analysis ${visible === 1 ? 'marker' : 'markers'}`;
    }
    if (resultClasses.size) {
      resultControls.hidden = false;
      resultLegend.innerHTML = [...resultClasses].sort().map(className => {
        const excluded = className === excludedKey;
        return `<button class="button" type="button" data-map-legend-class="${window.escapeHTML(className)}" aria-pressed="false"><i class="ph-map-result-swatch" style="--swatch:${excluded ? nodataColor : window.landCoverColor(className)}"></i>${excluded ? 'NoData / Excluded' : window.escapeHTML(window.formatClass(className))}</button>`;
      }).join('');
      if (resultClasses.has(excludedKey)) confidenceLegend.insertAdjacentHTML('beforeend',
        `<li><i style="--confidence-color:${nodataColor}" aria-hidden="true"></i>NoData / Excluded</li>`);
      resultControls.addEventListener('input', applyMapFilters);
      resultLegend.addEventListener('click', (event) => {
        const selected = event.target.closest('[data-map-legend-class]');
        if (!selected) return;
        legendClass = legendClass === selected.dataset.mapLegendClass ? '' : selected.dataset.mapLegendClass;
        for (const button of resultLegend.querySelectorAll('button')) button.setAttribute('aria-pressed', String(button.dataset.mapLegendClass === legendClass));
        applyMapFilters();
      });
    }
    if (selectedSource) {
      const sourceLayer = sourceImageLayer(selectedSource);
      if (sourceLayer) {
        root.querySelector('[data-map-imagery-option]').hidden = false;
        resultControls.hidden = false;
        sourceImageryToggle.addEventListener('change', () => {
          if (sourceImageryToggle.checked) sourceLayer.addTo(map);
          else sourceLayer.removeFrom(map);
        });
      }
    }
    const geoPreview = state.geoMapPreview;
    if (geoPreview && window.isValidMapLocation(geoPreview.location) && !entries.some((entry) => entry.id === geoPreview.recordId)) {
      const result = geoPreview.result;
      const color = result?.analysis_mode === 'multi_patch'
        ? window.landCoverColor(result.dominant_class)
        : result?.predicted_class ? window.landCoverColor(result.predicted_class) : '#60edff';
      let footprintLayer;
      if (geoPreview.geographicFootprint) {
        footprintLayer = L.geoJSON(geoPreview.geographicFootprint, {
          pane: 'classificationFootprints',
          style: {color, weight: 2.5, dashArray: '7 5', fillColor: color, fillOpacity: .12},
        }).addTo(map);
      }
      const resultLabel = result?.analysis_mode === 'multi_patch'
        ? `<p>Dominant patch class: ${window.escapeHTML(window.formatClass(result.dominant_class || '—'))}. Patch coverage is an estimate, not pixel-level segmentation.</p>`
        : result?.predicted_class
          ? `<p>${window.escapeHTML(window.formatClass(result.predicted_class))} · ${window.formatPercent(result.confidence)} confidence</p>`
          : '<p>Classify this image to add its prediction here.</p>';
      const georef = geoPreview.georeferencing || {};
      const previewPopup = `<div class="ph-map-record"><strong>${window.escapeHTML(geoPreview.filename || 'GeoTIFF image center')}</strong><p>${window.escapeHTML(geoPreview.locationSource === 'manual' ? 'Manually corrected center' : 'Location detected from GeoTIFF')}</p><p>${window.formatCoordinates(geoPreview.location)}</p>${georef.source_crs ? `<p>${window.escapeHTML(georef.source_crs)} · ${Number(georef.gsd_x_m).toFixed(2)} × ${Number(georef.gsd_y_m).toFixed(2)} m/pixel</p>` : ''}${resultLabel}<a class="ph-map-history-link" href="#analysis">Return to Land Analysis ${window.icon('arrow-up-right')}</a></div>`;
      L.marker([geoPreview.location.latitude, geoPreview.location.longitude], {
        icon: pinIcon(color, true), title: `${geoPreview.filename || 'GeoTIFF'} image center`, keyboard: true,
      }).addTo(map).bindPopup(previewPopup, {maxWidth: 320}).openPopup();
      const bounds = footprintLayer?.getBounds();
      if (geoPreview.manualPin) {
        const position = [geoPreview.manualPin.latitude, geoPreview.manualPin.longitude];
        L.marker(position, {icon: pinIcon('#ffc374'), title: 'Manual pin', alt: 'Manual pin', keyboard: true})
          .addTo(map).bindPopup(`Manual pin · ${window.formatCoordinates(geoPreview.manualPin)}<br>Image footprint uses GeoTIFF metadata.`);
        bounds?.extend(position);
      }
      if (bounds?.isValid()) map.fitBounds(bounds, {padding: [26, 26], maxZoom: 15, animate: false});
      else map.setView([geoPreview.location.latitude, geoPreview.location.longitude], 13, {animate: false});
    }
    map.on('click', (event) => {
      const point = event.latlng.wrap();
      selectLocation({latitude: Number(point.lat.toFixed(6)), longitude: Number(point.lng.toFixed(6))});
    });
    mapContainer.addEventListener('keydown', (event) => {
      if (event.target !== mapContainer || event.key !== 'Enter') return;
      event.preventDefault();
      const center = map.getCenter().wrap();
      selectLocation({latitude: Number(center.lat.toFixed(6)), longitude: Number(center.lng.toFixed(6))});
      form.elements.size.focus();
    });

    root.addEventListener('click', (event) => {
      const action = event.target.closest('[data-map-action]')?.dataset.mapAction;
      if (action === 'home') resetMap();
      if (action === 'world') map.fitWorld({animate: false});
      if (action === 'fit-selection' && selectionPolygon) map.fitBounds(selectionPolygon.getBounds(), {padding: [28, 28], maxZoom: 16});
      if (action === 'fit-results') {
        const hashTarget = window.location.hash.split('/')[1];
        const targetEntry = entries.find(({id}) => `pin-${encodeURIComponent(id)}` === hashTarget) ||
          entries.find(({id, dominant_class, predicted_class}) => imageFootprints.has(id) && (!markerClass || markerClass === (dominant_class || predicted_class)));
        const bounds = targetEntry && imageFootprints.get(targetEntry.id)?.getBounds();
        if (bounds?.isValid()) map.fitBounds(bounds, {padding: [26, 26], maxZoom: 16});
      }
      if (action === 'manual' && selection) {
        state.locationRequested = {...selection};
        state.sentinelRequest = null;
        window.location.hash = '#analysis';
      }
      if (action === 'fullscreen') {
        const frame = root.querySelector('.ph-map-frame');
        const fullscreenButton = root.querySelector('[data-map-action="fullscreen"]');
        const transition = document.fullscreenElement === frame ? document.exitFullscreen() : frame.requestFullscreen?.();
        transition?.then(() => fullscreenButton.setAttribute('aria-pressed', String(document.fullscreenElement === frame))).catch(() => {});
        frame.onfullscreenchange = () => fullscreenButton.setAttribute('aria-pressed', String(document.fullscreenElement === frame));
      }
      if (action === 'satellite' || action === 'street') selectBasemap(action);
      if (action === 'search') {
        const search = root.querySelector('.ph-map-search-row');
        search.hidden = !search.hidden;
        root.querySelector('[data-map-action="search"]').setAttribute('aria-expanded', String(!search.hidden));
        if (!search.hidden) search.querySelector('input').focus();
      }
      if (action === 'retry') {
        note.hidden = true;
        imagerySettings.hidden = true;
        if (basemap === 'satellite' && esri && basemaps.satellite === nasa) {
          map.removeLayer(nasa);
          basemaps.satellite = esri;
          updateBasemapSubtitle();
          esri.addTo(map);
        } else basemaps[basemap].redraw();
      }
    });
    window.bindPlaceSearch(root.querySelector('.ph-map-place-search'), (place) => {
      map.setView([place.latitude, place.longitude], 12, {animate: false});
      selectLocation(place);
    });

    if (target?.startsWith('pin-')) {
      const entry = entries.find(({id}) => `pin-${encodeURIComponent(id)}` === target);
      if (entry) {
        const footprint = imageFootprints.get(entry.id);
        if (footprint?.getBounds().isValid()) map.fitBounds(footprint.getBounds(), {padding: [24, 24], maxZoom: 15, animate: false});
        else map.setView([entry.location.latitude, entry.location.longitude], 12, {animate: false});
        markers.get(entry.id).openPopup();
      }
    }
    if (window.ResizeObserver) {
      mapObserver = new ResizeObserver(() => { if (mapContainer.isConnected) map.invalidateSize({debounceMoveend: true}); });
      mapObserver.observe(mapContainer);
    }
    root.querySelector('[data-map-filter]').addEventListener('change', (event) => {
      markerClass = event.target.value;
      applyMapFilters();
    });
  };
})();
