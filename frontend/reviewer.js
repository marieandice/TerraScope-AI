(() => {
  'use strict';

  const staff = window.terraStaff;
  const escape = value => window.escapeHTML(value ?? '');
  const date = value => window.formatDate(value);
  const number = value => Number(value || 0).toLocaleString();
  const statuses = {PENDING:'Pending', APPROVED:'Approved', REJECTED:'Rejected', SUSPENDED:'Suspended'};
  const decisions = {approve:'Approve', reject:'Reject', reconsider:'Reconsider', suspend:'Suspend', reactivate:'Reactivate'};
  const available = {PENDING:['approve','reject'], APPROVED:['suspend'], REJECTED:['reconsider'], SUSPENDED:['reactivate']};
  const explained = new Set(['reject','suspend']);
  const decisionPrompts = {
    approve: label => ['Approve researcher application?', `Grant researcher access to ${label}.`, 'Approve Application', 'circle-check'],
    reject: label => ['Reject researcher application?', `Reject ${label}’s application and show the reason you entered.`, 'Reject Application', 'x'],
    reconsider: label => ['Reopen researcher application?', `Move ${label}’s application back to Pending.`, 'Reopen Application', 'history'],
    suspend: label => ['Suspend researcher access?', `Suspend ${label}’s access and show the reason you entered.`, 'Suspend Access', 'shield'],
    reactivate: label => ['Reactivate researcher access?', `Restore researcher access for ${label}.`, 'Reactivate Access', 'circle-check'],
  };
  const pageSize = 25;
  let confirmation;
  let unread = null;
  let notificationOwner;
  let notificationSequence = 0;

  function statusBadge(status) {
    return `<span class="reviewer-status reviewer-status--${statuses[status]?.toLowerCase() || 'unknown'}">${statuses[status] || 'Unavailable'}</span>`;
  }

  function guidelines() {
    return `<details class="reviewer-guidelines"><summary>Researcher guidelines and privacy notice</summary>
      <div class="panel-scroll" role="region" aria-label="Researcher guidelines and privacy notice" tabindex="0">
      <p>Verify labels against the satellite imagery, mark ambiguous patches for further review, and keep dataset material within authorized TerraScope workflows.</p>
      <p>TerraScope stores your application details and activity in its staff database. Administrators use these details to decide and manage researcher access.
      Your display name and account ID are recorded with new verifications. Keep passwords and personal information out of review notes.</p>
      </div></details>`;
  }

  function renderRegistration(root) {
    root.innerHTML = `<div class="staff-entry staff-entry--landscape staff-entry--centerable reviewer-entry">
      ${staff.staffLandscapeHero()}
      <section class="staff-signin reviewer-registration" aria-labelledby="reviewer-registration-title">
        <header>${staff.staffCardBrand()}
          <h1 id="reviewer-registration-title">Become a TerraScope AI <em>Researcher</em></h1>
          <p>Help verify satellite imagery and improve land-cover labels.</p></header>
        <p class="staff-public-note">${window.icon('info')}<span>Researcher accounts require administrator approval.</span></p>
        <form class="staff-login-form reviewer-registration-form">
          <div class="reviewer-fields">
            <label>Full name<input name="full_name" autocomplete="name" maxlength="80" required></label>
            <label>Username<input name="username" autocomplete="username" autocapitalize="none" spellcheck="false" minlength="3" maxlength="48" pattern="[A-Za-z0-9][A-Za-z0-9_.\\-]+" aria-describedby="reviewer-username-error" required><small id="reviewer-username-error" class="reviewer-field-error"></small></label>
            <label>Email address<input name="email" type="email" autocomplete="email" maxlength="254" aria-describedby="reviewer-email-error" required><small id="reviewer-email-error" class="reviewer-field-error"></small></label>
            <label><span>Organization or school <small>(optional)</small></span><input name="organization" autocomplete="organization" maxlength="150"></label>
            <div class="staff-labeled-field"><span aria-hidden="true">Password</span>${staff.password('password','Password','new-password','')}</div>
            <div class="staff-labeled-field"><span aria-hidden="true">Confirm password</span>${staff.password('confirm_password','Confirm password','new-password','')}</div>
          </div>
          <div class="reviewer-strength"><meter min="0" max="4" value="0" aria-label="Estimated password strength"></meter><span data-strength>Use at least 12 characters.</span></div>
          <label>Reason for applying<textarea name="reason" rows="3" maxlength="2000" required></textarea></label>
          <label><span>Relevant experience <small>(optional)</small></span><textarea name="experience" rows="2" maxlength="2000"></textarea></label>
          ${guidelines()}
          <label class="reviewer-agree"><input name="agreed" type="checkbox" required> I agree to the researcher guidelines and privacy notice.</label>
          ${staff.message}
          <button class="staff-submit" type="submit">Submit Application</button>
          <div class="reviewer-return"><a class="staff-guest" href="#login">Back to Login</a><a class="staff-guest" href="#dashboard">${window.icon('globe')}Continue as Guest</a></div>
        </form>
      </section></div>`;
    staff.bindPassword(root);
    const form = root.querySelector('form');
    staff.bindCardCentering(form.elements.full_name);
    const {password, confirm_password, reason} = form.elements;
    const strength = form.querySelector('meter');
    const strengthText = form.querySelector('[data-strength]');
    const identityFields = [
      [form.elements.username, 'reviewer-username-error', 'Use 3–48 letters, numbers, periods, underscores, or hyphens. Start with a letter or number.'],
      [form.elements.email, 'reviewer-email-error', 'Enter a valid email address.'],
    ];
    function validate() {
      const value = password.value;
      const varieties = [/[a-z]/, /[A-Z]/, /[0-9]/, /[^a-zA-Z0-9]/].filter(pattern => pattern.test(value)).length;
      strength.value = value.length < 12 ? (value.length > 0 ? 1 : 0) :
        Math.min(4, 2 + Number(value.length >= 16) + Number(varieties >= 3));
      strengthText.textContent = value.length < 12 ? 'Use at least 12 characters.' :
        ['','','Fair password strength','Good password strength','Strong password'][strength.value];
      confirm_password.setCustomValidity(confirm_password.value && confirm_password.value !== value ? 'The passwords must match.' : '');
      reason.setCustomValidity(reason.value && !reason.value.trim() ? 'Enter a reason for applying.' : '');
      for (const [input, id, text] of identityFields) {
        input.setCustomValidity('');
        const invalid = Boolean(input.value && (!input.validity.valid ||
          (input.name === 'username' && input.value.length < 3) ||
          (input.name === 'email' && !/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(input.value))));
        input.setAttribute('aria-invalid', String(invalid));
        const feedback = form.querySelector('#' + id);
        feedback.textContent = invalid ? text : '';
        input.setCustomValidity(invalid ? text : '');
      }
    }
    form.addEventListener('input', validate);
    form.addEventListener('change', validate);
    form.onsubmit = event => {
      event.preventDefault();
      validate();
      if (!form.reportValidity()) return;
      staff.submit(form, async fields => {
        fields.agreed = Boolean(fields.agreed);
        confirmation = await staff.api('/reviewer-registration', 'POST', fields, false);
        try { sessionStorage.setItem('terrascope.applicationConfirmation', JSON.stringify(confirmation)); } catch {}
        location.hash = 'application/submitted';
      }, 'Submitting…');
    };
  }

  function detailRow(label, value) {
    return `<div><dt>${label}</dt><dd>${escape(value || '—')}</dd></div>`;
  }

  function renderSubmitted(root) {
    if (!confirmation) {
      try { confirmation = JSON.parse(sessionStorage.getItem('terrascope.applicationConfirmation')); } catch {}
    }
    if (!confirmation) {
      root.innerHTML = `<section class="panel content-card reviewer-result"><h1>Researcher applications</h1>
        <p>Sign in to see the current status of your application.</p>
        <div class="staff-actions"><a class="button button-primary" href="#application/status">Check Application Status</a><a class="button" href="#apply">Apply to become a Researcher</a></div></section>`;
      return;
    }
    root.innerHTML = `<section class="panel content-card reviewer-result"><h1>Application successfully submitted</h1>
      <p>Your researcher application has been received. An administrator will review your request before granting access to the Dataset Studio.</p>
      <dl class="detail-list">${detailRow('Application reference number', confirmation.id)}${detailRow('Date submitted',date(confirmation.submitted_at))}
        <div><dt>Status at submission</dt><dd>${statusBadge('PENDING')}</dd></div></dl>
      <div class="staff-actions"><a class="button button-primary" href="#application/status">Check Application Status</a><a class="button" href="#login">Back to Login</a><a class="button" href="#dashboard">Continue as Guest</a></div></section>`;
  }

  async function renderStatus(root) {
    root.innerHTML = `<section class="panel content-card reviewer-result"><h1>Researcher application status</h1><p data-reviewer-status role="status">Loading your status…</p></section>`;
    const panel = root.querySelector('.reviewer-result');
    try {
      const application = await staff.api('/reviewer-status');
      if (!panel.isConnected) return;
      const copy = {
        PENDING:['Application Pending','An administrator is reviewing your application. You can still use the public satellite analysis tools.'],
        APPROVED:['Application Approved','Your researcher access is available.'],
        REJECTED:['Application Rejected','An administrator declined the request for researcher access.'],
        SUSPENDED:['Account Suspended','An administrator has suspended your Dataset Studio access.'],
      }[application.account_status];
      panel.innerHTML = `<h1>${copy[0]}</h1><p>${copy[1]}</p><dl class="detail-list">
        ${application.id ? detailRow('Application reference number', application.id) : ''}
        ${application.submitted_at ? detailRow('Date submitted',date(application.submitted_at)) : ''}
        <div><dt>Status</dt><dd>${statusBadge(application.account_status)}</dd></div>
        ${application.reviewed_at ? detailRow('Last decision',date(application.reviewed_at)) : ''}</dl>
        ${application.reason ? `<div class="reviewer-reason"><h2>Decision reason</h2><p>${escape(application.reason)}</p></div>` : ''}
        <div class="staff-actions">
          ${application.account_status === 'APPROVED' ? `<a class="button button-primary" href="${staff.user()?'#studio/review':'#login'}">${staff.user()?'Open Dataset Studio':'Sign in for researcher access'}</a>` : ''}
          <button type="button" class="button" data-refresh-status>Refresh status</button>
          <a class="button" href="#notifications">View notifications</a><a class="button" href="#dashboard">Continue as Guest</a>
        </div>`;
      panel.querySelector('[data-refresh-status]').onclick = () => renderStatus(root);
    } catch (error) {
      if (panel.isConnected) panel.querySelector('[data-reviewer-status]').textContent = error.message;
    }
  }

  function applyBadge() {
    const bell = document.querySelector('[data-reviewer-notification-bell]');
    if (!bell) return;
    const badge = bell.querySelector('[data-unread-notifications]');
    badge.textContent = number(unread);
    badge.hidden = !unread;
    bell.setAttribute('aria-label', unread === null ? 'Notifications' : `Notifications, ${unread} unread`);
  }

  async function refreshNotifications() {
    const owner = staff.account()?.id;
    if (!owner) return;
    if (owner !== notificationOwner) {
      notificationOwner = owner;
      unread = null;
      applyBadge();
    }
    const sequence = ++notificationSequence;
    try {
      const data = await staff.api('/notifications/count');
      if (staff.account()?.id === owner && sequence === notificationSequence) {
        unread = data.unread;
        applyBadge();
      }
    } catch {}
  }

  function notificationBell() {
    return `<a class="button reviewer-bell" href="#notifications" data-reviewer-notification-bell aria-label="Notifications" title="Notifications">
      ${window.icon('bell')}<span data-unread-notifications hidden></span></a>`;
  }

  document.addEventListener('visibilitychange', () => { if (!document.hidden) refreshNotifications(); });
  setInterval(() => { if (!document.hidden) refreshNotifications(); }, 20000);

  function pagination(total, offset) {
    return `<div class="staff-pagination">
      <button type="button" class="button" data-reviewer-page="-${pageSize}" ${offset === 0 ? 'disabled' : ''}>Previous</button>
      <span>${number(total)} results</span>
      <button type="button" class="button" data-reviewer-page="${pageSize}" ${offset + pageSize >= total ? 'disabled' : ''}>Next</button></div>`;
  }

  function bindPageButtons(container, move) {
    container.querySelectorAll('[data-reviewer-page]').forEach(button => {
      button.onclick = () => move(Number(button.dataset.reviewerPage));
    });
  }

  function renderNotifications(root) {
    const admin = staff.user()?.role === 'administrator';
    root.innerHTML = `${staff.header('Notifications')}<section class="panel content-card reviewer-inbox">
      <label class="reviewer-agree"><input type="checkbox" data-only-unread> Unread only</label>
      <div data-reviewer-inbox aria-live="polite">Loading notifications…</div></section>`;
    const inbox = root.querySelector('[data-reviewer-inbox]');
    const onlyUnread = root.querySelector('[data-only-unread]');
    let offset = 0, sequence = 0;
    async function read(id) {
      await staff.api('/notifications/' + id + '/read', 'POST', {});
      refreshNotifications();
    }
    async function load() {
      const current = ++sequence;
      try {
        const data = await staff.api(`/notifications?offset=${offset}&unread_only=${onlyUnread.checked}`);
        if (current !== sequence || !inbox.isConnected) return;
        unread = data.unread;
        applyBadge();
        if (!data.rows.length && offset > 0) { offset = 0; return load(); }
        inbox.innerHTML = data.rows.length ? `<ol class="reviewer-notification-list">${data.rows.map(note => {
          const contribution = note.type === 'research_submission' || note.type === 'research_decision';
          const canOpen = contribution || Boolean(admin && note.application_id) || (!admin && note.type.startsWith('reviewer_'));
          const path = contribution ? (admin ? '#admin/contributions' : '#studio/library') :
            admin ? `#admin/applications/${encodeURIComponent(note.application_id)}` : '#application/status';
          return `<li class="${note.read_at ? '' : 'is-unread'}"><strong>${escape(note.title)}</strong>
            <small>${escape(date(note.created_at))} · ${note.read_at ? 'Read' : 'Unread'}</small>
            <p>${escape(note.message)}</p>${note.applicant_name ? `<p>Applicant · ${escape(note.applicant_name)}</p>` : ''}
            <div class="staff-actions">${canOpen ? `<a class="button" data-read-notification="${note.id}" href="${path}">${contribution ? 'View Contributions' : admin?'View Application':'Check Application Status'}</a>` : ''}
              ${note.read_at ? '' : `<button type="button" class="button" data-mark-notification="${note.id}">Mark as read</button>`}
              <button type="button" class="button" data-delete-notification="${note.id}">Delete notification</button></div></li>`;
        }).join('')}</ol>${pagination(data.total, offset)}` : '<p class="quiet">No notifications in this view.</p>';
        inbox.querySelectorAll('[data-read-notification]').forEach(link => link.onclick = () => {
          read(link.dataset.readNotification).catch(() => {});
        });
        inbox.querySelectorAll('[data-mark-notification]').forEach(button => button.onclick = async () => {
          button.disabled = true;
          try { await read(button.dataset.markNotification); await load(); }
          catch (error) { window.notifyTerraScope?.(error.message); button.disabled = false; }
        });
        inbox.querySelectorAll('[data-delete-notification]').forEach(button => button.onclick = async () => {
          if (!await window.confirmTerraScope({title:'Delete notification?', message:'Remove this notification from your inbox.',
            confirmLabel:'Delete Notification', danger:true, icon:'trash-2', trigger:button}) || !inbox.isConnected) return;
          button.disabled = true;
          try {
            await staff.api('/notifications/' + button.dataset.deleteNotification, 'DELETE');
            refreshNotifications();
            await load();
          } catch (error) { window.notifyTerraScope?.(error.message); button.disabled = false; }
        });
        bindPageButtons(inbox, step => { offset += step; load(); });
      } catch (error) { if (current === sequence) inbox.textContent = error.message; }
    }
    onlyUnread.onchange = () => { offset = 0; load(); };
    load();
  }

  function decisionControls(actions) {
    if (!actions.length) return '';
    return `<form class="staff-form reviewer-decision-form">
      ${actions.some(action => explained.has(action)) ? '<label>Reason shown to applicant<textarea name="reason" maxlength="2000" rows="2"></textarea><small>Required when rejecting or suspending an account.</small></label>' : ''}
      <label>Administrator note <small>(optional)</small><textarea name="note" maxlength="2000" rows="2"></textarea></label>
      ${staff.message}
      <div class="staff-actions">${actions.map(action => `<button type="submit" class="button ${action === 'approve' || action === 'reactivate' ? 'button-primary' : ''}" value="${action}">${decisions[action]}${['approve','reject'].includes(action)?' Application':''}</button>`).join('')}
        <button type="button" class="button" data-close-application>Close</button>
      </div></form>`;
  }

  function bindDecision(dialog, label, endpoint, done) {
    dialog.querySelector('[data-close-application]').onclick = () => dialog.close();
    const form = dialog.querySelector('form');
    if (!form) return;
    form.onsubmit = async event => {
      event.preventDefault();
      const action = event.submitter?.value;
      if (!action) return;
      const fields = Object.fromEntries(new FormData(form));
      const output = form.querySelector('[data-staff-message]');
      if (explained.has(action) && !fields.reason?.trim()) {
        output.textContent = 'Enter a reason for this decision.';
        output.classList.add('is-error');
        form.elements.reason.focus();
        return;
      }
      const [title, message, confirmLabel, icon] = decisionPrompts[action](label);
      const confirmed = await window.confirmTerraScope({
        title, message, confirmLabel, icon, danger:explained.has(action), trigger:event.submitter,
      });
      if (!confirmed || !dialog.open) return;
      const buttons = [...form.querySelectorAll('button')];
      buttons.forEach(button => { button.disabled = true; });
      output.classList.remove('is-error');
      output.textContent = 'Saving decision…';
      try {
        await staff.api(endpoint + '/' + action, 'POST', fields);
        dialog.close();
        window.notifyTerraScope?.('Researcher status updated.');
        refreshNotifications();
        await done();
      } catch (error) {
        output.classList.add('is-error');
        output.textContent = error.message;
        buttons.forEach(button => { button.disabled = false; });
      }
    };
  }

  function makeDialog() {
    const dialog = document.createElement('dialog');
    dialog.className = 'panel staff-user-dialog reviewer-dialog';
    dialog.setAttribute('aria-labelledby', 'reviewer-dialog-heading');
    document.body.append(dialog);
    const closeOnNavigation = () => dialog.close();
    window.addEventListener('hashchange', closeOnNavigation);
    dialog.addEventListener('close', () => {
      window.removeEventListener('hashchange', closeOnNavigation);
      dialog.remove();
    }, {once:true});
    return dialog;
  }

  function manageAccess(user, done) {
    const dialog = makeDialog();
    const action = user.account_status === 'APPROVED' ? 'suspend' : 'reactivate';
    dialog.innerHTML = `<h2 id="reviewer-dialog-heading">${decisions[action]} researcher access</h2><p>${escape(user.full_name)} · ${statusBadge(user.account_status)}</p>${decisionControls([action])}`;
    bindDecision(dialog, user.full_name, '/users/' + encodeURIComponent(user.id) + '/reviewer-access', done);
    dialog.showModal();
  }

  async function viewApplication(reference, done) {
    const dialog = makeDialog();
    dialog.innerHTML = '<h2 id="reviewer-dialog-heading">Researcher application</h2><p role="status">Loading application…</p><button class="button" type="button" data-close-application>Close</button>';
    dialog.querySelector('[data-close-application]').onclick = () => dialog.close();
    dialog.showModal();
    const endpoint = '/reviewer-applications/' + encodeURIComponent(reference);
    try {
      const data = await staff.api(endpoint);
      if (!dialog.open) return;
      dialog.innerHTML = `<h2 id="reviewer-dialog-heading">${escape(data.full_name)}</h2>
        <p>${escape(data.id)} · ${statusBadge(data.account_status)}</p>
        <dl class="detail-list">${detailRow('Username',data.username)}${detailRow('Email',data.email)}${detailRow('Organization or school',data.organization)}
          ${detailRow('Date submitted',date(data.submitted_at))}${detailRow('Agreed to',data.agreement_version)}</dl>
        <h3>Reason for applying</h3><p class="reviewer-multiline">${escape(data.reason)}</p>
        ${data.experience ? `<h3>Relevant experience</h3><p class="reviewer-multiline">${escape(data.experience)}</p>` : ''}
        <details class="reviewer-guidelines" open><summary>Application history</summary>
          <ol class="reviewer-history">${data.history.map(row => `<li>${statusBadge(row.status)} <strong>${escape(row.actor_name)}</strong><small>${escape(date(row.recorded_at))}</small>
            ${row.reason ? `<p>Reason · ${escape(row.reason)}</p>` : ''}${row.note ? `<p>Administrator note · ${escape(row.note)}</p>` : ''}</li>`).join('')}</ol></details>
        ${decisionControls(available[data.account_status] || []) || '<button class="button" type="button" data-close-application>Close</button>'}`;
      bindDecision(dialog, data.full_name, endpoint, done);
    } catch (error) {
      if (dialog.open) dialog.querySelector('[role="status"]').textContent = error.message;
    }
  }

  function renderApplications(root, reference) {
    root.innerHTML = `${staff.header('Researcher Applications','Review requests and manage researcher access.')}
      <div class="staff-actions"><a class="button" href="#admin">User management</a><a class="button" href="#notifications">Notifications</a></div>
      <div class="staff-admin-stats reviewer-stats" data-application-stats></div>
      <section class="panel content-card reviewer-applications">
        <form class="staff-filter" data-application-filters>
          <label>Search<input type="search" name="search" maxlength="254" placeholder="Name, email, organization, or reference"></label>
          <label>Status<select name="status"><option value="">All Applications</option>${Object.entries(statuses).map(([key,label])=>`<option value="${key}">${label}</option>`).join('')}</select></label>
          <label>Sort by<select name="sort"><option value="recent">Newest first</option><option value="oldest">Oldest first</option><option value="name">Name</option></select></label>
          <button type="submit" class="button">Apply filters</button>
        </form>
        <div data-application-results aria-live="polite">Loading applications…</div>
      </section>`;
    const results = root.querySelector('[data-application-results]');
    const stats = root.querySelector('[data-application-stats]');
    const filters = root.querySelector('form');
    let offset = 0, sequence = 0;
    async function load() {
      const current = ++sequence;
      const query = new URLSearchParams({offset});
      for (const [key,value] of new FormData(filters)) if (value) query.set(key,value);
      try {
        const data = await staff.api('/reviewer-applications?' + query);
        if (current !== sequence || !results.isConnected) return;
        if (!data.rows.length && offset > 0) { offset = 0; return load(); }
        stats.innerHTML = [['total','Total Applications'],['PENDING','Pending Approval'],['APPROVED','Approved Reviewers'],['REJECTED','Rejected Applications'],['SUSPENDED','Suspended Reviewers']]
          .map(([key,label])=>`<div><span>${label}</span><strong>${number(data.counts[key])}</strong></div>`).join('');
        results.innerHTML = data.rows.length ? `<div class="table-wrap"><table class="data-table"><thead><tr>
          <th>Application ID</th><th>Full Name</th><th>Username</th><th>Email</th><th>Organization</th><th>Date Submitted</th><th>Account Status</th><th>Actions</th></tr></thead>
          <tbody>${data.rows.map(row=>`<tr><th scope="row">${escape(row.id)}</th><td>${escape(row.full_name)}</td><td>${escape(row.username)}</td>
            <td>${escape(row.email)}</td><td>${escape(row.organization || '—')}</td><td>${escape(date(row.submitted_at))}</td>
            <td>${statusBadge(row.account_status)}</td><td><button class="button" type="button" data-view-application="${escape(row.id)}">View Application</button></td></tr>`).join('')}</tbody>
          </table></div>${pagination(data.total,offset)}` : '<p class="quiet">No researcher applications match these filters.</p>';
        results.querySelectorAll('[data-view-application]').forEach(button => button.onclick = () => viewApplication(button.dataset.viewApplication, load));
        bindPageButtons(results, step => { offset += step; load(); });
      } catch (error) { if (current === sequence) results.textContent = error.message; }
    }
    filters.onsubmit = event => { event.preventDefault(); offset = 0; load(); };
    load();
    if (reference) viewApplication(reference, load);
  }

  window.terraReviewer = {statusBadge, renderRegistration, renderSubmitted, renderStatus, notificationBell,
    refreshNotifications, renderNotifications, manageAccess, renderApplications};
})();
