"""Exercise the client draft and search paths without real selections or a browser."""

from pathlib import Path
import shutil
import subprocess
import unittest


class ActionsClientTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which('node'), 'Node is optional')
    def test_review_search_and_download(self):
        subprocess.run(['node', '-e', CLIENT], cwd=Path(__file__).resolve().parents[1] / 'web',
                       check=True, timeout=15)


CLIENT = r"""
const assert = require('node:assert/strict');
const fs = require('node:fs'), vm = require('node:vm');
const events = {}, elements = {}, calls = [], downloads = [];
const elem = id => elements[id] ??= {
  addEventListener:(k, f) => events[id + k] = f,
  querySelector:()=>null, open:true, replaceChildren(){}, textContent:'',
};
let queryTimer, response;
const box = {
  $:elem, e:t=>String(t).replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('>','&gt;'),
  setTimeout:f=>queryTimer=f, clearTimeout:()=>{}, btn:()=>'', icon:()=>'',
  api:(name, data)=>{calls.push([name, data]); return response},
  location:{hash:'#handoff/' + 'a'.repeat(32)}, state:{},
  writeLocation(){box.location.hash = '#chat'},
  document:{
    createElement:()=>({click(){downloads.push(this.download)},remove(){}}),
    body:{append(){}},
  },
  Blob, URL:{createObjectURL(){return 'blob:local'},revokeObjectURL(){}},
};
vm.createContext(box);
const run = src => vm.runInContext(src, box);
run(fs.readFileSync('actions.js', 'utf8'));
assert.equal(box.recipeHarness('tasks',1),'brief');
assert.equal(box.recipeHarness('revise',1),'editor');
assert.equal(box.recipeHarness('compare',2),'compare');
assert.equal(box.recipeHarness('ask',0),'direct');
assert.equal(box.recipeHarness('ask',1),'research');
assert.equal(box.recipeOrder([{name:'app.py'}], '')[0], 'diagnose');
assert.equal(box.recipeOrder([], 'TypeError: undefined')[0], 'diagnose');
assert.equal(box.recipeOrder([{name:'a'},{name:'b'}],'')[0], 'compare');
const short=box.draftPlan('explain',[], 'some evidence', 'Explain this.');
assert(short.prompt.endsWith('some evidence'));
assert.equal(short.imports.length,0);
const long='🎶'.repeat(4300);
const extra=box.draftPlan('tasks',[{id:'abc'}],long,'Who owns each task?');
assert.equal(extra.imports[0].content, long);
assert.equal(extra.existing[0],'abc');
assert.equal(extra.mode,'brief');
assert.equal(extra.total,2);
const files=box.draftPlan('search',[{name:'one.md',text:'local'}], 'keyword source','term');
assert.equal(files.prompt,'term');
assert.equal(files.imports[0].content,'local');
assert.equal(files.imports[1].content,'keyword source');
assert.equal(box.highlightText('a <script> [x]','[x]'), 'a &lt;script&gt; <mark>[x]</mark>');
assert.equal(box.highlightText('$1.00 *? ^','$1.00 *? ^'),'<mark>$1.00</mark> <mark>*?</mark> <mark>^</mark>');
assert.equal(box.linePreview('one\r\n<b>\rthree',2),
  'one\n<mark id="hit-line" title="Line 2">&lt;b&gt;</mark>\nthree');
for (const separator of ['\r\n','\r','\n','\v','\f','\x1c','\x1d','\x1e','\x85','\u2028','\u2029']) {
  assert.equal(box.linePreview('First' + separator + 'Second\nThird', 3),
    'First\nSecond\n<mark id="hit-line" title="Line 3">Third</mark>');
}
assert.equal(box.linePreview('<img>',100), '&lt;img&gt;');
assert(box.recipeOrder([],'').includes('diagnose'));
assert(box.sourceRows(['x'.repeat(250000)], 'x', 0).html.length < 260000);
const lines = Array.from({length:93}, (_,i) => 'log ' + (i+1));
lines[1]='<meeting> & notice';
assert.equal(box.sourceRows(lines, '', 0).count,40);
assert.equal(box.sourceRows(lines, '', 80).count,13);
assert.equal(box.sourceRows(lines, 'L2', 0).total,1);
assert.equal(box.sourceRows(lines, 'l200', 0).total,0);
assert(box.sourceRows(lines, 'MEETING', 0).html.includes('&lt;<mark>meeting</mark>&gt;'));
assert.equal(box.sourceRows(lines, 'log 4', 0).total,11);
box.downloadText('review.md', 'note');
box.downloadText('content.sh','text');
assert.deepEqual(downloads,['review.md','content.sh.txt']);
(async()=>{
  let shown;
  box.showActions=(...args)=>shown=args;
  response={text:'my selection',files:[]};
  await box.receiveSelection();
  assert.equal(calls[0][0], 'handoff/take');
  assert.equal(shown[1],'my selection');
  assert.equal(shown[3],true);
  await box.receiveSelection();
  assert.equal(calls.length, 1); // Draft preview must not send, save or consume twice.
  box.findContent('a',false);
  let resolve;
  response = new Promise(r=>resolve=r);
  box.findContent('original',false);
  const reading=queryTimer();
  delete elements['content-hits'];
  const target=elem('content-hits');
  resolve({matches:[{field:'answer',snippet:'private'}]});
  await reading;
  assert.equal(target.hits, undefined);
  response={matches:[{field:'file',snippet:'result'}]};
  box.findContent('result',true);
  await queryTimer();
  assert.equal(target.hits[0].snippet, 'result');
  assert.equal(calls.length,3);
})().catch(error=>{console.error(error);process.exitCode=1});
"""
