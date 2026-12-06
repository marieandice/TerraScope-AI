(() => {
  'use strict';

  const maxUpload = 5 * 1024 * 1024;

  window.bindTerraProfilePhoto = (panel, {api, submit, message, onSave}) => {
    const open = panel.querySelector('[data-profile-photo-editor]');
    const camera = panel.querySelector('[data-profile-camera]');
    const remove = panel.querySelector('[data-profile-photo-remove]');
    const error = panel.querySelector('[data-profile-photo-error]');
    const dialog = document.createElement('dialog');
    dialog.className = 'panel staff-photo-dialog';
    dialog.setAttribute('aria-labelledby', 'staff-photo-heading');
    dialog.innerHTML = `<form class="staff-form">
      <h2 id="staff-photo-heading">Profile Photo</h2>
      <label>Choose a photo <input type="file" name="photo" accept="image/jpeg,image/png,image/webp,.jpg,.jpeg,.png,.webp" aria-describedby="staff-photo-formats" required></label>
      <small id="staff-photo-formats" class="quiet">JPG, PNG or WebP · up to 5 MB</small>
      <div class="staff-photo-controls" hidden>
        <div class="staff-photo-crop" role="group" tabindex="0" aria-label="Reposition profile photo" aria-describedby="staff-crop-directions">
          <img alt="" draggable="false">
        </div>
        <small id="staff-crop-directions" class="quiet">Drag the photo or use the arrow keys to reposition it.</small>
        <label class="staff-photo-zoom">Zoom <input type="range" name="zoom" min="1" max="4" step="0.05" value="1"></label>
      </div>
      ${message}
      <div class="staff-actions"><button class="button" type="button" data-photo-cancel>Cancel</button>
        <button class="button button-primary" type="submit" disabled>Save Photo</button></div>
    </form>`;
    panel.append(dialog);

    const form = dialog.querySelector('form');
    const file = form.elements.photo;
    const slider = form.elements.zoom;
    const preview = dialog.querySelector('.staff-photo-crop');
    const image = preview.querySelector('img');
    const controls = dialog.querySelector('.staff-photo-controls');
    const status = dialog.querySelector('[data-staff-message]');
    const cancel = dialog.querySelector('[data-photo-cancel]');
    const save = dialog.querySelector('[type="submit"]');
    let url = '';
    let center = {x: 0.5, y: 0.5};
    let pointer = null;

    function releasePhoto() {
      if (url) URL.revokeObjectURL(url);
      url = '';
      image.removeAttribute('src');
      center = {x: 0.5, y: 0.5};
      pointer = null;
      slider.value = 1;
      controls.hidden = true;
      save.disabled = true;
      status.className = 'staff-message';
      status.textContent = '';
    }

    function renderCrop(dx = 0, dy = 0) {
      const width = image.naturalWidth;
      const height = image.naturalHeight;
      const side = Math.max(1, Math.round(Math.min(width, height) / Number(slider.value)));
      center.x = Math.max(side / 2, Math.min(width - side / 2, center.x * width - dx * side)) / width;
      center.y = Math.max(side / 2, Math.min(height - side / 2, center.y * height - dy * side)) / height;
      image.style.width = `${100 * width / side}%`;
      image.style.height = `${100 * height / side}%`;
      image.style.left = `${-100 * Math.round(width * center.x - side / 2) / side}%`;
      image.style.top = `${-100 * Math.round(height * center.y - side / 2) / side}%`;
    }

    file.onchange = async () => {
      releasePhoto();
      const selected = file.files[0];
      if (!selected) return;
      if (selected.size > maxUpload) {
        status.classList.add('is-error');
        status.textContent = 'Choose a profile photo of 5 MB or less.';
        return;
      }
      const selectedURL = URL.createObjectURL(selected);
      image.src = url = selectedURL;
      try {
        await image.decode();
        if (url !== selectedURL) return;
        renderCrop();
        controls.hidden = false;
        save.disabled = false;
      } catch {
        if (url !== selectedURL) return;
        releasePhoto();
        status.classList.add('is-error');
        status.textContent = 'Choose a readable JPG, PNG or WebP image.';
      }
    };

    slider.oninput = () => renderCrop();
    preview.onpointerdown = event => {
      if (event.button !== 0 || pointer) return;
      preview.focus({preventScroll:true});
      preview.setPointerCapture(event.pointerId);
      pointer = event;
    };
    preview.onpointermove = event => {
      if (pointer?.pointerId !== event.pointerId) return;
      const size = preview.clientWidth;
      renderCrop((event.clientX - pointer.clientX) / size, (event.clientY - pointer.clientY) / size);
      pointer = event;
    };
    preview.onlostpointercapture = event => {
      if (pointer?.pointerId === event.pointerId) pointer = null;
    };
    preview.onkeydown = event => {
      const directions = {ArrowLeft:[-1, 0], ArrowRight:[1, 0], ArrowUp:[0, -1], ArrowDown:[0, 1]};
      if (!Object.hasOwn(directions, event.key)) return;
      event.preventDefault();
      const [x, y] = directions[event.key];
      renderCrop(x * 0.05, y * 0.05);
    };
    open.onclick = camera.onclick = () => {
      error.textContent = '';
      dialog.showModal();
    };
    cancel.onclick = () => dialog.close();
    dialog.oncancel = event => {
      if (form.hasAttribute('aria-busy')) event.preventDefault();
    };
    dialog.onclose = () => {
      form.reset();
      releasePhoto();
    };
    form.onsubmit = async event => {
      event.preventDefault();
      if (save.disabled) return;
      cancel.disabled = true;
      const result = await submit(form, fields => {
        file.disabled = true;
        controls.inert = true;
        const data = new FormData();
        data.set('photo', fields.photo);
        data.set('zoom', fields.zoom);
        data.set('center_x', center.x);
        data.set('center_y', center.y);
        return api('/profile/photo', 'PUT', data);
      }, 'Saving…');
      cancel.disabled = false;
      file.disabled = false;
      controls.inert = false;
      if (result) {
        dialog.close();
        onSave(result);
        window.notifyTerraScope?.('Profile photo saved.');
      }
    };
    remove.onclick = async () => {
      const confirmed = await window.confirmTerraScope({
        title:'Remove profile photo?', message:'Your initials will become your profile avatar.',
        confirmLabel:'Remove Photo', icon:'trash-2', danger:true, trigger:remove,
      });
      if (!confirmed || !panel.isConnected) return;
      remove.disabled = open.disabled = camera.disabled = true;
      error.textContent = '';
      try {
        onSave(await api('/profile/photo', 'DELETE'));
        open.disabled = false;
        open.focus();
        window.notifyTerraScope?.('Profile photo removed.');
      } catch (failure) {
        error.classList.add('is-error');
        error.textContent = failure instanceof TypeError ? 'Could not reach TerraScope. Try again.' : failure.message;
      } finally {
        remove.disabled = open.disabled = camera.disabled = false;
      }
    };
  };
})();
