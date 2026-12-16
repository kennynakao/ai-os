"""Exercise local context without a network, a real model or user data."""

from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import threading
import unittest
from unittest.mock import patch

from system.engine import Engine
from system.memory import LIMIT, Memory
from system.store import Store


class ContextTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = Store(tmp.name)
        self.memory = Memory(self.store)

    def save(self, text, enabled, version):
        return self.memory.change("save", dict(text=text, enabled=enabled, version=version))

    def test_explicit_opt_in_survives_restart_and_can_be_paused(self):
        self.assertEqual(self.memory.change("get", {}),
                         dict(text="", enabled=False, version=0, limit=LIMIT))
        self.assertEqual(self.memory.background(), "")
        note = "Migrate only checkout.\n保持原有路由。"
        self.save(" " + note + " ", False, 0)
        self.assertEqual(self.memory.background(), "")
        self.save(note, True, 1)
        another = Memory(Store(self.store.home))
        self.assertEqual(another.background(), note)
        self.save(note, False, 2)
        self.assertEqual(another.background(), "")
        self.assertEqual(another.change("get", {})["text"], note)
        self.save("", False, 3)
        self.assertEqual(another.change("get", {})["text"], "")
        self.assertEqual(another.background(), "")

    def test_absent_from_sync_prefs_search_and_events(self):
        marker = "unpublished-local-marker"
        self.save(marker, True, 0)
        self.assertNotIn(marker, json.dumps(self.store.state()))
        self.assertNotIn(marker, json.dumps(self.store.prefs()))
        self.assertEqual(self.store.search(marker), {"matches": []})

    def test_unknown_and_invalid_edits_do_not_overwrite_note(self):
        note = "🍀" * LIMIT
        self.save(note, True, 0)
        with self.assertRaises(ValueError):
            self.memory.change("export", {})
        for bad in [
            (note + "a", False, 1), (123, False, 1), ("\0", True, 1),
            ("\ud800", False, 1), ("  ", True, 1), ("edit", "false", 1),
            ("edit", 0, 1), ("edit", False, True), ("edit", False, 1.0),
            ("edit", False, 2**80), ("edit", False, -1), ("", False, 0)
        ]:
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                self.save(*bad)
        self.assertEqual(self.memory.background(), note)

    def test_two_devices_racing_and_stale_restore_after_erasure(self):
        gate = threading.Barrier(2)

        def write(text):
            gate.wait(timeout=5)
            try:
                return self.save(text, True, 0)["text"]
            except ValueError as ex:
                self.assertIn("elsewhere", str(ex))
                return None

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(write, ["laptop", "phone"]))
        self.assertCountEqual(results, [None, self.memory.background()])
        self.save("", False, 1)
        for stale in [0, 1]:
            with self.assertRaisesRegex(ValueError, "elsewhere"):
                self.save("restored", True, stale)
        self.assertEqual(self.memory.background(), "")

    def test_failed_write_reports_error_and_keeps_saved_note(self):
        self.save("kept", True, 0)
        with patch("system.vault._write", side_effect=OSError("No space left on device")):
            with self.assertRaisesRegex(ValueError, "left unchanged"):
                self.save("lost", False, 1)
        self.assertEqual(self.memory.background(), "kept")
        self.assertEqual(self.memory.change("get", {})["version"], 1)
        # The same version still applies, so the user can retry the edit.
        self.assertEqual(self.save("retried", True, 1)["version"], 2)

    @unittest.skipUnless(shutil.which("node"), "Node is optional")
    def test_context_editor(self):
        subprocess.run(["node", "-e", CLIENT], check=True, timeout=10,
                       cwd=Path(__file__).resolve().parents[1] / "web")


class ContextRoutingTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.engine = Engine(tmp.name)
        self.addCleanup(self.engine.workflows.close)
        self.change = self.engine.change
        # Exercise the real worker synchronously. No server, network or model.
        self.engine._start = lambda job: self.engine._run(job, self.engine.active[job])
        models = [dict(name=name, size=128 << 20, loaded=True)
                  for name in ("small:1b", "ready:2b")]
        self.engine.inventory = lambda: dict(online=True, models=models, cloud=["openai"])
        sensors = patch("system.compute.hardware", return_value=dict(
            ram_total=16 << 30, ram_available=8 << 30, cpu_count=8,
            thermal="nominal", temp_c=None, source="test"))
        sensors.start()
        self.addCleanup(sensors.stop)
        provider = patch("system.providers.chat", return_value="Reply")
        self.chat = provider.start()
        self.addCleanup(provider.stop)
        self.change("settings", {"cloud": "ask", "stream": True})
        self.note = "Only use the approved migration plan."
        self.change("memory/save", dict(text=self.note, enabled=True, version=0))

    def test_local_across_models_but_never_in_cloud_review_or_request(self):
        for model in ("small:1b", "ready:2b"):
            item = self.change("submit", dict(prompt="Start?", model=model))
            name, messages = self.chat.call_args.args[:2]
            self.assertEqual(name, model)
            self.assertIn(self.note, messages[-1]["content"])
            sync = self.change("sync", {"chat": item["chat"]})
            self.assertEqual(sync["turns"][-1]["question"], "Start?")
            self.assertNotIn(self.note, json.dumps(sync))
        self.assertNotIn(self.note, json.dumps(self.engine.monitor()))
        self.chat.reset_mock()
        with patch.object(self.engine.memory, "background", side_effect=AssertionError):
            proposal = self.change("submit", dict(prompt="Run tests", chat=item["chat"], model="openai"))
            self.chat.assert_not_called()
            pending = self.change("sync", {"chat": item["chat"]})
            self.assertNotIn(self.note, json.dumps(pending))
            job = next(j for j in pending["state"]["jobs"] if j["id"] == proposal["id"])
            self.assertNotIn("review", job)
            opened = self.change("review", {"id": proposal["id"]})
            self.assertEqual(opened["message"], "Run tests")
            self.assertNotIn(self.note, json.dumps(opened))
            self.change("approve", {"id": proposal["id"], "digest": opened["digest"]})
            self.chat.assert_called_once()
            self.assertEqual(self.chat.call_args.args[:2],
                             ("openai", [{"role": "user", "content": "Run tests"}]))

    def test_pause_and_short_context_preserve_the_local_request(self):
        with patch("system.compute.input_limit", return_value=20):
            item = self.change("submit", {"prompt": "Hello"})
        self.assertEqual(self.chat.call_args.args[1], [{"role": "user", "content": "Hello"}])
        events = self.engine.messages(item["chat"])[0]["events"]
        self.assertTrue(any(e["action"] == "context" and "Skipped" in e["label"] for e in events))
        self.change("memory/save", dict(text=self.note, enabled=False, version=1))
        self.change("submit", {"prompt": "Another task"})
        self.assertEqual(self.chat.call_args.args[1], [{"role": "user", "content": "Another task"}])
        self.assertEqual(self.change("memory/get", {})["text"], self.note)

    def test_file_search_never_reads_note(self):
        fid = self.change("upload", dict(name="project.txt", content="Checkout migration"))["id"]
        with patch.object(self.engine.memory, "background", side_effect=AssertionError):
            item = self.change("submit", dict(prompt="Checkout", model="search", files=[fid]))
            self.assertEqual(self.engine.messages(item["chat"])[0]["status"], "done")
            self.chat.assert_not_called()


CLIENT = r"""
const assert = require('node:assert/strict');
const vm = require('node:vm');
const elements = {};
const $ = id => elements[id] ||= {
  isConnected: true, open: true,
  addEventListener(event, handler) { this[event] = handler; },
  setAttribute(key, value) { this[key] = value; },
  remove() { this.isConnected = false; },
};
let allow = false, reject = false;
const calls = [];
const source = '</textarea><b>private</b>';
const box = {
  $, icon:()=>'', modal(){}, toast(){}, confirm:()=>allow,
  close(){ $('modal').open=false; $('modal').close(); },
  document: {createElement:()=>$('button'), querySelector:()=>({before(){}})},
  async api(name, data) {
    calls.push({name, data: JSON.parse(JSON.stringify(data))});
    if (reject) throw new Error('conflict');
    return {text:source, enabled:true, version:3, limit:30};
  }
};
vm.runInNewContext(require('fs').readFileSync('memory.js','utf8'), box);
(async()=>{
  assert.equal(calls.length, 0);
  await $('button').click();
  assert.equal(calls[0].name, 'memory/get');
  assert.ok(!$('memory-loading').outerHTML.includes(source));
  assert.equal($('memory-note').value, source);
  assert.equal($('memory-enable').checked, true);
  assert.equal($('memory-save').disabled, true);
  $('memory-note').value = 'x'.repeat(31);
  $('memory-edit').input();
  assert.equal($('memory-save').disabled, true);
  $('memory-note').value = '🍀'.repeat(30);
  $('memory-enable').checked = false;
  $('memory-edit').input();
  assert.equal($('memory-save').disabled, false);
  reject = true;
  $('memory-edit').submit({preventDefault(){}});
  await new Promise(setImmediate);
  assert.deepEqual(calls[1], {name:'memory/save',data:{text:'🍀'.repeat(30), enabled:false, version:3}});
  assert.equal($('memory-error').textContent,'conflict');
  assert.equal($('memory-note').value,'🍀'.repeat(30));
  assert.ok($('modal').open);
  $('memory-erase').click();
  assert.equal(calls.length,2);
  allow = true;
  reject = false;
  $('memory-erase').click();
  await new Promise(setImmediate);
  assert.deepEqual(calls[2], {name:'memory/save',data:{text:'', enabled:false, version:3}});
  assert.ok(!$('memory-edit').isConnected);
})().catch(err=>{ console.error(err); process.exitCode=1 });
"""
