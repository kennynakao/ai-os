"""The workflow editor's model picker never silently changes or offers stale models."""

from pathlib import Path
import shutil
import subprocess
import unittest


class WorkflowModelPickerTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which("node"), "Node is optional")
    def test_model_picker(self):
        result = subprocess.run(["node", "-e", CLIENT], check=True, text=True, stdout=subprocess.PIPE,
                                timeout=15, cwd=Path(__file__).resolve().parents[1] / "web")
        self.assertIn("model picker assertions complete", result.stdout)


CLIENT = r"""
const fs = require('node:fs'), vm = require('node:vm'), assert = require('node:assert/strict');
const elements = {}, handlers = {}, toasts = [];
const selects = [];
const $ = id => elements[id] ??= {
  id, dataset:{}, focus(){}, querySelector(){}, classList:{toggle(){}}, addEventListener(type, fn){this[type] = fn},
};
$('wf-editor').querySelectorAll = sel => sel === 'select[data-wf="model"]' ? selects : [];
const key = 'd'.repeat(32);
const saved = {id:key, revision:1, name:'Summaries', enabled:false, trigger:'manual', match:'',
  model:'small:1b', steps:[{action:'summarize'},{action:'prompt',prompt:'Shorter'}]};
const state = {
  files:[], inventory:{models:[{name:'small:1b'},{name:'big:7b'}]},
  workflows:{items:[saved], templates:[], runs:[], desktop:true, folder:'/inbox'},
};
const box = {
  TextDecoder, state, $, view:'workflows', icon:g=>'['+g+']',
  btn:(cmd,id,text)=>'<button data-id="'+id+'">'+text+'</button>',
  e:v=>String(v ?? '').replaceAll('<','&lt;').replaceAll('>','&gt;').replaceAll('"','&quot;'),
  api:async () => ({}),
  document:{addEventListener:(type,fn)=>handlers[type]=fn, activeElement:null},
  close(){ $('modal').open=false }, modal(title, html){ $('modal').open=true; $('inside').innerHTML=html },
  toast(m){ toasts.push(m) }, render(){}, refresh(){}, active:()=>true, status:()=>'', fail:e=>{throw e},
};
vm.createContext(box);
const run = code => vm.runInContext(code, box);
run(fs.readFileSync('workflows.js','utf8'));
const pick = value => handlers.change({target:{tagName:'SELECT', dataset:{wf:'model'}, value}});
(async()=>{
  box.workflowScreen();
  assert.equal(run('wfDraft.model'), 'small:1b');
  assert(box.wfEditor().includes('all AI steps'));

  // Re-selecting the current model is not an edit.
  pick('small:1b');
  assert.equal(run('wfDirty'), false);

  // The installed list changes while the editor stays open: the visible
  // options refresh in place without changing the draft or marking it dirty.
  const select = {innerHTML:'', value:'small:1b'};
  selects.push(select);
  state.inventory.models = [{name:'big:7b'}, {name:'new:3b'}];
  box.workflowSync();
  assert(select.innerHTML.includes('small:1b · unavailable'));
  assert(select.innerHTML.includes('new:3b'));
  assert.equal(select.value, 'small:1b');
  assert.equal(run('wfDraft.model'), 'small:1b');
  assert.equal(run('wfDirty'), false);

  // A focused picker is left alone until it loses focus.
  state.inventory.models = [{name:'big:7b'}];
  box.document.activeElement = select;
  const before = select.innerHTML;
  box.workflowSync();
  assert.equal(select.innerHTML, before);
  box.document.activeElement = null;
  box.workflowSync();
  assert(!select.innerHTML.includes('new:3b'));

  // A stale option for a removed model is refused.
  pick('new:3b');
  assert.equal(run('wfDraft.model'), 'small:1b');
  assert.equal(run('wfDirty'), false);
  assert(toasts.some(t => t.includes('no longer installed')));

  // Installed models and Auto can still be chosen.
  pick('big:7b');
  assert.equal(run('wfDraft.model'), 'big:7b');
  assert.equal(run('wfDirty'), true);
  pick('auto');
  assert.equal(run('wfDraft.model'), 'auto');

  // A model literally named auto cannot shadow the Auto choice.
  state.inventory.models = [{name:'auto'}];
  assert.equal((box.wfModels('auto').match(/value="auto"/g) || []).length, 1);
  assert(box.wfModels('auto').includes('Auto · on device'));
  console.log("model picker assertions complete");
})().catch(e=>{console.error(e);process.exitCode=1});
"""
