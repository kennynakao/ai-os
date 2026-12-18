"""Delayed UI events with real browser handlers, fake file reads and no network."""

from pathlib import Path
import shutil
import subprocess
import unittest

if __package__:
    from .test_chat_client import SHELL
else:
    from test_chat_client import SHELL


@unittest.skipUnless(shutil.which("node"), "Node is optional")
class DraftRaces(unittest.TestCase):
    def check(self, case):
        result = subprocess.run(["node", "-e", SHELL + CASES, case],
                                cwd=Path(__file__).resolve().parents[1] / "web",
                                capture_output=True, text=True, timeout=15)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("passed", result.stdout)

    def test_deleted_source_chat_cannot_replace_independent_draft(self):
        self.check("quick")

    def test_deleted_source_chat_while_quick_import_is_waiting(self):
        self.check("quickImport")

    def test_file_picker_checks_draft_before_reading(self):
        self.check("textPicker")

    def test_image_picker_preserves_another_drafts_image(self):
        self.check("imagePicker")

    def test_cancel_and_reopen_picker_in_current_draft(self):
        self.check("reopen")

    def test_late_skill_removal_preserves_other_chat_selection(self):
        self.check("skill")

    def test_late_chat_update_preserves_new_dialog(self):
        self.check("pin")

    def test_stale_image_read_does_not_close_new_dialog(self):
        self.check("imageRead")

    def test_late_upload_failure_preserves_new_dialog(self):
        self.check("uploadError")


