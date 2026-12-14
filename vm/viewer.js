'use strict';
const get = (id) => document.getElementById(id);
const superKey = [0xffeb, 'MetaLeft'];
const altKey = [0xffe9, 'AltLeft'];
const shortcuts = {
  search: [superKey, [0x20, 'Space']],
  chat: [superKey, [0xff0d, 'Enter']],
  browser: [superKey, [0x62, 'KeyB']],
  files: [superKey, [0x65, 'KeyE']],
  terminal: [[0xffe3, 'ControlLeft'], altKey, [0x74, 'KeyT']],
  switch: [altKey, [0xff09, 'Tab']],
};

let RFB, client, timer, pending, scale = true, connected = false;
const stages = ['Connecting', 'Starting the Linux kernel', 'Starting Alpine Linux',
  'Preparing first boot', 'Installing', 'Finishing installation', 'Starting desktop services',
  'Starting graphics', 'Opening the Xfce desktop'];

// Defer retries in the background. Allow brief tab switches, then stop the
// display stream entirely. Disconnecting VNC leaves the Linux guest running.
let suspendTimer;
function suspendIfHidden() {
  clearTimeout(suspendTimer);
  if (!document.hidden || !connected || !get('waiting').hidden) return;
  suspendTimer = setTimeout(() => {
    if (!document.hidden || !connected) return;
    reset();
    schedule(() => connect(), 0);
  }, 10000);
}
function resume() {
  if (!pending || document.hidden) return;
  const task = pending;
  pending = null;
  task();
}
function schedule(task, delay) {
  pending = task;
  if (!document.hidden) timer = setTimeout(resume, delay);
}
document.addEventListener('visibilitychange', () => {
  suspendIfHidden();
  if (!pending) return;
  clearTimeout(timer);
  resume();
});

function status(label, title, message, hint, paused = false) {
  get('connection').textContent = label;
  get('headline').textContent = title;
  if (get('status').textContent !== message) get('status').textContent = message;
  get('hint').textContent = hint;
  get('reveal').hidden = !connected;
  get('reconnect').hidden = !paused || connected || !RFB;
  const packages = message.match(/(\d+) of (\d+)/);
  const stage = stages.findIndex(step => message.startsWith(step));
  get('progress').hidden = stage < 0 || paused;
  if (stage >= 0) {
    get('progress').max = stages.length + 1;
    get('progress').value = stage + 1;
  }
  if (packages) {
    get('progress').max = Number(packages[2]);
    get('progress').value = Number(packages[1]);
  }
}
function reveal() {
  if (!connected) return;
  get('waiting').hidden = true;
  suspendIfHidden();
  if (get('panel').hidden) client.focus();
}
get('reveal').onclick = reveal;

async function bootStatus(rfb, previous) {
  let stage;
  try {
    const response = await fetch('/boot', {cache: 'no-store', signal: AbortSignal.timeout(4000)});
    if (response.ok) {
      stage = (await response.text()).trim();
      const info = response.headers?.get('X-Desktop');
      if (info && client === rfb) {
        get('machine').textContent = info.replace(' | ', ' · ').replace(/(\d+)x(\d+)/, '$1 × $2');
        get('machine').hidden = false;
      }
    }
  } catch {
    // The display may still work if the boot status request fails.
  }
  if (client !== rfb || !connected) return;
  if (stage === 'ready') {
    get('connection').textContent = 'Connected';
    for (const id of Object.keys(shortcuts)) get(id).disabled = false;
    if (!get('waiting').hidden) reveal();
    return;
  }
  if (stage?.startsWith('Boot stopped')) {
    status('Stopped', 'Linux couldn’t start', stage, 'Restart Desktop.command after fixing the error.', true);
    return;
  }
  if (stage !== previous || !stage) {
    const hint = /install|first boot/i.test(stage)
      ? 'The first setup can take several minutes. Later starts reuse this installation.'
      : '';
    status('Starting', 'AI OS', stage || 'Checking startup progress…', hint);
  }
  schedule(() => bootStatus(rfb, stage), 650);
}

