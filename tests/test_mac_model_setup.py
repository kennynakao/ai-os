"""Offline setup checks. No model, active Ollama, or network required."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]


class MacModelSetupTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which('bash'), 'requires bash')
    def test_signed_tree_is_never_runtime_storage(self):
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            tree = base / 'AI OS.app/Contents/Resources/AIOS'
            script = tree / 'scripts/local-ollama.sh'
            script.parent.mkdir(parents=True)
            shutil.copy(ROOT / 'scripts/local-ollama.sh', script)
            tools = base / 'tools'
            tools.mkdir()
            for name, body in [('uname', 'echo Darwin arm64'), ('curl', 'touch "$MARKER"; exit 2')]:
                path = tools / name
                path.write_text('#!/bin/sh\n' + body + '\n')
                path.chmod(0o700)
            marker = base / 'unexpected-network'
            env = {'PATH': str(tools) + os.pathsep + os.defpath, 'HOME': str(base),
                   'AIOS_OFFLINE': '1', 'MARKER': str(marker)}
            def attempt():
                return subprocess.run(['bash', str(script), 'install'], env=env,
                                      text=True, capture_output=True, timeout=8)
            self.assertNotEqual(attempt().returncode, 0)
            env['AIOS_OLLAMA_RUNTIME'] = str(tree)
            self.assertNotEqual(attempt().returncode, 0)
            private = base / 'Application Support/AI OS/Local Models'
            private.mkdir(parents=True, mode=0o700)
            env['AIOS_OLLAMA_RUNTIME'] = str(private)
            result = attempt()
            self.assertNotEqual(result.returncode, 0)
            self.assertIn('paused', result.stderr)
            self.assertTrue((private / 'models').is_dir())
            self.assertFalse(marker.exists())
            self.assertEqual(set(tree.rglob('*')), {script.parent, script})

    @unittest.skipUnless(shutil.which('node'), 'requires Node.js')
    def test_setup_consent_progress_retry_and_return(self):
        subprocess.run(['node', '-e', r"""
const vm = require('node:vm'), assert = require('node:assert/strict');
const code = require('node:fs').readFileSync('web/setup.js','utf8');
let listener, consent = false, starts = 0, pulls = 0;
const context = {
  document: {addEventListener: (_, f) => listener = f}, setInterval, clearInterval,
  fmt: n => n+' bytes', e: String, icon: () => '', btn: (...args) => args.join(' '),
  view: 'library', pageKey: '', render: () => {}, confirm: () => consent,
  state: {inventory:{online:false,models:[]}, jobs:[], host:{free:123},
    suggestions:[{name:'heavy',blocked:'too big'}, {name:'small',size:10}]},
  api: async (path, params) => {
    if (path === 'pull') { pulls++; assert.equal(params.model,'small'); return {id:'job'}; }
    assert.equal(path,'refresh');
  }, refresh: async () => {}, active: j => j.status === 'running',
};
vm.createContext(context);
const draw = vm.runInContext(code+'; localSetup',context);
const click = key => listener({target:{closest: () => ({dataset:{localSetup:key}})}});
(async () => {
  assert.equal(draw(), '');
  context.webkit = {messageHandlers:{aiOSSetup:{postMessage: async op => {
    assert.equal(op,'start'); starts++; return false;
  }}}};
  assert.match(draw(), /Set up Ollama/);
  assert.equal(starts,0);
  await click('start');
  assert.equal(starts,1);
  assert.equal(pulls,0);
  context.state.inventory.online = true;
  assert.match(draw(), /Try small/);
  await click('pull');
  assert.equal(pulls,0);
  consent = true;
  await click('pull');
  assert.equal(pulls,1);
  const job = {id:'job',status:'running',kind:'download',model:'small'};
  context.state.jobs.push(job);
  assert.match(draw(job), /Stop/);
  await click('pull');
  assert.equal(pulls,1);
  job.status = 'failed';
  assert.match(draw(), /Try again/);
  context.state.inventory.models.push({name:'small'});
  assert.match(draw(), /use small Return to chat/);
})().catch(err => { console.error(err); process.exitCode=1; });
"""], cwd=ROOT, timeout=10, check=True)
