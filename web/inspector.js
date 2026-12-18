'use strict';

const taskClock = new Intl.DateTimeFormat(undefined, { hour: 'numeric', minute: '2-digit' });
const taskDate = new Intl.DateTimeFormat(undefined, { month: 'short', day: 'numeric' });
function inspectorTime(seconds) {
  if (!Number.isFinite(seconds)) return '';
  const date = new Date(seconds * 1000);
  const now = new Date();
  if (date.toDateString() === now.toDateString()) return taskClock.format(date);
  const day = date.getFullYear() === now.getFullYear() ? taskDate.format(date) : date.toLocaleDateString();
  return day + ' · ' + taskClock.format(date);
}

function taskContext(job) {
  if (job.kind === 'download') return 'Model download';
  if (job.kind === 'workflow') return 'Workflow · ' + display(job.model);
  const name = state.harnesses?.find((h) => h.id === job.harness)?.name || job.harness;
  return [name, display(job.model)].filter(Boolean).join(' · ');
}

function jobRow(j) {
  const p = j.progress;
  const info = [taskContext(j), inspectorTime(j.created), p?.status].filter(Boolean).join(' · ');
  return btn(
    'trace',
    j.id,
    icon(j.kind === 'download' ? 'download' : j.kind === 'workflow' ? 'workflow' : 'chat') +
      `<div class="cut"><strong>${e(j.title)}</strong><small>${e(info)}</small>${
        p?.total ? `<progress aria-label="Download" max="${+p.total}" value="${+p.completed || 0}"></progress>` : ''
      }</div>${status(j)}${icon('chevron')}`,
    'row inspector-row',
  );
}

const taskFilters = [
  ['all', 'All', () => true],
  ['active', 'In progress', active],
  ['done', 'Complete', (j) => j.status === 'done'],
  ['failed', 'Failed', (j) => j.status === 'failed'],
  ['stopped', 'Stopped', (j) => ['stopped', 'interrupted'].includes(j.status)],
];

function activityList(filter) {
  const jobs = state.jobs.filter(taskFilters.find(([id]) => id === filter)[2]);
  if (!jobs.length)
    return empty('pulse', 'No matching tasks', 'Choose another filter to see more activity.',
      '<button type="button" class="border" data-task-filter="all">Show all tasks</button>');
  const group = (title, list) => list.length
    ? section(title) + '<div class="inspector-list">' + list.map(jobRow).join('') + '</div>'
    : '';
  return (
    group('Needs review', jobs.filter((j) => j.status === 'approval')) +
    group('In progress', jobs.filter((j) => active(j) && j.status !== 'approval')) +
    group('Recent tasks', jobs.filter((j) => !active(j)))
  );
}

function activity() {
  const heading = intro('Activity', 'Open a task to see the steps, model calls and files it used.', monitorButton());
  if (!state.jobs.length)
    return heading + empty('pulse', 'No activity yet', 'Conversations and model downloads will appear here.',
      btn('new', '', 'Start a chat', 'primary'));

  // Keep the filter during live updates and return to All when entering this page.
  const filter = $('task-filters')?.querySelector('[aria-pressed="true"]')?.dataset.taskFilter || 'all';
  const filters = taskFilters.map(([id, label, predicate]) => {
    const count = state.jobs.filter(predicate).length;
    if (id === 'stopped' && !count && filter !== id) return '';
    return `<button type="button" data-task-filter="${id}" aria-pressed="${filter === id}">${label}<span>${count}</span></button>`;
  });
  return heading + `<div id="task-filters" role="group" aria-label="Filter tasks">${filters.join('')}</div>
    <div id="task-results">${activityList(filter)}</div>`;
}

document.addEventListener('click', (ev) => {
  const button = ev.target.closest('[data-task-filter]');
  if (!button || !$('task-filters')) return;
  const filter = button.dataset.taskFilter;
  for (const chip of $('task-filters').children) {
    const selected = chip.dataset.taskFilter === filter;
    chip.setAttribute('aria-pressed', String(selected));
    if (selected) chip.focus();
  }
  $('task-results').innerHTML = activityList(filter);
});

const eventTypes = {
  compute: ['settings', 'Local resource limits'],
  experts: ['harness', 'Expert routing'],
  metrics: ['pulse', 'Measured performance'],
  limit: ['stop', 'Output limit'],
  route: ['layers', 'Model selection'],
  read: ['file', 'Local file read'],
  harness: ['harness', 'Harness'],
  skill: ['star', 'Skill'],
  tool: ['search', 'Local search'],
  review: ['lock', 'Approval requested'],
  allow: ['check', 'Approved'],
  deny: ['x', 'Declined'],
  model: ['layers', 'Local model call'],
  attempt: ['cloud', 'Cloud request attempted'],
  outbound: ['paperclip', 'File in cloud request'],
  received: ['cloud', 'Cloud response'],
  download: ['download', 'Model download'],
  write: ['data', 'Local storage'],
  error: ['x', 'Error'],
  stop: ['stop', 'Stopped'],
};

