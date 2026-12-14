"""Exercise motion policy and the installed sprite sheet without a display."""

import os
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from system.__main__ import STATIC, WEB
from system.engine import Engine


class RingTests(unittest.TestCase):
    def test_webp_has_alpha_and_64_tiles(self):
        data = (WEB / STATIC["/ring.webp"]).read_bytes()
        self.assertEqual(data[8:16], b"WEBPVP8X")
        self.assertTrue(data[20] & 0x10)
        for offset in (24, 27):
            self.assertEqual(int.from_bytes(data[offset:offset+3], "little") + 1, 8 * 192)

    def test_only_managed_guest_sets_motion_default(self):
        with tempfile.TemporaryDirectory() as home, patch("system.compute.hardware", return_value={
            "thermal": "nominal", "cpu_count": 2
        }):
            engine = Engine(home)
            for flag in ("", "0", "1"):
                with patch.dict(os.environ, AIOS_GUEST=flag):
                    host = engine.state({"models": []})["host"]
                    self.assertEqual(host["guest"], flag == "1")

    @unittest.skipUnless(shutil.which("node"), "Node is optional")
    def test_animation(self):
        subprocess.run(["node", "-e", ANIMATION], cwd=WEB, timeout=20, check=True)


ANIMATION = r"""
const assert = require("node:assert/strict");
const code = require("node:fs").readFileSync("app.js", "utf8");
const timers = new Map(), saved = new Map(), events = {};
const elements = {torus:{style:{}, setAttribute(k,v) { this[k] = v; }},
  modal:{addEventListener() {}}, history:{hidden:true}, prompt:{value:''}};
const doc = {hidden:false, addEventListener(k,fn) { events[k]=fn; }};
const state = {jobs:[], host:{guest:false}, compute:{paused:false}};
const ctx = require("node:vm").createContext({
  state, document:doc, $:id => elements[id], active:() => true,
  matchMedia:q => ({matches:q.includes('reduced-motion'),addEventListener() {}}),
  clearTimeout:id => timers.delete(id), setTimeout:(fn,ms) => (timers.set(fn,ms),fn),
  localStorage: {getItem:k=>saved.get(k),setItem:(k,v)=>saved.set(k,v)},
});
require("node:vm").runInContext(code.slice(code.indexOf('const still ='),
  code.indexOf('function startScreen()')), ctx);
const ring = elements.torus;
ctx.animateRing();
assert.equal(timers.size,0);
assert.equal(ring['aria-label'],'Play ring animation');
state.host.guest=true;
ctx.animateRing();
const positions = new Set();
for (let i=0;i<64;i++) {
  assert.deepEqual([...timers.values()],[56]);
  positions.add(ring.style.backgroundPosition);
  const fn = [...timers.keys()][0]; timers.delete(fn); fn();
}
assert.equal(positions.size,64);
assert.equal(ring.style.backgroundPosition,'0% 0%');
ring.onclick();
assert.equal(saved.get('aios-ring-motion'),'pause');
assert.equal(timers.size,0);
ring.onclick();
assert.equal(saved.get('aios-ring-motion'),'play');
assert.equal(ring['aria-label'],'Pause ring animation');
doc.hidden=true;
events.visibilitychange();
assert.equal(timers.size,0);
doc.hidden=false;
state.jobs.push({});
events.visibilitychange();
assert.deepEqual([...timers.values()],[167]);
state.compute.paused=true;
ctx.animateRing();
assert.equal(timers.size,0);
"""
