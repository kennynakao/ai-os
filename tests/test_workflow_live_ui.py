"""Exercise workflow decisions across model installs, unsaved drafts and newer revisions."""
from pathlib import Path
import shutil
import subprocess
import unittest


@unittest.skipUnless(shutil.which('node'), "Node is optional")
class WorkflowLiveUITests(unittest.TestCase):
    def run_case(self, body):
        client = PRELUDE + body + "\nconsole.log('ok'); })().catch(e => { console.error(e); process.exitCode = 1; });"
        res = subprocess.run(["node","-e",client], text=True, capture_output=True, timeout=15,
                             cwd=Path(__file__).resolve().parents[1]/"web")
        self.assertEqual(res.returncode,0,res.stderr)
        self.assertEqual(res.stdout.strip(),"ok")

    def test_new_model_in_open_editor(self):
        self.run_case("""
  assert($('wf-editor').innerHTML.includes('Install a local model'));
  input({wf:'name'}, 'keep my draft');
  state.inventory.models = [{name:'newly-installed:1b'}];
  box.workflowSync();
  assert($('wf-editor').innerHTML.includes('newly-installed:1b'),
         'Editor model selector did not pick up a completed download');
  assert(!$('wf-editor').innerHTML.includes('Install a local model'));
  assert.equal(run('wfDraft.name'), 'keep my draft');
""")

    def test_conflict_dialog_includes_changed_instruction_tail(self):
        self.run_case("""
  input({wf:'prompt',step:0}, prefix+'my unique tail');
  state.workflows.items = [rule(2, prefix+'their unique tail')];
  box.workflowSync();
  await act('conflict');
  const html=$('inside').innerHTML;
  assert(html.includes('my unique tail') && html.includes('their unique tail'),
         'Conflict review hid a difference in the last part of the prompt');
""")

    def test_conflict_dialog_uses_current_hook_json(self):
        self.run_case("""
  await act('code');
  input({}, JSON.stringify({...rule(1, 'my edited JSON step'),name:'my JSON name'}), 'wf-json');
  state.workflows.items = [rule(2, 'remote prompt')];
  box.workflowSync();
  await act('conflict');
  const html=$('inside').innerHTML;
  assert(html.includes('my JSON name') && html.includes('my edited JSON step') && html.includes('remote prompt'),
         'Review changes used outdated visual fields instead of the JSON in the editor');
""")

    def test_model_generated_draft_requires_discard_confirmation(self):
        self.run_case("""
  await act('draft');
  $('wf-model').value = 'auto';
  $('wf-request').value = 'Generate my workflow';
  await act('generate');
  assert.equal(run('wfDraft.name'), 'Custom draft');
  await act('new');
  assert.equal(run('wfDraft.name'),'Custom draft','Opening New discarded a generated draft without confirmation');
  assert($('modal').open && $('inside').innerHTML.includes('Discard'));
""")


PRELUDE = r"""
const fs = require('node:fs'), vm = require('node:vm'), assert = require('node:assert/strict');
const elements = {}, handlers = {};
const $ = id => elements[id] ??= {
  id, dataset:{}, focus(){}, querySelector(){}, classList:{toggle(){}}, addEventListener(type, fn){this[type] = fn},
};
const key = 'd'.repeat(32), prefix = 'allowed '.repeat(9);
const rule = (revision,prompt) => ({
  id:key, revision, name:'Summarize', enabled:false, trigger:'manual', model:'auto',
  steps:[{action:'prompt',prompt},{action:'save',name:'result.md'}],
});
const state = { files:[], inventory:{models:[]},
  workflows:{items:[rule(1,prefix+'original')], templates:[], runs:[], desktop:true, folder:'/home/ai/Workflows/Inbox'} };
const box = {
  TextDecoder, state, $, view:'workflows', icon:g=>'['+g+']',
  btn:(cmd,id,text)=>'<button data-id="'+id+'">'+text+'</button>',
  e:v=>String(v ?? '').replaceAll('<','&lt;').replaceAll('>','&gt;').replaceAll('"','&quot;'),
  api:async (name,payload)=>({workflow:{name:'Custom draft', enabled:false, trigger:'manual', model:'auto',
     steps:[{action:'prompt',prompt:'My generated prompt'}]}}),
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
"""
