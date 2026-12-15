"""Request budgeting and recovery independent of the machine running the test."""
import tempfile
import unittest
from unittest.mock import patch

from system import compute, providers
from system.engine import Engine


def device(thermal="nominal", available=3 * compute.GIB, total=4 * compute.GIB):
    return dict(cpu_count=4, thermal=thermal, ram_total=total, ram_available=available,
                source="test", temp_c=None)


DENSE = dict(name="qwen2.5:0.5b", size=398_000_000, loaded=False)
SPARSE = dict(name=compute.GRANITE, size=834_000_000, loaded=False, family="granitemoe")
BIG = dict(name="big", size=37_000_000_000, loaded=True, family="qwen4exp")
INVENTORY = {"models": [BIG, SPARSE, DENSE], "cloud": ["openai"], "online": True}


class BudgetTests(unittest.TestCase):
    def setUp(self):
        self.gov = compute.Governor()
        hw = patch.object(compute, "hardware", return_value=device())
        self.hw = hw.start()
        self.addCleanup(hw.stop)

    def test_download_suggestions_and_actual_admission_use_full_weights(self):
        for total, available in ((4, 3), (16, 12), (64, 60)):
            hw = device(total=total * compute.GIB, available=available * compute.GIB)
            cards = compute.suggestions(hw, [DENSE, SPARSE])
            self.assertEqual(len(cards), 5)
            for card in cards:
                self.assertEqual(card["blocked"], compute.memory_check(card, hw)["blocked"])
                self.assertNotIn(card["name"].lower(), (DENSE["name"], compute.GRANITE))
            large = next(m for m in cards if m["name"].startswith("qwen3-next:"))
            self.assertTrue(large["moe"])
            self.assertGreater(large["estimated"], 50_000_000_000)
            self.assertEqual(bool(large["blocked"]), total < 64)
        self.assertTrue(all(m["blocked"] for m in compute.suggestions(device(available=None), [])))

    def test_full_weights_and_explicit_selection(self):
        plan = self.gov.snapshot(INVENTORY, "experts")
        self.assertEqual(plan["recommended"], SPARSE["name"])
        self.assertEqual(plan["options"]["num_thread"], 2)
        self.assertTrue(plan["fits"]["big"]["blocked"])
        self.assertEqual(self.gov.admit(plan, DENSE["name"], DENSE["name"]), DENSE["name"])
        with self.assertRaisesRegex(ValueError, "memory"):
            self.gov.admit(plan, "big", "big")
        self.hw.return_value = device(available=1080 * compute.MIB)
        plan = self.gov.snapshot(INVENTORY, "experts")
        self.assertEqual(plan["recommended"], DENSE["name"])
        self.assertEqual(plan["keep_alive"], "0s")

    def test_two_thread_models_retain_context_on_larger_machines(self):
        self.hw.return_value = dict(device(total=16 * compute.GIB), cpu_count=8)
        other = dict(name="other", size=1_500_000_000, loaded=False)
        for selected, expected in ((DENSE, 2), (SPARSE, 2), (other, 4)):
            plan = self.gov.snapshot({"models": [DENSE, SPARSE, other]}, "auto", selected["name"])
            self.assertEqual(plan["options"]["num_thread"], expected)
            self.assertEqual(plan["options"]["num_ctx"], 4096)
        plan = self.gov.snapshot({"models": [dict(SPARSE, loaded=True), DENSE]}, "eco")
        self.assertEqual(plan["recommended"], DENSE["name"])

    def test_available_accounts_for_loaded_weights(self):
        hw = device(available=610 * compute.MIB)
        self.assertTrue(compute.memory_check(DENSE, hw)["blocked"])
        self.assertFalse(compute.memory_check(dict(DENSE, resident=600_000_000), hw)["blocked"])
        self.assertTrue(compute.memory_check(BIG, device(available=None, total=None))["blocked"])

    def test_cooldown_does_not_flap(self):
        with patch("system.compute.time.monotonic", return_value=80) as now:
            self.hw.return_value = device("serious")
            self.assertTrue(self.gov.snapshot(INVENTORY, "auto")["paused"])
            self.hw.return_value = device("fair")
            now.return_value = 98
            self.assertTrue(self.gov.snapshot(INVENTORY, "auto")["paused"])
            now.return_value = 101
            plan = self.gov.snapshot(INVENTORY, "auto")
            self.assertFalse(plan["paused"])
            self.assertEqual(plan["options"]["num_thread"], 1)
            self.assertEqual(plan["options"]["num_predict"], 192)
            self.hw.return_value = dict(device("unknown", total=None), cpu_count=1)
            self.assertEqual(self.gov.snapshot(INVENTORY, "auto")["options"]["num_thread"], 1)

    def make_engine(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        engine = Engine(folder.name)
        engine.inventory = lambda: INVENTORY
        engine._start = lambda job: engine._run(job, engine.active[job])
        return engine

    @patch.object(providers, "chat", return_value="OK")
    def test_engine_checks_serve_host_and_never_uses_cloud_to_escape_limits(self, chat):
        eng = self.make_engine()
        eng.change("settings", dict(cloud="ask", stream=False, compute="experts"))
        self.assertEqual(eng.state()["compute"]["mode"], "experts")
        with self.assertRaises(ValueError):
            eng.change("settings", dict(cloud="off", stream=True, compute="wrong"))
        self.assertEqual(eng.store.prefs()["cloud"], "ask")
        ref = eng.submit(dict(prompt="Small question"))
        self.assertEqual(chat.call_args.args[0], SPARSE["name"])
        self.assertEqual(chat.call_args.kwargs["plan"]["options"]["num_ctx"], 2048)
        self.assertIn("compute", [e["action"] for e in eng.messages(ref["chat"])[0]["events"]])
        self.hw.return_value = device(available=100 * compute.MIB)
        with self.assertRaisesRegex(ValueError, "memory"):
            eng.submit(dict(prompt="Keep this local"))
        self.hw.return_value = device("critical")
        with self.assertRaisesRegex(ValueError, "Cooling"):
            eng.submit(dict(prompt="Local question"))
        fid = eng.store.upload("notes.txt", "local text")
        result = eng.submit(dict(prompt="text", model="search", files=[fid]))
        self.assertEqual(eng.messages(result["chat"])[0]["status"], "done")
        self.assertEqual(chat.call_count, 1)

    def test_simultaneous_local_calls_rejected_before_allocating_another_job(self):
        eng = self.make_engine()
        eng._start = lambda job: None
        eng.submit(dict(prompt="One"))
        with self.assertRaisesRegex(ValueError, "local model is running"):
            eng.submit(dict(prompt="Two"))
        self.assertEqual(len(eng.store.state()["jobs"]), 1)

    def test_critical_heat_during_stream(self):
        eng = self.make_engine()
        def stream(model, messages, enabled, emit, cancel, **kwargs):
            self.hw.return_value = device("critical")
            with patch("system.engine.time.monotonic", return_value=1e15):
                emit("partial")
            return "unreachable"

        with patch.object(providers, "chat", side_effect=stream):
            ref = eng.submit(dict(prompt="Run"))
        turn = eng.messages(ref["chat"])[0]
        self.assertEqual(turn["status"], "failed")
        self.assertIn("thermal pressure", turn["reason"])
        self.assertFalse(eng.store.history(ref["chat"]))
