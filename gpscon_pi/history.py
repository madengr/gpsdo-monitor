"""Bounded telemetry storage shared by the touchscreen and browser clients."""

import json
import math
from pathlib import Path
import sqlite3
from threading import Lock
from time import time

from .heatmap import summarize_heatmap


NTP_METRICS = ("ntp_offset_ms", "ntp_delay_ms", "ntp_uncertainty_ms")


class History:
    def __init__(self, path, retention_days, metric_keys):
        self.retention_seconds = retention_days * 86400
        self.metric_keys = tuple(metric_keys)
        self._lock = Lock()
        self._last_sky = {}
        self._last_prune = 0
        if path != ":memory:":
            Path(path).expanduser().resolve().parent.mkdir(parents=True, exist_ok=True)
            path = str(Path(path).expanduser())
        self._db = sqlite3.connect(path, check_same_thread=False)
        self._db.executescript(
            """CREATE TABLE IF NOT EXISTS telemetry (
                demo INTEGER NOT NULL, metric TEXT NOT NULL, at REAL NOT NULL, value REAL NOT NULL,
                PRIMARY KEY (demo, metric, at)
            ) WITHOUT ROWID;
            CREATE INDEX IF NOT EXISTS telemetry_retention ON telemetry(at);
            CREATE TABLE IF NOT EXISTS sky (
                demo INTEGER NOT NULL, at REAL NOT NULL, satellites TEXT NOT NULL,
                PRIMARY KEY (demo, at)
            ) WITHOUT ROWID;
            CREATE INDEX IF NOT EXISTS sky_retention ON sky(at);
            CREATE TABLE IF NOT EXISTS recovery (
                seq INTEGER PRIMARY KEY, demo INTEGER NOT NULL, id TEXT NOT NULL, at REAL NOT NULL, event TEXT NOT NULL,
                UNIQUE (demo, id)
            );
            CREATE INDEX IF NOT EXISTS recovery_range ON recovery(demo, at);
            CREATE INDEX IF NOT EXISTS recovery_retention ON recovery(at);
            CREATE TABLE IF NOT EXISTS ntp (
                server TEXT NOT NULL, at REAL NOT NULL, address TEXT NOT NULL, stratum INTEGER NOT NULL,
                ntp_offset_ms REAL NOT NULL, ntp_delay_ms REAL NOT NULL, ntp_uncertainty_ms REAL NOT NULL,
                PRIMARY KEY (server, at)
            ) WITHOUT ROWID;
            CREATE INDEX IF NOT EXISTS ntp_retention ON ntp(at);"""
        )

    def record(self, demo, at, fields):
        rows = []
        for key in self.metric_keys:
            value = fields.get(key)
            if type(value) in (int, float) and math.isfinite(value):
                rows.append((demo, key, at, value))
        with self._lock, self._db:
            if rows:
                self._db.executemany("INSERT OR REPLACE INTO telemetry VALUES (?, ?, ?, ?)", rows)
            satellites = fields.get("satellites")
            if satellites is not None and at - self._last_sky.get(demo, 0) >= 30:
                self._db.execute("INSERT OR REPLACE INTO sky VALUES (?, ?, ?)", (demo, at, json.dumps(satellites)))
                self._last_sky[demo] = at
            self._prune()

    def _prune(self):
        now = time()
        if now - self._last_prune < 3600:
            return
        cutoff = now - self.retention_seconds
        self._db.execute("DELETE FROM telemetry WHERE at < ?", (cutoff,))
        self._db.execute("DELETE FROM sky WHERE at < ?", (cutoff,))
        self._db.execute("DELETE FROM recovery WHERE at < ?", (cutoff,))
        self._db.execute("DELETE FROM ntp WHERE at < ?", (cutoff,))
        self._last_prune = now

    def record_recovery(self, demo, events):
        with self._lock, self._db:
            self._save_recovery(demo, events)
            self._prune()

    def _save_recovery(self, demo, events):
        self._db.executemany(
            "INSERT INTO recovery (demo, id, at, event) VALUES (?, ?, ?, ?)"
            " ON CONFLICT(demo, id) DO UPDATE SET at = excluded.at, event = excluded.event",
            ((demo, event["id"], event["at"], json.dumps(event, allow_nan=False)) for event in events),
        )

    def close_open_recovery(self, demo):
        with self._lock, self._db:
            sampled_at = self._db.execute(
                "SELECT max(at) FROM telemetry WHERE demo = ? AND metric = 'tracked_count'",
                (demo,),
            ).fetchone()[0]
            for reference in (False, True):
                last = self._previous_recovery(demo, math.inf, reference)
                if last is None or last["kind"] not in {"holdover", "recovery", "locked", "reference_lost"}:
                    continue
                episode = last["episode_id"]
                kind = "reference_interrupted" if reference else "interrupted"
                durations = {
                    key: last["details"].get(key) for key in (
                        "start_observed", "recovery_start_observed", "holdover_seconds", "recovery_seconds",
                        "elapsed_to_lock_seconds",
                    )
                }
                self._save_recovery(demo, [{
                    "id": f"{episode}:{kind}", "episode_id": episode, "kind": kind,
                    "at": max(last["at"], sampled_at or 0), "reason": "Monitoring ended after this sample.",
                    "duration_seconds": None, "details": durations,
                }])

    def _previous_recovery(self, demo, start, reference):
        row = self._db.execute(
            "SELECT event FROM recovery WHERE demo = ? AND at < ? AND (id GLOB '*:reference_*') = ?"
            " ORDER BY at DESC, seq DESC LIMIT 1",
            (demo, start, reference),
        ).fetchone()
        return json.loads(row[0]) if row else None

    def recovery(self, demo, start, end):
        with self._lock:
            rows = self._db.execute(
                "SELECT event FROM recovery WHERE demo = ? AND at BETWEEN ? AND ? ORDER BY at, seq",
                (demo, start, end),
            ).fetchall()
            previous = self._previous_recovery(demo, start, False)
            previous_reference = self._previous_recovery(demo, start, True)
        return {"events": [json.loads(row[0]) for row in rows], "previous": previous, "previous_reference": previous_reference}

    def record_ntp(self, server, sample):
        with self._lock, self._db:
            self._db.execute(
                "INSERT OR REPLACE INTO ntp VALUES (?, ?, ?, ?, ?, ?, ?)",
                (server, sample.received_ns / 1e9, sample.address, sample.stratum,
                 sample.offset_s * 1000, sample.delay_s * 1000, sample.uncertainty_s * 1000),
            )
            self._prune()

    def ntp(self, server, hours):
        start, end = self._range(hours)
        bin_width = (end - start) / 360
        series = {}
        stats = {}
        with self._lock:
            for metric in NTP_METRICS:
                rows = self._db.execute(
                    f"SELECT at, {metric} FROM ntp WHERE server = ? AND at BETWEEN ? AND ? ORDER BY at",
                    (server, start, end),
                )
                series[metric], stats[metric] = _summarize(rows, start, bin_width)
            peers = self._db.execute(
                "SELECT address, stratum, count(*) FROM ntp WHERE server = ? AND at BETWEEN ? AND ?"
                " GROUP BY address, stratum ORDER BY count(*) DESC, address, stratum",
                (server, start, end),
            ).fetchall()
        return {"start": start, "end": end, "server": server, "series": series, "stats": stats,
                "peers": [{"address": address, "stratum": stratum, "count": count} for address, stratum, count in peers]}

    def raw_ntp_rows(self, server, hours):
        start, end = self._range(hours)
        after = math.nextafter(start, -math.inf)
        while True:
            with self._lock:
                rows = self._db.execute(
                    "SELECT at, ntp_offset_ms, ntp_delay_ms, ntp_uncertainty_ms FROM ntp"
                    " WHERE server = ? AND at > ? AND at <= ? ORDER BY at LIMIT 2048",
                    (server, after, end),
                ).fetchall()
            if not rows:
                return
            after = rows[-1][0]
            for at, *values in rows:
                for metric, value in zip(NTP_METRICS, values):
                    yield at, metric, value

    def seed_demo(self, source):
        now = time()
        with self._lock, self._db:
            newest = self._db.execute("SELECT max(at) FROM sky WHERE demo = 1").fetchone()[0]
            start = max(newest or 0, now - min(12 * 3600, self.retention_seconds))
            for at in range(int(start) + 60, int(now), 60):
                fields = source(at)
                self._db.executemany(
                    "INSERT OR IGNORE INTO telemetry VALUES (1, ?, ?, ?)",
                    ((key, at, fields[key]) for key in self.metric_keys if key in fields),
                )
                self._db.execute("INSERT OR IGNORE INTO sky VALUES (1, ?, ?)", (at, json.dumps(fields["satellites"])))

    def _range(self, hours):
        end = time()
        return end - min(hours * 3600, self.retention_seconds), end

    def series(self, demo, metrics, hours, phase_alpha=None):
        start, end = self._range(hours)
        bin_width = (end - start) / 360
        series = {}
        stats = {}
        with self._lock:
            for key in metrics:
                rows = self._series_rows(demo, key, start, end)
                series[key], stats[key] = _summarize(rows, start, bin_width)
            if phase_alpha is not None and "phase_ns" in metrics:
                phase = self._series_rows(demo, "phase_ns", start, end)
                filtered = _filtered_phase(phase, phase_alpha)
                series["phase_filtered"], stats["phase_filtered"] = _summarize(filtered, start, bin_width)
        return series, stats, start, end

    def _series_rows(self, demo, metric, start, end):
        return self._db.execute(
            "SELECT at, value FROM telemetry WHERE demo = ? AND metric = ? AND at BETWEEN ? AND ? ORDER BY at",
            (demo, metric, start, end),
        )

    def sky(self, demo, hours):
        start, end = self._range(hours)
        bin_width = (end - start) / 719
        with self._lock:
            samples = {}
            for at, satellites in self._sky_rows(demo, start, end):
                samples[int((at - start) / bin_width)] = (at, satellites)
        return [[at, json.loads(satellites)] for at, satellites in samples.values()]

    def signal(self, demo, hours, prn):
        start, end = self._range(hours)
        bin_width = (end - start) / 360
        prns = set()
        points = []
        stats = {}
        with self._lock:
            if prn is None:
                for _, strengths in _reported_strengths(self._sky_rows(demo, start, end)):
                    prns.update(strengths)
                prn = min(prns, default=None)
            if prn is not None:
                rows = self._sky_rows(demo, start, end)
                points, stats[str(prn)] = _summarize(_signal_points(rows, prn, prns), start, bin_width)
        return {
            "prn": prn, "prns": sorted(prns), "points": points,
            "stats": stats, "start": start, "end": end,
        }

    def _sky_rows(self, demo, start, end):
        return self._db.execute(
            "SELECT at, satellites FROM sky WHERE demo = ? AND at BETWEEN ? AND ? ORDER BY at",
            (demo, start, end),
        )

    def _batched_sky_rows(self, demo, start, end):
        at = math.nextafter(start, -math.inf)
        while True:
            with self._lock:
                batch = self._db.execute(
                    "SELECT at, satellites FROM sky WHERE demo = ? AND at > ? AND at <= ? ORDER BY at LIMIT 2048",
                    (demo, at, end),
                ).fetchall()
            if not batch:
                break
            at = batch[-1][0]
            yield from batch

    def heatmap(self, demo, hours, prn):
        start, end = self._range(hours)
        result = summarize_heatmap(self._batched_sky_rows(demo, start, end), prn)
        return {**result, "start": start, "end": end, "prn": prn}

    def raw_signal_rows(self, demo, hours, prn):
        start, end = self._range(hours)
        for sampled_at, strength in _signal_points(self._batched_sky_rows(demo, start, end), prn):
            yield sampled_at, f"prn_{prn}_ss", strength

    def raw_rows(self, demo, metrics, hours):
        start, end = self._range(hours)
        for key in metrics:
            at = start
            while True:
                with self._lock:
                    batch = self._db.execute(
                        "SELECT at, value FROM telemetry WHERE demo = ? AND metric = ? AND at > ? AND at <= ? ORDER BY at LIMIT 2048",
                        (demo, key, at, end),
                    ).fetchall()
                if not batch:
                    break
                for at, value in batch:
                    yield at, key, value

    def close(self):
        with self._lock:
            self._db.close()


