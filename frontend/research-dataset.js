(() => {
  'use strict';
  const statuses = {pending_verification:'Pending Verification',verified:'Verified',submitted:'Pending Administrator Approval',
    approved:'Approved',rejected:'Rejected',further_review:'Further Review'};
  const escape = value => window.escapeHTML(value ?? '');
  const number = value => Number(value || 0).toLocaleString();

  async function request(path, body) {
    const response = await window.terraStaff.request('/api/studio/contributions' + path, body ?
      {method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)} : {});
    const result = await response.json();
    if (!response.ok) throw new Error(typeof result.detail === 'string' ? result.detail : 'Could not update contributions.');
    return result;
  }

  function panel(host, admin, classes = []) {
    host.innerHTML = `<form class="studio-filter" data-contribution-filters>
      <label>Patch search<input name="search" type="search" maxlength="160" placeholder="Patch ID or filename"></label>
      <label>Location<input name="region" type="search" maxlength="120" placeholder="Region or site"></label>
      ${classes.length ? `<label>Class<select name="label"><option value="">All classes</option>${classes.map(label => `<option value="${escape(label)}">${escape(window.formatClass(label))}</option>`).join('')}</select></label>` : ''}
      <label>Contribution status<select name="status"><option value="">All statuses</option>${Object.entries(statuses)
          .map(([value,label]) => `<option value="${value}" ${admin && value === 'submitted' ? 'selected' : ''}>${label}</option>`).join('')}</select></label>
      <button class="button" type="submit">Apply Filters</button></form>
      <p class="quiet" data-contribution-note role="status"></p><div data-research-results aria-live="polite"></div>`;
    const filters = host.querySelector('[data-contribution-filters]');
    const results = host.querySelector('[data-research-results]');
    const note = host.querySelector('[data-contribution-note]');
    const eligible = row => admin ? row.status === 'submitted' :
      ['verified','rejected','further_review'].includes(row.status) && row.review_status === 'Accepted';
    let offset = 0, sequence = 0;
    async function load() {
      const revision = ++sequence;
      const query = new URLSearchParams({offset});
      for (const [key,value] of new FormData(filters)) if (String(value).trim()) query.set(key,value);
      results.setAttribute('aria-busy','true');
      try {
        const {rows,total} = await request('?' + query);
        if (revision !== sequence || !results.isConnected) return;
        if (!rows.length && offset > 0) { offset = 0; return load(); }
        results.innerHTML = rows.length ? `<form data-contribution-decision>
          <div class="table-wrap panel-scroll" tabindex="0" aria-label="Contribution patches"><table class="data-table"><thead>
            <tr><th>Select</th><th>Patch</th><th>Status</th><th>AI label</th><th>Verified label</th><th>Collected</th><th>Location</th><th>Decision note</th></tr></thead>
            <tbody>${rows.map(row => `<tr><td>${eligible(row) ? `<input type="checkbox" name="id" value="${escape(row.patch_id)}" aria-label="Select ${escape(row.patch_id)}">` : ''}</td>
              <th scope="row"><a class="source-link" target="_blank" rel="noopener" href="/api/studio/patches/${encodeURIComponent(row.patch_id)}/image">${escape(row.patch_id)}</a>
              ${admin ? `<small class="quiet"> · ${escape(row.reviewer || 'Pending verification')}</small>` : ''}</th>
              <td>${statuses[row.status]}</td><td>${escape(window.formatClass(row.ai_label) || '—')}</td>
              <td>${escape(window.formatClass(row.human_verified_label) || '—')}</td><td>${escape(window.formatDate(row.created))}</td>
              <td>${Number.isFinite(row.latitude) ? `${row.latitude.toFixed(5)}, ${row.longitude.toFixed(5)}` : '—'}</td>
              <td>${escape(row.decision_note || '—')}</td></tr>`).join('')}</tbody></table></div>
          ${rows.some(eligible) ? `<div class="studio-actions">
            <button class="button" type="button" data-select-contributions>Select all on this page</button>
            ${admin ? '<label>Decision reason <input name="note" maxlength="1200"></label><button class="button button-primary" value="approved">Approve</button><button class="button" value="rejected">Reject</button><button class="button" value="further_review">Request Further Review</button>' :
              '<button class="button button-primary" value="submit">Submit for Administrator Approval</button>'}
          </div>` : ''}</form>
          <div class="staff-pagination"><button class="button" type="button" data-contribution-page="-24" ${offset ? '' : 'disabled'}>Previous</button>
          <span>${offset + 1}–${Math.min(offset + 24,total)} of ${number(total)}</span>
          <button class="button" type="button" data-contribution-page="24" ${offset + 24 < total ? '' : 'disabled'}>Next</button></div>` :
          '<p class="quiet">No contribution patches match these filters.</p>';
        results.querySelectorAll('[data-contribution-page]').forEach(button => button.onclick = () => {
          offset += Number(button.dataset.contributionPage);
          load();
        });
        const form = results.querySelector('[data-contribution-decision]');
        if (!form) return;
        form.querySelector('[data-select-contributions]')?.addEventListener('click',() => {
          const boxes = [...form.querySelectorAll('[name="id"]')];
          const checked = boxes.some(box => !box.checked);
          boxes.forEach(box => { box.checked = checked; });
        });
        form.onsubmit = async event => {
          event.preventDefault();
          const body = new FormData(form);
          const ids = body.getAll('id');
          const action = event.submitter.value;
          if (!ids.length) { note.textContent = 'Select at least one eligible patch.'; return; }
          if (admin && action !== 'approved' && !String(body.get('note') || '').trim()) { note.textContent = 'Enter a decision reason.'; return; }
          const confirmed = await window.confirmTerraScope({
            title:admin ? `Apply decision to ${ids.length} selected patches?` : `Submit ${ids.length} selected patches?`,
            message:admin ? 'The account owner will receive your decision.' : 'An administrator will review the verified labels.',
            confirmLabel:admin ? 'Apply Decision' : 'Submit Patches', trigger:event.submitter,
          });
          if (!confirmed || !form.isConnected) return;
          try {
            const data = await request(admin ? '/decide' : '/submit', admin ? {action,note:body.get('note'),ids} : {ids});
            note.textContent = `${data.updated} patches updated.`;
            window.terraReviewer.refreshNotifications();
            load();
          } catch (error) { note.textContent = error.message; }
        };
      } catch (error) { if (revision === sequence && results.isConnected) note.textContent = error.message; }
      finally { if (revision === sequence) results.removeAttribute('aria-busy'); }
    }
    filters.onsubmit = event => { event.preventDefault(); offset = 0; load(); };
    load();
  }

  function library(host, classes) {
    host.innerHTML = '<details class="panel studio-card"><summary>My Dataset Contributions</summary><div data-research-library></div></details>';
    const details = host.querySelector('details');
    details.addEventListener('toggle',() => {
      const results = host.querySelector('[data-research-library]');
      if (details.open && !results.hasChildNodes()) panel(results,false,classes);
    });
  }

  function admin(root) {
    root.innerHTML = `${window.terraStaff.header('Dataset Contribution Approvals','Review verified patches submitted by Researchers.')}
      <div class="staff-actions"><a class="button" href="#admin/researchers">Researcher Monitoring</a></div>
      <section class="panel content-card" data-approval-queue></section>`;
    panel(root.querySelector('[data-approval-queue]'),true);
  }

  window.terraResearchDataset = {library,admin};
})();