CASES = r"""
ctx.Blob = Blob;
ctx.TextDecoder = TextDecoder;
doc.removeEventListener = () => {};
$el('modal').removeEventListener = () => {};
$el('prompt').setSelectionRange = () => {};
run(fs.readFileSync('actions.js','utf8'));
run(fs.readFileSync('skills.js','utf8'));
const skill = 'skill-' + 'a'.repeat(64);
const installed = base({harnesses: [{id:skill, imported:true, name:'Saved rule',
  description:'My skill', min_files:0, skills:['Saved']}]});
const removed = base({chats:chats(B)});
const original = 'independent unsent draft';
const picture = {type:'image/png', size:2, name:'image for A'};
const file = {type:'text/plain', name:'notes.txt', size:2, arrayBuffer:async()=>Buffer.from('OK')};
async function jump(id) {
  const opening = run("go('chat','" + id + "')");
  await sync(installed, [id === A ? turnA : turnB]);
  await opening;
}
async function start() {
  await syncNow(installed, []);
  type(original);
  await jump(A);
  type('draft A');
}
function assertOriginal() {
  assert.equal(run('chat'), '');
  assert.equal(elements.prompt.value, original);
  assert.equal(run("draftCache.get('').text"), original);
  assert.equal(run('orphan.text'), 'draft A');
  assert.equal(run('attached.length'), 0);
  assert.equal(open('submit').length, 0);
}
function editSkill() {
  run("close(); skillImport(true)");
  elements['skill-source'].value = 'unsaved instructions';
}
function assertEditor() {
  assert.ok(elements.modal.open);
  assert.match(elements.inside.innerHTML, /skill-source/);
  assert.equal(elements['skill-source'].value, 'unsaved instructions');
}
const applyQuick = () => elements['action-form'].listeners.submit[0]({preventDefault() {}});
async function pick(action, id) {
  const picker = $el(id);
  let clicked = false;
  picker.click = () => { clicked = true; };
  await run("action('" + action + "','')");
  assert.ok(clicked);
  return picker;
}
function selected(target, item) {
  target.files = [item];
  return docEvents.change[0]({target});
}
const cases = {
  async quick() {
    await start();
    await run("action('quick-actions','summarize')");
    assert.equal(elements['action-text'].value, 'draft A');
    await syncNow(removed, []);
    await applyQuick();
    assertOriginal();
    assert.match(elements['action-note'].textContent, /draft changed/i);
    assert.equal(open('upload-many').length, 0);
  },
  async quickImport() {
    await start();
    await run("action('quick-actions','summarize')");
    elements['action-text'].value = 's'.repeat(6100);
    const applying = applyQuick();
    await flush();
    const upload = take('upload-many');
    await syncNow(removed, []);
    reply(upload, {ids:[R]});
    await applying;
    assertOriginal();
    assert.match(elements['action-note'].textContent, /Data map/);
    assert.equal(run('locked'), false);
  },
  async textPicker() {
    await start();
    const target = await pick('text-files','picker');
    await syncNow(removed, []);
    let read = false;
    await selected(target, {...file, arrayBuffer:async()=>{read=true;throw Error('read');}});
    assert.equal(read, false);
    assertOriginal();
    assert.equal(open('upload-many').length, 0);
  },
  async imagePicker() {
    await syncNow(installed, []);
    type(original);
    run("draftImage={name:'kept.png',data:'Y3k='}; saveDraft()");
    await jump(A);
    type('draft A');
    const target = await pick('pick-image','image-picker');
    await syncNow(removed, []);
    let read = false;
    ctx.FileReader = class { readAsDataURL() { read=true; this.onerror(); } };
    await selected(target, picture);
    assert.equal(read, false);
    assertOriginal();
    assert.equal(run('draftImage.name'), 'kept.png');
  },
  async reopen() {
    await start();
    const picker = await pick('upload','picker');
    picker.oncancel();
    await selected(picker, file);
    assert.equal(open('upload-many').length, 0);
    const accepted = await pick('text-files','picker');
    const adding = selected(accepted, file);
    await flush();
    reply(take('upload-many'), {ids:[R]});
    await sync({...installed,files:[{id:R,name:file.name,chars:2}]},[turnA]);
    await adding;
    assert.deepEqual(Array.from(run('attached')), [R]);
    const imagePicker = await pick('pick-image','image-picker');
    ctx.FileReader = class {readAsDataURL(){this.result='data:image/png;base64,YWI=';this.onload();}};
    await selected(imagePicker, picture);
    assert.equal(run('draftImage.name'), picture.name);
    assert.equal(open('submit').length, 0);
  },
  async skill() {
    await start();
    await jump(B);
    type('draft B');
    run("pickHarness('" + skill + "')");
    await jump(A);
    run("skillDialog('Remove','')");
    $el('skill-alert').parentElement = makeEl('parent');
    const removing = run("action('skill-remove','" + skill + "')");
    await flush();
    const request = take('skills/remove');
    run('close()');
    await jump(B);
    reply(request,{id:skill});
    await sync(base(),[turnB]);
    await removing;
    assert.equal(run('harness'), skill);
    assert.equal(run('draftCache.get(chat).harness'), skill);
    assert.equal(elements.prompt.value, 'draft B');
    assert.ok(elements.send.disabled);
    assert.match(elements['harness-note'].textContent, /removed/i);
    await submit();
    assert.equal(open('submit').length, 0);
    run("pickHarness('direct')");
    assert.equal(elements.send.disabled,false);
  },
  async pin() {
    await start();
    for (const failed of [false,true]) {
      run('manageChat(chat)');
      const update = run("action('pin-chat',chat).catch(fail)");
      await flush();
      const req = take('chat');
      editSkill();
      if (failed) req.reject(Error('lost receipt'));
      else {
        reply(req,{});
        await sync(installed,[turnA]);
      }
      await update;
      assertEditor();
    }
  },
  async imageRead() {
    await start();
    let end;
    ctx.FileReader = class {
      readAsDataURL(){this.result='data:image/png;base64,YWI=';end=()=>this.onload();}
    };
    ctx.picture = picture;
    const reading = run('importDrop([picture]).catch(fail)');
    await jump(B);
    editSkill();
    end();
    await reading;
    assertEditor();
    assert.equal(run('draftImage'), null);
    assert.match(elements.message.textContent, /draft changed/i);
  },
  async uploadError() {
    await start();
    ctx.file = file;
    const adding = run('importDrop([file]).catch(fail)');
    await flush();
    const req = take('upload-many');
    await jump(B);
    editSkill();
    req.reject(Error('lost receipt'));
    await adding;
    assertEditor();
    assert.match(elements.message.textContent,/No confirmation/);
    assert.equal(run('attached.length'), 0);
  },
};
cases[process.argv[1]]().then(()=>console.log('passed')).catch(e=>{console.error(e);process.exitCode=1;});
"""
