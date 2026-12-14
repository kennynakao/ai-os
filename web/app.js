'use strict';
const $ = (id) => document.getElementById(id);
const icons = {
  pin: 'M15 3l6 6-3 1-4 5v4l-9-9h4l5-4zM9 15l-6 6',
  copy: 'M9 9h12v12H9zM15 6V3H3v12h3',
  more: 'M4 12h.1m7.9 0h.1m7.9 0h.1',
  back: 'M19 12H5m6 6-6-6 6-6',
  enter: 'M19 5v10H5m5 5-5-5 5-5',
  folder: 'M3 6V4h6l2 3h10v13H3z',
  harness: 'M4 5h6v6H4zM14 13h6v6h-6zM7 11v3q0 2 2 2h5M10 8h6q1 0 1 1v4',
  compare: 'M4 4h6v16H4zM14 4h6v16h-6z',
  check: 'm4 12 5 5L20 6',
  edit: 'M15 5l4 4M3 21l5-1 13-13a2 2 0 0 0 0-3l-1-1a2 2 0 0 0-3 0L4 16Z',

  plus: 'M12 5v14M5 12h14',
  arrow: 'M12 19V5m-6 6 6-6 6 6',
  chevron: 'm9 6 6 6-6 6',
  down: 'm6 9 6 6 6-6',
  x: 'M6 6l12 12M6 18 18 6',
  expand: 'M14 4h6v6m0-6-6 6M4 14v6h6m-6 0 6-6',
  compact: 'M20 10h-6V4m0 6 6-6M4 14h6v6m0-6-6 6',
  history: 'M3 4v6h6M3 10a9 9 0 1 1 1 7M12 7v5l3 2',
  paperclip: 'M21 10 11 20a6 6 0 0 1-8.5-8.5L12 2a4 4 0 0 1 5.7 5.7l-9.5 9.5a2 2 0 0 1-2.8-2.8L14 6',

  chat: 'M20 12a8 8 0 0 1-12 7l-5 1 1.7-4.5A8 8 0 1 1 20 12Z',
  library: 'M4 4v16m4-16v16m4-15v15m3-15 5 14',
  pulse: 'M2 12h5l3-8 4 16 3-8h5',
  data: 'M4 6a8 3 0 1 1 16 0 8 3 0 1 1-16 0v12a8 3 0 0 0 16 0V6M4 12a8 3 0 0 0 16 0',
  settings: 'M4 7h5m4 0h7M4 17h10m4 0h2M9 7a2 2 0 1 1 4 0 2 2 0 1 1-4 0m5 10a2 2 0 1 1 4 0 2 2 0 1 1-4 0',
  computer: 'M4 4h16v12H4zM2 20h20',
  layers: 'm12 3 10 5-10 5L2 8zM2 12l10 5 10-5M2 16l10 5 10-5',
  lock: 'M5 10h14v11H5zM8 10V7a4 4 0 1 1 8 0v3M12 15v2',
  file: 'M5 3h9l5 5v13H5zM14 3v6h5m-10 4h6m-6 4h5',
  download: 'M12 3v12m-5-5 5 5 5-5M4 16v4h16v-4',
  trash: 'M4 6h16M9 6V3h6v3m3 0-1 15H7L6 6m4 4v7m4-7v7',
  cloud: 'M7 18a5 5 0 0 1 0-10 6 6 0 0 1 11 2 4 4 0 0 1 0 8Z',
  refresh: 'M20 10a8 8 0 1 0-1 7m1-12v5h-5',
  star: 'm12 2 2.6 7.4L22 12l-7.4 2.6L12 22l-2.6-7.4L2 12l7.4-2.6Z',
  search: 'M17 10a7 7 0 1 1-14 0 7 7 0 1 1 14 0m-2 5 6 6',
  stop: 'M6 6h12v12H6z',
};
const icon = (k) =>
  `<svg class="svg" aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round"><path d="${icons[k]}"/></svg>`;
