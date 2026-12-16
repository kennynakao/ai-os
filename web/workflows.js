'use strict';

// The visual editor and the hook editor share one draft. Only the server runs a saved workflow.
const wfTriggers = {manual:'Run manually', file_saved:'File saved', file_imported:'File imported', chat_completed:'Chat completed'};
const wfActions = {
  review:'Local code review', summarize:'Summarize locally', prompt:'Ask local model',
  save:'Save result', open_app:'Open app', focus_app:'Focus window', open_url:'Open web page',
};
const wfApps = {files:'Files', editor:'Text editor', chat:'Chat', monitor:'Device Monitor', browser:'Browser'};
const wfGlyphs = {review:'code', summarize:'list', prompt:'magic', save:'file', open_url:'globe', open_app:'computer', focus_app:'expand'};
const wfModelStep = s => ['review','summarize','prompt'].includes(s.action);
const wfDesktopStep = s => ['open_app','focus_app','open_url'].includes(s.action);
const wfData = () => state.workflows || {items:[], templates:[], runs:[]};
const wfNew = () => ({name:'New workflow', model:'auto', enabled:false, trigger:'manual', steps:[]});
let wfDraft, wfTemplate, wfJSON = null, wfDirty = false, wfBusy = false, wfRunKey = '', wfNavKey = '';
// Runs that still hold work. 'retry' waits for the local model and can be stopped.
const wfLive = r => ['queued','retry','running','approval','stopping'].includes(r.status);
// The saved copy of the open workflow: undefined for an unsaved draft, null if deleted elsewhere.
function wfServer() {
  if (!wfDraft?.id) return undefined;
  return wfData().items.find(w => w.id === wfDraft.id) || null;
}
// True when another client saved a newer revision or deleted this workflow.
function wfStale() {
  const saved = wfServer();
  return saved !== undefined && (saved === null || (saved.revision ?? 0) > (wfDraft.revision ?? 0));
}
// Dialogs carry a unique marker so late responses can tell whether their dialog is still shown.
let wfDialogSeq = 0;
const wfDialogs = {};
function wfMark(kind) {
  return wfDialogs[kind] = kind + '-' + (++wfDialogSeq);
}
function wfShowing(token) {
  return !!token && !!$('modal')?.open && String($('inside')?.innerHTML ?? '').includes(`data-wf-dialog="${token}"`);
}
function wfSummary(w) {
  if (!w) return ['Deleted'];
  // Show complete values: a difference may be anywhere in a long prompt.
  const step = s => (wfActions[s.action] ?? String(s.action)) + (s.name ? ' → ' + s.name : s.url ? ' → ' + s.url :
    s.app ? ' → ' + (wfApps[s.app] ?? s.app) : s.prompt ? ' → “' + s.prompt + '”' : '');
  return [
    'Name: ' + w.name,
    'Trigger: ' + wfTriggers[w.trigger] + (w.match ? ' · ' + w.match : ''),
    'Runs automatically: ' + (w.enabled ? 'yes' : 'no'),
    'Model: ' + w.model,
    ...w.steps.map((s, i) => 'Step ' + (i + 1) + ': ' + step(s)),
  ];
}
// Show both versions side by side, then offer reload or save a copy.
function wfConflict() {
  const saved = wfServer();
  // While Code is open the hook JSON is the user's version, not the last visual draft.
  let mine;
  try {
    mine = wfSummary(wfJSON === null ? wfDraft : wfParseCode());
  } catch (err) {
    mine = ['Hook JSON has errors: ' + err.message];
  }
  const theirs = wfSummary(saved);
  const rows = Array.from({length: Math.max(mine.length, theirs.length)}, (_, i) => {
    const changed = mine[i] !== theirs[i];
    return `<tr${changed ? ' class="wf-changed"' : ''}><td>${e(theirs[i] ?? '')}</td><td>${e(mine[i] ?? '')}</td></tr>`;
  }).join('');
  modal(saved ? 'Workflow changed on another device' : 'Workflow deleted on another device', `<div class="wf-dialog">
    <p>${saved ? 'Nothing was saved or run. Review the newer version before continuing.'
      : 'Nothing was saved or run. Save your version as a new workflow to keep it.'}</p>
    <table class="wf-diff"><thead><tr><th>Saved now</th><th>Your version</th></tr></thead><tbody>${rows}</tbody></table>
    <div class="buttons">${saved ? wfButton('reload','Reload saved version','border') : ''}
      ${wfButton('copy','Save mine as a copy','primary')}</div>
  </div>`);
}

