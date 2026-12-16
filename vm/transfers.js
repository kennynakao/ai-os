'use strict';

// The browser can submit File objects or opaque result IDs. The Mac picks and
// opens directories itself, so web pages cannot supply arbitrary host paths.
(() => {
  const el = id => document.getElementById('transfer-' + id);
  const dialog = document.getElementById('transfers');
  const handle = document.getElementById('handle');
  const limit = 1024 ** 3;
  const staging = new Set();
  let current, poll, version = 0, queryVersion = 0, queue = Promise.resolve();
  let dragTimer, folderBusy = false, previousJobs;

  async function post(route, data = {}, file = null) {
    const headers = {'X-AIOS-Viewer': '1'};
    if (file) {
      headers['Content-Type'] = 'application/octet-stream';
      headers['X-AIOS-Name'] = encodeURIComponent(file.name);
    } else {
      headers['Content-Type'] = 'application/json';
    }
    const response = await fetch('/transfer/' + route, {
      method: 'POST', headers, body: file || JSON.stringify(data),
      // The display page uses no-referrer. Preserve an exact Origin for local POSTs.
      cache: 'no-store', mode: 'same-origin', referrerPolicy: 'same-origin', redirect: 'error',
    });
    const result = await response.json().catch(() => null);
    if (!response.ok || !result) throw new Error(result?.error || 'File transfer is unavailable.');
    return result;
  }

  function row(name, detail) {
    const item = document.createElement('li');
    const text = document.createElement('div');
    const label = document.createElement('bdi');
    const note = document.createElement('small');
    label.textContent = name;
    note.textContent = detail;
    text.append(label, note);
    item.append(text);
    return item;
  }
  function size(bytes) {
    if (bytes < 1024) return bytes + ' B';
    if (bytes < 1024 ** 2) return (bytes / 1024).toFixed(1) + ' KiB';
    return (bytes / 1024 ** 2).toFixed(1) + ' MiB';
  }

  function activity() {
    const jobs = [...staging, ...(current?.jobs || [])];
    const signature = JSON.stringify(jobs);
    if (previousJobs === signature) return;
    previousJobs = signature;
    const labels = {staging: 'Preparing', queued: 'Queued', saved: 'Saved in Linux', failed: 'Failed'};
    el('history').hidden = !jobs.length;
    el('jobs').replaceChildren(...jobs.map(job => {
      const line = row(job.name, job.error || size(job.size));
      const status = document.createElement('span');
      status.textContent = labels[job.state] || 'Waiting';
      line.dataset.state = job.state;
      line.append(status);
      return line;
    }));
  }

  function resetSearch() {
    ++queryVersion;
    el('count').textContent = '';
    el('query').value = '';
    el('results').replaceChildren();
  }
  function display(state) {
    if (!state.enabled || state.folder !== current?.folder) resetSearch();
    current = state;
    const shared = Boolean(state.folder && state.enabled);
    el('content').hidden = !state.enabled;
    el('open').disabled = !state.enabled;
    el('indicator').textContent = !state.enabled ? 'Off' : shared ? 'Sharing' : 'From Mac';
    el('message').textContent = !state.enabled ? 'File transfer is off for this session.'
      : state.online ? '' : 'Waiting for Linux. Queued files will transfer when it connects.';
    handle.toggleAttribute('data-sharing', shared);
    handle.title = shared ? 'Desktop controls · Mac folder shared' : 'Desktop controls';
    el('folder').textContent = state.folder || '';
    el('grant').hidden = !shared;
    el('choose').hidden = shared || !state.picker;
    el('manual').hidden = shared || state.picker;
    activity();
  }

  async function refresh() {
    clearTimeout(poll);
    const request = ++version;
    try {
      const state = await post('status');
      if (request === version) display(state);
    } catch {
      if (request === version) el('message').textContent = 'Cannot reach file transfer. Try again.';
    }
    if (request === version && dialog.open && !document.hidden) {
      const busy = current?.jobs?.some(job => job.state === 'queued');
      poll = setTimeout(refresh, busy ? 1000 : 4000);
    }
  }
  function show() {
    if (dialog.open) return;
    // Release the canvas keyboard and the control panel's Escape shortcut.
    if (!document.getElementById('panel').hidden) document.getElementById('close').click();
    dialog.showModal();
    el('pick').focus();
    return refresh();
  }
  el('open').onclick = show;
  handle.addEventListener('click', refresh);
  el('close').onclick = () => dialog.close();
  dialog.addEventListener('close', () => {
    clearTimeout(poll);
    resetSearch();
    handle.focus();
  });
  document.addEventListener('visibilitychange', () => {
    if (document.hidden) clearTimeout(poll);
    else refresh();
  });

  function stage(item, submit, error = '') {
    const entry = {name: item.name, size: item.size, state: 'staging'};
    staging.add(entry);
    activity();
    // Keep large bodies sequential. Only a guest acknowledgement means saved.
    queue = queue.then(async () => {
      try {
        if (error) throw new Error(error);
        const job = await submit();
        staging.delete(entry);
        if (current?.enabled && !current.jobs.some(j => j.id === job.id)) current.jobs.unshift(job);
      } catch (err) {
        entry.state = 'failed';
        entry.error = err.message;
      }
      activity();
      refresh();
    });
  }
  async function addFiles(files, folders = []) {
    const loading = show();
    if (loading || !current?.enabled) {
      await (loading || refresh());
      if (!current?.enabled) return;
    }
    for (const name of folders) {
      stage({name}, null, 'Share a folder below or drop individual files.');
    }
    for (const file of files) {
      stage(file, () => post('drop', {}, file), file.size > limit ? 'Larger than 1 GiB.' : '');
    }
  }
  el('pick').onclick = () => el('input').click();
  el('input').onchange = event => {
    addFiles([...event.target.files]);
    event.target.value = '';
  };

  function highlight(on) {
    clearTimeout(dragTimer);
    el('overlay').hidden = !on || dialog.open;
    dialog.classList.toggle('dragging', on);
    if (on) dragTimer = setTimeout(() => highlight(false), 650);
  }
  for (const type of ['dragenter', 'dragover', 'drop']) {
    document.addEventListener(type, event => {
      const dt = event.dataTransfer;
      if (!dt || !Array.from(dt.types).includes('Files')) return;
      event.preventDefault();
      event.stopPropagation();
      if (type !== 'drop') {
        dt.dropEffect = 'copy';
        highlight(true);
        return;
      }
      highlight(false);
      // DataTransfer is readable only while handling the drop event.
      const entries = Array.from(dt.items || []).map(item => [item, item.webkitGetAsEntry?.()]);
      const folders = entries.filter(([, entry]) => entry?.isDirectory).map(([, entry]) => entry.name);
      const selected = folders.length
        ? entries.filter(([, entry]) => !entry?.isDirectory).map(([i]) => i.getAsFile()).filter(Boolean)
        : [...dt.files];
      addFiles(selected, folders);
    }, true);
  }
  document.addEventListener('dragleave', event => {
    if (!event.relatedTarget) highlight(false);
  }, true);

  async function folder(action) {
    if (folderBusy) return;
    folderBusy = el('choose').disabled = el('revoke').disabled = true;
    ++version;
    clearTimeout(poll);
    try {
      const result = await post(action);
      display({...current, folder: result.folder});
      await refresh();
      if (dialog.open) {
        const focus = current.folder ? el('query') : current.picker ? el('choose') : el('pick');
        focus.focus();
      }
    } catch (error) {
      el('message').textContent = error.message;
    } finally {
      folderBusy = el('choose').disabled = el('revoke').disabled = false;
    }
  }
  el('choose').onclick = () => folder('choose');
  el('revoke').onclick = () => folder('revoke');

  el('search').onsubmit = async event => {
    event.preventDefault();
    const q = el('query').value.trim();
    if (!q || !current?.folder) return;
    const request = ++queryVersion;
    el('results').replaceChildren();
    el('count').textContent = 'Searching…';
    try {
      const result = await post('find', {q});
      if (request !== queryVersion) return;
      if (result.folder !== current.folder) {
        resetSearch();
        refresh();
        return;
      }
      const count = result.files.length;
      el('count').textContent = result.truncated ? 'Some results may be missing. Narrow your search.'
        : count ? count + (count === 1 ? ' match' : ' matches') : 'No files found.';
      for (const file of result.files) {
        const line = row(file.name, file.path + ' · ' + size(file.size));
        const send = document.createElement('button');
        send.disabled = file.size > limit;
        send.textContent = send.disabled ? 'Over 1 GiB' : 'Copy';
        send.setAttribute('aria-label', 'Copy ' + file.name + ' to Linux');
        send.onclick = () => stage(file, () => post('copy', {id: file.id}));
        line.append(send);
        el('results').append(line);
      }
    } catch (error) {
      if (request === queryVersion) el('count').textContent = error.message;
    }
  };
  refresh();
})();