document.querySelectorAll('[data-icon]').forEach((i) => (i.innerHTML = icon(i.dataset.icon)));
const e = (s) =>
  String(s ?? '').replace(
    /[&<>"']/g,
    (k) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[k],
  );
const btn = (a, id, label, cls = '', title = '') =>
  `<button type="button" data-act="${a}" data-id="${e(id)}" class="${cls}" ${title ? 'aria-label="' + e(title) + '" title="' + e(title) + '"' : ''}>${label}</button>`;
const fmt = (n) =>
  n >= 1e9
    ? (n / 1e9).toFixed(1) + ' GB'
    : n >= 1e6
      ? (n / 1e6).toFixed(1) + ' MB'
      : n >= 1000
        ? Math.round(n / 1e3) + ' KB'
        : n + ' B';
const stamp = (n) => new Date(n * 1000).toLocaleTimeString([], { hour12: false });
const active = (j) => ['queued', 'running', 'stopping', 'approval'].includes(j.status);
const status = (j) =>
  `<span class="tag ${e(j.status)}">${e({ approval: 'Review', done: 'Complete' }[j.status] || j.status)}</span>`;
const names = {
  chat: 'Chat',
  library: 'Models & harnesses',
  activity: 'Activity',
  data: 'Data map',
  settings: 'Settings',
  host: 'Environment',
};

const catalog = [
  ['qwen2.5:0.5b', '398 MB · Dense 4-bit model for small devices.'],
  ['granite3.1-moe:1b-instruct-q4_K_M', '834 MB · Native MoE. Routes each token to 8 of 32 experts.'],
  ['llama3.2:1b', 'Small language model for everyday tasks.'],
  ['gemma3:1b', 'Text generation and multilingual tasks.'],
];
let state,
  view = 'chat',
  chat = '',
  attached = [],
  model = 'auto',
  turns = [],
  timer,
  watch = '',
  pageKey = '',
  locked = false;
const hostName = () => (state.host.os === 'Darwin' ? 'This Mac' : state.host.os + ' · ' + state.host.arch);
const display = (m) =>
  ({ openai: 'OpenAI', anthropic: 'Claude', auto: 'Auto', search: 'File search', offline: 'Offline' })[m] ||
  m;
async function api(path, body) {
  const response = await fetch('/api/' + path, {
    headers: { 'X-AIOS': 'workspace', 'Content-Type': 'application/json' },
    method: body ? 'POST' : 'GET',
    body: body ? JSON.stringify(body) : undefined,
  });
  const result = await response.json();
  if (!response.ok) throw new Error(result.error || 'Request failed.');
  return result;
}
let notice;
function toast(text) {
  $('message').textContent = text;
  $('message').hidden = false;
  clearTimeout(notice);
  notice = setTimeout(() => ($('message').hidden = true), 4700);
}
function modal(title, html) {
  watch = '';
  $('inside').innerHTML =
    `<div class="line"><h2 id="dialog-title" class="wrap">${e(title)}</h2><span class="spacer"></span>${btn('close', '', icon('x'), 'icon', 'Close')}</div>` +
    html;
  if (!$('modal').open) $('modal').showModal();
}
function close() {
  watch = '';
  $('modal').close();
}
$('modal').addEventListener('close', () => (watch = ''));
$('modal').addEventListener('click', (ev) => {
  if (ev.target === $('modal')) close();
});
const intro = (title, sub, button = '') =>
  `<div class="intro"><div><h1>${title}</h1><p>${sub}</p></div><span class="spacer"></span>${button}</div>`;
const section = (title) => `<div class="section"><h2>${title}</h2></div>`;
const empty = (i, title, sub, button = '') =>
  `<div class="empty">${icon(i)}<h3>${title}</h3><p>${sub}</p>${button}</div>`;

// Roll a twisting elliptical tube through its own center. Draw only its
// camera-facing facets, back to front, so no WebGL context is necessary.
const still = matchMedia('(prefers-reduced-motion: reduce)');
let frame,
  phase = 0;
function drawRing(ctx, t) {
  const { sin, cos, PI, hypot, max, min } = Math,
    n = state?.compute?.economy ? 54 : 92,
    m = state?.compute?.economy ? 16 : 28,
    tau = PI * 2;
  const points = [],
    facets = [];
  const tilt = 0.56 + 0.18 * sin(0.63 * t),
    ct = cos(tilt),
    st = sin(tilt);
  const roll = -0.48 + 0.32 * cos(0.52 * t),
    cr = cos(roll),
    sr = sin(roll);
  for (let i = 0; i < n; i++) {
    const u = (i * tau) / n;
    const twist = 1.5 * u - 0.55 * t,
      wobble = 0.135 * sin(2 * u + 0.84 * t);
    for (let j = 0; j < m; j++) {
      const v = (j * tau) / m,
        p = v + t + 0.35 * sin(2 * u);
      const a = 0.505 * cos(p),
        b = 0.34 * sin(p);
      const r = 1 + a * cos(twist) - b * sin(twist);
      const z = wobble + a * sin(twist) + b * cos(twist);
      const theta = u + 0.14 * sin(p + twist);
      const x = r * cos(theta),
        y = r * sin(theta);
      const yy = y * ct - z * st,
        depth = y * st + z * ct,
        scale = 114 / (1 - depth * 0.095);
      points.push([200 + scale * (cr * x - sr * yy), 184 + scale * (sr * x + cr * yy), depth * 114]);
    }
  }
  for (let i = 0; i < n; i++) {
    const next = (i + 1) % n;
    for (let j = 0; j < m; j++) {
      // Half a turn in the cross section joins the ends of the twist.
      const k = next ? j : (j + m / 2) % m;
      const a = points[i * m + j],
        b = points[next * m + k],
        c = points[next * m + ((k + 1) % m)],
        d = points[i * m + ((j + 1) % m)];
      const dx = c[0] - a[0],
        dy = c[1] - a[1],
        dz = c[2] - a[2],
        ex = d[0] - b[0],
        ey = d[1] - b[1],
        ez = d[2] - b[2];
      let x = dy * ez - dz * ey,
        y = dz * ex - dx * ez,
        z = dx * ey - dy * ex;
      if (z <= 0) continue;
      const length = hypot(x, y, z);
      x /= length;
      y /= length;
      z /= length;
      const key = max(0, -0.36 * x - 0.72 * y + 0.59 * z),
        edge = (1 - z) ** 2;
      const light = 0.46 + 0.47 * key + 0.33 * edge + 0.08 * sin(((j * tau) / m) * 4 + ((i * tau) / n) * 2);
      const spec = 88 * max(0, -0.24 * x - 0.42 * y + 0.87 * z) ** 12 + 34 * edge;
      const warm = 0.5 + 0.5 * cos((j * tau) / m + ((i * tau) / n) * 1.5 + 0.65 * sin(t));
      const rgb = [112 + 154 * warm, 81 + 64 * warm, 245 - 133 * warm].map((v) =>
        min(255, Math.round(v * light + spec)),
      );
      facets.push({ a, b, c, d, depth: a[2] + b[2] + c[2] + d[2], color: 'rgb(' + rgb.join(',') + ')' });
    }
  }
  ctx.clearRect(0, 0, 400, 368);
  ctx.lineJoin = 'round';
  facets.sort((a, b) => a.depth - b.depth);
  for (const { a, b, c, d, color } of facets) {
    ctx.beginPath();
    ctx.moveTo(a[0], a[1]);
    ctx.lineTo(b[0], b[1]);
    ctx.lineTo(c[0], c[1]);
    ctx.lineTo(d[0], d[1]);
    ctx.closePath();
    ctx.fillStyle = ctx.strokeStyle = color;
    ctx.lineWidth = 1.2;
    ctx.fill();
    ctx.stroke();
    ctx.beginPath();
    ctx.moveTo(a[0], a[1]);
    ctx.lineTo(d[0], d[1]);
    ctx.strokeStyle = 'rgba(36,13,63,.39)';
    ctx.lineWidth = 1.3;
    ctx.stroke();
  }
}
function animateRing() {
  cancelAnimationFrame(frame);
  const canvas = document.getElementById('torus');
  if (!canvas || document.hidden) return;
  const ctx = canvas.getContext('2d');
  if (!ctx) {
    canvas.replaceWith(Object.assign(new Image(), { src: '/icon.svg', className: 'torus', alt: '' }));
    return;
  }
  let last = performance.now();
  drawRing(ctx, phase);
  function loop(now) {
    const busy = state?.jobs.some(active);
    const constrained = state?.compute?.economy || state?.host.os === 'Linux';
    const interval = constrained ? 100 : 50;
    if (busy || state?.compute?.paused || state?.compute?.hardware.thermal === 'fair' ||
        $('modal').open || !$('history').hidden) {
      last = now;
    } else if (now - last >= interval) {
      phase += Math.min(100, now - last) * 0.00125;
      last = now;
      drawRing(ctx, phase);
    }
    frame = requestAnimationFrame(loop);
  }
  if (!still.matches) frame = requestAnimationFrame(loop);
}
document.addEventListener('visibilitychange', animateRing);
still.addEventListener('change', animateRing);
const art = '<canvas id="torus" class="torus" width="400" height="368" aria-hidden="true"></canvas>';
function startScreen() {
  return `<div class="hero">${art}<h1>How can I help?</h1>${!state.inventory.models.length && !(state.prefs.cloud === 'ask' && state.inventory.cloud.length) ? '<p>Add a local model or search a text file.</p>' : ''}</div>`;
}
const rail = $('side');
const historyButton = rail.querySelector('[data-act="history"]');
let expanded = false;
try {
  expanded = localStorage.getItem('aios-window') === 'expanded';
} catch {}
function sizeWindow(wide) {
  expanded = wide;
  $('layout').classList.toggle('compact', !wide);
  $('expand').innerHTML = icon(wide ? 'compact' : 'expand');
  const label = wide ? 'Restore compact window' : 'Expand window';
  $('expand').setAttribute('aria-label', label);
  $('expand').title = label + ' (Alt + Enter)';
}
sizeWindow(expanded);
function toggleSize() {
  const el = $('pane'),
    bottom = el.scrollHeight - el.clientHeight - el.scrollTop < 65;
  sizeWindow(!expanded);
  try {
    localStorage.setItem('aios-window', expanded ? 'expanded' : 'compact');
  } catch {}
  if (bottom && chat && view === 'chat') el.scrollTop = el.scrollHeight;
}
function toggleHistory(visible) {
  historyButton.setAttribute('aria-expanded', String(visible));
  $('history').hidden = $('scrim').hidden = !visible;
  if (visible) {
    $('history-search').value = '';
    drawHistory();
    $('history-search').focus();
  }
  else if ($('history').contains(document.activeElement)) historyButton.focus();
}
let historyKey = '';
function sidebar() {
  const jobs = state.jobs.filter(active),
    online = state.inventory.online;
  $('host').textContent = hostName();
  $('runtime').textContent = online
    ? state.inventory.models.length + ' local model' + (state.inventory.models.length === 1 ? '' : 's')
    : 'Ollama offline';
  $('lamp').classList.toggle('muted', !online);
  $('activity').classList.toggle('busy', !!jobs.length);
  $('activity').dataset.tip = jobs.length ? 'Activity · ' + jobs.length + ' active' : 'Activity';
  const heading = view === 'chat' ? state.chats?.find((c) => c.id === chat)?.title || turns[0]?.question || 'New chat' : names[view];
  $('viewTitle').textContent = heading;
  $('viewTitle').title = heading;
  document.title = heading + ' · AI OS';
  rail.querySelectorAll('[data-act="tab"]').forEach((button) => {
    const selected = button.dataset.id === view;
    button.classList.toggle('chosen', selected);
    if (selected) button.setAttribute('aria-current', 'page');
    else button.removeAttribute('aria-current');
  });
  const key = JSON.stringify([chat, view, state.chats]);
  if (historyKey !== key) {
    historyKey = key;
    drawHistory();
  }
}
const defaultHarness = {
  id: 'direct',
  name: 'Direct',
  description: 'Ask a question using the selected model.',
  min_files: 0,
  skills: ['Route', 'Answer'],
};
const harnesses = () => (state.harnesses?.length ? state.harnesses : [defaultHarness]);
let harness = 'direct';
function currentHarness() {
  const item = harnesses().find((h) => h.id === harness) || defaultHarness;
  return model === 'search' ? defaultHarness : item;
}
const required = (h) => Math.max(0, h.min_files - attached.length);
function harnessHint(h) {
  const count = model === 'search' && !attached.length ? 1 : required(h);
  return count
    ? 'Attach ' +
        count +
        (attached.length ? ' more' : '') +
        ' file' +
        (count === 1 ? '' : 's') +
        ' to use ' +
        (model === 'search' ? 'File search' : h.name) +
        '.'
    : '';
}
function skillNodes(skills) {
  return `<span class="skill-chain">${skills.map((skill, i) => `<span class="skill-node">${i ? icon('chevron') : ''}<span>${e(skill)}</span></span>`).join('')}</span>`;
}
function harnessCards() {
  return `<div class="harness-list">${harnesses()
    .map((h) => {
      const selected = h.id === currentHarness().id;
      const incompatible = model === 'search' && h.id !== 'direct';
      const title = incompatible
        ? 'Requires chat model'
        : required(h)
          ? 'Needs ' +
            required(h) +
            (attached.length ? ' more' : '') +
            ' file' +
            (required(h) === 1 ? '' : 's')
          : 'Ready';
      const type =
        { direct: 'chat', research: 'search', compare: 'compare', editor: 'edit' }[h.id] || 'harness';
      return `<button type="button" class="harness-card" data-act="use-harness" data-id="${e(h.id)}" aria-pressed="${selected}" ${incompatible ? 'disabled' : ''}>
    <span class="harness-icon">${icon(type)}</span>
    <span class="harness-body">
      <span class="line"><strong>${e(h.name)}</strong><small class="${required(h) || incompatible ? 'missing' : 'ready'}">${title}</small><span class="spacer"></span><span class="check">${selected ? icon('check') : ''}</span></span>
      <span class="harness-desc">${e(h.description)}</span>
      ${skillNodes(h.skills)}
    </span>
  </button>`;
    })
    .join('')}</div>`;
}
function showHarnesses() {
  const explanation =
    model === 'search'
      ? 'File search works with Direct only. Pick a chat model to use other harnesses.'
      : 'Choose how to handle your message. Each row shows the skills used in order.';
  modal('Harnesses & skills', `<small>${e(explanation)}</small>${harnessCards()}`);
}
function pickHarness(id) {
  if (!harnesses().some((h) => h.id === id)) return;
  if (model === 'search' && id !== 'direct') close();
  if (model === 'search' && id !== 'direct')
    return toast('Choose a chat model first. File search works with Direct only.');
  harness = id;
  close();
  saveDraft();
  if (view !== 'chat') return go('chat');
  compose();
  $('prompt').focus();
}
function syncHarness() {
  const item = currentHarness(),
    hint = harnessHint(item);
  $('harness-name').textContent = item.name;
  $('harness').title = 'Harnesses & skills · ' + item.name;
  $('harness').setAttribute('aria-label', 'Select harness · ' + item.name);
  if ($('harness-note').dataset.hint === hint) return !!hint;
  $('harness-note').dataset.hint = hint;
  $('harness-note').textContent = hint;
  $('harness-note').hidden = !hint;
  $('send').title = hint || 'Send message';
  if (hint) $('harness-note').insertAdjacentHTML('beforeend',btn('attach','',icon('plus')+'Attach files','note-action'));
  return !!hint;
}
function compose() {
  attached = attached.filter((id) => state.files.some((f) => f.id === id));

  $('modelname').textContent = display(model);
  $('models').title = 'Choose a model · ' + display(model);
  $('models').setAttribute('aria-label', 'Select model · ' + display(model));
  $('prompt').placeholder = promptHint();
  $('permission').innerHTML =
    state.prefs.cloud === 'off' ? icon('lock') + 'Local only' : icon('cloud') + 'Ask before cloud';
  $('permission').title = state.prefs.cloud === 'off' ? 'Local only' : 'Ask before cloud';
  $('permission').setAttribute('aria-label', $('permission').title);
  $('attached').innerHTML = state.files
    .filter((f) => attached.includes(f.id))
    .map((f) =>
      btn(
        'detach',
        f.id,
        icon('file') + '<span class="cut">' + e(f.name) + '</span>' + icon('x'),
        'chip',
        'Remove ' + f.name,
      ),
    )
    .join('');
  updateComposer();
}
function library() {
  const inv = state.inventory,
    offline = !inv.online;
  const installed = inv.models
    .map(
      (m) =>
        `<div class="row">${icon('layers')}<div><strong>${e(m.name)}</strong><small>${e(modelInfo(m))}</small></div>${btn('use', m.name, 'Use in chat', 'border')}</div>`,
    )
    .join('');
  const pending = state.jobs.find((j) => j.kind === 'download' && active(j));
  const cards = catalog
    .filter((c) => !inv.models.find((m) => m.name.toLowerCase() === c[0].toLowerCase()))
    .map(
      ([name, info]) =>
        `<div class="card"><h3>${e(name)}</h3><p>${info}</p>${btn('pull', name, icon('download') + 'Download', 'border')}</div>`,
    )
    .join('');
  return (
    intro(
      'Model library',
      'Choose an installed model or download one through Ollama.',
      btn('refresh', '', icon('refresh') + 'Refresh', 'border'),
    ) +
    (offline
      ? `<div class="notice">Ollama is offline. ${state.host.os === 'Darwin' ? 'On Apple Silicon, run <code>./scripts/local-ollama.sh setup</code> in the project folder.' : 'Start Ollama on this host at 127.0.0.1:11434.'} File search works offline.</div>`
      : '') +
    section('On this device') +
    `<div class="panel">${installed}<div class="row">${icon('search')}<div><strong>File search</strong><small>Built-in tool · Find passages in up to four text files without a language model.</small></div>${btn('use', 'search', 'Use in chat', 'border')}</div></div>` +
    (pending ? section('Downloading') + jobRow(pending) : '') +
    (!offline && !pending
      ? (cards ? section('Available to download') + '<div class="grid">' + cards + '</div>' : '') +
        section('Ollama library') +
        `<form class="line" id="custom"><input type="text" placeholder="Model name, e.g. qwen3:0.6b" required maxlength="100" aria-label="Ollama model name"><button class="primary">Download</button></form><p class="dim">Downloads contact the model registry. ${fmt(state.host.free)} free on the workspace disk.</p>`
      : '') +
    section('Harnesses & skills') +
    '<small>Select a workflow to use it in chat.</small>' +
    harnessCards()
  );
}
function settings() {
  const { cloud, stream } = state.prefs;
  return (
    intro('Settings', 'Saved on this device. The next request uses your updated settings.') +
    section('Chat') +
    `<div class="panel"><label class="row"><div><strong>Stream responses</strong><small>Show text as it arrives. Activity stays available in both modes.</small></div><input type="checkbox" id="stream" ${stream ? 'checked' : ''}></label>
 <label class="row"><div><strong>Cloud access</strong><small>Ask previews the exact message before each paid request.</small></div><select id="cloud"><option value="off">Local only</option><option value="ask" ${cloud === 'ask' ? 'selected' : ''}>Ask before cloud</option></select></label></div>` +
    localPerformance() +
    section('Provider accounts') +
    `<div class="panel">${['openai', 'anthropic'].map((k) => `<div class="row">${icon('cloud')}<div><strong>${display(k)} · ${e(state.cloud_models[k])}</strong><small>${k.toUpperCase()}_API_KEY</small></div><span class="tag">${state.inventory.cloud.includes(k) ? 'Key configured' : 'No key'}</span></div>`).join('')}</div><p class="dim" style="margin-top:12px">Optional API billing. Set keys on the host before launch. Subscription sign-in is not available in this build.</p>` +
    section('Local routing') +
    `<div class="notice">Auto checks available memory and thermal pressure before starting local inference. You can also select a model directly. In Ask mode it may suggest a configured cloud provider when no local model is available or the input exceeds 8,000 characters. Only the current question and current attachments are included in a cloud preview.</div>`
  );
}
function environment() {
  const h = state.host;
  return (
    intro('Environment', 'The runtime serving this window.') +
    `<div class="panel">${[
      ['Device', hostName()],
      ['Python', h.python + ' · ' + h.arch],
      ['Virtual environment', h.venv],
      ['Data directory', h.home],
      ['Space available', fmt(h.free)],
      ['Ollama', state.inventory.online ? 'Online · 127.0.0.1:11434' : 'Offline'],
    ]
      .map(([a, b]) => `<div class="row"><div><strong>${a}</strong><small>${e(b)}</small></div></div>`)
      .join('')}</div>` +
    section('Laptop companion') +
    '<p>From the project folder, open the virtual environment, connect to a Pi or open its Python environment over SSH.</p><pre>python3 companion/aios.py shell\npython3 companion/aios.py connect user@pi.local\npython3 companion/aios.py shell --pi user@pi.local</pre><p>Replace user@pi.local with the account and hostname you set in Raspberry Pi Imager.</p>'
  );
}
function render(force = false) {
  if (!state) return;
  const el = $('pane'),
    bottom = el.scrollHeight - el.clientHeight - el.scrollTop < 65;
  const home = view === 'chat' && !chat;
  document.querySelector('main').classList.toggle('home', home);
  $('composer').hidden = view !== 'chat';
  sidebar();
  const key = JSON.stringify([
    view,
    chat,
    view === 'chat' ? [turns, state.inventory.models.length] : state.jobs.map((j) => [j.updated, j.progress]),
    state.prefs,
    view === 'settings' ? state.compute : view === 'library' ? state.compute?.fits : undefined,
    state.inventory,
    state.files.map((f) => f.id),
    state.events.length,
  ]);
  if (pageKey !== key || force) {
    if (view === 'settings' && !force &&
        $('pane').contains(document.activeElement) && document.activeElement.tagName === 'SELECT') return;
    const openHelp = document.querySelector('.resource-help')?.open;
    if (view === 'library' && $('custom')?.querySelector('input').value && !force) return;
    pageKey = key;
    el.innerHTML =
      view === 'chat'
        ? home
          ? startScreen()
          : transcript()
        : `<div class="page">${{ library, activity, data: mapView, settings, host: environment }[view]()}</div>`;
    if (openHelp && view === 'settings') document.querySelector('.resource-help').open = true;
    animateRing();
    if (force) el.scrollTop = 0;
    if (view === 'chat' && !home && (bottom || force)) el.scrollTop = el.scrollHeight;
  }
  if (view === 'chat') compose();
  if (state.jobs.some(active)) {
    clearTimeout(timer);
    timer = setTimeout(tick, 350);
  }
  if (watch && $('modal').open) trace(watch);
}
let sequence = 0, importing = false;
async function refresh(force = false) {
  const seq = ++sequence,
    c = chat;
  const [s, t] = await Promise.all([api('state'), c ? api('messages/' + c) : Promise.resolve([])]);
  if (seq !== sequence || c !== chat) return;
  state = s;
  turns = t;
  $('network').hidden = true;
  if (chat && s.chats && !s.chats.some((item) => item.id === chat) && !t.length) {
    discardDraft(chat);
    chat = '';
    restoreDraft('');
    writeLocation(true);
  }
  if (['openai', 'anthropic'].includes(model) &&
      (state.prefs.cloud !== 'ask' || !state.inventory.cloud.includes(model))) model = 'auto';
  render(force);
}
function review(id) {
  const j = state.jobs.find((t) => t.id === id) || turns.find((t) => t.id === id);
  if (!j || j.status !== 'approval') return toast('Request no longer pending.');
  watch = '';
  modal(
    'Send this to ' + display(j.model) + '?',
    `<p>${e(j.reason)}</p><p>Uses ${e(state.cloud_models[j.model])} with separate API billing. Previous messages are excluded.</p><div class="label">Full outgoing message</div><pre>${e(j.review)}</pre><div class="buttons">${btn('approve', id, 'Send once', 'primary') + btn('stop', id, 'Decline', 'border')}</div>`,
  );
}
async function upload(list, use) {
  if (!list.length || importing) return;
  if (use && list.length + attached.length > 4) throw Error('Attach up to four files.');
  const target = chat;
  importing = true;
  if (view === 'chat') updateComposer();
  try {
    const items = [];
    for (const file of list) {
      if (file.size > 250000) throw Error('Choose text files up to 250 KB each.');
      let content;
      try {
        content = new TextDecoder('utf-8', { fatal: true }).decode(await file.arrayBuffer());
      } catch {
        throw Error(file.name + ' could not be read as UTF-8 text.');
      }
      if (!content.trim() || content.includes('\\0')) throw Error('Pick a non-empty text file.');
      items.push({ name: file.name, content });
    }
    for (const item of items) {
      const result = await api('upload', item);
      if (use && chat === target) {
        attached.push(result.id);
        saveDraft();
      }
    }
    if (use && chat !== target) toast('Files imported. Attach them from the data map.');
    await refresh();
    if (use && view === 'chat' && target === chat) $('prompt').focus();
  } finally {
    importing = false;
    if (view === 'chat') updateComposer();
  }
}
function choose() {
  if (attached.length >= 4) return toast('Remove a file to attach another.');
  if (!state.files.some((f) => !attached.includes(f.id))) {
    $('picker').click();
    return;
  }
  modal(
    'Add a text file',
    btn('upload', '', icon('plus') + 'Import from device', 'border') +
      `<div class="panel">${state.files.filter((f) => !attached.includes(f.id)).map((f) => btn('usefile', f.id, icon('file') + '<span class="cut">' + e(f.name) + '</span><span class="spacer"></span>' + icon('plus'), 'row')).join('')}</div>`,
  );
}
async function action(a, id) {
  if (a === 'reconnect') return tick();
  if (!state) return toast('Waiting for the workspace to connect.');
  if (locked) return;
  if (a === 'quick') return quickSearch();
  if (a === 'models') return showModels();
  if (a === 'manage-chat') return manageChat(id);
  if (a === 'pin-chat') {
    const item = conversations().find((c) => c.id === id);
    if (item) await updateChat(id, {pinned: !item.pinned});
    return;
  }
  if (a === 'copy' || a === 'reuse') return replyAction(a, id);
  if (a === 'start-harness') {
    pickHarness(id);
    if (required(currentHarness())) choose();
    return;
  }
  if (a === 'harnesses') return showHarnesses();
  if (a === 'use-harness') return pickHarness(id);
  if (a === 'expand') return toggleSize();
  if (a === 'history') return toggleHistory($('history').hidden);
  if (a === 'dismiss') return toggleHistory(false);
  if (a === 'close') return close();
  if (a === 'new') {
    if (!chat && view === 'chat' && ($('prompt').value.trim() || attached.length)) {
      if (!confirm('Clear this unsent draft and start a new chat?')) return;
      discardDraft('');
      restoreDraft('');
    }
    return go('chat', '');
  }
  if (a === 'tab') return go(id);
  if (a === 'chat') return go('chat', id);
  if (a === 'use') {
    if (view !== 'chat') await go('chat');
    else close();
    model = id;
    saveDraft();
    if (model === 'search' && harness !== 'direct')
      toast('File search uses Direct. Switch to a chat model to restore your harness.');
    compose();
    $('prompt').focus();
    return;
  }
  if (a === 'attach') return choose();
  if (a === 'upload') {
    close();
    $('picker').click();
    return;
  }
  if (a === 'detach') {
    attached = attached.filter((f) => f !== id);
    saveDraft();
    compose();
    return;
  }
  if (a === 'usefile') {
    if (view !== 'chat') await go('chat');
    if (attached.length >= 4) throw Error('Attach up to four files.');
    if (!attached.includes(id)) attached.push(id);
    saveDraft();
    close();
    compose();
    $('prompt').focus();
    return;
  }
  if (a === 'file') return inspect(id);
  if (a === 'trace') return trace(id);
  if (a === 'review') return review(id);
  if (a === 'refresh') {
    await api('refresh', {});
    await refresh(true);
    toast('Model list updated.');
    return;
  }
  if (a === 'pull') {
    if (
      !confirm(
        'Download ' + id + ' from the Ollama registry to this host? This uses disk space and network data.',
      )
    )
      return;
    await api('pull', { model: id });
    await go('activity');
    return;
  }
  if (a === 'stop' || a === 'approve') {
    await api(a, { id });
    close();
    await refresh();
    return;
  }
  if (a.startsWith('delete-')) {
    const kind = a.split('-')[1];
    if (
      !confirm(
        kind === 'chat'
          ? 'Delete this conversation and its activity history? Imported files will remain.'
          : 'Delete the imported copy? Existing answers and access records will remain.',
      )
    )
      return;
    await api('delete', { kind, id });
    attached = attached.filter((f) => f !== id);
    close();
    if (kind === 'chat') {
      discardDraft(id);
      if (id === chat) {
        chat = '';
        turns = [];
        restoreDraft('');
        writeLocation(true);
      }
    } else saveDraft();
    await refresh(true);
  }
}
const fail = (err) => {
  if ($('modal').open) close();
  toast(err.message || 'Could not reach the workspace.');
};
document.addEventListener('click', (ev) => {
  const b = ev.target.closest('[data-act]');
  if (b) action(b.dataset.act, b.dataset.id).catch(fail);
});
document.addEventListener('submit', (ev) => {
  if (ev.target.id === 'custom') {
    ev.preventDefault();
    action('pull', ev.target.querySelector('input').value.trim()).catch(fail);
  }
});
document.addEventListener('change', async (ev) => {
  try {
    const id = ev.target.id;
    if (id === 'picker') {
      const files = Array.from(ev.target.files);
      ev.target.value = '';
      await upload(files, view === 'chat');
    }
    if (id === 'cloud' || id === 'stream' || id === 'compute') {
      await api('settings', { cloud: $('cloud').value, stream: $('stream').checked, compute: $('compute')?.value });
      if ($('cloud').value === 'off' && ['openai', 'anthropic'].includes(model)) model = 'auto';
      ev.target.blur();
      await refresh();
      toast('Settings saved.');
    }
  } catch (err) {
    fail(err);
  }
});
$('ask').addEventListener('submit', async (ev) => {
  ev.preventDefault();
  const prompt = $('prompt').value.trim();
  if (!prompt || locked || importing || $('send').disabled || turns.some(active) || syncHarness()) return;
  locked = true;
  compose();
  try {
    const res = await api('submit', { chat, prompt, model, harness: currentHarness().id, files: attached });
    discardDraft(chat);
    chat = res.chat;
    attached = [];
    $('prompt').value = '';
    $('prompt').style.height = '';
    saveDraft();
    writeLocation();
    await refresh(true);
    if (state.jobs.find((j) => j.id === res.id)?.status === 'approval') review(res.id);
  } catch (err) {
    fail(err);
  } finally {
    locked = false;
    compose();
    if (!$('modal').open) $('prompt').focus();
  }
});
$('prompt').addEventListener('input', () => {
  fitPrompt();
  saveDraft();
  updateComposer();
});
document.addEventListener('keydown', (ev) => {
  if ($('modal').open || ev.isComposing) return;
  if (ev.key === 'Escape' && !$('history').hidden) {
    toggleHistory(false);
    return;
  }
  if (ev.altKey && ev.key === 'Enter') {
    ev.preventDefault();
    toggleSize();
    return;
  }
  if (ev.target === $('prompt') && ev.key === 'Enter' && !ev.shiftKey && !ev.isComposing) {
    ev.preventDefault();
    $('ask').requestSubmit();
  }
  if (ev.metaKey || ev.ctrlKey) {
    if (ev.key.toLowerCase() === 'j') {
      ev.preventDefault();
      go(view === 'activity' ? 'chat' : 'activity').catch(fail);
    }
    if (ev.shiftKey && ev.key.toLowerCase() === 'o') {
      ev.preventDefault();
      action('new').catch(fail);
    }
  }
});
async function tick() {
  try {
    await refresh();
  } catch (err) {
    if (!state) $('pane').textContent = 'Waiting for the local workspace…';
    $('network').hidden = false;
    $('send').disabled = true;
    $('runtime').textContent = 'Reconnecting…';
    $('lamp').classList.add('muted');
  }
  clearTimeout(timer);
  timer = setTimeout(tick, state?.jobs.some(active) ? 350 : 5000);
}
document.addEventListener('DOMContentLoaded', () => {
  initWorkspace();
  tick();
});
