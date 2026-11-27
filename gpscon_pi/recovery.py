"""Observe GPS reference outages and oscillator recovery from receiver status polls."""

from dataclasses import dataclass
from datetime import datetime, timezone
import re
from uuid import uuid4


LOG_QUERY = ":DIAG:LOG:READ?"
_LOG_ENTRY = re.compile(r"Log\s+(\d+):\s*(\d{8}\.\d\d:\d\d:\d\d):\s*(.+)", re.I)
_HOLDOVER = re.compile(r"Holdover started(?:,\s*(.+))?", re.I)
_SNAPSHOT_KEYS = (
    "status_raw", "mode", "discipline", "phase_ns", "efc_percent", "efc_sampled_at",
    "tracked_count", "predicted_uncertainty_us", "reference_valid", "outputs_valid", "ffom", "tfom",
)
_STAGES = {"Holdover": "holdover", "Recovery": "recovery", "Locked": "locked"}
_DEMO_RECOVERY = 360
_DEMO_LOCK = 512
_DEMO_STABLE = 600


@dataclass(frozen=True)
class Observation:
    at: float
    tick: float
    receiver_at: float | None


@dataclass(frozen=True)
class ReferenceOutage:
    id: str
    start: Observation


@dataclass
class Episode:
    id: str
    start: Observation | None
    recovery: Observation | None = None
    lock: Observation | None = None
    holdover_seconds: float | None = None
    recovery_seconds: float | None = None


def _elapsed(previous, current):
    return None if previous is None else max(0.0, current.tick - previous.tick)


def _receiver_timestamp(value):
    if not value:
        return None
    try:
        return datetime.fromisoformat(value).timestamp()
    except ValueError:
        return None


def _snapshot(fields):
    return {key: fields[key] for key in _SNAPSHOT_KEYS if key in fields}


def _timeline_event(episode_id, kind, at, reason, duration, details):
    return {
        "id": f"{episode_id}:{kind}", "episode_id": episode_id, "kind": kind,
        "at": at, "reason": reason, "duration_seconds": duration, "details": details,
    }


class ReferenceTimeline:
    """Record changes in GPS 1 PPS validity independently from oscillator mode."""

    def __init__(self):
        self._previous = None
        self._valid = None
        self._outage = None

    def observe(self, observation, fields, max_gap):
        valid = fields.get("reference_valid")
        if type(valid) is not bool:
            return self.interrupt(observation.at, "GPS 1 PPS validity was unavailable.", fields)

        events = []
        interval = _elapsed(self._previous, observation)
        if interval is not None and interval > max_gap:
            events.extend(self.interrupt(self._previous.at, "GPS 1 PPS observations were interrupted after this sample."))
            interval = None
        if self._valid is True and valid is False:
            self._outage = ReferenceOutage(uuid4().hex, observation)
            events.append(self._event("reference_lost", observation.at, fields, interval=interval))
        elif valid and self._outage is not None:
            duration = _elapsed(self._outage.start, observation)
            events.append(self._event("reference_restored", observation.at, fields, duration, interval=interval))
            self._outage = None

        self._previous = observation
        self._valid = valid
        return events

    def interrupt(self, at, reason, fields=None):
        events = []
        if self._outage is not None:
            events.append(self._event("reference_interrupted", at, fields or {}, reason=reason))
        self._outage = self._previous = self._valid = None
        return events

    def _event(self, kind, at, fields, duration=None, *, reason=None, interval=None):
        episode_id = self._outage.id
        details = _snapshot(fields)
        details.update(start_observed=True, observation_interval_seconds=interval, outage_seconds=duration)
        return _timeline_event(episode_id, kind, at, reason, duration, details)


