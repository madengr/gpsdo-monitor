"""Compare the receiver's next pulse time with an NTP estimate of UTC."""

_ROLLOVER_WEEKS = 1024
_WEEK_SECONDS = 7 * 86400
_TIMECODE_MAX_AGE = 90
_MINIMUM_LEAD = 0.020
_NOMINAL_LEAD = 0.980


def compare_time(receiver, network):
    result = {
        "status": "waiting", "offset_s": None, "uncertainty_s": None,
        "rollover_weeks": 0, "sampled_at": None, "error": None,
    }
    connection = receiver["connection"]
    latest = receiver["latest"]
    if network["status"] == "disabled":
        return dict(result, status="disabled", error="Internet time is disabled.")
    if connection["demo"]:
        return dict(result, status="simulation", error="Connect a real receiver to measure the offset.")
    if network["status"] == "error":
        return dict(result, status="unavailable", error="Waiting for a fresh NTP sample.")
    if network["status"] != "ready":
        return dict(result, error="Waiting for Internet time.")
    if connection["status"] != "connected":
        return dict(result, error="Connect the GPS receiver to measure the offset.")
    if latest.get("lock") is not True or latest.get("reference_valid") is not True or "status" in receiver["poll_errors"]:
        return dict(result, status="unavailable", error="The receiver needs a valid GPS lock for comparison.")

    for field in ("timecode", "time_utc_mode", "time_zone"):
        if error := receiver["poll_errors"].get(field):
            return dict(result, status="unavailable", error=error)
    if latest.get("time_utc_mode") is False or latest.get("timecode_valid") is False:
        return dict(result, status="unavailable", error="The receiver timecode needs valid UTC.")
    window = latest.get("timecode_window")
    if not window or latest.get("time_utc_mode") is not True or latest.get("time_zone_seconds") is None:
        return dict(result, error="Waiting for receiver UTC timecode.")

    sent, received = window
    age = network["monotonic_now"] - received
    if received < sent or not 0 <= age <= _TIMECODE_MAX_AGE:
        return dict(result, status="unavailable", error="Waiting for a fresh receiver timecode.")

    internet_at_marker = network["utc_now"] - age
    baud = connection["baudrate"]
    # The NTP hpgps driver uses T as a nominal marker 980 ms before the PPS.
    # The serial read completes after that character's 8N1 frame and any buffering.
    nominal_edge = internet_at_marker + _NOMINAL_LEAD - 10 / baud
    gps_edge = latest["timecode_edge"] - latest["time_zone_seconds"]
    offset = gps_edge - nominal_edge
    weeks = 0
    if abs(offset) >= 86400:
        cycle_seconds = _ROLLOVER_WEEKS * _WEEK_SECONDS
        cycles = round(-offset / cycle_seconds)
        corrected = offset + cycles * cycle_seconds
        if abs(corrected) > 120:
            return dict(result, status="unavailable", error="The receiver date discrepancy is inconsistent with GPS week rollover.")
        weeks = cycles * _ROLLOVER_WEEKS
        offset = corrected

    # HP documents transmission 20–980 ms before the tagged edge. The request
    # and receipt bracket transmission even when a UART or USB adapter buffers T.
    earliest_edge = internet_at_marker - (received - sent) + _MINIMUM_LEAD
    latest_edge = internet_at_marker + _NOMINAL_LEAD
    uncertainty = max(nominal_edge - earliest_edge, latest_edge - nominal_edge) + network["uncertainty_s"]
    return dict(
        result, status="ready", offset_s=offset, uncertainty_s=uncertainty,
        rollover_weeks=weeks, sampled_at=internet_at_marker,
    )
