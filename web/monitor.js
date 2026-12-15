'use strict';

const el = id => document.getElementById(id);
const text = (id, value) => {
  if (el(id).textContent !== value) el(id).textContent = value;
};
const count = n => Number.isFinite(n) ? n.toLocaleString() : '—';
const rate = n => Number.isFinite(n) ? n.toFixed(1) : '—';
const seconds = n => !Number.isFinite(n) ? '—' : n < 1 ? Math.round(n * 1000) + ' ms' : n.toFixed(2) + ' s';
const gib = n => Number.isFinite(n) ? (n / 1073741824).toFixed(1) + ' GiB' : 'Unavailable';
const heatLabel = h => {
  const name = {nominal:'Normal', fair:'Warm', serious:'High', critical:'Critical'}[h.thermal];
  const degrees = Number.isFinite(h.temp_c) ? h.temp_c.toFixed(1) + ' °C' : '';
  return [name, degrees].filter(Boolean).join(' · ') || 'Unavailable';
};

let historyKey, recent = [];
function table() {
  const selected = el('filter').value;
  const list = recent.filter(row => !selected || selected === row.model);
  const rows = document.createDocumentFragment();
  for (const row of list) {
    const tr = document.createElement('tr');
    const when = new Date(row.finished * 1000);
    const time = when.toLocaleTimeString([], {hour:'2-digit',minute:'2-digit'});
    for (const value of [row.model, time, count(row.prompt), count(row.tokens), seconds(row.ttft_s), rate(row.tps)]) {
      const cell = document.createElement('td');
      cell.textContent = value;
      if (tr.children.length === 1) cell.title = when.toLocaleString();
      tr.append(cell);
    }
    rows.append(tr);
  }
  el('rows').replaceChildren(rows);
  document.querySelector('.scroll').hidden = !list.length;
  el('empty').hidden = !!list.length;
}

function replies(list) {
  const nextKey = JSON.stringify(list);
  if (nextKey === historyKey) return;
  historyKey = nextKey;
  recent = list;
  const select = el('filter'), selected = select.value;
  const models = new Set(list.map(row => row.model));
  select.replaceChildren(new Option('All models', ''));
  for (const tag of models) select.add(new Option(tag, tag));
  select.value = models.has(selected) ? selected : '';
  select.disabled = models.size < 2;
  table();

  // A bar is one real completed generation, oldest first. Missing values stay blank.
  const plot = el('plot');
  const peak = Math.max(0, ...list.map(r => r.tps || 0));
  const bars = document.createDocumentFragment();
  for (const r of [...list].reverse()) {
    const bar = document.createElement('i');
    bar.style.height = (peak && r.tps > 0 ? Math.max(1, r.tps / peak * 100) : 0) + '%';
    bar.title = r.model + ' · ' + rate(r.tps) + ' tok/s';
    bars.append(bar);
  }
  plot.replaceChildren(bars);
  const caption = peak ? 'Peak ' + rate(peak) + ' tok/s' : 'No speeds yet';
  plot.setAttribute('aria-label', 'Generation speeds from oldest to newest. ' + caption);
  text('plotCaption', caption);
}
function paint(data) {
  const {state,hardware:h,total:t} = data, active = state !== 'idle';
  const last = data.recent[0];
  document.body.dataset.state = state;
  el('display').dataset.empty = String(!active && !last);
  text('status', state === 'stopping' ? 'Stopping' : active ? 'Generating' : 'Idle');
  text('clock', active ? (data.streaming ? 'Streaming' : 'Streaming off') :
    last ? 'Last reply · ' + new Date(last.finished * 1000).toLocaleTimeString() : 'Local models');
  text('model', data.model || last?.model || 'Ready for a local chat');
  text('rate-label', active ? 'Elapsed' : 'Last generation');
  text('speed', active ? rate(data.elapsed_s) : rate(last?.tps));
  text('unit', active ? 's' : 'tok/s');
  // Do not attribute the last model’s counters to an in-flight reply.
  text('input', count(active ? null : last?.prompt));
  text('output', count(active ? null : last?.tokens));
  text('load', seconds(active ? null : last?.load_s));
  text('first', seconds(active ? null : last?.ttft_s));
  text('memory', gib(h.ram_available));
  text('capacity', h.ram_total ? 'of ' + gib(h.ram_total) + ' total' : 'No memory reading');
  const meter = el('meter');
  meter.hidden = !(h.ram_total && Number.isFinite(h.ram_available));
  if (!meter.hidden) meter.firstElementChild.style.width = Math.min(100,Math.max(0,100*h.ram_available/h.ram_total)) + '%';
  text('heat', heatLabel(h));
  el('heat').dataset.warm = ['fair','serious','critical'].includes(h.thermal);
  text('sensor', h.source || 'No thermal sensor');
  text('total', count(t.prompt + t.tokens));
  text('breakdown', count(t.prompt) + ' in · ' + count(t.tokens) + ' out · ' + count(t.runs) +
    (t.runs === 1 ? ' reply' : ' replies'));
  text('mini-tokens', count(t.prompt + t.tokens) + ' tokens total');
  text('mini-heat', heatLabel(h));
  replies(data.recent);
}
function offline() {
  document.body.dataset.state = 'disconnected';
  el('display').dataset.empty = 'true';
  el('lost').hidden = false;
  text('status', 'Offline');
  text('model', 'Waiting for AI OS');
  for (const id of ['clock','unit','rate-label','capacity','sensor','breakdown','mini-tokens','mini-heat']) text(id,'');
  for (const id of ['input','output','load','first','memory','heat','total','speed']) text(id,'—');
  el('meter').hidden = true;
  replies([]);
  el('empty').hidden = true;
}

