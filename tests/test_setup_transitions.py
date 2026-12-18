"""Guided Mac installer and Library redraws using a synthetic native bridge."""

from pathlib import Path
import shutil
import subprocess
import unittest

if __package__:
    from .test_chat_client import SHELL
else:
    from test_chat_client import SHELL


@unittest.skipUnless(shutil.which("node"), "Node is optional")
class SetupTransitions(unittest.TestCase):
    def check(self, case):
        script = SHELL + SETUP + case + "\n})().catch(e => {console.error(e);process.exitCode=1});"
        res = subprocess.run(["node", "-e", script], cwd=Path(__file__).resolve().parents[1] / "web",
                             text=True, capture_output=True, timeout=10)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(res.stdout.strip(), "passed")

    def test_progress_does_not_hide_or_erase_custom_input(self):
        self.check(r"""
  const pane = $el('pane');
  let field, html;
  doc.getElementById = id => id === 'custom' ? field && {querySelector: () => field} : $el(id);
  Object.defineProperty(pane, 'innerHTML', {
    get: () => html,
    set(value) {
      html = value;
      field = !html.includes('id="custom"') ? null : {
        value:'', focus(){doc.activeElement = this;},
        setSelectionRange(start,end,direction){this.selection = [start,end,direction];}
      };
    }
  });
  data.inventory.online = true;
  run('render(true)');
  field.value = 'my-model:1b';
  field.focus();
  Object.assign(field, {selectionStart:1, selectionEnd:5, selectionDirection:'forward'});
  run('render(true)');
  assert.equal(field.value, 'my-model:1b');
  assert.equal(doc.activeElement, field);
  assert.deepEqual(field.selection, [1,5,'forward']);
  data.jobs = [job];
  run('render()');
  assert.match(html, /Downloading small/);
  assert.match(html, /Stop/);
  assert.equal(field, null);
  data.jobs = [];
  run('render()');
  assert.equal(field.value, 'my-model:1b');
  console.log('passed');
""")

    def test_pause_survives_external_ollama_coming_online(self):
        self.check(r"""
  const request = click('start');
  await tick();
  data.inventory.online = true;
  data.inventory.models = [{name:'other',size:1}];
  run('render()');
  assert.match($el('pane').innerHTML, /Pause/);
  await click('cancel');
  await request;
  assert.doesNotMatch(draw(), /Pause/);
  assert.equal(cancels, 1);
  console.log('passed');
""")

    def test_only_requested_model_completes_guided_download(self):
        self.check(r"""
  const request = click('start');
  data.inventory.online = true;
  finish(true);
  await request;
  await click('pull');
  data.inventory.models = [{name:'other',size:1}];
  data.jobs = [job];
  assert.match(run('localSetup(data.jobs[0])'), /Stop/);
  job.status = 'failed';
  job.reason = 'Free more space on <disk>';
  assert.match(draw(), /Free more space on &lt;disk&gt;/);
  assert.doesNotMatch(draw(), /Ready for local chat/);
  job.status = 'done';
  assert.match(draw(), /Waiting for Ollama to list small/);
  data.inventory.models.push({name:'small',size:1});
  assert.match(draw(), /small is installed/);
  data.inventory.models = [];
  assert.match(draw(), /Download model/);
  console.log('passed');
""")


SETUP = r"""
(async () => {
  let tick, finish, cancels = 0;
  ctx.setInterval = fn => { tick = fn; return 1; };
  ctx.clearInterval = () => {};
  ctx.webkit = {messageHandlers:{aiOSSetup:{postMessage(cmd){
    if (cmd === 'start') return new Promise(resolve => { finish = resolve; });
    if (cmd === 'progress') return 1024;
    if (cmd === 'cancel') { cancels++; finish(false); return true; }
    throw Error(cmd);
  }}}};
  const job = {id:A, title:'Install small', model:'small', kind:'download', status:'running', updated:2};
  const data = ctx.data = base({inventory:{online:false,models:[]}, suggestions:[{name:'small',size:10}]});
  run("state=data; view='library'; api=async () => ({id:'" + A + "'}); refresh=async () => {}");
  run(fs.readFileSync('inspector.js','utf8'));
  run(fs.readFileSync('setup.js','utf8'));
  const listener = docEvents.click.at(-1);
  const click = key => listener({target:{closest:() => ({dataset:{localSetup:key}})}});
  const draw = () => run('localSetup()');
"""
