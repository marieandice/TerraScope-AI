(() => {
  'use strict';

  let session = null;
  let onChange = () => {};
  const icon = name => window.icon(name);
  const escape = value => window.escapeHTML(value ?? '');
  const roleName = role => role === 'administrator' ? 'Administrator' : 'Researcher';
  const count = value => Number(value || 0).toLocaleString();
  const date = value => window.formatDate(value);
  const accountChangeKey = 'terrascope.account.changed';
  const tabNonce = Array.from(crypto.getRandomValues(new Uint32Array(4)), value => value.toString(16)).join('-');
  const lifetime = new AbortController();
  let switching = false;
  const noticeKey = 'terrascope.account.notice';
  let startupNotice = '';
  try {
    startupNotice = sessionStorage.getItem(noticeKey) || '';
    sessionStorage.removeItem(noticeKey);
  } catch {}

  function reloadWorkspace(route, announce = false, notice) {
    if (switching) return;
    switching = true;
    try { sessionStorage.removeItem('terrascope.applicationConfirmation'); } catch {}
    if (notice) {
      try { sessionStorage.setItem(noticeKey, notice); } catch {}
    }
    document.documentElement.style.visibility = 'hidden';
    lifetime.abort();
    if (announce) {
      try { localStorage.setItem(accountChangeKey, Date.now() + ':' + tabNonce); } catch {}
    }
    if (route) history.replaceState(null, '', '#' + route);
    location.reload();
  }

  window.addEventListener('storage', event => {
    if (event.key === accountChangeKey) reloadWorkspace();
  });
  window.addEventListener('pagehide', event => {
    if (event.persisted) document.documentElement.style.visibility = 'hidden';
  });
  window.addEventListener('pageshow', event => { if (event.persisted) reloadWorkspace(); });

  function setSession(value) {
    session = value?.user ? value : null;
    onChange();
  }

  async function request(path, options = {}, staff = true) {
    const headers = new Headers(options.headers);
    const method = options.method || 'GET';
    const current = session;
    if (staff) {
      headers.set('X-TerraScope-Account', session?.user.id || 'guest');
      headers.set('X-TerraScope-Tab', tabNonce);
    }
    if (method !== 'GET' && method !== 'HEAD') {
      if (staff && session) headers.set('X-TerraScope-CSRF', session.csrf);
      if (!staff) headers.set('X-TerraScope-Auth', '1');
    }
    const signal = options.signal ? AbortSignal.any([options.signal, lifetime.signal]) : lifetime.signal;
    const response = await fetch(window.apiURL(path), {...options, headers, signal, credentials:'same-origin', cache:'no-store'});
    if (staff && response.status === 401 && current) {
      reloadWorkspace('login', true, 'Your staff session expired. Sign in again.');
      throw new DOMException('Session ended', 'AbortError');
    }
    if (staff && response.status === 409 && (await response.clone().json().catch(() => ({}))).detail?.startsWith?.('The active account changed.')) {
      reloadWorkspace();
      throw new DOMException('Account changed', 'AbortError');
    }
    if (response.ok && session?.access === 'staff' &&
        ((path.startsWith('/api/studio') && method !== 'GET' &&
          (response.status !== 202 || ['/api/studio/jobs','/api/studio/export-jobs','/api/studio/offline/exports'].includes(path))) ||
         (path.startsWith('/api/studio/export/') && method === 'GET') ||
         (path.includes('/reviewer-access/') && method === 'POST') ||
         (path.startsWith('/api/staff/profile') && method !== 'GET'))) {
      window.terraContributions?.invalidate(session.user.id);
    }
    return response;
  }

  async function api(path, method = 'GET', body, staff = true) {
    const options = {method};
    if (body instanceof FormData) options.body = body;
    else if (body !== undefined) {
      options.headers = {'Content-Type':'application/json'};
      options.body = JSON.stringify(body);
    }
    const response = await request('/api/staff' + path, options, staff);
    const data = await response.json().catch(() => ({}));
    if (!response.ok) {
      const details = Array.isArray(data.detail) ? data.detail.map(({loc, msg}) => `${String(loc.at(-1)).replaceAll('_',' ')} · ${msg}`).join(' ') : data.detail;
      throw Object.assign(new Error(details || 'TerraScope could not complete that request.'), {
        status: response.status,
        detail: data.detail,
      });
    }
    return data;
  }

  async function signIn(fields) {
    try {
      return await api('/login', 'POST', fields, false);
    } catch (error) {
      const requiresRole = error.status === 422 && Array.isArray(error.detail) && error.detail.some(issue =>
        issue.type === 'missing' && issue.loc?.length === 2 && issue.loc[0] === 'body' && issue.loc[1] === 'role');
      if (!requiresRole) throw error;
    }

    // The previous server checks the password before reporting a role mismatch.
    try {
      return await api('/login', 'POST', {...fields, role: 'reviewer'}, false);
    } catch (error) {
      if (error.status !== 403 || error.detail !== 'Select Administrator to continue with this account.') throw error;
      return api('/login', 'POST', {...fields, role: 'administrator'}, false);
    }
  }

  async function submit(form, action, message = 'Working…') {
    const status = form.querySelector('[data-staff-message]');
    const button = form.querySelector('[type="submit"]');
    if (button.disabled) return;
    button.disabled = true;
    const label = button.innerHTML;
    button.textContent = message;
    form.setAttribute('aria-busy', 'true');
    status.textContent = '';
    status.className = 'staff-message';
    try { return await action(Object.fromEntries(new FormData(form))); }
    catch (error) {
      status.classList.add('is-error');
      status.textContent = error instanceof TypeError ? 'Could not reach TerraScope. Check that the server is running.' : error.message;
    } finally {
      form.removeAttribute('aria-busy');
      button.innerHTML = label;
      button.disabled = false;
    }
  }

  const symbols = {
    mail:'<rect x="2" y="4" width="20" height="16" rx="3"/><path d="m3 6 9 7 9-7"/>',
    lock:'<rect x="5" y="10" width="14" height="11" rx="2"/><path d="M8 10V7a4 4 0 1 1 8 0v3m-4 4v3"/>',
    eye:'<path d="M2 12s3.6-6.5 10-6.5 10 6.5 10 6.5-3.6 6.5-10 6.5S2 12 2 12Z"/><circle cx="12" cy="12" r="3"/>',
    login:'<path d="M13 3h6a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2h-6M3 12h12m-5-5 5 5-5 5"/>',
    users:'<circle cx="9" cy="7" r="4"/><path d="M2 21v-2a6 6 0 0 1 6-6h2a6 6 0 0 1 6 6v2m2-17a4 4 0 0 1 0 8m1 3a5 5 0 0 1 3 5v1"/>',
    shield:'<path d="m12 2 8 3v6c0 5-3 8-8 11-5-3-8-6-8-11V5l8-3Zm-4 9 3 3 5-5"/>',
  };
  const symbol = name => symbols[name] ? `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${symbols[name]}</svg>` : icon(name);
  const message = '<p class="staff-message" data-staff-message role="status" aria-live="polite"></p>';
  const password = (name, label, autocomplete = 'current-password', placeholder = label, { readOnly = false, visibleLabel = false } = {}) => {
    const fieldLabel = `<label ${visibleLabel ? '' : 'class="sr-only"'} for="staff-${name}">${label}</label>`;
    const toggleLabel = visibleLabel ? label.toLowerCase() : 'password';
    return `${visibleLabel ? fieldLabel : ''}<div class="staff-field">${visibleLabel ? '' : fieldLabel}${symbol('lock')}<input id="staff-${name}" type="password" name="${name}" placeholder="${placeholder}" autocomplete="${autocomplete}" maxlength="128" ${autocomplete === 'new-password' ? 'minlength="12"' : ''} ${readOnly ? 'readonly' : ''} required><button type="button" class="staff-peek" data-staff-peek="${toggleLabel}" aria-label="Show ${toggleLabel}">${symbol('eye')}</button></div>`;
  };

  function bindPassword(root) {
    root.querySelectorAll('[data-staff-peek]').forEach(button => {
      button.onclick = () => {
        const input = button.previousElementSibling;
        const reveal = input.type === 'password';
        input.type = reveal ? 'text' : 'password';
        button.setAttribute('aria-label', `${reveal ? 'Hide' : 'Show'} ${button.dataset.staffPeek || 'password'}`);
      };
    });
  }

  function staffLandscapeHero() {
    const tools = [
      ['layers', 'Analyze Imagery', 'analysis'],
      ['chart-no-axes-column-increasing', 'Monitor Change', 'dashboard'],
      ['crosshair', 'Extract Insights', 'history'],
    ];
    return `<section class="staff-landscape-hero" aria-label="TerraScope satellite tools">
      <a class="staff-landscape-brand" href="#dashboard">${icon('orbit')}<strong>TerraScope AI</strong><span>Earth Observation</span></a>
      <div class="staff-landscape-intro">
        <h2>Turn Earth Observation<br> Data <em>Into Action</em></h2>
        <p>Discover, analyze, and monitor our planet with AI-powered geospatial tools.</p>
        <nav class="staff-landscape-tools" aria-label="Public analysis tools">${tools.map(([name,label,page]) =>
          `<a href="#${page}">${icon(name)}<span>${label}</span></a>`).join('')}</nav>
      </div>
    </section>`;
  }

  function staffCardBrand() {
    return `<div class="staff-card-brand" aria-hidden="true">${icon('orbit')}<strong>TerraScope AI</strong><span>Earth Observation</span></div>`;
  }

  function bindCardCentering(field) {
    const entry = field.closest('.staff-entry--centerable');
    field.addEventListener('input', function centerOnEntry() {
      if (!field.value) return;
      entry.classList.add('is-staff-card-centered');
      field.removeEventListener('input', centerOnEntry);
    });
  }

  function bindManualPasswordEntry(field) {
    function enableEditing() {
      if (!field.readOnly) return;
      field.value = '';
      field.readOnly = false;
    }

    // Keep the field read-only during page-load autofill but allow normal keyboard and touch entry.
    field.addEventListener('focus', () => {
      if (document.activeElement === field) enableEditing();
    });
    field.addEventListener('pointerdown', event => {
      if (event.button === 0) enableEditing();
    });
    field.addEventListener('input', () => {
      // Wait until the browser has applied its autofill state before inspecting it.
      requestAnimationFrame(() => {
        if (field.readOnly || field.matches(':is(:autofill, :-webkit-autofill)')) field.value = '';
      });
    });
  }

  function renderLogin(root, recover = false, notice = '', statusLogin = false) {
    root.innerHTML = `<div class="staff-entry staff-entry--landscape${recover ? '' : ' staff-entry--centerable'}">
      ${staffLandscapeHero()}
      <section class="staff-signin" aria-labelledby="staff-title">
        <header>${staffCardBrand()}
          <h1 id="staff-title">${recover ? 'Reset Password' : 'Sign in to <em>TerraScope AI</em>'}</h1>
          <p>${recover ? 'Ask an administrator for a one-time reset code.' : statusLogin ? 'Sign in to check your researcher application.' : 'Access geospatial datasets, analysis tools, and collaboration for earth observation.'}</p></header>
        ${notice ? `<p class="staff-notice" role="status">${escape(notice)}</p>` : ''}
        <form class="staff-login-form">
          ${recover ? `<label class="staff-field"><span class="sr-only">Reset code</span>${symbol('lock')}<input name="code" placeholder="Reset code" autocomplete="off" spellcheck="false" minlength="43" maxlength="43" required></label>
            ${password('new_password','New password','new-password')}<small class="quiet">Use 12 or more characters.</small>` : `
            <div class="staff-labeled-field"><label for="staff-identifier">Email or username</label>
              <div class="staff-field">${symbol('mail')}<input id="staff-identifier" name="identifier" placeholder="Enter your email or username" autocomplete="username" autocapitalize="none" spellcheck="false" maxlength="254" required></div>
            </div>
            <div class="staff-labeled-field"><span aria-hidden="true">Password</span>${password('password','Password','off','',{readOnly:true})}</div>
            <div class="staff-signin-options"><label><input name="remember" type="checkbox"> Remember me</label><a href="#login/reset">Forgot password?</a></div>`}
          ${message}
          <button class="staff-submit" type="submit">${symbol('login')}${recover ? 'Set new password' : 'Sign In'}</button>
          ${recover ? '<a class="staff-guest" href="#login">Back to Staff Login</a>' : ''}
        </form>
        ${recover ? '' : `<div class="staff-reviewer-link">
          <p class="staff-signin-divider" aria-hidden="true">OR</p>
          ${researcherAccessCard()}
          <a class="staff-guest" href="#dashboard">${icon('globe')}Continue as Guest</a>
        </div>`}
      </section></div>`;
    bindPassword(root);
    const form = root.querySelector('form');
    const signInPassword = form.elements.password;
    if (signInPassword) {
      bindCardCentering(form.elements.identifier);
      bindManualPasswordEntry(signInPassword);
    }
    form.onsubmit = event => {
      event.preventDefault();
      if (signInPassword?.readOnly) {
        signInPassword.focus();
        signInPassword.reportValidity();
        return;
      }
      submit(form, async fields => {
        if (recover) {
          await api('/reset', 'POST', fields, false);
          reloadWorkspace('login', true, 'Password reset. Sign in with your new password.');
        } else {
          fields.remember = Boolean(fields.remember);
          const result = await signIn(fields);
          const returnRoute = window.takeStaffReturnRoute?.();
          reloadWorkspace(result.access === 'application' || statusLogin ? 'application/status' :
            returnRoute || (result.user.role === 'administrator' ? 'admin' : 'studio/review'), true);
        }
      }, recover ? 'Resetting…' : 'Signing in…');
    };
  }

  function header(title, text = '') {
    return `<header class="page-heading"><div><h1>${title}</h1>${text ? `<p>${text}</p>` : ''}</div></header>`;
  }

  function researcherAccessCard() {
    return `<section class="panel researcher-access-card">
      ${icon('graduation-cap')}
      <h2>Become a TerraScope AI Researcher</h2>
      <p>Contribute to Philippine land-cover research through satellite imagery analysis, dataset verification, and geospatial exploration.</p>
      <a class="button button-primary" href="#apply">Apply for Researcher Access</a>
      <p class="researcher-approval">${icon('info')} Researcher accounts require administrator approval.</p>
    </section>`;
  }

  function renderDenied(root) {
    root.innerHTML = `${header('Access denied')}<section class="panel staff-denied"><span>${symbol('shield')}</span>
      <h2>This page requires administrator access</h2><p>Contact an administrator if you need permission.</p>
      <a href="#dashboard" class="button button-primary">Return to dashboard</a></section>`;
  }

  function avatar(user) {
    const initials = (user.full_name.trim() || user.username).split(/\s+/).slice(0, 2)
      .map(word => [...word][0]).join('').toLocaleUpperCase();
    const url = user.photo_version && session.access === 'staff'
      ? escape(window.apiURL('/api/staff/profile/photo?v=' + encodeURIComponent(user.photo_version))) : '';
    return `<span class="staff-avatar" aria-hidden="true"><span>${escape(initials)}</span>${url ? `<img src="${url}" alt="" width="256" height="256">` : ''}</span>`;
  }

  document.addEventListener('error', event => {
    if (event.target.matches?.('.staff-avatar img')) event.target.hidden = true;
  }, true);

  function renderProfile(root) {
    const user = session.user;
    const role = roleName(user.role);
    const readOnly = {readOnly:true, visibleLabel:true};
    const locked = (id, label, value) => `<div class="staff-profile-readonly"><label for="${id}">${label}</label>
      <small aria-hidden="true">Read-only</small><input id="${id}" value="${escape(value)}" readonly></div>`;
    root.innerHTML = `<div class="staff-profile">${header('Profile Settings', 'Manage your account and view your contributions.')}
      <div class="staff-profile-layout"><div class="staff-profile-account">
      <section class="panel content-card staff-profile-header" aria-label="Profile">
        <div class="staff-profile-avatar"><span data-profile-avatar>${avatar(user)}</span><button type="button" class="staff-avatar-camera" data-profile-camera aria-label="Edit profile photo" title="Edit profile photo">${icon('camera')}</button></div>
        <div class="staff-profile-identity"><h2 data-profile-name>${escape(user.full_name)}</h2>
          <p class="quiet">@${escape(user.username)} · ${role}</p>
          <div class="staff-actions"><button class="button" type="button" data-profile-photo-editor>${icon('camera')} <span>${user.photo_version ? 'Change Photo' : 'Upload Photo'}</span></button>
          <button class="button staff-profile-remove" type="button" data-profile-photo-remove ${user.photo_version ? '' : 'hidden'}>${icon('trash-2')} Remove Photo</button></div>
          <p class="staff-message" role="status" data-profile-photo-error></p>
        </div>
      </section>
      <div class="staff-panels">
        <form class="panel content-card staff-form" data-personal-information>
          <h2 class="section-title">${symbol('users')} Personal Information</h2>
          <label>Display name<input name="full_name" value="${escape(user.full_name)}" maxlength="80" required></label>
          ${locked('profile-username','Username',user.username)}
          ${locked('profile-email','Email address',user.email)}
          ${locked('profile-role','Account role',role)}${message}
          <button class="button button-primary" type="submit" disabled>Save Changes</button>
        </form>
        <form class="panel content-card staff-form" data-account-security autocomplete="off">
          <h2 class="section-title">${symbol('lock')} Account Security</h2>
          <div class="staff-profile-password">${password('current_password','Current password','off','Enter current password',readOnly)}</div>
          <div class="staff-profile-password">${password('new_password','New password','new-password','Enter new password',readOnly)}</div>
          <div class="staff-profile-password">${password('confirm_password','Confirm new password','new-password','Re-enter new password',readOnly)}</div>
          <div class="staff-password-strength"><meter min="0" max="4" low="2" high="3" optimum="4" value="0" aria-label="New password strength"></meter>
            <small data-profile-strength>Minimum of 12 characters.</small></div>${message}
          <button class="button button-primary" type="submit">Update Password</button>
        </form>
      </div>
      <section class="panel content-card staff-account-information" aria-labelledby="staff-account-heading">
        <h2 class="section-title" id="staff-account-heading">${symbol('shield')} Account Information</h2>
        <dl><div><dt>Account status</dt><dd class="staff-account-status">${user.is_active ? 'Active' : 'Inactive'}</dd></div>
          <div><dt>Account role</dt><dd>${role}</dd></div>
          <div><dt>Member since</dt><dd>${user.created_at ? escape(date(user.created_at)) : 'Unavailable'}</dd></div>
          <div><dt>Last login</dt><dd>${user.last_login ? escape(date(user.last_login)) : 'No login recorded'}</dd></div></dl>
      </section>
      </div><aside class="staff-contributions" aria-label="Personal Activity and Contributions" data-contributions></aside></div>
    </div>`;
    window.terraContributions.mount(root.querySelector('[data-contributions]'), user);
    bindPassword(root);
    const panel = root.querySelector('.staff-profile');
    function applyUpdate(account, field) {
      if (session?.user.id !== account.id) return;
      const updated = {...session.user, [field]:account[field]};
      session = {...session, user:updated};
      if (panel.isConnected) {
        panel.querySelector('[data-profile-name]').textContent = updated.full_name;
        panel.querySelector('[data-profile-avatar]').innerHTML = avatar(updated);
        panel.querySelector('[data-profile-photo-editor] span').textContent = updated.photo_version ? 'Change Photo' : 'Upload Photo';
        panel.querySelector('[data-profile-photo-remove]').hidden = !updated.photo_version;
      }
      refreshAccountMenu();
    }

    window.bindTerraProfilePhoto(panel, {
      api, submit, message,
      onSave: account => applyUpdate(account, 'photo_version'),
    });
    const profile = panel.querySelector('[data-personal-information]');
    const name = profile.elements.full_name;
    const save = profile.querySelector('[type="submit"]');
    const syncName = () => { save.disabled = profile.hasAttribute('aria-busy') || !name.value.trim() || name.value.trim() === session?.user.full_name; };
    name.addEventListener('input', syncName);
    profile.onsubmit = async event => {
      event.preventDefault();
      await submit(profile, async fields => {
        const account = await api('/profile','PATCH',fields);
        if (profile.elements.full_name.value.trim() === fields.full_name.trim()) profile.elements.full_name.value = account.full_name;
        applyUpdate(account, 'full_name');
        window.notifyTerraScope?.('Profile saved.');
      }, 'Saving…');
      syncName();
    };
    const change = panel.querySelector('[data-account-security]');
    const current = change.elements.current_password;
    const next = change.elements.new_password;
    const confirm = change.elements.confirm_password;
    [current, next, confirm].forEach(bindManualPasswordEntry);
    function checkConfirmation() {
      confirm.setCustomValidity(confirm.value && confirm.value !== next.value ? 'The new passwords must match.' : '');
    }
    next.addEventListener('input', () => {
      checkConfirmation();
      const value = next.value;
      const variety = [/[a-z]/, /[A-Z]/, /\d/, /[^a-zA-Z0-9]/].filter(pattern => pattern.test(value)).length;
      const score = value.length < 12 ? Number(Boolean(value)) : Math.min(4, 2 + Number(value.length >= 16) + Number(variety >= 3));
      change.querySelector('meter').value = score;
      change.querySelector('[data-profile-strength]').textContent =
        ['Minimum of 12 characters.', 'Use at least 12 characters.', 'Fair', 'Good', 'Strong'][score];
    });
    confirm.addEventListener('input', checkConfirmation);
    change.onsubmit = event => {
      event.preventDefault();
      const missing = [current, next, confirm].find(field => field.readOnly || !field.value);
      if (missing) { missing.focus(); missing.reportValidity(); return; }
      checkConfirmation();
      if (!change.reportValidity()) return;
      submit(change, async fields => {
        await api('/password', 'POST',fields);
        reloadWorkspace('login', true, 'Password changed. Sign in with your new password.');
      }, 'Updating…');
    };
  }

  function pageButtons(total, offset, label) {
    return `<div class="staff-pagination"><button class="button" type="button" data-staff-page="-50" ${offset === 0 ? 'disabled' : ''}>Previous</button>
      <span>${count(total)} ${label}</span><button class="button" type="button" data-staff-page="50" ${offset+50>=total ? 'disabled' : ''}>Next</button></div>`;
  }

  function boundFilters(form) {
    const params = new URLSearchParams();
    for (const [key,value] of new FormData(form)) if (value) params.set(key,value);
    return params;
  }

  function renderActivity(root) {
    const admin = session.user.role === 'administrator';
    root.innerHTML = `${header(admin ? 'Activity Logs' : 'Review History', admin ? 'Staff actions and account changes.' : 'Your Dataset Studio activity.')}
      ${admin ? '<p><a class="button" href="#admin">User management</a></p>' : '<div class="staff-admin-stats" data-review-stats></div>'}
      <section class="panel content-card staff-panel">
        <form class="staff-filter"><label>Action<input name="action" list="staff-activity-actions" placeholder="All actions"></label>
          <datalist id="staff-activity-actions">${['login','logout','image_verified','label_changed','collection_started','dataset_exported','account_created','permissions_changed','studio_settings_changed'].map(action => `<option value="${action}"></option>`).join('')}</datalist>
          ${admin ? '<label>User ID<input name="user_id" placeholder="All users" maxlength="64"></label>' : ''}
          <label>Status<select name="status"><option value="">All statuses</option><option value="success">Success</option><option value="invalid_credentials">Invalid credentials</option><option value="disabled">Disabled</option><option value="role_mismatch">Role mismatch</option><option value="rate_limited">Rate limited</option></select></label>
          <label>From date (UTC)<input type="date" name="date_from"></label><label>Through date (UTC)<input type="date" name="date_to"></label>
          <button class="button" type="submit">Apply filters</button></form><div data-activity-result aria-live="polite"></div>
      </section>`;
    const form = root.querySelector('form');
    const result = root.querySelector('[data-activity-result]');
    const stats = root.querySelector('[data-review-stats]');
    if (stats) api('/review-stats').then(data => {
      stats.innerHTML = `<div><span>Patches reviewed</span><strong>${count(data.patches)}</strong></div>
        <div><span>Review actions</span><strong>${count(data.review_actions)}</strong></div>`;
    }).catch(error => { stats.textContent = error.message; });
    if (admin) form.elements.user_id.value = location.hash.split('/')[2] || '';
    let offset = 0, sequence = 0;
    async function load() {
      const current = ++sequence;
      try {
        const query = boundFilters(form);
        query.set('offset',offset);
        const data = await api('/activity?' + query);
        if (current !== sequence || !result.isConnected) return;
        const show = value => escape((value || '—').replaceAll('_',' '));
        const applicationActions = {reviewer_registration:'Researcher registration', reviewer_registered:'Researcher registered',
          reviewer_approve:'Researcher application approved', reviewer_reject:'Researcher application rejected',
          reviewer_reconsider:'Researcher application reopened', reviewer_suspend:'Researcher access suspended',
          reviewer_reactivate:'Researcher access reactivated'};
        result.innerHTML = data.rows.length ? `<div class="table-wrap"><table class="data-table"><thead><tr>
          <th>Time</th><th>User</th><th>Action</th><th>Resource</th><th>Status</th><th>Details</th></tr></thead><tbody>${data.rows.map(row => `<tr>
          <td>${escape(date(row.timestamp))}</td><td>${escape(row.username || '—')}</td><td>${applicationActions[row.action] || show(row.action?.replace(/^reviewer_/,'researcher_'))}</td><td>${escape(row.patch_id || row.resource || '—')}</td>
          <td>${show(row.status)}</td><td>${escape(row.details || '—')}</td></tr>`).join('')}</tbody></table></div>${pageButtons(data.total,offset,'events')}` : '<p class="quiet">No activity matches these filters.</p>';
        result.querySelectorAll('[data-staff-page]').forEach(button => { button.onclick = () => { offset += Number(button.dataset.staffPage); load(); }; });
      } catch (error) { if (current === sequence) result.textContent = error.message; }
    }
    form.onsubmit = event => { event.preventDefault(); offset = 0; load(); };
    load();
  }

  const userFields = (user = {}) => `<label>Username<input name="username" autocomplete="off" value="${escape(user.username)}" minlength="3" maxlength="48" pattern="[A-Za-z0-9][A-Za-z0-9_.\\-]+" required></label>
    <label>Display name<input name="full_name" value="${escape(user.full_name)}" maxlength="80" required></label>
    <label>Email<input name="email" type="email" autocomplete="off" value="${escape(user.email)}" maxlength="254" required></label>
    <label>Role<select name="role" ${user.has_application || user.account_status==='SUSPENDED' ? 'disabled' : ''}><option value="reviewer">Researcher</option><option value="administrator" ${user.role === 'administrator' ? 'selected' : ''}>Administrator</option></select></label>`;

  function editAccount(user, refresh) {
    const dialog = document.createElement('dialog');
    dialog.className = 'panel staff-user-dialog';
    dialog.setAttribute('aria-labelledby', 'staff-edit-heading');
    dialog.innerHTML = `<form class="staff-form"><h2 id="staff-edit-heading">Edit staff account</h2>${userFields(user)}
      <label class="staff-check"><input name="is_active" type="checkbox" ${user.is_active ? 'checked' : ''} ${user.role==='reviewer'?'disabled':''}> Active account</label>${message}
      <div class="staff-actions"><button class="button" type="button">Cancel</button><button class="button button-primary" type="submit">Save account</button></div></form>`;
    document.body.append(dialog);
    dialog.addEventListener('close', () => dialog.remove(), {once:true});
    dialog.querySelector('[type="button"]').onclick = () => dialog.close();
    const form = dialog.querySelector('form');
    form.onsubmit = event => {
      event.preventDefault();
      submit(form, async fields => {
        fields.is_active = user.role==='reviewer' ? Boolean(user.is_active) : Boolean(fields.is_active);
        fields.role ??= user.role;
        const data = await api('/users/' + encodeURIComponent(user.id),'PUT',fields);
        dialog.close();
        if (session.user.id === user.id) {
          if (data.role !== session.user.role || !data.is_active) {
            reloadWorkspace('login', true, 'Your permissions changed. Sign in again.');
            return;
          }
          setSession({...session,user:data});
        } else refresh();
        window.notifyTerraScope?.('Staff account saved.');
      });
    };
    dialog.showModal();
  }

  async function resetAccount(user, status, trigger) {
    const confirmed = await window.confirmTerraScope({
      title:'Issue a password reset code?', message:`Create a one-time reset code for ${user.username}. It expires after 30 minutes.`,
      confirmLabel:'Issue Reset Code', icon:'shield', trigger,
    });
    if (!confirmed || !status.isConnected) return;
    try {
      const data = await api('/users/' + encodeURIComponent(user.id) + '/reset','POST',{});
      status.hidden = false;
      status.replaceChildren();
      const text = document.createElement('p');
      text.textContent = 'Share this code privately with the account holder. It expires after 30 minutes.';
      const code = document.createElement('input');
      code.value = data.code;
      code.readOnly = true;
      code.setAttribute('aria-label','One-time reset code');
      const close = document.createElement('button');
      close.type = 'button';
      close.className = 'button';
      close.textContent = 'Hide code';
      close.onclick = () => { status.replaceChildren(); status.hidden = true; };
      status.append(text,code,close);
      code.select();
    } catch (error) { status.hidden = false; status.textContent = error.message; }
  }

  function renderAdmin(root) {
    root.innerHTML = `${header('Administration','Manage staff access and review activity.')}
      <div class="staff-actions"><a class="button button-primary" href="#admin/applications">Researcher Applications</a><a class="button" href="#admin/researchers">Researcher Monitoring</a><a class="button" href="#admin/activity">Activity Logs</a><a class="button" href="#settings">System settings</a><a class="button" href="#studio/dashboard">Dataset management</a></div>
      <div class="staff-admin-stats" data-staff-stats></div>
      <div class="staff-panels staff-admin-grid">
        <section class="panel content-card staff-panel"><h2>Staff accounts</h2><form class="staff-filter">
          <label>Search<input type="search" name="search" placeholder="Name, username, or email" maxlength="254"></label>
          <label>Role<select name="role"><option value="">All roles</option><option value="administrator">Administrator</option><option value="reviewer">Researcher</option></select></label>
          <label>Status<select name="status"><option value="">All accounts</option><option value="active">Active</option><option value="inactive">Inactive</option></select></label>
          <button class="button" type="submit">Apply filters</button></form><div data-staff-reset class="staff-reset-code" hidden role="status"></div><div data-staff-rows aria-live="polite"></div>
        </section><form class="panel content-card staff-form" data-create-user><h2>Create staff account</h2>${userFields()}
          ${password('password','Initial password','new-password')}<small class="quiet">Use 12 or more characters.</small>${message}<button class="button button-primary" type="submit">Create account</button></form></div>`;
    bindPassword(root);
    const stats = root.querySelector('[data-staff-stats]');
    const result = root.querySelector('[data-staff-rows]');
    const filters = root.querySelector('.staff-filter');
    const create = root.querySelector('[data-create-user]');
    const reset = root.querySelector('[data-staff-reset]');
    let offset = 0, sequence = 0;
    async function load() {
      const current = ++sequence;
      try {
        const query = boundFilters(filters);
        query.set('offset', offset);
        const data = await api('/users?' + query);
        if (current !== sequence || !result.isConnected) return;
        stats.innerHTML = [['total','Total staff accounts'],['administrators','Active administrators'],['reviewers','Active researchers'],['inactive','Inactive accounts']]
          .map(([key,label]) => `<div><span>${label}</span><strong>${count(data.counts[key])}</strong></div>`).join('');
        result.innerHTML = data.users.length ? `<div class="table-wrap"><table class="data-table"><thead><tr><th>Staff member</th><th>Role</th><th>Status</th><th>Actions</th></tr></thead>
          <tbody>${data.users.map((user,index) => `<tr><th scope="row">${escape(user.full_name)}<br><small>${escape(user.username)} · ${escape(user.email)}</small></th>
            <td>${roleName(user.role)}</td><td>${user.role==='reviewer' ? window.terraReviewer.statusBadge(user.account_status) : user.is_active ? 'Active' : 'Inactive'}</td>
            <td><div class="staff-actions"><button class="button" type="button" data-edit-staff="${index}">Edit</button>
              ${user.role==='reviewer' && ['APPROVED','SUSPENDED'].includes(user.account_status) ? `<button class="button" type="button" data-reviewer-access="${index}">${user.account_status==='APPROVED'?'Suspend':'Reactivate'}</button>` : ''}
              <button class="button" type="button" data-reset-staff="${index}" ${user.is_active || user.role==='reviewer' ? '' : 'disabled'}>Reset password</button>
              <a class="button" href="#admin/activity/${encodeURIComponent(user.id)}">Activity</a></div></td></tr>`).join('')}</tbody></table></div>${pageButtons(data.total,offset,'accounts')}`
          : '<p class="quiet">No accounts match these filters.</p>';
        result.querySelectorAll('[data-edit-staff]').forEach(button => { button.onclick = () => editAccount(data.users[button.dataset.editStaff],load); });
        result.querySelectorAll('[data-reviewer-access]').forEach(button => { button.onclick = () => window.terraReviewer.manageAccess(data.users[button.dataset.reviewerAccess],load); });
        result.querySelectorAll('[data-reset-staff]').forEach(button => { button.onclick = () => resetAccount(data.users[button.dataset.resetStaff],reset,button); });
        result.querySelectorAll('[data-staff-page]').forEach(button => { button.onclick = () => { offset += Number(button.dataset.staffPage); load(); }; });
      } catch (error) { if (current === sequence) result.textContent = error.message; }
    }
    filters.onsubmit = event => { event.preventDefault(); offset = 0; load(); };
    create.onsubmit = event => {
      event.preventDefault();
      submit(create, async fields => {
        await api('/users', 'POST', fields);
        create.reset();
        create.querySelector('[data-staff-message]').textContent = 'Staff account created.';
        offset = 0;
        await load();
      });
    };
    load();
  }

  async function restore(callback) {
    onChange = callback;
    if (location.protocol === 'file:') return;
    const data = await api('/session', 'GET', undefined, false).catch(() => null);
    session = data?.user ? data : null;
  }

  async function logout() {
    try { await api('/logout','POST',{}); }
    catch (error) {
      if (session) { window.notifyTerraScope?.(error.message); return; }
    }
    window.takeStaffReturnRoute?.();
    reloadWorkspace('login', true);
  }

  function accountMenu() {
    const user = session?.user;
    return `<details class="staff-nav-profile"><summary class="button" aria-label="Account menu for ${escape(user.username)}">${avatar(user)}<span class="staff-nav-name">${escape(user.username)}</span></summary>
      <div><div class="staff-dropdown-identity">${avatar(user)}
        <div><strong>${escape(user.full_name)}</strong><small>${session.access==='application'?'Researcher · application access':roleName(user.role)}</small></div></div>
        ${user.role==='reviewer'?'<a href="#application/status">Researcher account status</a>':''}
        ${session.access==='staff'?'<a href="#profile">Profile settings</a><a href="#profile/password">Change password</a>':''}
        <button type="button" data-staff-logout>Log out</button></div></details>`;
  }

  function navigation() {
    return session?.user ? window.terraReviewer.notificationBell() + accountMenu() : '<a class="button staff-nav-signin" href="#login">Staff Login</a>';
  }

  function refreshAccountMenu() {
    const menu = document.querySelector('#staff-nav .staff-nav-profile');
    if (!menu || !session?.user) return;
    const open = menu.open;
    const focused = menu.contains(document.activeElement);
    const parent = menu.parentElement;
    menu.outerHTML = accountMenu();
    const updated = parent.querySelector('.staff-nav-profile');
    updated.open = open;
    if (focused) updated.querySelector('summary').focus();
  }
  window.terraStaff = { request, api, restore, logout, navigation, user: () => session?.access==='staff'?session.user:undefined,
    account: () => session?.user, notice:startupNotice, renderLogin, renderDenied, renderProfile, renderActivity, renderAdmin,
    staffLandscapeHero, staffCardBrand, bindPassword, bindCardCentering, password, submit, message, header };
})();
