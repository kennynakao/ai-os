"""Whitespace-only text beside files must not leave Quick actions undraftable."""

from pathlib import Path
import shutil
import subprocess
import unittest

from system.handoff import Handoffs


class BlankTextBesideFilesTests(unittest.TestCase):
    def test_server_accepts_blank_text_when_files_are_present(self):
        # The boundary the client must handle: this selection is valid.
        inbox = Handoffs()
        selection = {"text": " \n\t", "files": [{"name": "notes.md", "text": "Local note"}]}
        self.assertEqual(inbox.take(inbox.put(selection)), selection)

    @unittest.skipUnless(shutil.which("node"), "Node is optional")
    def test_quick_actions_can_draft_files_with_blank_text(self):
        subprocess.run(["node", "-e", CLIENT], cwd=Path(__file__).resolve().parents[1] / "web",
                       check=True, timeout=15)


CLIENT = r"""
const assert = require('node:assert/strict');
const fs = require('node:fs'), vm = require('node:vm');
const formIds = ['action-form', 'action-text', 'instructions', 'create-draft', 'action-note', 'recipe-mode'];
let html = '';
const els = {};
const $ = id => {
  if (formIds.includes(id) && !html.includes('id="' + id + '"')) return null;
  return els[id] ??= {
    value:'', dataset:{}, textContent:'', disabled:false, open:true, scrollTop:0,
    addEventListener(){}, removeEventListener(){}, querySelectorAll:()=>[], querySelector:()=>null,
    focus(){ focused = id; }, replaceChildren(){},
  };
};
let focused = '';
const box = {
  $, e:t=>String(t), btn:()=>'', icon:()=>'', fmt:n=>n + ' B', harnesses:()=>[], Blob,
  modal(title, h) { html = h; for (const id of formIds) delete els[id]; },
  state:{inventory:{models:['local'], cloud:[]}, prefs:{cloud:'off'}, files:[]},
  locked:false, importing:false, location:{hash:''},
};
vm.createContext(box);
vm.runInContext(fs.readFileSync('actions.js', 'utf8'), box);
const file = {name:'notes.md', text:'Local note'};

// Desktop handoff or composer draft: files plus whitespace-only text.
for (const blank of [' \n\t', '   ']) {
  box.showActions([file], blank, '', true);
  assert.equal($('action-text'), null, 'no required empty source box');
  assert.equal($('create-draft').disabled, false, 'draft can be created');
  assert.equal($('instructions').value.length > 0, true);
}

// Unchanged behaviour: real text keeps its editable box; nothing at all needs input.
box.showActions([file], 'quoted', '', true);
assert.equal($('action-text').value, 'quoted');
assert.equal($('create-draft').disabled, false);
box.showActions([], '', '', false);
assert.notEqual($('action-text'), null);
assert.equal($('create-draft').disabled, true);
assert.equal(focused, 'action-text');
focused = '';
box.showActions([], '  ', '', false);
assert.equal($('create-draft').disabled, true);
assert.equal(focused, 'action-text');
"""


if __name__ == "__main__":
    unittest.main()
