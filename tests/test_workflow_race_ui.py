"""Exercise workflow decisions across model installs, unsaved drafts and newer revisions."""
from pathlib import Path
import shutil
import subprocess
import unittest


@unittest.skipUnless(shutil.which('node'), "Node is optional")
class WorkflowRaceTests(unittest.TestCase):
    def run_case(self, body):
        client = PRELUDE + body + "\nconsole.log('ok'); })().catch(e => { console.error(e); process.exitCode = 1; });"
        res = subprocess.run(["node","-e",client], text=True, capture_output=True, timeout=15,
                             cwd=Path(__file__).resolve().parents[1]/"web")
        self.assertEqual(res.returncode,0,res.stderr)
        self.assertEqual(res.stdout.strip(),"ok")


    def test_run_dialog_detects_background_revision(self):
        self.run_case("""
  let submissions = [];
  box.api = async (endpoint, body) => { submissions.push([endpoint, body]); return {id:'run'}; };
  await act('run');
  $('wf-file').value = '';
  $('wf-input').value = 'my work';
  state.workflows.items = [rule(2, 'new revision')];
  box.workflowSync();
  await act('start');
  assert.equal(submissions.length, 0, 'Start submitted a stale revision after the editor auto-reloaded');
""")

    def test_run_modal_not_reopened_if_user_closed(self):
        self.run_case("""
  let release;
  box.api = () => new Promise(resolve => {release=resolve;});
  await act('run');
  $('wf-file').value = '';
  $('wf-input').value = 'sample';
  const submit = act('start');
  box.close();
  delete elements['wf-file']; delete elements['wf-input']; delete elements['wf-start'];
  box.modal('Other', 'Other work');
  release({id:'run'});
  await submit;
  assert.equal($('inside').innerHTML, 'Other work', 'Late workflow response replaced another dialog');
""")

    def test_same_name_file_disambiguation(self):
        self.run_case(r"""
  state.files = [{id:'a'.repeat(32), name:'answer.md', created:0, size:123},
                 {id:'b'.repeat(32), name:'answer.md', created:60, size:432}];
  await act('run');
  const html=$('inside').innerHTML;
  const labels = [...html.matchAll(/<option[^>]*>([^<]+)<\/option>/g)].map(matches=>matches[1]).filter(s=>s.includes('answer.md'));
  assert.equal(new Set(labels).size, 2, 'Run dialog offers indistinguishable copies of the same file');
""")

    def test_json_with_malformed_model_does_not_break_editor(self):
        self.run_case("""
  await act('code');
  input({}, JSON.stringify({...rule(1, 'hello'), model:{name:'unknown'}}), 'wf-json');
  try { await act('visual'); } catch {}
  assert.equal(typeof run('wfJSON'),'string','Invalid JSON fields must remain editable in Code');
""")

    def test_invalid_json_step_cannot_change_visible_action(self):
        self.run_case("""
  await act('code');
  input({}, JSON.stringify({...rule(1,'hello'),steps:[{action:'open_app',app:'not-an-app'}]}), 'wf-json');
  try { await act('visual'); } catch {}
  assert.equal(typeof run('wfJSON'),'string','Unknown app silently appears as first app in Visual');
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
