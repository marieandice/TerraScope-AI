(() => {
  const samplePath = 'assets/philippine-patches/Cropland.png';
  const scenePath = 'assets/satellite-scene.webp';
  const maxFileSize = 50 * 1024 * 1024;
  const escape = value => window.escapeHTML(value);
  const displayClass = name => window.formatClass(name);
  const percent = (value, digits = 1) => window.formatPercent(value, digits);
  const icon = name => window.icon(name);
  const dateLabel = value => window.formatDate(value);
  const confidence = window.terraConfidence;
  const excludedClass = '@excluded';
  const excludedColor = window.terraNoDataColor;
  const qualityReasons = {
    source_mask: 'GeoTIFF NoData or invalid-data mask', missing_source: 'Missing source pixels',
    cloud_or_shadow: 'Cloud, cirrus, or cloud shadow', other_quality: 'Other Sentinel-2 quality exclusions',
    transparency: 'Transparent or partially transparent pixels',
  };

  function excludedPatches(plan, predictions = []) {
    if (Array.isArray(plan.excluded_patches)) return plan.excluded_patches;
    if (!plan.omitted_nodata_patches || !predictions.length) return [];
    const used = new Set(predictions.map(({row, column}) => row * plan.grid_columns + column));
    const {width, height} = plan.patch_size_pixels;
    return Array.from({length: plan.grid_rows * plan.grid_columns}, (_, index) => {
      if (used.has(index)) return null;
      const row = Math.floor(index / plan.grid_columns), column = index % plan.grid_columns;
      return {row, column, x: column * width, y: row * height, width, height, status: 'unknown'};
    }).filter(Boolean);
  }

  function currentGrid(scan) {
    if (scan.result?.analysis_mode === 'multi_patch') return scan.result;
    if (scan.patchPlan?.excluded_patches?.length) return {...scan.patchPlan, patches: [], preview_data_url: scan.preview, quality_preview: true};
    return null;
  }

  const gridPatches = result => [...result.patches, ...excludedPatches(result.patch_plan || result, result.patches)];
  const patchCategory = patch => patch.status ? excludedClass : patch.predicted_class;

  function patchConfidenceRows(summary) {
    if (!summary) return [];
    const count = value => Number.isInteger(value) ? value.toLocaleString() : '—';
    return [
      ['Mean Patch Confidence', percent(summary.mean)],
      ['Median Patch Confidence', percent(summary.median)],
      ['Highest Patch Confidence', percent(summary.highest)],
      ['Lowest Patch Confidence', percent(summary.lowest)],
      ...(Number.isFinite(summary.standard_deviation) ? [['Confidence standard deviation', `${(summary.standard_deviation * 100).toFixed(1)} pp`]] : []),
      ['Patches meeting confidence cutoff', `${count(summary.meeting_threshold_count)} (${percent(summary.meeting_threshold_fraction)})`],
      ['Low-confidence patches', `${count(summary.low_confidence_count)} (${percent(summary.low_confidence_fraction)})`],
      ['Total valid classified patches', count(summary.valid_patch_count)],
      ['Excluded patches', count(summary.excluded_nodata_patches)],
    ];
  }

  window.patchConfidenceRows = patchConfidenceRows;

  function seriesColor(name) {
    const color = window.landCoverColor?.(name);
    return /^#[\da-f]{6}$/i.test(color || '') ? color : '#53e9fa';
  }

  function locationText(location) {
    if (!location) return '—';
    return location.label || window.formatCoordinates({latitude: Number(location.latitude), longitude: Number(location.longitude)});
  }

  function readLocation(scan) {
    if (scan.isSample) return null;
    const latitudeText = String(scan.locationDraft.latitude ?? '').trim();
    const longitudeText = String(scan.locationDraft.longitude ?? '').trim();
    const label = String(scan.locationDraft.label ?? '').trim();
    if (!latitudeText && !longitudeText && !label) return null;
    const decimal = /^[+-]?(?:\d+(?:\.\d*)?|\.\d+)$/;
    if (!decimal.test(latitudeText) || !decimal.test(longitudeText)) {
      throw new Error('Enter both latitude and longitude in decimal degrees.');
    }
    const latitude = Number(latitudeText);
    const longitude = Number(longitudeText);
    if (!window.isValidMapLocation({latitude, longitude})) {
      throw new Error('Enter a latitude from −90 to 90 and a longitude from −180 to 180.');
    }
    return label ? {latitude, longitude, label: label.slice(0, 160)} : {latitude, longitude};
  }

  function scannerTitle(symbol, title) {
    return `<h2 class="scanner-card-title">${icon(symbol)}<span>${title}</span></h2>`;
  }

  function modeLabel(mode) {
    return mode === 'multi_patch' ? 'Multi-Patch Analysis' : 'Single-Patch Analysis';
  }

  function renderPlan(scan, selected) {
    const plan = scan.patchPlan;
    if (!plan) return '<p class="scanner-mode-hint">TerraScope detects the image size and selects the analysis mode when you upload it.</p>';
    const georef = scan.georeferencing || {};
    const pixelSize = plan.patch_size_pixels;
    const footprint = plan.patch_ground_size_m;
    const rows = [
      ['Image dimensions', `${scan.width.toLocaleString()} × ${scan.height.toLocaleString()} px`],
      ['Detected mode', modeLabel(plan.analysis_mode)],
      ['Source patch size', `${pixelSize.width} × ${pixelSize.height} px`],
      ['Grid (rows × columns)', `${plan.grid_rows} × ${plan.grid_columns}`],
      ['Total full patches', plan.candidate_patch_count.toLocaleString()],
      [scan.result ? 'Classified patches' : 'Ready to classify', (scan.result?.patch_count ?? plan.patch_count)?.toLocaleString() ?? '—'],
      ['Excluded patches', plan.omitted_nodata_patches?.toLocaleString() ?? '—'],
      ['Valid coverage', `${percent(plan.coverage_fraction)} of image`],
      ['Spatial resolution', georef.scale_available ? `${Number(georef.gsd_x_m).toFixed(2)} × ${Number(georef.gsd_y_m).toFixed(2)} m/px` : 'Unavailable'],
      ['Patch footprint', footprint ? `${Number(footprint.width).toLocaleString()} × ${Number(footprint.height).toLocaleString()} m` : 'Unavailable'],
      ['Model', selected?.name || 'No model available'],
      ['Training domain', selected?.training_domain || '—'],
    ];
    if (Number.isFinite(selected?.input_size_pixels)) rows.push(['Model input size', `${selected.input_size_pixels} × ${selected.input_size_pixels} px`]);
    const omissions = [];
    if (!georef.scale_available || [georef.gsd_x_m, georef.gsd_y_m].some(value => Math.abs(value - 10) > .05)) {
      omissions.push('Training imagery is 10 m/pixel. Check the source scale before comparing this result with the model evaluation.');
    }
    if (plan.omitted_edge_pixels) {
      omissions.push(`${plan.omitted_right_pixels} px at the right and ${plan.omitted_bottom_pixels} px at the bottom are outside the full-patch grid.`);
    }
    const excluded = excludedPatches(plan, scan.result?.patches);
    if (excluded.length && excluded[0].status !== 'unknown') {
      const fullyInvalid = excluded.filter(patch => patch.status === 'fully_invalid').length;
      omissions.push(`${fullyInvalid.toLocaleString()} fully invalid · ${(excluded.length - fullyInvalid).toLocaleString()} partially invalid. Inference requires complete patches with all pixels valid.`);
      const described = new Set(excluded.flatMap(patch => Object.keys(patch.reason_counts || {})));
      const reasons = [...described].map(key => qualityReasons[key]).filter(Boolean);
      if (reasons.length) omissions.push(`Reasons include ${reasons.map(reason => reason.toLowerCase()).join(', ')}.`);
    }
    return `<section class="scanner-plan" aria-label="Detected analysis plan">
      <h3>${icon('layers')} Analysis plan</h3>
      <dl>${rows.map(([label, value]) => `<div><dt>${escape(label)}</dt><dd>${escape(value)}</dd></div>`).join('')}</dl>
      <p>${escape(plan.scale_note || '')}</p>
      ${omissions.length ? `<p class="scanner-plan-warning">${escape(omissions.join(' '))}</p>` : ''}
      ${plan.validation_error ? `<p class="scanner-plan-warning" role="alert">${escape(plan.validation_error)}</p>` : ''}
    </section>`;
  }

  function processingStage(busy) {
    if (busy === 'acquire') return ['Retrieving Sentinel-2 imagery', 'Searching the selected dates for imagery over your analysis area.'];
    if (busy === 'prepare') return ['Preparing the image preview', 'Uploading the image to read its scale, dimensions, and usable patches.'];
    if (busy === 'predict') return ['Classifying patches', 'Running inference and calculating coverage from the valid patches.'];
    return ['Opening image', 'Reading the selected image.'];
  }

  function alternatePredictions(prediction) {
    return (prediction.probabilities || []).filter(score => score.class_name !== prediction.predicted_class).slice(0, 3);
  }

  function ambiguityMessage(prediction) {
    const [best, runnerUp] = prediction.probabilities || [];
    if (!runnerUp || best.confidence - runnerUp.confidence >= .10) return '';
    return '<p class="scanner-patch-basis">Ambiguous prediction · The top two scores are within 10 percentage points.</p>';
  }

  function renderPreview(scan) {
    const { file, preview, busy } = scan;
    const result = scan.result;
    const grid = currentGrid(scan);
    if (grid) return renderMultiPatchView(scan, grid);
    const phase = processingStage(busy);
    const source = escape(preview || scenePath);
    const previewClass = file ? 'scanner-image scanner-image--upload' : 'scanner-image';
    return `
      <div class="scanner-comparison${result ? '' : ' scanner-comparison--single'}">
        <div class="scanner-frame scanner-dropzone" data-dropzone>
          ${file || preview ? `<img class="${previewClass}" alt="Uploaded satellite image" src="${source}"><span class="scanner-image-tag">Original image</span>` : `
            <button class="scanner-drop-prompt" type="button" data-upload ${busy ? 'disabled' : ''}>
              ${icon('image-up')}<span><strong>Drop a satellite image here</strong><small>or select a file to begin</small></span>
            </button>`}
          ${busy ? `<div class="scanner-preview-empty" role="status"><span class="scanner-preview-icon is-spinning">${icon('loader-circle')}</span><strong>${phase[0]}</strong><small>${phase[1]}</small></div>` : ''}
        </div>
        ${result ? `
        <span class="scanner-compare-arrow" aria-hidden="true">${icon('arrow-right')}</span>
        <div class="scanner-frame scanner-frame--result is-complete">
          <img class="${previewClass}" alt="Satellite image for the classification result" src="${source}">
          <span class="scanner-image-tag scanner-image-tag--result">Single-patch result</span>
            <div class="scanner-result-label" style="--scanner-series:${seriesColor(result.predicted_class)}">${icon('scan-line')}<span><small>Predicted land cover</small><strong>${escape(displayClass(result.predicted_class))}</strong></span>
            <b>${escape(percent(confidence.score(result)))}</b></div>
        </div>` : ''}
      </div>`;
  }

  function renderPatchDetails(result, patch) {
    if (!patch) return '<p class="quiet">Select a patch to inspect its result.</p>';
    const coordinates = patch.geographic_center;
    const scores = alternatePredictions(patch);
    const level = confidence.level(confidence.score(patch));
    const thumbnail = `--patch-thumb-width:${100 * result.width / patch.width}%;--patch-thumb-height:${100 * result.height / patch.height}%;--patch-thumb-x:${-100 * patch.x / patch.width}%;--patch-thumb-y:${-100 * patch.y / patch.height}%;--patch-thumb-ratio:${patch.width} / ${patch.height}`;
    if (patch.status) {
      const status = {fully_invalid: 'Fully invalid', partially_invalid: 'Partially invalid', unknown: 'Exclusion details unavailable'}[patch.status];
      const counts = Object.entries(patch.reason_counts || {}).filter(([key]) => Object.hasOwn(qualityReasons, key));
      return `<div class="scanner-inspect-intro"><div class="scanner-patch-thumbnail" style="${thumbnail}"><img src="${escape(result.preview_data_url)}" alt="Source image cropped to the excluded patch"></div>
        <div><h3>Patch R${patch.row + 1}C${patch.column + 1}</h3><p><strong>NoData / Excluded</strong> · ${status}</p></div></div>
        ${Number.isFinite(patch.invalid_pixels) ? `<dl class="scanner-inspect-meta"><div><dt>Valid pixels</dt><dd>${patch.valid_pixels.toLocaleString()} (${percent(patch.valid_pixels / (patch.width * patch.height))})</dd></div><div><dt>Invalid pixels</dt><dd>${patch.invalid_pixels.toLocaleString()}</dd></div>${counts.map(([key, count]) => `<div><dt>${qualityReasons[key]}</dt><dd>${count.toLocaleString()} pixels</dd></div>`).join('')}</dl>` : ''}
        <p class="scanner-patch-basis">No prediction was made for this patch.</p>`;
    }
    const area = Number.isFinite(patch.estimated_area_m2)
      ? `${Math.round(patch.estimated_area_m2).toLocaleString()} m²`
      : 'Unavailable';
    return `<div class="scanner-inspect-intro">
      <div class="scanner-patch-thumbnail" style="${thumbnail}"><img src="${escape(result.preview_data_url)}" alt="Source image cropped to the selected patch"></div>
      <div><h3>Patch R${patch.row + 1}C${patch.column + 1}</h3>
      <p><strong>${escape(displayClass(patch.predicted_class))}</strong>${level ? ` · ${escape(level.label)}` : ''}</p>
      ${patch.uncertain ? '<span class="scanner-low-confidence">Low confidence</span>' : ''}</div>
    </div>
    <dl class="scanner-inspect-meta">
      <div><dt>Source pixels</dt><dd>${patch.width} × ${patch.height} px</dd></div>
      <div><dt>Center</dt><dd>${coordinates ? escape(window.formatCoordinates(coordinates)) : 'Unavailable'}</dd></div>
      <div><dt>Estimated area</dt><dd>${area}</dd></div>
      <div><dt>Model</dt><dd>${escape(result.model_name)}</dd></div>
      <div><dt>Original confidence</dt><dd>${escape(percent(confidence.score(patch)))}</dd></div>
    </dl>
    ${ambiguityMessage(patch)}
    ${scores.length ? `<details open><summary>Top alternative classes</summary><ul class="scanner-inspect-scores">${scores.map(score =>
      `<li><span>${escape(displayClass(score.class_name))}</span><strong>${escape(percent(score.confidence))}</strong></li>`).join('')}</ul><p class="scanner-patch-basis">Competing predictions for the same patch.</p></details>` : ''}`;
  }

  function renderMultiPatchView(scan, result) {
    const patches = gridPatches(result);
    const hasExcluded = patches.some(patch => patch.status);
    const view = scan.patchView;
    const heatmap = view === 'heatmap';
    const choices = [
      ['original', 'Original image'], ['grid', 'Classification grid'], ['heatmap', 'Confidence heatmap'], ['compare', 'Side by side'],
    ].filter(([mode]) => !result.quality_preview || mode !== 'heatmap');
    const image = escape(result.preview_data_url);
    const original = `<figure class="scanner-grid-figure"><img src="${image}" alt="Original satellite image"><figcaption>Original image</figcaption></figure>`;
    const grid = `<figure class="scanner-grid-figure"><div class="scanner-interactive-grid${scan.patchBoundaries ? '' : ' hide-boundaries'}" data-interactive-grid
      style="--patch-opacity:${scan.patchOpacity / 100};--image-ratio:${result.width / result.height};aspect-ratio:${result.width} / ${result.height}">
      <img src="${image}" alt="Satellite source for the classification grid">
      <div class="scanner-patch-cells" role="group" aria-label="Classification patches. Use arrow keys to move between patches.">
        ${patches.map((patch, index) => {
          const active = index === scan.patchIndex;
          const muted = !heatmap && scan.patchFilter && scan.patchFilter !== patchCategory(patch);
          const score = confidence.score(patch);
          const level = confidence.level(score);
          const color = patch.status ? excludedColor : heatmap ? (level?.color || 'transparent') : seriesColor(patch.predicted_class);
          const category = level ? `, ${level.label}` : '';
          const label = `Row ${patch.row + 1}, column ${patch.column + 1}. ${patch.status ? 'NoData / Excluded' : `${displayClass(patch.predicted_class)}, ${percent(score)} original confidence${category}`}`;
          return `<button type="button" class="scanner-grid-cell${patch.status ? ' is-excluded' : ''}${patch.uncertain ? ' is-uncertain' : ''}${muted ? ' is-muted' : ''}"
            data-patch-index="${index}" aria-pressed="${active}" tabindex="${active ? '0' : '-1'}" aria-label="${escape(label)}" title="${escape(label)}"
            style="--patch-color:${color};left:${patch.x / result.width * 100}%;top:${patch.y / result.height * 100}%;width:${patch.width / result.width * 100}%;height:${patch.height / result.height * 100}%"></button>`;
        }).join('')}
      </div></div><figcaption>${result.quality_preview ? 'Select a gray patch to inspect its exclusion.' : `${heatmap ? 'Original Confidence.' : 'Select a patch to inspect its result.'} Gold outlines mark low-confidence patches.`}</figcaption></figure>`;
    const panels = view === 'compare' ? original + grid : view === 'original' ? original : grid;
    const categories = (result.class_distribution || []).map(item => [item.class_name, displayClass(item.class_name), seriesColor(item.class_name)]);
    if (hasExcluded) categories.push([excludedClass, 'NoData / Excluded', excludedColor]);
    const legend = categories.map(([id, label, color]) =>
      `<button type="button" data-patch-filter="${escape(id)}" aria-pressed="${scan.patchFilter === id}" class="scanner-class-key">
        <i style="--patch-color:${color}" aria-hidden="true"></i>${escape(label)}
      </button>`).join('');
    return `<div class="scanner-multipatch-view" data-dropzone>
      <div class="scanner-patch-view-tabs" role="group" aria-label="Multi-patch image view">${choices.map(([key, label]) =>
        `<button type="button" data-patch-view="${key}" aria-pressed="${view === key}">${label}</button>`).join('')}</div>
      ${view !== 'original' ? `<div class="scanner-grid-tools">
        <label>Overlay opacity <input data-patch-opacity type="range" min="0" max="100" value="${scan.patchOpacity}"><output data-opacity-value>${scan.patchOpacity}%</output></label>
        <label><input data-patch-boundaries type="checkbox" ${scan.patchBoundaries ? 'checked' : ''}> Patch boundaries</label>
      </div>
      ${heatmap ? `<ul class="scanner-confidence-legend" aria-label="Confidence levels">${confidence.levels.map(level => `<li><i style="--confidence-color:${level.color}" aria-hidden="true"></i>${level.label} · ${escape(level.range)}</li>`).join('')}${hasExcluded ? `<li><i style="--confidence-color:${excludedColor}" aria-hidden="true"></i>NoData / Excluded</li>` : ''}</ul>` : `<div class="scanner-grid-legend" role="group" aria-label="Highlight patch category">
        <button type="button" data-patch-filter="" aria-pressed="${!scan.patchFilter}" class="scanner-class-key">All classes</button>${legend}
      </div>`}` : ''}
      <div class="${view === 'compare' ? 'scanner-patch-comparison' : ''}">${panels}</div>
      ${view !== 'original' ? `<section class="scanner-patch-inspector" data-patch-inspector aria-label="Selected patch" aria-live="polite">${renderPatchDetails(result, patches[scan.patchIndex])}</section>` : ''}
      <p class="scanner-patch-grid-disclaimer">Confidence and class distribution use valid classified patches only. Gray cells were excluded. Image edges outside the full-patch grid are left untinted.</p>
    </div>`;
  }

  function renderLocation(scan) {
    const {latitude, longitude, label} = scan.isSample ? {} : scan.locationDraft;
    const hasError = Boolean(scan.locationError);
    const georef = scan.georeferencing || {};
    const geotiff = Boolean(scan.file && /\.tiff?$/i.test(scan.file.name));
    const detected = Boolean(georef.coordinates_available && Number.isFinite(georef.center_latitude) && Number.isFinite(georef.center_longitude));
    const savedMapResult = scan.result?.id && !scan.locationChanged;
    const mapHref = savedMapResult ? `#dashboard/pin-${encodeURIComponent(scan.result.id)}` : '#dashboard/map';
    const locationSource = scan.locationSource === 'geotiff' ? 'GeoTIFF metadata' : scan.locationSource === 'manual' ? 'Manual input' : 'Not set';
    const locationStatus = scan.locationStatus || (geotiff ? georef.status : scan.file ? 'Location is optional; select one manually if needed.' : 'Upload a georeferenced GeoTIFF to detect its location automatically.');
    const metadata = geotiff ? `<dl class="scanner-geotiff-metadata"><div><dt>Pin source</dt><dd data-location-source>${escape(locationSource)}</dd></div><div><dt>Image footprint</dt><dd>${detected ? 'Embedded GeoTIFF coordinates' : 'Unavailable'}</dd></div><div><dt>CRS</dt><dd>${escape(georef.source_crs || 'Unavailable')}</dd></div><div><dt>Ground resolution</dt><dd>${georef.scale_available ? `${Number(georef.gsd_x_m).toFixed(2)} × ${Number(georef.gsd_y_m).toFixed(2)} m/pixel` : 'Unavailable'}</dd></div><div><dt>Image size</dt><dd>${Number(georef.width || scan.width).toLocaleString()} × ${Number(georef.height || scan.height).toLocaleString()} px</dd></div></dl>` : '';
    return `
      <fieldset class="scanner-location" ${scan.isSample || scan.busy ? 'disabled' : ''}>
        <legend>${icon('map-pin')} Satellite Image Location <small>Optional</small></legend>
        <div class="scanner-geotiff-status ${detected ? 'is-detected' : ''}" role="status"><strong data-location-status>${escape(locationStatus)}</strong>${metadata}${detected ? `<button class="scanner-text-button" type="button" data-reset-geotiff-location ${scan.locationManuallyEdited ? '' : 'hidden'}>Reset to GeoTIFF coordinates</button>` : ''}</div>
        <div class="place-search scanner-place-search">
          <label for="scanner-place-query">Find a Philippine place</label>
          <input id="scanner-place-query" data-place-search role="combobox" aria-autocomplete="list" aria-expanded="false" aria-controls="scanner-place-options" aria-describedby="scanner-place-status" placeholder="Start typing a city, municipality, or province…" value="${escape(scan.placeQuery || '')}" autocomplete="off">
          <ul class="place-options" id="scanner-place-options" role="listbox" aria-label="Philippine place suggestions" hidden></ul>
          <small class="place-search-hint" id="scanner-place-status" data-place-status role="status">Select a suggestion to fill its coordinates.</small>
        </div>
        <div class="scanner-location-fields">
          <label>Latitude<input type="text" inputmode="decimal" data-location="latitude" placeholder="14.5995" value="${escape(latitude)}" aria-describedby="scanner-location-hint scanner-location-error" aria-invalid="${hasError}"></label>
          <label>Longitude<input type="text" inputmode="decimal" data-location="longitude" placeholder="120.9842" value="${escape(longitude)}" aria-describedby="scanner-location-hint scanner-location-error" aria-invalid="${hasError}"></label>
          <label class="scanner-location-name">Location label<input type="text" data-location="label" maxlength="160" placeholder="e.g. Metro Manila" value="${escape(label)}"></label>
          <button class="scanner-remove-button" type="button" data-clear-location aria-label="Clear map location" title="Clear map location">${icon('x')}</button>
        </div>
        <p id="scanner-location-hint">${scan.isSample ? 'Map locations are available for your own satellite imagery.' : 'Suggestions use the place center. Refine the coordinates or choose the exact image location on the world map.'}</p>
        <p id="scanner-location-error" class="scanner-location-error" role="alert" ${hasError ? '' : 'hidden'}>${escape(scan.locationError)}</p>
        <a class="scanner-text-button scanner-location-map-link" href="${mapHref}">${icon('map-pin')} ${savedMapResult ? 'View saved image on map' : detected ? 'View image footprint on map' : latitude || longitude ? 'View selected location on map' : 'Choose a location on the map'} ${icon('arrow-up-right')}</a>
        <span class="place-source">Place names by <a href="https://www.geonames.org/" target="_blank" rel="noopener">GeoNames</a> · CC BY 4.0</span>
      </fieldset>`;
  }

  function renderWorkflow(scan) {
    let selectedLocation;
    try { selectedLocation = readLocation(scan); } catch { selectedLocation = null; }
    const hasLocation = Boolean(selectedLocation);
    const steps = [
      ['Select location', hasLocation],
      ['Upload image', Boolean(scan.file)],
      ['Run prediction', Boolean(scan.result)],
      [scan.result?.session_only ? 'Tab-only record' : 'Saved record', Boolean(scan.result?.id)],
    ];
    const progress = `<ol class="scanner-workflow" aria-label="Classification workflow">${steps.map(([label, done], index) => `<li class="${done ? 'is-complete' : ''}"><span aria-hidden="true">${done ? icon('check') : index + 1}</span>${label}<span class="sr-only">${done ? ' complete' : ''}</span></li>`).join('')}</ol>`;
    if (scan.result?.id) {
      const mapped = Boolean(scan.result.location);
      if (scan.result.session_only) {
        const message = scan.historyWarning || 'This result is available until you reload or close this tab.';
        return `${progress}<div class="scanner-save-state" role="status">${icon('history')}<div><strong>Classification kept in this tab only</strong><p>${escape(message)}</p></div>
          <div class="scanner-save-actions"><a class="button" href="#history/entry-${encodeURIComponent(scan.result.id)}">${icon('history')} View Analysis History</a><a class="button button-primary" href="#dashboard/map">${icon('crosshair')} Analyze another location</a></div></div>`;
      }
      return `${progress}<div class="scanner-save-state" role="status">${icon('circle-check')}<div><strong>${mapped ? 'Classification saved as a map pin' : 'Classification saved to History'}</strong><p>${mapped ? `${escape(locationText(scan.result.location))} · ${escape(dateLabel(scan.result.timestamp))}` : 'You can revisit this result in Analysis History.'}</p></div>
        <div class="scanner-save-actions"><a class="button" href="${mapped ? `#dashboard/pin-${encodeURIComponent(scan.result.id)}` : `#history/entry-${encodeURIComponent(scan.result.id)}`}">${icon(mapped ? 'map-pin' : 'history')}${mapped ? 'View saved map pin' : 'View saved result'}</a><a class="button button-primary" href="#dashboard/map">${icon('crosshair')} Analyze another location</a></div></div>`;
    }
    if (hasLocation) {
      return `${progress}<div class="scanner-selected-location">${icon('map-pin')}<span><strong>Selected image location</strong><small>${escape(locationText(selectedLocation))}</small></span><a class="scanner-text-button" href="#dashboard/map">Change location ${icon('arrow-up-right')}</a></div>`;
    }
    return progress;
  }

  function renderWorkspace(scan, state, selected, models) {
    const busy = Boolean(scan.busy);
    const unavailable = selected && !selected.available;
    const filename = scan.file ? escape(scan.file.name) : 'No image selected';
    const imageSize = scan.width && scan.height ? `${scan.width} × ${scan.height} px` : 'Ready for an upload';
    const options = models.map(model => {
      const name = model.architecture === 'ensemble' ? 'Ensemble' : model.name;
      const score = Number.isFinite(model.accuracy) ? ` · ${percent(model.accuracy, 2)} ${model.geographic_groups ? 'Philippine' : 'EuroSAT'} test` : '';
      const label = `${name}${score}${model.available ? model.id === state.defaultModel ? ' (default)' : '' : ' (unavailable)'}`;
      return `<option value="${escape(model.id)}" ${model === selected ? 'selected' : ''} ${model.available ? '' : 'disabled'}
        title="${escape(model.reason || model.name)}">${escape(label)}</option>`;
    }).join('');
    return `
      <article class="panel scanner-workspace">
        <div class="scanner-workspace-header">
          <div class="scanner-workspace-caption">
            <span class="scanner-tile-icon">${icon('image-up')}</span>
            <div><h2>Analysis Controls</h2><p>JPG, PNG or GeoTIFF up to 50 MB</p></div>
          </div>
          <button class="button scanner-upload-button" type="button" data-upload ${busy ? 'disabled' : ''}>
            ${icon('upload')}<span>${scan.file ? 'Replace Image' : 'Upload Image'}</span>
          </button>
          <input type="file" accept=".jpg,.jpeg,.png,.tif,.tiff,image/jpeg,image/png,image/tiff" data-file hidden>
        </div>
        <div class="scanner-controls">
          <div class="scanner-file-context">
            <span class="scanner-file-icon">${icon('file-image')}</span>
            <span class="scanner-file-meta"><strong title="${filename}">${filename}</strong><small>${imageSize}</small></span>
            ${scan.file ? `<button class="scanner-remove-button" type="button" data-remove ${busy ? 'disabled' : ''} aria-label="Remove image" title="Remove image">${icon('x')}</button>` : ''}
          </div>
          <div class="scanner-model-field">
            <label for="scanner-model">AI model</label>
            <span class="scanner-select-wrap"><select id="scanner-model" data-model ${busy || !models.some(model => model.available) ? 'disabled' : ''}>
              ${selected ? '' : '<option value="">No model available</option>'}${options}
            </select>${icon('chevron-down')}</span>
          </div>
        </div>
        ${renderPlan(scan, selected)}
        ${unavailable || !models.some(model => model.available) ? `<div class="scanner-model-note" role="status">${icon('info')}<span>${unavailable ? `${escape(selected.name)} is unavailable. Choose another model or reconnect.` : 'The scanner cannot reach an available model.'}</span><button class="scanner-text-button" type="button" data-retry-models ${busy ? 'disabled' : ''}>Reconnect</button></div>` : ''}
        ${renderActions(scan, selected)}
        ${scan.error ? `<p class="scanner-error" role="alert">${icon('circle-alert')}<span>${escape(scan.error)}${scan.result ? ' Your previous result is still displayed.' : ''}</span></p>` : ''}
        ${scan.retryMap && scan.error && !busy ? '<button class="button" type="button" data-retry-map>Retry map analysis</button>' : ''}
        ${scan.sourceRequest && scan.sourceProvenance?.scene_id && scan.patchPlan?.omitted_nodata_patches && !busy ? '<button class="button" type="button" data-alternative-scene>Find a clearer observation</button>' : ''}
        ${renderLocation(scan)}
      </article>`;
  }

  function renderConfidence(result) {
    if (result?.analysis_mode === 'multi_patch') {
      const rows = patchConfidenceRows(result.confidence_summary);
      const grid = `${Number(result.grid_rows)} × ${Number(result.grid_columns)} grid`;
      const renderMetrics = metrics => metrics.map(([label, value]) => `<div><dt>${escape(label)}</dt><dd>${escape(value)}</dd></div>`).join('');
      return `<article class="panel scanner-confidence">
        <div class="scanner-card-heading">
          ${scannerTitle('target', 'Classification Confidence Summary')}
          <details class="scanner-confidence-help">
            <summary aria-label="About patch confidence">${icon('info')}</summary>
            <p>${confidence.explanation} The mean gives every valid patch equal weight, including low-confidence patches.</p>
          </details>
        </div>
        ${rows.length ? `
          <dl class="scanner-confidence-scores">${renderMetrics(rows.slice(0, 4))}</dl>
          <dl class="scanner-confidence-counts">${renderMetrics(rows.slice(4))}</dl>
        ` : `<p class="scanner-patch-basis">${Number(result.patch_count).toLocaleString()} patches classified. Confidence summary unavailable.</p>`}
        <p class="scanner-patch-basis">${escape(grid)} · ${escape(result.scale_note || '')}</p>
      </article>`;
    }
    const label = result ? displayClass(result.predicted_class) : '';
    const activeScore = confidence.score(result);
    const score = escape(percent(activeScore));
    const progress = Number.isFinite(activeScore) ? Math.min(100, Math.max(0, activeScore * 100)) : 0;
    const level = confidence.level(activeScore);
    return `
      <article class="panel scanner-confidence">
        <div class="scanner-card-heading">
          ${scannerTitle('target', 'Classification Confidence')}
          ${result ? `<details class="scanner-confidence-help"><summary aria-label="About prediction confidence">${icon('info')}</summary><p>${confidence.explanation}</p></details>` : ''}
        </div>
        ${result ? `<div class="scanner-confidence-body">
          <div class="scanner-gauge" style="--scanner-confidence: ${progress}%" role="img" aria-label="Original confidence ${score}">
            <div><strong>${score}</strong><small>Original confidence</small></div>
          </div>
          <div class="scanner-confidence-text">
            <span class="scanner-confidence-caption">Top class for this patch</span>
            <strong>${escape(label)}</strong>
            ${ambiguityMessage(result)}
            ${result.patches?.[0]?.uncertain ? '<p class="scanner-low-confidence">Low confidence</p>' : ''}
            ${level ? `<p title="${confidence.levelExplanation}">Confidence level · ${level.label}</p>` : ''}
          </div>
        </div>` : `<div class="scanner-confidence-empty">${icon('target')}<strong>Ready for your first prediction</strong><p>Upload an image and run analysis to see its predicted class and confidence.</p></div>`}
      </article>`;
  }

  function renderConfidenceChart(result) {
    if (result?.analysis_mode !== 'multi_patch') return '';
    const rows = confidence.distribution(result.patches);
    if (!rows.length) return '';
    const counted = rows.reduce((total, row) => total + row.count, 0);
    return `<article class="panel scanner-confidence-distribution">
      ${scannerTitle('chart-no-axes-column', 'Patch Confidence Distribution')}
      <p class="scanner-patch-basis">Original confidence · ${counted.toLocaleString()} ${counted === 1 ? 'patch' : 'patches'}</p>
      <ol class="scanner-scores">${rows.map(({color, label, range, count, fraction}) => `<li style="--scanner-series:${color}"><div><span>${label} <small>${escape(range)}</small></span><strong>${count.toLocaleString()} · ${escape(percent(fraction))}</strong></div><span class="scanner-score-track" aria-hidden="true"><span style="width:${fraction * 100}%"></span></span></li>`).join('')}</ol>
      <p class="scanner-patch-basis">${confidence.levelExplanation}</p>
    </article>`;
  }

  function renderBreakdown(result) {
    if (result?.analysis_mode === 'multi_patch') {
      const rows = (result.class_distribution || []).map(item => {
        const patchShare = item.patch_count / result.patch_count;
        const width = patchShare * 100;
        const area = Number.isFinite(item.estimated_area_m2) ? ` · ≈ ${item.estimated_area_m2 >= 1_000_000 ? `${(item.estimated_area_m2 / 1_000_000).toFixed(2)} km²` : `${Math.round(item.estimated_area_m2).toLocaleString()} m²`}` : '';
        const mean = Number.isFinite(item.mean_confidence) ? `<p class="scanner-class-mean">Mean original confidence <strong>${escape(percent(item.mean_confidence))}</strong></p>` : '';
        return `<li style="--scanner-series:${seriesColor(item.class_name)}"><div><span>${escape(displayClass(item.class_name))} <small>${Number(item.patch_count).toLocaleString()} ${item.patch_count === 1 ? 'patch' : 'patches'}</small></span><strong>${escape(percent(patchShare))}${area}</strong></div><span class="scanner-score-track"><span style="width:${width}%"></span></span>${mean}</li>`;
      }).join('');
      const uncertainCount = result.confidence_summary?.low_confidence_count ?? result.uncertain_patch_count;
      const uncertain = (result.patches || []).filter(patch => patch.uncertain).slice(0, 20);
      const georeferencedPatches = (result.patches || []).filter(patch => patch.geographic_center && patch.geographic_footprint?.coordinates?.[0]);
      const geoDetails = georeferencedPatches.length ? `<details class="scanner-geographic-patches"><summary>Geographic patch footprints · ${georeferencedPatches.length}</summary><p>WGS84 coordinates in latitude, longitude order. Each patch lists its center and four footprint corners.</p><ol class="panel-scroll" aria-label="Patch footprint coordinates" tabindex="0">${georeferencedPatches.map(patch => {
        const center = patch.geographic_center;
        const corners = patch.geographic_footprint.coordinates[0].slice(0, 4).map(([longitude, latitude]) => `${Number(latitude).toFixed(5)}, ${Number(longitude).toFixed(5)}`).join(' · ');
        return `<li><strong>Row ${patch.row + 1}, column ${patch.column + 1} · ${escape(displayClass(patch.predicted_class))} · ${escape(percent(confidence.score(patch)))}</strong><small>Center ${Number(center.latitude).toFixed(5)}, ${Number(center.longitude).toFixed(5)}</small><small>Footprint corners ${escape(corners)}</small></li>`;
      }).join('')}</ol></details>` : '';
      return `<article class="panel scanner-breakdown scanner-patch-distribution"><div class="scanner-card-heading">${scannerTitle('chart-no-axes-column', 'Primary Classes by Patch')}<span class="scanner-count">${Number(result.patch_count).toLocaleString()} patches</span></div><p class="scanner-patch-basis">Share of valid patches assigned to each primary class. Any areas shown are coarse estimates from patch footprints.</p>${rows ? `<ol class="scanner-scores">${rows}</ol>` : '<p class="quiet">No class coverage returned.</p>'}<p class="scanner-patch-basis">${escape(result.area_note || '')}</p>${geoDetails}${uncertain.length ? `<details class="scanner-uncertain-list"><summary>${Number(uncertainCount).toLocaleString()} low-confidence patches</summary><p>Patch confidence is the model’s top class score for that patch. Showing up to 20 patches.</p><ul class="panel-scroll" aria-label="Low-confidence patches" tabindex="0">${uncertain.map(patch => `<li>Row ${patch.row + 1}, column ${patch.column + 1} · ${escape(displayClass(patch.predicted_class))} · ${escape(percent(confidence.score(patch)))}</li>`).join('')}</ul></details>` : ''}</article>`;
    }
    const rows = result ? alternatePredictions(result) : [];
    return `
      <article class="panel scanner-breakdown">
        <div class="scanner-card-heading">
          ${scannerTitle('chart-no-axes-column', 'Top Three Alternative Classes')}
          ${result ? '<span class="scanner-count">Original confidence</span>' : ''}
        </div>
        ${result ? `
          <ol class="scanner-scores">${rows.map(row => {
            const width = Math.min(100, Math.max(0, Number(row.confidence) * 100));
            return `<li style="--scanner-series:${seriesColor(row.class_name)}"><div><span>${escape(displayClass(row.class_name))}</span><strong>${escape(percent(row.confidence))}</strong></div><span class="scanner-score-track"><span style="width:${width}%"></span></span></li>`;
          }).join('')}</ol>
        ` : `
          <div class="scanner-breakdown-empty">
            ${icon('layers')}<strong>Class scores will appear here</strong><p>Analyze a satellite patch to see scores for the selected model’s land-cover classes.</p>
          </div>`}
        ${result ? `<p class="scanner-probability-note">These scores are for competing classifications of the entire patch. They give no estimate of the area covered by a class.</p>` : ''}
      </article>`;
  }

  function renderActions(scan, selected) {
    const busy = Boolean(scan.busy);
    const analyzing = scan.busy === 'predict';
    return `
      <div class="scanner-actions">
        <button class="button button-primary scanner-analyze ${analyzing ? 'is-running' : ''}" type="button" data-analyze ${!scan.file || !scan.patchPlan || scan.patchPlan.validation_error || !selected?.available || busy ? 'disabled' : ''}>
          ${icon(analyzing ? 'loader-circle' : 'sparkles')}<span>${analyzing ? 'Analyzing Image…' : scan.patchPlan ? 'Run ' + modeLabel(scan.patchPlan.analysis_mode) : 'Analyze Satellite Image'}</span>${analyzing ? '' : icon('arrow-right')}
        </button>
        <div class="scanner-action-row">
          <button class="button scanner-action" type="button" data-sample ${busy ? 'disabled' : ''}>${icon('image')}<span>Use Sample</span></button>
          ${scan.result && !busy ? `<details class="scanner-export">
            <summary class="button scanner-action">${icon('download')}<span>Export Result</span>${icon('chevron-down')}</summary>
            <div class="panel scanner-export-options">
              <button class="button" type="button" data-export="pdf">Download PDF Report</button>
              <button class="button" type="button" data-export="json">Export JSON</button>
              ${scan.result.patches?.some(patch => patch.geographic_footprint) ? '<button class="button" type="button" data-export="geojson">Export GeoJSON</button>' : ''}
            </div></details>` : `<button class="button scanner-action" type="button" disabled>${icon('download')}<span>Export Result</span></button>`}
        </div>
      </div>`;
  }

  function renderRecent(history) {
    return `
      <article class="panel scanner-recent">
        <div class="scanner-card-heading">
          ${scannerTitle('history', 'Recent Analyses')}
          <a class="scanner-text-button" href="#history">View history ${icon('arrow-right')}</a>
        </div>
        ${history.length ? `
          <ul class="scanner-recent-list">${history.slice(0, 3).map(entry => {
            const thumbnail = /^data:image\/(?:jpeg|png|webp);base64,/.test(entry.thumbnail || '') ? entry.thumbnail : '';
            return `
              <li>
                ${thumbnail ? `<img src="${escape(thumbnail)}" alt="">` : `<span class="scanner-recent-placeholder">${icon('image')}</span>`}
                <span class="scanner-recent-name"><strong title="${escape(entry.filename)}">${escape(entry.filename)}</strong><small>${escape(dateLabel(entry.timestamp))}</small></span>
                <span class="scanner-recent-kind" style="--scanner-series:${entry.analysis_mode === 'multi_patch' ? '#53e9fa' : seriesColor(entry.predicted_class)}">${entry.analysis_mode === 'multi_patch' ? 'Multi-patch' : escape(displayClass(entry.predicted_class))}</span>
              </li>`;
          }).join('')}</ul>` : `
          <div class="scanner-recent-empty">${icon('layers')}<span>Completed analyses appear here.</span></div>`}
      </article>`;
  }

  function renderDetails(scan, selected) {
    const result = scan.result;
    const plan = result?.patch_plan || scan.patchPlan;
    const georef = scan.georeferencing;
    const dimensions = result ? `${result.width} × ${result.height} px` : scan.width ? `${scan.width} × ${scan.height} px` : '—';
    const source = scan.sourceProvenance;
    const dateRange = source?.scene_date_min && source?.scene_date_max
      ? source.scene_date_min === source.scene_date_max ? source.scene_date_min : `${source.scene_date_min} – ${source.scene_date_max}`
      : '—';
    const fields = [
      ['file-image', 'File name', result?.filename || scan.file?.name || '—'],
      ['calendar-days', 'Analyzed', result ? dateLabel(result.timestamp) : '—'],
      ['maximize', 'Image size', dimensions],
      ['clock', 'Inference time', result ? `${Math.round(result.inference_ms).toLocaleString()} ms` : '—'],
      ['cpu', 'AI model', result?.model_name || selected?.name || '—'],
      ['map-pin', 'Location', locationText(result?.location)]
    ];
    if (result?.location) fields.push(['map-pin', 'Coordinates', window.formatCoordinates(result.location)]);
    if (source) {
      fields.push(['satellite', 'Imagery source', source.collection || 'Sentinel-2']);
      fields.push(['calendar-days', 'Acquisition date', dateRange]);
    }
    if (plan) {
      fields.push(['maximize', 'Source patch', `${plan.patch_size_pixels.width} × ${plan.patch_size_pixels.height} px`]);
      fields.push(['layers', 'Patch grid', `${plan.grid_rows} × ${plan.grid_columns} · ${plan.patch_count ?? '—'} valid`]);
    }
    if (georef?.scale_available) {
      fields.push(['maximize', 'Resolution', `${georef.gsd_x_m.toFixed(2)} × ${georef.gsd_y_m.toFixed(2)} m/px`]);
    }
    if (result?.processing_ms != null) {
      fields.push(['clock', 'Total processing', `${(result.processing_ms / 1000).toFixed(1)} s`]);
    }
    return `
      <article class="panel scanner-details">
        ${scannerTitle('file-text', 'Analysis Details')}
        <dl>${fields.map(([symbol, label, value]) => `<div><dt>${icon(symbol)}<span>${label}</span></dt><dd title="${escape(value)}">${escape(value)}</dd></div>`).join('')}</dl>
      </article>`;
  }

  function renderPage(root, state, scan) {
    const models = state.models || [];
    const selected = models.find(model => model.id === (scan.modelChoice || state.defaultModel));
    root.innerHTML = `
      <div class="scanner-page" data-scanner>
        <header class="scanner-heading">
          <div class="scanner-heading-main">
            <div><div class="scanner-eyebrow">Image Classification</div><h1>Satellite Analysis</h1><p>Classify a 64 × 64 satellite patch or analyze a larger scene as a grid.</p></div>
          </div>
          <a href="#dataset" class="scanner-dataset-link">
            <span class="scanner-dataset-icon">${icon('satellite')}</span><span><strong>Philippine Sentinel-2 RGB</strong><small>64 × 64 satellite patches</small></span>${icon('arrow-up-right')}
          </a>
        </header>
        ${renderWorkflow(scan)}
        <div class="scanner-layout" aria-busy="${Boolean(scan.busy)}">
          ${renderWorkspace(scan, state, selected, models)}
          <article class="panel scanner-viewer">${scannerTitle('image', 'Image Workspace')}${scan.result && (scan.locationChanged || scan.busy || scan.error || (selected && scan.result.model !== selected.id)) ? '<p class="quiet">Showing previous result</p>' : ''}${window.terraGradCam.tabs(scan)}${scan.result && scan.workspaceTab === 'gradcam' ? window.terraGradCam.render(scan) : renderPreview(scan)}</article>
          <div class="scanner-results" aria-label="Classification results">
          ${renderConfidence(scan.result)}
            ${renderBreakdown(scan.result)}
            ${renderConfidenceChart(scan.result)}
          </div>
          <div class="scanner-secondary">
            ${renderRecent(state.history || [])}
            ${renderDetails(scan, selected)}
          </div>
        </div>
      </div>`;
    return selected;
  }

  function clearUpload(scan, keepManualLocation = false) {
    scan.explanationRequest?.abort();
    const manualLocation = keepManualLocation ? {...scan.locationDraft} : {};
    Object.assign(scan, {
      file: null, preview: null, thumbnail: null, width: null, height: null, georeferencing: null,
      result: null, error: null, locationError: null, isSample: false,
      workspaceTab: 'classification', explanationPatch: null, explanationRequest: null, explanationError: null,
      patchPlan: null, preparedImageToken: null, patchIndex: 0, patchFilter: '', sourceProvenance: null, sourceRequest: null, retryMap: null,
      locationDraft: manualLocation, geotiffLocation: null, locationChanged: false,
      placeQuery: keepManualLocation ? scan.placeQuery : '',
      locationSource: keepManualLocation ? 'manual' : null,
      locationManuallyEdited: keepManualLocation,
      locationStatus: keepManualLocation ? 'Manual location retained.' : '',
    });
  }

  function setGeoMapPreview(scan, state) {
    const georef = scan.georeferencing;
    if (!georef?.coordinates_available) {
      state.geoMapPreview = null;
      return;
    }
    const location = {latitude: georef.center_latitude, longitude: georef.center_longitude, label: 'GeoTIFF image center'};
    let manualPin = null;
    if (scan.locationSource === 'manual') {
      try { manualPin = readLocation(scan); } catch { /* A partial coordinate pair does not create a pin. */ }
    }
    state.geoMapPreview = {
      filename: scan.file?.name || 'Satellite image',
      location,
      manualPin,
      locationSource: 'geotiff',
      geographicFootprint: georef.footprint,
      georeferencing: georef,
      result: scan.result || null,
      recordId: scan.locationChanged ? null : scan.result?.id || null,
    };
  }

  async function assignUpload(scan, file, keepManualLocation) {
    if (!/\.(jpe?g|png|tif|tiff)$/i.test(file.name)) throw new Error('Choose a JPG, PNG, or TIFF image.');
    if (!file.size || file.size > maxFileSize) throw new Error('Choose a non-empty image up to 50 MB.');
    const body = new FormData();
    body.append('file', file);
    body.append('reuse_upload', 'true');
    const response = await window.terraStaff.request('/api/image-preview', {method: 'POST', body, signal: AbortSignal.timeout(120000)});
    const data = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(typeof data.detail === 'string' ? data.detail : 'The image preview could not be created.');
    if (!data.patch_plan) throw new Error('The analysis service did not return a patch plan. Restart TerraScope and try again.');
    if (data.patch_plan.validation_error && !data.patch_plan.excluded_patches?.length) throw new Error(data.patch_plan.validation_error);
    clearUpload(scan, keepManualLocation);
    Object.assign(scan, {
      file, preview: data.preview_data_url, thumbnail: data.thumbnail_data_url,
      width: data.width, height: data.height, georeferencing: data.georeferencing,
      patchPlan: data.patch_plan,
      preparedImageToken: data.prepared_image_token || null,
    });
    if (scan.patchPlan.excluded_patches?.length) scan.patchView = 'grid';
    const georef = scan.georeferencing || {};
    if (georef.coordinates_available && Number.isFinite(georef.center_latitude) && Number.isFinite(georef.center_longitude)) {
      scan.geotiffLocation = {latitude: georef.center_latitude, longitude: georef.center_longitude};
      if (keepManualLocation) {
        scan.locationStatus = 'Manual pin retained. The image footprint still uses the GeoTIFF coordinates.';
      } else {
        scan.locationDraft = {
          latitude: String(georef.center_latitude), longitude: String(georef.center_longitude), label: 'GeoTIFF image center',
        };
        scan.placeQuery = '';
        scan.locationSource = 'geotiff';
        scan.locationStatus = 'Location detected from GeoTIFF.';
      }
    } else {
      scan.locationStatus = keepManualLocation ? 'Manual pin retained. Image metadata provides no coordinates.' : georef.status || 'Image coordinates unavailable.';
    }
  }

  async function acquireSentinel(request) {
    const options = {
      latitude: request.latitude, longitude: request.longitude, size: request.size,
      start_date: request.start_date, end_date: request.end_date,
      ...(request.exclude_scene_id ? {exclude_scene_id: request.exclude_scene_id, min_valid_patches: request.min_valid_patches} : {}),
    };
    const response = await window.terraStaff.request('/api/imagery/sentinel', {
      method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(options), signal: AbortSignal.timeout(150000),
    });
    const data = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(typeof data.detail === 'string' ? data.detail : 'Sentinel-2 imagery could not be retrieved.');
    if (!data.image_base64 || !data.provenance) throw new Error('The imagery service returned an incomplete GeoTIFF.');
    const bytes = Uint8Array.from(atob(data.image_base64), character => character.charCodeAt(0));
    const file = new File([bytes], `Sentinel-2-${request.size}x${request.size}.tif`, {type: 'image/tiff'});
    return {file, provenance: data.provenance};
  }

  function bindPatchGrid(page, scan) {
    const grid = page.querySelector('[data-interactive-grid]');
    if (!grid) return;
    const result = currentGrid(scan);
    const patches = gridPatches(result);
    const cells = [...grid.querySelectorAll('[data-patch-index]')];
    const inspector = page.querySelector('[data-patch-inspector]');
    const activate = (index, focus = false) => {
      if (!cells[index]) return;
      cells[scan.patchIndex]?.setAttribute('aria-pressed', 'false');
      if (cells[scan.patchIndex]) cells[scan.patchIndex].tabIndex = -1;
      scan.patchIndex = index;
      cells[index].setAttribute('aria-pressed', 'true');
      cells[index].tabIndex = 0;
      inspector.innerHTML = renderPatchDetails(result, patches[index]);
      if (focus) cells[index].focus({preventScroll: true});
    };
    grid.addEventListener('click', event => {
      const cell = event.target.closest('[data-patch-index]');
      if (cell) activate(Number(cell.dataset.patchIndex));
    });
    const offsets = {ArrowLeft: [0, -1], ArrowRight: [0, 1], ArrowUp: [-1, 0], ArrowDown: [1, 0]};
    grid.addEventListener('keydown', event => {
      const offset = offsets[event.key];
      if (!offset || !event.target.matches('[data-patch-index]')) return;
      event.preventDefault();
      const [dr, dc] = offset;
      let {row, column} = patches[Number(event.target.dataset.patchIndex)];
      for (;;) {
        row += dr;
        column += dc;
        if (row < 0 || row >= result.grid_rows || column < 0 || column >= result.grid_columns) break;
        const next = patches.findIndex(patch => patch.row === row && patch.column === column);
        if (next >= 0) {
          activate(next, true);
          break;
        }
      }
    });
    page.querySelector('[data-patch-opacity]').addEventListener('input', event => {
      scan.patchOpacity = Number(event.target.value);
      grid.style.setProperty('--patch-opacity', scan.patchOpacity / 100);
      page.querySelector('[data-opacity-value]').textContent = `${scan.patchOpacity}%`;
    });
    page.querySelector('[data-patch-boundaries]').addEventListener('change', event => {
      scan.patchBoundaries = event.target.checked;
      grid.classList.toggle('hide-boundaries', !scan.patchBoundaries);
    });
    const filters = [...page.querySelectorAll('[data-patch-filter]')];
    filters.forEach(button => button.addEventListener('click', () => {
      scan.patchFilter = button.dataset.patchFilter;
      filters.forEach(filter => filter.setAttribute('aria-pressed', String(filter === button)));
      cells.forEach((cell, index) => cell.classList.toggle('is-muted',
        Boolean(scan.patchFilter && scan.patchFilter !== patchCategory(patches[index]))));
    }));
  }

  async function sampleFile(path) {
    const response = await fetch(window.apiURL(path));
    if (!response.ok) throw new Error('The sample image could not be loaded. You can upload your own image.');
    const blob = await response.blob();
    return new File([blob], path.split('/').at(-1), { type: blob.type });
  }

  window.renderAnalysis = function renderAnalysis(root, state) {
    const mapRequest = state.sentinelRequest;
    const manualRequest = state.locationRequested;
    const previous = state.scanner;
    if (state.newAnalysisRequested || mapRequest || (manualRequest && (previous?.result || previous?.sourceProvenance || previous?.busy || previous?.isSample))) {
      previous?.explanationRequest?.abort();
      state.scanner = {modelChoice: mapRequest?.model || previous?.modelChoice};
      state.geoMapPreview = null;
    }
    state.newAnalysisRequested = false;
    state.sentinelRequest = null;
    state.locationRequested = null;
    const scan = state.scanner ||= {};
    const isCurrent = () => state.scanner === scan;
    scan.locationDraft ||= {};
    scan.patchView ||= 'grid';
    scan.patchIndex ??= 0;
    scan.patchOpacity ??= 48;
    scan.patchBoundaries ??= true;
    scan.patchFilter ||= '';
    const saved = state.savedAnalysisRequested;
    if (saved) {
      state.savedAnalysisRequested = null;
      previous?.explanationRequest?.abort();
      clearUpload(scan);
      state.geoMapPreview = null;
      const result = saved.result;
      result.patches ||= result.map_patches || [];
      result.preview_data_url ||= result.thumbnail;
      Object.assign(scan, {result, modelChoice:result.model, patchView:'grid', patchIndex:0, patchFilter:'',
        workspaceTab:'classification', preview:result.preview_data_url,
        width:result.patch_plan?.width || result.width, height:result.patch_plan?.height || result.height,
        locationDraft:{...(result.location || {})}, locationSource:result.location_source});
      if (saved.hasOriginal) {
        window.terraActiveHistory.original(result.id).then(async response => {
          if (!response.ok || !isCurrent() || scan.result !== result) return;
          const blob = await response.blob();
          if (!isCurrent() || scan.result !== result) return;
          scan.file = new File([blob], result.filename || 'satellite-image', {type:blob.type});
          if (root.querySelector('[data-scanner]')) window.renderAnalysis(root, state);
        }).catch(() => {});
      }
    }
    const requestedLocation = mapRequest || manualRequest;
    if (requestedLocation) {
      const {latitude, longitude, label} = requestedLocation;
      Object.assign(scan, {
        locationDraft: {latitude, longitude, label}, locationError: null, placeQuery: label || '',
        locationSource: mapRequest ? null : 'manual', locationManuallyEdited: !mapRequest, locationChanged: true,
        locationStatus: mapRequest ? 'Map location selected for Sentinel-2 imagery.' : 'Map location selected. Upload an image or analyze the current upload.',
      });
      setGeoMapPreview(scan, state);
    }
    const selected = renderPage(root, state, scan);
    const page = root.querySelector('[data-scanner]');
    const input = page.querySelector('[data-file]');
    const dropzone = page.querySelector('[data-dropzone]');
    const redraw = focusSelector => {
      if (isCurrent() && root.contains(page)) {
        window.renderAnalysis(root, state);
        if (focusSelector) root.querySelector(focusSelector)?.focus({ preventScroll: true });
      }
    };

    page.querySelectorAll('[data-patch-view]').forEach(button => button.addEventListener('click', () => {
      scan.patchView = button.dataset.patchView;
      redraw(`[data-patch-view="${scan.patchView}"]`);
    }));
    bindPatchGrid(page, scan);
    window.terraGradCam.bind(page, scan, focusSelector => {
      if (!isCurrent() || !root.querySelector('[data-scanner]')) return;
      window.renderAnalysis(root, state);
      if (focusSelector) root.querySelector(focusSelector)?.focus({preventScroll:true});
    });
    page.querySelector('[data-retry-models]')?.addEventListener('click', () => window.refreshTerraScope?.());
    page.querySelector('[data-retry-map]')?.addEventListener('click', () => loadImage(null, false, scan.retryMap));
    page.querySelector('[data-alternative-scene]')?.addEventListener('click', () => loadImage(null, false, {
      ...scan.sourceRequest, model: selected?.id, exclude_scene_id: scan.sourceProvenance.scene_id,
      min_valid_patches: scan.patchPlan.patch_count,
    }));

    async function loadImage(getFile, isSample = false, sentinelRequest = null) {
      if (scan.busy || scan.pinPromptPending) return;
      const startedAt = performance.now();
      const requestedModel = sentinelRequest && state.models.find(model => model.id === sentinelRequest.model);
      scan.retryMap = sentinelRequest;
      if (sentinelRequest && !requestedModel?.available) {
        scan.modelChoice = sentinelRequest.model;
        scan.error = 'The requested model is unavailable. Choose another model, then retry the map analysis.';
        redraw('[data-model]');
        return;
      }
      let keepManualPin = !isSample && !sentinelRequest && scan.locationManuallyEdited && scan.locationSource === 'manual' &&
        Boolean(scan.locationDraft.latitude && scan.locationDraft.longitude);
      if (keepManualPin && scan.file) {
        scan.pinPromptPending = true;
        try {
          keepManualPin = await window.confirmTerraScope({
            title:'Keep the current map pin?', message:'Choose whether to carry the current coordinates over to the replacement image.',
            confirmLabel:'Keep Map Pin', cancelLabel:'Clear Map Pin', icon:'map-pin',
          });
        } finally {
          scan.pinPromptPending = false;
        }
        if (!isCurrent() || !page.isConnected) return;
      }
      scan.busy = sentinelRequest ? 'acquire' : 'prepare';
      scan.error = null;
      redraw();
      try {
        const image = sentinelRequest ? await acquireSentinel(sentinelRequest) : {file: await getFile()};
        if (!isCurrent()) return;
        scan.busy = 'prepare';
        if (sentinelRequest && root.querySelector('[data-scanner]')) window.renderAnalysis(root, state);
        const next = {...scan, locationDraft: {...scan.locationDraft}};
        await assignUpload(next, image.file, keepManualPin);
        if (!isCurrent()) return;
        next.isSample = isSample;
        next.sourceProvenance = image.provenance || null;
        if (sentinelRequest) {
          if (!next.geotiffLocation) throw new Error('The retrieved Sentinel-2 image has no usable coordinates. Retry the map analysis.');
          if (sentinelRequest.exclude_scene_id && (image.provenance.scene_id === sentinelRequest.exclude_scene_id || next.patchPlan.patch_count <= sentinelRequest.min_valid_patches)) {
            throw new Error('The retrieval found no alternative with more valid patches. Try a different date range.');
          }
          next.modelChoice = sentinelRequest.model;
          next.sourceRequest = scan.sourceRequest || sentinelRequest;
          next.retryMap = next.patchPlan.validation_error ? null : sentinelRequest;
          if (sentinelRequest.label) next.locationDraft.label = sentinelRequest.label;
        }
        Object.assign(scan, next);
        setGeoMapPreview(scan, state);
        if (sentinelRequest) {
          scan.busy = null;
          await runAnalysis(requestedModel, startedAt);
        }
      } catch (error) {
        scan.error = analysisError(error);
      } finally {
        scan.busy = null;
        if (isCurrent() && root.querySelector('[data-scanner]')) window.renderAnalysis(root, state);
      }
    }

    page.querySelectorAll('[data-upload]').forEach(button => button.addEventListener('click', () => input.click()));
    input.addEventListener('change', () => {
      const file = input.files[0];
      if (file) loadImage(() => file);
    });
    let dragDepth = 0;
    dropzone?.addEventListener('dragenter', event => {
      event.preventDefault();
      if (!scan.busy && event.dataTransfer.types.includes('Files')) {
        dragDepth += 1;
        dropzone.classList.add('is-dragover');
      }
    });
    dropzone?.addEventListener('dragover', event => {
      event.preventDefault();
      event.dataTransfer.dropEffect = scan.busy ? 'none' : 'copy';
    });
    dropzone?.addEventListener('dragleave', event => {
      event.preventDefault();
      dragDepth = Math.max(0, dragDepth - 1);
      if (!dragDepth) dropzone.classList.remove('is-dragover');
    });
    dropzone?.addEventListener('drop', event => {
      event.preventDefault();
      dragDepth = 0;
      dropzone.classList.remove('is-dragover');
      const file = event.dataTransfer.files[0];
      if (file) loadImage(() => file);
    });

    page.querySelector('[data-remove]')?.addEventListener('click', () => {
      clearUpload(scan);
      state.geoMapPreview = null;
      redraw('[data-upload]');
    });
    page.querySelector('[data-model]')?.addEventListener('change', event => {
      const modelChoice = event.target.value;
      if (scan.retryMap) scan.retryMap = {...scan.retryMap, model:modelChoice};
      Object.assign(scan, { modelChoice, error: null, expanded: false });
      redraw('[data-model]');
    });
    const locationFields = page.querySelectorAll('[data-location]');
    window.bindPlaceSearch(page.querySelector('.scanner-place-search'), (place) => {
      Object.assign(scan, {locationDraft: place, placeQuery: place.label, locationError: null, result: null, retryMap: null, expanded: false, locationSource: 'manual', locationManuallyEdited: true, locationStatus: 'Location selected manually.'});
      setGeoMapPreview(scan, state);
      redraw(scan.file ? '[data-analyze]' : '[data-upload]');
    });
    page.querySelector('[data-place-search]').addEventListener('input', (event) => { scan.placeQuery = event.target.value; });
    locationFields.forEach(field => field.addEventListener('input', () => {
      scan.locationDraft[field.dataset.location] = field.value;
      scan.locationSource = 'manual';
      scan.locationManuallyEdited = true;
      scan.locationStatus = scan.geotiffLocation ? 'Manual location correction. GeoTIFF metadata remains available.' : 'Location entered manually.';
      scan.result = null;
      scan.retryMap = null;
      setGeoMapPreview(scan, state);
      page.querySelector('[data-location-status]').textContent = scan.locationStatus;
      page.querySelector('[data-location-source]')?.replaceChildren(document.createTextNode('Manual input'));
      const resetGeoButton = page.querySelector('[data-reset-geotiff-location]');
      if (resetGeoButton) resetGeoButton.hidden = false;
      if (scan.locationError) {
        scan.locationError = null;
        page.querySelector('#scanner-location-error').hidden = true;
        locationFields.forEach(input => input.setAttribute('aria-invalid', 'false'));
      }
    }));
    page.querySelector('[data-clear-location]').addEventListener('click', () => {
      Object.assign(scan, {locationDraft: {}, locationError: null, placeQuery: '', locationSource: 'manual', locationManuallyEdited: true, locationStatus: scan.geotiffLocation ? 'Location cleared manually. GeoTIFF coordinates are retained; reset to restore them.' : 'Location cleared manually.', result: null, retryMap: null});
      setGeoMapPreview(scan, state);
      redraw('[data-location="latitude"]');
    });
    page.querySelector('[data-reset-geotiff-location]')?.addEventListener('click', () => {
      const georef = scan.georeferencing;
      if (!georef?.coordinates_available || !scan.geotiffLocation) return;
      Object.assign(scan, {
        locationDraft: {latitude: String(georef.center_latitude), longitude: String(georef.center_longitude), label: 'GeoTIFF image center'},
        locationSource: 'geotiff', locationManuallyEdited: false,
        locationStatus: 'Location detected from GeoTIFF.', locationError: null, result: null,
      });
      setGeoMapPreview(scan, state);
      redraw('[data-location="latitude"]');
    });
    page.querySelector('[data-sample]').addEventListener('click', () => loadImage(() => sampleFile(samplePath), true));
    page.querySelectorAll('[data-export]').forEach(button => button.addEventListener('click', () => {
      const format = button.dataset.export;
      if (format === 'pdf') window.downloadAnalysisReport(scan.result, button);
      else window.exportAnalysis(scan.result, format);
    }));
    page.querySelector('[data-analyze]').addEventListener('click', () => runAnalysis(selected));

    function analysisError(error) {
      if (error.name === 'TimeoutError') return 'The request took too long. Try again or use a smaller image.';
      return error instanceof TypeError ? 'Could not reach the analysis service. Check that TerraScope is running.' : error.message;
    }

    async function runAnalysis(model, startedAt = performance.now()) {
      const inputScan = scan;
      if (!isCurrent() || scan.busy || !inputScan.file || !inputScan.patchPlan || inputScan.patchPlan.validation_error || !model?.available) return;
      let location;
      try {
        location = readLocation(inputScan);
      } catch (error) {
        scan.locationError = error.message;
        redraw('[data-location="latitude"]');
        return;
      }
      function predict(token) {
        const body = new FormData();
        if (token) body.append('prepared_image_token', token);
        else body.append('file', inputScan.file);
        body.append('model', model.id);
        return window.terraStaff.request('/api/predict/auto', {method:'POST', body, signal:AbortSignal.timeout(300000)});
      }
      Object.assign(scan, { busy: 'predict', error: null });
      if (root.querySelector('[data-scanner]')) window.renderAnalysis(root, state);
      try {
        let response = await predict(inputScan.preparedImageToken);
        if (!isCurrent()) return;
        if (response.status === 410 && inputScan.preparedImageToken) {
          inputScan.preparedImageToken = null;
          response = await predict(null);
        }
        const data = await response.json().catch(() => ({}));
        if (!isCurrent()) return;
        if (!response.ok) throw new Error(typeof data.detail === 'string' ? data.detail : 'Image analysis failed. Try again.');
        if (data.analysis_mode !== inputScan.patchPlan.analysis_mode || !Array.isArray(data.patches)) throw new Error('The model returned an incomplete patch result. Try again.');
        const multiPatch = data.analysis_mode === 'multi_patch';
        if (multiPatch && !Array.isArray(data.class_distribution)) throw new Error('The model returned no class coverage. Try again.');
        if (!multiPatch && (!data.predicted_class || !Array.isArray(data.probabilities))) throw new Error('The model returned no class probabilities. Try again.');
        const georef = data.georeferencing || inputScan.georeferencing || {};
        const center = georef.coordinates_available ? {latitude: georef.center_latitude, longitude: georef.center_longitude, label: 'GeoTIFF image center'} : null;
        const mapPin = location || center;
        const result = {
          ...data,
          processing_ms: Math.round(performance.now() - startedAt),
          preview_data_url: data.preview_data_url || inputScan.preview,
          is_sample: inputScan.isSample,
          ...(mapPin ? {location: mapPin} : {}),
          embedded_center: center,
          ...(inputScan.sourceProvenance ? {imagery_provenance: inputScan.sourceProvenance} : {}),
          location_source: location ? inputScan.locationSource || 'manual' : center ? 'geotiff' : null,
          original_crs: georef.source_crs || null,
          ground_resolution_m: georef.scale_available ? {x: georef.gsd_x_m, y: georef.gsd_y_m} : null,
          geographic_bounds: georef.bounds || null,
          geographic_footprint: georef.coordinates_available ? georef.footprint : null,
          georeferencing: georef.coordinates_available ? {
            source_crs: georef.source_crs,
            crs_code: georef.crs_code,
            affine: georef.affine,
            native_bounds: georef.native_bounds,
            geographic_bounds: georef.bounds,
            width: georef.width || inputScan.width,
            height: georef.height || inputScan.height,
            ground_resolution_m: {x: georef.gsd_x_m, y: georef.gsd_y_m},
            location_source: 'GeoTIFF',
          } : null,
        };
        const {patches, preview_data_url, classification_grid_data_url, ...summary} = result;
        summary.map_patches = patches.filter(patch => patch.geographic_footprint).map(patch => ({
          row: patch.row, column: patch.column, x: patch.x, y: patch.y, width: patch.width, height: patch.height,
          predicted_class: patch.predicted_class, confidence: patch.confidence, uncertain: patch.uncertain,
          original_confidence: patch.original_confidence,
          probabilities: patch.probabilities?.slice(0, 3),
          geographic_center: patch.geographic_center, geographic_footprint: patch.geographic_footprint,
          estimated_area_m2: patch.estimated_area_m2,
        }));
        const saved = await window.recordAnalysis({ ...summary, thumbnail: inputScan.thumbnail,
          confidence_distribution: multiPatch ? {original: confidence.distribution(patches)} : undefined }, {
          preview_data_url: result.preview_data_url,
          classification_grid_data_url,
          patch_confidences: patches.map(({row, column, predicted_class, original_confidence, confidence}) =>
            ({row, column, predicted_class, original_confidence: original_confidence ?? confidence})),
        }, {patches}, inputScan.file);
        if (!isCurrent()) return;
        scan.explanationRequest?.abort();
        Object.assign(scan, {result: {...result, id: saved.id, ...(saved.session_only ? {session_only:true} : {})}, historyWarning: saved.historyWarning, locationChanged:false, patchIndex: 0, patchFilter: '', retryMap: null,
          workspaceTab: 'classification', explanationPatch: null, explanationError: null, explanationRequest: null});
        setGeoMapPreview(scan, state);
        if (result.geographic_footprint) {
          if (state.geoMapPreview) {
            state.geoMapPreview.recordId = saved.id;
            state.geoMapPreview.result = scan.result;
          }
        }
      } catch (error) {
        scan.error = analysisError(error);
      } finally {
        scan.busy = null;
        if (isCurrent() && root.querySelector('[data-scanner]')) window.renderAnalysis(root, state);
      }
    }

    if (mapRequest) {
      loadImage(null, false, mapRequest);
    } else if (!scan.busy && (state.uploadRequested || state.sampleRequested)) {
      const upload = state.uploadRequested;
      const requestedSample = state.sampleRequested;
      state.uploadRequested = null;
      state.sampleRequested = null;
      const path = typeof requestedSample === 'string' && /^assets\/(?:[\w-]+\/)*[\w.-]+\.(jpe?g|png)$/i.test(requestedSample) ? requestedSample : samplePath;
      loadImage(() => upload || sampleFile(path), !upload);
    }
  };
})();
