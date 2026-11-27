"""HP 58503A SCPI command catalog and receiver response parsing."""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timezone
import math
import re
from typing import Any


@dataclass(frozen=True)
class Poll:
    command: str
    key: str
    interval: float
    parse: Callable[[str], dict[str, Any]]


METRICS = (
    {"key": "phase_ns", "label": "1 PPS time interval", "unit": "ns"},
    {"key": "efc_percent", "label": "Relative EFC", "unit": "%"},
    {"key": "dac", "label": "Absolute EFC", "unit": "counts"},
    {"key": "predicted_uncertainty_us", "label": "Predicted holdover uncertainty", "unit": "µs"},
    {"key": "tracked_count", "label": "Satellites tracked", "unit": "satellites"},
    {"key": "tfom", "label": "Time figure of merit", "unit": ""},
    {"key": "ffom", "label": "Frequency figure of merit", "unit": ""},
)

_NUMBER = r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:E[+-]?\d+)?"
_HEADER = re.compile(r"(?:\*[A-Z]+|:?[A-Z][A-Z0-9]*(?::[A-Z][A-Z0-9]*)*)\??", re.I)
_ESCAPE = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")
_SATELLITE_HEADER = re.compile(r"\bPRN[ ]+El[ ]+Az(?:[ ]+(SS)\b)?", re.I)
_SATELLITE_ROW = re.compile(r"^\s*(\*)?\s*(\d{1,2})\s+(\d{1,2}|-+)\s+(\d{1,3}|-+)(?=\s|$)")
_T2_FRAME = re.compile(
    r"T2(?P<calendar>[0-9]{14})(?P<time_fom>[0-9])(?P<frequency_fom>[0-3])"
    r"(?P<leap_pending>[+0-])(?P<service_requested>[01])(?P<invalid>[01])[0-9A-Fa-f]{2}"
)
_MONTHS = {
    month: i for i, month in enumerate(
        ("JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"),
        start=1,
    )
}
_MODES = (
    ("locked", "Locked"),
    ("recovery", "Recovery"),
    ("holdover", "Holdover"),
    ("power-up", "Power-up"),
    ("powerup", "Power-up"),
)


def _command_headers(command: str) -> list[str]:
    headers = []
    start = 0
    quote = None

    for offset, character in enumerate(command):
        if quote is not None:
            if character == quote:
                quote = None
        elif character in "\"'":
            quote = character
        elif character == ";":
            headers.append(_header(command[start:offset]))
            start = offset + 1

    if quote is not None:
        raise ValueError("Close the quoted SCPI argument.")
    headers.append(_header(command[start:]))
    return headers


def _header(segment: str) -> str:
    words = segment.split(maxsplit=1)
    if not words or not _HEADER.fullmatch(words[0]):
        raise ValueError("Enter a valid SCPI command or query header.")
    return words[0].upper()


def validate_command(command: str) -> str:
    """Validate plain-text SCPI without rewriting the operator's arguments."""
    if not isinstance(command, str) or any(not 32 <= ord(c) <= 126 for c in command):
        raise ValueError("Use a single line of printable ASCII for SCPI.")
    command = command.strip()
    if not 1 <= len(command) <= 256:
        raise ValueError("Enter between 1 and 256 SCPI characters.")
    _command_headers(command)
    return command


def classify_command(command: str) -> bool:
    """Return whether any message unit requests a response."""
    return any(header.endswith("?") for header in _command_headers(command))


def command_requires_confirmation(command: str) -> bool:
    """Recognize writes and queries that consume records or initiate tests."""
    parent = []
    for header in _command_headers(command):
        if not header.endswith("?"):
            return True
        header = header[:-1]
        if header.startswith("*"):
            if header in {"*TST", "*ESR"}:
                return True
            continue
        absolute = header.startswith(":")
        path = header.lstrip(":").split(":")
        if not absolute:
            path = parent + path
        parent = path[:-1]
        root = path[0]
        leaf = path[-1]
        if (
            (root in {"SYST", "SYSTEM"} and leaf in {"ERR", "ERROR"})
            or (root in {"DIAG", "DIAGNOSTIC"} and path[1:] == ["TEST"])
            or (
                root in {"STAT", "STATUS"}
                and leaf in {
                    "EVEN", "EVENT", "OPER", "OPERATION", "QUES", "QUESTIONABLE",
                    "HARD", "HARDWARE", "HOLD", "HOLDOVER", "POW", "POWERUP",
                }
            )
        ):
            return True
    return False


