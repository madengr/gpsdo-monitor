"""Time scales derived from a validated receiver timecode or an NTP UTC sample."""

from bisect import bisect_right
from datetime import date, datetime, timedelta, timezone
from math import isfinite


_DAY_SECONDS = 86400
_WEEK_SECONDS = 7 * _DAY_SECONDS
_GPS_WEEK_CYCLE = 1024
_MJD_EPOCH = date(1858, 11, 17)
_GPS_EPOCH = datetime(1980, 1, 6, tzinfo=timezone.utc)
_TAI_MINUS_GPS = 19
_MAX_RECEIVER_UTC_OFFSET = 2

# Update the effective-date rows and expiry together from the IERS table.
# https://hpiers.obspm.fr/iers/bul/bulc/Leap_Second.dat (Bulletin C 72)
LEAP_TABLE_EXPIRY = date(2027, 6, 28)
_TAI_OFFSETS = (
    (date(1972, 1, 1), 10), (date(1972, 7, 1), 11), (date(1973, 1, 1), 12),
    (date(1974, 1, 1), 13), (date(1975, 1, 1), 14), (date(1976, 1, 1), 15),
    (date(1977, 1, 1), 16), (date(1978, 1, 1), 17), (date(1979, 1, 1), 18),
    (date(1980, 1, 1), 19), (date(1981, 7, 1), 20), (date(1982, 7, 1), 21),
    (date(1983, 7, 1), 22), (date(1985, 7, 1), 23), (date(1988, 1, 1), 24),
    (date(1990, 1, 1), 25), (date(1991, 1, 1), 26), (date(1992, 7, 1), 27),
    (date(1993, 7, 1), 28), (date(1994, 7, 1), 29), (date(1996, 1, 1), 30),
    (date(1997, 7, 1), 31), (date(1999, 1, 1), 32), (date(2006, 1, 1), 33),
    (date(2009, 1, 1), 34), (date(2012, 7, 1), 35), (date(2015, 7, 1), 36),
    (date(2017, 1, 1), 37),
)
_EFFECTIVE_DATES = tuple(day for day, _ in _TAI_OFFSETS)


def _number(value):
    return isinstance(value, (int, float)) and isfinite(value)


def _calendar(value):
    return value.replace(tzinfo=None).isoformat(sep=" ", timespec="seconds")


def _instant(epoch):
    if _number(epoch):
        try:
            return datetime.fromtimestamp(epoch, timezone.utc)
        except (OverflowError, OSError, ValueError):
            pass
    return None


def _receiver_utc(state):
    latest = state.get("latest", {})
    connection = state.get("connection", {})
    comparison = state.get("time_comparison", {})
    if connection.get("status") != "connected" or connection.get("demo"):
        return None, 0
    if comparison.get("status") != "ready" or latest.get("timecode_valid") is not True:
        return None, 0
    if latest.get("time_utc_mode") is not True:
        return None, 0

    # The comparison has already checked the reference, T2 freshness and NTP.
    # Require a close calendar match even when it finds no rollover to apply.
    offset = comparison.get("offset_s")
    weeks = comparison.get("rollover_weeks")
    edge = latest.get("timecode_edge")
    zone = latest.get("time_zone_seconds")
    if not _number(offset) or abs(offset) > _MAX_RECEIVER_UTC_OFFSET or not _number(edge) or not _number(zone):
        return None, 0
    if type(weeks) is not int or weeks % _GPS_WEEK_CYCLE:
        return None, 0
    return _instant(edge - zone + weeks * _WEEK_SECONDS), weeks


