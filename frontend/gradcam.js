(() => {
  const modelId = 'philippines_convnext_tiny';
  const states = new WeakMap();
  const palette = [[21,19,75],[54,40,129],[152,42,112],[235,89,60],[255,224,115]];
  const colors = Array.from({length:256}, (_, i) => {
    const step = i / 255 * (palette.length - 1);
    const low = Math.floor(step);
    const high = Math.min(low + 1, palette.length - 1);
    return palette[low].map((value, c) => Math.round(value + (palette[high][c] - value) * (step - low)));
  });
  const methodName = method => method === 'layercam' ? 'Layer-CAM' : 'Grad-CAM';
  const key = patch => `${patch.row}:${patch.column}`;
  const position = patch => `R${patch.row + 1}C${patch.column + 1}`;
  const supported = result => result.model === modelId && result.checkpoint_sha256 && result.patches?.length;
  const escape = value => window.escapeHTML(value ?? '');
  const resolutions = [['7','Standard · 7 × 7'],['14','Enhanced · 14 × 14'],['28','Detailed · 28 × 28'],['56','Fine spatial detail · 56 × 56']];
  const modes = [['single','Single Patch'],['class','Selected Class'],['entire','Entire Image']];
  const methods = [['gradcam','Grad-CAM'],['layercam','Layer-CAM']];
  const views = [['original','Original image'],['heat','Heatmap'],['overlay','Heatmap overlay']];

  function settings(scan) {
    const result = scan.result;
    if (!states.has(result)) {
      const patch = result.patches[scan.patchIndex] || result.patches[0];
      states.set(result, {mode:'single', patch:key(patch), className:patch.predicted_class, method:'gradcam',
        resolution:'7', opacity:52, zoom:100, view:'overlay', boundaries:false, filter:'', cache:new Map()});
    }
    return states.get(result);
  }

  const selected = (result, state) => result.patches.find(patch => key(patch) === state.patch) || result.patches[0];
  const selectionKey = state => [state.mode, state.mode === 'single' ? state.patch : state.mode === 'class' ? state.className : '',
    state.method, state.resolution].join('|');
  const chosen = (result, state) => state.mode === 'single' ? [selected(result,state)] :
    state.mode === 'class' ? result.patches.filter(p => p.predicted_class === state.className) : result.patches;
  const classes = result => [...new Set(result.patches.map(patch => patch.predicted_class))]
    .map(name => [name, window.formatClass(name)]);
  const select = (id, label, values, selectedValue, disabled = false) =>
    `<div class="gradcam-field"><label for="cam-${id}">${label}</label><select id="cam-${id}" data-cam-setting="${id}" ${disabled ? 'disabled' : ''}>${values
      .map(([value,text]) => `<option value="${escape(value)}" ${value === selectedValue ? 'selected' : ''}>${escape(text)}</option>`).join('')}</select></div>`;

  function tabs(scan) {
    if (!scan.result) return '';
    return `<div class="scanner-view-switch" role="group" aria-label="Image Workspace view">
      <button class="button" type="button" data-workspace-view="classification" aria-pressed="${scan.workspaceTab !== 'gradcam'}">Classification</button>
      <button class="button" type="button" data-workspace-view="gradcam" aria-pressed="${scan.workspaceTab === 'gradcam'}">Explainable AI · Grad-CAM</button>
    </div>`;
  }

  function render(scan) {
    const {result} = scan;
    if (!supported(result)) return result.grad_cam ? savedExplanation(result.grad_cam) :
      '<p class="gradcam-note" role="status">Grad-CAM is available for Philippine ConvNeXt-Tiny. Select that model and run a new analysis to generate an explanation.</p>';
    const state = settings(scan);
    const patch = selected(result,state);
    const active = state.cache.get(selectionKey(state));
    const count = chosen(result,state).length;
    const busy = Boolean(scan.explanationRequest);
    const classOptions = classes(result);
    const title = state.mode === 'single' ? window.formatClass(patch.predicted_class) :
      state.mode === 'class' ? window.formatClass(state.className) : 'Predicted class for each patch';
    return `<div class="gradcam-panel">
      <div class="gradcam-controls">
        ${select('mode','Explanation mode',modes,state.mode,busy)}
        ${state.mode === 'single' && result.patches.length > 1 ? select('patch','Classified patch',result.patches.map(p =>
          [key(p), `${position(p)} · ${window.formatClass(p.predicted_class)}`]),state.patch,busy) : ''}
        ${state.mode === 'class' ? select('className','Predicted land-cover class',classOptions,state.className,busy) : ''}
        ${select('method','Method',methods,state.method,busy)}
        ${select('resolution','Native feature-map resolution',resolutions,state.resolution,busy)}
        <button class="button button-primary" type="button" data-gradcam-generate ${scan.busy || busy || active || !scan.file ? 'disabled' : ''}>Generate ${methodName(state.method)}</button>
        ${busy ? '<button class="button" type="button" data-cam-cancel>Cancel</button>' : ''}
      </div>
      <p class="gradcam-prediction"><strong>${escape(title)}</strong><span>${state.mode === 'single'
        ? `${window.formatPercent(patch.original_confidence ?? patch.confidence, 1)} original confidence` : `${count} valid classified ${count === 1 ? 'patch' : 'patches'}`}</span></p>
      ${state.error ? `<p class="scanner-error" role="alert">${escape(state.error)}</p>` : ''}
      ${busy || state.progress ? `<div class="gradcam-progress">
        <p class="quiet" data-cam-progress role="status">${escape(state.progress || 'Preparing explanation…')}</p>
        ${busy ? `<progress aria-label="Patches explained" max="${count}" value="${state.completed || 0}"></progress>` : ''}</div>` : ''}
      ${active ? visuals(result,state,active,classOptions) : ''}
      ${!active && result.grad_cam ? savedExplanation(result.grad_cam) : ''}
      <p class="gradcam-note">${state.method === 'layercam' ? 'Layer-CAM uses positive gradients at each feature-map position.' : 'Grad-CAM weights feature channels by their average class gradient.'}
      Both show positive model support. Stitched maps explain patches individually and are normalized per patch. Colors cannot be compared across patches or used as land-cover boundaries or proof of correctness.</p>
    </div>`;
  }

  function savedExplanation(saved) {
    const images = [
      ['Original image', saved.original_data_url], ['Saved heatmap', saved.heatmap_data_url], ['Saved overlay', saved.overlay_data_url],
    ].filter(([,url]) => typeof url === 'string' && /^data:image\/(?:jpeg|png|webp);base64,/.test(url));
    const heatmap = images.find(([label]) => label === 'Saved heatmap')?.[1];
    return images.length ? `<div class="gradcam-panel" aria-label="Saved explanation">
      ${images.map(([label,url]) => `<details ${label === 'Saved overlay' ? 'open' : ''}><summary>${label}</summary><img class="gradcam-saved-image" src="${escape(url)}" alt="${label}"></details>`).join('')}
      ${heatmap ? `<a class="button" href="${escape(heatmap)}" download="terrascope-saved-heatmap.png">Download Saved Heatmap</a>` : ''}
      <p class="quiet">Saved ${methodName(saved.method)} visualization</p></div>` : '';
  }

  function visuals(result, state, active, classOptions) {
    const {width,height} = dimensions(result,active);
    const missing = active.tiles.filter(tile => !tile.intensity).length;
    return `<section class="gradcam-visualization" data-cam-visualization aria-label="Explanation preview">
      <div class="gradcam-views" role="group" aria-label="Explanation image view">${views.map(([id,label]) =>
        `<button class="button" type="button" data-cam-view="${id}" aria-pressed="${state.view === id}">${label}</button>`).join('')}</div>
      <div class="gradcam-image-tools">
        <div class="gradcam-range"><label for="cam-opacity">Overlay opacity</label><input id="cam-opacity" type="range" min="0" max="100" value="${state.opacity}" data-gradcam-opacity><output>${state.opacity}%</output></div>
        <div class="gradcam-range"><label for="cam-zoom">Zoom</label><input id="cam-zoom" type="range" min="100" max="400" step="10" value="${state.zoom}" data-cam-zoom><output>${state.zoom}%</output></div>
        ${active.mode !== 'single' ? `<label class="gradcam-bounds"><input type="checkbox" data-cam-boundaries ${state.boundaries ? 'checked' : ''}> Patch boundaries</label>` : ''}
        ${active.mode === 'entire' ? select('filter','Class filter',[['','All classes'], ...classOptions],state.filter) : ''}
        <button class="button" type="button" data-cam-fullscreen>Fullscreen</button>
        <button class="button" type="button" data-gradcam-download ${missing === active.tiles.length ? 'disabled' : ''}>Download Heatmap PNG</button>
      </div>
      <div class="gradcam-viewport" tabindex="0" aria-label="Scrollable explanation image"><canvas data-gradcam-overlay role="img" aria-label="Explanation image for the selected scope"></canvas></div>
      <div class="gradcam-legend"><span>Lower support</span><span class="gradcam-scale" aria-hidden="true"></span><span>Higher support</span>
        ${active.mode !== 'single' && result.excluded_patches?.length ? `<span class="gradcam-excluded"><i style="background:${window.terraNoDataColor}"></i>NoData / Excluded</span>` : ''}</div>
      <p class="quiet gradcam-meta">${width} × ${height} source pixels · ${active.resolution} × ${active.resolution} native feature map${active.mode !== 'single' ? ' per patch' : ''}.
        ${missing ? `${missing} of ${active.tiles.length} patches had no positive attribution and are left untinted.` : ''}</p>
    </section>`;
  }

  function dimensions(result, active) {
    return active.mode === 'single' ? active.tiles[0] : {x:0,y:0,width:result.width,height:result.height};
  }

  function loadSource(result, active) {
    return active.source ??= new Promise((resolve,reject) => {
      const img = new Image();
      img.onload = () => resolve(img);
      img.onerror = () => reject(new Error('The original image preview could not be displayed.'));
      img.src = active.mode === 'single' ? active.reference_data_url : result.preview_data_url;
    });
  }

  function tileImage(tile, resolution) {
    if (tile.canvas) return tile.canvas;
    const tileCanvas = document.createElement('canvas');
    tileCanvas.width = tileCanvas.height = resolution;
    const context = tileCanvas.getContext('2d');
    const pixels = context.createImageData(resolution,resolution);
    const bytes = atob(tile.intensity);
    for (let index = 0; index < bytes.length; index++) {
      pixels.data.set(colors[bytes.charCodeAt(index)], index * 4);
      pixels.data[index * 4 + 3] = 255;
    }
    context.putImageData(pixels,0,0);
    tile.canvas = tileCanvas;
    return tileCanvas;
  }

  function paint(canvas, result, active, image, {view,opacity=52,boundaries=false,filter='',limit=1400}) {
    const area = dimensions(result,active);
    const scale = Math.min(1, limit / Math.max(area.width,area.height));
    const width = Math.max(1,Math.round(area.width * scale));
    const height = Math.max(1,Math.round(area.height * scale));
    if (canvas.width !== width || canvas.height !== height) {
      canvas.width = width;
      canvas.height = height;
    }
    const context = canvas.getContext('2d');
    if (!context) throw new Error('This browser cannot render the requested image size.');
    const sx = width / area.width, sy = height / area.height;
    const rect = patch => {
      const x = Math.round((patch.x - area.x) * sx), y = Math.round((patch.y - area.y) * sy);
      return [x,y, Math.round((patch.x + patch.width - area.x) * sx) - x, Math.round((patch.y + patch.height - area.y) * sy) - y];
    };
    context.clearRect(0,0,width,height);
    if (view !== 'heat') context.drawImage(image,0,0,width,height);
    if (view !== 'original') {
      context.globalAlpha = view === 'heat' ? 1 : opacity / 100;
      for (const tile of active.tiles) {
        if (tile.intensity && (!filter || filter === tile.predicted_class)) {
          context.drawImage(tileImage(tile,active.resolution), ...rect(tile));
        }
      }
      context.globalAlpha = 1;
      if (active.mode !== 'single') {
        context.fillStyle = window.terraNoDataColor;
        for (const patch of result.excluded_patches || []) context.fillRect(...rect(patch));
      }
    }
    if (boundaries) {
      context.strokeStyle = '#ffffffa0';
      for (const tile of active.tiles) if (!filter || filter === tile.predicted_class) context.strokeRect(...rect(tile));
    }
  }

  async function reportSnapshot(result, active, opacity) {
    const image = await loadSource(result,active);
    const canvas = document.createElement('canvas');
    const tile = active.tiles[0];
    const selectedPatch = result.patches.find(patch => key(patch) === key(tile));
    const draw = view => {
      paint(canvas,result,active,image,{view,opacity,limit:512});
      return canvas.toDataURL(view === 'original' ? 'image/jpeg' : 'image/png', .87);
    };
    return {
      row:tile.row, column:tile.column, mode:active.mode, method:active.method, resolution:active.resolution,
      predicted_class:active.mode === 'entire' ? null : tile.predicted_class,
      original_confidence:active.mode === 'single' ? selectedPatch.original_confidence ?? selectedPatch.confidence : null,
      original_data_url:draw('original'), heatmap_data_url:draw('heat'), overlay_data_url:draw('overlay'),
    };
  }

  async function readEvents(response, onEvent) {
    if (!response.body) throw new Error('This browser cannot read explanation progress.');
    const stream = response.body.pipeThrough(new TextDecoderStream()).getReader();
    let pending = '';
    try {
      for (;;) {
        const {value,done} = await stream.read();
        if (done) break;
        pending += value;
        const lines = pending.split('\n');
        pending = lines.pop();
        for (const line of lines) if (line) onEvent(JSON.parse(line));
      }
      if (pending.trim()) onEvent(JSON.parse(pending));
    } finally {
      await stream.cancel().catch(() => {});
      stream.releaseLock();
    }
  }

  async function generate(scan, redraw) {
    const {file,result} = scan;
    if (!file || scan.explanationRequest) return;
    const state = settings(scan);
    const controller = new AbortController();
    const cacheKey = selectionKey(state);
    const targets = chosen(result,state).map(p => [p.row,p.column,p.predicted_class]);
    state.completed = 0;
    state.progress = 'Preparing explanation…';
    state.error = null;
    scan.explanationRequest = controller;
    redraw();
    const request = token => {
      const body = new FormData();
      if (token) body.set('prepared_image_token',token);
      else body.set('file',file);
      for (const [name,value] of Object.entries({model:result.model, checkpoint_sha256:result.checkpoint_sha256,
        targets:JSON.stringify(targets), mode:state.mode, method:state.method, resolution:state.resolution})) body.set(name,value);
      if (result.inference_provenance === 'server_recorded') body.set('analysis_id',result.id);
      return window.terraStaff.request('/api/predict/grad-cam/stream',{method:'POST',body, signal:controller.signal});
    };
    try {
      let response = await request(scan.preparedImageToken);
      if (response.status === 410 && scan.preparedImageToken) response = await request(null);
      if (!response.ok) {
        const error = await response.json().catch(() => ({}));
        throw new Error(typeof error.detail === 'string' ? error.detail : 'Could not start the explanation.');
      }
      const active = {mode:state.mode,method:state.method,resolution:Number(state.resolution),tiles:[]};
      let finished = false;
      await readEvents(response, event => {
        if (event.event === 'error') throw new Error(event.message);
        if (event.event === 'started') {
          active.reference_data_url = event.reference_data_url;
          active.feature_layer = event.feature_layer;
        }
        if (event.event === 'progress') {
          active.tiles.push(...event.patches);
          state.completed = event.completed;
          state.progress = `Generating explanations: ${event.completed} of ${event.total} patches`;
          if (scan.result === result && scan.workspaceTab === 'gradcam') {
            const progress = document.querySelector('.gradcam-panel [data-cam-progress]');
            if (progress) {
              progress.textContent = state.progress;
              if (progress.nextElementSibling) progress.nextElementSibling.value = event.completed;
            }
          }
        }
        if (event.event === 'done') finished = true;
      });
      if (scan.result !== result || controller.signal.aborted) return;
      if (!finished || active.tiles.length !== targets.length) throw new Error('The explanation stream ended before all patches were processed.');
      state.cache.set(cacheKey,active);
      if (state.cache.size > 6) state.cache.delete(state.cache.keys().next().value);
      state.progress = '';
      if (active.tiles.some(tile => tile.intensity)) {
        try {
          const snapshot = await reportSnapshot(result,active,state.opacity);
          if (scan.result === result && !controller.signal.aborted) {
            result.grad_cam = snapshot;
            await window.saveAnalysisExplanation(result,snapshot);
          }
        } catch {
          window.notifyTerraScope?.('The explanation is ready. Its PDF preview could not be saved.');
        }
      }
    } catch (error) {
      state.error = controller.signal.aborted ? null : error instanceof TypeError
        ? 'Could not reach the explanation service. Check that TerraScope is running.' : error.message;
      state.progress = controller.signal.aborted ? 'Generation canceled.' : '';
    } finally {
      if (scan.explanationRequest === controller) {
        if (controller.signal.aborted) state.progress = 'Generation canceled.';
        scan.explanationRequest = null;
        redraw('[data-gradcam-generate]');
      }
    }
  }

  function bind(page, scan, redraw) {
    page.querySelectorAll('[data-workspace-view]').forEach(button => button.onclick = () => {
      scan.workspaceTab = button.dataset.workspaceView;
      redraw(`[data-workspace-view="${scan.workspaceTab}"]`);
    });
    const result = scan.result;
    if (scan.workspaceTab !== 'gradcam' || !result || !supported(result)) return;
    const state = settings(scan);
    const active = state.cache.get(selectionKey(state));
    const stage = page.querySelector('[data-cam-visualization]');
    const canvas = stage?.querySelector('canvas');
    function refresh() {
      if (!canvas || !active) return;
      loadSource(result,active).then(image => {
        if (canvas.isConnected) {
          paint(canvas,result,active,image,state);
          canvas.style.width = `${state.zoom}%`;
        }
      }).catch(error => { state.error = error.message; });
    }
    for (const input of page.querySelectorAll('[data-cam-setting]')) input.onchange = () => {
      const field = input.dataset.camSetting;
      state[field] = input.value;
      if (field === 'filter') { refresh(); return; }
      state.filter = '';
      state.error = null;
      state.progress = null;
      redraw(`#cam-${field}`);
    };
    for (const button of page.querySelectorAll('[data-cam-view]')) button.onclick = () => {
      state.view = button.dataset.camView;
      for (const item of page.querySelectorAll('[data-cam-view]')) item.setAttribute('aria-pressed',String(item === button));
      refresh();
    };
    for (const [selector,setting] of [['[data-gradcam-opacity]','opacity'],['[data-cam-zoom]','zoom']]) {
      const slider = page.querySelector(selector);
      if (slider) slider.oninput = () => {
        state[setting] = Number(slider.value);
        slider.nextElementSibling.value = `${slider.value}%`;
        refresh();
      };
    }
    const bounds = page.querySelector('[data-cam-boundaries]');
    if (bounds) bounds.onchange = () => { state.boundaries = bounds.checked; refresh(); };
    const fullscreen = page.querySelector('[data-cam-fullscreen]');
    if (fullscreen) {
      fullscreen.onclick = async () => {
        try {
          if (document.fullscreenElement === stage) await document.exitFullscreen();
          else await stage.requestFullscreen();
        } catch { window.notifyTerraScope?.('Fullscreen is unavailable in this browser window.'); }
      };
      stage.onfullscreenchange = () => { fullscreen.textContent = document.fullscreenElement === stage ? 'Exit fullscreen' : 'Fullscreen'; };
    }
    const download = page.querySelector('[data-gradcam-download]');
    if (download) download.onclick = () => {
      download.disabled = true;
      const exportCanvas = document.createElement('canvas');
      try {
        paint(exportCanvas,result,active,null,{view:'heat',filter:state.filter,limit:Infinity});
        exportCanvas.toBlob(blob => {
          if (blob) window.downloadTerraScopeFile(blob,'image/png',`terrascope-${active.method}-${active.mode}-${active.resolution}.png`);
          else window.notifyTerraScope?.('This browser cannot export a PNG at these source dimensions.');
          exportCanvas.width = exportCanvas.height = 1;
          download.disabled = false;
        },'image/png');
      } catch (error) {
        download.disabled = false;
        window.notifyTerraScope?.(error.message);
      }
    };
    const submit = page.querySelector('[data-gradcam-generate]');
    if (submit) submit.onclick = () => generate(scan,redraw);
    const cancel = page.querySelector('[data-cam-cancel]');
    if (cancel) cancel.onclick = () => scan.explanationRequest?.abort();
    refresh();
  }

  window.terraGradCam = {tabs,render,bind};
})();
