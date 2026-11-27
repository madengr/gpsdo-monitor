from datetime import datetime, timedelta, timezone
import unittest

from gpscon_pi.protocol import TIME_POLLS
from gpscon_pi.time_comparison import compare_time
from gpscon_pi.time_scales import LEAP_TABLE_EXPIRY, build_time_scales


_PARSERS = {poll.key: poll.parse for poll in TIME_POLLS}


class TimeScalesTests(unittest.TestCase):
    def setUp(self):
        self.edge = datetime(2026, 11, 22, 19, 9, 49, tzinfo=timezone.utc)
        self.state = {
            "connection": {"status": "connected", "demo": False, "baudrate": 9600},
            "latest": {
                "lock": True, "reference_valid": True, "timecode_window": (500.1, 500.7),
                **_PARSERS["timecode"]("T220070408190949300004E"),
                **_PARSERS["time_zone"]("+0,+0"),
                **_PARSERS["time_utc_mode"]("1"),
            },
            "poll_errors": {},
            "network_time": {
                "status": "ready", "monotonic_now": 501.7, "utc_now": self.edge.timestamp() + 0.020,
                "uncertainty_s": 0.008,
            },
        }
        self.state["time_comparison"] = compare_time(self.state, self.state["network_time"])

    def test_receiver_rollover_is_applied_before_conversion(self):
        values = build_time_scales(self.state)
        self.assertEqual(values["status"], "ready")
        self.assertEqual(values["source"], "receiver")
        self.assertEqual(values["rollover_weeks"], 1024)
        self.assertEqual(values["utc"], "2026-11-22 19:09:49")
        self.assertEqual(values["tai"], "2026-11-22 19:10:26")
        self.assertEqual(values["gps"], "2026-11-22 19:10:07")
        self.assertEqual((values["gps_week"], values["gps_week_10bit"], values["gps_tow_s"]), (2446, 398, 69007))
        self.assertAlmostEqual(values["mjd_utc"], 61366 + 68989 / 86400)

    def test_raw_diagnostics_keep_the_reported_frame_and_calendar(self):
        values = build_time_scales(self.state)["timecode"]
        self.assertEqual(values["raw"], "T220070408190949300004E")
        self.assertEqual(values["reported"], "2007-04-08 19:09:49")
        self.assertEqual(values["time_fom"], 3)
        self.assertEqual(values["frequency_fom"], 0)
        self.assertEqual(values["leap_pending"], 0)
        self.assertFalse(values["service_requested"])
        self.assertTrue(values["valid"])

    def test_flagged_invalid_frame_is_visible_but_never_used_for_conversion(self):
        payload = "T22007040819094973+11"
        self.state["latest"].update(_PARSERS["timecode"](f"{payload}{sum(payload.encode('ascii')) & 0xFF:02X}"))
        values = build_time_scales(self.state)
        self.assertEqual(values["source"], "internet")
        self.assertEqual(values["timecode"]["status"], "invalid")
        self.assertEqual(values["timecode"]["frequency_fom"], 3)
        self.assertEqual(values["timecode"]["leap_pending"], 1)
        self.assertTrue(values["timecode"]["service_requested"])

    def test_unverified_calendar_uses_internet_only_while_sample_is_ready(self):
        self.state["time_comparison"]["offset_s"] = 60
        self.assertEqual(build_time_scales(self.state)["source"], "internet")
        self.state["time_comparison"]["status"] = "unavailable"
        self.state["network_time"]["status"] = "error"
        values = build_time_scales(self.state)
        self.assertEqual(values["status"], "waiting")
        self.assertNotIn("gps_week", values)

    def test_historical_offsets_and_modified_julian_leap_day(self):
        before = self.from_internet(datetime(2016, 12, 31, 23, 59, 59, tzinfo=timezone.utc))
        after = self.from_internet(datetime(2017, 1, 1, tzinfo=timezone.utc))
        self.assertEqual((before["gps_utc_s"], before["tai_utc_s"]), (17, 36))
        self.assertEqual((after["gps_utc_s"], after["tai_utc_s"]), (18, 37))
        self.assertAlmostEqual(before["mjd_utc"], 57753 + 86399 / 86401)
        self.assertEqual(after["mjd_utc"], 57754.0)

    def test_ntp_prediction_across_a_leap_waits_for_a_fresh_sample(self):
        midnight = datetime(2017, 1, 1, tzinfo=timezone.utc).timestamp()
        network = {"status": "ready", "utc_now": midnight + 1, "utc_at_sample": midnight - 8}
        self.assertEqual(build_time_scales({"network_time": network})["status"], "waiting")
        network["utc_at_sample"] = midnight
        self.assertEqual(build_time_scales({"network_time": network})["tai_utc_s"], 37)

    def test_gps_week_boundary_uses_gps_seconds_instead_of_utc_midnight(self):
        rollover = datetime(2019, 4, 6, 23, 59, 42, tzinfo=timezone.utc)
        before = self.from_internet(rollover - timedelta(seconds=1))
        at = self.from_internet(rollover)
        self.assertEqual((before["gps_week"], before["gps_week_10bit"], before["gps_tow_s"]), (2047, 1023, 604799))
        self.assertEqual((at["gps_week"], at["gps_week_10bit"], at["gps_tow_s"]), (2048, 0, 0))

    def test_expiration_withholds_conversions(self):
        values = self.from_internet(datetime.combine(LEAP_TABLE_EXPIRY, datetime.min.time(), timezone.utc))
        self.assertEqual(values["status"], "expired")
        self.assertEqual(values["source"], "internet")
        self.assertNotIn("tai", values)
        self.assertNotIn("gps_utc_s", values)

    @staticmethod
    def from_internet(utc):
        return build_time_scales({"network_time": {"status": "ready", "utc_now": utc.timestamp()}})


if __name__ == "__main__":
    unittest.main()
