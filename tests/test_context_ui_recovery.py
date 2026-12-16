"""Recover unsaved context edits without overwriting a newer saved note.

No network, real model or user data. The client test needs Node and is skipped
without it.
"""

from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from system.memory import LIMIT, Memory
from system.store import Store

WEB = Path(__file__).resolve().parents[1] / "web"


class SaveRecoveryTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = Store(tmp.name)
        self.memory = Memory(self.store)

    def save(self, text, enabled, version):
        return self.memory.change("save", dict(text=text, enabled=enabled, version=version))

    def test_retry_after_lost_acknowledgement_succeeds_without_a_write(self):
        self.assertEqual(self.save("Plan A", True, 0)["version"], 1)
        revision = self.store.revision
        # The first reply was lost and the editor retries with its old version.
        with patch("system.vault._write", side_effect=AssertionError("unexpected write")):
            for version in (0, 1):
                with self.subTest(version=version):
                    self.assertEqual(self.save(" Plan A\n", True, version),
                                     dict(text="Plan A", enabled=True, version=1, limit=LIMIT))
        self.assertEqual(self.store.revision, revision)
        self.assertEqual(self.memory.background(), "Plan A")

    def test_identical_save_does_not_force_a_conflict_on_another_editor(self):
        self.save("Shared", False, 0)
        # The laptop saves without changes; the phone's open editor stays current.
        self.assertEqual(self.save("Shared", False, 1)["version"], 1)
        self.assertEqual(self.save("Phone edit", False, 1)["version"], 2)

    def test_stale_editor_cannot_overwrite_newer_text_or_permission(self):
        self.save("Original", True, 0)
        self.save("Newer", True, 1)
        for text, enabled in [("Stale edit", True), ("Original", True), ("Newer", False)]:
            with self.subTest(text=text, enabled=enabled), \
                    self.assertRaisesRegex(ValueError, "elsewhere.*Check saved version"):
                self.save(text, enabled, 1)
        self.assertEqual(self.memory.change("get", {}),
                         dict(text="Newer", enabled=True, version=2, limit=LIMIT))

    def test_stale_device_cannot_turn_a_paused_note_back_on(self):
        self.save("Plan", True, 0)
        self.save("Plan", False, 1)
        with self.assertRaisesRegex(ValueError, "elsewhere"):
            self.save("Plan", True, 1)
        self.assertEqual(self.memory.background(), "")

    def test_erase_retry_is_idempotent_and_stale_restore_still_refused(self):
        self.save("Secret plan", True, 0)
        self.assertEqual(self.save("", False, 1)["version"], 2)
        self.assertEqual(self.save("", False, 1)["version"], 2)
        with self.assertRaisesRegex(ValueError, "elsewhere"):
            self.save("Secret plan", True, 1)
        self.assertEqual(self.memory.change("get", {})["text"], "")

    def test_failed_write_of_a_real_change_still_reports_and_keeps_the_note(self):
        self.save("kept", True, 0)
        with patch("system.vault._write", side_effect=OSError("No space left on device")):
            with self.assertRaisesRegex(ValueError, "left unchanged"):
                self.save("changed", True, 1)
        self.assertEqual(self.memory.change("get", {})["version"], 1)
        self.assertEqual(self.memory.background(), "kept")


class ClientBoundaryTests(unittest.TestCase):
    def test_unsaved_edits_never_reach_browser_storage_or_urls(self):
        source = (WEB / "memory.js").read_text(encoding="utf-8")
        for forbidden in ("localStorage", "sessionStorage", "indexedDB", "caches.",
                          "document.cookie", "location", "history.", "postMessage",
                          "sendBeacon", "fetch("):
            with self.subTest(forbidden=forbidden):
                self.assertNotIn(forbidden, source)
        # Only the two context actions are called.
        self.assertEqual(set(re.findall(r"api\('([^']+)'", source)), {"memory/get", "memory/save"})

    @unittest.skipUnless(shutil.which("node"), "Node is optional")
    def test_editor_recovery_flows(self):
        subprocess.run(["node", "-e", CLIENT], check=True, timeout=20, cwd=WEB)


