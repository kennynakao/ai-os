"""Run the real browser-side monitor logic with isolated DOM and timer fixtures."""
from pathlib import Path
import shutil
import subprocess
import unittest


class MonitorUITests(unittest.TestCase):
    @unittest.skipUnless(shutil.which("node"), "Node is optional")
    def test_polling_privacy_and_display_modes(self):
        subprocess.run(["node", "-e", CLIENT], cwd=Path(__file__).resolve().parents[1] / "web",
                       check=True, timeout=15)


CLIENT = r"""
const assert = require('node:assert/strict'), vm = require('node:vm');
const listeners = {}, elements = {}, tasks = new Map();
function node() {
  return {
    style:{}, dataset:{}, children:[], firstElementChild:{style:{}}, value:'',
    append(child){this.children.push(child)}, add(child){this.append(child)},
    replaceChildren(...list){this.children = list}, setAttribute(k,v){this[k]=v},
    addEventListener(k,fn){this[k]=fn},
  }
}
const element=id => elements[id] ||= node();
const doc={body:node(),hidden:false,getElementById:element,querySelector:element,querySelectorAll:()=>[],
  createElement:node, createDocumentFragment:node, addEventListener(k,f){listeners[k]=f}};
let sample={state:'idle',hardware:{thermal:'nominal',ram_available:2**30,ram_total:2**31},
  total:{runs:0,tokens:0,prompt:0},recent:[]}, calls=0;
const ctx = vm.createContext({
  document:doc, Option:function(){}, AbortController,
  setTimeout:(f,ms)=>(tasks.set(f,ms),f),clearTimeout:f=>tasks.delete(f),
  fetch:async (path,opts)=>{
    calls++;
    assert.equal(path,'/api/monitor');
    assert.equal(opts.headers['X-AIOS'],'workspace');
    return {ok:!!sample,json:async()=>sample};
  },
});
const tick = () => vm.runInContext('poll()',ctx);
(async()=>{
  vm.runInContext(require('node:fs').readFileSync('monitor.js','utf8'),ctx);
  await new Promise(resolve=>setImmediate(resolve));
  assert.equal(element('display').dataset.empty,'true');
  assert.equal(element('meter').firstElementChild.style.width,'50%');
  sample.recent=[{model:'small',finished:5,tps:20.5,tokens:10,prompt:20,ttft_s:.45},
                 {model:'sparse',finished:1,tps:9}];
  sample.total={runs:2,tokens:10,prompt:20};
  await tick();
  assert.equal(element('speed').textContent,'20.5');
  assert.equal(element('total').textContent,'30');
  assert.equal(element('first').textContent,'450 ms');
  element('filter').value='sparse';
  element('filter').change();
  assert.equal(element('rows').children[0].children.length,1);
  Object.assign(sample,{state:'running',model:'new',elapsed_s:3.5,streaming:false});
  await tick();
  assert.equal(element('model').textContent,'new');
  assert.equal(element('speed').textContent,'3.5');
  assert.equal(element('unit').textContent,'s');
  assert.equal(element('output').textContent,'—');
  assert.equal(element('first').textContent,'—');
  assert.deepEqual([...tasks.values()],[550]);
  doc.hidden=true;
  listeners.visibilitychange();
  await tick();
  assert.equal(tasks.size,0);
  assert.equal(calls,3);
  doc.hidden=false;
  sample=null;
  await tick();
  assert.equal(element('status').textContent,'Offline');
  assert.equal(element('speed').textContent,'—');
  assert.equal(element('total').textContent,'—');
  assert.equal(element('lost').hidden,false);
})().catch(err=>{console.error(err);process.exitCode=1});
"""
