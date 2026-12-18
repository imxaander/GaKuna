import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import preflight


class PreflightTests(unittest.TestCase):
    def setUp(self):
        self.rows = [dict(id=name, connected=True, control_protocol=3, system_on=True,
                          reported_armed=False, reported_sign="STOP", temperature=29,
                          temperature_age_seconds=5, last_seen_age_seconds=1,
                          thermal_installed=name == "node_23") for name in preflight.EXPECTED]
        self.rows[-1]["route_thermal_age_seconds"] = 2
        self.data = {"hardware-control": {"enabled": False}, "system-power": {"enabled": True},
                     "nodes": self.rows}

    def test_installed_profile(self):
        self.assertEqual(preflight.check(self.data.get), [])

    def test_standby_check(self):
        self.rows[0]["reported_sign"] = "OFF"
        self.assertTrue(preflight.check(self.data.get))
        self.rows[0]["standby_capable"] = True
        self.assertEqual(preflight.check(self.data.get), [])
        self.rows[0]["reported_sign"] = "STOP"
        self.assertTrue(preflight.check(self.data.get))

    def test_faults(self):
        self.rows[-1]["route_thermal_age_seconds"] = 6
        self.rows[0]["temperature_age_seconds"] = None
        self.rows[1]["reported_armed"] = True
        self.rows.pop(2)
        issues = preflight.check(self.data.get)
        self.assertEqual(len(issues), 4)
        self.assertIn("thermal report", issues[-1])

    def test_hardware_lock(self):
        self.data["hardware-control"]["enabled"] = True
        self.assertTrue(preflight.check(self.data.get))
