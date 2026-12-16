"""Run the visual editor and generated hooks against a sandboxed client state."""

from pathlib import Path
import shutil
import subprocess
import unittest


class WorkflowUITests(unittest.TestCase):
    @unittest.skipUnless(shutil.which("node"), "Node is optional")
    def test_visual_editor(self):
        subprocess.run(["node", "-e", CLIENT], check=True, timeout=15,
                       cwd=Path(__file__).resolve().parents[1] / "web")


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
  state, $, view:'workflows', icon:g=>'['+g+']',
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
})().catch(e=>{console.error(e);process.exitCode=1});
"""
