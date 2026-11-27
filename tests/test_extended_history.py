from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from time import time
import unittest

from gpscon_pi.history import History
from gpscon_pi.network_time import NTPSample


class ExtendedHistoryTests(unittest.TestCase):
    def test_recovery_upserts_in_order_and_closes_at_last_observation(self):
        history = History(":memory:", 30, ("tracked_count",))
        self.addCleanup(history.close)
        now = time()

        def event(kind, at, reason=None):
            return {"id": f"episode:{kind}", "episode_id": "episode", "at": at, "kind": kind,
                    "reason": reason, "details": {"start_observed": True}}

        history.record_recovery(False, [event("holdover", now - 50), event("recovery", now - 50)])
        history.record_recovery(False, [event("holdover", now - 50, "not tracking GPS")])
        outage = {**event("reference_lost", now - 20), "id": "outage:reference_lost", "episode_id": "outage"}
        history.record_recovery(False, [outage])
        history.record_recovery(True, [event("holdover", now - 30)])
        history.record(False, now - 10, {"tracked_count": 4})
        history.close_open_recovery(False)
        history.close_open_recovery(False)
        result = history.recovery(False, now - 60, now)
        self.assertEqual([item["kind"] for item in result["events"]],
                         ["holdover", "recovery", "reference_lost", "interrupted", "reference_interrupted"])
        self.assertEqual(result["events"][0]["reason"], "not tracking GPS")
        self.assertEqual(result["events"][-1]["at"], now - 10)
        interval = history.recovery(False, now - 15, now)
        self.assertEqual(interval["previous"]["kind"], "recovery")
        self.assertEqual(interval["previous_reference"]["kind"], "reference_lost")
        self.assertEqual(len(history.recovery(True, now - 60, now)["events"]), 1)

    def test_reopens_legacy_sky_and_stores_ntp_samples_by_host(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "history.sqlite3"
            now = time()
            db = sqlite3.connect(path)
            with db:
                db.execute("CREATE TABLE sky (demo INTEGER, at REAL, satellites TEXT, PRIMARY KEY(demo, at))")
                db.executemany("INSERT INTO sky VALUES (?, ?, ?)", [
                    (0, now - 180, '[{"prn":1,"azimuth":12,"elevation":3,"snr":20}]'),
                    (0, now - 90, '[{"prn":1,"azimuth":13,"elevation":4,"snr":80}]'),
                    (1, now - 90, '[{"prn":2,"azimuth":12,"elevation":3,"snr":30}]'),
                ])
            db.close()
            history = History(path, 30, ())
            try:
                cell, = history.heatmap(False, 24, 1)["cells"]
                self.assertEqual((cell["median_ss"], cell["count"]), (50, 2))
                self.assertEqual(history.heatmap(True, 24, 1)["sample_count"], 0)
                sample = NTPSample("192.0.2.1", int((now - 32) * 1e9), 0, -.002, .011, 1, .006, "NIST", 0)
                history.record_ntp("time.nist.gov", sample)
                history.record_ntp("time.nist.gov", sample)
                self.assertEqual(history.ntp("other.example", 1)["stats"]["ntp_offset_ms"]["count"], 0)
            finally:
                history.close()
            history = History(path, 30, ())
            try:
                ntp = history.ntp("time.nist.gov", 1)
                self.assertEqual(ntp["stats"]["ntp_offset_ms"]["last"], -2)
                self.assertEqual(ntp["stats"]["ntp_offset_ms"]["count"], 1)
                self.assertEqual(ntp["peers"], [{"address": "192.0.2.1", "stratum": 1, "count": 1}])
                self.assertEqual([value for _, _, value in history.raw_ntp_rows("time.nist.gov", 1)], [-2, 11, 6])
            finally:
                history.close()
