'use strict';
const get = (id) => document.getElementById(id);
let client,
  retryTimer,
  active = false,
  scale = true;
function connected(value) {
  active = value;
  if (!value) get('waiting').hidden = false;
  for (const id of ['terminal', 'switch', 'fit']) get(id).disabled = !value;
}
function reveal() {
  get('waiting').hidden = true;
  client.focus();
}
get('reveal').onclick = reveal;
async function bootStatus(rfb) {
  if (client !== rfb || !active || get('waiting').hidden) return;
  try {
    const response = await fetch('/boot', {cache: 'no-store'});
    const stage = await response.text();
    if (client !== rfb || !active) return;
    if (!response.ok || stage === 'ready') return reveal();
    get('status').textContent = stage;
    get('reveal').hidden = false;
  } catch {
    get('status').textContent = 'Waiting for the virtual machine…';
  }
  setTimeout(() => bootStatus(rfb), 1200);
}
function controls(visible) {
  get('panel').hidden = !visible;
  get('handle').setAttribute('aria-expanded', String(visible));
  if (!visible && active) client.focus();
}
function connect(RFB) {
  clearTimeout(retryTimer);
  const old = client;
  client = null;
  if (old) old.disconnect();
  connected(false);
  get('screen').replaceChildren();
  const rfb = new RFB(get('screen'), 'ws://' + location.host + '/rfb', {
    shared: true,
    wsProtocols: ['binary'],
  });
  client = rfb;
  rfb.scaleViewport = scale;
  rfb.resizeSession = false;
  rfb.qualityLevel = 9;
  rfb.compressionLevel = 1;
  rfb.background = '#100d18';
  rfb.addEventListener('connect', () => {
    if (client !== rfb) return;
    connected(true);
    bootStatus(rfb);
  });
  rfb.addEventListener('disconnect', () => {
    if (client !== rfb) return;
    connected(false);
    get('status').textContent = 'Waiting for the local virtual machine…';
    retryTimer = setTimeout(() => connect(RFB), 3000);
  });
}
get('handle').onclick = () => controls(get('panel').hidden);
get('screen').addEventListener('pointerdown', () => {
  if (!get('panel').hidden) controls(false);
});
document.addEventListener(
  'keydown',
  (event) => {
    if (!get('panel').hidden && event.key === 'Escape') {
      event.stopPropagation();
      event.preventDefault();
      controls(false);
    }
  },
  true,
);
get('full').hidden = !document.fullscreenEnabled;
get('full').onclick = async () => {
  try {
    if (document.fullscreenElement) await document.exitFullscreen();
    else await document.documentElement.requestFullscreen();
  } catch {
    get('full').hidden = true;
  }
  controls(false);
};
document.addEventListener('fullscreenchange', () => {
  get('full').textContent = document.fullscreenElement ? 'Exit full screen' : 'Full screen';
});
get('fit').onclick = () => {
  scale = !scale;
  client.scaleViewport = scale;
  get('fit').textContent = scale ? 'Actual size' : 'Fit to window';
  controls(false);
};
function chord(keys) {
  controls(false);
  if (!active) return;
  for (const [sym, code] of keys) client.sendKey(sym, code, true);
  for (const [sym, code] of keys.reverse()) client.sendKey(sym, code, false);
}
const alt = [0xffe9, 'AltLeft'];
get('terminal').onclick = () => chord([[0xffe3, 'ControlLeft'], alt, [0x74, 'KeyT']]);
get('switch').onclick = () => chord([alt, [0xff09, 'Tab']]);
get('retry').onclick = () => location.reload();
connected(false);
Promise.resolve(window.RFBReady)
  .then(connect)
  .catch(() => {
    get('status').textContent = 'The viewer could not start. Run ./vm/setup-viewer.sh and reload.';
  });
