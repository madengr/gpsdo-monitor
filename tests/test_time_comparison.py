from datetime import datetime, timezone
import unittest

from gpscon_pi.protocol import TIME_POLLS
from gpscon_pi.time_comparison import compare_time


class TimeComparisonTests(unittest.TestCase):
    def setUp(self):
        polls = {poll.key: poll for poll in TIME_POLLS}
        self.gps = {
            "connection": {"status": "connected", "demo": False, "baudrate": 9600},
            "latest": {
                "lock": True, "reference_valid": True, "timecode_window": (500.1, 500.7),
                **polls["timecode"].parse("T220070408190949300004E"),
                **polls["time_zone"].parse("+0,+0"),
                **polls["time_utc_mode"].parse("1"),
            },
            "poll_errors": {},
        }
        next_edge = datetime(2026, 11, 22, 19, 9, 49, tzinfo=timezone.utc).timestamp()
        self.internet = {
            "status": "ready", "monotonic_now": 501.7, "utc_now": next_edge + 0.020,
            "uncertainty_s": 0.008,
        }

    def test_rollover_changes_only_comparison_and_keeps_serial_uncertainty(self):
        result = compare_time(self.gps, self.internet)
        self.assertEqual(result["status"], "ready")
        self.assertEqual(result["rollover_weeks"], 1024)
        self.assertAlmostEqual(result["offset_s"], 10 / 9600, places=6)
        self.assertGreater(result["uncertainty_s"], 1.5)
        self.assertEqual(self.gps["latest"]["timecode_raw"], "T220070408190949300004E")

    def test_unrelated_calendar_error_is_not_normalized(self):
        self.gps["latest"]["timecode_edge"] += 86400
        result = compare_time(self.gps, self.internet)
        self.assertEqual(result["status"], "unavailable")
        self.assertIsNone(result["offset_s"])

    def test_invalid_receiver_or_stale_ntp_do_not_produce_an_offset(self):
        self.gps["latest"]["lock"] = False
        self.assertEqual(compare_time(self.gps, self.internet)["status"], "unavailable")
        self.gps["latest"]["lock"] = True
        self.internet["status"] = "error"
        self.assertIsNone(compare_time(self.gps, self.internet)["offset_s"])


if __name__ == "__main__":
    unittest.main()
