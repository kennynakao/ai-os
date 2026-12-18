"""Offline composer races with delayed responses and a disposable DOM."""

from pathlib import Path
import shutil
import subprocess
import unittest

if __package__:
    from .test_chat_client import SHELL
else:
    from test_chat_client import SHELL


@unittest.skipUnless(shutil.which("node"), "Node is optional")
class DialogHandoffs(unittest.TestCase):
    def check(self, case):
        result = subprocess.run(["node", "-e", SHELL + CASES, case],
                                cwd=Path(__file__).resolve().parents[1] / "web",
                                capture_output=True, text=True, timeout=15)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("passed", result.stdout)

    def test_failed_navigation_keeps_new_skill_editor(self):
        self.check("navigation")

    def test_delayed_selection_waits_for_explicit_review(self):
        self.check("review")

    def test_multiple_selections_and_failed_take_leave_editor_alone(self):
        self.check("discard")

    def test_queue_limit_counts_concurrent_fetches_without_consuming_excess(self):
        self.check("limit")

    def test_file_open_failure_dismisses_only_its_own_loading_screen(self):
        self.check("file")

    def test_skill_change_requires_confirmation_before_import(self):
        self.check("skill")

    def test_desktop_draft_checks_its_own_saved_skill(self):
        self.check("target")