function timeline(events, recent = false) {
  if (!events.length) return '<p>No steps recorded yet.</p>';
  const steps = events.map((event) => {
    const [glyph, title] = eventTypes[event.action] || ['pulse', 'Activity'];
    const file = event.asset && state.files.find((f) => f.id === event.asset);
    const job = recent && state.jobs.find((j) => j.id === event.job);
    const time = recent ? inspectorTime(event.created) : stamp(event.created);
    const link = file
      ? btn('file', file.id, e(file.name) + icon('chevron'), 'inspector-link')
      : '';
    const description = file && event.action === 'read' ? '' : e(event.label);
    const task = job
      ? btn('trace', job.id, icon('pulse') + `<span class="cut">${e(job.title)}</span>`, 'inspector-link')
      : '';
    return `<li>${icon(glyph)}<div>
      <div class="inspector-step"><strong>${title}</strong><time>${e(time)}</time></div>
      ${description ? `<p>${description}</p>` : ''}${link}${task}</div></li>`;
  });
  return `<ol class="inspector-timeline">${steps.join('')}</ol>`;
}

function taskDetails(j) {
  const events = j.events || state.events.filter((v) => v.job === j.id);
  const p = j.progress;
  const progress = p
    ? `<p>${e(p.status)} ${p.total ? fmt(p.completed || 0) + ' of ' + fmt(p.total) : ''}</p>`
    : '';
  // Workflow activity records use chat for the parent run ID. Drafting
  // and helper calls can have a record without a stoppable workflow run.
  const workflow = j.kind === 'workflow';
  const run = workflow && state.workflows?.runs?.find(r => r.id === j.chat);
  const canStopRun = run && ['queued', 'retry', 'running', 'approval'].includes(run.status);
  const actions = [
    j.status === 'approval' ? btn('review', j.id, 'Review request', 'primary') : '',
    workflow ? btn('wf-history', '', 'Workflow runs', 'border')
      : j.kind === 'chat' ? btn('chat', j.chat, 'Open chat', 'border') : btn('tab', 'library', 'Models', 'border'),
    events.some((v) => v.asset) ? btn('tab', 'data', 'Data map', 'border') : '',
    workflow && active(j) && canStopRun ? btn('wf-stop', run.id, 'Stop workflow', 'delete') : '',
    !workflow && active(j) && j.status !== 'stopping'
      ? btn('stop', j.id, j.status === 'approval' ? 'Decline' : 'Stop', 'delete') : '',
  ];
  return `<div class="inspector-title"><strong>${e(j.title || j.question)}</strong>${status(j)}</div>
    <p>${e(taskContext(j))} · ${e(inspectorTime(j.created))}</p>${progress}
    <div class="buttons inspector-actions">${actions.join('')}</div>${timeline(events)}`;
}

function trace(id) {
  const dialog = $('modal');
  const live = watch === id;
  const body = $('task-details');
  if (live && (!dialog.open || body?.dataset.job !== id)) {
    watch = '';
    return;
  }
  const job = state.jobs.find((j) => j.id === id) || turns.find((j) => j.id === id);
  if (!job) {
    watch = '';
    return toast('This task is no longer available.');
  }
  const html = taskDetails(job);
  if (!live) {
    modal('Task activity', `<div id="task-details" data-job="${e(id)}">${html}</div>`);
    dialog.scrollTop = 0;
    $('task-details').rendered = html;
  } else if (body.rendered !== html) {
    const top = dialog.scrollTop;
    const focused = body.contains(document.activeElement) && document.activeElement.dataset;
    body.innerHTML = html;
    body.rendered = html;
    if (focused) {
      const replacement = [...body.querySelectorAll('button')].find((b) =>
        b.dataset.act === focused.act && b.dataset.id === focused.id);
      (replacement || $('inside').querySelector('[data-act="close"]')).focus({ preventScroll: true });
    }
    dialog.scrollTop = top;
  }
  watch = active(job) ? id : '';
}

