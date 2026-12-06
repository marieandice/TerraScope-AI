(() => {
  'use strict';

  let placeData;
  const normalize = (value) => String(value || '').normalize('NFD').replace(/[\u0300-\u036f]/g, '').toLowerCase().replace(/[^\p{L}\p{N}]+/gu, ' ').trim();

  window.isValidMapLocation = (location) => Number.isFinite(location?.latitude) && Number.isFinite(location?.longitude) &&
    location.latitude >= -90 && location.latitude <= 90 && location.longitude >= -180 && location.longitude <= 180;

  window.formatCoordinates = ({latitude, longitude}) =>
    `${Math.abs(latitude).toFixed(4)}° ${latitude < 0 ? 'S' : 'N'}, ${Math.abs(longitude).toFixed(4)}° ${longitude < 0 ? 'W' : 'E'}`;

  function loadPlaces() {
    placeData ??= fetch(window.apiURL('assets/philippines-places.json')).then((response) => {
      if (!response.ok) throw new Error('Place list unavailable');
      return response.json();
    }).then(({places}) => places.map((place) => ({
      ...place,
      searchName: normalize(place.name),
      searchContext: normalize(place.context),
      searchAliases: (place.aliases || []).map(normalize),
    }))).catch((error) => {
      placeData = undefined;
      throw error;
    });
    return placeData;
  }

  window.bindPlaceSearch = function (root, onSelect, messages = {}) {
    const input = root.querySelector('[data-place-search]');
    const list = root.querySelector('[role="listbox"]');
    const status = root.querySelector('[data-place-status]');
    let choices = [];
    let active = -1;
    let request = 0;
    let open = false;

    function close() {
      open = false;
      list.hidden = true;
      active = -1;
      input.setAttribute('aria-expanded', 'false');
      input.removeAttribute('aria-activedescendant');
    }

    function highlight(index) {
      active = index;
      list.querySelectorAll('[role="option"]').forEach((option, number) => {
        option.setAttribute('aria-selected', String(number === active));
      });
      const option = list.children[active];
      if (option) {
        input.setAttribute('aria-activedescendant', option.id);
        option.scrollIntoView?.({block: 'nearest'});
      }
    }

    function choose(index) {
      const place = choices[index];
      if (!place) return;
      const label = [place.name, place.context].filter(Boolean).join(', ');
      input.value = label;
      close();
      status.textContent = messages.selected || 'Coordinates filled. Refine them for the exact image location if needed.';
      onSelect({latitude: place.latitude, longitude: place.longitude, label});
    }

    async function suggest() {
      const version = ++request;
      const query = normalize(input.value);
      open = true;
      list.hidden = true;
      choices = [];
      active = -1;
      input.setAttribute('aria-expanded', 'false');
      input.removeAttribute('aria-activedescendant');
      status.textContent = 'Loading Philippine places…';
      try {
        const places = await loadPlaces();
        if (version !== request || !open || !root.isConnected) return;
        const words = query.split(/\s+/).filter(Boolean);
        choices = places.map((place, index) => {
          const names = [place.searchName, ...place.searchAliases];
          let rank = 3;
          if (!query) rank = 0;
          else if (names.includes(query) || query === [place.searchName,place.searchContext].filter(Boolean).join(' ')) rank = 0;
          else if (names.some((name) => name.startsWith(query))) rank = 1;
          else if (words.every((word) => `${names.join(' ')} ${place.searchContext}`.includes(word))) rank = 2;
          return {place, rank, index};
        }).filter(({rank}) => rank < 3).sort((a, b) => a.rank - b.rank || a.index - b.index).slice(0, 8).map(({place}) => place);
        list.innerHTML = choices.map((place, index) => `<li role="option" id="${list.id}-${index}" data-choice="${index}" aria-selected="false"><strong>${window.escapeHTML(place.name)}</strong><span>${window.escapeHTML(place.context || 'Philippines')}</span></li>`).join('');
        list.hidden = !choices.length;
        input.setAttribute('aria-expanded', String(Boolean(choices.length)));
        input.removeAttribute('aria-activedescendant');
        active = -1;
        status.textContent = choices.length
          ? `${choices.length} suggestions. ${messages.suggestions || 'Select a place to fill its coordinates.'}`
          : messages.empty || 'No matching place. Try a nearby city or enter coordinates.';
      } catch {
        if (version !== request || !open || !root.isConnected) return;
        close();
        status.textContent = messages.error || 'Place suggestions could not load. You can select the map or enter coordinates.';
      }
    }

    input.addEventListener('input', suggest);
    input.addEventListener('focus', suggest);
    input.addEventListener('blur', close);
    input.addEventListener('keydown', (event) => {
      if (event.key === 'Escape') { event.preventDefault(); close(); }
      if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
        event.preventDefault();
        if (!open || list.hidden) { suggest(); return; }
        const direction = event.key === 'ArrowDown' ? 1 : -1;
        const next = active < 0 ? (direction > 0 ? 0 : choices.length - 1) : (active + direction + choices.length) % choices.length;
        highlight(next);
      }
      if (event.key === 'Enter' && !list.hidden && choices.length) {
        event.preventDefault();
        choose(active < 0 ? 0 : active);
      }
    });
    list.addEventListener('mousedown', (event) => event.preventDefault());
    list.addEventListener('click', (event) => {
      const option = event.target.closest('[data-choice]');
      if (option) choose(Number(option.dataset.choice));
    });
  };
})();
