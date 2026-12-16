"""Run the visual editor and generated hooks against a sandboxed client state."""

from pathlib import Path
import shutil
import subprocess
import unittest


class WorkflowUITests(unittest.TestCase):
    @unittest.skipUnless(shutil.which("node"), "Node is optional")
    def test_visual_editor(self):
        result = subprocess.run(["node", "-e", CLIENT], check=True, text=True, stdout=subprocess.PIPE, timeout=15,
                                cwd=Path(__file__).resolve().parents[1] / "web")
        self.assertIn("client assertions complete", result.stdout)

    @unittest.skipUnless(shutil.which("node"), "Node is optional")
    def test_dialogs_follow_background_changes(self):
        result = subprocess.run(["node", "-e", BACKGROUND], text=True, capture_output=True, timeout=15,
                                cwd=Path(__file__).resolve().parents[1] / "web")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("background assertions complete", result.stdout)


CLIENT = r"""
const fs = require('node:fs'), vm = require('node:vm'), assert = require('node:assert/strict');
const elements = {}, handlers = {}, calls = [];
const $ = id => elements[id] ??= {
  id, dataset:{}, focus(){}, querySelector(){}, classList:{toggle(){}}, addEventListener(type, fn){this[type] = fn},
};
const template = {
  name:'Review on save', enabled:false, trigger:'file_saved', match:'*.js', model:'auto',
  steps:[{action:'review'},{action:'save',name:'review.md'}]
};
const state = {
  files:[], inventory:{models:[]},
  workflows:{items:[], templates:[template], runs:[], desktop:true, folder:'/home/ai/Workflows/Inbox'}
};
const box = {
  TextDecoder, state, $, view:'workflows', icon:g=>'['+g+']',
  btn:(cmd,id,text)=>'<button data-id="'+id+'">'+text+'</button>',
  e:v=>String(v ?? '').replaceAll('<','&lt;').replaceAll('>','&gt;').replaceAll('"','&quot;'),
  api:async (name,payload)=>{
    calls.push([name,JSON.parse(JSON.stringify(payload))]);
    if (name==='workflow/save') return {workflow:{...payload.workflow,id:'a'.repeat(32)}};
    if (name==='workflow/draft') return {workflow:{...template,id:'b'.repeat(32),enabled:true}};
    return {};
  },
  document:{addEventListener:(type,fn)=>handlers[type]=fn},
  close(){ $('modal').open=false }, modal(title, html){ $('modal').open=true; $('inside').innerHTML=html },
  toast(){}, render(){}, refresh(){}, active:()=>true, status:()=>'', fail:e=>{throw e},
};
vm.createContext(box);
const run = code => vm.runInContext(code, box);
run(fs.readFileSync('workflows.js','utf8'));
const act = box.workflowAction;
const check = (expr,expected) => assert.deepEqual(JSON.parse(JSON.stringify(run(expr))),expected);
const input = (dataset,value,id) => handlers.input({target:{dataset,value,id}});
(async()=>{
  const screen = box.workflowScreen();
  for (const label of ['File saved','Local code review','Save result','*.js','/home/ai/Workflows/Inbox'])
    assert(screen.includes(label));
  input({wf:'match'},'*.py');
  assert.equal(template.match,'*.js');
  await act('append','open_app');
  handlers.change({target:{tagName:'SELECT',dataset:{wf:'app',step:2},value:'editor'}});
  await act('up','2');
  check('wfDraft.steps[1]',{action:'open_app',app:'editor'});
  await act('down','1');
  await act('remove','2');
  await act('code');
  const hook = JSON.parse(run('wfJSON'));
  assert.equal(hook.match,'*.py');
  input({},'{','wf-json');
  await assert.rejects(act('save'));
  assert.equal(calls.length,0);
  input({},JSON.stringify({...hook,id:'forged',name:'<img onerror=bad>'}),'wf-json');
  await act('visual');
  assert(!box.wfEditor().includes('<img'));
  await act('save');
  assert.equal(calls[0][0],'workflow/save');
  assert.equal(calls[0][1].workflow.id,undefined);
  check('wfDraft.id','a'.repeat(32));
  assert.equal(box.wfLocalTemplate('Open the browser and text editor.').steps[1].app,'editor');
  assert.equal(box.wfLocalTemplate('Open unlisted app'),undefined);
  assert.equal(box.wfLocalTemplate('Open the browser and delete my files'),undefined);
  await act('draft');
  $('wf-model').value='';
  $('wf-request').value='Open browser and editor';
  await act('generate');
  check('wfDraft.steps.map(step=>step.app)',['browser','editor']);
  assert.equal(calls.length,1);
  await act('draft');
  $('wf-model').value='local-model';
  $('wf-request').value='Review all saved code';
  await act('generate');
  assert.deepEqual(calls[1],['workflow/draft',{model:'local-model',prompt:'Review all saved code'}]);
  check('wfDraft.enabled',false);
  assert.equal(run('wfDraft.id'),undefined);
  state.workflows.runs.push({id:'run',token:'first',status:'approval',step:0,created:100,
    name:'<script>',source:'<file>',review:{action:'open_url',url:'https://example.org/<img>'}});
  await act('history');
  const rows = $('wf-runs').innerHTML;
  assert(rows.includes('run.first') && rows.includes('Allow once'));
  assert(!rows.includes('<img>') && !rows.includes('<script>'));
  state.workflows.runs[0].token='second';
  await act('approve','run.first');
  assert.deepEqual(calls[2],['workflow/approve',{id:'run',token:'first'}]);
  box.workflowSync();
  assert($('wf-runs').innerHTML.includes('run.second'));

  // Another device changed a saved workflow that this client has open.
  const key = 'c'.repeat(32);
  const saved = rev => ({id:key, revision:rev, name:'Copy file', enabled:false, trigger:'manual', match:'',
    model:'auto', steps:[{action:'summarize'},{action:'save', name: rev === 1 ? 'copy.md' : 'new-target.md'}]});
  state.workflows.items = [saved(1)];
  $('modal').open = false;
  await act('load', key);
  // The open draft was written by a model, so replacing it asks first.
  assert.equal(run('wfDraft.id'), undefined);
  assert($('inside').innerHTML.includes('Discard'));
  $('wf-confirm').click();
  check('wfDraft.revision', 1);
  state.workflows.items = [saved(2)];
  box.workflowSync();
  check('[wfDraft.revision, wfDraft.steps[1].name]', [2, 'new-target.md']);
  assert($('wf-editor').innerHTML.includes('new-target.md'));

  // With unsaved edits the client must not save, run or delete until reviewed.
  input({wf:'name'}, 'Older rename');
  state.workflows.items = [{...saved(2), revision:3, name:'Newest'}];
  box.workflowSync();
  assert($('wf-editor').innerHTML.includes('wf-stale'));
  const before = calls.length;
  for (const op of ['save','run','delete']) {
    $('inside').innerHTML = '';
    await act(op, key);
    assert($('inside').innerHTML.includes('Save mine as a copy'), op);
    assert($('inside').innerHTML.includes('Newest') && $('inside').innerHTML.includes('Older rename'));
  }
  assert.equal(calls.length, before);
  await act('copy');
  assert.equal(calls.length, before + 1);
  const copy = calls.at(-1)[1].workflow;
  assert.equal(calls.at(-1)[0], 'workflow/save');
  assert.equal(copy.id, undefined);
  assert.equal(copy.revision, undefined);
  assert.equal(copy.enabled, false);
  assert.equal(copy.name, 'Older rename (copy)');

  // Reload shows the saved version. Runs carry the revision this client displayed.
  state.workflows.items = [{...saved(2), revision:3, name:'Newest'}];
  run('wfDraft = {...wfDraft, id:"' + key + '", revision:3}; wfDirty = false');
  await act('reload');
  check('[wfDraft.name, wfDraft.revision]', ['Newest', 3]);
  await act('run');
  $('wf-file').value = '';
  $('wf-input').value = 'sample';
  state.workflows.items = [{...saved(2), revision:4}];
  await act('start');
  assert.equal(calls.length, before + 1, 'stale run dialog must not start a run');
  state.workflows.items = [{...saved(2), revision:3, name:'Newest'}];
  await act('start');
  assert.deepEqual(calls.at(-1), ['workflow/run', {id:key, revision:3, input:'sample'}]);

  // Deleted results and runs waiting for the model are explained and stoppable.
  state.workflows.runs = [
    {id:'r1', status:'done', step:1, created:1, name:'n', source:'s', message:'Saved', file_id:'f'.repeat(32), result_status:'deleted'},
    {id:'r2', status:'retry', step:0, created:2, name:'n', source:'s', message:'Waiting'},
  ];
  run('wfRunKey = ""');
  $('modal').open = true;
  $('wf-runs').innerHTML = '';
  box.workflowSync();
  const html = $('wf-runs').innerHTML;
  assert(html.includes('Result unavailable') && !html.includes('View result'));
  assert(html.includes('Stop'));
  // The same file must start at most one submission while an asynchronous read is pending.
  await act('inbox');
  assert($('inside').innerHTML.includes('id="wf-inbox-send"'));
  const picker = $('wf-inbox-file'), send = $('wf-inbox-send');
  const start = calls.length;
  picker.files = [{name:'code.js', size:1, arrayBuffer:async () => new Uint8Array([255])}];
  await act('inbox-send');
  assert($('wf-inbox-error').textContent.includes('UTF-8'));
  assert.equal(calls.length, start);
  assert(!picker.disabled && !send.disabled);
  picker.files = [{name:'code.js', size:2, arrayBuffer:async () => new Uint8Array([97,98])}];
  const originalApi = box.api;
  box.api = async (...args) => {
    await originalApi(...args);
    return {matched:1, message:'Sent'};
  };
  await Promise.all([act('inbox-send'), act('inbox-send')]);
  assert.equal(calls.length, start+1);
  assert.deepEqual(calls.at(-1), ['workflow/inbox', {name:'code.js',content:'ab'}]);
  assert($('inside').innerHTML.includes('wf-runs'));
  console.log("client assertions complete");
})().catch(e=>{console.error(e);process.exitCode=1});
"""

