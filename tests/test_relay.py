"""The guest must never probe arbitrary hosts or confuse guest and host memory."""

import json
import unittest
from unittest.mock import patch

from system import relay


TOKEN = "a1" * 16
FLAGS = f"console=tty0 aios.hostmodel=1 aios.sensors={TOKEN} loglevel=4"
MAC = dict(
    cpu_count=8,
    ram_total=4096,
    ram_available=1234,
    temp_c=None,
    thermal="nominal",
    source="macOS thermal state",
)


class RelayTest(unittest.TestCase):
    def mock(self, name, **kwargs):
        target = patch("system.relay." + name, **kwargs)
        self.addCleanup(target.stop)
        return target.start()

    def setUp(self):
        self.mock("_cached", new=None)
        self.mock("sys.platform", new="linux")
        self.cmdline = self.mock("Path.read_text", return_value=FLAGS)
        self.clock = self.mock("time.monotonic", return_value=10)
        self.http = self.mock("http.client.HTTPConnection")
        self.connection = self.http.return_value
        self.response = self.connection.getresponse.return_value
        self.response.status = 200
        self.response.read.return_value = json.dumps({**MAC, "extra": "ignore"}).encode()

    def test_native_or_disabled(self):
        with patch.object(relay.sys, "platform", "darwin"):
            self.assertIsNone(relay.host_sample())
        self.cmdline.assert_not_called()
        for flags in ["", "aios.hostmodel=0", f"aios.sensors={TOKEN}", "aios.hostmodel=11"]:
            self.cmdline.return_value = flags
            self.assertIsNone(relay.host_sample())
        self.cmdline.side_effect = FileNotFoundError
        self.assertIsNone(relay.host_sample())
        self.http.assert_not_called()

    def test_missing_or_invalid_token_never_probes(self):
        for flags in [
            "aios.hostmodel=1",
            FLAGS.replace(TOKEN, TOKEN + "x"),
            FLAGS + f" aios.sensors={TOKEN}",
        ]:
            self.cmdline.return_value = flags
            self.assertEqual(relay.host_sample(), relay._UNAVAILABLE)
        self.http.assert_not_called()

    def test_fixed_route_cache_and_refresh(self):
        expected = {**MAC, "source": "Mac relay · macOS thermal state"}
        result = relay.host_sample()
        self.assertEqual(result, expected)
        result["thermal"] = "serious"
        self.assertEqual(relay.host_sample(), expected)
        self.http.assert_called_once_with("10.0.2.2", 8790, timeout=0.75)
        self.connection.request.assert_called_once_with(
            "GET", "/host-sensors", headers={"Host": "127.0.0.1:8790", "X-AIOS-Relay": TOKEN}
        )
        self.connection.close.assert_called_once()
        self.clock.return_value += 4
        self.response.read.return_value = json.dumps({**MAC, "thermal": "critical"}).encode()
        self.assertEqual(relay.host_sample()["thermal"], "critical")

    def test_timeout_returns_conservative_values_and_retries_after_delay(self):
        self.connection.request.side_effect = TimeoutError
        self.assertEqual(
            relay.host_sample(),
            {
                "cpu_count": 2,
                "ram_total": None,
                "ram_available": None,
                "thermal": "unknown",
                "temp_c": None,
                "source": "Mac relay · unavailable",
            },
        )
        self.connection.request.side_effect = None
        self.assertEqual(relay.host_sample(), relay._UNAVAILABLE)
        self.connection.close.assert_called_once()
        self.clock.return_value += 4
        self.assertEqual(relay.host_sample()["cpu_count"], 8)

    def test_redirect_or_bad_data_falls_back(self):
        self.response.status = 302
        self.assertEqual(relay.host_sample(), relay._UNAVAILABLE)
        self.response.read.assert_not_called()
        self.response.status = 200
        for payload in [
            b"invalid",
            b"{}",
            b"x" * 2049,
            json.dumps({**MAC, "ram_total": True}),
            json.dumps({**MAC, "temp_c": float("nan")}),
        ]:
            self.clock.return_value += 4
            self.response.read.return_value = payload
            self.assertEqual(relay.host_sample(), relay._UNAVAILABLE)
