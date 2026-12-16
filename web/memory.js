'use strict';

// The note is read on demand. Never add its contents to polling, browser
// storage, a URL, the chat editor or an HTML template.
(() => {
  const link = document.createElement('button');
  link.type = 'button';
  link.id = 'memory-open';
  link.title = 'Manage local context';
  link.setAttribute('aria-label', link.title);
  link.setAttribute('aria-haspopup', 'dialog');
  link.innerHTML = icon('save') + '<span>Context</span>';
  document.querySelector('header .quick').before(link);

  link.addEventListener('click', async () => {
    modal('Local context', '<p id="memory-loading" role="status">Loading note…</p>');
    const loading = $('memory-loading');
    const dialog = $('modal');
    let note;
    try {
      note = await api('memory/get', {});
    } catch (err) {
      loading.textContent = err.message;
      return;
    }
    if (!dialog.open || !loading.isConnected) return;
    loading.outerHTML = `
      <form id="memory-edit" autocomplete="off">
        <p>Give your local models the same background across chats and devices connected to this workspace.</p>
        <div class="line"><label for="memory-note">Workspace note</label><span class="spacer"></span>
          <small id="memory-count"></small></div>
        <textarea id="memory-note" rows="5" autocomplete="off" spellcheck="false" autocorrect="off"
          aria-describedby="memory-count memory-policy" placeholder="We’re migrating checkout to TypeScript. Keep existing route names."></textarea>
        <label class="line"><input type="checkbox" id="memory-enable">Use in local chats</label>
        <small id="memory-policy">Encrypted on the workspace computer with ML-KEM-768 and AES-256-GCM. This note stays out of cloud requests. Local replies can quote it. Turning it off or erasing it leaves earlier chats intact.</small>
        <div role="alert" id="memory-error"></div>
        <div class="line">
          <button id="memory-erase" type="button">${icon('trash')}Erase</button>
          <span class="spacer"></span>
          <button type="button" data-act="close">Cancel</button>
          <button type="submit" class="primary" id="memory-save">Save</button>
        </div>
      </form>`;
    const form = $('memory-edit'), editor = $('memory-note'), enabled = $('memory-enable');
    const save = $('memory-save'), erase = $('memory-erase'), alert = $('memory-error');
    const count = $('memory-count');
    editor.value = note.text;
    enabled.checked = note.enabled;
    erase.hidden = !note.text;
    let pending = false;

    function update() {
      const length = Array.from(editor.value).length;
      count.textContent = length.toLocaleString() + ' / ' + note.limit.toLocaleString();
      editor.setAttribute('aria-invalid', String(length > note.limit));
      save.disabled = pending || !editor.value.trim() || length > note.limit ||
        (editor.value.trim() === note.text && enabled.checked === note.enabled);
      erase.disabled = editor.disabled = enabled.disabled = pending;
    }

    async function persist(text, active) {
      if (pending) return;
      pending = true;
      update();
      alert.textContent = '';
      try {
        await api('memory/save', {text, enabled: active, version: note.version});
        if (form.isConnected && dialog.open) {
          close();
          toast(!text ? 'Context erased.' : active ? 'Context enabled for local chats.' : 'Note saved. Local context is off.');
        }
      } catch (err) {
        pending = false;
        update();
        alert.textContent = err.message;
      }
    }

    form.addEventListener('input', update);
    form.addEventListener('submit', (event) => {
      event.preventDefault();
      if (!save.disabled) persist(editor.value, enabled.checked);
    });
    erase.addEventListener('click', () => {
      if (confirm('Erase this workspace note for every connected device? Earlier chats will stay.')) persist('', false);
    });
    dialog.addEventListener('close', () => form.remove(), {once: true});
    update();
    if (!note.text) editor.focus();
  });
})();