def _number(response: str) -> float:
    value = float(response)
    if not math.isfinite(value):
        raise ValueError("The receiver returned a non-finite number.")
    return value


def _scaled_field(text: str, label: str, units: dict[str, float]) -> float | None:
    suffix = "|".join(units)
    match = re.search(rf"\b{label}\s+({_NUMBER})\s*({suffix})\b", text, re.I)
    if match is None:
        return None
    return round(_number(match[1]) * units[match[2].lower()], 9)


def _int_field(text: str, label: str) -> int | None:
    match = re.search(rf"\b{label}\s*(\d+)\b", text, re.I)
    return int(match[1]) if match else None


def _indicator(text: str, label: str) -> bool | None:
    match = re.search(rf"\[\s*{label}\s+(Valid|Invalid)\s*\]", text, re.I)
    return match[1].lower() == "valid" if match else None


def _dms(hemisphere: str, degrees: str, minutes: str, seconds: str) -> float:
    degree_limit = 90 if hemisphere.upper() in {"N", "S"} else 180
    deg, minute, second = (float(part) for part in (degrees, minutes, seconds))
    if not (0 <= deg <= degree_limit and 0 <= minute < 60 and 0 <= second < 60):
        raise ValueError("The receiver returned invalid position coordinates.")
    coordinate = deg + minute / 60 + second / 3600
    if coordinate > degree_limit:
        raise ValueError("The receiver returned invalid position coordinates.")
    return -coordinate if hemisphere.upper() in {"S", "W"} else coordinate


def _status_position(text: str) -> dict[str, float | None] | None:
    # INIT LAT and INIT LON are acquisition hints rather than a measured position.
    latitude = re.search(r"(?<!INIT )\bLAT[ ]+([NS])[ ]+(\d+):(\d+):([\d.]+)", text, re.I)
    longitude = re.search(r"(?<!INIT )\bLON[ ]+([EW])[ ]+(\d+):(\d+):([\d.]+)", text, re.I)
    if latitude is None or longitude is None:
        return None
    altitude = _scaled_field(text, r"(?<!INIT )HGT", {"m": 1})
    try:
        return {
            "latitude": _dms(*latitude.groups()),
            "longitude": _dms(*longitude.groups()),
            "altitude_m": altitude,
        }
    except ValueError:
        return None


def _status_time(text: str) -> dict[str, Any]:
    match = re.search(
        r"\bUTC[ ]+(\d\d):(\d\d):(\d\d)[ ]*(\[\?\])?[ ]*(\d{1,2})[ ]+([a-z]{3})[ ]+(\d{4})\b",
        text,
        re.I,
    )
    if match is None:
        return {"receiver_time": None, "receiver_clock": None, "receiver_time_raw": None, "time_valid": None}
    hour, minute, second, unverified, day, month, year = match.groups()
    raw = f"{hour}:{minute}:{second} {day} {month} {year}"
    try:
        date_parts = int(year), _MONTHS[month.upper()], int(day), int(hour), int(minute)
        if second == "60":
            leap_date = datetime(*date_parts, tzinfo=timezone.utc).date().isoformat()
            return {
                "receiver_time": None,
                "receiver_clock": f"{leap_date}T{hour}:{minute}:60+00:00",
                "receiver_time_raw": raw,
                "time_valid": not unverified,
            }
        value = datetime(*date_parts, int(second), tzinfo=timezone.utc).isoformat()
    except (KeyError, ValueError):
        return {"receiver_time": None, "receiver_clock": None, "receiver_time_raw": raw, "time_valid": False}
    return {
        "receiver_time": value,
        "receiver_clock": value,
        "receiver_time_raw": raw,
        "time_valid": not unverified,
    }