function wfSelect(source, template) {
  wfDraft = JSON.parse(JSON.stringify(source || wfNew()));
  wfTemplate = template;
  wfJSON = null;
  wfDirty = false;
}
// dirty marks an unsaved draft that would be costly to recreate, such as one written by a model.
function wfOpen(source, template, dirty = false) {
  if (wfDirty) return wfConfirm('Discard unsaved changes?', 'Opening another workflow will replace this draft.',
    'Discard', () => { wfDirty = false; return wfOpen(source, template, dirty); });
  wfSelect(source, template);
  wfDirty = dirty;
  close();
  if (view !== 'workflows') return go('workflows');
  render(true);
}
function wfButton(action, label, cls = '') {
  return `<button type="button" id="wf-${action}" class="${cls}" data-act="wf-${action}">${label}</button>`;
}
function wfOptions(options, value) {
  return Object.entries(options).map(([key, label]) =>
    `<option value="${e(key)}"${key === value ? ' selected' : ''}>${e(label)}</option>`).join('');
}
// Installed local model names from the latest poll.
const wfInstalled = () => (state.inventory?.models || []).map(m => m.name);
function wfModels(selected) {
  const models = new Map([['auto','Auto · on device']]);
  for (const name of wfInstalled()) if (name !== 'auto') models.set(name, name);
  if (selected && !models.has(selected)) models.set(selected, selected + ' · unavailable');
  return wfOptions(Object.fromEntries(models), selected);
}
const wfModelKey = () => JSON.stringify(state.inventory.models.map(m => m.name));
let wfShownModels = '', wfDescribeModels = '', wfRunFiles = '';
function wfMenu() {
  const {items, templates} = wfData();
  const row = (w, key, on) => btn('wf-load', key,
    icon(w.id ? 'workflow' : wfGlyphs[w.steps[0]?.action] || 'workflow') + `<span class="cut">${e(w.name)}</span>` +
    (w.id && w.enabled ? '<i title="Enabled"></i>' : ''), on ? 'wf-current' : '');
  return `<div id="wf-nav"><div class="wf-menu">
    ${items.length ? '<h3>Saved</h3>' + items.map(w => row(w, w.id, wfDraft.id === w.id)).join('') : ''}
    <h3>Templates</h3>${templates.map((w, i) => row(w, 't' + i, wfTemplate === i)).join('')}
    </div>
    <select aria-label="Choose workflow or template" id="wf-picker"><option value="">Workflows &amp; templates</option>
      ${items.map(w => `<option value="${e(w.id)}">${e(w.name)}</option>`).join('')}
      ${templates.map((w,i) => `<option value="t${i}">${e(w.name)}</option>`).join('')}
    </select></div>`;
}
function wfNode(type, glyph, heading, content, controls = '') {
  return `<div class="wf-node wf-${type}">
    <span class="wf-glyph">${icon(glyph)}</span>
    <div class="wf-fields"><small>${heading}</small>${content}</div>${controls}
  </div>`;
}
function wfTrigger(w) {
  const file = ['file_imported','file_saved'].includes(w.trigger);
  const hint = {
    file_saved: wfData().folder, file_imported:'Files added to the workspace',
    chat_completed:'Use the latest answer', manual:'Start with the Run button',
  }[w.trigger];
  return wfNode('event', file ? 'folder' : w.trigger === 'manual' ? 'play' : 'chat', 'Trigger',
    `<div class="wf-pair"><select data-wf="trigger" aria-label="Trigger">${wfOptions(wfTriggers,w.trigger)}</select>
      ${file ? `<input type="text" maxlength="128" aria-label="File name pattern" data-wf="match" value="${e(w.match)}" placeholder="All files (*)">` : ''}
    </div><small class="wf-path">${e(hint)}</small>
    ${w.trigger === 'file_saved' ? `<div class="wf-inbox">${wfButton('inbox',icon('file') + 'Send file to Inbox','border')}
      <small>Can't open that folder from this device? Send a text file here to run matching File saved workflows.</small></div>` : ''}`);
}
// The service Inbox folder may be private, so a local file is sent directly to matching hooks.
// It stays in memory on the server and is never written to the folder or the workspace.
function wfInbox() {
  modal('Send file to Inbox', `<div class="wf-dialog">
    <p>Runs every enabled, saved File saved workflow whose pattern matches the file name, as if the file was saved in the Inbox folder.
      The file is not added to your workspace. Desktop steps still ask for approval each time.</p>
    <input type="file" id="wf-inbox-file" aria-label="Text file to send">
    <p role="alert" id="wf-inbox-error"></p>
    <div class="buttons">${wfButton('inbox-send','Send to Inbox','primary')}</div>
  </div>`);
}
async function wfInboxSend() {
  const input = $('wf-inbox-file'), button = $('wf-inbox-send'), error = $('wf-inbox-error');
  const file = input?.files?.[0];
  if (button?.disabled) return;
  if (!file) return input?.focus();
  error.textContent = '';
  if (!file.size || file.size > 250000) return error.textContent = 'Choose a non-empty UTF-8 text file of at most 250 KB.';
  button.disabled = input.disabled = true;
  try {
    let content;
    try {
      content = new TextDecoder('utf-8', {fatal:true}).decode(await file.arrayBuffer());
    } catch {
      error.textContent = 'Only UTF-8 text files can be sent.';
      return;
    }
    if (!$('modal').open || $('wf-inbox-file') !== input) return;
    const result = await api('workflow/inbox', {name:file.name, content});
    if (!result.matched) {
      error.textContent = result.message;
      return;
    }
    toast(result.message);
    await refresh(true);
    if ($('modal').open && $('wf-inbox-file') === input) wfHistory();
  } catch (err) {
    error.textContent = err.message;
  } finally {
    button.disabled = input.disabled = false;
  }
}
function wfStep(step, i) {
  const {action} = step, w = wfDraft;
  const field = (key, label, placeholder, max) =>
    `<input type="text" data-wf="${key}" data-step="${i}" maxlength="${max}" aria-label="${label}" placeholder="${placeholder}" value="${e(step[key])}">`;
  const detail = wfModelStep(step) ? `<select aria-label="Local model for all AI steps in this workflow" title="Used by every AI step in this workflow" data-wf="model">${wfModels(w.model)}</select>`
    : action === 'save' ? field('name','Output file name','result.md',128)
    : action === 'open_url' ? field('url','Page URL','https://…',2048)
    : `<select data-wf="app" data-step="${i}" aria-label="App">${wfOptions(wfApps,step.app)}</select>`;
  const controls = `<div class="wf-tools">
    ${i ? btn('wf-up',i,icon('arrow'),'','Move step up') : ''}
    ${i < w.steps.length-1 ? btn('wf-down',i,icon('arrow'),'wf-down','Move step down') : ''}
    ${btn('wf-remove',i,icon('x'),'','Remove step')}
  </div>`;
  return wfNode(wfModelStep(step) ? 'model' : wfDesktopStep(step) ? 'desktop' : 'save', wfGlyphs[action],
    `Step ${i + 1}${wfDesktopStep(step) ? ' · Approval required' : ''}`,
    `<div class="wf-pair"><select aria-label="Step ${i+1} action" data-wf="action" data-step="${i}">${wfOptions(wfActions,action)}</select>${detail}</div>
      ${action === 'prompt' ? `<textarea maxlength="1600" data-step="${i}" data-wf="prompt" rows="2" aria-label="Instructions" placeholder="What should the model do with the previous output?">${e(step.prompt)}</textarea>` : ''}`, controls);
}
function wfEditor() {
  const w = wfDraft, code = wfJSON !== null;
  if (!code) wfShownModels = wfModelKey();
  const warning = (w.steps.some(wfDesktopStep) && !wfData().desktop
    ? '<p>Open the virtual desktop to use browser and app actions.</p>' : '') +
    (w.steps.some(wfModelStep) && !state.inventory.models.length
      ? '<p>Install a local model to run this workflow. ' + btn('tab','library','View models','border') + '</p>' : '');
  const stale = wfStale() ? `<p class="wf-stale" role="alert">${wfServer() ? 'Changed' : 'Deleted'} on another device.
    Running and saving are paused until you review it. ${wfButton('conflict','Review changes','border')}</p>` : '';
  return `${stale}<div class="wf-bar">
    ${code ? '<h2>Hook JSON</h2>' : `<input type="text" maxlength="80" aria-label="Workflow name" data-wf="name" value="${e(w.name)}">`}
    <div class="wf-switch">${wfButton('visual',icon('workflow') + 'Visual',code ? '' : 'wf-on')}
    ${wfButton('code',icon('code') + 'Code',code ? 'wf-on' : '')}</div>
    </div>
    ${code ? `<textarea spellcheck="false" id="wf-json" aria-label="Hook JSON">${e(wfJSON)}</textarea>`
    : `<div class="wf-canvas"><div class="wf-stack">${wfTrigger(w)}${w.steps.map(wfStep).join('')}
       ${w.steps.length < 8 ? wfButton('add',icon('plus') + 'Add step','border') : ''}
       </div></div>${warning}`}
    <div class="wf-foot">
      ${w.id ? btn('wf-delete',w.id,icon('trash'),'','Delete workflow') : ''}
      ${!code && w.trigger !== 'manual' ? `<label><input type="checkbox" data-wf="enabled" ${w.enabled ? 'checked' : ''}>Run automatically</label>` : ''}
      <span class="spacer"></span>
      ${w.id ? wfButton('run',icon('play') + 'Run','border') : ''}
      ${wfButton('save','Save workflow','primary')}
    </div>`;
}
function wfRunsLabel() {
  const count = wfData().runs.filter(r => r.status === 'approval').length;
  return icon('history') + (count ? 'Review ('+count+')' : 'Runs');
}
function workflowScreen() {
  const {templates,items} = wfData();
  if (!wfDraft) wfSelect(items[0] || templates[0], items.length ? undefined : 0);
  return `<div class="page wf-page">
    <div class="wf-top"><h1>Workflows</h1><span class="spacer"></span>
      ${wfButton('history',wfRunsLabel())}
      ${wfButton('draft',icon('magic') + 'Describe a workflow','border')}
      ${wfButton('new',icon('plus') + 'New','border')}
    </div>
    <div class="wf-body">${wfMenu()}<section id="wf-editor">${wfEditor()}</section></div>
  </div>`;
}

function wfRedraw() {
  $('wf-editor').innerHTML = wfEditor();
}
// Repaint for background changes, keeping the field being edited focused with its caret.
function wfRepaint() {
  const editor = $('wf-editor'), active = document.activeElement;
  const spot = active && editor.contains?.(active) && active.dataset?.wf ? {
    wf:active.dataset.wf, step:active.dataset.step, start:active.selectionStart, end:active.selectionEnd,
  } : null;
  wfRedraw();
  if (!spot) return;
  const field = editor.querySelector?.(`[data-wf="${spot.wf}"]` + (spot.step === undefined ? '' : `[data-step="${spot.step}"]`));
  if (!field) return;
  field.focus();
  if (typeof spot.start === 'number') try { field.setSelectionRange(spot.start, spot.end); } catch {}
}
function wfDefaults(action) {
  switch (action) {
    case 'save': return {action, name:'result.md'};
    case 'prompt': return {action, prompt:''};
    case 'open_app': case 'focus_app': return {action, app:'browser'};
    case 'open_url': return {action, url:''};
    default: return {action};
  }
}
function wfUpdate(target) {
  const {wf: key, step} = target.dataset;
  if (target.id === 'wf-json') wfJSON = target.value;
  else if (key) {
    const value = target.type === 'checkbox' ? target.checked : target.value;
    if (key === 'model') {
      // Re-selecting the current model is not an edit.
      if (value === wfDraft.model) return;
      // An option painted before a model was removed must not become the saved model.
      if (value !== 'auto' && !wfInstalled().includes(value)) {
        toast('That model is no longer installed. Choose Auto or an installed model.');
        return wfRedraw();
      }
    }
    if (key === 'action') wfDraft.steps[step] = wfDefaults(value);
    else (step === undefined ? wfDraft : wfDraft.steps[step])[key] = value;
    if (key === 'trigger') {
      wfDraft.enabled = false;
      if (!value.startsWith('file_')) wfDraft.match = '';
    }
  } else return;
  wfDirty = true;
  if (['action', 'trigger', 'model'].includes(key)) wfRedraw();
}
document.addEventListener('input', ({target}) => {
  if (target.tagName !== 'SELECT') wfUpdate(target);
});
document.addEventListener('change', ({target}) => {
  if (target.id === 'wf-picker') {
    const value = target.value;
    target.value = '';
    if (value) workflowAction('load', value).catch(fail);
  } else if (target.id === 'wf-file') $('wf-input').disabled = !!target.value;
  else if (target.tagName === 'SELECT') wfUpdate(target);
});
// Parse the hook JSON into a draft without changing the editor. Throws if Visual could not show it truthfully.
function wfParseCode() {
  const parsed = JSON.parse(wfJSON);
  const owns = (dict, key) => typeof key === 'string' && Object.prototype.hasOwnProperty.call(dict, key);
  const text = v => v === undefined || typeof v === 'string';
  const stepOk = s => s && typeof s === 'object' && owns(wfActions, s.action) &&
    text(s.name) && text(s.url) && text(s.prompt) &&
    (!['open_app','focus_app'].includes(s.action) || owns(wfApps, s.app));
  if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed) || !owns(wfTriggers, parsed.trigger) ||
      !Array.isArray(parsed.steps) || parsed.steps.length > 8 || !parsed.steps.every(stepOk) ||
      (parsed.enabled !== undefined && typeof parsed.enabled !== 'boolean'))
    throw new Error('Check the trigger, enabled flag, step actions and apps.');
  if (!text(parsed.name) || !text(parsed.match) || !text(parsed.model) || parsed.model === '')
    throw new Error('The name, match and model must be text. Use "auto" or an installed model name.');
  // Never import a saved ID or revision from pasted JSON.
  delete parsed.id;
  delete parsed.revision;
  if (wfDraft.id) {
    parsed.id = wfDraft.id;
    parsed.revision = wfDraft.revision;
  }
  const draft = {...wfNew(), ...parsed};
  if (draft.trigger === 'manual') draft.enabled = false;
  return draft;
}
function wfReadCode() {
  if (wfJSON === null) return;
  wfDraft = wfParseCode();
  wfJSON = null;
  wfRedraw();
}
function wfLocalTemplate(instruction) {
  const text = instruction.toLowerCase().trim().replace(/[.!]$/, '');
  const exact = wfData().templates.find(w => w.name.toLowerCase() === text);
  if (exact) return exact;
  const match = text.match(/^(?:please )?(open|focus|launch) (.+)$/);
  if (!match) return;
  const apps = match[2].split(/(?:,\s*(?:and )?| and | then | & )/).map(word =>
    word.replace(/^(?:(?:open|launch|the|my) )+/, '').replace(/^text editor$/, 'editor').replace(/^device monitor$/, 'monitor'));
  if (apps.length > 8 || apps.some(app => !Object.keys(wfApps).includes(app))) return;
  const action = match[1] === 'focus' ? 'focus_app' : 'open_app';
  return {...wfNew(), name:instruction.slice(0,80), steps:apps.map(app => ({action, app}))};
}
const wfDraftModels = () =>
  (state.inventory.models.length ? wfModels('auto') : '') + '<option value="">Built-in templates</option>';