CASES = r"""
ctx.Blob = Blob;
doc.removeEventListener = () => {};
$el('modal').removeEventListener = () => {};
$el('prompt').setSelectionRange = () => {};
run(fs.readFileSync('actions.js','utf8'));
run(fs.readFileSync('skills.js','utf8'));
const skill = 'skill-' + '1'.repeat(64);
const installed = base({harnesses:[
  {id:'direct',name:'Direct',min_files:0,skills:[]},
  {id:'brief',name:'Brief',min_files:1,skills:[]},
  {id:skill,name:'Plain language',imported:true,min_files:0,skills:['Saved']},
]});
function edit() {
  run("quickSearch(); skillImport(true)");
  elements['skill-source'].value = 'unsaved instructions';
}
function kept() {
  assert.ok(elements.modal.open);
  assert.match(elements.inside.innerHTML,/skill-source/);
  assert.equal(elements['skill-source'].value,'unsaved instructions');
}
function handoff(token) {
  location.hash = '#handoff/' + token;
  return run("receiveSelection()");
}
const apply = () => elements['action-form'].listeners.submit.at(-1)({preventDefault() {}});
const cases = {
  async navigation() {
    const button = {dataset:{act:'chat',id:A}};
    docEvents.click[0]({target:{closest:()=>button}});
    await flush();
    const loading = take('sync');
    edit();
    loading.reject(new TypeError('offline'));
    await flush();
    kept();
    assert.match(elements.message.textContent,/reach the workspace/);
  },
  async review() {
    type('original draft');
    const loading = handoff(A);
    edit();
    reply(take('handoff/take'),{files:[],text:'incoming selection'});
    await loading;
    kept();
    assert.equal(elements.prompt.value,'original draft');
    assert.match(elements.extras.innerHTML,/selection-review/);
    assert.doesNotMatch(elements.extras.innerHTML,/incoming selection/);
    run("close(); action('selection-review')");
    assert.equal(elements['action-text'].value,'incoming selection');
    run("close(); action('selection-review')");
    ctx.confirm = () => false;
    await apply();
    assert.equal(elements.prompt.value,'original draft');
    assert.equal(run('pendingSelections.length'),1);
    ctx.confirm = () => true;
    const applying = apply();
    await sync(installed,[]);
    await applying;
    assert.match(elements.prompt.value,/incoming selection/);
    assert.equal(run('pendingSelections.length'),0);
    assert.doesNotMatch(elements.extras.innerHTML,/selection-review/);
  },
  async discard() {
    edit();
    for (const token of [A,B,R]) {
      const loading = handoff(token);
      const req = take('handoff/take');
      if (token === R) req.reject(new TypeError('expired'));
      else reply(req,{files:[],text:token});
      await loading;
      kept();
    }
    run('close()');
    ctx.confirm = () => false;
    await run("action('selection-discard')");
    assert.equal(run('pendingSelections.length'),2);
    ctx.confirm = () => true;
    await run("action('selection-discard')");
    await run("action('selection-review')");
    assert.equal(elements['action-text'].value,B);
    assert.equal(elements.prompt.value,'');
  },
  async limit() {
    edit();
    const incoming = [A,B,R,'d'.repeat(32)].map(handoff);
    await handoff('e'.repeat(32));
    assert.equal(open('handoff/take').length,4);
    for (const token of [A,B,R,'d']) reply(take('handoff/take'),{files:[],text:token});
    await Promise.all(incoming);
    await handoff('f'.repeat(32));
    assert.equal(open('handoff/take').length,0);
    assert.match(elements.extras.innerHTML,/not loaded.*Ask AI OS again/);
    kept();
    run('close()');
    await run("action('selection-discard')");
    const next = handoff('f'.repeat(32));
    reply(take('handoff/take'),{files:[],text:'replacement'});
    await next;
    assert.equal(run('pendingSelections.length'),4);
    assert.doesNotMatch(elements.extras.innerHTML,/not loaded/);
  },
  async file() {
    run(fs.readFileSync('inspector.js','utf8'));
    // The shared chat shell assumes POST. Allow file reads through GET.
    const fetch = ctx.fetch;
    ctx.fetch = (url, opts) => fetch(url, {...opts,body:opts.body || '{}'});
    for (const stale of [false,true]) {
      const loader = $el('file-loading');
      loader.isConnected = true;
      const button = {dataset:{act:'file',id:A}};
      docEvents.click[0]({target:{closest:()=>button}});
      await flush();
      assert.match(elements.inside.innerHTML,/Loading file/);
      if (stale) {
        edit();
        loader.isConnected = false;
      }
      take('file/' + A).reject(new TypeError('offline'));
      await flush();
      if (stale) kept();
      else {
        assert.ok(!elements.modal.open);
        assert.match(elements.message.textContent,/reach the workspace/);
      }
    }
  },
  async skill() {
    run("skillAction('skill-use','" + skill + "')");
    type('original');
    run("quickSearch(); action('quick-actions','summarize')");
    assert.match(elements['action-note'].textContent,/Direct.*Plain language/);
    elements['action-text'].value = 'x'.repeat(6100);
    elements['action-form'].listeners.input[0]();
    assert.match(elements['action-note'].textContent,/Brief.*Plain language/);
    let warning;
    ctx.confirm = message => {warning=message;return false;};
    await apply();
    assert.match(warning,/Brief.*Plain language/);
    assert.equal(run('harness'),skill);
    assert.equal(elements.prompt.value,'original');
    assert.equal(elements['action-text'].value.length,6100);
    assert.ok(elements.modal.open);
    assert.equal(open('upload-many').length,0);
    ctx.confirm = () => true;
    const applying = apply();
    await flush();
    reply(take('upload-many'),{ids:[R]});
    await sync({...installed,files:[{id:R,name:'Selection.txt',chars:6100}]},[]);
    await applying;
    assert.equal(run('harness'),'brief');
    assert.deepEqual(Array.from(run('attached')),[R]);
  },
  async target() {
    run("skillAction('skill-use','" + skill + "')");
    const going = run("go('chat','" + A + "')");
    await sync(installed,[turnA]);
    await going;
    type('existing conversation');
    run("showActions([], 'selection', 'summarize', true)");
    assert.match(elements['action-note'].textContent,/Plain language/);
    ctx.confirm = () => false;
    await apply();
    assert.equal(run("draftCache.get('').harness"),skill);
    assert.equal(elements.prompt.value,'existing conversation');
    assert.equal(run('chat'),A);
  }
};
(async () => {
  await syncNow(installed,[]);
  await cases[process.argv[1]]();
  assert.equal(open('submit').length,0);
  assert.equal(open('skills/install').length,0);
  console.log('passed');
})().catch(err=>{console.error(err);process.exitCode=1;});
"""
