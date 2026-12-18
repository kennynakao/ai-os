"""Exercise real composer event handlers with simulated browser and account state."""

from pathlib import Path
import shutil
import subprocess
import unittest

if __package__:
    from .test_chat_client import SHELL
else:
    from test_chat_client import SHELL


@unittest.skipUnless(shutil.which("node"), "Node is optional")
class ChatUsability(unittest.TestCase):
    def check(self, case):
        run = subprocess.run(["node", "-e", SHELL + CASES, case], timeout=15,
                             cwd=Path(__file__).resolve().parents[1] / "web",
                             text=True, capture_output=True)
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertIn("passed", run.stdout)

    def test_retry_is_an_editable_draft_and_keeps_missing_files_visible(self):
        self.check("restore")

    def test_unicode_drafts_and_orphans_count_characters_instead_of_code_units(self):
        self.check("unicode")

    def test_recovered_image_cannot_be_sent_as_text_without_removing_it(self):
        self.check("missing")

    def test_cancel_switch_and_disallow_stale_or_revoked_choices(self):
        self.check("cancel")

    def test_recovery_respects_existing_drafts_and_pending_submissions(self):
        self.check("pending")

    def test_clipboard_and_drop_require_explicit_image_model(self):
        self.check("paste")

    def test_quick_actions_cannot_discard_an_image_or_a_deleted_source(self):
        self.check("quick")

    def test_delayed_approval_does_not_close_a_new_dialog(self):
        self.check("late")

    def test_text_paste_and_mixed_file_drops_do_not_stage_images(self):
        self.check("mixed")

    def test_reading_history_while_reply_streams_and_jumping_to_latest(self):
        self.check("jump")

    def test_command_k_reopens_search_before_the_previous_close_event(self):
        self.check("reopenSearch")


