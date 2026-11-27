"""Synthetic receiver readings for development without a serial device."""

from datetime import datetime, timezone
import math
from time import time

from .recovery import demo_incident_status
from .transport import Reply


class DemoReceiver:
    def __init__(self):
        self.holdover = False
        self.recovery_at = None
        self.settings = {}

    def snapshot(self, at, *, incident_at=None):
        clock = datetime.fromtimestamp(at, timezone.utc)
        if incident_at is not None:
            mode, ffom = demo_incident_status(at - incident_at)
        elif self.holdover:
            mode, ffom = "Holdover", 2
        elif self.recovery_at is not None and self.recovery_at <= at < self.recovery_at + 8:
            mode, ffom = "Recovery", 1
        elif self.recovery_at is not None and self.recovery_at <= at < self.recovery_at + 14:
            mode, ffom = "Locked", 1
        else:
            mode, ffom = "Locked", 0
        reference_valid = incident_at is None or mode != "Holdover"
        satellites = []
        for index, prn in enumerate((3, 7, 8, 11, 16, 19, 22, 27, 30)):
            angle = at / (1420 + index * 89) + index * 1.23
            elevation = round(40 + 44 * math.sin(angle))
            if elevation < 0:
                continue
            satellites.append({
                "prn": prn,
                "elevation": elevation,
                "azimuth": round((math.degrees(angle) + index * 74) % 360) % 360,
                "snr": round(30 + elevation / 5 + 3 * math.sin(at / 19 + index)) if reference_valid else None,
                "tracked": reference_valid and elevation >= 10,
                "acquiring": reference_valid and elevation < 10,
            })
        tracked = sorted((satellite for satellite in satellites if satellite["tracked"]),
                         key=lambda satellite: satellite["elevation"], reverse=True)
        for satellite in tracked[6:]:
            satellite["tracked"] = False
        phase = (2.4 * math.sin(at / 114) + 0.7 * math.sin(at / 17) + 0.3 * math.sin(at * 1.2))
        if mode == "Recovery":
            phase += 45 if incident_at is not None else 12
        efc = 26 + 0.3 * math.sin(at / 1931) + 0.1 * math.sin(at / 97)
        count = sum(satellite["tracked"] for satellite in satellites)
        discipline = {"Holdover": "Holdover", "Recovery": "Recovery", "Locked": "Locked to GPS"}[mode]
        info = {
            "identity": "HEWLETT-PACKARD,58503A,DEMO,1.00",
            "receiver_time": clock.isoformat(timespec="seconds"),
            "receiver_clock": clock.isoformat(timespec="seconds"),
            "receiver_time_raw": clock.strftime("%Y-%m-%d %H:%M:%S"),
            "time_valid": True,
            "position": {"latitude": 37.4017, "longitude": -122.143, "altitude_m": 15.4},
            "satellites": satellites,
            "mode": mode,
            "position_mode": "Hold",
            "discipline": discipline,
            "lock": mode == "Locked",
            "holdover": mode == "Holdover",
            "alarm_led": False,
            "outputs_valid": True,
            "reference_valid": reference_valid,
            "holdover_threshold_us": 1.0,
            "antenna_delay_ns": 68,
            "elevation_mask": 10,
            "efc_percent": round(efc, 5),
            "dac": round(524288 * (1 + efc / 100)),
            "predicted_uncertainty_us": round(1.3 + 0.28 * math.sin(at / 275), 3),
            "tracked_count": count,
            "untracked_count": len(satellites) - count,
            "visible_count": len(satellites),
            "tfom": 3 if ffom == 0 else 4,
            "ffom": ffom,
            "health": "Holdover active" if mode == "Holdover" else "Reference ready",
            "health_items": {key: "OK" for key in ("Self Test", "Int Pwr", "Oven Pwr", "OCXO", "EFC", "GPS Rcv")},
        }
        if reference_valid:
            info["phase_ns"] = round(phase, 2)
        if incident_at is None and mode == "Holdover":
            info["demo_holdover_reason"] = "manual (simulation)"
        info["status_raw"] = _status_report(info)
        return info

    def exchange(self, command, expect_response, timeout=None):
        info = self.snapshot(time())
        mnemonic, _, argument = command.strip().upper().lstrip(":").partition(" ")
        replies = {
            "*IDN?": info["identity"],
            "SYST:STAT?": info["status_raw"],
            "SYSTEM:STATUS?": info["status_raw"],
            "GPS:POS?": 'N,37,24,06.12,W,122,08,34.8,+15.4',
            "GPS:SAT:TRAC:COUNT?": str(info["tracked_count"]),
            "DIAG:ROSC:EFC:ABS?": str(info["dac"]),
            "DIAG:ROSC:EFC:REL?": f"{info['efc_percent']:+.5E}",
            "ROSC:HOLD:TUNC:PRED?": f"{info['predicted_uncertainty_us'] * 1e-6:+.3E}",
            "ROSC:HOLD:STAT?": "1" if self.holdover else "0",
            "SYST:ERR?": '+0,"No error"',
            "*TST?": "+0",
            "*OPC?": "+1",
        }
        if mnemonic in replies:
            return Reply(replies[mnemonic], "scpi>")
        if mnemonic in ("ROSC:HOLD:INIT", "ROSC:HOLD:INITIATE", "SYNC:HOLD:INIT", "SYNC:HOLD:INITIATE"):
            self.holdover = True
            self.recovery_at = None
        elif self.holdover and mnemonic in ("ROSC:HOLD:REC", "ROSC:HOLD:RECOVERY", "SYNC:HOLD:REC:INIT"):
            self.holdover = False
            self.recovery_at = time()
        if expect_response:
            return Reply(self.settings.get(mnemonic.rstrip("?"), "No simulated response for this query."))
        if argument:
            self.settings[mnemonic] = argument
        return Reply("Command accepted in demo mode.", "scpi>")

    def close(self):
        pass


def _status_report(info):
    satellites = "\n".join(
        f"  {sv['prn']:02d}  {sv['elevation']:>3}  {sv['azimuth']:>3}  {sv['snr'] if sv['snr'] is not None else '--':>3}"
        f"  {'Tracking' if sv['tracked'] else 'Visible'}"
        for sv in info["satellites"]
    )
    phase = info.get("phase_ns")
    phase_text = "--" if phase is None else f"{phase:+.2f} ns"
    return (
        f"HP 58503A   SIMULATED RECEIVER STATUS\n"
        f"UTC {info['receiver_time_raw']}\n\n"
        f"GPS RECEIVER                 REFERENCE OSCILLATOR\n"
        f"Mode: {info['position_mode']:<22} Discipline: {info['discipline']}\n"
        f"Tracked: {info['tracked_count']:<19}  TI: {phase_text}\n"
        f"Visible: {info['visible_count']:<19}  EFC: {info['efc_percent']:+.4f}%\n"
        f"{'':<28}FFOM {info['ffom']}   TFOM {info['tfom']}\n\n"
        f"PRN   EL   AZ   SS   STATUS\n{satellites}"
    )
