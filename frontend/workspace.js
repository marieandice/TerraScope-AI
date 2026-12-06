(() => {
  'use strict';
  const staff = window.terraStaff;
  const browser = window.terraHistoryStorage;
  let recoveredOwner;
  let placesCache;
  const path = id => '/analyses/' + encodeURIComponent(id);
  const call = async (url, method = 'GET', data) => {
    const options = {method};
    if (data instanceof FormData) options.body = data;
    else if (data !== undefined) {
      options.headers = {'Content-Type':'application/json'};
      options.body = JSON.stringify(data);
    }
    const response = await staff.request('/api/workspace' + url, options);
    const body = await response.json();
    if (!response.ok) throw Object.assign(new Error(typeof body.detail === 'string' ? body.detail : 'Could not update your private workspace.'), {status:response.status});
    if (url.startsWith('/places') && method !== 'GET') placesCache = undefined;
    return body;
  };
  const owned = (record, id) => record.analysis_owner_id === id;
  const guest = record => !record.analysis_owner_id;
  const checkOwner = record => {
    if (record.analysis_owner_id !== staff.user()?.id && !(guest(record) && !staff.account())) {
      throw new Error('This analysis does not belong to the active workspace.');
    }
  };

  async function recoverVerifiedRecords(user) {
    if (recoveredOwner === user.id) return;
    recoveredOwner = user.id;
    const records = await browser.list().catch(() => []);
    for (const summary of records.filter(record => owned(record,user.id))) {
      try {
        const assets = await browser.reportAssets(summary.id);
        await call(path(summary.id),'PUT',{summary, assets, legacy:true});
      } catch (error) {
        if (error.status !== 404) {
          recoveredOwner = undefined;
          throw error;
        }
      }
    }
  }

  const active = {
    limit:browser.limit,
    async list() {
      const user = staff.user();
      if (!user) return staff.account() ? [] : (await browser.list()).filter(guest);
      await recoverVerifiedRecords(user);
      return (await call('/analyses')).rows;
    },
    readLegacy:() => staff.account() ? [] : browser.readLegacy().filter(guest),
    async add(summary, assets, details, original) {
      checkOwner(summary);
      if (!staff.user()) return browser.add(summary,{...assets,...details});
      const payload = summary.inference_provenance === 'server_recorded'
        ? {summary:{}, location:summary.location} : {summary, assets, details};
      const {saved} = await call(path(summary.id),'PUT',payload);
      if (saved) window.terraReviewer?.refreshNotifications();
      if (saved && original) {
        const form = new FormData();
        form.append('file', original);
        await call(path(summary.id) + '/original','PUT',form).catch(error => {
          if (error.name === 'AbortError') throw error;
          window.notifyTerraScope('Analysis saved. The original image could not be archived.');
        });
      }
      return saved;
    },
    remove: ids => staff.user() ? call('/analyses/delete','POST',{ids}) : browser.remove(ids),
    async details(record) {
      checkOwner(record);
      if (staff.user()) {
        const {summary, details, assets, has_original} = await call(path(record.id));
        return {result:{...summary,...details, ...assets}, hasOriginal:has_original};
      }
      const assets = await browser.reportAssets(record.id);
      return {result:{...record,...assets}};
    },
    original: id => staff.request('/api/workspace' + path(id) + '/original'),
    saveExplanation: (id, grad_cam) => staff.user() ? call(path(id) + '/explanation','PATCH',{grad_cam}).then(data => data.saved) :
      browser.saveExplanation(id,grad_cam),
  };
  window.terraActiveHistory = active;
  window.terraWorkspaceRequest = call;
  window.readTerraScopePlaces = () => {
    if (placesCache?.until > Date.now()) return placesCache.pending;
    const pending = call('/places').catch(error => {
      if (placesCache?.pending === pending) placesCache = undefined;
      throw error;
    });
    placesCache = {pending,until:Date.now() + 15000};
    return pending;
  };
})();
