"""The Activity inspector must not route a workflow to chat-only endpoints."""
import os
import shutil
import subprocess
import unittest
from pathlib import Path
import tempfile
from unittest.mock import patch

from system.store import Store, uid


class WorkflowFileEvents(unittest.TestCase):
    def test_file_history_identifies_workflow_events(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, AIOS_KEY_DIR=tmp + "/keys"):
            store = Store(Path(tmp) / "workspace")
            fid = store.upload("example.txt", "Body")
            parent_run = uid()
            store.record(parent_run, "Test hook", "local", [("read", "Used source", fid)])
            event, = store.file_events(fid)
            self.assertEqual(event["kind"], "workflow")
            self.assertEqual(event["chat"], parent_run)


@unittest.skipUnless(shutil.which("node"), "Node is optional")
class ActivityNavigation(unittest.TestCase):
    def test_workflow_history_and_stop_use_the_workflow_controls(self):
        subprocess.run(["node", "-e", CLIENT], check=True, timeout=10,
                       cwd=Path(__file__).resolve().parents[1] / "web")


CLIENT = r"""
const fs = require('node:fs'), vm = require('node:vm'), assert = require('node:assert/strict');
const job = {id:'a'.repeat(32),chat:'b'.repeat(32),title:'Review on save',created:1,
             kind:'workflow',status:'running',model:'tiny:1b'};
const wf = {id:job.chat, name:'Review on save',status:'running'};
const state = {files:[],events:[],jobs:[job],workflows:{runs:[wf],items:[]}};
const box = {
  state,turns:[], display:s=>s, icon:s=>s, e:s=>String(s ?? ''),
  btn:(command,id,text)=>'['+command+' '+id+'] '+text,
  active:r=>r.status==='running', status:r=>r.status,
  document:{addEventListener(){}},
};
vm.createContext(box);
vm.runInContext(fs.readFileSync('inspector.js','utf8'),box);
const details=box.taskDetails(job);
assert(!details.includes('[stop '+job.id+']'), 'A workflow job cannot be stopped using the chat endpoint');
assert(!details.includes('[tab library]'), 'The user should be able to open its workflow history');
assert(details.includes('[wf-stop '+job.chat+']'), 'Stop must use the parent workflow run ID');
state.workflows.runs = [];
assert(!box.taskDetails(job).includes('[wf-stop '), 'Do not offer Stop for a record without a live run');
state.jobs=[];
const old=box.fileHistory([{job:job.id,chat:job.chat,kind:'workflow',action:'read',
                           model:job.model,title:job.title,created:job.created}]);
assert(!old.includes('[chat '+job.chat+']'), 'Do not route an aged-out workflow to a missing chat');
assert(old.includes('[wf-history '));
const created = box.fileHistory([{job:job.id,chat:job.chat,kind:'workflow',action:'write',
                                 model:job.model,title:job.title,created:job.created}]);
assert(created.includes('Saved locally'));
"""
