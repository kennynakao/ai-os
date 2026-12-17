"""Pending CLI reviews whose provider is unavailable on this screen.

The engine keeps a cloud request pending even when its CLI is no longer
detected (engine._waiting ignores inventory), so the client must not call it
"no longer pending". It must still never offer Send, must keep Decline and
must leave the draft alone. Node with a fake DOM; no server, CLI or network.
"""

from pathlib import Path
import shutil
import subprocess
import unittest

if __package__:
    from .test_chat_client import SHELL
else:
    from test_chat_client import SHELL


@unittest.skipUnless(shutil.which("node"), "Node is optional")
class UnavailableCliReviewTests(unittest.TestCase):
    def check(self, scenario):
        result = subprocess.run(
            ["node", "-e", SHELL + CASES, scenario],
            cwd=Path(__file__).resolve().parents[1] / "web",
            timeout=15, text=True, capture_output=True,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("passed", result.stdout)

    def test_missing_cli_review_is_reported_and_can_be_declined(self):
        self.check("missingCli")

    def test_local_only_review_still_listed_cannot_be_approved(self):
        self.check("localOnly")

    def test_finished_review_still_reports_no_longer_pending(self):
        self.check("gone")

    def test_detected_cli_review_still_loads_exact_preview(self):
        self.check("detected")


CASES = r"""
const providers = ['claude-cli', 'codex-cli', 'anthropic', 'openai'];
const pendingCli = (model) => [{id:R, chat:A, model, title:'Q'}];
const config = (cloud, prefs='ask', reviews=[]) => base({
  inventory: {online:false, models:[], cloud}, prefs:{cloud:prefs, stream:true}, reviews,
  cloud_models: Object.fromEntries(providers.map(id => [id, '<' + id + '>'])),
});
async function openChat(state) {
  const opening = run("go('chat','')");
  await sync(state, []);
  await opening;
}
const sendDisabled = () => /data-act="approve"[^>]*disabled/.test(elements.inside.innerHTML);
const cases = {
  async missingCli() {
    for (const model of ['claude-cli', 'codex-cli']) {
      const other = model === 'claude-cli' ? 'codex-cli' : 'claude-cli';
      const state = config([other, 'openai'], 'ask', pendingCli(model));
      await openChat(state);
      type('Unsent follow-up');
      elements.message.textContent = '';
      await run(`action('review','${R}')`);
      await flush();
      // Nothing is fetched or approved for an undetected CLI.
      assert.equal(open('review').length, 0);
      assert.equal(elements.modal.open, true);
      const html = elements.inside.innerHTML;
      assert.ok(html.includes('was not found on the computer running AI OS'), html);
      assert.ok(html.includes(model === 'claude-cli' ? 'Claude Code CLI' : 'Codex CLI'));
      assert.doesNotMatch(elements.message.textContent, /no longer pending/);
      assert.ok(sendDisabled());
      assert.match(html, new RegExp('data-act="stop" data-id="' + R + '"'));
      assert.equal(run('consent'), null);
      // A forced click on Send fails closed.
      await run(`action('approve','${R}')`);
      assert.equal(open('approve').length, 0);
      // Decline still reaches the server.
      await run(`action('review','${R}')`);
      const declining = run(`action('stop','${R}')`);
      await flush();
      const stop = take('stop');
      assert.deepEqual(stop.body, {id:R});
      reply(stop, {});
      await sync(config([other, 'openai']), []);
      await declining;
      assert.equal(elements.modal.open, false);
      assert.equal(elements.prompt.value, 'Unsent follow-up');
      assert.equal(open('approve').length, 0);
    }
  },
  async localOnly() {
    await openChat(config(providers, 'off', pendingCli('claude-cli')));
    await run(`action('review','${R}')`);
    await flush();
    assert.equal(open('review').length, 0);
    assert.match(elements.inside.innerHTML, /Local only/);
    assert.ok(sendDisabled());
    assert.equal(run('consent'), null);
  },
  async gone() {
    await openChat(config(['claude-cli'], 'ask', []));
    await run(`action('review','${R}')`);
    await flush();
    assert.equal(open('review').length, 0);
    assert.equal(elements.modal.open, false);
    assert.equal(elements.message.textContent, 'Request no longer pending.');
  },
  async detected() {
    const state = config(['claude-cli'], 'ask', pendingCli('claude-cli'));
    await openChat(state);
    const opening = run(`review('${R}')`);
    await flush();
    reply(take('review'), {id:R, model:'claude-cli', provider_model:'<m>', message:'Exact', digest:'b'.repeat(64)});
    await opening;
    assert.doesNotMatch(elements.inside.innerHTML, /review-unavailable/);
    assert.ok(!sendDisabled());
    assert.deepEqual({...run('consent')}, {id:R, digest:'b'.repeat(64), model:'claude-cli'});
  },
};
cases[process.argv[1]]().then(() => console.log('passed')).catch(err => {
  console.error(err);
  process.exitCode = 1;
});
"""
