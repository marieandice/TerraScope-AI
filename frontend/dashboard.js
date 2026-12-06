(() => {
  'use strict';

  const classOrder = [
    ['Forest', 'tree-pine'], ['PermanentCrop', 'sprout'], ['Residential', 'home'],
    ['Industrial', 'factory'], ['Highway', 'route'], ['River', 'waves'],
    ['AnnualCrop', 'sprout'], ['Pasture', 'leaf'], ['HerbaceousVegetation', 'leaf'], ['SeaLake', 'waves'],
    ['Cropland', 'sprout'], ['Grassland', 'leaf'],
  ];
  const percent = (value, precision) => window.formatPercent(value, precision);
  const icon = (name) => window.icon(name);
  const escape = (value) => window.escapeHTML(value);
  const color = (name) => window.landCoverColor?.(name) || '#22d6ee';
  const rawClass = (name) => classOrder.find(([raw]) => raw === name || window.formatClass(raw) === name)?.[0] || name;
  const number = (value) => value.toLocaleString();
  const confidenceThreshold = .7;

  function isMapped(entry) {
    return window.isValidMapLocation(entry.location);
  }

  function analysisConfidence(entry) {
    return entry.analysis_mode === 'multi_patch'
      ? entry.confidence_summary?.mean
      : window.terraConfidence.score(entry);
  }

  function kpi(label, value, note, symbol, theme, href) {
    return `<a class="monitor-kpi monitor-kpi--${theme}" href="${href}">
      <span class="monitor-kpi-icon">${icon(symbol)}</span><span class="monitor-kpi-main"><span class="monitor-kpi-label">${label}</span><strong>${value}</strong></span>
      <span class="monitor-kpi-note">${note}</span></a>`;
  }

  function sectionHeader(title, caption, symbol, href = '') {
    const heading = href ? `<a href="${href}">${title}</a>` : title;
    return `<header class="monitor-card-header"><span>${icon(symbol)}</span><div><h2>${heading}</h2><p>${caption}</p></div></header>`;
  }

  function chartEmpty(title, description, symbol, href = '#analysis', action = 'Start an analysis') {
    return `<div class="monitor-chart-empty">${icon(symbol)}<strong>${title}</strong><p>${description}</p><a href="${href}">${action} ${icon('arrow-right')}</a></div>`;
  }

  function distribution(history) {
    const counts = new Map(classOrder.map(([name]) => [name, 0]));
    let analyses = 0;
    for (const entry of history) {
      if (entry.analysis_mode === 'multi_patch' && Array.isArray(entry.class_distribution)) {
        let contributed = false;
        for (const item of entry.class_distribution) {
          const name = rawClass(item.class_name);
          if (counts.has(name) && Number.isFinite(item.coverage_share) && item.coverage_share > 0) {
            counts.set(name, counts.get(name) + item.coverage_share);
            contributed = true;
          }
        }
        if (contributed) analyses += 1;
      } else {
        const name = rawClass(entry.predicted_class);
        if (counts.has(name)) { counts.set(name, counts.get(name) + 1); analyses += 1; }
      }
    }
    const classified = analyses;
    if (!classified) {
      return `<section class="panel monitor-card monitor-distribution">
        ${sectionHeader('Land-Cover Distribution', 'Estimated class coverage across saved analyses.', 'layers')}
        ${chartEmpty('Your first result starts here', 'Select a location on the map and classify an image. Saved results will build this distribution.', 'layers', '#dashboard/map', 'Select a map location')}
      </section>`;
    }
    const total = Array.from(counts.values()).reduce((sum, count) => sum + count, 0);
    const classes = Array.from(counts.entries()).filter(([, count]) => count > 0)
      .map(([name,count]) => {
        const exact = count / total * 1000;
        return {name, exact, tenths:Math.floor(exact)};
      });
    // Allocate the leftover tenths by largest remainder, preserving the displayed total.
    const remainder = 1000 - classes.reduce((sum, item) => sum + item.tenths, 0);
    [...classes].sort((a,b) => (b.exact-b.tenths) - (a.exact-a.tenths))
      .slice(0, remainder).forEach(item => { item.tenths++; });
    let start = 0;
    const segments = classes.map(({name,exact}, index) => {
      const end = index === classes.length - 1 ? 100 : start + exact / 10;
      const segment = `${color(name)} ${start}% ${end}%`;
      start = end;
      return segment;
    });
    const chartStyle = segments.length ? `--ring: conic-gradient(${segments.join(',')})` : '';
    const labels = classes.map(({name, tenths}) => `<li>
      <span class="monitor-class-swatch" style="--class-color:${color(name)}"></span><span>${escape(window.formatClass(name))}</span>
      <strong>${percent(tenths / 1000, 1)}</strong></li>`).join('');
    return `<section class="panel monitor-card monitor-distribution">
      ${sectionHeader('Land-Cover Distribution', 'Estimated class coverage across saved satellite analyses.', 'layers')}
      <div class="monitor-distribution-body">
        <div class="monitor-donut${classified ? '' : ' monitor-donut--empty'}" style="${chartStyle}">
          <div class="monitor-donut-center"><strong>${number(classified)}</strong><span>Saved analyses</span></div>
        </div>
        <ul class="monitor-classes" aria-label="Land-cover class percentages">${labels}</ul>
      </div></section>`;
  }

  function monthlyCounts(history) {
    const now = new Date();
    const displayMonth = new Intl.DateTimeFormat(undefined, {month: 'short'});
    const countByMonth = new Map();
    for (const entry of history) {
      const date = new Date(entry.timestamp);
      const key = date.getFullYear() * 12 + date.getMonth();
      if (Number.isFinite(key)) countByMonth.set(key, (countByMonth.get(key) || 0) + 1);
    }
    return Array.from({length: 6}, (_, index) => {
      const date = new Date(now.getFullYear(), now.getMonth() - 5 + index, 1);
      const key = date.getFullYear() * 12 + date.getMonth();
      return {label: displayMonth.format(date), count: countByMonth.get(key) || 0};
    });
  }

  function trend(history) {
    const months = monthlyCounts(history);
    if (!months.some(({count}) => count)) {
      return `<section class="panel monitor-card monitor-trend">
        ${sectionHeader('Analysis Trend', 'Saved images analyzed by month.', 'chart-no-axes-column')}
        ${chartEmpty('No activity in the past six months', 'Completed analyses will appear here by month.', 'activity')}
      </section>`;
    }
    const stride = Math.max(1, Math.ceil(Math.max(...months.map(({count}) => count)) / 4));
    const points = months.map(({count}, index) => [29 + index * 49, 143 - count / (4 * stride) * 124]);
    const coords = points.map((pair) => pair.join(',')).join(' ');
    const grids = Array.from({length: 5}, (_, index) => `<line x1="28" x2="279" y1="${143 - 31 * index}" y2="${143 - 31 * index}"></line><text x="20" y="${147 - 31 * index}" text-anchor="end">${stride * index}</text>`).join('');
    const dots = points.map(([x, y], index) => `<circle cx="${x}" cy="${y}" r="3.7"><title>${escape(months[index].label)} · ${months[index].count} analyses</title></circle>`).join('');
    const labels = months.map(({label}, index) => `<text x="${points[index][0]}" y="161" text-anchor="middle">${escape(label)}</text>`).join('');
    const description = months.map(({label, count}) => `${label} ${count}`).join(', ');
    return `<section class="panel monitor-card monitor-trend">
      ${sectionHeader('Analysis Trend', 'Saved images analyzed by month.', 'chart-no-axes-column')}
      <div class="monitor-trend-body"><svg class="monitor-trend-plot" viewBox="0 0 291 169" role="img" aria-label="${escape(description)}">
        <defs><linearGradient id="monitor-trend-shade" x2="0" y2="1"><stop stop-color="#55ddb0" stop-opacity=".38"/><stop offset="1" stop-color="#55ddb0" stop-opacity="0"/></linearGradient></defs>
        <g class="monitor-chart-grid">${grids}</g><polygon points="29,143 ${coords} 274,143" fill="url(#monitor-trend-shade)"></polygon>
        <polyline points="${coords}" fill="none" class="monitor-trend-line"></polyline><g class="monitor-trend-points">${dots}</g><g class="monitor-chart-labels">${labels}</g>
      </svg></div></section>`;
  }

  function modelPerformance(metrics, loading, philippine) {
    const entries = metrics.slice(0, 5).map((model, index) => {
      const label = model.id === 'validation_ensemble' ? 'Ensemble' : model.name;
      return `<li style="--model-index:${index}" title="${escape(model.name)}"><span>${escape(label)}</span>
        <span class="monitor-model-track" aria-hidden="true"><i style="width:${Math.min(100, Math.max(0, model.accuracy * 100))}%"></i></span>
        <strong>${percent(model.accuracy, 2)}</strong></li>`;
    }).join('');
    return `<section class="panel monitor-card monitor-models">
      ${sectionHeader('Model Performance', philippine ? 'Philippine eight-class test set' : 'Original EuroSAT test set', 'layers', '#models')}
      ${entries ? `<ol class="monitor-model-bars">${entries}</ol>` : `<p class="monitor-chart-message">${loading ? 'Loading evaluation results…' : 'Evaluation results unavailable.'}</p>`}
    </section>`;
  }

  function frequency(history, since) {
    const now = Date.now();
    const recent = history.filter((entry) => {
      const time = new Date(entry.timestamp).getTime();
      return time >= since && time <= now;
    }).map(analysisConfidence).filter(score => Number.isFinite(score) && score >= 0 && score <= 1);
    const title = sectionHeader('Confidence Frequency', 'Original confidence from saved analyses in the last 30 days. Multi-patch results use their mean patch confidence.', 'bell');
    if (!recent.length) {
      return `<section class="panel monitor-card monitor-frequency">
        ${title}
        ${chartEmpty('No recent confidence scores', 'Analyze an image to see how scores are distributed across confidence bands.', 'target')}
      </section>`;
    }
    const bands = [
      {label: 'Low', min: 0, max: .7, detail: 'Below 70%', color: '#ff675f'},
      {label: 'Moderate', min: .7, max: .85, detail: '70% to under 85%', color: '#ffdd3c'},
      {label: 'High', min: .85, max: .95, detail: '85% to under 95%', color: '#8cf944'},
      {label: 'Very high', min: .95, max: Infinity, detail: '95% and above', color: '#09dff0'},
    ].map((band) => ({
      ...band, count: recent.filter(score => score >= band.min && score < band.max).length,
    }));
    const max = Math.max(1, ...bands.map(({count}) => count));
    const bars = bands.map(({label, detail, color, count}) => `<li title="${detail}" style="--band-color:${color};--band-height:${count / max * 78}%">
      <div class="monitor-frequency-track"><div class="monitor-frequency-fill"><strong>${count}</strong></div></div><span>${label}</span>
      <span class="sr-only">${detail}</span></li>`).join('');
    return `<section class="panel monitor-card monitor-frequency">
      ${title}
      <ul class="monitor-frequency-bars" aria-label="Confidence bands and counts">${bars}</ul></section>`;
  }

  function recent(history) {
    const items = history.slice(0, 5).map((entry) => {
      const multiPatch = entry.analysis_mode === 'multi_patch';
      const confidence = analysisConfidence(entry);
      const confidenceLabel = `${percent(confidence, 1)}${multiPatch && Number.isFinite(confidence) ? ' mean' : ''}`;
      const name = rawClass(entry.predicted_class);
      const symbol = classOrder.find(([raw]) => raw === name)?.[1] || 'layers';
      const location = entry.location?.label || (isMapped(entry) ? `${entry.location.latitude.toFixed(2)}, ${entry.location.longitude.toFixed(2)}` : entry.filename) || 'Satellite image';
      return `<tr><td><a href="#history/entry-${escape(entry.id)}" title="${escape(location)}">${escape(location)}</a></td>
        <td><span class="monitor-recent-prediction" style="--class-color:${multiPatch ? '#53e9fa' : color(name)}">${icon(symbol)}${multiPatch ? 'Multi-patch mix' : escape(window.formatClass(name))}</span></td><td>${confidenceLabel}</td></tr>`;
    }).join('');
    return `<section class="panel monitor-card monitor-recent">
      ${sectionHeader('Recent Analyses', 'Latest locations, predictions and confidence.', 'list', '#history')}
      ${items ? `<div class="monitor-recent-table"><table><thead><tr><th scope="col">Location / Image</th><th scope="col">Prediction</th><th scope="col">Confidence</th></tr></thead><tbody>${items}</tbody></table></div>` : `<div class="monitor-recent-empty"><p>No saved analyses yet.</p></div>`}
    </section>`;
  }

  function latestAnalysis(entry) {
    const multiPatch = entry?.analysis_mode === 'multi_patch';
    const prediction = entry?.dominant_class || entry?.predicted_class;
    const title = entry ? window.formatClass(prediction) : 'No saved analysis yet';
    const photo = /^data:image\/(?:jpeg|png|webp);base64,/.test(entry?.thumbnail || '') ? entry.thumbnail : '';
    const image = entry ? photo : 'assets/figma-gallery/forest.webp';
    return `<section class="panel monitor-card monitor-latest">
      ${sectionHeader('Latest Analysis', 'Land-cover classification', 'scan-line')}
      <div class="monitor-latest-content">
        <div class="monitor-latest-image">${image ? `<img src="${escape(image)}" alt="${entry ? 'Analyzed satellite image' : 'Illustrative forest satellite image'}">` : icon('image')}</div>
        <div class="monitor-latest-result"><small>${entry ? 'PREDICTED CLASS' : 'REFERENCE PATCH'}</small><strong>${escape(title)}</strong>
          ${entry ? `<span>${multiPatch ? 'Dominant class across the patch grid' : `${percent(entry.confidence, 1)} prediction confidence`}</span>` : '<span>Run an analysis to see your results here.</span>'}
          ${entry ? `<dl class="monitor-latest-meta"><div><dt>Model</dt><dd>${escape(entry.model_name || '—')}</dd></div><div><dt>Location</dt><dd>${escape(entry.location?.label || 'Not georeferenced')}</dd></div><div><dt>Analysis date</dt><dd>${escape(window.formatDate(entry.timestamp))}</dd></div></dl>` : ''}
          <a class="source-link" href="${entry ? `#history/entry-${escape(entry.id)}` : '#analysis'}">${entry ? 'View result' : 'Open Satellite Analysis'} ${icon('arrow-right')}</a>
        </div>
      </div>
    </section>`;
  }

  window.renderDashboard = function (root, state) {
    const saved = (state.history || []).filter(entry => !entry.session_only);
    const history = saved.filter(entry => !entry.is_sample);
    const account = window.terraStaff.user();
    const philippine = Boolean(state.philippineMetrics?.length);
    const metrics = [...(philippine ? state.philippineMetrics : state.metrics || [])].sort((a, b) => b.accuracy - a.accuracy);
    const [best] = metrics;
    const since = Date.now() - 30 * 24 * 60 * 60 * 1000;
    const mapped = history.filter(isMapped).length;
    const review = history.map(analysisConfidence).filter(score => Number.isFinite(score) && score < confidenceThreshold).length;
    const available = state.models.filter(model => model.available);
    const defaultModel = state.models.find(model => model.id === state.defaultModel);

    root.innerHTML = `<div class="monitor-dashboard">
      <header class="monitor-hero">
        <div class="monitor-hero-content">
          <span class="monitor-hero-kicker">${icon('satellite')} EARTH OBSERVATION WORKSPACE</span>
          <h1>Explore the Earth<br>with <em>Intelligence</em></h1>
          <p>Transform satellite imagery into meaningful land-cover<br class="monitor-hero-break"> insights through deep learning.</p>
          <a href="#analysis/new" class="button button-primary">${icon('upload')} New Satellite Analysis ${icon('arrow-right')}</a>
        </div>
        <span class="monitor-hero-credit">${icon('crosshair')} Illustrative landscape</span>
      </header>
      <section class="monitor-kpis" aria-label="Summary statistics">
        ${kpi(philippine ? 'Philippine Test Accuracy' : 'EuroSAT Test Accuracy', percent(best?.accuracy, 2), philippine ? `${best.test_images} patches · held-out study split` : escape(best?.name || 'Awaiting evaluation'), 'target', 'mint', '#models')}
        ${kpi('Supported Land-Cover Classes', defaultModel?.class_names?.length ?? '—', 'Default satellite model', 'layers', 'cyan', '#dataset')}
        ${kpi('Available AI Models', state.loading ? '—' : number(available.length), 'Open model comparison', 'cpu', 'purple', '#models')}
        ${kpi('Saved Analyses', state.historyLoading ? '—' : number(saved.length), `${number(mapped)} mapped · ${number(review)} low confidence`, 'scan-line', 'yellow', '#history')}
      </section>
      ${account ? `<section class="panel content-card dashboard-personal" data-dashboard-personal>
        <h2 class="section-title">${icon('activity')} My Activity</h2><dl class="contribution-stats">
          ${[['analyses','Satellite images analyzed'],['verified','Dataset patches verified'],['reports','PDF reports exported']].map(([key,label]) =>
            `<div><dt>${label}</dt><dd data-personal-total="${key}">…</dd></div>`).join('')}</dl>
        <a class="source-link" href="#my-activity">View All Activity</a>
      </section>` : ''}
      <div class="monitor-main-row">
        <div class="monitor-map-host" id="map">${window.renderPhilippinesMap ? '' : '<section class="panel empty-state"><h2>Philippines map unavailable</h2></section>'}</div>
        ${latestAnalysis(history[0])}
      </div>
      <div class="monitor-overview-row">${recent(history)}${modelPerformance(metrics, state.loading, philippine)}</div>
      <div class="monitor-lower-row">
        ${distribution(history)}
        ${trend(history)}
        ${frequency(history, since)}
      </div>
    </div>`;

    window.renderPhilippinesMap?.(root.querySelector('#map'), {...state, history});
    if (account) window.terraContributions.mountDashboard(root.querySelector('[data-dashboard-personal]'),account);
  };
})();