function wfDescribe() {
  wfDescribeModels = wfModelKey();
  modal('Describe a workflow', `<div class="wf-dialog" data-wf-dialog="${wfMark('describe')}">
    <p>Start with a template or let a local model write the hook. You can edit the steps before saving.</p>
    <textarea rows="3" id="wf-request" maxlength="1600" aria-label="Describe your workflow" placeholder="Open browser and editor"></textarea>
    <select id="wf-model" aria-label="Draft with">${wfDraftModels()}</select>
    <p>Try “Open browser and editor” or “Review on save”. Desktop actions ask for approval each time.</p>
    <p role="alert" id="wf-error"></p>
    <div class="buttons">${wfButton('generate','Create draft','primary')}</div>
  </div>`);
  $('wf-request').focus();
}
async function wfGenerate() {
  const field = $('wf-request'), button = $('wf-generate'), model = $('wf-model').value;
  const prompt = field.value.trim();
  if (!prompt) return field.focus();
  button.disabled = true;
  field.disabled = true;
  $('wf-model').disabled = true;
  button.textContent = 'Drafting…';
  $('wf-error').textContent = '';
  try {
    const rule = model ? (await api('workflow/draft',{prompt,model})).workflow : wfLocalTemplate(prompt);
    if (!rule) throw new Error('Use a template name, request an app by name, or install a local model to write custom hooks.');
    if (field === $('wf-request') && $('modal').open) {
      const draft = {...rule, enabled:false};
      delete draft.id;
      // A model-written draft is unsaved work: replacing it later asks first.
      await wfOpen(draft, undefined, !!model);
    }
  } catch (err) {
    if (field !== $('wf-request') || !$('modal').open) return;
    $('wf-error').textContent = err.message;
    $('wf-model').disabled = false;
    field.disabled = false;
    button.disabled = false;
    button.textContent = 'Create draft';
  }
}
const wfBytes = n => !Number.isFinite(n) ? '' : n < 1024 ? n + ' B'
  : n < 1048576 ? (n / 1024).toFixed(1) + ' KB' : (n / 1048576).toFixed(1) + ' MB';