class RecoveryTimeline:
    """Track one observed episode, discarding elapsed estimates across observation gaps."""

    def __init__(self):
        self._previous = None
        self._stage = None
        self._episode = None
        self._reference = ReferenceTimeline()

    def observe(self, at, tick, fields, max_gap):
        """Return new events and a timestamp window for a holdover log lookup."""
        observation = Observation(at, tick, _receiver_timestamp(fields.get("receiver_time")))
        events = self._reference.observe(observation, fields, max_gap)
        stage = _STAGES.get(fields.get("mode"))
        if stage is None:
            mode = fields.get("mode")
            reason = f"Receiver reported {mode}." if mode else "Receiver mode was unavailable."
            events.extend(self._interrupt_holdover(at, reason, fields))
            return events, None

        if self._previous is not None and _elapsed(self._previous, observation) > max_gap:
            events.extend(self._interrupt_holdover(self._previous.at, "Receiver status polling was interrupted after this sample."))
        previous = self._previous
        previous_stage = self._stage
        self._previous = observation
        self._stage = stage
        interval = _elapsed(previous, observation)
        log_window = None

        if stage == "holdover" and previous_stage != "holdover":
            if self._episode is not None:
                events.append(self._event("interrupted", at, fields, reason="Receiver returned to holdover.",
                                          interval=interval))
            start = observation if previous is not None else None
            self._episode = Episode(uuid4().hex, start)
            events.append(self._event("holdover", at, fields, interval=interval))
            if start is not None:
                log_window = previous, observation

        if stage == "recovery" and previous_stage != "recovery":
            if self._episode is not None and previous_stage == "locked":
                events.append(self._event("interrupted", at, fields, reason="Receiver left GPS lock.", interval=interval))
                self._episode = None
            if self._episode is None:
                self._episode = Episode(uuid4().hex, None)
            if previous_stage == "holdover":
                self._episode.recovery = observation
                self._episode.holdover_seconds = _elapsed(self._episode.start, observation)
            events.append(self._event("recovery", at, fields, self._episode.holdover_seconds, interval=interval))

        if stage == "locked" and self._episode is not None:
            first_lock = self._episode.lock is None
            if first_lock:
                self._episode.lock = observation
                self._episode.recovery_seconds = _elapsed(self._episode.recovery, observation)
                events.append(self._event("locked", at, fields, self._episode.recovery_seconds, interval=interval))
            if fields.get("ffom") == 0:
                elapsed = _elapsed(self._episode.lock, observation)
                event = self._event("stabilized", at, fields, elapsed, interval=interval)
                event["details"].update(
                    elapsed_to_stable_seconds=_elapsed(self._episode.start, observation),
                    stable_at_lock_observation=first_lock,
                )
                events.append(event)
                self._episode = None

        return events, log_window

    def interrupt(self, at, reason, fields=None):
        return self._reference.interrupt(at, reason, fields) + self._interrupt_holdover(at, reason, fields)

    def _interrupt_holdover(self, at, reason, fields=None):
        events = []
        if self._episode is not None:
            events.append(self._event("interrupted", at, fields or {}, reason=reason))
        self._episode = self._previous = self._stage = None
        return events

    def _event(self, kind, at, fields, duration=None, *, reason=None, interval=None):
        episode = self._episode
        details = _snapshot(fields)
        details.update(
            start_observed=episode.start is not None,
            recovery_start_observed=episode.recovery is not None,
            observation_interval_seconds=interval,
            holdover_seconds=episode.holdover_seconds,
            recovery_seconds=episode.recovery_seconds,
            elapsed_to_lock_seconds=_elapsed(episode.start, episode.lock) if episode.lock else None,
            elapsed_to_stable_seconds=None,
            lock_to_stable_seconds=duration if kind == "stabilized" else None,
        )
        return _timeline_event(episode.id, kind, at, reason, duration, details)


def _log_bounds(previous, current):
    elapsed = current.tick - previous.tick
    bounds = []
    for start, end in ((previous.receiver_at, current.receiver_at), (previous.at, current.at)):
        # Log timestamps are whole seconds. Reject a clock that jumped during the interval.
        if start is not None and end is not None and 0 <= end - start and abs(end - start - elapsed) <= 2:
            bounds.append((start - 1, end + 1))
    return bounds


def annotate_holdover(event, window, read):
    """Attach a nearby HP log line, allowing older entries when other events were logged first."""
    bounds = _log_bounds(*window)
    if not bounds:
        return
    command = LOG_QUERY
    for _ in range(3):
        raw = read(command).strip()
        match = _LOG_ENTRY.fullmatch(raw.strip('"'))
        if match is None:
            return
        number, timestamp, message = match.groups()
        number = int(number)
        try:
            log_at = datetime.strptime(timestamp, "%Y%m%d.%H:%M:%S").replace(tzinfo=timezone.utc).timestamp()
        except ValueError:
            return
        holdover = _HOLDOVER.fullmatch(message.strip())
        if holdover and any(start <= log_at <= end for start, end in bounds):
            event["reason"] = holdover[1]
            event["details"]["diagnostic_log"] = raw
            return
        if number <= 1 or log_at < min(start for start, _ in bounds):
            return
        command = f"{LOG_QUERY} {number - 1}"


def demo_incident_at(now):
    return int(now // 1800) * 1800 - 720


def demo_incident_status(elapsed):
    if 0 <= elapsed < _DEMO_RECOVERY:
        return "Holdover", 2
    if _DEMO_RECOVERY <= elapsed < _DEMO_LOCK:
        return "Recovery", 1
    if _DEMO_LOCK <= elapsed < _DEMO_STABLE:
        return "Locked", 1
    return "Locked", 0


def demo_events(now, snapshot):
    """Generate one consistent sample episode in the past hour of demo history."""
    at = demo_incident_at(now)
    transitions = (0, _DEMO_RECOVERY, _DEMO_LOCK, _DEMO_STABLE)
    timeline = RecoveryTimeline()
    events = []
    for transition in transitions:
        for offset in (transition - 4, transition):
            sample_at = at + offset
            fields = snapshot(sample_at, incident_at=at)
            changes, _ = timeline.observe(sample_at, sample_at, fields, _DEMO_RECOVERY)
            for event in changes:
                episode = "reference" if event["kind"].startswith("reference_") else "holdover"
                episode_id = f"demo-{episode}-{at}"
                event.update(id=f"{episode_id}:{event['kind']}", episode_id=episode_id)
                if event["kind"] == "holdover":
                    event["reason"] = "not tracking GPS"
                    event["details"]["diagnostic_log"] = (
                        f"Log 42: {datetime.fromtimestamp(at, timezone.utc):%Y%m%d.%H:%M:%S}: "
                        "Holdover started, not tracking GPS"
                    )
                events.append(event)
    return events
