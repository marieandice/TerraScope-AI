(() => {
  const describe = {
    analysis_completed:['satellite','Satellite image analyzed'],
    patches_collected:['database','Dataset patches collected'],
    patches_verified:['circle-check','Dataset patches verified'],
    labels_corrected:['clipboard-list','Land-cover labels corrected'],
    dataset_exported:['download','Dataset export completed'],
    analysis_report_exported:['file-text','Analysis report exported'],
    analysis_json_exported:['file-text','JSON analysis exported'],
    analysis_geojson_exported:['map','GeoJSON analysis exported'],
    contribution_submitted:['layers','Research contributions submitted'],
    contribution_decided:['circle-check','Research contribution decision recorded'],
    reviewer_approved:['users','Researcher application approved'],
    login:['clock','Signed in'], logout:['clock','Signed out'],
    profile_updated:['users','Profile information saved'],
    profile_photo_saved:['camera','Profile photo saved'],
    profile_photo_removed:['camera','Profile photo removed'],
    password_changed:['shield','Password updated'],
  };
  const cards = [
    ['analyses','Satellite images analyzed','satellite'],
    ['saved','Currently saved analyses','history'],
    ['collected','Dataset patches collected','database'],
    ['verified','Dataset patches verified','circle-check'],
    ['corrected','Labels corrected','clipboard-list'],
    ['dataset_exports','Dataset exports completed','download'],
    ['reports','Analysis reports exported','file-text'],
    ['approved','Researcher applications approved','users'],
  ];
  const periods = [[7,'Last 7 days'], [30,'Last 30 days'], [0,'All time']];
  const categories = {all:'All contributions', analysis:'Analysis', collection:'Collection', verification:'Verification', exports:'Exports'};
  const dayMs = 86_400_000;
  const cacheMs = 15_000;
  const dateOnly = date => date.toISOString().slice(0,10);
  const fmt = value => value == null ? 'Unavailable' : Number(value).toLocaleString();
  const escape = value => window.escapeHTML(value ?? '');
  const icon = name => window.icon(name);
  const channel = typeof BroadcastChannel !== 'undefined' ? new BroadcastChannel('terrascope-personal-contributions') : null;
  let cache, visible;

  function dataFor(user) {
    if (cache?.owner === user.id && cache.until > Date.now()) return cache.result;
    const entry = {owner:user.id, until:Date.now() + cacheMs};
    cache = entry;
    entry.result = window.terraStaff.api('/contributions').catch(error => {
      if (cache === entry) cache = null;
      throw error;
    });
    return entry.result;
  }

  function invalidate(userId, broadcast = true) {
    if (!userId) return;
    if (cache?.owner === userId) cache = null;
    if (visible?.user.id === userId && visible.host.isConnected) visible.refresh();
    if (broadcast) channel?.postMessage(userId);
  }
  channel?.addEventListener('message', event => invalidate(event.data, false));
  window.addEventListener('terra-history-changed', () => {
    if (visible?.host.isConnected) visible.updateSaved();
  });
  document.addEventListener('visibilitychange', () => {
    if (!document.hidden && visible?.host.isConnected) visible.refresh();
  });

  function activityRows(rows) {
    return rows.length ? `<ol class="contribution-events">${rows.map(row => {
      const [symbol,text] = describe[row.action] || ['history','Activity recorded'];
      const patches = ['analysis','collection','verification'].includes(row.kind) && Number.isFinite(row.amount);
      return `<li><span class="contribution-symbol">${icon(symbol)}</span>
        <div><strong>${text}</strong>${patches ? `<small>${fmt(row.amount)} ${row.amount === 1 ? 'patch' : 'patches'}</small>` : ''}
        <time datetime="${escape(row.stamp)}">${escape(window.formatDate(row.stamp))}</time></div>
        <span class="contribution-success">Success</span>
      </li>`;
    }).join('')}</ol>` : '<p class="quiet">No personal activity recorded yet.</p>';
  }

  function chartBuckets(series, days, category) {
    const now = new Date();
    const today = new Date(Date.UTC(now.getUTCFullYear(),now.getUTCMonth(),now.getUTCDate()));
    const filtered = series.filter(row => category === 'all' || category === row.kind);
    const buckets = new Map();
    if (days) {
      for (let offset = days - 1; offset >= 0; offset--) buckets.set(dateOnly(new Date(+today - offset * dayMs)), 0);
    }
    const years = !days && filtered.length && today.getUTCFullYear() - Number(filtered[0].day.slice(0,4)) >= 3;
    for (const {day, amount} of filtered) {
      const key = days ? day : day.slice(0, years ? 4 : 7);
      if (days && !buckets.has(key)) continue;
      buckets.set(key, (buckets.get(key) || 0) + amount);
    }
    return [...buckets];
  }

  function drawChart(chart, values) {
    if (!values.some(([,value]) => value > 0)) {
      chart.innerHTML = '<p class="contribution-chart-empty quiet">No contributions in this selection.</p>';
      return;
    }
    const peak = Math.max(...values.map(([,value]) => value));
    chart.innerHTML = `<div class="contribution-bars" style="--contribution-columns:${values.length}" role="group" aria-label="Activity totals by UTC date">
      ${values.map(([date,count]) => `<button type="button" style="--contribution-size:${count / peak * 100}%"
        data-date="${date}" data-count="${count}" tabindex="-1" title="${date} · ${fmt(count)}" aria-label="${date}, ${fmt(count)}"><span></span></button>`).join('')}</div>
      <div class="contribution-axis"><span>${values[0][0]}</span>${values.length > 1 ? `<span>${values.at(-1)[0]}</span>` : ''}</div>
      <p class="quiet contribution-chart-detail" role="status">Select a bar to inspect its total · UTC dates</p>`;
    const bars = [...chart.querySelectorAll('button')];
    bars[0].tabIndex = 0;
    const show = bar => {
      chart.querySelector('.contribution-chart-detail').textContent = `${bar.dataset.date} · ${fmt(Number(bar.dataset.count))}`;
    };
    bars.forEach((bar,index) => {
      bar.onclick = () => show(bar);
      bar.onfocus = () => show(bar);
      bar.onkeydown = event => {
        const next = {ArrowLeft:index - 1, ArrowRight:index + 1, Home:0, End:bars.length - 1}[event.key];
        if (!bars[next]) return;
        event.preventDefault();
        bars.forEach(item => { item.tabIndex = item === bars[next] ? 0 : -1; });
        bars[next].focus();
      };
    });
  }

  function mount(host, user) {
    const admin = user.role === 'administrator';
    const permitted = admin ? cards : cards.filter(([key]) => key !== 'approved');
    const allowed = Object.entries(categories);
    host.innerHTML = `
      <section class="panel content-card contribution-panel"><h2 class="section-title">${icon('activity')} My Activity &amp; Contributions</h2>
        <dl class="contribution-stats">${permitted.map(([key,label,symbol]) =>
          `<div>${icon(symbol)}<dt>${label}</dt><dd data-contribution-stat="${key}">…</dd>${key === 'saved' ? '<small>Private workspace</small>' : ''}</div>`).join('')}</dl>
        <p class="quiet contribution-note">Verification and correction count unique patches. PDFs count once per analysis. Analysis and PDF totals before activity tracking are unavailable.</p>
        <p class="staff-message is-error" role="alert" data-contribution-error hidden></p>
      </section>
      <section class="panel content-card contribution-panel"><h2 class="section-title">${icon('bar-chart-3')} Contribution Activity Chart</h2>
        <div class="contribution-filters"><div><label for="contribution-period">Period</label><select id="contribution-period" data-contribution-period>${periods.map(([value,text]) =>
          `<option value="${value}"${value === 30 ? ' selected' : ''}>${text}</option>`).join('')}</select></div>
        <div><label for="contribution-category">Activity</label><select id="contribution-category" data-contribution-category>${allowed.map(([value,text]) =>
          `<option value="${value}">${text}</option>`).join('')}</select></div></div>
        <div data-contribution-chart><p class="contribution-chart-empty quiet" role="status">Loading activity…</p></div>
      </section>
      <section class="panel content-card contribution-panel"><div class="contribution-heading">
        <h2 class="section-title">${icon('history')} Recent Activity</h2><a class="source-link" href="#my-activity">View All Activity</a></div>
        <div data-contribution-recent><p class="quiet" role="status">Loading recent activity…</p></div>
      </section>`;
    const field = key => host.querySelector(`[data-contribution-stat="${key}"]`);
    const error = host.querySelector('[data-contribution-error]');
    const chart = host.querySelector('[data-contribution-chart]');
    const recent = host.querySelector('[data-contribution-recent]');
    const period = host.querySelector('[data-contribution-period]');
    const category = host.querySelector('[data-contribution-category]');
    let data, sequence = 0, timer;
    const updateSaved = () => {
      field('saved').textContent = fmt(window.countPersonalSavedAnalyses(user.id));
    };
    const renderChart = () => { if (data) drawChart(chart, chartBuckets(data.series, Number(period.value), category.value)); };
    period.onchange = category.onchange = renderChart;
    async function refresh() {
      const revision = ++sequence;
      clearTimeout(timer);
      updateSaved();
      try {
        const result = await dataFor(user);
        if (!host.isConnected || revision !== sequence) return;
        data = result;
        error.hidden = true;
        for (const [key] of permitted) if (key !== 'saved') field(key).textContent = fmt(result.stats[key]);
        recent.innerHTML = activityRows(result.rows);
        renderChart();
        if (result.running_jobs && !document.hidden) timer = setTimeout(() => {
          if (host.isConnected && !document.hidden) refresh();
        }, cacheMs);
      } catch (failure) {
        if (!host.isConnected || revision !== sequence) return;
        error.textContent = failure.message;
        error.hidden = false;
        for (const [key] of permitted) if (key !== 'saved') field(key).textContent = 'Unavailable';
        recent.innerHTML = chart.innerHTML = '<p class="quiet">Activity data is unavailable.</p>';
      }
    }
    visible = {host, user, refresh, updateSaved};
    refresh();
  }

  function history(root) {
    root.innerHTML = `${window.terraStaff.header('My Activity', 'Activity recorded for this staff account.')}
      <section class="panel content-card contribution-panel">
      <a class="source-link" href="#profile">Back to Profile Settings</a><div data-personal-events aria-live="polite"></div></section>`;
    const container = root.querySelector('[data-personal-events]');
    let sequence = 0;
    async function load(offset) {
      const current = ++sequence;
      container.setAttribute('aria-busy','true');
      try {
        const data = await window.terraStaff.api('/contributions/history?offset=' + offset);
        if (!container.isConnected || current !== sequence) return;
        container.innerHTML = activityRows(data.rows) + (data.total > 25 ? `<div class="staff-pagination">
          <button class="button" type="button" data-previous ${offset ? '' : 'disabled'}>Previous</button>
          <span>${offset + 1}–${Math.min(offset + 25,data.total)} of ${fmt(data.total)}</span>
          <button class="button" type="button" data-next ${offset + 25 < data.total ? '' : 'disabled'}>Next</button></div>` : '');
        container.querySelector('[data-previous]')?.addEventListener('click', () => load(offset - 25));
        container.querySelector('[data-next]')?.addEventListener('click', () => load(offset + 25));
      } catch (failure) {
        if (current === sequence) container.textContent = failure.message;
      } finally {
        if (current === sequence) container.removeAttribute('aria-busy');
      }
    }
    load(0);
  }

  function monitor(root) {
    const staff = window.terraStaff;
    const measures = cards.filter(([key]) => key !== 'approved');
    const collection = [['jobs','Collection jobs'],['quality_rejected','Quality rejections'],['duplicates','Duplicates'],
      ['submitted','Pending contributions'],['approved','Approved contributions'],['declined','Rejected contributions']];
    root.innerHTML = `${staff.header('Researcher Monitoring', 'View contribution counts and shared dataset revisions.')}
      <div class="staff-actions"><a class="button" href="#admin">User management</a><a class="button" href="#admin/applications">Researcher Applications</a>
        <a class="button button-primary" href="#admin/contributions">Review Dataset Contributions</a></div>
      <section class="panel content-card">
        <form class="staff-filter" data-monitor-filters>
          <label>Researcher<input type="search" name="search" maxlength="120" placeholder="Name or username"></label>
          <label>Account status<select name="status"><option value="">All statuses</option>${['Pending','Approved','Rejected','Suspended'].map(status =>
            `<option value="${status.toUpperCase()}">${status}</option>`).join('')}</select></label>
          <button type="submit" class="button">Apply Filters</button>
        </form>
        <div data-monitor-results aria-live="polite">Loading researchers…</div>
      </section>`;
    const form = root.querySelector('[data-monitor-filters]');
    const results = root.querySelector('[data-monitor-results]');
    let offset = 0, sequence = 0;
    const stat = (user,key) => fmt(key === 'saved' ? user.saved : user.stats[key]);
    async function load() {
      const current = ++sequence;
      const query = new URLSearchParams({offset});
      for (const [key,value] of new FormData(form)) if (value) query.set(key,value);
      try {
        const {users,total} = await staff.api('/researchers?' + query);
        if (current !== sequence || !results.isConnected) return;
        if (!users.length && offset) { offset = 0; return load(); }
        if (!users.length) { results.textContent = 'No researcher accounts match these filters.'; return; }
        results.innerHTML = `<div class="table-wrap researcher-monitor-table" tabindex="0" aria-label="Researcher contributions">
          <table class="data-table"><thead><tr><th>Researcher</th><th>Username</th><th>Account Status</th>
            <th>Member Since</th><th>Last Active</th>${[...measures,...collection].map(([,label]) => `<th>${label}</th>`).join('')}<th>Actions</th></tr></thead>
          <tbody>${users.map(user => `<tr><th scope="row"><span class="researcher-monitor-name">
            <span class="staff-avatar">${user.photo_version ? `<img src="${escape(window.apiURL('/api/staff/researchers/' + encodeURIComponent(user.id) + '/photo'))}" alt="" loading="lazy">` : escape(user.full_name.split(/\s+/).slice(0,2).map(word => word[0]).join('').toUpperCase())}</span>
            ${escape(user.full_name)}</span></th><td>${escape(user.username)}</td><td>${window.terraReviewer.statusBadge(user.account_status)}</td>
            <td>${escape(window.formatDate(user.created_at))}</td><td>${escape(window.formatDate(user.last_active))}</td>
            ${measures.map(([key]) => `<td>${stat(user,key)}</td>`).join('')}
            ${collection.map(([key]) => `<td>${fmt(user.dataset?.[key])}</td>`).join('')}
            <td><button type="button" class="button" data-monitor-open="${escape(user.id)}">View Contributions</button></td></tr>`).join('')}</tbody></table>
          </div><div class="staff-pagination"><button type="button" class="button" data-monitor-step="-15" ${offset ? '' : 'disabled'}>Previous</button>
          <span>${offset + 1}–${Math.min(offset + 15,total)} of ${fmt(total)}</span>
          <button type="button" class="button" data-monitor-step="15" ${offset + 15 < total ? '' : 'disabled'}>Next</button></div>`;
        results.querySelectorAll('[data-monitor-step]').forEach(button => button.onclick = () => { offset += Number(button.dataset.monitorStep); load(); });
        results.querySelectorAll('[data-monitor-open]').forEach(button => button.onclick = () =>
          openResearcher(users.find(user => user.id === button.dataset.monitorOpen),button));
      } catch (error) { if (current === sequence && results.isConnected) results.textContent = error.message; }
    }
    form.onsubmit = event => { event.preventDefault(); offset = 0; load(); };
    load();
  }

  function openResearcher(user, trigger) {
    const dialog = document.createElement('dialog');
    dialog.className = 'panel staff-user-dialog researcher-monitor-dialog';
    dialog.setAttribute('aria-labelledby','researcher-monitor-heading');
    dialog.innerHTML = `<h2 id="researcher-monitor-heading">Researcher Contributions</h2>
      <p>${escape(user.full_name)} · ${escape(user.username)}</p>
      <form class="staff-filter">
        <label>From<input type="date" name="start"></label><label>Through<input type="date" name="end"></label>
        <label>Activity<select name="kind"><option value="">All activity</option>${Object.entries(categories).filter(([id]) => id !== 'all').map(([id,label]) =>
          `<option value="${id}">${label}</option>`).join('')}</select></label>
        <button class="button" type="submit">Apply Filters</button><button class="button" type="button" data-close-monitor>Close</button></form>
        <div data-monitor-details aria-live="polite">Loading contributions…</div>`;
    const form = dialog.querySelector('form');
    const details = dialog.querySelector('[data-monitor-details]');
    let sequence = 0;
    const close = () => dialog.close();
    dialog.querySelector('[data-close-monitor]').onclick = close;
    window.addEventListener('hashchange',close);
    dialog.addEventListener('close',() => {
      window.removeEventListener('hashchange',close);
      dialog.remove();
      if (trigger.isConnected) trigger.focus();
    },{once:true});
    async function load() {
      const current = ++sequence;
      const filter = new URLSearchParams();
      for (const [key,value] of new FormData(form)) if (value) filter.set(key,value);
      try {
        const data = await window.terraStaff.api('/researchers/' + encodeURIComponent(user.id) + '/contributions?' + filter);
        if (current !== sequence || !dialog.open) return;
        details.innerHTML = `<dl class="contribution-stats">${cards.filter(([key]) => key !== 'approved').map(([key,label,symbol]) =>
          `<div>${icon(symbol)}<dt>${label}</dt><dd>${fmt(key === 'saved' ? data.saved : data.stats[key])}</dd></div>`).join('')}</dl>
          <h3>Contribution Activity</h3><div data-monitor-chart></div>
          <h3>Recent Activity</h3>${activityRows(data.rows)}
          <h3>Shared Dataset Revisions</h3>${data.shared_revisions.length ? `<div class="table-wrap panel-scroll" tabindex="0" aria-label="Shared dataset revisions">
          <table class="data-table"><thead><tr><th>Patch</th><th>Previous Class</th><th>Verified Class</th><th>Status</th><th>Time</th></tr></thead>
          <tbody>${data.shared_revisions.map(row => `<tr><th scope="row">${escape(row.patch_id)}</th>
            <td>${escape(row.previous_label || '—')}</td><td>${escape(row.label || '—')}</td><td>${escape(row.status)}</td>
            <td>${escape(window.formatDate(row.stamp))}</td></tr>`).join('')}</tbody></table></div>` : '<p class="quiet">No attributed shared dataset revisions match these filters.</p>'}`;
        drawChart(details.querySelector('[data-monitor-chart]'),chartBuckets(data.series,0,'all'));
      } catch (error) { if (current === sequence && dialog.open) details.textContent = error.message; }
    }
    form.onsubmit = event => { event.preventDefault(); load(); };
    document.body.append(dialog);
    dialog.showModal();
    load();
  }

  function mountDashboard(host, user) {
    dataFor(user).then(data => {
      if (!host.isConnected) return;
      for (const [key, value] of Object.entries(data.stats)) {
        const output = host.querySelector(`[data-personal-total="${key}"]`);
        if (output) output.textContent = fmt(value);
      }
    }).catch(() => {
      if (host.isConnected) host.querySelectorAll('[data-personal-total]').forEach(output => { output.textContent = 'Unavailable'; });
    });
  }

  window.terraContributions = {mount, history, invalidate, monitor, mountDashboard};
})();
