"""Client rules for idempotent uploads: Save to Data map, quick action imports and chat uploads.

Runs app.js, workspace.js and actions.js in Node with a fake DOM and a fetch whose
replies the test fails, malforms and delays. No browser, server or network.

An unconfirmed upload keeps one request_id for the exact payload, so an unchanged
retry is deduplicated by the server. An edited payload, a definite rejection or a
confirmed upload starts a new ID. A failed reload after a confirmed upload is
reported as a saved copy, not as a failure.
"""

from pathlib import Path
import shutil
import subprocess
import unittest


class UploadClientTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which("node"), "Node is optional")
    def test_upload_idempotency(self):
        cases = ("saveRetryReusesId", "saveEditGetsNewId", "saveDefiniteRejection", "saveRefreshFails",
                 "saveMalformedReply", "importRetryReusesId", "importRefreshFails", "importChangedFiles",
                 "quickActionRetry", "quickActionKeepsForm", "boundedMemory")
        for case in cases:
            with self.subTest(case=case):
                result = subprocess.run(["node", "-e", CLIENT, case], text=True, capture_output=True,
                                        timeout=15, cwd=Path(__file__).resolve().parents[1] / "web")
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn("upload assertions complete", result.stdout)


CLIENT = r"""
const assert = require('node:assert/strict');
const vm = require('node:vm'), fs = require('node:fs');
const A = 'a'.repeat(32), F = 'f'.repeat(32), G = '9'.repeat(32);
const HEX = /^[0-9a-f]{32}$/;
const elements = {}, docEvents = {}, pending = [], stored = [], inspected = [];
let randomCalls = 0;
function makeEl(id) {
  return {
    id, value: '', hidden: false, disabled: false, innerHTML: '', textContent: '', title: '',
    placeholder: '', readOnly: false, style: {}, dataset: {}, open: false, listeners: {},
    scrollHeight: 0, clientHeight: 0, scrollTop: 0, isConnected: true, inert: false,
    classList: {toggle() {}, add() {}, remove() {}, contains: () => false},
    setAttribute() {}, removeAttribute() {}, focus() {}, select() {}, blur() {}, click() {},
    setCustomValidity() {}, reportValidity: () => true, setSelectionRange() {},
    addEventListener(name, fn) { (this.listeners[name] ??= []).push(fn); },
    removeEventListener(name, fn) { const l = this.listeners[name] || []; if (l.includes(fn)) l.splice(l.indexOf(fn), 1); },
    contains: () => false, querySelector: () => makeEl('child'), querySelectorAll: () => [],
    insertAdjacentHTML() {}, replaceChildren() {}, showModal() { this.open = true; }, close() { this.open = false; },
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
  removeEventListener(name, fn) { const l = docEvents[name] || []; if (l.includes(fn)) l.splice(l.indexOf(fn), 1); },
  createElement: () => makeEl('a'), body: {append() {}},
};
const ctx = vm.createContext({
  document: doc, location, console, TextDecoder, Blob,
  window: {history: {pushState(a, b, h) { location.hash = h; }, replaceState(a, b, h) { location.hash = h; }},
           addEventListener() {}, open() {}},
  navigator: {platform: 'Linux', clipboard: {writeText: async () => {}}},
  // Record every persistent write. Upload contents must never appear here.
  localStorage: {getItem: () => null, setItem(k, v) { stored.push(String(k) + '=' + String(v)); }},
  matchMedia: () => ({matches: true, addEventListener() {}}),
  performance: {now: () => 0}, setTimeout: () => 0, clearTimeout() {},
  crypto: {getRandomValues(a) { randomCalls++; for (let i = 0; i < a.length; i++) a[i] = (i * 37 + randomCalls * 101) & 255; return a; }},
  confirm: () => true,
  inspect: async (id) => { inspected.push(id); },
  fetch: (url, opts) => new Promise((resolve, reject) =>
    pending.push({url, body: JSON.parse(opts.body), resolve, reject, done: false})),
});
const run = (code) => vm.runInContext(code, ctx);
run(fs.readFileSync('app.js', 'utf8'));
run(fs.readFileSync('workspace.js', 'utf8'));
run(fs.readFileSync('actions.js', 'utf8'));

const flush = async () => { for (let i = 0; i < 20; i++) await new Promise((r) => setImmediate(r)); };
const open = (path) => pending.filter((r) => !r.done && r.url === '/api/' + path);
function take(path) {
  const r = open(path)[0];
  assert.ok(r, 'expected ' + path + ', open: ' + JSON.stringify(pending.filter((q) => !q.done).map((q) => q.url)));
  r.done = true;
  return r;
}
const reply = (r, body, status = 200) => r.resolve({ok: status < 400, status, json: async () => body});
const base = (files = []) => ({
  chats: [{id: A, title: 'Title A', updated: 1, pinned: false, count: 1}], files, jobs: [], events: [], reviews: [],
  prefs: {cloud: 'ask', stream: true}, prefs_revision: 'rev1',
  inventory: {online: true, models: [{name: 'm', size: 1}], cloud: []},
  host: {os: 'Linux', arch: 'x', guest: false}, harnesses: [], cloud_models: {},
});
const turnA = {id: '1'.repeat(32), question: 'Question A', answer: 'Original answer', status: 'done',
  model: 'm', events: [], harness: 'direct', reason: ''};
async function sync(files = [], turns = [turnA]) {
  await flush();
  reply(take('sync'), {revision: 'r' + Math.random(), state: base(files), turns});
}
async function syncNow() {
  const p = run('refresh(true)');
  await sync();
  await p;
}
const rest = (body) => { const copy = {...body}; delete copy.request_id; delete copy.replay_only; return copy; };
const SECRET = 'Distinctive private body text';

// --- Save to Data map ---
function openSave(text = SECRET) {
  run(`saveAnswer('${turnA.id}')`);
  elements['answer-body'].value = text;
  $el('save-note').textContent = '';
}
const save = () => elements['save-answer'].onsubmit({preventDefault() {}});
async function saveAttempt() {
  const p = save();
  await flush();
  return {p, req: take('upload')};
}

// --- Chat uploads ---
const fileItem = (name, text) => ({name, size: text.length, arrayBuffer: async () => new TextEncoder().encode(text)});
async function startImport(texts) {
  ctx.testFiles = texts.map((t, i) => fileItem('f' + i + '.txt', t));
  let error = null;
  const p = run('upload(testFiles, true)').catch((err) => { error = err; });
  await flush();
  return {req: take('upload-many'), done: async () => { await p; return error; }};
}

// --- Quick actions ---
const LONG = 'Selection line. '.repeat(500);
function openQuick() {
  run(`showActions([], ${JSON.stringify(LONG)}, 'summarize', true)`);
}
const submitQuick = () => elements['action-form'].listeners.submit.at(-1)({preventDefault() {}});

function noContentRetained() {
  const held = JSON.stringify(run('Array.from(uploadOps)'));
  const entries = JSON.parse(held);
  assert.ok(entries.length <= 16);
  for (const [fingerprint, request] of entries) {
    assert.match(fingerprint, /^[0-9]{1,8}:[a-f0-9]{1,8}:[a-f0-9]{1,8}$/);
    assert.match(request, HEX);
  }
  for (const marker of [SECRET, 'Selection line', 'file body']) assert.ok(!held.includes(marker));
  for (const entry of stored) for (const marker of [SECRET, 'Selection line', 'file body'])
    assert.ok(!entry.includes(marker), 'upload content written to browser storage');
}

const cases = {
  async saveRetryReusesId() {
    openSave();
    const first = await saveAttempt();
    assert.match(first.req.body.request_id, HEX);
    assert.equal(first.req.body.replay_only, false);
    assert.deepEqual(rest(first.req.body), {name: 'Answer-111111.md', content: SECRET});
    first.req.reject(new TypeError('connection reset'));
    await first.p;
    assert.match(elements['save-note'].textContent, /may already be saved/);
    assert.equal(elements['save-answer'].inert, false);
    assert.equal(elements['answer-body'].value, SECRET, 'edits stay in the form');
    noContentRetained();
    // A 5xx is still uncertain: same ID again.
    const second = await saveAttempt();
    assert.deepEqual(second.req.body, {...first.req.body, replay_only: true});
    reply(second.req, {error: 'Internal error'}, 500);
    await second.p;
    assert.match(elements['save-note'].textContent, /may already be saved/);
    // The unchanged retry is replayed by the server.
    const third = await saveAttempt();
    assert.deepEqual(third.req.body, {...first.req.body, replay_only: true});
    reply(third.req, {id: F, replayed: true});
    await sync([{id: F, name: 'Answer-111111.md', size: 1, chars: 1}]);
    await third.p;
    assert.deepEqual(inspected, [F]);
    assert.equal(run('uploadOps.size'), 0);
    // A deliberate extra save after success is a new copy.
    const extra = await saveAttempt();
    assert.notEqual(extra.req.body.request_id, first.req.body.request_id);
    assert.deepEqual(rest(extra.req.body), rest(first.req.body));
    reply(extra.req, {id: G});
    await sync();
    await extra.p;
    assert.deepEqual(inspected, [F, G]);
  },
  async saveEditGetsNewId() {
    openSave();
    const first = await saveAttempt();
    first.req.reject(new TypeError('offline'));
    await first.p;
    elements['answer-body'].value = SECRET + ' edited';
    const edited = await saveAttempt();
    assert.notEqual(edited.req.body.request_id, first.req.body.request_id);
    assert.equal(edited.req.body.content, SECRET + ' edited');
    edited.req.reject(new TypeError('offline'));
    await edited.p;
    // Changing it back returns to the original unconfirmed request.
    elements['answer-body'].value = SECRET;
    const back = await saveAttempt();
    assert.equal(back.req.body.request_id, first.req.body.request_id);
    back.req.reject(new TypeError('offline'));
    await back.p;
    // A renamed file is also a different payload.
    elements['answer-name'].value = 'Renamed.md';
    const renamed = await saveAttempt();
    assert.equal(renamed.req.body.name, 'Renamed.md');
    assert.notEqual(renamed.req.body.request_id, first.req.body.request_id);
    assert.notEqual(renamed.req.body.request_id, edited.req.body.request_id);
    reply(renamed.req, {id: F});
    await sync();
    await renamed.p;
    noContentRetained();
  },
  async saveDefiniteRejection() {
    openSave();
    const first = await saveAttempt();
    reply(first.req, {error: 'Storage is full.'}, 400);
    await first.p;
    assert.equal(elements['save-note'].textContent, 'Storage is full.');
    assert.equal(run('uploadOps.size'), 0);
    const retry = await saveAttempt();
    assert.notEqual(retry.req.body.request_id, first.req.body.request_id);
    reply(retry.req, {id: F});
    await sync();
    await retry.p;
  },
  async saveRefreshFails() {
    openSave();
    const first = await saveAttempt();
    reply(first.req, {id: F});
    await flush();
    take('sync').reject(new TypeError('network lost'));
    await first.p;
    const note = elements['save-note'].textContent;
    assert.match(note, /Copy saved to Data map/);
    assert.doesNotMatch(note, /may already|Could not reach/);
    assert.equal(elements['save-answer'].inert, false);
    assert.equal(run('uploadOps.size'), 0);
    assert.deepEqual(inspected, []);
    // Saving again is now a deliberate extra copy.
    const extra = await saveAttempt();
    assert.notEqual(extra.req.body.request_id, first.req.body.request_id);
    reply(extra.req, {id: G});
    await sync();
    await extra.p;
  },
  async saveMalformedReply() {
    openSave();
    const first = await saveAttempt();
    reply(first.req, {id: ''});
    await first.p;
    assert.match(elements['save-note'].textContent, /may already be saved/);
    const retry = await saveAttempt();
    assert.equal(retry.req.body.request_id, first.req.body.request_id);
    reply(retry.req, {id: F, replayed: true});
    await sync();
    await retry.p;
    assert.deepEqual(inspected, [F]);
  },

  async importRetryReusesId() {
    const texts = ['file body one', 'file body two'];
    const first = await startImport(texts);
    assert.match(first.req.body.request_id, HEX);
    assert.equal(first.req.body.replay_only, false);
    assert.deepEqual(rest(first.req.body).items.map((i) => i.content), texts);
    first.req.reject(new TypeError('connection reset'));
    const error = await first.done();
    assert.ok(error?.uncertain);
    assert.match(error.message, /Import the same files again/);
    assert.equal(run('attached.length'), 0);
    assert.equal(run('importing'), false);
    noContentRetained();
    for (const ids of [[F, F], [F, null], [F, 'bad'], [G]]) {
      const bad = await startImport(texts);
      assert.deepEqual(bad.req.body, {...first.req.body, replay_only: true});
      reply(bad.req, {ids});
      assert.ok((await bad.done())?.uncertain);
      assert.equal(run('attached.length'), 0);
    }
    // The writer picks the same files again: same ID, replayed by the server.
    const again = await startImport(texts);
    assert.deepEqual(again.req.body, {...first.req.body, replay_only: true});
    reply(again.req, {ids: [F, G], replayed: true});
    const files = [{id: F, name: 'f0.txt', size: 1, chars: 1}, {id: G, name: 'f1.txt', size: 1, chars: 1}];
    await sync(files, []);
    assert.equal(await again.done(), null);
    assert.deepEqual(Array.from(run('attached')), [F, G]);
    assert.equal(run('uploadOps.size'), 0);
  },
  async importRefreshFails() {
    const first = await startImport(['file body one']);
    reply(first.req, {ids: [F]});
    await flush();
    take('sync').reject(new TypeError('network lost'));
    assert.equal(await first.done(), null, 'a confirmed import is not reported as failed');
    assert.deepEqual(Array.from(run('attached')), [F]);
    assert.match(elements.message.textContent, /Files imported/);
    assert.equal(run('importing'), false);
    assert.equal(run('uploadOps.size'), 0);
    // A deliberate second import of the same file is a new copy.
    run('attached = []');
    const extra = await startImport(['file body one']);
    assert.notEqual(extra.req.body.request_id, first.req.body.request_id);
    reply(extra.req, {ids: [G]});
    await sync([{id: G, name: 'f0.txt', size: 1, chars: 1}], []);
    assert.equal(await extra.done(), null);
  },
  async importChangedFiles() {
    const first = await startImport(['file body one']);
    first.req.reject(new TypeError('offline'));
    await first.done();
    const changed = await startImport(['file body one, revised']);
    assert.notEqual(changed.req.body.request_id, first.req.body.request_id);
    reply(changed.req, {error: 'Pick a non-empty text file.'}, 400);
    const error = await changed.done();
    assert.equal(error.message, 'Pick a non-empty text file.');
    // The rejected payload forgets its ID; the original unconfirmed one keeps its own.
    assert.equal(run('uploadOps.size'), 1);
    const original = await startImport(['file body one']);
    assert.equal(original.req.body.request_id, first.req.body.request_id);
    reply(original.req, {ids: [F]});
    await sync([{id: F, name: 'f0.txt', size: 1, chars: 1}], []);
    assert.equal(await original.done(), null);
    assert.equal(run('uploadOps.size'), 0);
  },

  async quickActionRetry() {
    openQuick();
    let submitting = submitQuick();
    await flush();
    const first = take('upload-many');
    assert.match(first.body.request_id, HEX);
    assert.deepEqual(rest(first.body), {items: [{name: 'Selection.txt', content: LONG}]});
    first.reject(new TypeError('connection reset'));
    await submitting;
    assert.match(elements['action-note'].textContent, /Import & draft again/);
    assert.equal(run('locked'), false);
    assert.equal(elements['action-form'].inert, false);
    assert.equal(elements.modal.open, true, 'the form and its edits stay open');
    noContentRetained();
    submitting = submitQuick();
    await flush();
    const retry = take('upload-many');
    assert.deepEqual(retry.body, {...first.body, replay_only: true});
    reply(retry, {ids: [F], replayed: true});
    await sync([{id: F, name: 'Selection.txt', size: LONG.length, chars: LONG.length}], []);
    await submitting;
    assert.deepEqual(Array.from(run('attached')), [F]);
    assert.equal(run('chat'), '');
    assert.equal(elements.prompt.value.trim().length > 0, true);
    assert.equal(run('uploadOps.size'), 0);
    // The same selection imported again later is a deliberate new copy.
    openQuick();
    submitting = submitQuick();
    await flush();
    const extra = take('upload-many');
    assert.notEqual(extra.body.request_id, first.body.request_id);
    reply(extra, {ids: [G]});
    await sync([{id: G, name: 'Selection.txt', size: 1, chars: 1}], []);
    await submitting;
  },
  async quickActionKeepsForm() {
    openQuick();
    const before = (docEvents.click || []).length;
    const submitting = submitQuick();
    await flush();
    const req = take('upload-many');
    // While the import is unsettled a backdrop click must not dismiss the form.
    const guards = (docEvents.click || []).slice(before);
    assert.equal(guards.length, 1);
    let stopped = false;
    guards[0]({target: elements.modal, stopPropagation() { stopped = true; }});
    assert.equal(stopped, true);
    stopped = false;
    guards[0]({target: makeEl('inner'), stopPropagation() { stopped = true; }});
    assert.equal(stopped, false);
    reply(req, {ids: [F]});
    await flush();
    // The import is confirmed: a failed refresh is reported as a saved draft.
    take('sync').reject(new TypeError('network lost'));
    await submitting;
    assert.equal((docEvents.click || []).length, before, 'guard removed');
    assert.match(elements.message.textContent, /Draft saved in this tab/);
    assert.deepEqual(Array.from(run('attached')), [F]);
    assert.equal(run('locked'), false);
  },

  async boundedMemory() {
    openSave();
    for (let i = 0; i < 40; i++) {
      elements['answer-body'].value = SECRET + ' ' + i;
      const attempt = await saveAttempt();
      attempt.req.reject(new TypeError('offline'));
      await attempt.p;
    }
    assert.ok(run('uploadOps.size') <= 16);
    noContentRetained();
    // The most recent unconfirmed payload still reuses its ID.
    const last = pending.filter((r) => r.url === '/api/upload').at(-1).body;
    const retry = await saveAttempt();
    assert.equal(retry.req.body.request_id, last.request_id);
    reply(retry.req, {id: F});
    await sync();
    await retry.p;
  },
};

(async () => {
  await syncNow();
  await cases[process.argv[1]]();
  console.log('upload assertions complete');
})().catch((err) => { console.error(err); process.exitCode = 1; });
"""


if __name__ == "__main__":
    unittest.main()
