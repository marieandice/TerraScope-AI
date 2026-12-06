(() => {
  'use strict';

  let active;

  window.confirmTerraScope = ({
    title, message, confirmLabel, cancelLabel = 'Cancel', icon = 'circle-help',
    danger = false, items, listLabel, trigger = document.activeElement,
  }) => {
    if (active) return Promise.resolve(false);

    const dialog = document.createElement('dialog');
    dialog.className = `panel terra-confirm${danger ? ' terra-confirm--danger' : ''}`;
    dialog.setAttribute('aria-labelledby', 'terra-confirm-title');
    dialog.setAttribute('aria-describedby', 'terra-confirm-message');
    dialog.innerHTML = `
      <div class="terra-confirm-heading">
        <span class="terra-confirm-icon" aria-hidden="true">${window.icon(icon)}</span>
        <div><h2 id="terra-confirm-title"></h2><p id="terra-confirm-message"></p></div>
      </div>
      <form method="dialog" class="terra-confirm-actions">
        <button type="submit" class="button" value="cancel" autofocus></button>
        <button type="submit" class="button button-primary terra-confirm-action" value="confirm"></button>
      </form>`;
    dialog.querySelector('h2').textContent = title;
    dialog.querySelector('p').textContent = message;
    dialog.querySelector('[value="cancel"]').textContent = cancelLabel;
    dialog.querySelector('[value="confirm"]').textContent = confirmLabel;

    if (items?.length) {
      const list = document.createElement('ul');
      list.className = 'terra-confirm-items panel-scroll';
      list.setAttribute('aria-label', listLabel);
      list.tabIndex = 0;
      for (const item of items) {
        const entry = document.createElement('li');
        entry.textContent = item;
        list.append(entry);
      }
      dialog.querySelector('form').before(list);
    }

    active = dialog;
    const cancelOnNavigation = () => dialog.close('cancel');
    return new Promise(resolve => {
      dialog.addEventListener('close', () => {
        const confirmed = dialog.returnValue === 'confirm';
        window.removeEventListener('hashchange', cancelOnNavigation);
        active = undefined;
        dialog.remove();
        if (trigger?.isConnected) trigger.focus({preventScroll:true});
        resolve(confirmed);
      }, {once:true});
      window.addEventListener('hashchange', cancelOnNavigation);
      document.body.append(dialog);
      dialog.showModal();
    });
  };
})();
