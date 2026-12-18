"""Verify incremental workspace reads without Ollama or a persistent user profile."""

from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from system.engine import Engine
from system.store import uid


class WorkspaceSync(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.engine = Engine(folder.name)
        self.store = self.engine.store
        for method, result in (
            ("system.providers.inventory", {"models": [], "online": False, "cloud": []}),
            ("system.compute.hardware", {"thermal": "nominal", "cpu_count": 4}),
        ):
            stub = patch(method, return_value=result)
            stub.start()
            self.addCleanup(stub.stop)
        self.chat = uid()
        self.job = self.store.new_job(self.chat, "question", "test")
        self.store.update(self.job, "running")
        self.engine.active[self.job] = dict(chat=self.chat, partial="one", progress=None)

    def sync(self, **request):
        return self.engine.change("sync", {"chat": self.chat, **request})

    def test_live_poll_does_not_touch_disk_or_models(self):
        first = self.sync()
        self.assertEqual(first["turns"][0]["answer"], "one")
        self.engine.active[self.job]["partial"] = "one two"
        pull = self.store.new_job(uid(), "download", "test", "download")
        self.engine.active[pull] = dict(chat=None, pull=True, progress={"completed": 7})
        revision = self.sync()["revision"]
        with patch.object(self.store, "connect", side_effect=AssertionError), \
             patch.object(self.engine, "inventory", side_effect=AssertionError), \
             patch("system.compute.hardware", side_effect=AssertionError):
            result = self.sync(since=revision, brief=True)
        self.assertEqual(result, {"updates": {
            self.job: {"answer": "one two"}, pull: {"progress": {"completed": 7}}
        }})

    def test_idle_poll_skips_history_and_commits_refresh_it(self):
        revision = self.sync()["revision"]
        with patch.object(self.store, "messages", side_effect=AssertionError):
            result = self.sync(since=revision)
        self.assertIn("state", result)
        self.assertNotIn("turns", result)
        self.store.update(self.job, "done", answer="finished")
        self.engine.active.clear()
        result = self.sync(since=revision, brief=True)
        self.assertNotEqual(result["revision"], revision)
        self.assertEqual(result["turns"][0]["answer"], "finished")
        self.assertEqual(result["state"]["jobs"][0]["status"], "done")

    def test_versions_are_scoped_to_chat_and_server(self):
        revision = self.sync()["revision"]
        other_id = uid()
        other = self.sync(since=revision, brief=True, chat=other_id)
        self.assertEqual(other["turns"], [])
        self.assertEqual(self.sync(since=other["revision"], chat="", brief=True)["turns"], [])
        updates = self.sync(since=other["revision"], chat=other_id, brief=True)
        self.assertEqual(updates, {"updates": {}})
        with self.assertRaises(ValueError):
            self.sync(chat="invalid")
        self.engine = Engine(self.store.home)
        restarted = self.sync(since=revision, brief=True)
        self.assertEqual(restarted["turns"][0]["status"], "interrupted")

    def test_rolled_back_write_does_not_publish_a_new_cursor(self):
        revision = self.sync()["revision"]
        with self.assertRaises(RuntimeError):
            with self.store.connect() as db:
                db.execute("DELETE FROM jobs")
                raise RuntimeError("rollback")
        self.assertEqual(self.sync()["revision"], revision)
        self.assertEqual(len(self.store.messages(self.chat)), 1)

    @unittest.skipUnless(shutil.which("node"), "Node is optional")
    def test_client_polling(self):
        subprocess.run(["node", "-e", CLIENT], check=True, timeout=20,
                       cwd=Path(__file__).resolve().parents[1] / "web")


CLIENT = r"""
const assert = require('node:assert/strict');
const elements = {}, events = {}, timers = new Map(), requests = [];
let now = 0, reply, draws = 0;
const doc = {
  hidden: false, querySelectorAll: () => [],
  addEventListener(name, callback) { (events[name] ??= []).push(callback); },
  getElementById(id) {
    if (id === 'torus') return null;
    return elements[id] ??= {
      addEventListener() {}, querySelector() {}, setAttribute() {},
      classList: {toggle() {}, add() {}}, hidden: true,
    };
  },
};
const context = require('node:vm').createContext({
  document: doc, performance: {now: () => now},
  matchMedia: () => ({addEventListener() {}}), cancelAnimationFrame() {},
  setTimeout: (cb, ms) => (timers.set(cb, ms), cb), clearTimeout: cb => timers.delete(cb),
  fetch: async (url, opts) => {
    requests.push([url, JSON.parse(opts.body)]);
    return {ok: true, json: async () => reply};
  },
});
const run = text => require('node:vm').runInContext(text, context);
run(require('node:fs').readFileSync('app.js', 'utf8'));
context.render = () => draws++;
function visibility(hidden) {
  doc.hidden = hidden;
  for (const fn of events.visibilitychange) fn();
}
(async () => {
  reply = {revision: 'r', state: {jobs:[{id:'j',status:'running'}]}, turns:[{id:'j',answer:''}]};
  await run('tick()');
  assert.equal(draws, 1);
  assert.deepEqual([...timers.values()], [350]);
  now = 350;
  reply = {updates:{j:{answer:'<plain text>'}}};
  await run('tick()');
  assert.equal(requests[1][0], '/api/sync');
  assert.equal(requests[1][1].since, 'r');
  assert.equal(requests[1][1].brief, true);
  assert.equal(elements['response-j'].textContent, '<plain text>');
  assert.equal(draws, 1);
  visibility(true);
  assert.equal(timers.size, 0);
  await run('tick()');
  assert.equal(requests.length, 2);
  reply = {revision:'s', state: {jobs:[{status:'approval'}]}, turns:[]};
  visibility(false);
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(requests.length, 3);
  assert.equal(requests[2][1].brief, false);
  assert.equal(draws, 2);
  assert.deepEqual([...timers.values()], [5000]);
  visibility(true);
  run("state = undefined; revision = ''");
  await run('tick()');
  assert.equal(requests.length, 4);
  assert.equal(draws, 3);
  assert.equal(timers.size, 0);
  await run('tick()');
  assert.equal(requests.length, 4);
  visibility(false);
  await new Promise(resolve => setImmediate(resolve));
  reply = {revision:'cli', state:{jobs:[{status:'running',model:'codex-cli'}]},
           turns:[{id:'x',model:'codex-cli',status:'running',answer:''}]};
  await run('tick()');
  assert.deepEqual([...timers.values()], [140]);
  visibility(true);
  assert.deepEqual([...timers.values()], [1000]);
  reply = {revision:'finished', state:{jobs:[{status:'done',model:'codex-cli'}]},
           turns:[{id:'x',model:'codex-cli',status:'done',answer:'ready'}]};
  await run('tick()');
  assert.equal(run('turns[0].answer'), 'ready');
  assert.equal(timers.size, 0);
})().catch(e => {console.error(e); process.exitCode = 1});
"""