def _status_satellites(text: str) -> list[dict[str, Any]]:
    """Read the tracked and untracked columns of the receiver's sky table."""
    satellites = {}
    lines = text.splitlines()
    for index, line in enumerate(lines):
        headers = list(_SATELLITE_HEADER.finditer(line))
        if not headers:
            continue
        for row in lines[index + 1 :]:
            if re.match(r"^\s*(?:ELEV MASK|HEALTH MONITOR)", row, re.I):
                break
            for column, header in enumerate(headers):
                # A leading '*' sits immediately before the PRN for a satellite being acquired.
                start = max(0, header.start() - 1)
                stop = headers[column + 1].start() - 1 if column + 1 < len(headers) else None
                field = row[start:stop]
                match = _SATELLITE_ROW.match(field)
                if match is None:
                    continue
                acquiring, prn, elevation, azimuth = match.groups()
                tracked = header[1] is not None
                strength = re.match(r"\s+(\d+)(?=\s|$)", field[match.end():]) if tracked else None
                prn = int(prn)
                el = int(elevation) if elevation.isdigit() else None
                az = int(azimuth) if azimuth.isdigit() else None
                if not 1 <= prn <= 99 or (el is not None and el > 90) or (az is not None and az > 360):
                    continue
                if prn not in satellites or tracked:
                    satellites[prn] = {
                        "prn": prn,
                        "elevation": el,
                        "azimuth": az,
                        "snr": int(strength[1]) if strength else None,
                        "tracked": tracked,
                        "acquiring": bool(acquiring),
                    }
        break
    return sorted(satellites.values(), key=lambda item: item["prn"])


def parse_status(response: str) -> dict[str, Any]:
    """Parse the formatted HP receiver status while retaining the original page."""
    status = _ESCAPE.sub("", response).strip("\r\n")
    if not re.search(r"\bReceiver Status\b", status, re.I) or "ACQUISITION" not in status.upper():
        raise ValueError("The response did not contain a receiver status page.")

    mode_match = re.search(r"^[ ]*>>[ ]*(.*?)(?:[ ]{2,}|$)", status, re.M)
    discipline = mode_match[1].strip() if mode_match else None
    mode = discipline
    lock = holdover = None
    if discipline:
        for prefix, state in _MODES:
            if discipline.lower().startswith(prefix):
                mode = state
                lock = state == "Locked"
                holdover = state == "Holdover"
                break

    position_match = re.search(r"\bMODE[ ]+((?:Hold|Survey)\b[^\r\n]*)", status, re.I)
    position_mode = position_match[1].strip() if position_match else None
    survey = re.search(r"\bSurvey:[ ]*([\d.]+)%", position_mode or "", re.I)
    health_match = re.search(r"\bHEALTH MONITOR[^\[]*\[\s*([^\]]+?)\s*\]", status, re.I)
    health_keys = r"Self Test|Int Pwr|Oven Pwr|OCXO|EFC|GPS Rcv"
    health_items = dict(re.findall(rf"\b({health_keys}):\s*([a-z]+)", status, re.I))
    ns = {"ns": 1, "us": 1_000, "ms": 1_000_000, "s": 1_000_000_000}
    us = {"ns": .001, "us": 1, "ms": 1_000, "s": 1_000_000}
    tracking_match = re.search(r"^[ ]*Tracking:[ ]*(\d+)", status, re.M | re.I)
    tracked_count = int(tracking_match[1]) if tracking_match else None
    untracked_count = _int_field(status, "Not Tracking:")
    visible_count = tracked_count + untracked_count if tracked_count is not None and untracked_count is not None else None
    result = {
        "status_raw": status,
        "mode": mode,
        "discipline": discipline,
        "lock": lock,
        "holdover": holdover,
        "outputs_valid": _indicator(status, "Outputs?"),
        "reference_valid": _indicator(status, r"GPS[ \t]+1[ \t]*PPS"),
        "tfom": _int_field(status, "TFOM"),
        "ffom": _int_field(status, "FFOM"),
        "phase_ns": _scaled_field(status, "1PPS TI", ns),
        "holdover_threshold_us": _scaled_field(status, "HOLD THR", us),
        "predicted_uncertainty_us": _scaled_field(status, "Predict", us),
        "antenna_delay_ns": _scaled_field(status, "ANT DLY", ns),
        "elevation_mask": _int_field(status, "ELEV MASK"),
        "position": _status_position(status),
        "position_mode": position_mode,
        "survey_percent": _number(survey[1]) if survey else None,
        "tracked_count": tracked_count,
        "untracked_count": untracked_count,
        "visible_count": visible_count,
        "satellites": _status_satellites(status),
        "health": health_match[1] if health_match else None,
        "health_items": health_items,
    }
    result.update(_status_time(status))
    return result


