(() => {
  'use strict';

  const limit = 100;
  const legacyKey = 'terrascope.analysisHistory.v1';
  const databaseName = 'terrascope-analysis-history';
  const storeName = 'analyses';
  const assetsName = 'report-assets';
  let database;

  function legacySnapshot() {
    try {
      const raw = localStorage.getItem(legacyKey);
      const value = JSON.parse(raw);
      if (!Array.isArray(value)) return {records: []};
      const records = value.filter(entry => entry && typeof entry === 'object' && !Array.isArray(entry));
      const usedIds = new Set();
      const originalIds = new Set(records.map(entry => entry.id));
      return {
        removable: raw && records.length === value.length ? raw : null,
        records: records.map((entry, index) => {
          let id = entry.id;
          if (typeof id !== 'string' || !id || usedIds.has(id)) {
            id = `legacy-analysis-${index}`;
            while (originalIds.has(id) || usedIds.has(id)) id += '-';
          }
          usedIds.add(id);
          return {...entry, id};
        }),
      };
    } catch { return {records: []}; }
  }

  function openDatabase() {
    return new Promise((resolve, reject) => {
      const request = indexedDB.open(databaseName, 2);
      let migrated = null;
      request.onupgradeneeded = event => {
        if (event.oldVersion === 0) {
          const store = request.result.createObjectStore(storeName, {keyPath: 'id'});
          const {records, removable} = legacySnapshot();
          for (const entry of records) store.add(entry);
          migrated = removable;
        }
        request.result.createObjectStore(assetsName);
      };
      request.onerror = () => reject(request.error);
      request.onsuccess = () => {
        const db = request.result;
        db.onversionchange = () => { db.close(); database = null; };
        // The upgrade has committed. Leave the legacy copy if another tab changed it during migration.
        try {
          if (migrated && localStorage.getItem(legacyKey) === migrated) localStorage.removeItem(legacyKey);
        } catch { /* Closing or restricting storage does not undo the migration. */ }
        resolve(db);
      };
    }).catch(error => { database = null; throw error; });
  }

  async function transaction(mode, operation, stores = [storeName]) {
    const db = await (database ||= openDatabase());
    return new Promise((resolve, reject) => {
      const tx = db.transaction(stores, mode);
      let result;
      tx.oncomplete = () => resolve(result);
      tx.onabort = () => reject(tx.error || new Error('Browser transaction aborted.'));
      operation(tx, value => { result = value; });
    });
  }

  const list = () => transaction('readonly', (tx, setResult) => {
    const request = tx.objectStore(storeName).getAll();
    request.onsuccess = () => setResult(request.result);
  });

  const add = (entry, assets) => transaction('readwrite', (tx, setResult) => {
    const store = tx.objectStore(storeName);
    const request = store.openCursor();
    let count = 0;
    request.onsuccess = () => {
      const cursor = request.result;
      if (cursor) {
        if (!cursor.value.analysis_owner_id) count++;
        cursor.continue();
        return;
      }
      if (count >= limit) { setResult(false); return; }
      store.add(entry);
      if (assets) tx.objectStore(assetsName).add(assets, entry.id);
      setResult(true);
    };
  }, [storeName, assetsName]);

  const remove = ids => transaction('readwrite', tx => {
    for (const id of ids) {
      const store = tx.objectStore(storeName);
      const request = store.get(id);
      request.onsuccess = () => {
        if (request.result && !request.result.analysis_owner_id) {
          store.delete(id);
          tx.objectStore(assetsName).delete(id);
        }
      };
    }
  }, [storeName, assetsName]);

  const reportAssets = id => transaction('readonly', (tx, setResult) => {
    const request = tx.objectStore(assetsName).get(id);
    request.onsuccess = () => setResult(request.result);
  }, [assetsName]);

  const saveExplanation = (id, grad_cam) => transaction('readwrite', (tx, setResult) => {
    const store = tx.objectStore(assetsName);
    const request = store.get(id);
    request.onsuccess = () => {
      setResult(Boolean(request.result));
      if (request.result) store.put({...request.result, grad_cam}, id);
    };
  }, [assetsName]);

  window.terraHistoryStorage = {limit, list, add, remove, reportAssets, saveExplanation, readLegacy: () => legacySnapshot().records};
})();