const wfFilesKey = () => JSON.stringify(state.files.map(f => [f.id, f.name, f.created, f.size]));
// Files with the same name are told apart by date and size, then by ID if still identical.
function wfFileOptions() {
  const count = (list, key) => list.filter(x => x === key).length;
  const names = state.files.map(f => f.name);
  const labels = state.files.map(f => count(names, f.name) < 2 ? f.name : [f.name,
    Number.isFinite(f.created) ? new Date(1000*f.created).toLocaleString() : '', wfBytes(f.size)].filter(Boolean).join(' · '));
  return '<option value="">Use sample text</option>' + state.files.map((f, i) =>
    `<option value="${e(f.id)}">${e(count(labels, labels[i]) < 2 ? labels[i] : labels[i] + ' · ' + String(f.id).slice(0,8))}</option>`).join('');
}
// Choose a file only if it still exists. A missing value would leave the select blank.
function wfPickFile(id) {
  const select = $('wf-file');
  select.value = id && state.files.some(f => f.id === id) ? id : '';
  $('wf-input').disabled = !!select.value;
}
let wfRunTarget;
function wfRunDialog(notice = '', inputs) {
  // Run only the revision shown when this dialog opened, even if the editor reloads meanwhile.
  wfRunTarget = {id:wfDraft.id, revision:wfDraft.revision};
  wfRunFiles = wfFilesKey();
  modal('Run ' + wfDraft.name, `<div class="wf-dialog" data-wf-dialog="${wfMark('run')}">
    ${notice ? `<p role="alert">${e(notice)}</p><ul>${wfSummary(wfDraft).map(line => `<li>${e(line)}</li>`).join('')}</ul>` : ''}
    <p>Run once using a workspace file or sample text. Leave both empty for desktop shortcuts.</p>
    <select id="wf-file" aria-label="Input file">${wfFileOptions()}</select>
    <textarea rows="4" id="wf-input" maxlength="6000" placeholder="Sample text" aria-label="Sample text"></textarea>
    <div class="buttons">${wfButton('start',icon('play')+'Run once','primary')}</div>
  </div>`);
  if (inputs) {
    $('wf-input').value = inputs.input;
    wfPickFile(inputs.file);
  }
}
function wfRunRows() {
  const {runs,warning} = wfData();
  const sort = r => r.status === 'approval' ? 0 : wfLive(r) ? 1 : 2;
  return (warning ? `<p>${e(warning)}</p>` : '') + (runs.length ? [...runs].sort((a,b) => sort(a)-sort(b)).map(r => {
    const step = r.review;
    // The token is issued for this run and this step only.
    const approval = r.status === 'approval' && step && r.token ?
      `<strong>Step ${r.step+1}: ${e(wfActions[step.action])} in the virtual desktop?</strong>
       <bdi dir="ltr">${e(step.url || wfApps[step.app])}</bdi>
       ${btn('wf-approve',r.id+'.'+r.token, 'Allow once','primary')}` : '';
    const result = !r.file_id ? ''
      : r.result_status === 'deleted' ? '<small class="wf-gone">Result unavailable · the saved file was deleted from Data map.</small>'
      : btn('file',r.file_id,icon('file')+'View result','border');
    return `<section class="wf-run"><div class="line"><h3 class="wrap">${e(r.name)}</h3>${status(r)}</div>
      <small>${e(new Date(1000*r.created).toLocaleString())} · ${e(r.source)} · Step ${r.step+1}</small>
      <p>${e(r.message)}</p>${approval}
      ${wfLive(r) ? btn('wf-stop',r.id,approval ? 'Decline' : 'Stop','border') : ''}
      ${result}
      ${r.output ? `<details><summary>Read output</summary><pre>${e(r.output)}</pre></details>` : ''}
    </section>`;
  }).join('') : '<p>Save a workflow, then choose Run to see its progress here.</p>');
}
function workflowSync() {
  const {runs,warning,items} = wfData();
  if (wfDraft && !wfBusy && view === 'workflows' && $('wf-editor')) {
    // The editor is not repainted by polling. Keep it and the menu current.
    const navKey = JSON.stringify(items.map(w => [w.id, w.name, w.enabled, w.revision]));
    if (navKey !== wfNavKey && $('wf-nav')) {
      wfNavKey = navKey;
      $('wf-nav').outerHTML = wfMenu();
    }
    // A model finished installing or was removed: refresh model choices and warnings, keeping the draft.
    // Code shows no model choices; switching back to Visual repaints them.
    if (wfJSON === null && wfModelKey() !== wfShownModels) {
      const picks = $('wf-editor').querySelectorAll?.('select[data-wf="model"]') || [];
      if (![...picks].includes(document.activeElement)) {
        // Keep a user's open picker intact. Repaint the whole editor only
        // if the installation warning also has to be added or removed.
        if (!picks.length || !state.inventory.models.length || wfShownModels === '[]') wfRepaint();
        else {
          for (const select of picks) {
            select.innerHTML = wfModels(wfDraft.model);
            select.value = wfDraft.model;
          }
          wfShownModels = wfModelKey();
        }
      }
    }
    const saved = wfServer();
    if (wfStale()) {
      if (saved && !wfDirty && wfJSON === null) {
        // Nothing local to lose: show the newer version instead of the old one.
        wfSelect(saved, undefined);
        wfRedraw();
        toast('Updated from another device.');
      } else if (!$('wf-editor').querySelector?.('.wf-stale')) wfRedraw();
    }
  }
  const pending = runs.some(r => r.status === 'approval');
  $('workflow-link')?.classList.toggle('wf-pending',pending);
  const button = $('wf-history');
  if (button) button.innerHTML = wfRunsLabel();
  if ($('wf-runs') && $('modal').open) {
    const key = JSON.stringify([runs, warning]);
    if (key !== wfRunKey) {
      wfRunKey = key;
      $('wf-runs').innerHTML = wfRunRows();
    }
  }
  // Keep open dialogs' choices current without losing what the user picked or typed.
  const pick = (select, value) => Array.from(select.options || []).some(o => o.value === value);
  if (wfShowing(wfDialogs.run) && wfFilesKey() !== wfRunFiles) {
    wfRunFiles = wfFilesKey();
    const chosen = $('wf-file').value;
    $('wf-file').innerHTML = wfFileOptions();
    wfPickFile(chosen);
  }
  const drafter = wfShowing(wfDialogs.describe) && $('wf-model');
  if (drafter && !drafter.disabled && wfModelKey() !== wfDescribeModels) {
    wfDescribeModels = wfModelKey();
    const chosen = drafter.value;
    drafter.innerHTML = wfDraftModels();
    if (pick(drafter, chosen)) drafter.value = chosen;
  }
}
function wfHistory() {
  wfRunKey = '';
  modal('Workflow runs','<div class="wf-dialog" id="wf-runs"></div>');
  workflowSync();
}
function wfConfirm(title, description, label, callback) {
  modal(title, `<p>${e(description)}</p><div class="buttons">${btn('close','','Cancel','border')}
    <button id="wf-confirm" class="primary">${e(label)}</button></div>`);
  $('wf-confirm').addEventListener('click',() => {
    close();
    Promise.resolve(callback()).catch(fail);
  },{once:true});
}
// canShow reports whether a run may still open its result dialog, so a late response never
// replaces a dialog the user opened meanwhile.
async function wfCommit(op, body, canShow = () => true) {
  if (wfBusy) return;
  wfBusy = true;
  const editor = $('wf-editor');
  if (editor) editor.inert = true;
  let conflict = false;
  try {
    let result;
    try {
      result = await api('workflow/'+op, body);
    } catch (err) {
      // The server rejects a stale revision. Load the current version before deciding.
      const target = op === 'save' ? body.workflow?.id : body.id;
      if (!['save','run','delete'].includes(op) || !target || target !== wfDraft?.id) throw err;
      await refresh(true);
      if (!wfStale()) throw err;
      conflict = true;
      return;
    }
    if (op === 'save') {
      wfSelect(result.workflow);
      toast('Workflow saved.');
    }
    if (op === 'delete') wfDraft = undefined;
    if (op === 'run') {
      if (canShow()) wfHistory();
      else toast('Workflow started. Open Runs to follow it.');
    }
    if (result?.committed) toast('Stopped. A desktop action had already been sent and may still open.');
    await refresh(true);
  } finally {
    wfBusy = false;
    if (editor) editor.inert = false;
    if (conflict) {
      wfRedraw();
      if (canShow()) wfConflict();
      else toast('Nothing ran. This workflow changed on another device. Review the changes in the editor.');
    }
  }
}
function wfStaleGuard() {
  if (!wfStale()) return false;
  wfConflict();
  return true;
}
async function workflowAction(action, id) {
  if (wfBusy) return;
  const {items,templates} = wfData();
  if (action === 'new') return wfOpen(wfNew());
  if (action === 'load') {
    const i = id.startsWith('t') ? Number(id.slice(1)) : undefined;
    return wfOpen(i === undefined ? items.find(w => w.id === id) : templates[i], i);
  }
  if (action === 'draft') return wfDescribe();
  if (action === 'generate') return wfGenerate();
  if (action === 'history') return wfHistory();
  if (action === 'inbox') return wfInbox();
  if (action === 'inbox-send') return wfInboxSend();
  if (action === 'approve') {
    // Bind approval to the action displayed, even if another client has moved to the next step.
    const [key,token] = id.split('.');
    return wfCommit('approve', {id:key, token});
  }
  if (action === 'stop') return wfCommit('stop',{id});
  if (action === 'conflict') return wfConflict();
  if (action === 'reload') {
    const saved = wfServer();
    close();
    if (!saved) return;
    wfSelect(saved, undefined);
    return render(true);
  }
  if (action === 'copy') {
    close();
    wfReadCode();
    const {id:ignored, revision:old, ...definition} = wfDraft;
    const name = (definition.name.length > 73 ? definition.name.slice(0,73) : definition.name) + ' (copy)';
    // A copy starts disabled so it cannot react to events before review.
    return wfCommit('save',{workflow:{...definition, name, enabled:false}});
  }
  if (action === 'code') {
    const {id:ignored, revision:old, ...definition} = wfDraft;
    if (wfJSON === null) wfJSON = JSON.stringify(definition,null,2);
    return wfRedraw();
  }
  if (action === 'visual') return wfReadCode();
  if (action === 'delete') {
    if (wfStaleGuard()) return;
    const body = {id};
    if (wfDraft?.id === id && wfDraft.revision !== undefined) body.revision = wfDraft.revision;
    return wfConfirm('Delete this workflow?', 'This stops its active runs and removes its history.',
      'Delete', () => wfCommit('delete',body));
  }
  if (action === 'save') {
    wfReadCode();
    if (wfStaleGuard()) return;
    if (!wfDraft.steps.length) return toast('Add at least one step.');
    const save = () => wfCommit('save',{workflow:wfDraft});
    if (wfDraft.enabled) return wfConfirm('Enable automatic runs?',
      'Matching events will run the saved steps while the workspace is open. Each desktop action still requires approval.',
      'Save and enable', save);
    return save();
  }
  if (action === 'run') {
    if (wfStaleGuard()) return;
    if (wfDirty) return toast('Save your changes before running.');
    // The revision makes the server refuse a run of steps this client has not shown.
    if (wfDraft.steps.every(wfDesktopStep))
      return wfCommit('run',{id:wfDraft.id, revision:wfDraft.revision}, () => !$('modal').open);
    return wfRunDialog();
  }
  if (action === 'start') {
    if (wfStaleGuard()) return;
    const inputs = {file:$('wf-file').value, input:$('wf-input').value}, target = wfRunTarget;
    if (target && (target.id !== wfDraft.id || target.revision !== wfDraft.revision)) {
      // The editor reloaded a newer revision while this dialog was open. Show it before running.
      if (target.id !== wfDraft.id || wfDirty) {
        close();
        return toast('Nothing ran. The workflow changed. Choose Run again.');
      }
      return wfRunDialog('Nothing ran. This workflow was updated on another device after you opened this dialog. ' +
        'Check the current steps, then choose Run once again.', inputs);
    }
    const body = {id:wfDraft.id, revision:wfDraft.revision};
    if (inputs.file) body.file_id = inputs.file;
    else body.input = inputs.input;
    const token = wfDialogs.run;
    return wfCommit('run', body, () => wfShowing(token));
  }
  if (action === 'add') return modal('Add a step', '<p>Each step receives the previous result.</p><div class="panel">' +
    Object.entries(wfActions).map(([key,title]) => btn('wf-append',key,icon(wfGlyphs[key])+title,'row')).join('') + '</div>');
  const steps = wfDraft.steps, i = Number(id);
  if (action === 'append') {
    close();
    if (steps.length >= 8) return;
    steps.push(wfDefaults(id));
  } else if (action === 'remove') steps.splice(i,1);
  else if (action === 'up' || action === 'down') {
    const j = action === 'up' ? i-1 : i+1;
    if (!steps[i] || !steps[j]) return;
    [steps[i],steps[j]] = [steps[j],steps[i]];
  } else return;
  wfDirty = true;
  wfRedraw();
  if (action === 'append') $('wf-editor').querySelector('.wf-node:last-of-type')?.scrollIntoView({block:'nearest'});
}
