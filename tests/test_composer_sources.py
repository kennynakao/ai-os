"""Composer keeps deleted sources visible on retry and mirrors the router's character budget."""

from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

from system.router import LOCAL_LIMIT, decide
from system.store import Store


class FileCharacters(unittest.TestCase):
    def test_state_reports_code_points_not_bytes(self):
        with tempfile.TemporaryDirectory() as home:
            store = Store(home)
            text = "é" * 7000  # 14,000 UTF-8 bytes, 7,000 characters
            store.upload("accents.txt", text)
            (row,) = store.state()["files"]
            self.assertEqual(row["size"], 14000)
            self.assertEqual(row["chars"], len(text))
            self.assertNotIn("content", row)
            # The router budgets the same quantity the composer now sees.
            inventory = {"models": [{"name": "m", "loaded": False, "size": 1}], "cloud": ["openai"]}
            route = decide("auto", inventory, {"cloud": "ask"}, row["chars"] + 2, True)
            self.assertEqual(route.model, "m")
            self.assertLessEqual(row["chars"] + 2, LOCAL_LIMIT)

    @unittest.skipUnless(shutil.which("node"), "Node is optional")
    def test_client_retry_and_long_source(self):
        subprocess.run(["node", "-e", CLIENT], check=True, timeout=20,
                       cwd=Path(__file__).resolve().parents[1] / "web")


CLIENT = r"""
const assert = require('node:assert/strict'), fs = require('node:fs'), vm = require('node:vm');
const elements = {};
const doc = {
  hidden: false, querySelectorAll: () => [], addEventListener() {},
  getElementById(id) {
    if (id === 'torus') return null;
    return elements[id] ??= {
      addEventListener() {}, querySelector() {}, setAttribute() {}, focus() {}, select() {},
      classList: {toggle() {}, add() {}, remove() {}}, hidden: true, style: {}, value: '',
    };
  },
};
const context = vm.createContext({
  document: doc, navigator: {platform: 'MacIntel'}, performance: {now: () => 0},
  matchMedia: () => ({addEventListener() {}}), cancelAnimationFrame() {},
  setTimeout: () => 0, clearTimeout() {}, fetch: async () => ({ok: true, json: async () => ({})}),
  confirm: () => true, contextActions: () => '', toasts: [],
});
const run = text => vm.runInContext(text, context);
run(fs.readFileSync('app.js', 'utf8'));
run(fs.readFileSync('workspace.js', 'utf8'));
run('syncHarness = () => false; toast = (t) => toasts.push(t)');
const send = () => elements.send.disabled;

(async () => {
  // Retry keeps a source deleted elsewhere, in original read order, until removed.
  run(`shown = chat; state = {files: [{id: 'a', name: 'Alpha.txt', size: 9, chars: 9}],
    inventory: {models: [{name: 'm'}], cloud: []}, prefs: {cloud: 'off'}, compute: null};
    turns = [{id: 't', question: 'Compare', status: 'done', harness: 'direct', model: 'm', events: [
      {action: 'read', asset: 'z', label: 'Read Zeta.txt locally'},
      {action: 'read', asset: 'a', label: 'Read Alpha.txt locally'}]}];`);
  await run("action('reuse', 't')");
  assert.deepEqual(Array.from(run('attached')), ['z', 'a']);
  const chips = elements.attached.innerHTML;
  assert.ok(chips.indexOf('Zeta.txt') < chips.indexOf('Alpha.txt'));
  assert.match(chips, /data-act="detach" data-id="z" class="chip missing"[^>]*Remove unavailable file Zeta\.txt/);
  assert.equal(send(), true);
  assert.match(elements.extras.innerHTML, /deleted\. Remove it to send/);
  assert.equal(run('toasts').length, 1);
  await run("action('detach', 'z')");
  assert.deepEqual(Array.from(run('attached')), ['a']);
  assert.equal(send(), false);

  // Heat pause with Auto and cloud: only input above 8,000 code points can route to cloud.
  run(`state.inventory = {models: [{name: 'm'}], cloud: ['openai']}; state.prefs = {cloud: 'ask'};
    state.compute = {paused: true, recommended: 'm', fits: {m: {}}}; model = 'auto';`);
  const check = (chars, prompt) => {
    run(`state.files = [{id: 'a', name: 'Alpha.txt', size: 30000, chars: ${chars}}]`);
    elements.prompt.value = prompt;
    run('compose()');
    return send();
  };
  assert.equal(check(7990, 'hi'), true, 'short Auto request must stay held');
  assert.match(elements.extras.innerHTML, /Waiting for the device to cool/);
  assert.equal(check(7999, 'hi'), false, 'long Auto request routes to cloud');
  assert.equal(elements.modelname.textContent, 'Auto · OpenAI API');
  elements.prompt.value = 'h';
  run('updateComposer()');
  assert.equal(elements.modelname.textContent, 'Auto');
  elements.prompt.value = 'hi';
  run('updateComposer()');
  assert.equal(elements.modelname.textContent, 'Auto · OpenAI API');
  assert.doesNotMatch(elements.extras.innerHTML, /Waiting for the device/);
  // Astral characters count once, as in Python len().
  assert.equal(check(7998, '\u{1F600}\u{1F600}'), true);
  assert.equal(elements.modelname.textContent, 'Auto');
  run("state.prefs.cloud='off'");
  assert.equal(check(9000,'hi'), true);
  assert.equal(elements.modelname.textContent, 'Auto');
  run("state.prefs.cloud='ask'");
  // Explicit cloud review is unaffected by the budget.
  run("model = 'openai'");
  assert.equal(check(10, 'hi'), false);
})().catch(e => { console.error(e); process.exitCode = 1; });
"""
