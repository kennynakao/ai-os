"""Cloud CLI choices and consent, with two simulated providers and no subprocesses except Node."""

from pathlib import Path
import shutil
import subprocess
import unittest

if __package__:
    from .test_chat_client import SHELL
else:
    from test_chat_client import SHELL


@unittest.skipUnless(shutil.which("node"), "Node is optional")
class CloudCliClientTests(unittest.TestCase):
    def check(self, scenario):
        result = subprocess.run(
            ["node", "-e", SHELL + CLI, scenario],
            cwd=Path(__file__).resolve().parents[1] / "web",
            timeout=15, text=True, capture_output=True,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("passed", result.stdout)

    def test_quick_option_bound_to_selected_mode_and_cli_progress(self):
        self.check("quick")

    def test_image_draft_and_decoded_review(self):
        self.check("images")

    def test_offline_vision_attachment_and_lost_capability(self):
        self.check("localVision")

    def test_cli_and_api_choices_are_distinct_and_require_ask(self):
        self.check("choices")

    def test_cli_selection_survives_refresh_without_rerouting_a_draft(self):
        self.check("refresh")

    def test_keyboard_picker_respects_image_compatibility_and_cloud_access(self):
        self.check("palette")

    def test_review_distinguishes_accounts_and_rejects_stale_approval(self):
        self.check("review")

    def test_local_only_after_moving_deleted_chat_draft(self):
        self.check("draft")


CLI = r"""
const providers = ['claude-cli', 'codex-cli', 'anthropic', 'openai'];
const names = ['Claude Code CLI', 'Codex CLI', 'Claude API', 'OpenAI API'];
const config = (cloud=providers, prefs='ask', reviews=[]) => base({
  inventory: {online:false, models:[], cloud}, prefs:{cloud:prefs, stream:true}, reviews,
  cloud_models: Object.fromEntries(providers.map(id => [id, '<' + id + '>'])),
});
const cases = {
  async palette() {
    ctx.findContent = () => {};
    const setup = config();
    setup.inventory.models = [{name:'local-text'}, {name:'local-vision', capabilities:['vision','completion']}];
    await syncNow(setup, []);
    const list = query => {
      run('quickResults(' + JSON.stringify(query) + ')');
      return elements.results.innerHTML;
    };
    type('Unsent question');
    assert.match(list('codex'), /Cloud · asks before sending.*Codex CLI/s);
    assert.match(list('sign-in'), /Settings/);
    assert.match(list('openai'), /OpenAI API/);
    run("draftImage={name:'sample.png',data:'data:image/png;base64,YWI='}");
    const options = list('');
    assert.doesNotMatch(options, /OpenAI API|Claude API|local-text/);
    assert.match(options, /local-vision/);
    assert.match(options, /Claude Code CLI/);
    await run("action('use','codex-cli')");
    assert.equal(run('model'),'codex-cli');
    assert.equal(elements.prompt.value, 'Unsent question');
    assert.equal(run('draftImage.name'), 'sample.png');
    await syncNow(config(providers,'off'), []);
    assert.doesNotMatch(list('codex'), /Codex CLI/);
    await run("action('use','codex-cli')");
    assert.equal(run('model'),'auto');
    assert.equal(pending.filter(r=>!r.done).length, 0);
  },
  async quick() {
    const model = 'codex-cli', reviews = [{id:R, chat:A, model, title:'Q'}];
    for (const checked of [true, false]) {
      await syncNow(config(providers,'ask',reviews), []);
      const opening = run(`review('${R}')`);
      await flush();
      reply(take('review'), {id:R, model, provider_model:'CLI default', message:'hello',
        digest:'a'.repeat(64), quick_digest:'b'.repeat(64)});
      await opening;
      assert.match(elements.inside.innerHTML, /id="quick-reply" checked/);
      $el('quick-reply').checked = checked;
      const request = run(`action('approve','${R}')`);
      await flush();
      const approval = take('approve');
      assert.deepEqual(approval.body, {id:R, digest:(checked ? 'b' : 'a').repeat(64)});
      reply(approval, {});
      await sync(config(), []);
      await request;
    }
    run("turns=[{id:'x', model:'codex-cli', status:'running', answer:''}]");
    run("liveChanges({x:{cli_stage:'waiting',cli_seconds:3,answer:''}},true)");
    assert.equal(elements['waiting-x'].textContent, 'Waiting for Codex · 3s');
    const badge = makeEl('badge');
    $el('turn-x').querySelector = () => badge;
    run("liveChanges({x:{cli_stage:'writing',cli_seconds:4,answer:'<draft>'}},true)");
    assert.equal(badge.textContent,'Writing');
    run("liveChanges({x:{cli_stage:'finishing',cli_seconds:4,answer:'<draft>'}},true)");
    assert.equal(badge.textContent,'Finishing');
    assert.match(run('transcript()'), />Finishing</);
    assert.equal(elements['response-x'].textContent, '<draft>');
  },
  async localVision() {
    const state = config([], 'off');
    state.inventory = {online:true, cloud:[], models:[
      {name:'local', capabilities:['completion','vision'], size:100},
      {name:'other', capabilities:['completion'], size:50}
    ]};
    await syncNow(state, []);
    run('showModels()');
    assert.match(elements.inside.innerHTML, /Vision/);
    assert.equal(run('canAttachImage()'), false);
    await run("action('use', 'local')");
    await run("action('attach', '')");
    assert.match(elements.inside.innerHTML, /pick-image/);
    assert.match(elements.inside.innerHTML, /local Ollama/);
    assert.doesNotMatch(elements.inside.innerHTML, /CLI review/);
    ctx.FileReader = class {
      readAsDataURL(file) { this.result = 'data:image/png;base64,' + file.bytes; this.onload(); }
    };
    run('close()');
    await run("attachImage({type:'image/png',size:2,name:'local.png',bytes:'YWI='})");
    type('describe');
    await run("action('use', 'other')");
    assert.ok(elements.send.disabled);
    await run("action('use', 'local')");
    assert.ok(!elements.send.disabled);
    const sending = submit();
    await flush();
    const op = take('submit');
    assert.equal(op.body.model, 'local');
    assert.equal(op.body.image, 'YWI=');
    reply(op, {error:'test'}, 400);
    await sending;
    state.inventory.models[0].capabilities = ['completion'];
    await syncNow(state, []);
    assert.ok(elements.send.disabled);
    assert.match(elements.extras.innerHTML, /local vision/);
    assert.equal(open('review').length, 0);
  },
  async images() {
    const model = 'codex-cli', reviews = [{id:R, chat:A, model, title:'Q'}];
    await syncNow(config(providers, 'ask', reviews), []);
    await run("action('use', 'codex-cli')");
    ctx.FileReader = class {
      readAsDataURL(file) { this.result = 'data:image/png;base64,' + file.bytes; this.onload(); }
    };
    await run("attachImage({type:'image/png',size:2,name:'<test>.png',bytes:'YWI='})");
    assert.match(elements.attached.innerHTML, /&lt;test&gt;.png/);
    type('describe');
    await run("action('use', 'auto')");
    assert.ok(elements.send.disabled);
    await run("action('use', 'codex-cli')");
    const sending = submit();
    await flush();
    const op = take('submit');
    assert.equal(op.body.image, 'YWI=');
    assert.ok(!JSON.stringify(op.body).includes('<test>'));
    reply(op, {error:'test'}, 400);
    await sending;
    assert.ok(run("matchesOperation({...currentDraft(),prompt:'describe',image:'YWI='}, currentDraft())"));
    assert.ok(!run("matchesOperation({...currentDraft(),prompt:'describe',image:'eA=='}, currentDraft())"));
    let complete;
    ctx.FileReader = class {
      readAsDataURL() { complete = () => { this.result = 'data:image/png;base64,eA=='; this.onload(); }; }
    };
    const late = run("attachImage({type:'image/png',size:1,name:'late.png'})");
    await run("action('detach-image','')");
    complete();
    await assert.rejects(late, /Draft changed/);
    assert.equal(run('draftImage'), null);

    const canvas = $el('review-image');
    let drawn = false, finish;
    canvas.isConnected = true;
    canvas.getContext = () => ({drawImage() {drawn = true;}});
    ctx.Blob = Blob;
    ctx.atob = atob;
    ctx.createImageBitmap = async blob => {
      assert.equal(await blob.text(), 'ab');
      return new Promise((resolve, reject) => { finish = ok => ok ?
        resolve({width:2, height:1, close() {}}) : reject(Error()); });
    };
    for (const scenario of ['failed','stale','ok']) {
      const opening = run(`review('${R}')`);
      await flush();
      const request = take('review');
      assert.equal(request.body.images, true);
      reply(request, {id:R, model, message:'describe', digest:'a'.repeat(64), image:'YWI=', mime:'image/png'});
      await flush();
      assert.equal(run('consent'), null);
      assert.match(elements.inside.innerHTML, /data-act="approve"[^>]*disabled/);
      if (scenario === 'stale') run('close()');
      finish(scenario !== 'failed');
      await opening;
      assert.equal(!!run('consent'), scenario === 'ok');
      assert.equal(drawn, scenario === 'ok');
    }
    assert.equal(canvas.width, 2);
    run('close()');
    assert.equal(canvas.width, 0);
    assert.equal(canvas.height, 0);
  },
  async choices() {
    await syncNow(config(['codex-cli', 'openai']), []);
    const html = run('settings()');
    for (const hint of ['AIOS_CLAUDE_CLI', 'AIOS_CODEX_CLI', 'OPENAI_API_KEY', 'ANTHROPIC_API_KEY',
                        'Detected', 'Not found', 'Key configured', 'No key']) assert.ok(html.includes(hint));
    assert.match(html, /&lt;codex-cli&gt;/);
    assert.doesNotMatch(html, /<codex-cli>|CLI_API_KEY|Subscription sign-in is not available/);
    run('showModels()');
    assert.match(elements.inside.innerHTML, /Codex CLI/);
    assert.match(elements.inside.innerHTML, /OpenAI API/);
    assert.doesNotMatch(elements.inside.innerHTML, /data-id="claude-cli"|data-id="anthropic"/);
    await syncNow(config(), []);
    run('showModels()');
    for (const name of names) assert.ok(elements.inside.innerHTML.includes(name));
    // The picker can remain open while another client disables cloud access.
    await syncNow(config(providers, 'off'), []);
    await run("action('use', 'codex-cli')");
    assert.equal(run('model'), 'auto');
    run('showModels()');
    assert.doesNotMatch(elements.inside.innerHTML, /data-id="(claude-cli|codex-cli|openai|anthropic)"/);
    assert.equal(open('submit').length, 0);
  },
  async refresh() {
    for (const id of providers.slice(0, 2)) {
      await syncNow(config(), []);
      await run(`action('use','${id}')`);
      type('Draft for ' + id);
      await syncNow(config(), []);
      assert.equal(run('model'), id);
      assert.equal(elements.send.disabled, false);
      await syncNow(config(['openai']), []);
      assert.equal(run('model'), id);
      assert.equal(elements.send.disabled, true);
      await submit();
      assert.equal(open('submit').length, 0);
      await syncNow(config(), []);
      assert.equal(elements.prompt.value, 'Draft for ' + id);
      assert.equal(elements.send.disabled, false);
      const sending = submit();
      await flush();
      const request = take('submit');
      assert.equal(request.body.model, id);
      reply(request, {error:'Simulated refusal'}, 400);
      await sending;
      assert.equal(open('approve').length, 0);
      await syncNow(config(providers, 'off'), []);
      assert.equal(run('model'), 'auto');
      assert.equal(elements.send.disabled, true);
    }
  },
  async draft() {
    const initial = config();
    await syncNow(initial, []);
    const jumping = run(`go("chat","${A}")`);
    await sync(initial, [turnA]);
    await jumping;
    await run("action('use', 'claude-cli')");
    type('Bring this back');
    const localOnly = {...config(providers, 'off'), chats:chats(B)};
    await syncNow(localOnly, []);
    assert.ok(run('orphan'));
    const moving = run("action('orphan-move','')");
    await sync(localOnly, []);
    await moving;
    assert.equal(elements.prompt.value, 'Bring this back');
    assert.equal(run('model'), 'auto');
    assert.equal(elements.send.disabled, true);
    assert.equal(open('submit').length, 0);
  },
  async review() {
    for (const [i, model] of providers.entries()) {
      const reviews = [{id:R, chat:A, model, title:'Q'}];
      await syncNow(config(providers, 'ask', reviews), []);
      const opening = run(`review('${R}')`);
      await flush();
      reply(take('review'), {id:R, model, provider_model:'<model>', message:'Exact <text>', digest:'a'.repeat(64)});
      await opening;
      const preview = elements.inside.innerHTML;
      assert.ok(preview.includes('Send this to ' + names[i]));
      assert.match(preview, /Exact &lt;text&gt;/);
      assert.match(preview, /&lt;model&gt;/);
      if (i < 2) {
        assert.match(preview, /account limits/);
        assert.doesNotMatch(preview, /API billing/);
      } else assert.match(preview, /API billing/);
      assert.ok(run('consent'));
      if (i === 0) {
        await syncNow(config(['openai'], 'ask', reviews), []);
        assert.equal(run('consent'), null);
        await run(`action('approve','${R}')`);
        assert.equal(open('approve').length, 0);
      } else {
        const approval = run(`action('approve','${R}')`);
        await flush();
        const granted = take('approve');
        assert.deepEqual(granted.body, {id:R, digest:'a'.repeat(64)});
        reply(granted, {});
        await sync(config(), []);
        await approval;
        await run(`action('approve','${R}')`);
        assert.equal(open('approve').length, 0);
      }
    }
  },
};
cases[process.argv[1]]().then(() => console.log('passed')).catch(err => {
  console.error(err);
  process.exitCode = 1;
});
"""
