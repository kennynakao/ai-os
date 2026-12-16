"""Client rules for chat switching, retries, deleted drafts, settings and cloud review.

Runs app.js and workspace.js in Node with a fake DOM and a fetch whose replies the
test delays, fails and reorders. No browser, server, model or network.
"""

from pathlib import Path
import shutil
import subprocess
import unittest


class ChatClientTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which("node"), "Node is optional")
    def test_client_rules(self):
        result = subprocess.run(["node", "-e", CLIENT], check=True, text=True, stdout=subprocess.PIPE, timeout=20,
                                cwd=Path(__file__).resolve().parents[1] / "web")
        self.assertIn("client assertions complete", result.stdout)


CLIENT = r"""
const assert = require('node:assert/strict');
const vm = require('node:vm'), fs = require('node:fs');
const A = 'a'.repeat(32), B = 'b'.repeat(32), R = 'c'.repeat(32);
const elements = {}, docEvents = {}, pending = [];
let clip = '', randomCalls = 0;
function makeEl(id) {
  return {
    id, value: '', hidden: false, disabled: false, innerHTML: '', textContent: '', title: '',
    placeholder: '', readOnly: false, style: {}, dataset: {}, open: false, listeners: {},
    scrollHeight: 0, clientHeight: 0, scrollTop: 0,
    classList: {toggle() {}, add() {}, remove() {}, contains: () => false},
    setAttribute() {}, removeAttribute() {}, focus() {}, select() {}, blur() {}, click() {},
    addEventListener(name, fn) { (this.listeners[name] ??= []).push(fn); },
    contains: () => false, querySelector: () => makeEl('child'), querySelectorAll: () => [],
    insertAdjacentHTML() {}, showModal() { this.open = true; }, close() { this.open = false; },
  };
}
const $el = (id) => (elements[id] ??= makeEl(id));
for (const id of ['network', 'history', 'scrim', 'drop', 'message']) $el(id).hidden = true;
const main = makeEl('main');
const location = {hash: ''};
const doc = {
  hidden: false, activeElement: null, title: '', getElementById: $el,
  querySelector: (s) => (s === 'main' ? main : null), querySelectorAll: () => [],
  addEventListener(name, fn) { (docEvents[name] ??= []).push(fn); },
};
const ctx = vm.createContext({
  document: doc, location, console,
  window: {history: {pushState(a, b, h) { location.hash = h; }, replaceState(a, b, h) { location.hash = h; }},
           addEventListener() {}, open() {}},
  navigator: {platform: 'Linux', clipboard: {writeText: async (t) => { clip = t; }}},
  localStorage: {getItem: () => null, setItem() {}},
  matchMedia: () => ({matches: true, addEventListener() {}}),
  performance: {now: () => 0}, setTimeout: () => 0, clearTimeout() {},
  crypto: {getRandomValues(a) { randomCalls++; for (let i = 0; i < a.length; i++) a[i] = (i * 37 + randomCalls * 101) & 255; return a; }},
  confirm: () => true, contextActions: () => '',
  fetch: (url, opts) => new Promise((resolve, reject) =>
    pending.push({url, body: JSON.parse(opts.body), resolve, reject, done: false})),
});
const run = (code) => vm.runInContext(code, ctx);
run(fs.readFileSync('app.js', 'utf8'));
run(fs.readFileSync('workspace.js', 'utf8'));

const flush = async () => { for (let i = 0; i < 20; i++) await new Promise((r) => setImmediate(r)); };
const open = (path) => pending.filter((r) => !r.done && r.url === '/api/' + path);
function take(path) {
  const r = open(path)[0];
  assert.ok(r, 'expected ' + path + ', open: ' + JSON.stringify(pending.filter((q) => !q.done).map((q) => q.url)));
  r.done = true;
  return r;
}
const reply = (r, body, status = 200) => r.resolve({ok: status < 400, status, json: async () => body});
const chats = (...ids) => ids.map((id) => ({id, title: id === A ? 'Title A' : 'Title B', updated: 1, pinned: false, count: 1}));
const base = (extra = {}) => ({
  chats: chats(A, B), files: [], jobs: [], events: [], reviews: [],
  prefs: {cloud: 'ask', stream: true}, prefs_revision: 'rev1',
  inventory: {online: true, models: [{name: 'm', size: 1}], cloud: ['openai']},
  host: {os: 'Linux', arch: 'x', guest: false}, harnesses: [], cloud_models: {openai: 'gpt-x'}, ...extra,
});
const turn = (n, q) => ({id: String(n).repeat(32), question: q, answer: 'Answer', status: 'done',
  model: 'm', events: [], harness: 'direct', reason: ''});
const turnA = turn(1, 'Question A'), turnB = turn(2, 'Question B');
function type(text) {
  elements.prompt.value = text;
  for (const fn of elements.prompt.listeners.input) fn();
}
const submit = () => elements.ask.listeners.submit[0]({preventDefault() {}});
async function sync(state, turns, path = 'sync') {
  await flush();
  reply(take(path), {revision: 'r' + Math.random(), state, turns});
}
async function syncNow(state, turns) {
  const p = run('refresh(true)');
  await sync(state, turns);
  await p;
}

(async () => {
  await syncNow(base(), []);
  assert.equal(run('shown'), '');

  // Open chat A.
  let p = run(`go('chat','${A}')`);
  await sync(base(), [turnA]);
  await p;
  assert.match(elements.pane.innerHTML, /Question A/);
  assert.equal(elements.viewTitle.textContent, 'Title A');
  type('draft for A');

  // #2: a slow poll for A is in flight when the user switches to B.
  const poll = run('refresh()');
  await flush();
  const lateA = take('sync');
  assert.equal(lateA.body.chat, A);
  p = run(`go('chat','${B}')`);
  await flush();
  assert.doesNotMatch(elements.pane.innerHTML, /Question A/);
  assert.match(elements.pane.innerHTML, /Loading this chat/);
  assert.equal(elements.viewTitle.textContent, 'Title B');
  assert.equal(elements.prompt.value, '');
  assert.equal(elements.send.disabled, true);
  type('typed during load');
  assert.equal(elements.send.disabled, true);
  await submit();
  assert.equal(open('submit').length, 0);
  // B arrives first, then the stale reply for A, which must be ignored.
  reply(take('sync'), {revision: 'rB', state: base(), turns: [turnB]});
  await p;
  reply(lateA, {revision: 'rA2', state: base(), turns: [turnA]});
  await poll;
  assert.match(elements.pane.innerHTML, /Question B/);
  assert.doesNotMatch(elements.pane.innerHTML, /Question A/);
  assert.equal(elements.viewTitle.textContent, 'Title B');
  assert.equal(run('shown'), B);
  assert.equal(elements.prompt.value, 'typed during load');
  assert.equal(elements.send.disabled, false);

  // #14: the first acknowledgement is lost. Check status reuses the request_id.
  let sending = submit();
  await flush();
  const first = take('submit');
  assert.equal(first.body.chat, B);
  assert.match(first.body.request_id, /^[0-9a-f]{32}$/);
  first.reject(new TypeError('connection reset'));
  await sending;
  assert.equal(elements.prompt.value, 'typed during load');
  assert.equal(elements.send.disabled, true);
  assert.match(elements.extras.innerHTML, /check-status/);
  await submit();
  assert.equal(open('submit').length, 0);
  const checking = run("action('check-status','')");
  await flush();
  const second = take('submission-status');
  assert.deepEqual(second.body, {request_id:first.body.request_id});
  // A server error is still uncertain: keep the same operation.
  reply(second, {error: 'Internal error'}, 500);
  await checking;
  assert.equal(run('ops.size'), 1);
  const confirming = run("action('check-status','')");
  await flush();
  const third = take('submission-status');
  assert.deepEqual(third.body, {request_id:first.body.request_id});
  reply(third, {receipt: {id: '3'.repeat(32), chat: B}});
  await sync(base(), [turnB]);
  await confirming;
  assert.equal(run('ops.size'), 0);
  assert.equal(elements.prompt.value, '');

  // A definite rejection ends the operation and keeps the draft. The next Send is new.
  type('rejected text');
  sending = submit();
  await flush();
  const bad = take('submit');
  reply(bad, {error: 'Finish or stop the previous turn first.'}, 400);
  await sending;
  assert.equal(run('ops.size'), 0);
  assert.equal(elements.prompt.value, 'rejected text');
  assert.equal(elements.message.textContent, 'Finish or stop the previous turn first.');
  sending = submit();
  await flush();
  const fresh = take('submit');
  assert.notEqual(fresh.body.request_id, bad.body.request_id);
  reply(fresh, {error: 'Still busy.'}, 400);
  await sending;

  // #2: a failed switch shows the destination, keeps Send off and preserves drafts.
  type('draft for B');
  p = run(`go('chat','${A}')`).then(() => null, (err) => err);
  await flush();
  take('sync').reject(new TypeError('offline'));
  assert.ok(await p);
  assert.equal(elements.viewTitle.textContent, 'Title A');
  assert.match(elements.pane.innerHTML, /Loading this chat/);
  assert.equal(elements.prompt.value, 'draft for A');
  assert.equal(elements.send.disabled, true);
  assert.equal(run(`draftCache.get('${B}').text`), 'draft for B');
  await syncNow(base(), [turnA]);
  assert.equal(elements.send.disabled, false);

  // #1 / #19: a review outside the 200-job feed loads its body only when opened.
  const reviewing = base({reviews: [{id: R, chat: A, model: 'openai', title: 'Q'}], jobs: []});
  await syncNow(reviewing, [turnA]);
  let opening = run(`review('${R}')`);
  await flush();
  const early = take('review');
  assert.deepEqual(early.body, {id: R});
  assert.match(elements.inside.innerHTML, /data-act="approve"[^>]*disabled/);
  await run(`action('approve','${R}')`);
  assert.equal(open('approve').length, 0);
  reply(early, {id: R, model: 'openai', provider_model: 'gpt-x', message: 'late', digest: 'f'.repeat(64)});
  await opening;
  assert.equal(run('consent'), null);

  opening = run(`review('${R}')`);
  await flush();
  reply(take('review'), {id: R, chat: A, model: 'openai', provider_model: 'gpt-x',
    message: 'Exact <bytes> é', digest: 'd'.repeat(64)});
  await opening;
  assert.match(elements.inside.innerHTML, /Exact &lt;bytes&gt; é/);
  assert.doesNotMatch(elements.inside.innerHTML, /data-act="approve"[^>]*disabled/);
  const approving = run(`action('approve','${R}')`);
  await flush();
  const granted = take('approve');
  assert.deepEqual(granted.body, {id: R, digest: 'd'.repeat(64)});
  reply(granted, {});
  await sync(base(), [turnA]);
  await approving;
  await run(`action('approve','${R}')`);
  assert.equal(open('approve').length, 0);

  // A preview that went stale, or that does not match the pending request, cannot be sent.
  await syncNow(reviewing, [turnA]);
  opening = run(`review('${R}')`);
  await flush();
  reply(take('review'), {id: R, model: 'openai', provider_model: 'gpt-x', message: 'm', digest: 'e'.repeat(64)});
  await opening;
  assert.ok(run('consent'));
  await syncNow(base(), [turnA]);
  assert.equal(run('consent'), null);
  await run(`action('approve','${R}')`);
  assert.equal(open('approve').length, 0);
  await syncNow(reviewing, [turnA]);
  opening = run(`review('${R}')`);
  await flush();
  reply(take('review'), {id: R, model: 'anthropic', provider_model: 'x', message: 'm', digest: 'e'.repeat(64)});
  await opening;
  assert.equal(run('consent'), null);
  assert.match(elements.inside.innerHTML, /data-act="approve"[^>]*disabled/);
  assert.doesNotMatch(elements.inside.innerHTML, /<pre/);
  run('close()');
  await run(`review('${'9'.repeat(32)}')`);
  assert.equal(open('review').length, 0);

  // #13: chat A is deleted elsewhere while it holds unsent text.
  type('unsent words');
  await syncNow(base({chats: chats(B)}), []);
  assert.equal(run('chat'), '');
  assert.equal(run('orphan.text'), 'unsent words');
  assert.equal(run(`draftCache.has('${A}')`), false);
  assert.doesNotMatch(elements.pane.innerHTML, /Question A/);
  assert.match(elements.extras.innerHTML, /orphan-move/);
  await run("action('orphan-copy','')");
  assert.equal(clip, 'unsent words');
  assert.equal(run('orphan.text'), 'unsent words');
  const moving = run("action('orphan-move','')");
  await sync(base({chats: chats(B)}), []);
  await moving;
  assert.equal(run('orphan'), null);
  assert.equal(elements.prompt.value, 'unsent words');
  assert.equal(run("draftCache.get('').text"), 'unsent words');

  // #10: settings patch only the changed field, against the displayed revision.
  run("settingsRevision = 'rev1'");
  const change = docEvents.change[0];
  let saving = change({target: {id: 'stream', checked: false, value: 'on', blur() {}}});
  await flush();
  const patch = take('settings');
  assert.deepEqual(patch.body, {stream: false, revision: 'rev1'});
  reply(patch, {prefs: {cloud: 'ask', stream: false}, revision: 'rev2', cloud_changed: false});
  await sync(base({prefs: {cloud: 'ask', stream: false}, prefs_revision: 'rev2'}), []);
  await saving;
  assert.equal(elements.message.textContent, 'Settings saved.');
  // Another window chose Local only: show a visible receipt.
  await syncNow(base({prefs: {cloud: 'off', stream: false}, prefs_revision: 'rev3'}), []);
  assert.match(elements.message.textContent, /Local only/);
  // The stale screen's save is refused and the controls reload.
  saving = change({target: {id: 'stream', checked: true, blur() {}}});
  await flush();
  const stale = take('settings');
  assert.deepEqual(Object.keys(stale.body).sort(), ['revision', 'stream']);
  reply(stale, {error: 'Settings changed in another window. Review the current settings and try again.'}, 400);
  await sync(base({prefs: {cloud: 'off', stream: false}, prefs_revision: 'rev3'}), []);
  await saving;
  assert.match(elements.message.textContent, /another window/);
  console.log("client assertions complete");
})().catch((err) => { console.error(err); process.exitCode = 1; });
"""


if __name__ == "__main__":
    unittest.main()
