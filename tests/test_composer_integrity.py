"""Exercise the shipped composer with synthetic sync snapshots and no network."""
from pathlib import Path
import shutil
import subprocess
import unittest


@unittest.skipUnless(shutil.which("node"), "Node is optional")
class ComposerIntegrityTests(unittest.TestCase):
    def check_client(self, case):
        subprocess.run(
            ["node", "-e", CLIENT, case],
            cwd=Path(__file__).resolve().parents[1] / "web",
            check=True, timeout=15,
        )

    def test_navigation_recovers_without_a_subsequent_write(self):
        self.check_client("reconnect")

    def test_continue_stages_a_direct_followup_only_for_a_local_reply(self):
        self.check_client("continue")

    def test_compare_displays_files_in_submission_order(self):
        self.check_client("order")

    def test_another_device_removing_a_source_cannot_silently_change_a_draft(self):
        self.check_client("removal")

    def test_auto_respects_local_hold_even_with_a_cloud_key(self):
        for case in ("cooling", "memory"):
            with self.subTest(case=case):
                self.check_client(case)


CLIENT = r"""
const assert = require('node:assert/strict'), fs = require('node:fs'), vm = require('node:vm');
const elements = {}, submissions = [];
const el = id => elements[id] ??= {
  id, value:'', hidden:true, style:{}, dataset:{}, classList:{toggle(){},add(){},remove(){}},
  addEventListener(event,fn){this['on'+event]=fn}, querySelector:()=>el('button'), querySelectorAll:()=>[],
  focus(){}, blur(){}, contains:()=>false, setAttribute(){}, insertAdjacentHTML(){}, replaceChildren(){},
  close(){this.open=false}, showModal(){this.open=true},
};
const context = vm.createContext({
  document: {
    hidden:false, getElementById:id=>id==='torus' ? null : el(id),
    querySelector:()=>el('main'),querySelectorAll:()=>[],addEventListener(){},
  },
  window:{history:{pushState(){},replaceState(){}},addEventListener(){}},
  navigator:{platform:'Mac'}, location:{hash:''}, matchMedia:()=>({addEventListener(){}}),
  performance:{now:()=>16000},setTimeout(){},clearTimeout(){}, confirm:()=>false,
  crypto:require('node:crypto').webcrypto,
});
const run = src => vm.runInContext(src, context);
for (const file of ['app.js','workspace.js','actions.js']) run(fs.readFileSync(file,'utf8'));
// Labels and controls are rendered by the real composer. Omit unrelated page sections.
context.render = () => run('compose()');
const first={id:'a'.repeat(32), name:'A.txt', size:3}, second={id:'b'.repeat(32),name:'B.txt',size:3};
let serial = 0;
const state = {
  files:[second, first], chats:[], jobs:[], events:[], prefs:{cloud:'ask',stream:true},
  inventory:{models:[{name:'local:1b',size:500000000,loaded:false}],cloud:['openai'],online:true},
  harnesses:[{id:'direct',name:'Direct',min_files:0},{id:'compare',name:'Compare',min_files:2}],
  compute:{recommended:'local:1b',paused:false,fits:{'local:1b':{blocked:''}}},
};
context.fetch = async (url, opts) => {
  if (url === '/api/submit') {
    submissions.push(JSON.parse(opts.body));
    throw Error('End of isolated test request');
  }
  assert.equal(url,'/api/sync');
  return {ok:true,json:async()=>({revision:String(++serial), state:JSON.parse(JSON.stringify(state)), turns:[]})};
};
const sync = () => run('refresh(true)');
const attach = file => run("action('usefile','"+file.id+"')");
const type = text => {el('prompt').value=text; el('prompt').oninput()};
const submit = () => el('ask').onsubmit({preventDefault(){}});
(async()=>{
  const mode = process.argv[1];
  if (mode === 'reconnect') {
    // The API can omit turns when the browser already has this chat's revision.
    const a = 'a'.repeat(32), b = 'b'.repeat(32);
    let online=true;
    state.chats=[{id:a,title:'First'},{id:b,title:'Second'}];
    context.fetch=async (url,opts)=>{
      const body=JSON.parse(opts.body);
      assert.equal(url,'/api/sync');
      if(!online) throw Error('Simulated disconnect');
      const revision = 'initial' + body.chat;
      const response = {revision,state};
      if(body.since !== revision) response.turns=[{
        id:'c'.repeat(32),chat:body.chat,question:'Question',answer:'Answer',model:'local:1b',status:'done',
      }];
      else response.updates={};
      return {ok:true, json:async()=>response};
    };
    const go = id=>run("go('chat','"+id+"')");
    await go(a);
    assert.equal(run('turns.length'),1);
    type('Still here');
    online=false;
    await go(b).catch(()=>{});
    await go(a).catch(()=>{});
    online=true;
    await run('refresh(false)');
    assert.equal(run('chat'),a);
    assert.equal(run('turns.length'),1,'Unchanged history must reload after offline navigation');
    assert.equal(el('prompt').value,'Still here');
    assert.equal(el('send').disabled,false);
    return;
  }
  await sync();
  if (mode === 'continue') {
    run(`chat = shown = 'd'.repeat(32);
      state.harnesses.push({id:'editor',name:'Editor',min_files:0});
      harness = 'editor'; model = 'openai';
      turns = [{id:'11111111111111111111111111111111',model:'local:1b',harness:'editor',question:'Draft',answer:'Start',status:'done'},
               {id:'22222222222222222222222222222222',model:'local:1b',harness:'editor',question:'Draft',answer:'End',status:'done'}];
    `);
    const matches = () => run('transcript()').match(/data-act="continue" data-id="[^"]+"/g) || [];
    assert.deepEqual(matches(), ['data-act="continue" data-id="22222222222222222222222222222222"']);
    type('Do not erase');
    await run("action('continue','22222222222222222222222222222222')");
    assert.equal(el('prompt').value,'Do not erase');
    type('');
    await run("action('continue','11111111111111111111111111111111')");
    assert.equal(el('prompt').value,'');
    await run("action('continue','22222222222222222222222222222222')");
    assert.equal(el('prompt').value,'Continue');
    assert.equal(run('currentHarness().id'),'direct');
    assert.equal(run('model'),'local:1b');
    assert.equal(run('attached.length'),0);
    assert.equal(submissions.length,0);
    run("turns[1].model='openai'");
    assert.equal(matches().length,0);
    run("turns[1].model='local:1b'; turns[1].status='stopped'");
    assert.equal(matches().length,0);
    run("turns[1].status='done'");
    await submit();
    assert.equal(submissions[0].expected_last_turn,'2'.repeat(32));
    assert.equal(submissions[0].harness,'direct');
    assert.equal(submissions[0].model,'local:1b');
    assert.equal(submissions[0].chat,'d'.repeat(32));
    assert.deepEqual(submissions[0].files,[]);
    return;
  }
  type('Review this');
  assert.equal(el('send').disabled, false);
  if (mode === 'order') {
    await attach(first); await attach(second);
    run("pickHarness('compare')");
    const chips = el('attached').innerHTML;
    assert(chips.includes(first.name) && chips.includes(second.name));
    await submit();
    assert.equal(submissions.length, 1);
    const displayed = [first, second].sort((a,b)=>chips.indexOf(a.name)-chips.indexOf(b.name));
    assert.deepEqual(submissions[0].files, displayed.map(f=>f.id), 'Compare must number sources as displayed');
  } else if (mode === 'removal') {
    await attach(first);
    type('Summarize my attachment');
    assert.equal(el('send').disabled, false);
    state.files = [second];
    await sync();
    await submit();
    assert.equal(submissions.length, 0, 'Missing sources require a deliberate choice before submission');
    assert.equal(el('prompt').value,'Summarize my attachment');
  } else {
    if (mode === 'cooling') state.compute.paused=true;
    else {
      assert.equal(mode,'memory');
      state.compute.recommended=null;
      state.compute.fits['local:1b'].blocked='Low available memory.';
    }
    await sync();
    assert.equal(el('send').disabled,true,'Short Auto requests require local admission when a model is installed');
    await run("action('use','openai')");
    assert.equal(el('send').disabled,false,'Explicit cloud review remains available');
    await run("action('use','search')");
    await attach(first);
    assert.equal(el('send').disabled,false,'Local file search does not require inference');
  }
})().catch(err=>{console.error(err);process.exitCode=1});
"""