def _parse_identity(response: str) -> dict[str, Any]:
    if "," not in response or "\n" in response.strip():
        raise ValueError("The receiver did not return an instrument identity.")
    return {"identity": response.strip()}


def _parse_efc(response: str) -> dict[str, Any]:
    value = _number(response)
    if not -100 <= value <= 100:
        raise ValueError("The relative EFC is outside the receiver's documented range.")
    return {"efc_percent": value}


def _parse_dac(response: str) -> dict[str, Any]:
    value = _number(response)
    if not value.is_integer():
        raise ValueError("The receiver did not return a whole number of DAC counts.")
    return {"dac": int(value)}


def _parse_life_count(response: str) -> dict[str, Any]:
    value = int(response)
    if not 0 <= value <= 4_294_967_296:
        raise ValueError("The receiver lifetime count is outside the documented range.")
    return {"life_count": value}


def _parse_alarm_led(response: str) -> dict[str, Any]:
    value = response.strip()
    if not re.fullmatch(r"\+?[01]", value):
        raise ValueError("The receiver did not return an alarm LED state.")
    return {"alarm_led": bool(int(value))}


def _parse_diagnostic_log_count(response: str) -> dict[str, Any]:
    value = int(response)
    if value < 0:
        raise ValueError("The receiver did not return a diagnostic log count.")
    # The 58503A stops adding entries at the documented capacity.
    return {"diagnostic_log_count": value, "diagnostic_log_full": value >= 222}


def _parse_utc_mode(response: str) -> dict[str, Any]:
    value = response.strip()
    if not re.fullmatch(r"\+?[01]", value):
        raise ValueError("The receiver did not return a GPS or UTC mode flag.")
    return {"time_utc_mode": bool(int(value))}


def _parse_time_zone(response: str) -> dict[str, Any]:
    match = re.fullmatch(r"([+-]?[0-9]{1,2})[ \t]*,[ \t]*([+-]?[0-9]{1,2})", response.strip())
    if match is None:
        raise ValueError("The receiver did not return a signed hours and minutes offset.")
    hours, minutes = map(int, match.groups())
    if not -12 <= hours <= 13 or not -59 <= minutes <= 59:
        raise ValueError("The receiver time zone offset is outside the supported range.")
    return {"time_zone_seconds": hours * 3600 + minutes * 60}


def _parse_timecode(response: str) -> dict[str, Any]:
    """Read the next-edge T2 calendar before applying the receiver time zone."""
    raw = response.strip()
    frame = raw[1:-1] if raw.startswith('"') and raw.endswith('"') else raw
    if frame.startswith("T1"):
        raise ValueError("The receiver returned T1 timecode. The serial clock comparison requires T2.")
    match = _T2_FRAME.fullmatch(frame)
    if match is None:
        raise ValueError("The receiver did not return a complete T2 timecode.")
    if (sum(frame[:-2].encode("ascii")) & 0xFF) != int(frame[-2:], 16):
        raise ValueError("The receiver T2 timecode checksum did not match.")

    calendar = match["calendar"]
    if calendar.endswith("60"):
        raise ValueError("A leap-second timecode cannot be represented as a Unix timestamp.")
    try:
        # The calendar includes any receiver time zone offset. The caller
        # subtracts that independently queried offset to recover UTC.
        edge = datetime.strptime(calendar, "%Y%m%d%H%M%S").replace(tzinfo=timezone.utc)
    except ValueError as exc:
        raise ValueError("The receiver T2 timecode contains an invalid date or time.") from exc
    return {
        "timecode_edge": edge.timestamp(),
        "timecode_valid": match["invalid"] == "0",
        "timecode_raw": raw,
        "timecode_time_fom": int(match["time_fom"]),
        "timecode_frequency_fom": int(match["frequency_fom"]),
        "timecode_leap_pending": {"-": -1, "0": 0, "+": 1}[match["leap_pending"]],
        "timecode_service_requested": match["service_requested"] == "1",
    }


POLLS = (
    Poll("*IDN?", "identity", 120, _parse_identity),
    Poll(":SYST:STAT?", "status", 4, parse_status),
    Poll(":DIAG:ROSC:EFC:REL?", "efc", 5, _parse_efc),
    Poll(":DIAG:ROSC:EFC:ABS?", "dac", 5, _parse_dac),
    Poll(":DIAG:LIF:COUN?", "life", 300, _parse_life_count),
    Poll(":LED:ALARM?", "alarm_led", 8, _parse_alarm_led),
    Poll(":DIAG:LOG:COUN?", "diagnostic_log_count", 300, _parse_diagnostic_log_count),
)