CASES = r"""
const providers = ['claude-cli', 'codex-cli', 'openai'];
const config = (cloud = providers, access = 'ask') => base({
  inventory: {online:false, models:[], cloud}, prefs:{cloud:access, stream:true}
});
const problem = {...turnA, model:'claude-cli', status:'failed', answer:'', reason:'Limit reached'};
async function start(events=[]) {
  run("chat='" + A + "';");
  await syncNow(config(), [{...problem, events}]);
  assert.match(elements.pane.innerHTML, /Try another model/);
}
const pick = () => run("action('switch-model','" + problem.id + "')");
const chooseCodex = () => run("action('recover-with','codex-cli')");
const image = {type:'image/png', size:2, name:'<photo>.png'};
function reader() {
  ctx.FileReader = class {
    readAsDataURL() { this.result = 'data:image/png;base64,YWI='; this.onload(); }
  };
}
const cases = {
  async reopenSearch() {
    ctx.findContent = () => {};
    run('initWorkspace()');
    await syncNow(config(), []);
    const shortcut = () => {
      for (const fn of docEvents.keydown)
        fn({target:elements.prompt,key:'k',metaKey:true,preventDefault() {}});
    };
    shortcut();
    assert.ok(elements.modal.open);
    run("close()");
    // The previous input stays in the DOM until the queued close event fires.
    assert.ok(elements.query && !elements.modal.open);
    shortcut();
    assert.ok(elements.modal.open);
    let selected = false;
    elements.query.select = () => { selected = true; };
    shortcut();
    assert.ok(selected);
  },
  async jump() {
    run("chat='" + A + "';");
    await syncNow(config(), [{...turnA, model:'codex-cli', status:'running'}]);
    const pane = elements.pane, jump = elements['jump-latest'];
    assert.ok(jump.hidden);
    type('Keep my draft');
    Object.assign(pane, {scrollHeight: 2000, clientHeight: 510, scrollTop: 300});
    pane.listeners.scroll[0]();
    assert.ok(!jump.hidden);
    run("liveChanges({[turns[0].id]: {answer:'More text'}}, true)");
    assert.equal(pane.scrollTop, 300);
    jump.listeners.click[0]();
    assert.equal(pane.scrollTop, 2000);
    assert.ok(jump.hidden);
    assert.equal(elements.prompt.value, 'Keep my draft');
    pane.scrollTop = 0;
    run("view='activity'");
    pane.listeners.scroll[0]();
    assert.ok(jump.hidden);
  },
  async late() {
    const model = 'codex-cli';
    await syncNow({...config(),reviews:[{id:R,chat:A,model}]},[]);
    const preview = run("review('" + R + "')");
    await flush();
    reply(take('review'), {id:R,model,message:'hello',digest:'a'.repeat(64)});
    await preview;
    const approval = run("action('approve','" + R + "')");
    await flush();
    const receipt = take('approve');
    run("close(); showModels()");
    reply(receipt,{});
    await sync(config(),[]);
    await approval;
    assert.ok(elements.modal.open);
    assert.match(elements.inside.innerHTML,/Choose a model/);
    assert.equal(open('approve').length,0);
  },
  async restore() {
    await start([{action:'read', asset:B, label:'Read private.txt locally'}, {action:'image'}]);
    await pick();
    assert.match(elements.inside.innerHTML, /original image/);
    assert.match(elements.inside.innerHTML, /Codex CLI/);
    assert.doesNotMatch(elements.inside.innerHTML, /OpenAI API/);
    assert.doesNotMatch(elements.inside.innerHTML, /Claude Code CLI/);
    await chooseCodex();
    assert.equal(run('model'), 'codex-cli');
    assert.equal(elements.prompt.value, problem.question);
    assert.equal(run('draftImage.missing'), true);
    assert.match(elements.extras.innerHTML,/Reattach image/);
    assert.match(elements.attached.innerHTML, /private.txt.*Unavailable/);
    assert.ok(elements.send.disabled);
    assert.equal(open('submit').length + open('approve').length, 0);
  },
  async unicode() {
    await start();
    const s = '🍎'.repeat(3500);
    type(s);
    run("restoreDraft(chat)");
    assert.equal(elements.prompt.value,s);
    run("rescueDraft(chat)");
    assert.equal(run("orphan.text"),s);
  },
  async missing() {
    await start([{action:'image'}]);
    await pick();
    await chooseCodex();
    assert.ok(elements.send.disabled);
    await submit();
    assert.equal(open('submit').length,0);
    assert.match(elements.attached.innerHTML,/Original image.*Missing/);
    await run("action('detach-image','')");
    assert.ok(!elements.send.disabled);
    assert.equal(open('submit').length,0);
  },
  async cancel() {
    await start();
    type('Keep this');
    await pick();
    assert.match(elements.inside.innerHTML, /Separate API billing/);
    run('close()');
    await chooseCodex();
    assert.equal(elements.prompt.value,'Keep this');
    await pick();
    await syncNow(config(providers, 'off'), [problem]);
    await chooseCodex();
    assert.equal(elements.prompt.value,'Keep this');
    assert.equal(run('model'),'auto');
    assert.doesNotMatch(elements.pane.innerHTML, /Try another model/);
    await syncNow(config(), [problem]);
    await pick();
    run("modal('New dialog','')");
    await chooseCodex();
    assert.equal(elements.prompt.value,'Keep this');
    assert.ok(elements.modal.open);
    assert.equal(open('submit').length, 0);
  },
  async pending() {
    await start();
    type('Keep this');
    ctx.confirm = () => false;
    await pick();
    await chooseCodex();
    assert.equal(elements.prompt.value,'Keep this');
    ctx.confirm = () => true;
    await pick();
    run("ops.set(chat, {body:{}})");
    await chooseCodex();
    assert.equal(elements.prompt.value,'Keep this');
    run("ops.delete(chat)");
    await pick();
    await chooseCodex();
    assert.equal(elements.prompt.value,problem.question);
    assert.equal(run('model'),'codex-cli');
    assert.ok(!elements.send.disabled);
    assert.equal(open('submit').length,0);
    const sent = submit();
    await flush();
    const req = take('submit');
    assert.equal(req.body.prompt, problem.question);
    assert.equal(req.body.model,'codex-cli');
    assert.equal(req.body.expected_last_turn,problem.id);
    reply(req, {error:'simulated'},400);
    await sent;
  },
  async paste() {
    run('initWorkspace()');
    await syncNow(config(), []);
    reader();
    type('Look at this');
    let prevented = false;
    elements.prompt.listeners.paste[0]({preventDefault(){prevented=true;},
      clipboardData:{files:[image],getData:()=>''}});
    await flush();
    assert.ok(prevented);
    assert.equal(run('model'),'auto');
    assert.ok(elements.send.disabled);
    assert.match(elements.attached.innerHTML,/&lt;photo&gt;/);
    run('showModels()');
    assert.match(elements.inside.innerHTML,/Codex CLI/);
    assert.doesNotMatch(elements.inside.innerHTML,/OpenAI API|File search|data-id="auto"/);
    await run("action('use','codex-cli')");
    assert.ok(!elements.send.disabled);
    await syncNow(config([], 'off'), []);
    assert.ok(elements.send.disabled);
    assert.equal(open('submit').length,0);
    assert.equal(open('upload-many').length,0);
  },
  async quick() {
    run(fs.readFileSync('actions.js', 'utf8'));
    await syncNow(config(), []);
    reader();
    await run("action('use','codex-cli')");
    await run("importDrop([{type:'image/png', size:2, name:'sample.png'}])");
    type('My question');
    assert.doesNotMatch(elements.extras.innerHTML, /quick-actions/);
    await run("action('quick-actions','summarize')");
    assert.equal(run('draftImage.name'),'sample.png');
    assert.equal(elements.prompt.value,'My question');
    assert.match(elements.message.textContent, /Remove the image/);
    await run("action('detach-image','')");
    run("attached = ['missing']; compose()");
    await run("action('quick-actions','summarize')");
    assert.match(elements.message.textContent,/missing files/);
    assert.equal(run('attached.length'),1);
    assert.equal(elements.prompt.value,'My question');
    assert.equal(open('submit').length, 0);
  },
  async mixed() {
    run('initWorkspace()');
    await syncNow(config(), []);
    reader();
    elements.prompt.listeners.paste[0]({preventDefault(){throw Error('prevented text paste');},
      clipboardData:{files:[image],getData:()=> 'selected text'}});
    await assert.rejects(run("importDrop([{type:'image/png'},{type:'text/plain'}])"), /separately/);
    await assert.rejects(run("importDrop([{type:'application/pdf',name:'file.pdf'}])"),/PDF/);
    await assert.rejects(run("importDrop([{type:'image/gif',name:'file.gif',size:5}])"), /PNG or JPEG/);
    assert.equal(run('draftImage'),null);
    assert.equal(open('upload-many').length,0);
  }
};
cases[process.argv[1]]().then(()=>console.log('passed')).catch(err=>{console.error(err);process.exitCode=1});
"""