def _reported_strengths(rows):
    for at, satellites in rows:
        strengths = {}
        for satellite in json.loads(satellites):
            sat_prn = satellite.get("prn")
            strength = satellite.get("snr")
            if type(sat_prn) is int and 1 <= sat_prn <= 99 and type(strength) in (int, float) and math.isfinite(strength):
                strengths[sat_prn] = strength
        yield at, strengths


def _signal_points(rows, prn, available=None):
    for at, strengths in _reported_strengths(rows):
        if available is not None:
            available.update(strengths)
        if prn in strengths:
            yield at, strengths[prn]


def _summarize(rows, start, bin_width):
    """Calculate statistics across all rows and retain graph extrema for each interval."""
    samples = []
    prior_bin = None
    low = high = None
    first = last = None
    minimum = maximum = None
    count = 0
    mean_time = mean_value = 0.0
    time_variance = value_variance = covariance = 0.0
    for at, value in rows:
        offset = at - start
        bin_number = int(offset / bin_width)
        point = (at, value)
        if first is None:
            first = point
            minimum = maximum = value
        last = point
        minimum = min(minimum, value)
        maximum = max(maximum, value)
        count += 1
        time_delta = offset - mean_time
        value_delta = value - mean_value
        mean_time += time_delta / count
        mean_value += value_delta / count
        time_variance += time_delta * (offset - mean_time)
        value_variance += value_delta * (value - mean_value)
        covariance += time_delta * (value - mean_value)
        if bin_number != prior_bin:
            if low is not None:
                samples.extend(sorted({low, high}))
            prior_bin = bin_number
            low = high = point
        else:
            if value < low[1]:
                low = point
            if value >= high[1]:
                high = point
    if low is not None:
        samples.extend(sorted({low, high}))
    if not samples:
        return samples, {"count": 0}
    if first != samples[0]:
        samples.insert(0, first)
    if last != samples[-1]:
        samples.append(last)
    return samples, {
        "count": count,
        "min": minimum,
        "max": maximum,
        "mean": mean_value,
        "stddev": math.sqrt(max(0, value_variance / (count - 1))) if count > 1 else None,
        "last": last[1],
        "trend_per_hour": 3600 * covariance / time_variance if time_variance else None,
    }


def _filtered_phase(rows, alpha):
    filtered = None
    for at, phase in rows:
        filtered = phase if filtered is None else filtered + alpha * (phase - filtered)
        yield at, filtered
