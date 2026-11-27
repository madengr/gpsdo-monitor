"""Aggregate stored satellite signal readings by direction in the sky."""

from collections import Counter, defaultdict
import json


AZIMUTH_STEP = 10
ELEVATION_STEP = 5


def summarize_heatmap(rows, prn=None):
    """Return the median raw SS and sample count for each observed polar cell."""
    bins = defaultdict(Counter)
    available_prns = set()
    for _, encoded_satellites in rows:
        for satellite in json.loads(encoded_satellites):
            sat_prn = satellite.get("prn")
            azimuth = satellite.get("azimuth")
            elevation = satellite.get("elevation")
            strength = satellite.get("snr")
            if strength is None:
                strength = satellite.get("signal_strength")
            if not (
                type(sat_prn) is int and 1 <= sat_prn <= 99
                and _in_range(azimuth, 360)
                and _in_range(elevation, 90)
                and _in_range(strength, 255)
            ):
                continue
            available_prns.add(sat_prn)
            if prn is not None and sat_prn != prn:
                continue
            azimuth_bin = int(azimuth % 360 // AZIMUTH_STEP) * AZIMUTH_STEP
            elevation_bin = min(int(elevation // ELEVATION_STEP) * ELEVATION_STEP, 90 - ELEVATION_STEP)
            bins[azimuth_bin, elevation_bin][strength] += 1

    cells = []
    sample_count = 0
    for (azimuth, elevation), frequencies in sorted(bins.items()):
        count = sum(frequencies.values())
        cells.append({
            "azimuth": azimuth,
            "elevation": elevation,
            "median_ss": _median(frequencies, count),
            "count": count,
        })
        sample_count += count
    return {
        "azimuth_step": AZIMUTH_STEP,
        "elevation_step": ELEVATION_STEP,
        "prns": sorted(available_prns),
        "sample_count": sample_count,
        "cells": cells,
    }


def _in_range(value, maximum):
    return type(value) in (int, float) and 0 <= value <= maximum


def _median(frequencies, count):
    lower_rank = (count - 1) // 2
    upper_rank = count // 2
    seen = 0
    lower = None
    for strength, frequency in sorted(frequencies.items()):
        seen += frequency
        if lower is None and seen > lower_rank:
            lower = strength
        if seen > upper_rank:
            return (lower + strength) / 2