CLIENT = r"""
const assert = require('node:assert/strict');
const vm = require('node:vm');
const fs = require('node:fs');
const elements = {};
function element(id) {
  const listeners = {};
  return {
    id, isConnected: true, hidden: false, disabled: false, open: false,
    value: '', checked: false, textContent: '', selected: 0, focused: 0, inserted: '',
    addEventListener(type, fn, options) { (listeners[type] ||= []).push({fn, once: !!(options && options.once)}); },
    dispatch(type, event = {}) {
      const list = listeners[type] || [];
      listeners[type] = list.filter((l) => !l.once);
      return Promise.all(list.map((l) => l.fn(event)));
    },
    setAttribute(key, value) { this[key] = value; },
    remove() { this.isConnected = false; },
    focus() { this.focused++; },
    select() { this.selected++; },
    insertAdjacentHTML(where, markup) { this.inserted += markup; },
    before() {},
  };
}
const $ = (id) => elements[id] ||= element(id);
const server = {text: 'PRIVATE-base', enabled: true, version: 1, offline: false, lose: false};
const calls = [], toasts = [], markup = [], touched = [];
let allow = false, clip = null;
const storage = (name) => new Proxy({}, {get(_, key) { touched.push(name + '.' + String(key)); }});
const box = {
  $, icon: () => '', toast: (text) => toasts.push(text), confirm: () => allow,
  localStorage: storage('localStorage'), sessionStorage: storage('sessionStorage'),
  indexedDB: storage('indexedDB'),
  modal(title, body) {
    for (const key of Object.keys(elements)) if (key.startsWith('memory-')) delete elements[key];
    markup.push(body);
    $('modal').open = true;
  },
  close() { $('modal').open = false; return $('modal').dispatch('close'); },
  document: {createElement: () => $('link'), querySelector: () => ({before() {}})},
  async api(path, body) {
    calls.push({path, body: JSON.parse(JSON.stringify(body))});
    if (server.offline) throw new Error('Could not reach the workspace.');
    const view = () => ({text: server.text, enabled: server.enabled, version: server.version, limit: 30});
    if (path === 'memory/get') return view();
    assert.equal(path, 'memory/save');
    // Mirrors system/memory.py: identical content is a no-op, otherwise the version must match.
    const text = body.text.trim();
    if (text !== server.text || body.enabled !== server.enabled) {
      if (body.version !== server.version) throw new Error('This note changed elsewhere.');
      Object.assign(server, {text, enabled: body.enabled, version: server.version + 1});
    }
    if (server.lose) throw new Error('Could not reach the workspace.');
    return view();
  },
};
vm.runInNewContext(fs.readFileSync('memory.js', 'utf8'), box);
const flush = () => new Promise(setImmediate);
async function open() {
  await $('link').dispatch('click');
  markup.push($('memory-loading').outerHTML || '', $('memory-loading').inserted);
}
function type(text, on) {
  $('memory-note').value = text;
  if (on !== undefined) $('memory-enable').checked = on;
  return $('memory-edit').dispatch('input');
}
async function submit() { await $('memory-edit').dispatch('submit', {preventDefault() {}}); await flush(); }
async function click(id) { await $(id).dispatch('click'); await flush(); }

(async () => {
  // 1. An accidental close keeps edits in page memory. Reopening restores them.
  await open();
  // A native dialog queues close events. Saving and immediately reopening
  // can deliver the previous dialog's close after the new form is mounted.
  await $('modal').dispatch('close');
  assert.equal($('memory-edit').isConnected, true, 'late close removed the new editor');
  assert.equal($('memory-note').value, 'PRIVATE-base');
  assert.equal($('memory-recover').hidden, true);
  assert.equal($('memory-save').disabled, true);
  await type('PRIVATE-base plus');
  await box.close();
  assert.match(toasts.at(-1), /kept in this tab/);
  assert.equal($('memory-edit').isConnected, false);
  await open();
  assert.equal($('memory-note').value, 'PRIVATE-base plus');
  assert.equal($('memory-recover').hidden, false);
  assert.match($('memory-recover-text').textContent, /Restored/);
  assert.equal($('memory-save').disabled, false);
  assert.equal($('memory-drop').hidden, false);
  await click('memory-drop');
  assert.equal($('memory-note').value, 'PRIVATE-base');
  assert.equal($('memory-recover').hidden, true);
  // Cancel asks first, and a confirmed discard is not kept.
  await type('PRIVATE-cancel me');
  allow = false;
  await click('memory-cancel');
  assert.equal($('modal').open, true);
  allow = true;
  let quiet = toasts.length;
  await click('memory-cancel');
  assert.equal($('modal').open, false);
  assert.equal(toasts.length, quiet);
  await open();
  assert.equal($('memory-note').value, 'PRIVATE-base');
  assert.equal($('memory-recover').hidden, true);
  await box.close();

  // 2. Edits from before another device saved never replace the newer note by themselves.
  await open();
  await type('PRIVATE-mine', false);
  await box.close();
  Object.assign(server, {text: 'PRIVATE-theirs', enabled: true, version: server.version + 1});
  await open();
  assert.equal($('memory-note').value, 'PRIVATE-theirs');
  assert.equal($('memory-enable').checked, true);
  assert.equal($('memory-aside').value, 'PRIVATE-mine');
  assert.equal($('memory-aside').hidden, false);
  assert.match($('memory-aside-label').textContent, /Your unsaved edits.*off/);
  assert.match($('memory-recover-text').textContent, /changed after/);
  assert.equal($('memory-save').disabled, true);
  // Without clipboard access, Copy selects the edits for a manual copy.
  await click('memory-copy');
  assert.ok($('memory-aside').selected > 0);
  assert.match($('memory-recover-text').textContent, /selected/);
  await click('memory-restore');
  assert.equal($('memory-note').value, 'PRIVATE-mine');
  assert.equal($('memory-enable').checked, false);
  assert.equal($('memory-aside').hidden, true);
  let version = server.version;
  await submit();
  assert.deepEqual(calls.at(-1), {path: 'memory/save', body: {text: 'PRIVATE-mine', enabled: false, version}});
  assert.equal(server.text, 'PRIVATE-mine');
  assert.equal($('modal').open, false);
  assert.equal(toasts.at(-1), 'Note saved. Local context is off.');

  // 3. A conflict keeps the draft and blocks Save until the user picks a version.
  await open();
  await type('PRIVATE-laptop', true);
  Object.assign(server, {text: 'PRIVATE-phone', enabled: false, version: server.version + 1});
  let sent = calls.length;
  await submit();
  assert.equal(calls.length, sent + 1);
  assert.match($('memory-error').textContent, /elsewhere/);
  assert.equal($('memory-note').value, 'PRIVATE-laptop');
  assert.equal($('memory-check').hidden, false);
  assert.equal($('memory-copy').hidden, false);
  assert.equal($('modal').open, true);
  await click('memory-check');
  assert.equal($('memory-aside').value, 'PRIVATE-phone');
  assert.match($('memory-aside-label').textContent, /Newer saved note.*off/);
  assert.equal($('memory-save').disabled, true);
  assert.equal($('memory-keep').hidden, false);
  assert.equal($('memory-newer').hidden, false);
  sent = calls.length;
  await submit();
  assert.equal(calls.length, sent);
  await click('memory-newer');
  assert.equal($('memory-note').value, 'PRIVATE-phone');
  assert.equal($('memory-enable').checked, false);
  assert.equal($('memory-aside').value, 'PRIVATE-laptop');
  assert.equal($('memory-restore').hidden, false);
  await box.close();
  assert.match(toasts.at(-1), /kept in this tab/);
  await open();
  assert.equal($('memory-note').value, 'PRIVATE-phone');
  assert.equal($('memory-aside').value, 'PRIVATE-laptop');
  await click('memory-drop');
  assert.equal($('memory-recover').hidden, true);
  quiet = toasts.length;
  await box.close();
  assert.equal(toasts.length, quiet);

  // Keep my edits replaces the newer note only after an explicit Save.
  await open();
  await type('PRIVATE-keep');
  Object.assign(server, {text: 'PRIVATE-other', version: server.version + 1});
  await submit();
  await click('memory-check');
  await click('memory-keep');
  assert.equal($('memory-save').disabled, false);
  version = server.version;
  await submit();
  assert.deepEqual(calls.at(-1).body, {text: 'PRIVATE-keep', enabled: false, version});
  assert.equal(server.text, 'PRIVATE-keep');
  assert.equal($('modal').open, false);

  // 4. A save whose reply was lost is recognised rather than reported as a conflict.
  await open();
  await type('PRIVATE-lost');
  server.lose = true;
  await submit();
  server.lose = false;
  assert.equal(server.text, 'PRIVATE-lost');
  assert.match($('memory-error').textContent, /reach/);
  await click('memory-check');
  assert.match($('memory-recover-text').textContent, /already saved/);
  assert.equal($('memory-save').disabled, true);
  quiet = toasts.length;
  await box.close();
  assert.equal(toasts.length, quiet);
  // Retrying directly also succeeds.
  await open();
  await type('PRIVATE-retry');
  server.lose = true;
  await submit();
  server.lose = false;
  await submit();
  assert.equal(server.text, 'PRIVATE-retry');
  assert.equal($('modal').open, false);

  // 5. Offline: earlier edits can still be copied, and only when asked.
  await open();
  await type('PRIVATE-offline');
  await box.close();
  server.offline = true;
  box.navigator = {clipboard: {writeText: async (text) => { clip = text; }}};
  await open();
  assert.match($('memory-loading').textContent, /Could not reach the workspace\. Your unsaved edits are still kept/);
  assert.equal(clip, null);
  await click('memory-offline-copy');
  assert.equal(clip, 'PRIVATE-offline');
  assert.match($('memory-loading').textContent, /Copied/);
  markup.push($('memory-loading').inserted);
  await box.close();
  server.offline = false;
  delete box.navigator;
  await open();
  assert.equal($('memory-note').value, 'PRIVATE-offline');
  allow = true;
  await click('memory-cancel');
  assert.equal($('modal').open, false);

  // 6. Whitespace is judged the way the workspace (Python str.strip) saves it.
  await open();
  const saved = $('memory-note').value;
  const ideographic = String.fromCharCode(0x3000), bom = String.fromCharCode(0xfeff);
  await type(saved + '\x85' + ideographic);
  assert.equal($('memory-save').disabled, true);
  await type(ideographic + '\x1c ');
  assert.equal($('memory-save').disabled, true);
  // Python keeps U+FEFF, so it counts as text even though JS trim() would remove it.
  await type(bom);
  assert.equal($('memory-save').disabled, false);
  await click('memory-cancel');

  // Private text never enters markup, toasts, storage or other endpoints.
  for (const html of markup) assert.ok(!/PRIVATE/.test(html), html);
  for (const text of toasts) assert.ok(!/PRIVATE/.test(text), text);
  assert.deepEqual(touched, []);
  assert.ok(calls.every((c) => c.path === 'memory/get' || c.path === 'memory/save'));
})().catch((err) => { console.error(err); process.exitCode = 1; });
"""
