'use strict';

// Native setup is unavailable in the example container and regular browsers.
// The Mac bridge can only start a fixed engine after native confirmation.
// Model pulls stay in the normal workspace job queue.
const localSetup = (() => {
  const bridge = () => globalThis.webkit?.messageHandlers?.aiOSSetup;
  let working = false, trouble = '', selected = '', jobID = '', started = false;
  const button = (key, label, cls = 'primary') =>
    `<button type="button" class="${cls}" data-local-setup="${key}">${label}</button>`;
  const row = (title, detail, controls) =>
    `<div class="panel" id="local-setup"><div class="row">${icon('layers')}<div role="status"><strong>${e(title)}</strong><small>${e(detail)}</small></div>${controls}</div></div>`;
  const compact = () => (state.suggestions || []).find(m => !m.blocked);
  const paint = () => {
    if (view === 'library') {
      pageKey = '';
      render();
    }
  };

  async function start() {
    working = true;
    trouble = '';
    paint();
    const progress = setInterval(async () => {
      const card = $('local-setup');
      if (!card || !working) return;
      try {
        const bytes = await bridge().postMessage('progress');
        if (working && bytes >= 0 && card.isConnected) {
          card.querySelector('small').textContent = bytes >= 193525367
            ? 'Verifying the download and preparing Ollama…'
            : fmt(bytes) + ' of 194 MB downloaded. You can keep working.';
          if (!card.querySelector('button')) card.querySelector('.row').insertAdjacentHTML('beforeend',
            button('cancel', 'Pause', 'border'));
        }
      } catch { /* The original start request reports the final result. */ }
    }, 750);
    try {
      if (await bridge().postMessage('start')) {
        started = true;
        await api('refresh', {});
        await refresh();
      }
    } finally {
      clearInterval(progress);
      working = false;
    }
  }

  async function pull() {
    const item = compact();
    if (!item || !state.inventory.online || state.jobs.some(j => j.kind === 'download' && active(j))) return;
    if (!confirm('Download ' + item.name + ' from the Ollama registry? About ' + fmt(item.size) +
        ' will be stored in the connected Ollama library.')) return;
    working = true;
    trouble = '';
    selected = item.name;
    jobID = '';
    paint();
    try {
      const result = await api('pull', {model: item.name});
      jobID = result.id;
      await refresh();
    } finally { working = false; }
  }

  document.addEventListener('click', async event => {
    const control = event.target.closest('[data-local-setup]');
    if (!control || !bridge() || view !== 'library') return;
    const command = control.dataset.localSetup;
    try {
      if (command === 'cancel') {
        await bridge().postMessage('cancel');
        return;
      }
      if (working) return;
      if (command === 'start') await start();
      if (command === 'pull') await pull();
    } catch (error) {
      trouble = error.message || 'Setup stopped. Check your connection and try again.';
    }
    paint();
  });

  return function localSetup(pending) {
    if (!bridge()) return '';
    const {online, models} = state.inventory;
    if (working && !online) return row('Starting Ollama', 'Review the Mac prompt. Model weights are a separate download.', '');
    if (!online) return row('1 · Connect Ollama', trouble ||
      'Open an installed app or set up a private engine (194 MB). You can also start Ollama yourself and choose Refresh.',
      button('start', trouble ? 'Retry setup' : 'Set up Ollama'));
    const ready = models.find(m => m.name === selected) || (started && models[0]);
    if (ready) return row('Ready for local chat', ready.name + ' is installed. Your draft stays in chat.',
      btn('use', ready.name, 'Return to chat', 'primary'));
    if (models.length) return '';
    if (pending) return row('2 · Downloading ' + pending.model, 'Follow progress below. Your draft stays in chat.',
      pending.status === 'stopping' ? '' : btn('stop', pending.id, 'Stop', 'border'));
    if (working) return row('Connecting to the model library', 'Waiting for Ollama…', '');
    const job = state.jobs.find(j => j.id === jobID);
    if (job?.status === 'done') return row('Download complete', 'Waiting for Ollama to list this model.',
      btn('refresh', '', 'Refresh', 'border'));
    const item = compact();
    const previous = job ? (job.status === 'failed' ? 'Download failed. Check Activity for details. ' : 'Download stopped. ') : '';
    return row('2 · Choose your first model', trouble || previous + (item
      ? 'Try ' + item.name + ' for short chats. About ' + fmt(item.size) + ' from Ollama. ' + fmt(state.host.free) + ' free on the workspace disk.'
      : 'Check available memory before choosing a download below. File search is ready now.'),
      item ? button('pull', previous || trouble ? 'Try again' : 'Download model') : '');
  };
})();
