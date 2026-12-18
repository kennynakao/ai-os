"""File actions only: fixed, reviewed file steps with no local model and no model call."""
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import Mock, patch

from system import providers
from system.engine import Engine
from system.local_agent import OFFLINE, LocalAgent


class OfflineAgentTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        base = Path(folder.name)
        self.root = base / "Agent"
        self.root.mkdir()
        (self.root / "notes.txt").write_text("hello notes", encoding="utf8")
        env = patch.dict(os.environ, AIOS_GUEST="0", AIOS_KEY_DIR=str(base / "keys"))
        env.start()
        self.addCleanup(env.stop)
        engine = Engine(base / "workspace")
        self.addCleanup(engine.workflows.close)
        # Ollama outage: nothing listed, inventory offline, helper previously ready.
        engine.inventory = Mock(return_value={"models": [], "online": False})
        self.infer = engine.workflows._infer = Mock(side_effect=AssertionError("model called"))
        self.agent = LocalAgent(engine, Mock(status=lambda: {"state": "ready"}), self.root)
        self.agent._browser = lambda: True  # Offline mode must still keep the browser off.
        self.addCleanup(self.agent.close)
        self.change = self.agent.change

    def plan(self, goal, model=OFFLINE):
        return self.change("plan", {"model": model, "goal": goal})["turn"]

    def step(self, action, turn):
        return self.change(action, {"id": turn["id"]})["turn"]

    def files(self):
        return sorted(p.relative_to(self.root).as_posix() for p in self.root.rglob("*")
                      if ".agent-trash" not in p.parts)

    def test_status_offers_reserved_mode_outside_model_namespace(self):
        status = self.change("status", {})
        self.assertEqual(status["models"], [])
        self.assertEqual(status["offline"]["id"], OFFLINE)
        self.assertIn("Read notes.txt", status["offline"]["examples"])
        self.assertFalse(providers._local_name(OFFLINE))
        self.infer.assert_not_called()

    def test_read_needs_approval_and_no_model(self):
        turn = self.plan("Read notes.txt")
        self.assertEqual((turn["phase"], turn["tool"], turn["routed"]), ("review", "file_read", "read"))
        self.assertEqual(turn["arguments"], {"path": "notes.txt"})
        self.assertIsNone(turn["result"])
        self.assertFalse(any(n.startswith(("browser_", "desktop_")) for n in self.agent.tools.specs))
        done = self.step("approve", turn)
        self.assertEqual((done["phase"], done["outcome"]), ("done", "complete"))
        self.assertEqual(done["result"]["text"], "hello notes")
        with self.assertRaises(ValueError):
            self.step("approve", turn)
        self.infer.assert_not_called()

    def test_rename_runs_each_fixed_step_only_after_its_own_approval(self):
        read = self.plan("Rename notes.txt to done.txt")
        self.assertEqual(read["tool"], "file_read")
        result = self.step("approve", read)
        self.assertEqual(result["phase"], "result")
        move = self.step("next", result)
        self.assertEqual((move["phase"], move["tool"]), ("review", "file_move"))
        self.assertEqual(self.files(), ["notes.txt"])
        done = self.step("approve", move)
        self.assertEqual((done["phase"], done["outcome"]), ("done", "complete"))
        self.assertEqual(self.files(), ["done.txt"])
        self.assertEqual(done["verification"], dict(size=11, revision=hashlib.sha256(b"hello notes").hexdigest()))
        self.infer.assert_not_called()

    def test_copy_mkdir_and_folder_copy(self):
        cases = [("Copy notes.txt to copy.txt", ["copy.txt", "notes.txt"]),
                 ("Create a folder called archive", ["archive", "copy.txt", "notes.txt"]),
                 ("Copy notes.txt into archive", ["archive", "archive/notes.txt", "copy.txt", "notes.txt"]),
                 ('Create a folder called "new box" and copy notes.txt into it',
                  ["archive", "archive/notes.txt", "copy.txt", "new box", "new box/notes.txt", "notes.txt"])]
        for goal, expected in cases:
            with self.subTest(goal=goal):
                before = self.files()
                turn = self.plan(goal)
                while turn["phase"] != "done":
                    self.assertEqual(turn["phase"], "review")
                    self.assertEqual(self.files(), before)  # Nothing runs before approval.
                    turn = self.step("approve", turn)
                    before = self.files()
                    if turn["phase"] == "result":
                        turn = self.step("next", turn)
                self.assertEqual(turn["outcome"], "complete")
                self.assertEqual(self.files(), expected)
                self.step("cancel", turn)
        self.infer.assert_not_called()

    def test_verified_copy_and_late_destination_conflict(self):
        goal = "Create a folder called Archive and copy notes.txt into it"
        mkdir = self.plan(goal)
        self.assertFalse((self.root / "Archive").exists())
        made = self.step("approve", mkdir)
        copy = self.step("next", made)
        destination = self.root / "Archive/notes.txt"
        self.assertNotIn("verification", copy)
        destination.write_bytes(b"human edit")
        blocked = self.step("approve", copy)
        self.assertEqual(blocked["outcome"], "failed")
        self.assertNotIn("verification", blocked)
        self.assertEqual(destination.read_bytes(), b"human edit")
        with self.assertRaises(ValueError):
            self.step("approve", copy)
        self.step("cancel", blocked)
        proposal = self.plan("Copy notes.txt to copy.txt")
        data = "日本語\r\n".encode()
        (self.root / "notes.txt").write_bytes(data)
        done = self.step("approve", proposal)
        self.assertEqual((self.root / "copy.txt").read_bytes(), data)
        self.assertEqual(done["verification"], dict(size=len(data), revision=hashlib.sha256(data).hexdigest()))
        self.infer.assert_not_called()

    def test_cancel_preserves_only_approved_steps(self):
        goal = "Create a folder called Archive and copy notes.txt into it"
        self.step("cancel", self.plan(goal))
        self.assertEqual(self.files(), ["notes.txt"])
        made = self.step("approve", self.plan(goal))
        self.step("cancel", self.step("next", made))
        self.assertEqual(self.files(), ["Archive", "notes.txt"])
        self.infer.assert_not_called()

    def test_declines_before_any_tool_exists(self):
        goals = ["Summarize notes.txt", "Summarize notes.txt in one sentence",
                 "Open https://example.org", "Take a screenshot of the desktop",
                 "Tidy up my notes", "Read notes", "Rename notes.txt to sub/done.txt",
                 "Read notes.txt and then delete it", "Copy notes.txt to notes.txt"]
        with patch("system.local_agent.mcp_server.Tools") as tools:
            for goal in goals:
                with self.subTest(goal=goal), self.assertRaisesRegex(ValueError, "File actions only accepts"):
                    self.plan(goal)
                self.assertIsNone(self.agent.tools)
                self.assertIsNone(self.change("status", {})["turn"])
            tools.assert_not_called()
        with self.assertRaisesRegex(ValueError, "summary needs a local model"):
            self.plan("Summarize notes.txt")
        self.assertEqual(self.files(), ["notes.txt"])
        self.infer.assert_not_called()

    def test_selected_model_check_is_not_bypassed(self):
        for model in ("test:small", "", None, "files-only", OFFLINE.upper()):
            with self.subTest(model=model), self.assertRaisesRegex(ValueError, "installed local model"):
                self.plan("Read notes.txt", model)
            self.assertIsNone(self.agent.tools)
        self.infer.assert_not_called()

    def test_reserved_mode_never_reaches_a_model(self):
        with self.assertRaisesRegex(ValueError, "cannot use a model"):
            self.agent._infer(OFFLINE, "x", {})
        self.infer.assert_not_called()

    def test_offline_choice_works_even_when_a_model_is_installed(self):
        self.agent.engine.inventory.return_value = {"models": [{"name": "test:small"}], "online": True}
        turn = self.plan("Read notes.txt")
        self.assertEqual(turn["model"], OFFLINE)
        with self.assertRaises(ValueError):
            self.plan("Read notes.txt")  # One task at a time.
        self.step("cancel", turn)
        with self.assertRaisesRegex(ValueError, "File actions only accepts"):
            self.plan("Tidy up my notes")
        self.infer.assert_not_called()


