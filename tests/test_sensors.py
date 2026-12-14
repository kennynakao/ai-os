"""Exercise host probes without depending on the test machine's hardware."""

from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from system import sensors


class SensorTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.zone = "sys/class/thermal/thermal_zone0/"

    def write(self, name, value):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(str(value) + "\n", encoding="utf-8")

    def linux(self):
        with patch.object(sensors.sys, "platform", "test"):
            result = sensors._probe()
        with patch.object(sensors.os, "sched_getaffinity", return_value={0, 1, 2, 3}, create=True):
            sensors._linux(result, self.root / "proc", self.root / "sys")
        return result

    def test_no_sensor_or_unrelated_sensor_is_unknown(self):
        self.write(self.zone + "type", "gpu-thermal")
        self.write(self.zone + "temp", 80000)
        self.assertIsNone(self.linux()["temp_c"])
        self.write(self.zone + "type", "cpu-thermal")
        for value in ("", "-1", "error", "43", "440000"):
            self.write(self.zone + "temp", value)
            self.assertEqual(self.linux()["thermal"], "unknown")
        self.assertIsNone(self.linux()["ram_available"])

    def test_pi_and_hotter_soc_zone(self):
        self.write(self.zone + "type", "cpu-thermal")
        for value, expected in [(57000, "nominal"), (70000, "fair"), (76500, "serious"), (80000, "critical")]:
            self.write(self.zone + "temp", value)
            self.assertEqual(self.linux()["thermal"], expected)
        self.write("sys/class/thermal/thermal_zone1/type", "soc-thermal")
        self.write("sys/class/thermal/thermal_zone1/temp", 81400)
        self.assertEqual(self.linux()["temp_c"], 81.4)

    def test_only_lower_kernel_trips_reduce_early_backoff(self):
        self.write(self.zone + "type", "x86_pkg_temp")
        self.write(self.zone + "temp", 67000)
        self.write(self.zone + "trip_point_1_temp", 66000)
        self.write(self.zone + "trip_point_1_type", "active")
        self.assertEqual(self.linux()["thermal"], "nominal")
        self.write(self.zone + "trip_point_1_type", "passive")
        self.assertEqual(self.linux()["thermal"], "serious")
        self.write(self.zone + "trip_point_1_type", "critical")
        self.assertEqual(self.linux()["thermal"], "critical")

    def test_hierarchical_cgroup_limits_and_affinity(self):
        self.write("proc/meminfo", "MemTotal: 4000 kB\nMemAvailable: 2200 kB")
        self.assertEqual(self.linux()["ram_available"], 2200 * 1024)
        self.assertEqual(self.linux()["cpu_count"], 4)
        self.write("proc/self/cgroup", "0::/a/b")
        self.write("sys/fs/cgroup/a/b/memory.max", "max")
        self.write("sys/fs/cgroup/a/b/cpu.max", "150000 100000")
        self.write("sys/fs/cgroup/a/memory.max", 1800000)
        self.write("sys/fs/cgroup/a/memory.current", 1200000)
        result = self.linux()
        self.assertEqual(result["ram_total"], 1800000)
        self.assertEqual(result["ram_available"], 600000)
        self.assertEqual(result["cpu_count"], 1)
        self.write("sys/fs/cgroup/a/memory.current", 1900000)
        self.assertEqual(self.linux()["ram_available"], 0)

    @patch.object(sensors.sys, "platform", "darwin")
    @patch.object(sensors, "_process_info", side_effect=[(2, 8, 17179869184), None])
    def test_mac_memory_and_thermal_are_independent(self, _):
        vm = (
            "Mach Virtual Memory Statistics: (page size of 16384 bytes)\n"
            "Pages free: 11.\nPages inactive: 33.\nFile-backed pages: 20."
        )
        with patch.object(sensors, "_run", return_value=vm):
            result = sensors._probe()
        self.assertEqual(result["ram_available"], 31 * 16384)
        self.assertEqual(result["ram_total"], 17179869184)
        self.assertEqual(result["thermal"], "serious")
        self.assertIsNone(result["temp_c"])
        with patch.object(sensors, "_run", return_value=vm):
            result = sensors._probe()
        self.assertEqual(result["thermal"], "unknown")
        self.assertEqual(result["ram_available"], 31 * 16384)

    @patch.object(sensors, "_expires", 0.0)
    @patch.object(sensors, "_cached", None)
    @patch.object(sensors, "_probe", return_value={"cpu_count": 4})
    def test_simultaneous_queries_share_snapshot_until_expiry(self, probe):
        with patch.object(sensors.time, "monotonic", return_value=10):
            with ThreadPoolExecutor(4) as pool:
                results = list(pool.map(lambda _: sensors.sample(), range(8)))
            results[0]["cpu_count"] = 42
            self.assertEqual(sensors.sample()["cpu_count"], 4)
            self.assertEqual(probe.call_count, 1)
        with patch.object(sensors.time, "monotonic", return_value=13):
            json.dumps(sensors.sample())
            self.assertEqual(probe.call_count, 2)