# Revisions, files and models that change while a dialog is open, and late run responses.
BACKGROUND = r"""
const fs = require('node:fs'), vm = require('node:vm'), assert = require('node:assert/strict');
const elements = {}, handlers = {}, calls = [];
const $ = id => elements[id] ??= {
  id, dataset:{}, focus(){}, querySelector(){}, classList:{toggle(){}}, addEventListener(type, fn){this[type] = fn},
};
const key = 'd'.repeat(32), fileA = 'a'.repeat(32), fileB = 'b'.repeat(32);
const summarize = name => [{action:'summarize'},{action:'save',name}];
const rule = (revision, steps) => ({id:key, revision, name:'Summarize', enabled:false, trigger:'manual', model:'auto', steps});
const state = {
  files:[{id:fileA, name:'notes.md', created:0, size:10}], inventory:{models:[]},
  workflows:{items:[rule(1, summarize('out.md'))], templates:[], runs:[], desktop:true, folder:'/home/ai/Workflows/Inbox'}
};
let gate = null;
const box = {
  TextDecoder, state, $, view:'workflows', icon:g=>'['+g+']',
  btn:(cmd,id,text)=>'<button data-id="'+id+'">'+text+'</button>',
  e:v=>String(v ?? '').replaceAll('<','&lt;').replaceAll('>','&gt;').replaceAll('"','&quot;'),
  api:async (name,payload)=>{ calls.push([name,JSON.parse(JSON.stringify(payload))]); if (gate) await gate; return {}; },
  document:{addEventListener:(type,fn)=>handlers[type]=fn},
  close(){ $('modal').open=false }, modal(title, html){ $('modal').open=true; $('inside').innerHTML=html },
  toast(){}, render(){}, refresh(){}, active:()=>true, status:()=>'', fail:e=>{throw e},
};
vm.createContext(box);
const run = code => vm.runInContext(code, box);
run(fs.readFileSync('workflows.js','utf8'));
const act = box.workflowAction;
const input = (dataset,value,id) => handlers.input({target:{dataset,value,id}});
(async()=>{
  box.workflowScreen();
  box.wfRedraw();
  box.workflowSync();

  // A newer revision arrives while Run is open: nothing runs, the new steps are shown, the inputs stay.
  await act('run');
  $('wf-file').value = '';
  $('wf-input').value = 'my sample';
  state.workflows.items = [rule(2, summarize('out2.md'))];
  box.workflowSync();
  await act('start');
  assert.equal(calls.length, 0);
  assert($('inside').innerHTML.includes('updated on another device') && $('inside').innerHTML.includes('out2.md'));
  assert.equal($('wf-input').value, 'my sample');
  await act('start');
  assert.deepEqual(calls.at(-1), ['workflow/run', {id:key, revision:2, input:'my sample'}]);
  assert($('inside').innerHTML.includes('wf-runs'), 'A run started from a visible dialog shows its progress');

  // The file list follows the workspace and keeps the chosen file while it exists.
  await act('run');
  $('wf-file').value = fileA;
  state.files = [...state.files, {id:fileB, name:'new.md', created:0, size:5}];
  box.workflowSync();
  assert($('wf-file').innerHTML.includes('new.md'));
  assert.equal($('wf-file').value, fileA);
  assert.equal($('wf-input').disabled, true);
  state.files = [state.files[1]];
  box.workflowSync();
  assert.equal($('wf-file').value, '');
  assert.equal($('wf-input').disabled, false);

  // Describe offers a model installed while it is open.
  await act('draft');
  state.inventory.models = [{name:'fresh:1b'}];
  box.workflowSync();
  assert($('wf-model').innerHTML.includes('fresh:1b'));
  assert($('wf-editor').innerHTML.includes('fresh:1b'));

  // A desktop-only run that completes after another dialog opened leaves that dialog alone.
  state.workflows.items = [rule(3, [{action:'open_app', app:'browser'}])];
  box.workflowSync();
  assert.equal(run('wfDraft.revision'), 3);
  box.close();
  let release;
  gate = new Promise(resolve => release = resolve);
  const pending = act('run');
  box.modal('Other', 'Other work');
  release();
  await pending;
  gate = null;
  assert.equal(calls.at(-1)[0], 'workflow/run');
  assert.equal($('inside').innerHTML, 'Other work');
  box.close();
  await act('run');
  assert($('inside').innerHTML.includes('wf-runs'));

  // Code accepts a model that is not installed, but not values Visual would show as something else.
  await act('code');
  input({}, JSON.stringify({name:'x', trigger:'manual', model:'missing:1b', steps:[{action:'summarize'}]}), 'wf-json');
  await act('visual');
  assert($('wf-editor').innerHTML.includes('missing:1b · unavailable'));
  await act('code');
  for (const bad of [{model:''}, {model:7}, {name:{}}, {steps:[{action:'prompt', prompt:5}]},
                     {steps:[{action:'focus_app', app:'terminal'}]}]) {
    input({}, JSON.stringify({name:'x', trigger:'manual', model:'auto', steps:[{action:'summarize'}], ...bad}), 'wf-json');
    await assert.rejects(act('visual'), err => /Check the|must be text/.test(err.message), JSON.stringify(bad));
    assert.equal(typeof run('wfJSON'), 'string');
  }
  // Review changes reports broken JSON instead of showing an older visual draft as the user's version.
  input({}, '{', 'wf-json');
  state.workflows.items = [rule(4, summarize('out4.md'))];
  box.workflowSync();
  await act('conflict');
  assert($('inside').innerHTML.includes('Hook JSON has errors'));
  assert($('inside').innerHTML.includes('out4.md'));
  console.log("background assertions complete");
})().catch(e=>{console.error(e);process.exitCode=1});
"""
