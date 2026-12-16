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
let wfDraft, wfTemplate, wfJSON = null, wfDirty = false, wfBusy = false, wfRunKey = '';

function wfSelect(source, template) {
  wfDraft = JSON.parse(JSON.stringify(source || wfNew()));
  wfTemplate = template;
  wfJSON = null;
  wfDirty = false;
}
function wfOpen(source, template) {
  if (wfDirty) return wfConfirm('Discard unsaved changes?', 'Opening another workflow will replace this draft.',
    'Discard', () => { wfDirty = false; return wfOpen(source, template); });
  wfSelect(source, template);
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
function wfModels(selected) {
  const models = new Map([['auto','Auto · on device']]);
  for (const {name} of state.inventory.models) models.set(name, name);
  if (selected && !models.has(selected)) models.set(selected, selected + ' · unavailable');
  return wfOptions(Object.fromEntries(models), selected);
}
function wfMenu() {
  const {items, templates} = wfData();
  const row = (w, key, on) => btn('wf-load', key,
    icon(w.id ? 'workflow' : wfGlyphs[w.steps[0]?.action] || 'workflow') + `<span class="cut">${e(w.name)}</span>` +
    (w.id && w.enabled ? '<i title="Enabled"></i>' : ''), on ? 'wf-current' : '');
  return `<div class="wf-menu">
    ${items.length ? '<h3>Saved</h3>' + items.map(w => row(w, w.id, wfDraft.id === w.id)).join('') : ''}
    <h3>Templates</h3>${templates.map((w, i) => row(w, 't' + i, wfTemplate === i)).join('')}
    </div>
    <select aria-label="Choose workflow or template" id="wf-picker"><option value="">Workflows &amp; templates</option>
      ${items.map(w => `<option value="${e(w.id)}">${e(w.name)}</option>`).join('')}
      ${templates.map((w,i) => `<option value="t${i}">${e(w.name)}</option>`).join('')}
    </select>`;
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
    </div><small class="wf-path">${e(hint)}</small>`);
}
function wfStep(step, i) {
  const {action} = step, w = wfDraft;
  const field = (key, label, placeholder, max) =>
    `<input type="text" data-wf="${key}" data-step="${i}" maxlength="${max}" aria-label="${label}" placeholder="${placeholder}" value="${e(step[key])}">`;
  const detail = wfModelStep(step) ? `<select aria-label="Local model for this workflow" data-wf="model">${wfModels(w.model)}</select>`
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
  const warning = (w.steps.some(wfDesktopStep) && !wfData().desktop
    ? '<p>Open the virtual desktop to use browser and app actions.</p>' : '') +
    (w.steps.some(wfModelStep) && !state.inventory.models.length
      ? '<p>Install a local model to run this workflow. ' + btn('tab','library','View models','border') + '</p>' : '');
  return `<div class="wf-bar">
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
function wfReadCode() {
  if (wfJSON === null) return;
  const parsed = JSON.parse(wfJSON);
  const owns = (dict, key) => typeof key === 'string' && Object.prototype.hasOwnProperty.call(dict, key);
  if (!parsed || !owns(wfTriggers, parsed.trigger) || !Array.isArray(parsed.steps) ||
      parsed.steps.length > 8 || parsed.steps.some(s => !s || !owns(wfActions, s.action)) ||
      (parsed.enabled !== undefined && typeof parsed.enabled !== 'boolean'))
    throw new Error('Check the trigger, enabled flag and step actions.');
  // Never import a saved ID from pasted JSON.
  delete parsed.id;
  if (wfDraft.id) parsed.id = wfDraft.id;
  wfDraft = {...wfNew(), ...parsed};
  if (wfDraft.trigger === 'manual') wfDraft.enabled = false;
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
function wfDescribe() {
  modal('Describe a workflow', `<div class="wf-dialog">
    <p>Start with a template or let a local model write the hook. You can edit the steps before saving.</p>
    <textarea rows="3" id="wf-request" maxlength="1600" aria-label="Describe your workflow" placeholder="Open browser and editor"></textarea>
    <select id="wf-model" aria-label="Draft with">${state.inventory.models.length ? wfModels('auto') : ''}
      <option value="">Built-in templates</option></select>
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
      await wfOpen(draft);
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
function wfRunDialog() {
  modal('Run ' + wfDraft.name, `<div class="wf-dialog">
    <p>Run once using a workspace file or sample text. Leave both empty for desktop shortcuts.</p>
    <select id="wf-file" aria-label="Input file"><option value="">Use sample text</option>
      ${state.files.map(f => `<option value="${e(f.id)}">${e(f.name)}</option>`).join('')}
    </select>
    <textarea rows="4" id="wf-input" maxlength="6000" placeholder="Sample text" aria-label="Sample text"></textarea>
    <div class="buttons">${wfButton('start',icon('play')+'Run once','primary')}</div>
  </div>`);
}
function wfRunRows() {
  const {runs,warning} = wfData();
  const sort = r => r.status === 'approval' ? 0 : active(r) ? 1 : 2;
  return (warning ? `<p>${e(warning)}</p>` : '') + (runs.length ? [...runs].sort((a,b) => sort(a)-sort(b)).map(r => {
    const step = r.review;
    const approval = r.status === 'approval' && step && r.token ?
      `<strong>${e(wfActions[step.action])} in the virtual desktop?</strong>
       <bdi dir="ltr">${e(step.url || wfApps[step.app])}</bdi>
       ${btn('wf-approve',r.id+'.'+r.token, 'Allow once','primary')}` : '';
    return `<section class="wf-run"><div class="line"><h3 class="wrap">${e(r.name)}</h3>${status(r)}</div>
      <small>${e(new Date(1000*r.created).toLocaleString())} · ${e(r.source)} · Step ${r.step+1}</small>
      <p>${e(r.message)}</p>${approval}
      ${active(r) ? btn('wf-stop',r.id,approval ? 'Decline' : 'Stop','border') : ''}
      ${r.file_id ? btn('file',r.file_id,icon('file')+'View result','border') : ''}
      ${r.output ? `<details><summary>Read output</summary><pre>${e(r.output)}</pre></details>` : ''}
    </section>`;
  }).join('') : '<p>Save a workflow, then choose Run to see its progress here.</p>');
}
function workflowSync() {
  const {runs,warning} = wfData();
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
async function wfCommit(op, body) {
  if (wfBusy) return;
  wfBusy = true;
  const editor = $('wf-editor');
  if (editor) editor.inert = true;
  try {
    const result = await api('workflow/'+op, body);
    if (op === 'save') {
      wfSelect(result.workflow);
      toast('Workflow saved.');
    }
    if (op === 'delete') wfDraft = undefined;
    if (op === 'run') wfHistory();
    await refresh(true);
  } finally {
    wfBusy = false;
    if (editor) editor.inert = false;
  }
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
  if (action === 'approve') {
    // Bind approval to the action displayed, even if another client has moved to the next step.
    const [key,token] = id.split('.');
    return wfCommit('approve', {id:key, token});
  }
  if (action === 'stop') return wfCommit('stop',{id});
  if (action === 'code') {
    const {id:ignored, ...definition} = wfDraft;
    if (wfJSON === null) wfJSON = JSON.stringify(definition,null,2);
    return wfRedraw();
  }
  if (action === 'visual') return wfReadCode();
  if (action === 'delete') return wfConfirm('Delete this workflow?', 'This stops its active runs and removes its history.',
    'Delete', () => wfCommit('delete',{id}));
  if (action === 'save') {
    wfReadCode();
    if (!wfDraft.steps.length) return toast('Add at least one step.');
    const save = () => wfCommit('save',{workflow:wfDraft});
    if (wfDraft.enabled) return wfConfirm('Enable automatic runs?',
      'Matching events will run the saved steps while the workspace is open. Each desktop action still requires approval.',
      'Save and enable', save);
    return save();
  }
  if (action === 'run') {
    if (wfDirty) return toast('Save your changes before running.');
    if (wfDraft.steps.every(wfDesktopStep)) return wfCommit('run',{id:wfDraft.id});
    return wfRunDialog();
  }
  if (action === 'start') {
    const body = {id:wfDraft.id};
    if ($('wf-file').value) body.file_id = $('wf-file').value;
    else body.input = $('wf-input').value;
    return wfCommit('run',body);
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
