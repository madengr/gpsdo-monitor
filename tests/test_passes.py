from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from gpscon_pi.passes import (
    GPSPassPredictor, _DAY, _REFRESH_SECONDS, _Site, _parse_tles, _pass_samples,
    _subpoint, _visible_intervals, _WGS84_A,
)


# NAVSTAR 53 verification orbit from Vallado et al.'s SGP4 test suite.
_TLE = (
    "NAVSTAR 53 (PRN 22)\n"
    "1 28129U 03058A   06175.57071136 -.00000104  00000-0  10000-3 0   459\n"
    "2 28129  54.7298 324.8098 0048506 266.2640  93.1663  2.00562768 18443\n"
)
_EPOCH = 1151156509.461504


class PassPredictionTests(unittest.TestCase):
    def test_parser_checks_pair_and_checksum_and_extracts_prn(self):
        orbit, = _parse_tles(_TLE)
        self.assertEqual((orbit.prn, orbit.satellite.satnum), (22, 28129))
        self.assertAlmostEqual(orbit.epoch, _EPOCH, places=4)
        self.assertEqual(len(_parse_tles(_TLE * 2)), 1)
        with self.assertRaisesRegex(ValueError, "checksum"):
            _parse_tles(_TLE.replace("18443", "18444"))
        with self.assertRaisesRegex(ValueError, "unmatched"):
            _parse_tles(_TLE.replace("2 28129", "2 28128"))

    def test_look_angles_and_subpoint_use_earth_fixed_geometry(self):
        site = _Site.from_geodetic(0, 0, 0)
        self.assertEqual(site.look((_WGS84_A + 20000, 0, 0)), (0, 90))
        self.assertEqual(site.look((_WGS84_A, 6000, 0)), (90, 0))
        self.assertEqual(_subpoint((0, 20000, 0)), (0, 90))

    def test_search_recovers_a_pass_that_is_between_coarse_samples(self):
        def elevation(at):
            return 10.25 - ((at - 145) / 15) ** 2

        samples = _pass_samples(elevation, 0, 360)
        (aos, los), = list(_visible_intervals(elevation, samples, 10))
        self.assertAlmostEqual(aos, 137.5, delta=0.5)
        self.assertAlmostEqual(los, 152.5, delta=0.5)

    @patch("gpscon_pi.passes._download_tles", return_value=_TLE)
    def test_sgp4_passes_include_ongoing_entry_and_future_geometric_track(self, download):
        predictor = GPSPassPredictor()
        values = predictor.predict(38.9, -94.7, 300, 10, now=_EPOCH, hours=24)
        self.assertEqual(values["status"], "ready")
        current, upcoming = values["passes"]
        self.assertTrue(current["ongoing"])
        self.assertFalse(upcoming["ongoing"])
        self.assertLess(current["aos_at"], _EPOCH)
        self.assertLess(_EPOCH, upcoming["aos_at"])
        self.assertLess(upcoming["aos_at"], _EPOCH + _DAY)
        for path in values["passes"]:
            self.assertLess(path["aos_at"], path["peak_at"])
            self.assertLess(path["peak_at"], path["los_at"])
            self.assertAlmostEqual(path["peak_elevation_deg"], 73.53, places=2)
            first, last = path["track"][0], path["track"][-1]
            self.assertAlmostEqual(first["elevation"], 10, delta=0.01)
            self.assertAlmostEqual(last["elevation"], 10, delta=0.01)
            self.assertEqual(first["azimuth"], path["aos_azimuth_deg"])
            self.assertEqual(last["azimuth"], path["los_azimuth_deg"])
            self.assertTrue(all(-90 <= point["latitude"] <= 90 for point in path["track"]))
            self.assertTrue(all(-180 <= point["longitude"] <= 180 for point in path["track"]))
        blocked = predictor.predict(38.9, -94.7, 300, 80, now=_EPOCH)
        self.assertEqual(blocked["passes"], [])
        download.assert_called_once()

    @patch("gpscon_pi.passes._download_tles", side_effect=[_TLE, OSError("offline"), OSError("offline")])
    def test_two_hour_throttle_persists_with_last_good_elements(self, download):
        with TemporaryDirectory() as root:
            path = Path(root) / "gps-elements.json"
            initial = GPSPassPredictor(path).predict(38.9, -94.7, now=_EPOCH)
            cached = GPSPassPredictor(path).predict(38.9, -94.7, now=_EPOCH + 5)
            self.assertEqual(cached["status"], "ready")
            self.assertEqual(cached["fetched_at"], initial["fetched_at"])
            download.assert_called_once()
            later = _EPOCH + _REFRESH_SECONDS
            failed = GPSPassPredictor(path).predict(38.9, -94.7, now=later)
            self.assertEqual(failed["status"], "cached")
            self.assertIn("offline", failed["reason"])
            self.assertTrue(failed["passes"])
            restarted = GPSPassPredictor(path).predict(38.9, -94.7, now=later + 10)
            self.assertEqual(restarted["status"], "cached")
            self.assertEqual(download.call_count, 2)

            stale = GPSPassPredictor(path).predict(38.9, -94.7, now=_EPOCH + 8 * _DAY)
            self.assertEqual(stale["status"], "unavailable")
            self.assertEqual(stale["passes"], [])
            self.assertEqual(download.call_count, 3)


if __name__ == "__main__":
    unittest.main()
