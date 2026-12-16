"""Exercise the browser side of Mac → Linux transfer without a VM or real file access."""
from pathlib import Path
import shutil
import subprocess
import unittest


class TransferBrowserTest(unittest.TestCase):
    @unittest.skipUnless(shutil.which("node"), "Node.js needed for viewer simulation")
    def test_drop_search_ack_and_revocation(self):
        subprocess.run(["node", "-e", CHECKS], cwd=Path(__file__).resolve().parents[1] / "vm",
                       check=True, timeout=15)


CHECKS = r"""
const assert = require('node:assert/strict');
class Element {
  children = []; dataset = {}; classList = {toggle() {}};
  focus() {}
  addEventListener(event, listener) { this['on' + event] = listener; }
  append(...items) { this.children.push(...items); }
  replaceChildren(...items) { this.children = items; }
  setAttribute(key, value) { this[key] = value; }
  toggleAttribute(key, value) { this[key] = value; }
  showModal() { this.open = true; }
  close() { this.open = false; this.onclose(); }
}
const dom = {};
for (const [, id] of require('node:fs').readFileSync('viewer.html', 'utf8').matchAll(/id="([^"]+)"/g)) {
  assert.equal(dom[id], undefined, 'duplicate viewer ID ' + id);
  dom[id] = new Element();
}
global.document = Object.assign(new Element(), {
  getElementById: id => dom[id], createElement: () => new Element()
});
dom.panel.hidden = true;
const el = id => dom['transfer-' + id];
const tick = () => new Promise(resolve => setImmediate(resolve));
let state = {enabled:true, picker:true, online:false, jobs:[], folder:null};
const calls = [];
global.fetch = async (path, req) => {
  assert.equal(req.method, 'POST');
  assert.equal(req.headers['X-AIOS-Viewer'], '1');
  assert.equal(req.mode, 'same-origin');
  assert.equal(req.referrerPolicy, 'same-origin');
  calls.push(path);
  let data;
  if (path === '/transfer/status') data = state;
  else if (path === '/transfer/drop' || path === '/transfer/copy') {
    if (path === '/transfer/drop') assert.equal(decodeURIComponent(req.headers['X-AIOS-Name']), req.body.name);
    else assert.deepEqual(JSON.parse(req.body), {id:'match'});
    data = {state:'queued', name:req.body.name || 'a', size:8, id:String(calls.length)};
    state.jobs.unshift(data);
  } else if (path === '/transfer/choose') data = {folder:state.folder='Books'};
  else if (path === '/transfer/revoke') data = {folder:state.folder=null};
  else if (path === '/transfer/find') {
    assert.deepEqual(JSON.parse(req.body), {q:'a'});
    data = {folder:state.folder, files:[{id:'match', name:'<a>', size:0, path:'x/<a>'}]};
  } else assert.fail('Unexpected request ' + path);
  return {ok:true, json:async () => JSON.parse(JSON.stringify(data))};
};
function drop(files) {
  let prevented;
  document.ondrop({type:'drop', dataTransfer:{types:['Files'],files},
                  preventDefault(){prevented=true}, stopPropagation(){}});
  assert.equal(prevented, true);
}
require('./transfers.js');
(async () => {
  drop([{name:'1%.pdf',size:4},{name:'家.jpg',size:20}]); // even before first status response
  await tick();
  assert.equal(dom.transfers.open, true);
  assert.equal(state.jobs.length, 2);
  assert.match(el('message').textContent,/Waiting/);
  assert.equal(el('jobs').children[0].children[1].textContent,'Queued');
  state.jobs[0].state = 'saved';
  state.jobs[0].name = '家 (1).jpg';
  state.online = true;
  await document.onvisibilitychange();
  await tick();
  assert.equal(el('jobs').children[0].children[1].textContent,'Saved in Linux');
  assert.equal(el('jobs').children[0].children[0].children[0].textContent,'家 (1).jpg');
  drop([{name:'big',size:2**30+1}]);
  await tick();
  assert.equal(state.jobs.length,2);
  assert.equal(el('jobs').children[0].dataset.state,'failed');
  await el('choose').onclick();
  assert.equal(el('folder').textContent,'Books');
  el('query').value = ' a ';
  await el('search').onsubmit({preventDefault(){}});
  const result = el('results').children[0];
  assert.equal(result.children[0].children[0].textContent,'<a>');
  result.children[1].onclick();
  await tick();
  assert.equal(state.jobs.length,3);
  await el('revoke').onclick();
  assert.equal(el('grant').hidden,true);
  assert.equal(el('results').children.length,0);
  el('close').onclick();
  state = {enabled:false};
  drop([{name:'test',size:128}]);
  await tick();
  assert.equal(el('content').hidden,true);
  assert.equal(calls.filter(p=>p==='/transfer/drop').length,2);
  el('close').onclick();
})().catch(error => {console.error(error); process.exit(1)});
"""