function mapView() {
  const files = state.files;
  const fileBytes = files.reduce((n, f) => n + f.size, 0);
  const models = state.inventory.models.reduce((n, m) => n + m.size, 0);
  // Ollama may run on another host, so compare sizes without claiming a local disk total.
  const sizes = state.inventory.online && models > 0
    ? `<div class="inspector-sizes" aria-hidden="true"><span style="width:${100 * state.db_size / (state.db_size + models)}%"></span></div>`
    : '';
  const modelSize = state.inventory.online ? fmt(models) : 'Offline';
  const usage = new Map(files.map((file) => [file.id, { reads: 0, attempted: false }]));
  for (const ev of state.events) {
    const counts = usage.get(ev.asset);
    if (counts && ev.action === 'read') counts.reads++;
    if (counts && ev.action === 'outbound') counts.attempted = true;
  }
  const rows = files.map((file) => {
    const { reads, attempted } = usage.get(file.id);
    const detail = `${fmt(file.size)} · ${reads} recent read${reads === 1 ? '' : 's'}`;
    return btn('file', file.id,
      icon('file') + `<div class="cut"><strong>${e(file.name)}</strong><small>${detail}</small></div>` +
      (attempted ? '<span class="tag approval">Cloud attempt</span>' : '') + icon('chevron'),
      'row inspector-row');
  });
  const recent = state.events.filter((v) =>
    ['read', 'outbound', 'attempt', 'received', 'write'].includes(v.action)).slice(-12).reverse();
  return (
    intro('Data map', 'Open a file to see which chats used it.',
      btn('upload', '', icon('plus') + 'Import text', 'primary')) +
    sizes +
    `<div class="inspector-storage">
      <span>${icon('data')} Workspace <strong>${fmt(state.db_size)}</strong></span>
      ${btn('tab', 'library', icon('layers') + 'Ollama models <strong>' + modelSize + '</strong>' + icon('chevron'))}
    </div>` +
    section('Imported files' + (files.length ? ' · ' + fmt(fileBytes) : '')) +
    (rows.length ? '<div class="inspector-list">' + rows.join('') + '</div>'
      : empty('file', 'No imported files', 'Import a text, Markdown, CSV or code file up to 250 KB. A copy is saved in your workspace.')) +
    section('Recent access') +
    (recent.length ? timeline(recent, true) : '<p>File reads, cloud requests and saved answers will appear here.</p>')
  );
}

function fileHistory(events) {
  if (!events.length) return '<p>No recorded access yet. Use this file in a chat to see it here.</p>';
  // The file endpoint returns newest first and includes older conversations beyond the activity window.
  const tasks = new Map();
  for (const event of events) {
    if (!tasks.has(event.job)) tasks.set(event.job, event);
  }
  const rows = [...tasks.values()].map((v) => {
    const known = state.jobs.some((j) => j.id === v.job) || turns.some((j) => j.id === v.job);
    const access = v.action === 'write' ? 'Saved locally'
      : v.action === 'outbound' ? 'Read locally · Cloud attempt' : 'Read locally';
    const workflow = v.kind === 'workflow';
    return btn(known ? 'trace' : workflow ? 'wf-history' : 'chat', known ? v.job : workflow ? '' : v.chat,
      icon(known ? 'pulse' : workflow ? 'workflow' : 'chat') +
      `<div class="cut"><strong>${e(v.title)}</strong><small>${access} · ${e(display(v.model))} · ${e(inspectorTime(v.created))}</small></div>` +
      icon('chevron'), 'row inspector-row');
  });
  return '<div class="inspector-list">' + rows.join('') + '</div>';
}

async function inspect(id, line = 0) {
  modal('File details', '<p id="file-loading">Loading file…</p>');
  const pending = $('file-loading');
  const dialog = $('modal');
  let result;
  try {
    result = await api('file/' + id);
  } catch (error) {
    if (!dialog.open || !pending.isConnected) return;
    // This loading screen was opened after the initiating click. Only its
    // own request can dismiss it, never a late failure from another file.
    close();
    throw error;
  }
  if (!dialog.open || !pending.isConnected) return;
  const { file, events } = result;
  modal(
    file.name,
    `<p>${fmt(file.size)} · Imported ${e(new Date(file.created * 1000).toLocaleString())}</p>
    <div class="buttons inspector-actions">${btn('usefile', id, 'Use in chat', 'primary') +
      btn('file-actions', id, icon('magic') + 'Quick actions', 'border') +
      btn('download-file', id, icon('download'), 'icon', 'Download file') +
      btn('delete-file', id, icon('trash') + 'Delete copy', 'delete')}</div>
    <details class="inspector-preview" open><summary>File contents</summary>
    <pre>${line ? linePreview(file.content, line) : e(file.content) || 'This file is empty.'}</pre></details>
    ${section('Access history')}${fileHistory(events)}`,
  );
  dialog.scrollTop = 0;
  dialog.querySelector('#hit-line')?.scrollIntoView({ block: 'center' });
  dialog.querySelector('[data-act="download-file"]').onclick = () => downloadText(file.name, file.content);
}