let timer, pending;
async function poll() {
  clearTimeout(timer);
  if (document.hidden || pending) return;
  const controller = pending = new AbortController();
  const deadline = setTimeout(() => controller.abort(), 5000);
  let delay = 3000;
  try {
    const response = await fetch('/api/monitor', {headers:{'X-AIOS':'workspace'},signal:controller.signal});
    if (!response.ok) throw Error('Monitor unavailable');
    const data = await response.json();
    el('lost').hidden = true;
    paint(data);
    delay = data.state === 'idle' ? 1400 : 550;
  } catch {
    if (!document.hidden) offline();
  } finally {
    clearTimeout(deadline);
    pending = null;
    if (!document.hidden) timer = setTimeout(poll, delay);
  }
}
el('filter').addEventListener('change', table);
el('retry').addEventListener('click', poll);
function compact(value) {
  document.body.classList.toggle('compact', value);
  el('compact').setAttribute('aria-pressed', String(value));
  el('compact').querySelector('span').textContent = value ? 'Full view' : 'Compact';
  el('compact').title = value ? 'Show full monitor' : 'Show compact monitor';
}
el('compact').addEventListener('click', () => {
  const value = !document.body.classList.contains('compact');
  compact(value);
  if (window.opener && window.name === 'aiosDeviceMonitor') {
    window.resizeTo(value ? 480 : 865, value ? 475 : 740);
  }
});
document.addEventListener('keydown', ev => {
  if (ev.key === 'Escape' && document.body.classList.contains('compact')) el('compact').click();
});
document.addEventListener('visibilitychange', () => {
  clearTimeout(timer);
  if (document.hidden) pending?.abort();
  else poll();
});
document.querySelectorAll('a[href="/#chat"]').forEach(link => link.addEventListener('click', ev => {
  if (!window.opener || window.opener.closed || ev.metaKey || ev.ctrlKey) return;
  // Preserve the opener's current chat and draft when switching windows.
  try {
    if (window.opener.location.origin === location.origin && window.opener.location.pathname === '/') {
      ev.preventDefault();
      window.opener.focus();
      window.opener.document.querySelector('[data-id="chat"]')?.click();
    }
  } catch { /* Different origin. Follow the local link. */ }
}));
poll();
