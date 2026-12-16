'use strict';

// The note is read on demand. Never add its contents to polling, browser
// storage, a URL, the chat editor or an HTML template. Unsaved edits live only
// in this page's memory (`kept`), so closing the dialog by accident does not
// lose them and a reload discards them. Copying is always an explicit choice.
(() => {
  // The characters Python's str.strip() removes, so the editor agrees with the
  // server on what is empty and what is unsaved. (JS trim() also removes U+FEFF.)
  const SPACE = '[\\t-\\r \\x1c-\\x1f\\x85\\xa0\\u1680\\u2000-\\u200a\\u2028\\u2029\\u202f\\u205f\\u3000]';
  const EDGES = new RegExp('^' + SPACE + '+|' + SPACE + '+$', 'g');
  const clean = (text) => text.replace(EDGES, '');
  const usage = (on) => (on ? 'Use in local chats: on' : 'Use in local chats: off');

  // {text, enabled, base, aside}: the latest unsaved edits, the saved version
  // they started from, and whether they were set aside rather than in the editor.
  let kept = null;

  async function copyText(text, target, status) {
    const clip = globalThis.navigator?.clipboard;
    try {
      if (!clip?.writeText) throw new Error('Clipboard unavailable.');
      await clip.writeText(text);
      status.textContent = 'Copied your edits. Other apps can read the clipboard, so clear it when you are done.';
    } catch {
      // Without clipboard access (for example over plain HTTP), select the text.
      if (target.value !== text) target.value = text;
      target.hidden = false;
      target.focus();
      target.select();
      status.textContent = 'Your edits are selected. Press Ctrl+C or ⌘C to copy them.';
    }
  }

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
      if (kept && loading.isConnected) {
        // Offline: the saved note is unknown, but earlier edits can still be copied.
        loading.textContent += ' Your unsaved edits are still kept in this tab.';
        loading.insertAdjacentHTML('afterend', `
          <textarea id="memory-offline-text" rows="4" readonly hidden aria-label="Unsaved edits"></textarea>
          <div class="line"><button type="button" id="memory-offline-copy">Copy unsaved edits</button></div>`);
        const shown = $('memory-offline-text');
        $('memory-offline-copy').addEventListener('click', () => {
          if (kept) copyText(kept.text, shown, loading);
        });
      }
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
        <div id="memory-recover" hidden>
          <p id="memory-recover-text" role="status"></p>
          <label id="memory-aside-label" for="memory-aside" hidden></label>
          <textarea id="memory-aside" rows="4" readonly hidden autocomplete="off" spellcheck="false"></textarea>
          <div class="line">
            <button type="button" id="memory-copy">Copy my edits</button>
            <button type="button" id="memory-check" hidden>Check saved version</button>
            <button type="button" id="memory-keep" hidden>Keep my edits</button>
            <button type="button" id="memory-newer" hidden>Use saved version</button>
            <button type="button" id="memory-restore" hidden>Restore my edits</button>
            <button type="button" id="memory-drop" hidden>Discard my edits</button>
          </div>
        </div>
        <div class="line">
          <button id="memory-erase" type="button">${icon('trash')}Erase</button>
          <span class="spacer"></span>
          <button type="button" id="memory-cancel">Cancel</button>
          <button type="submit" class="primary" id="memory-save">Save</button>
        </div>
      </form>`;
    const form = $('memory-edit'), editor = $('memory-note'), enabled = $('memory-enable');
    const save = $('memory-save'), erase = $('memory-erase'), alert = $('memory-error');
    const count = $('memory-count'), cancel = $('memory-cancel');
    const recover = $('memory-recover'), status = $('memory-recover-text');
    const aside = $('memory-aside'), asideLabel = $('memory-aside-label');
    const copy = $('memory-copy'), check = $('memory-check'), keep = $('memory-keep');
    const newer = $('memory-newer'), restore = $('memory-restore'), drop = $('memory-drop');
    const tools = [copy, check, keep, newer, restore, drop];
    let pending = false;
    // mode: null, 'failed', 'conflict' (latest is a newer saved note),
    // 'draft' (shelf holds edits outside the editor), 'restored' or 'info'.
    let mode = null, latest = null, shelf = null;

    const dirty = () => clean(editor.value) !== note.text || enabled.checked !== note.enabled;

    function rebase(next) {
      note = next;
      erase.hidden = !note.text;
    }

    function remember() {
      if (dirty()) kept = {text: editor.value, enabled: enabled.checked, base: note.version, aside: false};
      else kept = mode === 'draft' ? shelf : null;
    }

    function update() {
      const length = Array.from(editor.value).length;
      count.textContent = length.toLocaleString() + ' / ' + note.limit.toLocaleString();
      editor.setAttribute('aria-invalid', String(length > note.limit));
      // During a conflict, Save stays off until the user chooses which version to build on.
      save.disabled = pending || mode === 'conflict' || !clean(editor.value) || length > note.limit || !dirty();
      erase.disabled = editor.disabled = enabled.disabled = pending;
      for (const tool of tools) tool.disabled = pending;
      remember();
    }

    function show(next, message = '') {
      mode = next;
      recover.hidden = !next;
      status.textContent = message;
      const other = next === 'conflict' ? latest : next === 'draft' ? shelf : null;
      aside.hidden = asideLabel.hidden = !other;
      aside.value = other ? other.text : '';
      asideLabel.textContent = !other ? '' :
        (next === 'conflict' ? 'Newer saved note · ' : 'Your unsaved edits · ') + usage(other.enabled);
      copy.hidden = !next || next === 'info';
      check.hidden = next !== 'failed';
      keep.hidden = newer.hidden = next !== 'conflict';
      restore.hidden = next !== 'draft';
      drop.hidden = next !== 'draft' && next !== 'restored';
      update();
    }

    async function persist(text, active) {
      if (pending) return;
      pending = true;
      update();
      alert.textContent = '';
      const base = note.version;
      try {
        await api('memory/save', {text, enabled: active, version: base});
        if (form.isConnected && dialog.open) {
          kept = null;
          close();
          toast(!text ? 'Context erased.' : active ? 'Context enabled for local chats.' : 'Note saved. Local context is off.');
        } else if (kept && kept.base === base && kept.text === text && kept.enabled === active) {
          kept = null;
        }
      } catch (err) {
        pending = false;
        if (!form.isConnected || !dialog.open) {
          if (kept) toast('Could not save the note. Your edits are kept in this tab. Reopen Context to finish.');
          return;
        }
        alert.textContent = err.message;
        show('failed', 'Your edits stay here and in this tab until you reload. Nothing was saved over a newer note.');
      }
    }

    async function compare() {
      if (pending) return;
      pending = true;
      update();
      let saved;
      try {
        saved = await api('memory/get', {});
      } catch (err) {
        pending = false;
        if (!form.isConnected) return;
        update();
        status.textContent = err.message + ' Your edits are still here.';
        return;
      }
      pending = false;
      if (!form.isConnected) return;
      alert.textContent = '';
      if (saved.version === note.version) {
        show('failed', 'The saved note has not changed. Choose Save to try again.');
      } else if (clean(editor.value) === saved.text && enabled.checked === saved.enabled) {
        // An earlier attempt was saved even though its reply was lost.
        rebase(saved);
        show('info', 'Your edits are already saved.');
      } else if (!dirty()) {
        rebase(saved);
        editor.value = saved.text;
        enabled.checked = saved.enabled;
        show('info', 'Loaded the newer saved note.');
      } else {
        latest = saved;
        show('conflict', 'Another device saved a newer note. Compare it with your edits, then choose which to keep.');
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
    cancel.addEventListener('click', () => {
      if ((dirty() || mode === 'draft') && !confirm('Discard your unsaved changes to the note?')) return;
      kept = null;
      close();
    });
    copy.addEventListener('click', () => {
      if (mode === 'draft') copyText(shelf.text, aside, status);
      else copyText(editor.value, editor, status);
    });
    check.addEventListener('click', compare);
    keep.addEventListener('click', () => {
      // The user has seen the newer note. Their next Save replaces it.
      rebase(latest);
      latest = null;
      show('info', 'Your edits will replace the newer note when you choose Save.');
    });
    newer.addEventListener('click', () => {
      shelf = {text: editor.value, enabled: enabled.checked, base: latest.version, aside: true};
      rebase(latest);
      latest = null;
      editor.value = note.text;
      enabled.checked = note.enabled;
      show('draft', 'Showing the newer saved note. Your edits are below until you restore or discard them.');
    });
    restore.addEventListener('click', () => {
      editor.value = shelf.text;
      enabled.checked = shelf.enabled;
      shelf = null;
      show('restored', 'Restored your edits. They replace the saved note only when you choose Save.');
      editor.focus();
    });
    drop.addEventListener('click', () => {
      if (mode === 'restored') {
        editor.value = note.text;
        enabled.checked = note.enabled;
      }
      shelf = null;
      show(null);
    });
    function cleanup() {
      // A close event from an earlier dialog can arrive after this one
      // has opened. Only tear down the form that actually closed.
      if (dialog.open && form.isConnected) {
        dialog.addEventListener('close', cleanup, {once: true});
        return;
      }
      const visible = form.isConnected;
      form.remove();
      if (visible && kept) toast('Unsaved context edits are kept in this tab until you reload. Reopen Context to finish.');
    }
    dialog.addEventListener('close', cleanup, {once: true});

    rebase(note);
    editor.value = note.text;
    enabled.checked = note.enabled;
    const earlier = kept;
    if (earlier && (clean(earlier.text) !== note.text || earlier.enabled !== note.enabled)) {
      if (earlier.base === note.version && !earlier.aside) {
        // Nothing changed since these edits began, so restoring them is safe.
        editor.value = earlier.text;
        enabled.checked = earlier.enabled;
        show('restored', 'Restored unsaved edits from earlier in this tab.');
      } else {
        // Keep the saved note in the editor. Never put older edits over a newer note.
        shelf = {...earlier, aside: true};
        show('draft', earlier.base === note.version ? 'Your unsaved edits are below.'
          : 'This note changed after your unsaved edits. The saved note is in the editor and your edits are below.');
      }
    } else {
      show(null);
    }
    if (!note.text || mode === 'restored') editor.focus();
  });
})();
