'use strict';
const $ = (id) => document.getElementById(id);
const icons = {
  sidebar: 'M4 4h16q1 0 1 1v14q0 1-1 1H4q-1 0-1-1V5q0-1 1-1ZM9 4v16',
  workflow: 'M9 5a3 3 0 1 1-6 0 3 3 0 1 1 6 0M21 19a3 3 0 1 1-6 0 3 3 0 1 1 6 0M9 5h9a3.5 3.5 0 0 1 0 7H6a3.5 3.5 0 0 0 0 7h9',
  play: 'M6 4v16l14-8Z',
  globe: 'M22 12a10 10 0 1 1-20 0 10 10 0 1 1 20 0M2 12h20M12 2c-6 5-6 15 0 20 6-5 6-15 0-20Z',
  magic: 'm4 19 11-11 3 3L7 22zM12 11l3 3M6 2v6M3 5h6M19 2v4M17 4h4M19 15v6M16 18h6',
  list: 'M9 6h12M9 12h12M9 18h12M3 5l1 1 2-2M3 11l1 1 2-2M3 17l1 1 2-2',
  code: 'm7 7-5 5 5 5m10-10 5 5-5 5M14 4l-4 16',
  save: 'M6 3h12v18l-6-4-6 4z',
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
  gauge: 'M4 19a10 10 0 1 1 16 0H4zm8-5 5-6M6 12h1m5-6v1m5 5h1M11 15a1 1 0 1 0 2 0 1 1 0 1 0-2 0',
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
function statusText(job) {
  if (job.status === 'running' && job.answer) {
    if (job.cli_stage === 'writing') return 'Writing';
    if (job.cli_stage === 'finishing') return 'Finishing';
  }
  return {approval: 'Review', done: 'Complete'}[job.status] || job.status;
}
const status = (j) => `<span class="tag ${e(j.status)}">${e(statusText(j))}</span>`;
const names = {
  chat: 'Chat',
  library: 'Models & skills',
  activity: 'Activity',
  workflows: 'Workflows',
  data: 'Data map',
  settings: 'Settings',
  host: 'Environment',
};

let state,
  view = 'chat',
  chat = '',
  attached = [],
  draftImage = null,
  model = 'auto',
  turns = [],
  timer,
  watch = '',
  pageKey = '',
  locked = false,
  // Chat ID whose transcript is confirmed on screen. null while a switch is loading.
  shown = null,
  // One-use consent for the cloud preview open in the dialog: {id, digest, model}.
  consent = null,
  reviewTicket = 0,
  // Prefs revision the visible settings controls were drawn from.
  settingsRevision,
  lastCloud;
// Unconfirmed submissions by chat ('' for a new chat). Each keeps its request_id
// until the server confirms a job, so a retry never schedules duplicate work.
const ops = new Map();
const transcriptReady = () => shown === chat;
// ID of the latest turn on screen, or '' when there is no valid one.
const lastTurnId = () => {
  const id = turns[turns.length - 1]?.id;
  return typeof id === 'string' && /^[0-9a-f]{32}$/.test(id) ? id : '';
};
const hostName = () => (state.host.os === 'Darwin' ? 'This Mac' : state.host.os + ' · ' + state.host.arch);
const cliProviders = ['claude-cli', 'codex-cli'];
const apiProviders = ['openai', 'anthropic'];
const cloudProvider = (id) => cliProviders.includes(id) || apiProviders.includes(id);
const cloudAvailable = (id) => state?.prefs?.cloud === 'ask' && state.inventory?.cloud?.includes(id);
// Respect Local only even on recovered drafts. In Ask mode leave a missing CLI
// selected but unavailable so Auto cannot substitute a separately billed API.
const permittedSelection = (id, access = state?.prefs?.cloud) =>
  cloudProvider(id) && access !== 'ask' ? 'auto' : id;
const display = (m) =>
  ({ openai: 'OpenAI API', anthropic: 'Claude API', 'claude-cli': 'Claude Code CLI',
     'codex-cli': 'Codex CLI', auto: 'Auto', search: 'File search', offline: 'Offline' })[m] ||
  m;
// `uncertain` marks failures where the server may still have acted on the request.
const failure = (message, uncertain, status) => Object.assign(new Error(message), { uncertain, status });
async function api(path, body) {
  let response, result;
  try {
    response = await fetch('/api/' + path, {
      headers: { 'X-AIOS': 'workspace', 'Content-Type': 'application/json' },
      method: body ? 'POST' : 'GET',
      body: body ? JSON.stringify(body) : undefined,
    });
  } catch {
    throw failure('Could not reach the workspace.', true);
  }
  try {
    result = await response.json();
  } catch {
    throw failure('The workspace response was incomplete.', response.ok || !(response.status < 500), response.status);
  }
  if (!response.ok) {
    const err = failure(result?.error || 'Request failed.', !(response.status < 500), response.status);
    // The chat gained a turn this screen has not shown (submit with expected_last_turn).
    err.stale = response.status === 400 && (result?.stale === true || result?.code === 'stale_turn');
    throw err;
  }
  return result;
}
function operationId() {
  const bytes = new Uint8Array(16);
  crypto.getRandomValues(bytes);
  return Array.from(bytes, (b) => b.toString(16).padStart(2, '0')).join('');
}
let notice;
function toast(text) {
  $('message').textContent = text;
  $('message').hidden = false;
  clearTimeout(notice);
  notice = setTimeout(() => ($('message').hidden = true), 4700);
}
let dialogVersion = 0;
function modal(title, html) {
  dialogVersion++;
  watch = '';
  consent = null;
  reviewTicket = 0;
  $('inside').innerHTML =
    `<div class="line"><h2 id="dialog-title" class="wrap">${e(title)}</h2><span class="spacer"></span>${btn('close', '', icon('x'), 'icon', 'Close')}</div>` +
    html;
  if (!$('modal').open) $('modal').showModal();
}
function clearReviewImage() {
  const image = $('review-image');
  if (image) {
    image.width = image.height = 0;
    image.remove?.();
  }
}
function close() {
  clearReviewImage();
  watch = '';
  consent = null;
  reviewTicket = 0;
  $('modal').close();
}
$('modal').addEventListener('close', () => {
  if ($('modal').open) return;
  clearReviewImage();
  watch = '';
  consent = null;
  reviewTicket = 0;
});
$('modal').addEventListener('click', (ev) => {
  if (ev.target === $('modal')) close();
});
const intro = (title, sub, button = '') =>
  `<div class="intro"><div><h1>${title}</h1><p>${sub}</p></div><span class="spacer"></span>${button}</div>`;
const section = (title) => `<div class="section"><h2>${title}</h2></div>`;
const empty = (i, title, sub, button = '') =>
  `<div class="empty">${icon(i)}<h3>${title}</h3><p>${sub}</p>${button}</div>`;

// One 8×8 atlas stores the rendered mesh. Only the tiny button repaints.
const still = matchMedia('(prefers-reduced-motion: reduce)');
const noRoom = matchMedia('(max-height: 420px)');
const motionKey = 'aios-ring-motion';
let ringTimer, ringFrame = 0, ringChoice;
try { ringChoice = localStorage.getItem(motionKey); } catch {}
function ringEnabled() {
  if (ringChoice === 'play' || ringChoice === 'pause') return ringChoice === 'play';
  // The managed Xfce guest disables GTK transitions globally for low redraw
  // cost. Outside that environment, follow the user's OS motion preference.
  return state?.host?.guest || !still.matches;
}
function animateRing() {
  clearTimeout(ringTimer);
  const ring = $('torus');
  if (!ring) return;
  const play = ringEnabled();
  const label = play ? 'Pause ring animation' : 'Play ring animation';
  ring.title = label;
  ring.setAttribute('aria-label', label);
  ring.onclick = () => {
    ringChoice = ringEnabled() ? 'pause' : 'play';
    try { localStorage.setItem(motionKey, ringChoice); } catch {}
    animateRing();
  };
  function paint() {
    ring.style.backgroundPosition =
      (ringFrame % 8) * 100 / 7 + '% ' + Math.floor(ringFrame / 8) * 100 / 7 + '%';
    if (!play || document.hidden || noRoom.matches || state?.compute?.paused ||
        $('modal').open || !$('history').hidden) return;
    const busy = state?.workflows?.runs?.some((j) => ['queued', 'running'].includes(j.status)) || state?.jobs.some(active) || state?.compute?.hardware?.thermal === 'fair' ||
      $('prompt').value;
    ringTimer = setTimeout(() => {
      ringFrame = (ringFrame + 1) % 64;
      paint();
    }, busy ? 167 : 56);
  }
  paint();
}
document.addEventListener('visibilitychange', animateRing);
$('modal').addEventListener('close', animateRing);
still.addEventListener('change', animateRing);
noRoom.addEventListener('change', animateRing);
const art = '<button type="button" id="torus" class="torus" aria-label="Ring animation"></button>';
function startScreen() {
  const ready = state.inventory.models.length || (state.prefs.cloud === 'ask' && state.inventory.cloud.length);
  const hint = ready ? '' : '<p>Set up a model for chat, or search a file right away.</p>';
  return `<div class="hero">${art}<h1>How can I help?</h1>${hint}</div>`;
}
function sidebarLabels(show) {
  $('layout').classList.toggle('icons-only', !show);
  const toggle = $('side-toggle');
  toggle.setAttribute('aria-expanded', String(show));
  toggle.title = show ? 'Collapse sidebar' : 'Expand sidebar';
  toggle.setAttribute('aria-label', toggle.title);
}
let showLabels = true;
try { showLabels = localStorage.getItem('aios-sidebar') !== 'icons'; } catch {}
sidebarLabels(showLabels);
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
const nearLatest = pane => pane.scrollHeight - pane.clientHeight - pane.scrollTop < 65;
function showJumpToLatest() {
  $('jump-latest').hidden = view !== 'chat' || !chat || nearLatest($('pane'));
}
$('pane').addEventListener('scroll', showJumpToLatest, {passive: true});
if (typeof ResizeObserver !== 'undefined') new ResizeObserver(showJumpToLatest).observe($('pane'));
$('jump-latest').addEventListener('click', () => {
  if (view !== 'chat' || !chat) return;
  $('pane').scrollTop = $('pane').scrollHeight;
  showJumpToLatest();
  $('prompt').focus({preventScroll: true});
});
function toggleSize() {
  const el = $('pane'), bottom = nearLatest(el);
  sizeWindow(!expanded);
  try {
    localStorage.setItem('aios-window', expanded ? 'expanded' : 'compact');
  } catch {}
  if (bottom && chat && view === 'chat') el.scrollTop = el.scrollHeight;
}
function toggleHistory(visible) {
  historyButton.setAttribute('aria-expanded', String(visible));
  $('history').hidden = $('scrim').hidden = !visible;
  animateRing();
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
  const count = state.inventory.models.length;
  const device = $('device-info');
  const setup = !count && view !== 'library';
  device.dataset.id = setup ? 'library' : 'host';
  device.title = setup ? 'Set up a local model' : 'Environment details';
  device.setAttribute('aria-label', device.title);
  device.classList.toggle('setup', setup);
  $('host').textContent = hostName();
  $('runtime').textContent = setup ? 'Set up local AI' : online
    ? count + ' local model' + (count === 1 ? '' : 's')
    : 'Ollama offline';
  $('lamp').classList.toggle('muted', !online);
  $('activity').classList.toggle('busy', !!jobs.length);
  $('activity').dataset.tip = jobs.length ? 'Activity · ' + jobs.length + ' active' : 'Activity';
  const heading = view === 'chat'
    ? state.chats?.find((c) => c.id === chat)?.title || turns[0]?.question || (chat && !transcriptReady() ? 'Opening chat…' : 'New chat')
    : names[view];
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
    if (!$('history').hidden) drawHistory();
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
  const item = harnesses().find((h) => h.id === harness) ||
    (harness.startsWith('skill-') ? {id: harness, name: 'Missing skill', min_files: 0, removed: true} : defaultHarness);
  return model === 'search' ? defaultHarness : item;
}
const required = (h) => Math.max(0, h.min_files - attached.length);
function harnessHint(h) {
  if (h.removed) return 'This skill was removed. Choose another skill or Direct.';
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
        { direct: 'chat', brief: 'file', research: 'search', compare: 'compare', editor: 'edit' }[h.id] || 'harness';
      return `<button type="button" class="harness-card" data-act="use-harness" data-id="${e(h.id)}" aria-pressed="${selected}" ${incompatible ? 'disabled' : ''}>
    <span class="harness-icon">${icon(type)}</span>
    <span class="harness-body">
      <span class="line"><strong>${e(h.name)}</strong><small class="${required(h) || incompatible ? 'missing' : 'ready'}">${title}</small><span class="spacer"></span><span class="check">${selected ? icon('check') : ''}</span></span>
      <span class="harness-desc">${e(h.description)}${h.imported ? ' · ' + e(h.id.slice(6,16)) : ''}</span>
      ${skillNodes(h.skills)}
    </span>
  </button>`;
    })
    .join('')}</div>`;
}
function showHarnesses() {
  const explanation =
    model === 'search'
      ? 'File search works with Direct only. Pick a chat model to use skills.'
      : 'Choose Direct for regular chat, or pick a skill for this conversation.';
  modal('Skills & modes', (typeof skillEntry === 'function' ? skillEntry() : '') + `<small>${e(explanation)}</small>${harnessCards()}`);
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
  $('harness-name').textContent = item.id === 'direct' ? 'Skills' : item.name;
  $('harness').title = 'Skills & modes · ' + item.name;
  $('harness').setAttribute('aria-label', 'Choose a skill · ' + item.name);
  if ($('harness-note').dataset.hint === hint) return !!hint;
  $('harness-note').dataset.hint = hint;
  $('harness-note').textContent = hint;
  $('harness-note').hidden = !hint;
  $('send').title = hint || 'Send message';
  if (item.removed) $('harness-note').insertAdjacentHTML('beforeend',btn('harnesses','','Choose','note-action'));
  if (hint && !item.removed) $('harness-note').insertAdjacentHTML('beforeend',btn('attach','',icon('plus')+'Attach files','note-action'));
  return !!hint;
}
// Last known name for each attachment, so a source deleted elsewhere stays recognizable.
const attachedNames = new Map();
function compose() {
  // Keep IDs whose source was deleted elsewhere. Only Remove detaches them.

  $('prompt').placeholder = promptHint();
  $('permission').innerHTML =
    state.prefs.cloud === 'off' ? icon('lock') + 'Local only' : icon('cloud') + 'Ask before cloud';
  $('permission').title = state.prefs.cloud === 'off' ? 'Local only' : 'Ask before cloud';
  $('permission').setAttribute('aria-label', $('permission').title);
  // Selection order, matching Compare and the submitted file list.
  $('attached').innerHTML = attached
    .map((id) => {
      const f = state.files.find((file) => file.id === id);
      if (f) {
        attachedNames.set(id, f.name);
        return btn('detach', id, icon('file') + '<span class="cut">' + e(f.name) + '</span>' + icon('x'),
          'chip', 'Remove ' + f.name);
      }
      const name = attachedNames.get(id) || 'Deleted file';
      return btn('detach', id, icon('file') + '<span class="cut">' + e(name) + '</span> · Unavailable' + icon('x'),
        'chip missing', 'Remove unavailable file ' + name);
    })
    .join('') + (draftImage ? btn('detach-image', '', icon('file') +
      '<span class="cut">' + e(draftImage.name) + '</span>' + (draftImage.missing ? ' · Missing' : ' · Image') +
      icon('x'), draftImage.missing ? 'chip missing' : 'chip', 'Remove image') : '');
  updateComposer();
}
const monitorButton = () => btn('monitor', '', icon('gauge') + 'Device Monitor', 'border');
function modelDownloads() {
  const cards = state.suggestions || [];
  const item = (m) =>
    `<article class="card model-download"><h3>${e(m.name)}</h3>
      <small>${fmt(m.size)} download · ${m.moe ? 'MoE' : 'Dense'}</small>
      <p>${e(m.note)}</p>
      <div class="model-fit"><strong>~${(m.estimated / 2 ** 30).toFixed(1)} GiB RAM</strong>
      <small>${e(m.blocked || 'Within the current estimate')}</small></div>
      ${btn('pull', m.name, icon('download') + 'Download', 'border')}</article>`;
  const ready = cards.filter(m => !m.blocked);
  const others = cards.filter(m => m.blocked);
  const grid = (items) => '<div class="grid">' + items.map(item).join('') + '</div>';
  return (ready.length ? section('Likely to fit') + grid(ready) : '') +
    (others.length ? `<details class="other-models"><summary>Check memory before downloading (${others.length})</summary>
      <p>These models may exceed the inference host’s available RAM. Even a sparse model needs room for its full weights. You can download one for later.</p>
      ${grid(others)}</details>` : '');
}
// Keep the custom model field through refreshes, even when an active download
// temporarily replaces the form. New progress and Stop must still render.
let customModelDraft = '';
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
  return (
    intro(
      'Model library',
      'Choose an installed model or download one through Ollama.',
      btn('refresh', '', icon('refresh') + 'Refresh', 'border'),
    ) +
    ((typeof localSetup === 'function' && localSetup(pending)) || (offline
      ? `<div class="notice">Ollama is offline. ${state.host.os === 'Darwin' ? 'Open Ollama in Applications or use Set up Ollama in the Mac app.' : 'Start Ollama on this host at 127.0.0.1:11434.'} File search works offline.</div>`
      : '')) +
    section('On this device') +
    `<div class="panel">${installed}<div class="row">${icon('search')}<div><strong>File search</strong><small>Built-in tool · Find passages in up to four text files without a language model.</small></div>${btn('use', 'search', 'Use in chat', 'border')}</div></div>` +
    (state.inventory.other?.length ? section('Unavailable for chat') +
      state.inventory.other.map(m => '<p class="dim">' + e(m.name) +
        ' · ' + e(m.capabilities?.join(', ') || 'Missing chat support') + '</p>').join('') : '') +
    (pending ? section('Downloading') + jobRow(pending) : '') +
    (!offline && !pending
      ? modelDownloads() +
        section('Ollama library') +
        `<form class="line" id="custom"><input type="text" placeholder="Model name, e.g. qwen3:0.6b" required maxlength="100" aria-label="Ollama model name"><button class="primary">Download</button></form><p class="dim">Downloads contact the model registry. ${fmt(state.host.free)} free on the workspace disk.</p>`
      : '') +
    section('Skills & modes') +
    (typeof skillEntry === 'function' ? skillEntry() : '') +
    '<small>Select a workflow to use it in chat.</small>' +
    harnessCards()
  );
}
function providerRow(id) {
  const cli = cliProviders.includes(id);
  const found = state.inventory.cloud.includes(id);
  const status = cli ? (found ? 'Detected' : 'Not found') : (found ? 'Key configured' : 'No key');
  const hint = cli ? (id === 'claude-cli' ? 'claude auth login' : 'codex login') : id.toUpperCase() + '_API_KEY';
  const name = state.cloud_models[id];
  const check = cli && found && state.prefs.cloud === 'ask'
    ? btn('cli-status', id, 'Check sign-in', 'border', 'Check ' + display(id) + ' sign-in') : '';
  return `<div class="row">${icon(cli ? 'code' : 'cloud')}<div class="wrap"><strong>${display(id)}</strong>
    <small>${name ? e(name) + ' · ' : ''}<code>${hint}</code></small></div><span class="tag">${status}</span>${check}</div>`;
}
function settings() {
  const { cloud, stream } = state.prefs;
  return (
    intro('Settings', 'Saved on this device. The next request uses your updated settings.') +
    section('Chat') +
    `<div class="panel"><label class="row"><div><strong>Stream responses</strong><small>Show available text as it arrives. Codex CLI returns complete messages.</small></div><input type="checkbox" id="stream" ${stream ? 'checked' : ''}></label>
 <label class="row"><div><strong>Cloud access</strong><small>Review and approve each outgoing message before sending.</small></div><select id="cloud"><option value="off">Local only</option><option value="ask" ${cloud === 'ask' ? 'selected' : ''}>Ask before cloud</option></select></label></div>` +
    section('Cloud via CLI') +
    '<p>Sign in to a CLI on the computer running AI OS. Choose Ask before cloud, then select the CLI in chat. Usage may count toward your account limits.</p>' +
    `<div class="panel">${cliProviders.map(providerRow).join('')}</div>` +
    '<p class="dim wrap">AI OS detects installed commands automatically. Check sign-in runs the account status command without sending a chat or image. To specify a path, set <code>AIOS_CLAUDE_CLI</code> or <code>AIOS_CODEX_CLI</code> and restart AI OS.</p>' +
    section('Cloud via API') +
    `<div class="panel">${apiProviders.map(providerRow).join('')}</div>` +
    '<p class="dim">API calls use separate billing. Set keys on the computer running AI OS before launch.</p>' +
    localPerformance() +
    section('Local routing') +
    `<div class="notice">Auto checks available memory and thermal pressure before starting local inference. You can also select a model directly. In Ask mode it may suggest a configured cloud provider when no local model is available or the input exceeds 8,000 characters. Only the current question and current attachments are included in a cloud preview.</div>`
  );
}
function environment() {
  const h = state.host;
  return (
    intro('Environment', 'The runtime serving this window.', monitorButton()) +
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
  const el = $('pane'), bottom = nearLatest(el);
  const home = view === 'chat' && !chat;
  document.querySelector('main').classList.toggle('home', home);
  $('composer').hidden = view !== 'chat';
  sidebar();
  if (typeof workflowSync === 'function') workflowSync();
  if (view === 'workflows' && $('wf-editor') && !force) return;
  const key = JSON.stringify([
    view,
    chat,
    shown,
    view === 'chat' ? [turns, state.inventory.models.length] : state.jobs.map((j) => [j.updated, j.progress]),
    state.prefs,
    view === 'settings' ? [state.compute, state.cloud_models] : view === 'library' ? [state.compute?.fits, state.suggestions] : undefined,
    state.inventory,
    state.files.map((f) => f.id),
    state.harnesses?.map((h) => h.id),
    state.events.length,
  ]);
  if (pageKey !== key || force) {
    if (view === 'settings' && !force &&
        $('pane').contains(document.activeElement) && document.activeElement.tagName === 'SELECT') return;
    const openModels = document.querySelector('.other-models')?.open;
    const openHelp = document.querySelector('.resource-help')?.open;
    const custom = $('custom')?.querySelector('input');
    if (custom) customModelDraft = custom.value;
    const selection = custom && custom === document.activeElement
      ? [custom.selectionStart, custom.selectionEnd, custom.selectionDirection] : null;
    pageKey = key;
    el.innerHTML =
      view === 'chat'
        ? home
          ? startScreen()
          : transcript()
        : view === 'workflows' ? workflowScreen()
        : `<div class="page">${{ library, activity, data: mapView, settings, host: environment }[view]()}</div>`;
    if (view === 'library') {
      const input = $('custom')?.querySelector('input');
      if (input) {
        input.value = customModelDraft;
        if (selection) {
          input.focus({preventScroll:true});
          input.setSelectionRange(...selection);
        }
      }
    }
    if (view === 'settings') settingsRevision = state.prefs_revision;
    if (openModels && view === 'library' && document.querySelector('.other-models')) document.querySelector('.other-models').open = true;
    if (openHelp && view === 'settings') document.querySelector('.resource-help').open = true;
    if (force) el.scrollTop = 0;
    if (view === 'chat' && !home && (bottom || force)) el.scrollTop = el.scrollHeight;
  }
  animateRing();
  if (view === 'chat') compose();
  showJumpToLatest();
  if (watch && $('modal').open) trace(watch);
}
let sequence = 0, importing = false, revision = '', lastSnapshot = 0;
function waitLabel(turn) {
  if (turn.status === 'stopping') return 'Stopping…';
  if (!turn.cli_stage) return 'Working…';
  const provider = turn.model === 'codex-cli' ? 'Codex' : 'Claude';
  const stage = {checking: 'Checking sign-in', connecting: 'Connecting to ' + provider,
    waiting: 'Waiting for ' + provider, writing: provider + ' is writing', finishing: 'Finishing reply'};
  return (stage[turn.cli_stage] || 'Working') + ' · ' + (Number(turn.cli_seconds) || 0) + 's';
}
function liveChanges(updates, paint) {
  for (const [id, update] of Object.entries(updates)) {
    if ('progress' in update) {
      const job = state.jobs.find((item) => item.id === id);
      if (!job || JSON.stringify(job.progress) === JSON.stringify(update.progress)) continue;
      job.progress = update.progress;
      if (paint && (view === 'activity' || view === 'library')) render();
      else if (paint && watch === id) trace(id);
      continue;
    }
    const turn = turns.find((item) => item.id === id);
    if (!turn) continue;
    if (update.cli_stage && !update.answer && !turn.answer) {
      if (turn.cli_stage === update.cli_stage && turn.cli_seconds === update.cli_seconds) continue;
      turn.cli_stage = update.cli_stage;
      turn.cli_seconds = update.cli_seconds;
      if (paint && view === 'chat') {
        const label = $('waiting-' + id);
        if (label) label.textContent = waitLabel(turn);
      }
      continue;
    }
    if (!update.answer) continue;
    // The last event can confirm the same text that was already on screen.
    // Keep the provisional status visible until the process exits successfully.
    if (update.cli_stage && (turn.cli_stage !== update.cli_stage || !turn.answer)) {
      turn.cli_stage = update.cli_stage;
      if (paint && view === 'chat') {
        const badge = $('turn-' + id)?.querySelector('.tag.running');
        if (badge) badge.textContent = statusText({...turn, answer: update.answer});
      }
    }
    if (turn.answer === update.answer) continue;
    turn.answer = update.answer;
    if (!paint || view !== 'chat') continue;
    const output = $('response-' + id);
    if (!output) {
      render();
      continue;
    }
    const pane = $('pane');
    const follow = nearLatest(pane);
    output.className = 'answer';
    output.textContent = update.answer;
    if (follow) pane.scrollTop = pane.scrollHeight;
  }
}
// WebKit may mark a covered window hidden. Keep a pending CLI answer
// up to date in that window, then resume normal suspension immediately.
function watchingCLI() {
  return view === 'chat' && turns.some(t => cliProviders.includes(t.model) && t.status === 'running');
}
async function refresh(force = false, polling = false) {
  clearTimeout(timer);
  const seq = ++sequence, c = chat;
  try {
    // A full snapshot still checks thermal limits and installation changes every
    // five seconds. Between those checks only streamed text and progress move.
    const brief = polling && $('network').hidden && performance.now() - lastSnapshot < 5000;
    const next = await api('sync', { chat: c, since: force ? '' : revision, brief });
    if (seq !== sequence || c !== chat) return;
    if (next.updates) liveChanges(next.updates, !next.state);
    if (!next.state) return;
    lastSnapshot = performance.now();
    revision = next.revision;
    state = next.state;
    const warning = $('storage-warning');
    if (warning) {
      warning.textContent = state.storage_warning || '';
      warning.hidden = !warning.textContent;
    }
    if (next.turns) {
      turns = next.turns;
      shown = c;
    }
    $('network').hidden = true;
    noticeCloud(state.prefs?.cloud, true);
    if (consent && pendingReview(consent.id)?.model !== consent.model) staleReview();
    if (chat && state.chats && !state.chats.some((item) => item.id === chat) && !turns.length) {
      // Deleted elsewhere. Keep any unsent text recoverable, never the old history.
      rescueDraft(chat);
      ops.delete(chat);
      chat = '';
      shown = '';
      restoreDraft('');
      writeLocation(true);
    }
    // Drafts for other chats deleted elsewhere stay recoverable too.
    if (state.chats) sweepDeleted(state.chats);
    model = permittedSelection(model);
    render(force);
  } catch (err) {
    if (seq === sequence) throw err;
  } finally {
    if (seq === sequence && document.hidden && watchingCLI() && $('network').hidden) {
      timer = setTimeout(tick, 1000);
    } else if (seq === sequence && !document.hidden) {
      const busy = state?.workflows?.runs?.some((j) => ['queued', 'running'].includes(j.status)) || state?.jobs.some((j) => active(j) && j.status !== 'approval');
      timer = setTimeout(tick, watchingCLI() ? 140 : busy ? 350 : 5000);
    }
  }
}
function noticeCloud(cloud, remote) {
  if (cloud !== 'off' && cloud !== 'ask') return;
  const changed = lastCloud !== undefined && lastCloud !== cloud;
  lastCloud = cloud;
  if (changed)
    toast((cloud === 'off' ? 'Cloud access changed to Local only.' :
      'Cloud access changed to Ask before cloud. Each request still needs your approval.') +
      (remote ? ' Changed in another window.' : ''));
}
// Active reviews come from their own list, so a pending request stays reviewable
// even after newer jobs push it out of the bounded activity feed.
const pendingReview = (id) => state?.reviews?.find((r) => r.id === id && cloudAvailable(r.model));
function reviewDialog(id, pending, body, ready) {
  const reason = (state.jobs.find((t) => t.id === id) || turns.find((t) => t.id === id))?.reason;
  // Send stays disabled unless the exact message for this request is on screen.
  modal('Send this to ' + display(pending.model) + '?',
    (reason ? `<p>${e(reason)}</p>` : '') + body +
    `<div class="buttons"><button type="button" data-act="approve" data-id="${e(id)}" class="primary" ${ready ? '' : 'disabled'}>Send once</button>` +
    btn('stop', id, 'Decline', 'border') + '</div>');
}
// The server keeps a request pending while its provider is undetected here (for
// example a CLI that was removed or moved). Say so instead of "no longer
// pending", never offer Send, and keep Decline so the chat is not left blocked.
function unavailableReview(id) {
  const waiting = state?.reviews?.find((r) => r.id === id);
  if (!waiting) return false;
  const why = state.prefs?.cloud !== 'ask'
    ? 'Cloud access is set to Local only.'
    : cliProviders.includes(waiting.model)
      ? display(waiting.model) + ' was not found on the computer running AI OS.'
      : display(waiting.model) + ' has no key configured.';
  reviewDialog(id, waiting, `<div class="notice" id="review-unavailable">${e(why)} Nothing was sent. ` +
    'Decline this request, or check Settings and open Review again.</div>', false);
  return true;
}
async function review(id) {
  const pending = pendingReview(id);
  if (!pending) {
    if (!unavailableReview(id)) toast('Request no longer pending.');
    return;
  }
  reviewDialog(id, pending, '<p class="dim" id="review-status">Loading the exact outgoing message…</p>', false);
  const ticket = reviewTicket = Math.random() + 1;
  let preview, problem = '';
  try {
    preview = await api('review', cliProviders.includes(pending.model) ? { id, images: true } : { id });
  } catch (err) {
    problem = err.message || 'Could not load this request.';
  }
  // Ignore a preview that arrives after the dialog closed or another review opened.
  if (ticket !== reviewTicket || !$('modal').open) return;
  const current = pendingReview(id);
  if (!problem && (!current || !preview || preview.id !== id || preview.model !== current.model ||
      typeof preview.message !== 'string' || typeof preview.digest !== 'string' ||
      !/^[0-9a-f]{64}$/.test(preview.digest)))
    problem = 'This request changed or is no longer pending.';
  if (problem) {
    reviewDialog(id, current || pending, `<div class="notice">${e(problem)} Check Activity for the request status.</div>`, false);
    return;
  }
  const terms = cliProviders.includes(current.model)
    ? 'Uses the CLI sign-in on the computer running AI OS. This may count toward account limits. Only this request is shared.'
    : 'Uses separate API billing.';
  const hasImage = 'image' in preview || 'mime' in preview;
  const quick = current.model === 'codex-cli' && !hasImage && /^[0-9a-f]{64}$/.test(preview.quick_digest || '');
  const speed = quick ? '<label class="row quick-reply"><input type="checkbox" id="quick-reply" checked>' +
    '<span><strong>Quick reply</strong><small>Use shorter chat instructions and low reasoning effort. Turn off for harder questions.</small></span></label>' : '';
  reviewDialog(id, current,
    `<p class="wrap">${e(preview.provider_model)} · ${terms} Previous messages are excluded.</p>` +
    `<div class="label">Full outgoing message</div><pre id="review-message">${e(preview.message)}</pre>` +
    speed + (hasImage ? '<p>Original image, including embedded metadata. AI OS does not save it in chat.</p>' +
      '<canvas id="review-image" role="img" aria-label="Outgoing image" style="max-width:100%;height:auto"></canvas>' : ''), !hasImage);
  reviewTicket = ticket;
  if (hasImage) {
    // Decode the server copy, even on a different client. Keep Send disabled until drawn.
    const canvas = $('review-image');
    const currentReview = () => ticket === reviewTicket && $('modal').open && canvas?.isConnected &&
      pendingReview(id)?.model === preview.model;
    try {
      if (!cliProviders.includes(current.model) || !['image/png', 'image/jpeg'].includes(preview.mime) ||
          typeof preview.image !== 'string') throw Error();
      const bytes = Uint8Array.from(atob(preview.image), c => c.charCodeAt(0));
      const bitmap = await createImageBitmap(new Blob([bytes], {type: preview.mime}));
      try {
        if (!currentReview()) return;
        canvas.width = bitmap.width;
        canvas.height = bitmap.height;
        canvas.getContext('2d').drawImage(bitmap, 0, 0);
      } finally {
        bitmap.close();
      }
      $('inside').querySelector('[data-act="approve"]').disabled = false;
    } catch {
      if (currentReview()) reviewDialog(id, current, '<p>Could not display the image. Nothing was sent.</p>', false);
      return;
    }
  }
  // modal() clears consent; bind the one-use approval to this exact preview.
  consent = { id, digest: preview.digest, model: preview.model, ...(quick ? {quick: preview.quick_digest} : {}) };
}
function staleReview() {
  consent = null;
  const send = $('inside')?.querySelector('[data-act="approve"]');
  if (send) send.disabled = true;
  const message = $('review-message');
  if (message) message.insertAdjacentHTML('beforebegin', '<div class="notice">This preview is no longer current. Check Activity for the request status.</div>');
}
async function approve(id) {
  const granted = consent;
  consent = null; // One use, whatever the outcome.
  if (!granted || granted.id !== id || !$('modal').open || pendingReview(id)?.model !== granted.model) {
    close();
    toast('Open Review again. The preview is missing or out of date.');
    return false;
  }
  const digest = granted.quick && $('quick-reply')?.checked ? granted.quick : granted.digest;
  const send = $('inside').querySelector('[data-act="approve"]');
  if (send) {
    send.disabled = true;
    send.textContent = 'Sending…';
  }
  const quick = $('quick-reply');
  if (quick) quick.disabled = true;
  try {
    await api('approve', { id, digest });
  } catch (error) {
    // The request may already be running. Resync without repeating approval.
    if (error.uncertain) await refresh(true).catch(() => {});
    throw error;
  }
  return true;
}
// Uploads whose outcome is unknown, keyed by a fingerprint of the exact
// endpoint and payload. Sending the same payload again reuses its request_id,
// so the server replays the first result instead of saving another copy. An
// edited payload gets a new ID. A confirmed or rejected upload forgets its ID,
// so a deliberate later save is a new copy. Only short fingerprints are held,
// never file contents, and nothing is written to browser storage.
const uploadOps = new Map();
const uploadOpLimit = 16;
function uploadPrint(path, body) {
  const text = path + '\n' + JSON.stringify(body);
  let a = 0x811c9dc5, b = 0x9747b28c ^ text.length;
  for (let i = 0; i < text.length; i++) {
    const c = text.charCodeAt(i);
    a = Math.imul(a ^ c, 0x01000193);
    b = Math.imul(b ^ c, 0x5bd1e995);
    b ^= b >>> 15;
  }
  return text.length + ':' + (a >>> 0).toString(16) + ':' + (b >>> 0).toString(16);
}
async function sendUpload(path, body) {
  const print = uploadPrint(path, body);
  // A missing receipt after a long disconnect must not silently create
  // another copy or run an import workflow again.
  const replay_only = uploadOps.has(print);
  const request_id = uploadOps.get(print) || operationId();
  uploadOps.delete(print);
  uploadOps.set(print, request_id);
  while (uploadOps.size > uploadOpLimit) uploadOps.delete(uploadOps.keys().next().value);
  let result;
  try {
    result = await api(path, { ...body, request_id, replay_only });
    const ids = path === 'upload' ? [result?.id] : result?.ids;
    const count = path === 'upload' ? 1 : body.items.length;
    if (!Array.isArray(ids) || ids.length !== count || new Set(ids).size !== count ||
        !ids.every(id => typeof id === 'string' && /^[0-9a-f]{32}$/.test(id))) {
      throw failure('No confirmation received.', true);
    }
  } catch (err) {
    if (!err.uncertain && uploadOps.get(print) === request_id) uploadOps.delete(print);
    throw err;
  }
  if (uploadOps.get(print) === request_id) uploadOps.delete(print);
  return result;
}
async function readTextFiles(list) {
  const items = [];
  for (const file of list) {
    if (file.size > 250000) throw Error('Choose text files up to 250 KB each.');
    let content;
    try {
      content = new TextDecoder('utf-8', { fatal: true }).decode(await file.arrayBuffer());
    } catch {
      throw Error(file.name + ' could not be read as UTF-8 text.');
    }
    if (!content.trim() || content.includes('\0')) throw Error('Pick a non-empty text file.');
    items.push({ name: file.name, content });
  }
  return items;
}
async function upload(list, use) {
  if (!list.length || importing) return;
  if (list.length + (use ? attached.length : 0) > 4) throw Error('Attach up to four files.');
  // A new draft can replace another in the same blank chat. Keep a
  // reference to the original list so a late upload cannot cross drafts.
  const target = chat, sources = attached, ticket = navigation, version = dialogVersion;
  importing = true;
  if (view === 'chat') updateComposer();
  try {
    let result;
    try {
      // File contents live only for this request.
      result = await sendUpload('upload-many', { items: await readTextFiles(list) });
    } catch (err) {
      if (!err.uncertain) throw err;
      throw failure('No confirmation received. The files may already be imported. ' +
        'Import the same files again to finish without making duplicates.', true, err.status);
    }
    const current = () => chat === target && attached === sources && ticket === navigation;
    const fresh = result.ids.filter((id, i) => !attached.includes(id) && result.ids.indexOf(id) === i);
    if (use && current() && attached.length + fresh.length <= 4) {
      attached.push(...fresh);
      saveDraft();
    } else if (use) toast('Files imported. Attach them from the data map.');
    // The import is confirmed. A failed reload must not look like a failed import.
    try {
      await refresh();
    } catch {
      toast('Files imported. The file list will update when the workspace reconnects.');
      return;
    }
    if (use && view === 'chat' && current()) $('prompt').focus();
  } catch (err) {
    if (version !== dialogVersion) return toast(err.message || 'Could not import files.');
    throw err;
  } finally {
    importing = false;
    if (view === 'chat') updateComposer();
  }
}
function localVision(item) {
  return Array.isArray(item?.capabilities) && item.capabilities.includes('completion') &&
    item.capabilities.includes('vision');
}
function canAttachImage() {
  if (cliProviders.includes(model)) return cloudAvailable(model);
  return !['auto', 'search', 'offline'].includes(model) && !cloudProvider(model) &&
    state.inventory.models.some(item => item.name === model && localVision(item));
}
// Dropping or pasting a screenshot only stages a draft. A compatible model
// must be explicitly selected before sending, even if Auto could route chat.
async function attachImage(file, allowUnselected = false) {
  if (!file || importing || locked) return;
  if (!allowUnselected && !canAttachImage())
    throw Error('Choose a local vision model, Claude Code CLI or Codex CLI for images.');
  if (!file.size || file.size > 4 * 1024 * 1024 || !['image/png', 'image/jpeg'].includes(file.type))
    throw Error('Choose a PNG or JPEG up to 4 MiB.');
  const ticket = navigation, sources = attached, selected = model, prior = draftImage, version = dialogVersion;
  importing = true;
  updateComposer();
  try {
    const data = await new Promise((resolve, reject) => {
      const reader = new FileReader();
      reader.onload = () => resolve(reader.result.split(',')[1]);
      reader.onerror = reader.onabort = () => reject(Error('Could not read this image.'));
      reader.readAsDataURL(file);
    });
    if (ticket !== navigation || sources !== attached || prior !== draftImage || model !== selected ||
        view !== 'chat' || (!allowUnselected && !canAttachImage()))
      throw Error('Draft changed. Attach the image again.');
    draftImage = {name: file.name || 'Pasted image', data};
    saveDraft();
  } catch (err) {
    if (version !== dialogVersion) return toast(err.message || 'Could not attach the image.');
    throw err;
  } finally {
    importing = false;
    if (view === 'chat') compose();
  }
}
function imageAttachmentChoice() {
  if (!canAttachImage()) return '';
  const destination = cliProviders.includes(model)
    ? 'Review the image before sending.'
    : 'Sent to local Ollama with this message only. The image is not saved in chat.';
  return btn('pick-image', '', icon('plus') + (draftImage ? 'Replace image' : 'Attach image'), 'border') +
    '<p>Paste, drop or choose one PNG or JPEG up to 4 MiB and 4096 × 4096 pixels. ' + destination + '</p>';
}
function choose() {
  const native = typeof nativeAttachmentChoice === 'function' ? nativeAttachmentChoice() : '';
  const image = imageAttachmentChoice() || (availableImageModels().length
    ? btn('pick-image', '', icon('plus') + (draftImage ? 'Replace image' : 'Attach image'), 'border') +
      '<p>Choose a vision model or a signed-in CLI before sending. You can also paste or drop an image.</p>' : '');
  if (image || native) {
    return modal('Attach to this message', image + native +
      (attached.length < 4 ? btn('text-files', '', icon('file') + 'Attach text files', 'border') : ''));
  }
  chooseText();
}
function openFilePicker(id) {
  // The native chooser can stay open while a sync replaces the active draft.
  const picker = $(id), ticket = navigation, origin = chat, screen = view;
  const sources = attached, prior = draftImage;
  picker.matchesDraft = () => ticket === navigation && screen === view &&
    (screen !== 'chat' || (origin === chat && sources === attached && prior === draftImage));
  picker.oncancel = () => { delete picker.matchesDraft; };
  picker.click();
}
function chooseText() {
  if (attached.length >= 4) return toast('Remove a file to attach another.');
  if (!state.files.some((f) => !attached.includes(f.id))) {
    openFilePicker('picker');
    return;
  }
  modal(
    'Add a text file',
    btn('upload', '', icon('plus') + 'Import from device', 'border') +
      `<div class="panel">${state.files.filter((f) => !attached.includes(f.id)).map((f) => btn('usefile', f.id, icon('file') + '<span class="cut">' + e(f.name) + '</span><span class="spacer"></span>' + icon('plus'), 'row')).join('')}</div>`,
  );
}
// Switch to the chat view of the current conversation. Resolves false when the
// writer navigated elsewhere while it loaded, so a late file or model choice
// cannot land in another conversation's draft. Network errors still propagate.
async function openComposer() {
  const target = chat;
  const opening = go('chat');
  const ticket = navigation;
  await opening;
  return ticket === navigation && chat === target && view === 'chat' && !locked;
}
async function action(a, id) {
  if (a === 'reconnect') return tick();
  if (a === 'cli-status' && cliProviders.includes(id)) {
    modal(display(id), '<p>Checking sign-in…</p>');
    const stamp = dialogVersion;
    let message;
    try {
      const check = await api('cli-status', { provider: id });
      message = check.signed_in
        ? 'Signed in. This checks your account only. Model access and remaining usage can still vary.'
        : 'Sign in on the computer running AI OS.';
    } catch (err) {
      message = err.message || 'Unable to verify sign-in.';
    }
    if (stamp === dialogVersion && $('modal').open)
      modal(display(id), '<p>' + e(message) + '</p>' + btn('close', '', 'Done', 'border'));
    return;
  }
  if (a === 'monitor') {
    close();
    toggleHistory(false);
    const panel = window.open('/monitor', 'aiosDeviceMonitor', 'popup,width=865,height=740,resizable=yes,scrollbars=yes');
    if (panel) panel.focus();
    else toast('Allow pop-ups for AI OS or open /monitor in a new tab.');
    return;
  }
  if (!state) return toast('Waiting for the workspace to connect.');
  if (locked) return;
  if (a === 'open-agent') { close(); return $('agent-open')?.click(); }
  if (a.startsWith('skill-')) return skillAction(a, id);
  if (a === 'read-media' || a === 'save-media') return mediaAction(a);
  if (a.startsWith('wf-')) return workflowAction(a.slice(3), id);
  if (a === 'quick') return quickSearch();
  if (a === 'quick-actions') return draftActions(id);
  if (a === 'selection-review' || a === 'selection-discard') return handleSelection(a);
  if (a === 'file-actions') return fileActions(id);
  if (a === 'check-sources') return checkSources(id);
  if (a === 'save-answer') return saveAnswer(id);
  if (a === 'match') return openMatch(id);
  if (a === 'side-toggle') {
    showLabels = !showLabels;
    sidebarLabels(showLabels);
    try { localStorage.setItem('aios-sidebar', showLabels ? 'labels' : 'icons'); } catch {}
    return;
  }
  if (a === 'models') return showModels();
  if (a === 'switch-model') return switchModel(id);
  if (a === 'recover-with') return recoverWith(id);
  if (a === 'manage-chat') return manageChat(id);
  if (a === 'pin-chat') {
    const item = conversations().find((c) => c.id === id);
    if (item) await updateChat(id, {pinned: !item.pinned});
    return;
  }
  if (a === 'copy' || a === 'reuse' || a === 'continue') return replyAction(a, id);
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
    if (!chat && view === 'chat' && ($('prompt').value.trim() || attached.length || draftImage)) {
      if (!confirm('Clear this unsent draft and start a new chat?')) return;
      retryable.delete('');
      ops.delete('');
      discardDraft('');
      restoreDraft('');
    }
    return go('chat', '');
  }
  if (a === 'tab') return go(id);
  if (a === 'chat') return go('chat', id);
  if (a === 'use') {
    if (view !== 'chat') {
      if (!(await openComposer())) return toast('The chat changed before the model was selected. Choose it again.');
    } else close();
    if (cloudProvider(id) && !cloudAvailable(id)) return toast('Cloud selection unavailable. Check Settings.');
    model = id;
    saveDraft();
    if (model === 'search' && harness !== 'direct')
      toast('File search uses Direct. Switch to a chat model to restore your harness.');
    compose();
    $('prompt').focus();
    return;
  }
  if (a === 'attach') return choose();
  if (a === 'text-files') {
    close();
    return chooseText();
  }
  if (a === 'pick-image') {
    close();
    openFilePicker('image-picker');
    return;
  }
  if (a === 'detach-image') {
    draftImage = null;
    saveDraft();
    return compose();
  }
  if (a === 'upload') {
    close();
    openFilePicker('picker');
    return;
  }
  if (a === 'detach') {
    attached = attached.filter((f) => f !== id);
    saveDraft();
    compose();
    return;
  }
  if (a === 'usefile') {
    if (view !== 'chat' && !(await openComposer()))
      return toast('The chat changed before the file was attached. Attach it again.');
    if (importing) return toast('Wait for the file import to finish.');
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
    const item = state.suggestions?.find(m => m.name.toLowerCase() === id.toLowerCase());
    const warning = item ? ' Approximate download size is ' + fmt(item.size) + '.' +
      (item.blocked ? ' ' + item.blocked + ' It may not run on this host.' : '') : '';
    if (
      !confirm(
        'Download ' + id + ' from the Ollama registry to this host? This uses disk space and network data.' + warning,
      )
    )
      return;
    const result = await api('pull', { model: id });
    if (result?.shared) toast('Showing the download already in progress.');
    await go('activity');
    return;
  }
  if (a === 'stop' || a === 'approve') {
    const version = dialogVersion;
    try {
      if (a === 'approve') {
        if (!(await approve(id))) return;
      } else await api(a, { id });
      if (dialogVersion === version) close();
      await refresh();
    } catch (err) {
      // A slow receipt for a previous dialog cannot dismiss a newer review.
      if (dialogVersion !== version) return toast(err.message || 'Check Activity for this request.');
      throw err;
    }
    return;
  }
  if (a === 'check-status') return deliver(chat, true);
  if (a.startsWith('orphan-')) return recoverDraft(a.slice(7));
  if (a.startsWith('delete-')) {
    const kind = a.split('-')[1];
    // Workflow runs that will still read this file must be stopped first.
    const users = kind === 'file'
      ? (state.workflows?.runs || []).filter((r) => (r.sources || []).includes(id) &&
          ['queued', 'retry', 'running', 'approval'].includes(r.status))
      : [];
    if (
      !confirm(
        kind === 'chat'
          ? 'Delete this conversation and its activity history? Imported files will remain.'
          : users.length
            ? `${users.length} workflow run${users.length === 1 ? ' uses' : 's use'} this file. Stop ${users.length === 1 ? 'it' : 'them'} and delete the imported copy? Existing answers and access records will remain.`
            : 'Delete the imported copy? Existing answers and access records will remain.',
      )
    )
      return;
    const deletingDialog = dialogVersion;
    try {
      if (users.length) {
        const released = await api('workflow/release', { file_id: id });
        if (released.committed) toast('A desktop action had already been sent and may still open.');
      }
      await api('delete', { kind, id });
    } catch (err) {
      if (dialogVersion === deletingDialog) throw err;
      toast(err.message || 'Could not confirm deletion.');
      return;
    }
    if (dialogVersion === deletingDialog && $('modal').open) close();
    if (kind === 'chat') {
      rescueDraft(id);
      retryable.delete(id);
      ops.delete(id);
      if (id === chat) {
        chat = '';
        shown = '';
        turns = [];
        revision = '';
        restoreDraft('');
        writeLocation(true);
      }
      // The server confirmed the delete. Drop it from this screen now, so a failed
      // refresh cannot leave the deleted conversation visible.
      if (Array.isArray(state.chats)) state.chats = state.chats.filter((item) => item.id !== id);
      const removed = new Set(state.jobs.filter((job) => job.kind === 'chat' && job.chat === id).map((job) => job.id));
      state.jobs = state.jobs.filter((job) => !removed.has(job.id));
      state.events = state.events.filter((event) => !removed.has(event.job));
    } else {
      // Keep the unavailable attachment in each draft until explicitly removed.
      state.files = state.files.filter((file) => file.id !== id);
    }
    render();
    try {
      await refresh();
    } catch {
      toast('Deleted. Could not refresh the workspace.');
    }
  }
}
// A background failure has no authority to dismiss a dialog. A clicked
// action can close only the dialog that owned it when the action started.
const fail = (err, version) => {
  if (version === dialogVersion && $('modal').open) close();
  toast(err.message || 'Could not reach the workspace.');
};
document.addEventListener('click', (ev) => {
  const b = ev.target.closest('[data-act]');
  const version = dialogVersion;
  if (b) action(b.dataset.act, b.dataset.id).catch(err => fail(err, version));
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
    if (id === 'image-picker' || id === 'picker') {
      const files = Array.from(ev.target.files);
      ev.target.value = '';
      const current = ev.target.matchesDraft;
      delete ev.target.matchesDraft;
      if (!files.length) return;
      if (!current?.() || locked || importing) return toast('Draft changed. Choose the file again.');
      if (id === 'image-picker') await attachImage(files[0], true);
      else await upload(files, view === 'chat');
    }
    if (id === 'cloud' || id === 'stream' || id === 'compute') {
      // Patch only the changed control, against the revision these controls show.
      let saved;
      try {
        saved = await api('settings', { [id]: id === 'stream' ? ev.target.checked : ev.target.value, revision: settingsRevision });
      } catch (err) {
        ev.target.blur();
        await refresh(true).catch(() => {});
        throw err;
      }
      model = permittedSelection(model, saved.prefs?.cloud);
      noticeCloud(saved.prefs?.cloud, false);
      ev.target.blur();
      await refresh(true);
      if (!saved.cloud_changed) toast('Settings saved.');
    }
  } catch (err) {
    fail(err);
  }
});
function matchesOperation(body, draft) {
  return draft && !draft.image?.missing && draft.text.trim() === body.prompt && draft.model === body.model &&
    draft.image?.data === body.image && draft.harness === body.harness && JSON.stringify(draft.files) === JSON.stringify(body.files);
}
function currentDraft() {
  return {text: $('prompt').value, files: attached, image: draftImage, model, harness: currentHarness().id};
}
// Never resend from Check status. A new Send may reuse the original id
// after a missing receipt, so even a very late first attempt is deduplicated.
const retryable = new Map();
async function deliver(key, checkOnly = false) {
  const op = ops.get(key);
  if (!op || locked) return;
  locked = true;
  compose();
  let reload = false;
  try {
    let res;
    try {
      if (checkOnly) {
        const result = await api('submission-status', {request_id: op.body.request_id});
        res = result.receipt;
        if (!res) {
          ops.delete(key);
          retryable.set(key, op.body);
          toast('No confirmation found. Review your draft and press Send to try again.');
          return;
        }
      } else {
        res = await api('submit', op.body);
      }
      if (!res?.id || !res.chat) throw failure('No confirmation received.', true);
    } catch (err) {
      if (!err.uncertain) ops.delete(key);
      else {
        // The persistent inline status is next to its recovery button.
        // A floating notice would cover the button on narrow screens.
        clearTimeout(notice);
        $('message').hidden = true;
      }
      if (err.stale) {
        // Another window added a turn. Nothing was sent; keep the draft and show the latest.
        toast((err.message || 'This chat changed.') + ' Your draft was kept. Review the latest reply before sending.');
        reload = chat === key;
        if (reload) shown = null;  // Do not send again against a stale transcript.
        return;
      }
      if (!err.uncertain) fail(err);
      return;
    }
    ops.delete(key);
    retryable.delete(key);
    if (chat === key) {
      // Keep anything typed since; clear only the text that was just sent.
      if (matchesOperation(op.body, currentDraft())) {
        attached = [];
        draftImage = null;
        $('prompt').value = '';
        $('prompt').style.height = '';
      }
      discardDraft(key);
      const kept = draftCache.get(res.chat);
      if (res.chat !== chat && (kept?.text?.trim() || kept?.files?.length || kept?.image ||
          $('prompt').value.trim() || attached.length || draftImage)) {
        // Either composer may have been edited since the original request.
        // Keep each draft under its own key when the receipt arrives.
        saveDraft();
        chat = res.chat;
        shown = null;
        turns = [];
        revision = '';
        restoreDraft(chat);
        compose();
      } else {
        if (res.chat !== chat) {
          chat = res.chat;
          shown = null;
          turns = [];
        }
        saveDraft();
      }
      writeLocation();
    } else {
      if (matchesOperation(op.body, draftCache.get(key))) discardDraft(key);
      toast('Message confirmed.');
    }
    await refresh(true);
    if (chat === res.chat && pendingReview(res.id)) review(res.id).catch(fail);
  } finally {
    locked = false;
    compose();
    if (!$('modal').open) $('prompt').focus();
    if (reload) {
      // Reload the full transcript; the draft stays in the composer.
      revision = '';
      refresh(true).catch(() => {});
    }
  }
}
$('ask').addEventListener('submit', async (ev) => {
  ev.preventDefault();
  const prompt = $('prompt').value.trim();
  if (!prompt || locked || importing || draftImage?.missing || $('send').disabled || turns.some(active) || syncHarness()) return;
  if (!transcriptReady() || ops.has(chat)) return;
  // An existing chat is sent against the latest turn on screen, so the server can
  // refuse a message written without seeing a newer reply. No valid turn, no send.
  const last = chat ? lastTurnId() : '';
  if (chat && !last) return;
  // The destination is the chat whose transcript is confirmed on screen.
  const previous = retryable.get(chat);
  // A late receipt is bound to the entire original body, including its turn.
  // Retrying an unchanged draft must ask about that same intent.
  const retry = previous && matchesOperation(previous, currentDraft());
  retryable.delete(chat);
  const body = retry ? previous : {
    chat, prompt, model, harness: currentHarness().id, files: attached.slice(), request_id: operationId()
  };
  if (!retry && draftImage) body.image = draftImage.data;
  if (!retry && last) body.expected_last_turn = last;
  ops.set(chat, { body });
  await deliver(chat).catch(fail);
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
  // WebKit can open behind another window. Load once for pending Finder
  // selections. Hidden windows suspend polling when the reply is done.
  if (document.hidden && state && (!watchingCLI() || !$('network').hidden)) return;
  try {
    await refresh(false, true);
  } catch (err) {
    if (!state) $('pane').textContent = 'Waiting for the local workspace…';
    $('network').hidden = false;
    $('send').disabled = true;
    $('runtime').textContent = 'Reconnecting…';
    $('lamp').classList.add('muted');
  }
}
document.addEventListener('visibilitychange', () => {
  clearTimeout(timer);
  if (!document.hidden) {
    lastSnapshot = -Infinity;
    tick();
  } else if (watchingCLI() && $('network').hidden) {
    timer = setTimeout(tick, 1000);
  }
});
document.addEventListener('DOMContentLoaded', () => {
  initWorkspace();
  tick().then(receiveSelection);
});