def _decode_readout(state):
    latest = state.get("latest", {})
    errors = state.get("poll_errors", {})
    connection = state.get("connection", {})
    raw = latest.get("timecode_raw")
    reported = _instant(latest.get("timecode_edge"))
    if error := errors.get("timecode"):
        return {"status": "unavailable", "note": error}
    if not raw or reported is None:
        return {"status": "waiting", "note": "Waiting for a checksum-verified receiver T2 reply."}

    field_times = state.get("field_times", {})
    sampled_at = field_times.get("timecode_raw")
    server_time = state.get("server_time")
    stale = connection.get("status") != "connected" or (
        _number(sampled_at) and _number(server_time) and not 0 <= server_time - sampled_at <= 90
    )
    valid = latest.get("timecode_valid") is True
    return {
        "status": "stale" if stale else "ready" if valid else "invalid",
        "note": "The T2 calendar tags the next 1 PPS edge in the receiver’s configured time scale and time zone.",
        "raw": raw,
        "reported": _calendar(reported),
        "utc_mode": latest.get("time_utc_mode") if "time_utc_mode" not in errors else None,
        "zone_s": latest.get("time_zone_seconds") if "time_zone" not in errors else None,
        "time_fom": latest.get("timecode_time_fom"),
        "frequency_fom": latest.get("timecode_frequency_fom"),
        "leap_pending": latest.get("timecode_leap_pending"),
        "service_requested": latest.get("timecode_service_requested"),
        "valid": valid,
    }


def _network_utc(network):
    if network.get("status") != "ready":
        return None
    utc = _instant(network.get("utc_now"))
    sample = _instant(network.get("utc_at_sample"))
    if utc is not None and sample is not None and sample.date() != utc.date():
        # A POSIX prediction from before a leap is ambiguous after that UTC
        # boundary. Wait for a new NTP sample on the current side of the leap.
        if bisect_right(_EFFECTIVE_DATES, sample.date()) != bisect_right(_EFFECTIVE_DATES, utc.date()):
            return None
    return utc


def _convert(utc):
    day = utc.date()
    if day >= LEAP_TABLE_EXPIRY:
        return {"status": "expired", "note": "The IERS leap-second table expired. Update it to resume time-scale conversions."}
    leap_index = bisect_right(_EFFECTIVE_DATES, day) - 1
    if leap_index < 0:
        return {"status": "unavailable", "note": "This UTC date predates the IERS leap-second table."}

    _, tai_offset = _TAI_OFFSETS[leap_index]
    tai = utc + timedelta(seconds=tai_offset)
    midnight = datetime.combine(day, datetime.min.time(), timezone.utc)
    seconds_today = (utc - midnight).total_seconds()
    tomorrow = day + timedelta(days=1)
    next_index = bisect_right(_EFFECTIVE_DATES, tomorrow) - 1
    # The UTC fractional day follows the IAU SOFA convention on leap days.
    day_seconds = _DAY_SECONDS + _TAI_OFFSETS[next_index][1] - tai_offset
    mjd = (day - _MJD_EPOCH).days + seconds_today / day_seconds
    result = {"status": "ready", "tai": _calendar(tai), "tai_utc_s": tai_offset, "mjd_utc": mjd}
    if utc < _GPS_EPOCH:
        return dict(result, note="This UTC date predates the GPS epoch.")

    gps_offset = tai_offset - _TAI_MINUS_GPS
    gps = utc + timedelta(seconds=gps_offset)
    gps_week, gps_tow = divmod((gps - _GPS_EPOCH) // timedelta(seconds=1), _WEEK_SECONDS)
    return dict(
        result, gps=_calendar(gps), gps_utc_s=gps_offset, gps_week=gps_week,
        gps_week_10bit=gps_week % _GPS_WEEK_CYCLE, gps_tow_s=gps_tow,
    )


def build_time_scales(state):
    """Build an API readout with a common UTC instant for every derived value."""
    result = {"leap_table_expiry": LEAP_TABLE_EXPIRY.isoformat(), "timecode": _decode_readout(state)}
    utc, weeks = _receiver_utc(state)
    if utc is not None:
        source = "receiver"
    else:
        source = "internet"
        utc = _network_utc(state.get("network_time", {}))
    if utc is None:
        return dict(result, status="waiting", note="Waiting for a verified receiver or Internet UTC sample.")

    return dict(result, **_convert(utc), source=source, utc=_calendar(utc), rollover_weeks=weeks if source == "receiver" else 0)