TIME_POLLS = (
    Poll(":PTIM:UTC?", "time_utc_mode", 60, _parse_utc_mode),
    Poll(":PTIM:TZON?", "time_zone", 60, _parse_time_zone),
    Poll(":PTIM:TCOD?", "timecode", 16, _parse_timecode),
)


def _preset(
    command: str, label: str, category: str, description: str, parameters: str = "",
) -> dict[str, Any]:
    return {
        "command": command,
        "label": label,
        "category": category,
        "description": description,
        "parameters": parameters,
        "dangerous": command_requires_confirmation(command),
    }


COMMANDS = (
    _preset("*CLS", "Clear status", "Diagnostics", "Clear the error queue and latched status."),
    _preset("*IDN?", "Instrument identification", "Diagnostics", "Read model, identity and firmware."),
    _preset(":DIAG:GPS:UTC?", "GPS engine UTC setting", "Time", "Read the GPS engine UTC mode."),
    _preset(":DIAG:IDEN:GPS?", "GPS engine identification", "Diagnostics", "Read GPS engine identity."),
    _preset(":DIAG:LIF:COUN?", "Receiver lifetime count", "Diagnostics", "Read total powered-on time in three-hour increments."),
    _preset(":DIAG:LOG:CLE", "Clear diagnostic log", "Diagnostics", "Erase stored diagnostic entries. Optionally append the current log count."),
    _preset(":DIAG:LOG:COUN?", "Diagnostic log count", "Diagnostics", "Count stored diagnostic entries."),
    _preset(":DIAG:LOG:READ:ALL?", "Read entire diagnostic log", "Diagnostics", "Read all stored diagnostic entries."),
    _preset(":DIAG:LOG:READ?", "Read diagnostic entry", "Diagnostics", "Read the latest entry or append an entry number."),
    _preset(":DIAG:ROSC:EFC:ABS?", "Absolute EFC", "Oscillator", "Read the oscillator control in DAC counts."),
    _preset(":DIAG:ROSC:EFC:REL?", "Relative EFC", "Oscillator", "Read the oscillator control as a percentage of range."),
    _preset(":DIAG:TEMP?", "Diagnostic temperature", "Diagnostics", "Request receiver temperature if supported by the firmware."),
    _preset(":DIAG:TEST:RES?", "Last test result", "Diagnostics", "Read the result from the last self test."),
    _preset(":DIAG:TEST? ALL", "Run all diagnostic tests", "Diagnostics", "Start receiver diagnostics, which may disrupt timing and tracking."),
    _preset(":GPS:INIT:DATE", "Set initial date", "GPS", "Supply an approximate date to aid startup acquisition.", "year,month,day"),
    _preset(":GPS:INIT:POS", "Set initial position", "GPS", "Supply approximate antenna coordinates to aid startup acquisition.", "N,deg,min,sec,W,deg,min,sec,height_m"),
    _preset(":GPS:INIT:TIME", "Set initial time", "GPS", "Supply an approximate time to aid startup acquisition.", "hour,minute,second"),
    _preset(":GPS:POS", "Set held position", "GPS", "Set surveyed, previous or explicit antenna coordinates.", "SURV, LAST or N,deg,min,sec,W,deg,min,sec,height_m"),
    _preset(":GPS:POS:ACTUAL?", "Instantaneous position", "GPS", "Read the current GPS position solution."),
    _preset(":GPS:POS:HOLD:LAST?", "Last held position", "GPS", "Read the stored fixed antenna position."),
    _preset(":GPS:POS:SURV ONCE", "Start position survey", "GPS", "Run a new survey and then hold the resulting position."),
    _preset(":GPS:POS:SURV:PROG?", "Survey progress", "GPS", "Read progress while a survey is running."),
    _preset(":GPS:POS:SURV:STAT:POW?", "Survey at power-up", "GPS", "Read whether power-up starts a survey."),
    _preset(":GPS:POS:SURV:STATE?", "Survey state", "GPS", "Read whether the receiver is surveying or holding a position."),
    _preset(":GPS:POS?", "Average position", "GPS", "Read the current average GPS antenna position."),
    _preset(":GPS:REF:ADEL?", "Antenna delay", "GPS", "Read the antenna cable delay in seconds."),
    _preset(":GPS:SAT:TRAC:COUN?", "Tracked satellite count", "GPS", "Count satellites currently tracked."),
    _preset(":GPS:SAT:TRAC:EMAN?", "Elevation mask", "GPS", "Read the minimum satellite elevation in degrees."),
    _preset(":GPS:SAT:TRAC:IGN", "Set ignored satellites", "GPS", "Enter PRNs, or append :NONE or :ALL directly to this header.", "prn,prn… or :NONE or :ALL"),
    _preset(":GPS:SAT:TRAC:IGN?", "Ignored satellites", "GPS", "Read the excluded satellite PRNs."),
    _preset(":GPS:SAT:TRAC:INCL?", "Included satellites", "GPS", "Read which satellites are eligible for tracking."),
    _preset(":GPS:SAT:TRAC?", "Tracked satellites", "GPS", "Read the currently tracked satellite PRNs."),
    _preset(":GPS:SAT:VIS:PRED:COUN?", "Predicted satellite count", "GPS", "Count satellites predicted to be visible."),
    _preset(":GPS:SAT:VIS:PRED?", "Predicted satellites", "GPS", "Read the satellite PRNs predicted to be visible."),
    _preset(":LED:ACTIVE ON", "Activate front-panel LEDs", "Diagnostics", "Enable the firmware's active LED setting."),
    _preset(":LED:ALARM:USER ON", "Turn user alarm LED on", "Diagnostics", "Assert the user-controlled alarm indicator."),
    _preset(":LED:ENABLED ON", "Enable front-panel LEDs", "Diagnostics", "Enable front-panel indicator output."),
    _preset(":PTIM:DATE?", "Receiver date", "Time", "Read the receiver calendar date."),
    _preset(":PTIM:LEAP:ACC?", "GPS to UTC leap seconds", "Time", "Read the accumulated GPS versus UTC offset in seconds."),
    _preset(":PTIM:LEAP:DATE?", "Leap-second date", "Time", "Read the reported leap-second date."),
    _preset(":PTIM:LEAP:DUR?", "Leap-second duration", "Time", "Read the signed leap-second duration."),
    _preset(":PTIM:LEAP:STAT?", "Leap-second state", "Time", "Read receiver leap-second status."),
    _preset(":PTIM:TCOD:FORM", "Set timecode format", "Time", "Set the format returned by the timecode query.", "F1 or F2"),
    _preset(":PTIM:TCOD:FORM?", "Timecode format", "Time", "Read the active timecode format."),
    _preset(":PTIM:TCOD?", "Next 1 PPS timecode", "Time", "Read the timecode for the next reference pulse."),
    _preset(":PTIM:TIME:STR?", "Formatted receiver time", "Time", "Read the current receiver time as text."),
    _preset(":PTIM:TIME?", "Receiver time", "Time", "Read current receiver hour, minute and second."),
    _preset(":PTIM:TZON", "Set receiver time zone", "Time", "Set the local time offset. The HP guide specifies hours −12 to +12 and optional minutes −59 to +59.", "hours[,minutes]"),
    _preset(":PTIM:TZON?", "Receiver time zone", "Time", "Read the configured UTC offset."),
    _preset(":PTIM:UTC?", "Precision-time UTC mode", "Time", "Read the precision-time UTC setting if supported."),
    _preset(":ROSC:HOLD:DUR:THR:EXC?", "Holdover duration limit exceeded", "Oscillator", "Check whether holdover duration exceeded its configured limit."),
    _preset(":ROSC:HOLD:DUR:THR?", "Holdover duration limit", "Oscillator", "Read the configured holdover duration limit in seconds."),
    _preset(":ROSC:HOLD:LIM:THR?", "Holdover timing-error limit", "Oscillator", "Read the configured timing-error limit if supported."),
    _preset(":ROSC:HOLD:REC:LIM:IGN", "Ignore recovery limit", "Oscillator", "Allow recovery despite the holdover recovery limit."),
    _preset(":ROSC:HOLD:TUNC:PRED?", "Predicted holdover uncertainty", "Oscillator", "Read the predicted initial 24-hour holdover timing error."),
    _preset(":ROSC:HOLD:TUNC:PRES?", "Present holdover uncertainty", "Oscillator", "Read the estimated error during active holdover."),
    _preset(":ROSC:HOLD:WAIT?", "Holdover recovery wait", "Oscillator", "Read the reason the receiver is waiting to recover."),
    _preset(":STAT:OPER:COND?", "Operation condition", "Registers", "Read the live operation condition register."),
    _preset(":STAT:OPER:ENAB?", "Operation event enable", "Registers", "Read which operation events are enabled."),
    _preset(":STAT:OPER:EVEN?", "Read and clear operation events", "Registers", "Read and clear latched operation events."),
    _preset(":STAT:OPER:HARD:COND?", "Hardware condition", "Registers", "Read the live hardware condition register."),
    _preset(":STAT:OPER:HARD:ENAB?", "Hardware event enable", "Registers", "Read which hardware events are enabled."),
    _preset(":STAT:OPER:HARD:EVEN?", "Read and clear hardware events", "Registers", "Read and clear latched hardware events."),
    _preset(":STAT:OPER:HARD:NTR?", "Hardware negative transition", "Registers", "Read the hardware negative-transition mask."),
    _preset(":STAT:OPER:HARD:PTR?", "Hardware positive transition", "Registers", "Read the hardware positive-transition mask."),
    _preset(":STAT:OPER:HOLD:COND?", "Holdover condition", "Registers", "Read the live holdover condition register."),
    _preset(":STAT:OPER:HOLD:ENAB?", "Holdover event enable", "Registers", "Read which holdover events are enabled."),
    _preset(":STAT:OPER:HOLD:EVEN?", "Read and clear holdover events", "Registers", "Read and clear latched holdover events."),
    _preset(":STAT:OPER:HOLD:NTR?", "Holdover negative transition", "Registers", "Read the holdover negative-transition mask."),
    _preset(":STAT:OPER:HOLD:PTR?", "Holdover positive transition", "Registers", "Read the holdover positive-transition mask."),
    _preset(":STAT:OPER:NTR?", "Operation negative transition", "Registers", "Read the operation negative-transition mask."),
    _preset(":STAT:OPER:POW:COND?", "Power-up condition", "Registers", "Read the live power-up condition register."),
    _preset(":STAT:OPER:POW:ENAB?", "Power-up event enable", "Registers", "Read which power-up events are enabled."),
    _preset(":STAT:OPER:POW:EVEN?", "Read and clear power-up events", "Registers", "Read and clear latched power-up events."),
    _preset(":STAT:OPER:POW:NTR?", "Power-up negative transition", "Registers", "Read the power-up negative-transition mask."),
    _preset(":STAT:OPER:POW:PTR?", "Power-up positive transition", "Registers", "Read the power-up positive-transition mask."),
    _preset(":STAT:OPER:PTR?", "Operation positive transition", "Registers", "Read the operation positive-transition mask."),
    _preset(":STAT:QUES:COND?", "Questionable condition", "Registers", "Read the live questionable condition register."),
    _preset(":STAT:QUES:ENAB?", "Questionable event enable", "Registers", "Read which questionable events are enabled."),
    _preset(":STAT:QUES:EVEN?", "Read and clear questionable events", "Registers", "Read and clear latched questionable events."),
    _preset(":STAT:QUES:NTR?", "Questionable negative transition", "Registers", "Read the questionable negative-transition mask."),
    _preset(":STAT:QUES:PTR?", "Questionable positive transition", "Registers", "Read the questionable positive-transition mask."),
    _preset(":SYNC:FFOM?", "Frequency figure of merit", "Oscillator", "Read the stability indicator of the 10 MHz output."),
    _preset(":SYNC:HOLD:DUR:THR:EXC?", "Synchronization holdover limit exceeded", "Oscillator", "Check whether holdover exceeded the duration threshold."),
    _preset(":SYNC:HOLD:DUR:THR?", "Synchronization holdover limit", "Oscillator", "Read the duration threshold in seconds."),
    _preset(":SYNC:HOLD:DUR?", "Holdover duration", "Oscillator", "Read the current or most recent holdover duration and state."),
    _preset(":SYNC:HOLD:INIT", "Enter manual holdover", "Oscillator", "Stop disciplining the oscillator to GPS and enter holdover."),
    _preset(":SYNC:HOLD:REC:INIT", "Begin holdover recovery", "Oscillator", "Allow the receiver to resume normal GPS discipline from manual holdover."),
    _preset(":SYNC:HOLD:REC:LIMIT:IGN", "Ignore synchronization recovery limit", "Oscillator", "Allow recovery despite the holdover recovery limit."),
    _preset(":SYNC:HOLD:TFOM?", "Read holdover TFOM alias", "Oscillator", "Legacy GPSCON preset. The HP 58503A guide documents :SYNC:TFOM?."),
    _preset(":SYNC:HOLD:TUNC:PRED?", "Synchronization predicted uncertainty", "Oscillator", "Read initial 24-hour holdover uncertainty in seconds."),
    _preset(":SYNC:HOLD:TUNC:PRES?", "Synchronization present uncertainty", "Oscillator", "Read the estimated error in seconds during active holdover."),
    _preset(":SYNC:IMM", "Synchronize 1 PPS immediately", "Oscillator", "Allow an immediate phase step instead of normal gradual holdover recovery."),
    _preset(":SYNC:STAT?", "Synchronization state", "Oscillator", "Read the SmartClock state."),
    _preset(":SYNC:TINT?", "1 PPS time interval", "Oscillator", "Read timing offset from GPS 1 PPS in seconds when available."),
    _preset(":SYST:COMM:SER1:BAUD?", "Serial baud rate", "Serial", "Read the receiver port data rate."),
    _preset(":SYST:COMM:SER1:BITS?", "Serial data bits", "Serial", "Read the receiver port data bits."),
    _preset(":SYST:COMM:SER1:FDUP 0", "Turn serial echo off", "Serial", "Set the receiver serial port to half duplex."),
    _preset(":SYST:COMM:SER1:FDUP?", "Serial echo mode", "Serial", "Read whether the receiver serial port echoes commands."),
    _preset(":SYST:COMM:SER1:PACE?", "Serial pacing", "Serial", "Read the receiver port flow-control setting."),
    _preset(":SYST:COMM:SER1:PAR?", "Serial parity", "Serial", "Read the receiver port parity setting."),
    _preset(":SYST:COMM:SER1:SBITS?", "Serial stop bits", "Serial", "Read the receiver port stop bits."),
    _preset(":SYST:COMM?", "Serial communication settings", "Serial", "Read all receiver communication settings."),
    _preset(":SYST:ERR?", "Read and remove oldest error", "Diagnostics", "Remove and return the oldest queued SCPI error."),
    _preset(":SYST:STAT:LENG?", "Status line count", "Diagnostics", "Read the number of lines in the formatted receiver status page."),
    _preset(":SYST:STAT?", "Full receiver status", "Diagnostics", "Read the formatted status, health, timing and satellite report."),
    _preset(":SYSTEM:PRESET", "Restore receiver presets", "Diagnostics", "Restore receiver settings to factory presets and restart synchronization."),
    _preset("PTIM:TCOD:CONT 0", "Stop continuous timecode", "Time", "Disable continuous timecode output on firmware that supports this preset."),
    _preset(":SYNC:TFOM?", "Time figure of merit", "Oscillator", "Read the accuracy indicator of the 1 PPS output."),
    _preset(":GPS:POS:SURV:STAT ONCE", "Start survey with documented syntax", "GPS", "Run a position survey with the HP 58503A documented command."),
    _preset(":GPS:POS:SURV:STAT:POW", "Set survey at power-up", "GPS", "Choose whether the receiver surveys again at power-up.", "ON or OFF"),
    _preset(":GPS:REF:ADEL", "Set antenna delay", "GPS", "Set antenna cable delay in seconds.", "seconds"),
    _preset(":GPS:SAT:TRAC:EMAN", "Set elevation mask", "GPS", "Set the minimum satellite elevation in degrees.", "degrees (0–89)"),
    _preset(":SYNC:HOLD:DUR:THR", "Set holdover duration limit", "Oscillator", "Set the duration threshold in seconds.", "seconds"),
    _preset(":LED:GPSL?", "GPS lock LED", "Diagnostics", "Read the front-panel GPS lock indicator."),
    _preset(":LED:HOLD?", "Holdover LED", "Diagnostics", "Read the front-panel holdover indicator."),
    _preset(":GPS:REF:VAL?", "GPS reference validity", "GPS", "Read whether the receiver has a valid GPS time and date."),
    _preset("*TST?", "Run receiver self test", "Diagnostics", "Run the roughly 40-second internal self test, which can disrupt timing and tracking."),
)
