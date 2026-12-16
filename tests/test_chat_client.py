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

    @unittest.skipUnless(shutil.which("node"), "Node is optional")
    def test_draft_and_navigation_races(self):
        cases = ("inactiveDeletion", "multipleDeletions", "lostReceiptDraft", "lateMove",
                 "lateFile", "lateModel", "pendingControls", "stopControls",
                 "failedSyncAfterDelete", "fileDeleteDuringDraft", "lateDeleteDialog",
                 "deletedEvents", "visibleTurn", "cloudStatus", "uploadOverflow",
                 "replacedDuringUpload", "editedWhileUncertain", "staleFollowUp", "retryAfterAdvance")
        for case in cases:
            with self.subTest(case=case):
                result = subprocess.run(["node", "-e", RACES, case], text=True, capture_output=True,
                                        timeout=15, cwd=Path(__file__).resolve().parents[1] / "web")
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn("client assertions complete", result.stdout)


SHELL = r"""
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

"""

CLIENT = SHELL + r"""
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


RACES = SHELL + r"""
const id1 = '1'.repeat(32);
const full = (ids = [A, B]) => base({
  chats: chats(...ids), files: [{id: id1, name: 'a.txt', size: 1, chars: 1}],
});
async function jump(key, snapshot = full()) {
  const p = run(`go("chat","${key}")`);
  await sync(snapshot, key ? (key === A ? [turnA] : [turnB]) : []);
  await p;
}
async function moveDraft(snapshot) {
  const p = run('action("orphan-move","")');
  await flush();
  if (open('sync').length) await sync(snapshot, []);
  await p;
}
async function noReceipt() {
  type('lost receipt');
  const sending = submit();
  await flush();
  const req = take('submit');
  req.reject(Error('offline'));
  await sending;
  return req.body;
}
function fullWithUploads(files) {
  const snapshot = full();
  snapshot.files.push(...files);
  return snapshot;
}
async function startUpload(count) {
  ctx.TextDecoder = TextDecoder;
  const files = Array.from('def0'.slice(0, count), letter =>
    ({id: letter.repeat(32), name: letter + '.txt', size: 3, chars: 3}));
  ctx.testFiles = files.map(f => ({...f, arrayBuffer: async () => new Uint8Array([97, 98, 99])}));
  type('Draft before upload');
  const upload = run('upload(testFiles, true)');
  await flush();
  return {files, request: take('upload-many'), upload};
}
const cases = {
  async staleFollowUp() {
    await jump(A);
    type('Before the new reply');
    await run(`action("usefile","${id1}")`);
    const sending = submit();
    await flush();
    const req = take('submit');
    assert.equal(req.body.expected_last_turn, turnA.id);
    reply(req, {error: 'Conversation changed.', code: 'stale_turn'}, 400);
    await flush();
    assert.equal(elements.send.disabled, true, 'Do not send against a stale transcript');
    assert.equal(elements.prompt.value, 'Before the new reply');
    await sync(full(), [turnA, turn(5, 'From the phone')]);
    await sending;
    await flush();
    assert.equal(elements.send.disabled, false);
    assert.equal(elements.prompt.value, 'Before the new reply');
    assert.deepEqual(Array.from(run('attached')), [id1]);
    assert.match(elements.pane.innerHTML, /From the phone/);
    assert.equal(open('submit').length, 0);
  },
  async retryAfterAdvance() {
    await jump(A);
    const original = await noReceipt();
    const check = run('action("check-status","")');
    await flush();
    reply(take('submission-status'), {receipt: null});
    await check;
    // The server accepted the first attempt just after the status lookup.
    const accepted = turn(7, original.prompt);
    await syncNow(full(), [turnA, accepted]);
    const sending = submit();
    await flush();
    const retry = take('submit');
    assert.deepEqual(retry.body, original);
    reply(retry, {id: accepted.id, chat: A});
    await sync(full(), [turnA, accepted]);
    await sending;
    assert.equal(elements.prompt.value, '');
    assert.equal(open('submit').length, 0);
  },
  async uploadOverflow() {
    const {files, request, upload} = await startUpload(4);
    await run(`action("usefile","${id1}")`);
    reply(request, {ids: files.map(f => f.id)});
    await sync(fullWithUploads(files), []);
    await upload;
    assert(run('attached.length') <= 4, 'Fifth attachment would block server acceptance');
    assert.equal(new Set(run('attached')).size, run('attached.length'));
  },
  async replacedDuringUpload() {
    const {files, request, upload} = await startUpload(1);
    const clear = run('action("new", "")');
    await flush();
    if (open('sync').length) await sync(full(), []);
    await clear;
    const replaced = elements.prompt.value === '';
    if (replaced) type('Unrelated new draft');
    reply(request, {ids: [files[0].id]});
    await sync(fullWithUploads(files), []);
    await upload;
    if (replaced) assert.equal(run('attached.length'), 0, 'The old upload is for a different draft');
    else assert.equal(elements.prompt.value, 'Draft before upload');
  },
  async editedWhileUncertain() {
    await noReceipt();
    type('Independent blank draft');
    const check = run('action("check-status", "")');
    await flush();
    reply(take('submission-status'), {receipt: {chat: A, id: turnA.id}});
    await flush();
    if (open('sync').length) await sync(full(), run('chat') === A ? [turnA] : []);
    await check;
    if (run('chat') === A) await jump('');
    assert.equal(elements.prompt.value, 'Independent blank draft');
  },
  async cloudStatus() {
    const reviewing = base({reviews: [{id: R, chat: A, model: 'openai', title: 'Q'}]});
    await syncNow(reviewing, []);
    const opening = run(`review('${R}')`);
    await flush();
    reply(take('review'), {id: R, chat: A, model: 'openai', provider_model: 'gpt-x',
      message: 'Private', digest: 'd'.repeat(64)});
    await opening;
    assert.ok(run('consent'));
    let notice = '';
    $el('review-message').insertAdjacentHTML = (_, markup) => { notice = markup; };
    // A second device has sent the request. No claim of non-delivery is safe.
    await syncNow(base({jobs: [{...turnA, id:R, chat:A, kind:'chat', title:'Private', model:'openai'}]}), []);
    assert.equal(run('consent'), null);
    assert.doesNotMatch(notice + elements.inside.innerHTML, /nothing was sent/i);
  },

  async inactiveDeletion() {
    await jump(A);
    type('unsent A');
    await jump(B);
    type('unsent B');
    await syncNow(full([B]), [turnB]);
    assert.match(elements.extras.innerHTML, /orphan-move/);
    assert.equal(elements.prompt.value, 'unsent B');
    await moveDraft(full([B]));
    assert.equal(elements.prompt.value, 'unsent A');
    await jump(B, full([B]));
    assert.equal(elements.prompt.value, 'unsent B');
  },
  async multipleDeletions() {
    await jump(A);
    type('unsent A');
    await run(`action("usefile","${id1}")`);
    await syncNow(full([B]), []);
    await jump(B, full([B]));
    type('unsent B');
    // Declining to replace an existing draft must not discard the later one either.
    ctx.confirm = () => false;
    await syncNow(full([]), []);
    ctx.confirm = () => true;
    const recovered = {};
    for (let n = 0; n < 2; ++n) {
      assert.match(elements.extras.innerHTML, /orphan-move/);
      await moveDraft(full([]));
      recovered[elements.prompt.value] = Array.from(run('attached'));
    }
    assert.deepEqual(recovered, {'unsent A': [id1], 'unsent B': []});
    assert.doesNotMatch(elements.extras.innerHTML, /orphan-move/);
  },
  async lostReceiptDraft() {
    const req = await noReceipt();
    assert.equal(req.expected_last_turn, undefined);
    // Chat A was created by the server despite the lost response. It has its own draft.
    await jump(A);
    type('follow-up in A');
    await run(`action("usefile","${id1}")`);
    await jump('');
    const checking = run('action("check-status","")');
    await flush();
    reply(take('submission-status'), {receipt: {id: turnA.id, chat: A}});
    await sync(full(), [turnA]);
    await checking;
    if (run('chat') !== A) await jump(A);
    assert.equal(elements.prompt.value, 'follow-up in A');
    assert.deepEqual(Array.from(run('attached')), [id1]);
  },
  async lateMove() {
    await jump(A);
    type('unsent A');
    await syncNow(full([B]), []);
    await jump(B, full([B]));
    const moving = run('action("orphan-move","")');
    await flush();
    const late = take('sync');
    await jump(B, full([B]));
    reply(late, {revision: 'late', state: full([B]), turns: []});
    await moving;
    assert.equal(run('chat'), B);
    assert.equal(elements.prompt.value, '');
  },
  async lateFile() { await lateAction('usefile', id1, 'data'); },
  async lateModel() { await lateAction('use', 'openai', 'library'); },
  async pendingControls() {
    await jump(A);
    type('unsent A');
    await syncNow(full([B]), []);
    await jump(B, full([B]));
    run("toast('Old message')");
    await noReceipt();
    assert.equal(elements.message.hidden, true, 'A floating warning covers Check status on phones');
    assert.match(elements.extras.innerHTML, /role="status"[^>]*>[^<]*may have been sent/);
    assert.match(elements.extras.innerHTML, /check-status/);
    assert.match(elements.extras.innerHTML, /orphan-move/);
  },
  async stopControls() {
    await jump(A);
    type('unsent A');
    await syncNow(full([B]), []);
    await jump(B, full([B]));
    await syncNow(full([B]), [{...turnB, status: 'running'}]);
    assert.match(elements.extras.innerHTML, /data-act="stop"/);
    assert.match(elements.extras.innerHTML, /orphan-move/);
  },
  async fileDeleteDuringDraft() {
    await jump(A);
    type('Use the attached notes');
    await run(`action("usefile","${id1}")`);
    const del = run(`action("delete-file","${id1}")`);
    await flush();
    reply(take('delete'), {});
    await flush();
    take('sync').reject(Error('network lost'));
    await del.catch(() => {});
    assert.equal(run('state.files.length'), 0);
    assert.deepEqual(Array.from(run('attached')), [id1]);
    assert.equal(elements.send.disabled, true);
    assert.match(elements.attached.innerHTML, /a.txt.*Unavailable/);
    assert.equal(elements.prompt.value, 'Use the attached notes');
    await syncNow(base(), [turnA]);
    await submit();
    assert.equal(open('submit').length, 0);
    await run(`action("detach","${id1}")`);
    assert.equal(elements.send.disabled, false);
  },
  async lateDeleteDialog() {
    await jump(A);
    run('modal("File details", "Old")');
    const del = run(`action("delete-file","${id1}")`);
    await flush();
    run('close(); modal("Context", "New edits")');
    reply(take('delete'), {});
    await sync(base(), [turnA]);
    await del;
    assert.equal(elements.modal.open, true);
    assert.match(elements.inside.innerHTML, /New edits/);
  },
  async deletedEvents() {
    await jump(A);
    const snapshot = full();
    snapshot.jobs = [{...turnA, kind:'chat', chat:A}, {...turnB, kind:'chat', chat:B}];
    snapshot.events = [{job:turnA.id, label:'deleted'}, {job:turnB.id, label:'kept'}];
    await syncNow(snapshot, [turnA]);
    const del = run(`action("delete-chat","${A}")`);
    await flush();
    reply(take('delete'), {});
    await flush();
    take('sync').reject(Error('network lost'));
    await del.catch(() => {});
    assert.deepEqual(Array.from(run('state.events'), e => e.label), ['kept']);
  },
  async failedSyncAfterDelete() {
    await jump(A);
    type('unsent A');
    const del = run(`action("delete-chat","${A}")`);
    await flush();
    reply(take('delete'), {});
    await flush();
    take('sync').reject(Error('network lost'));
    await del.catch(() => {});
    assert.doesNotMatch(elements.pane.innerHTML, /Question A/);
    assert.equal(run('chat'), '');
    assert.match(elements.extras.innerHTML, /orphan-move/);
  },
  async visibleTurn() {
    await jump(A);
    const last = turn(3, 'Newer question');
    await syncNow(full(), [turnA, last]);
    const req = await noReceipt();
    assert.equal(req.expected_last_turn, last.id);
    assert.equal(req.chat, A);
  },
};
async function lateAction(action, id, screen) {
  await jump(A);
  run(`view="${screen}"`);
  const adding = run(`action("${action}","${id}")`);
  await flush();
  const late = take('sync');
  await jump(B);
  reply(late, {revision: 'late', state: full(), turns: [turnA]});
  await adding;
  assert.equal(run('chat'), B);
  assert.equal(run('attached.length'), 0);
  assert.equal(run('model'), 'auto');
}
(async () => {
  await syncNow(full(), []);
  await cases[process.argv[1]]();
  console.log('client assertions complete');
})().catch((err) => { console.error(err); process.exitCode = 1; });
"""


if __name__ == "__main__":
    unittest.main()
