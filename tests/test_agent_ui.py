"""Test agent planning, single-step consent and safe previews without a host model."""

from pathlib import Path
import shutil
import subprocess
import unittest


class AgentUITests(unittest.TestCase):
    @unittest.skipUnless(shutil.which("node"), "Node is optional")
    def test_consent_and_previews(self):
        subprocess.run(["node", "-e", CLIENT], cwd=Path(__file__).resolve().parents[1] / "web",
                       check=True, timeout=15)


CLIENT = r"""
const fs = require('node:fs'), vm = require('node:vm'), assert = require('node:assert/strict');
const dom = {}, calls = [], listeners = {};
const unsafe = '<img src=x onerror=alert(1)>';
let reply, poll, drew = 0, shots = 0;

function element(tag) {
  return {
    tag, children:[], isConnected:true, value:'', hidden:false, textContent:'',
    set innerHTML(value) { assert(!value.includes(unsafe)) },
    addEventListener(type, listener) { this[type] = listener },
    setAttribute(key, value) { this[key] = value },
    removeAttribute(key) { delete this[key] },
    remove() { this.isConnected = false },
    append(child) { this.children.push(child) },
    replaceChildren(...children) { this.children = children },
    getContext() { return {drawImage(){ drew++ }} },
  };
}
dom.modal = element('dialog');
const box = {
  $: id => dom[id], icon: k => k,
  document: {
    createElement: element,
    querySelector(selector) {
      assert.equal(selector, 'header .quick');
      return {before(node) { dom[node.id] = node }};
    },
  },
  modal(title, markup) {
    assert(!markup.includes(unsafe));
    dom.modal.open = true;
    for (const [_, tag, id] of markup.matchAll(/<(\w+) id="([^"]+)"/g)) dom[id] = element(tag);
  },
  setTimeout(fn) { poll = fn }, clearTimeout() { poll = null },
  api(path, body) {
    calls.push([path, JSON.parse(JSON.stringify(body))]);
    return reply;
  },
  atob, Blob,
  createImageBitmap: async blob => {
    assert.equal(blob.type, 'image/png');
    return {width:1, height:1, close(){ shots++ }};
  },
};
vm.runInNewContext(fs.readFileSync('agent.js','utf8'), box);
const field = name => dom['agent-' + name];
const flush = () => new Promise(resolve => setImmediate(resolve));
async function click(name) { field(name).click(); await flush() }
const submit = () => field('form').submit({preventDefault(){}});
const base = {
  model:'qwen3:0.6b', models:['qwen3:0.6b','other'], browser:true, desktop:false, root:'/agent/' + unsafe,
  setup:{state:'ready', message:unsafe, progress:100}, turn:null,
};
const turn = {
  id:'1', step:1, goal:'Find notes', model:'other', phase:'review', tool:'file_find',
  arguments:{query:unsafe + '\u202e'}, result:null, answer:'',
};
(async () => {
  reply = {...base, models:[], setup:{state:'downloading', message:'Downloading', progress:61}};
  await click('open');
  assert.equal(field('progress').value, 61);
  field('goal').value = ' Find notes ';
  field('form').input();
  submit();
  assert.deepEqual(calls, [['agent/status', {}]]);
  reply = base;
  await poll();
  assert.equal(field('model').value, base.model);
  assert.equal(field('goal').value, ' Find notes ');
  assert.equal(field('root').textContent, base.root);
  assert.equal(field('message').textContent, unsafe);
  assert.equal(field('plan').disabled, false);
  field('model').value = 'other';
  reply = {...base, turn};
  submit();
  submit();
  await flush();
  assert.deepEqual(calls[2], ['agent/plan', {model:'other', goal:'Find notes'}]);
  assert.equal(calls.length, 3);
  assert.equal(field('tool').textContent, 'file_find');
  assert.deepEqual(JSON.parse(field('arguments').textContent), turn.arguments);
  assert(field('arguments').textContent.includes('\\u202e'));
  assert.equal(field('approve').hidden, false);
  assert.equal(field('next').hidden, true);

  const png = 'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=';
  const result = {...base, turn:{...turn, phase:'result', result:{items:[unsafe], png}}};
  reply = result;
  field('approve').click();
  field('approve').click();
  await flush();
  assert.deepEqual(calls[3], ['agent/approve', {id:'1'}]);
  assert.equal(calls.length, 4);
  assert.equal(drew, 1);
  assert.equal(shots, 1);
  assert.equal(field('result').children[1].tag, 'pre');
  assert.deepEqual(JSON.parse(field('result').children[1].textContent), {items:[unsafe]});
  assert.equal(field('approve').hidden, true);
  assert.equal(field('next').hidden, false);

  const target = {page:'https://example.com/',control:{ref:'abc-1',label:unsafe}};
  reply = {...base, turn:{...turn, id:'2', step:2, tool:'browser_click', arguments:{ref:'abc-1'},target}};
  await click('next');
  assert.deepEqual(calls[4], ['agent/next', {id:'1'}]);
  assert.equal(calls.length, 5);
  assert.equal(field('target').hidden, false);
  assert(field('target').textContent.includes(unsafe));
  assert(field('note').textContent.includes('submit'));
  assert.equal(field('result').children.length, 0);
  assert.equal(field('approve').disabled, false);

  reply = Promise.reject(new Error(unsafe));
  await click('approve');
  assert.deepEqual(calls[5], ['agent/approve', {id:'2'}]);
  assert.equal(field('error').textContent, unsafe);
  assert.equal(field('approve').disabled, true);
  await click('approve');
  assert.equal(calls.length, 6);
  reply = {...base, turn:{...turn, phase:'done', answer:unsafe, id:'2'}};
  await click('refresh');
  assert.equal(field('answer').textContent, unsafe);
  assert.equal(field('approve').hidden, true);
  assert.equal(field('next').hidden, true);
  reply = base;
  await click('cancel');
  assert.deepEqual(calls[7], ['agent/cancel', {id:'2'}]);
  assert.equal(field('goal').value, '');
  assert.equal(field('form').hidden, false);
  reply = {...base, turn};
  await click('refresh');
  reply = base;
  await click('cancel');
  assert.deepEqual(calls[9], ['agent/cancel', {id:'1'}]);

  let finish;
  reply = new Promise(resolve => { finish = resolve });
  field('refresh').click();
  dom.modal.open = false;
  dom.modal.close();
  reply = base;
  await click('open');
  finish({...base, turn});
  await flush();
  assert.equal(field('form').hidden, false);
  assert.equal(field('turn').hidden, true);
})().catch(error => {console.error(error); process.exitCode = 1});
"""
