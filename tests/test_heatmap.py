import json
import unittest

from gpscon_pi.heatmap import summarize_heatmap


def satellite(prn, azimuth, elevation, strength):
    return {"prn": prn, "azimuth": azimuth, "elevation": elevation, "snr": strength}


class AntennaHeatmapTests(unittest.TestCase):
    def test_median_counts_all_observations_and_filter_keeps_available_prns(self):
        rows = [
            (0, json.dumps([satellite(3, 10, 45, 40), satellite(7, 12, 46, 60)])),
            (30, json.dumps([satellite(3, 19, 49, 80), satellite(7, 15, 47, 60)])),
            (60, json.dumps([satellite(3, 18, 45, 255)])),
            (90, json.dumps([satellite(3, 179, 15, 0)])),
        ]

        all_signals = summarize_heatmap(iter(rows))
        self.assertEqual(all_signals["sample_count"], 6)
        self.assertEqual(all_signals["cells"], [
            {"azimuth": 10, "elevation": 45, "median_ss": 60, "count": 5},
            {"azimuth": 170, "elevation": 15, "median_ss": 0, "count": 1},
        ])

        selected = summarize_heatmap(iter(rows), prn=3)
        self.assertEqual(selected["prns"], [3, 7])
        self.assertEqual(selected["sample_count"], 4)
        self.assertEqual(selected["cells"][0], {"azimuth": 10, "elevation": 45, "median_ss": 80, "count": 3})

        missing = summarize_heatmap(iter(rows), prn=4)
        self.assertEqual(missing["prns"], [3, 7])
        self.assertEqual(missing["sample_count"], 0)
        self.assertEqual(missing["cells"], [])

    def test_north_wrap_zenith_and_invalid_measurements(self):
        rows = [
            (0, json.dumps([
                satellite(1, 360, 90, 0),
                satellite(2, 0, 89, 255),
                satellite(3, 361, 85, 40),
                satellite(4, 120, 91, 40),
                satellite(5, 120, -1, 40),
                satellite(6, 120, 80, None),
                satellite(7, 120, 80, True),
                satellite(8, 120, 80, float("nan")),
                satellite(9, 120, 80, 256),
                satellite(99, None, 80, 30),
                {"prn": 10, "azimuth": 180, "elevation": 0, "signal_strength": 10},
            ])),
        ]

        self.assertEqual(summarize_heatmap(rows), {
            "azimuth_step": 10,
            "elevation_step": 5,
            "prns": [1, 2, 10],
            "sample_count": 3,
            "cells": [
                {"azimuth": 0, "elevation": 85, "median_ss": 127.5, "count": 2},
                {"azimuth": 180, "elevation": 0, "median_ss": 10, "count": 1},
            ],
        })