// Invalidate the old session before disconnecting it. A late event or boot
// response must never hide the current display or start a second retry loop.
function reset() {
  clearTimeout(timer);
  clearTimeout(suspendTimer);
  pending = null;
  const old = client;
  client = null;
  connected = false;
  if (old) old.disconnect();
  get('screen').replaceChildren();
  get('waiting').hidden = false;
  get('machine').hidden = true;
  for (const id of Object.keys(shortcuts)) get(id).disabled = true;
}
function offline() {
  reset();
  status(
    'Offline',
    'Desktop disconnected',
    'Open Desktop.command on your Mac to start Linux.',
    'This tab reconnects automatically while it’s open.',
    true,
  );
  schedule(() => connect(true), 5000);
}
function connect(retrying = false) {
  reset();
  if (!retrying) status('Connecting', 'AI OS', 'Connecting…', '');
  const rfb = new RFB(get('screen'), 'ws://' + location.host + '/rfb', {
    shared: true,
    wsProtocols: ['binary'],
  });
  client = rfb;
  rfb.scaleViewport = scale;
  rfb.resizeSession = false;
  // noVNC negotiates a local cursor automatically. Show a fallback dot when
  // QEMU has no cursor image. Prefer low CPU cost on the loopback connection.
  rfb.showDotCursor = true;
  rfb.qualityLevel = 9;
  rfb.compressionLevel = 0;
  rfb.background = '#0d1522';
  timer = setTimeout(offline, 12000);
  rfb.addEventListener('connect', () => {
    if (client !== rfb) return;
    clearTimeout(timer);
    connected = true;
    status('Starting', 'AI OS', 'Checking startup progress…', '');
    bootStatus(rfb);
  });
  rfb.addEventListener('disconnect', () => {
    if (client === rfb) offline();
  });
}

function controls(visible) {
  get('panel').hidden = !visible;
  get('handle').setAttribute('aria-expanded', String(visible));
  if (visible) get('close').focus();
  else if (connected && get('waiting').hidden) client.focus();
  else get('handle').focus();
}
get('handle').onclick = () => controls(true);
get('close').onclick = () => controls(false);
document.addEventListener('pointerdown', (event) => {
  if (!get('panel').hidden && !get('controls').contains(event.target)) controls(false);
});
document.addEventListener('keydown', (event) => {
  if (!get('panel').hidden && event.key === 'Escape') {
    event.stopPropagation();
    event.preventDefault();
    controls(false);
  }
}, true);

get('full').hidden = !document.fullscreenEnabled;
get('full').onclick = async () => {
  try {
    if (document.fullscreenElement) await document.exitFullscreen();
    else await document.documentElement.requestFullscreen();
    controls(false);
  } catch {
    get('full').hidden = true;
  }
};
document.addEventListener('fullscreenchange', () => {
  get('full-label').textContent = document.fullscreenElement ? 'Exit full screen' : 'Full screen';
});
for (const id of ['fit', 'actual']) {
  get(id).onclick = () => {
    scale = id === 'fit';
    if (client) client.scaleViewport = scale;
    get('fit').setAttribute('aria-pressed', String(scale));
    get('actual').setAttribute('aria-pressed', String(!scale));
    controls(false);
  };
}
for (const [id, keys] of Object.entries(shortcuts)) {
  get(id).onclick = () => {
    if (!connected || get(id).disabled) return;
    controls(false);
    for (const [sym, code] of keys) client.sendKey(sym, code, true);
    for (const [sym, code] of [...keys].reverse()) client.sendKey(sym, code, false);
  };
}
get('retry').onclick = get('reconnect').onclick = () => {
  controls(false);
  connect();
};
Promise.resolve(window.RFBReady)
  .then((driver) => {
    if (typeof driver !== 'function') throw new Error('Missing desktop viewer');
    RFB = driver;
    get('retry').disabled = false;
    if (document.hidden) schedule(() => connect(), 0);
    else connect();
  })
  .catch(() => {
    RFB = null;
    reset();
    get('retry').disabled = true;
    status('Unavailable', 'Viewer unavailable', 'The desktop viewer could not load.',
      'Run ./vm/setup-viewer.sh in the project folder and reload this tab.', true);
  });