class OfflineAgentUITests(unittest.TestCase):
    @unittest.skipUnless(shutil.which("node"), "Node is optional")
    def test_offline_selection(self):
        result = subprocess.run(["node", "-e", CLIENT], cwd=Path(__file__).resolve().parents[1] / "web",
                                check=True, timeout=15, text=True, stdout=subprocess.PIPE)
        self.assertIn("offline checks passed", result.stdout)


CLIENT = r"""
const fs = require('node:fs'), vm = require('node:vm'), assert = require('node:assert/strict');
const dom = {}, calls = [];
let reply, poll;

function element(tag) {
  return {
    tag, children:[], isConnected:true, value:'', hidden:false, textContent:'',
    set innerHTML(value) {},
    addEventListener(type, listener) { this[type] = listener },
    setAttribute(key, value) { this[key] = value },
    removeAttribute(key) { delete this[key] },
    focus() { this.focused = true },
    remove() { this.isConnected = false },
    append(child) { this.children.push(child) },
    replaceChildren(...children) { this.children = children },
  };
}
dom.modal = element('dialog');
const box = {
  $: id => dom[id], icon: k => k,
  document: {createElement: element, querySelector() { return {before(node) { dom[node.id] = node }} }},
  modal(title, markup) {
    dom.modal.open = true;
    for (const [_, tag, id] of markup.matchAll(/<(\w+) id="([^"]+)"/g)) dom[id] = element(tag);
  },
  setTimeout(fn) { poll = fn }, clearTimeout() { poll = null },
  api(path, body) { calls.push([path, JSON.parse(JSON.stringify(body))]); return reply },
};
vm.runInNewContext(fs.readFileSync('agent.js','utf8'), box);
const field = name => dom['agent-' + name];
const flush = () => new Promise(resolve => setImmediate(resolve));
async function click(name) { field(name).click(); await flush() }
const submit = () => field('form').submit({preventDefault(){}});
const plans = () => calls.filter(c => c[0] === 'agent/plan');
const OFF = '@files-only';
const offline = {id:OFF, label:'File actions only (no model)', hint:'No model.',
                 examples:['Read notes.txt', 'Copy notes.txt to copy.txt']};
const none = {model:'', models:[], browser:true, desktop:false, root:'/agent', turn:null, offline,
              setup:{state:'failed', message:'Ollama is offline', progress:0}};
const ready = {...none, model:'qwen3:0.6b', models:['qwen3:0.6b'], setup:{state:'ready', message:'', progress:100}};
async function open(data) {
  if (dom.modal.open) { dom.modal.open = false; dom.modal.close() }
  reply = data;
  await click('open');
}
function pick(value) { field('model').value = value; field('model').change() }
function type(text) { field('goal').value = text; field('form').input() }

(async () => {
  // Setup still downloading: offered, but never chosen for the user.
  await open({...none, setup:{state:'downloading', message:'', progress:5}});
  assert.equal(field('model').value, '');
  assert(field('model').children.some(o => o.value === OFF && o.textContent === offline.label));
  assert.equal(field('model').disabled, false);
  assert.equal(field('offline-hint').hidden, true);
  type('Read notes.txt');
  assert.equal(field('plan').disabled, true);
  submit();
  assert.equal(plans().length, 0);
  pick(OFF);
  assert.equal(field('offline-hint').hidden, false);
  assert(field('offline-hint').textContent.includes('“Read notes.txt”'));
  assert.equal(field('plan').disabled, false);
  // Setup finishes while the goal waits: it stays in File actions only.
  reply = ready;
  await poll();
  assert.equal(field('model').value, OFF);
  reply = {...ready, turn:{id:'t', step:1, goal:'Read notes.txt', model:OFF, phase:'review', tool:'file_read',
                           arguments:{path:'notes.txt'}, routed:'read', result:null, answer:''}};
  submit();
  await flush();
  assert.deepEqual(plans().at(-1), ['agent/plan', {model:OFF, goal:'Read notes.txt'}]);
  assert(field('context').textContent.startsWith(offline.label));
  assert(field('note').textContent.includes('did not choose'));
  assert.equal(field('approve').hidden, false);
  reply = {...ready, turn:{...reply.turn, id:'u', phase:'result', result:{path:'notes.txt'}}};
  await click('approve');
  assert.deepEqual(calls.at(-1), ['agent/approve', {id:'t'}]);
  assert(field('note').textContent.includes('fixed file action'));

  // No model and none on the way: chosen by default, with hints.
  await open(none);
  assert.equal(field('model').value, OFF);
  assert.equal(field('status').textContent, 'File actions only · no model');
  assert.equal(field('offline-hint').hidden, false);
  // A model appears before any goal: the default moves to the model.
  await click('refresh');
  reply = ready;
  await click('refresh');
  assert.equal(field('model').value, 'qwen3:0.6b');
  assert.equal(field('offline-hint').hidden, true);

  // Default offline with a typed goal: not switched to a model.
  await open(none);
  type('Copy notes.txt to copy.txt');
  reply = ready;
  await click('refresh');
  assert.equal(field('model').value, OFF);

  // Explicit choice with an empty goal: kept.
  await open(ready);
  pick(OFF);
  await click('refresh');
  assert.equal(field('model').value, OFF);

  // A goal typed for a model that disappears is not silently moved to File actions only.
  await open(ready);
  assert.equal(field('model').value, 'qwen3:0.6b');
  type('Tidy up my notes');
  reply = none;
  await click('refresh');
  assert.equal(field('model').value, '');
  assert.equal(field('plan').disabled, true);
  const before = plans().length;
  submit();
  assert.equal(plans().length, before);

  // Older servers without the mode offer no option.
  await open({...none, offline:undefined});
  assert.equal(field('model').value, '');
  assert(!field('model').children.some(o => o.value === OFF));
  assert.equal(field('model').disabled, true);

  // An explicit model or a written goal cannot silently move to another
  // local model or to file-only mode on later inventory polls.
  const other = {...ready, models:['second'], model:'second'};
  await open(ready);
  type('Summarize notes.txt');
  reply = other;
  await click('refresh');
  assert.equal(field('model').value, '', 'draft reassigned to the other model');
  assert(field('status').textContent.includes('unavailable'));
  assert.equal(field('plan').disabled, true);
  reply = none;
  await click('refresh');
  await click('refresh');
  assert.equal(field('model').value, '', 'draft reassigned to file-only mode');
  assert.equal(field('goal').value, 'Summarize notes.txt');
  const checks = plans().length;
  submit();
  assert.equal(plans().length, checks);
  reply = ready;
  await click('refresh');
  assert.equal(field('model').value, ready.model);
  assert.equal(field('plan').disabled, false);

  await open({...ready, models:[ready.model, 'second']});
  pick('second');
  reply = ready;
  await click('refresh');
  type('Read notes.txt');
  assert.equal(field('model').value, '', 'explicit selection was replaced');
  pick(OFF);
  await click('refresh');
  assert.equal(field('model').value, OFF);

  // A failed request and a downgrade to an older server cannot turn a
  // file-only draft into a model request without operator input.
  await open(ready);
  pick(OFF);
  type('Read offline.txt');
  reply = Promise.reject(new Error('Connection lost'));
  await click('refresh');
  assert.equal(field('plan').disabled, true);
  reply = {...ready, offline:undefined};
  await click('refresh');
  assert.equal(field('model').value, '');
  assert.equal(field('goal').value, 'Read offline.txt');
  assert.equal(field('plan').disabled, true);
  reply = ready;
  await click('refresh');
  assert.equal(field('model').value, OFF);
  assert.equal(field('plan').disabled, false);

  // Polling must leave the textarea editable. A different device's active
  // turn must not erase this draft when that turn is closed here.
  await open({...ready, setup:{state:'downloading', message:'', progress:20}});
  let finish;
  reply = new Promise(resolve => {finish = resolve});
  const checking = poll();
  assert.equal(field('goal').disabled, false);
  assert(!field('goal').readOnly);
  type('Read private.txt');
  finish({...ready, turn:{id:'remote', step:1, goal:'Read another.txt', model:OFF,
    phase:'review', tool:'file_read', arguments:{path:'another.txt'}, routed:'read'}});
  await checking;
  assert.equal(field('form').hidden, true);
  reply = ready;
  await click('cancel');
  assert.equal(field('goal').value, 'Read private.txt');
  // A goal submitted here is consumed exactly once after confirmation.
  reply = {...ready, turn:{id:'mine', step:1, goal:'Read private.txt', model:ready.model,
    phase:'review', tool:'file_read', arguments:{path:'private.txt'}, routed:'read'}};
  submit();
  await flush();
  reply = ready;
  await click('cancel');
  assert.equal(field('goal').value, '');
  // A definite plan refusal must let the user follow the advice to switch
  // models. An ambiguous network failure still blocks the next submission.
  await open(ready);
  pick(OFF);
  type('Summarize private.txt');
  reply = Promise.reject(Object.assign(new Error('Choose a local model'), {status:400, uncertain:false}));
  submit();
  await flush();
  assert.equal(field('model').disabled, false);
  assert.equal(field('goal').value, 'Summarize private.txt');
  pick(ready.model);
  assert.equal(field('plan').disabled, false);
  reply = Promise.reject(Object.assign(new Error('Disconnected'), {uncertain:true}));
  submit();
  await flush();
  assert.equal(field('plan').disabled, true);
  assert.equal(field('goal').value, 'Summarize private.txt');
  // Draft templates require an explicit click and never send or run a step.
  await open(ready);
  const initial = calls.length;
  const samples = field('choices').children;
  assert.equal(field('examples').hidden, false);
  samples[0].click();
  assert.equal(field('model').value, OFF);
  assert.equal(field('goal').value, 'Create a folder called Samples');
  assert(field('goal').focused);
  samples.at(-1).click();
  assert.equal(field('goal').value, 'Create a folder called Archive and copy notes.txt into it');
  type('Read my.txt');
  samples[1].click();
  assert.equal(field('goal').value, 'Read my.txt');
  assert.equal(calls.length, initial);
  const copy = {id:'q', step:2, goal:'Copy notes.txt into Archive', model:OFF, phase:'review',
    tool:'file_copy', arguments:{path:'notes.txt',destination:'Archive/notes.txt'}, routed:'folder_copy'};
  reply = {...none, turn:copy};
  await click('refresh');
  assert.match(field('effect').textContent, /when you approve/);
  assert.match(field('note').textContent, /Cancel keeps the folder/);
  assert.equal(field('approve').textContent, 'Allow copy');
  assert.equal(field('proof').hidden, true);
  const verified = {...copy, phase:'done', outcome:'complete', verification:{size:3,revision:'f'.repeat(64)},
    result:{path:'Archive/notes.txt',size:3,warning:'Check disk'}};
  reply = {...none, turn:verified};
  await click('approve');
  assert.deepEqual(calls.at(-1), ['agent/approve',{id:'q'}]);
  assert.equal(field('proof').hidden, false);
  assert.match(field('proof-check').textContent, /3 bytes matched/);
  assert.match(field('proof-hash').textContent, /ffff/);
  assert.equal(field('result').children.at(-1).textContent, 'Check disk');
  for (const update of [{outcome:'failed'}, {outcome:'partial'}, {verification:undefined}]) {
    reply = {...none, turn:{...verified,...update}};
    await click('refresh');
    assert.equal(field('proof').hidden, true);
    assert.equal(field('proof-check').textContent, '');
  }
  await open({...none, offline:undefined});
  assert.equal(field('examples').hidden, true);
  console.log('offline checks passed');
})().catch(error => {console.error(error); process.exitCode = 1});
"""
