"""Serve the same dashboard and data API to the kiosk and LAN browsers."""

import csv
from datetime import datetime, timezone
import hmac
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import ipaddress
import json
import math
import mimetypes
from pathlib import Path
import socket
from time import time
from urllib.parse import parse_qs, unquote, urlsplit

from . import protocol
from .monitor import MonitorError
from .time_comparison import compare_time
from .time_scales import build_time_scales
from .transport import available_ports


_STATIC = Path(__file__).with_name("static").resolve()
_METRIC_KEYS = tuple(entry["key"] for entry in protocol.METRICS)
_HISTORY_ROUTES = {
    "/api/history", "/api/history.csv", "/api/sky-history", "/api/signal-history", "/api/signal-history.csv",
    "/api/antenna-heatmap", "/api/ntp-history", "/api/ntp-history.csv",
}


def _is_loopback(host):
    if host == "localhost":
        return True
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return False
    return address.is_loopback


class DashboardServer(ThreadingHTTPServer):
    def __init__(self, bind, port, monitor, token, network_time=None, pass_predictor=None):
        address = ipaddress.ip_address(bind)
        self.address_family = socket.AF_INET6 if address.version == 6 else socket.AF_INET
        self.monitor = monitor
        self.token = token
        self.network_time = network_time
        self.pass_predictor = pass_predictor
        self.loopback_only = address.is_loopback
        self.local_names = {"localhost", socket.gethostname().lower(), socket.getfqdn().lower()}
        super().__init__((bind, port), DashboardHandler)


class APIError(Exception):
    def __init__(self, status, message, code=None):
        super().__init__(message)
        self.status = status
        self.code = code

    def payload(self):
        error = {"error": str(self)}
        if self.code is not None:
            error["code"] = self.code
        return error


class DashboardHandler(BaseHTTPRequestHandler):
    server_version = "GPSCON-Pi"
    sys_version = ""

    def setup(self):
        self.request.settimeout(15)
        super().setup()

    def do_GET(self):
        try:
            self._check_host()
            request = urlsplit(self.path)
            monitor = self.server.monitor
            if request.path == "/api/state":
                result = monitor.snapshot()
                local = self._local_client()
                result["control"] = {"available": local or bool(self.server.token), "token_required": not local and bool(self.server.token)}
                result["server_time"] = time()
                if self.server.network_time is not None:
                    network = self.server.network_time.snapshot()
                    result["time_comparison"] = compare_time(result, network)
                    network.pop("monotonic_now")
                    result["network_time"] = network
                result["time_scales"] = build_time_scales(result)
                result["latest"].pop("timecode_window", None)
                result["field_times"].pop("timecode_window", None)
            elif request.path == "/api/ports":
                result = {"ports": available_ports(), "default_port": monitor.default_port, "baudrate": monitor.baudrate}
            elif request.path == "/api/commands":
                result = {"commands": protocol.COMMANDS, "metrics": protocol.METRICS}
            elif request.path == "/api/passes":
                result = self._passes(request)
            elif request.path in _HISTORY_ROUTES:
                result = self._history(request)
                if result is None:
                    return
            elif request.path.startswith("/api/"):
                raise APIError(HTTPStatus.NOT_FOUND, "Unknown API route.")
            else:
                self._asset(request.path)
                return
            self._json(HTTPStatus.OK, result)
        except APIError as exc:
            self._json(exc.status, exc.payload())
        except ValueError:
            self._json(HTTPStatus.BAD_REQUEST, {"error": "Invalid request URL."})
        except (BrokenPipeError, ConnectionResetError, TimeoutError):
            return

    def do_POST(self):
        try:
            self._check_host()
            self._check_control()
            body = self._json_body()
            monitor = self.server.monitor
            path = urlsplit(self.path).path
            if path == "/api/connect":
                demo = body.get("demo", False)
                port = body.get("port") or monitor.default_port
                baudrate = body.get("baudrate", monitor.baudrate)
                if type(demo) is not bool or type(baudrate) is not int or baudrate not in {1200, 2400, 9600, 19200}:
                    raise ValueError("Use baud rate 1200, 2400, 9600 or 19200.")
                if not isinstance(port, str) or not 1 <= len(port.strip()) <= 512 or not port.isprintable():
                    raise ValueError("Enter a serial port name.")
                monitor.connect(port.strip(), baudrate, demo)
                self._json(HTTPStatus.ACCEPTED, {"connection": monitor.snapshot()["connection"]})
            elif path == "/api/disconnect":
                monitor.disconnect()
                self._json(HTTPStatus.ACCEPTED, {"connection": monitor.snapshot()["connection"]})
            elif path == "/api/poll":
                monitor.refresh()
                self._json(HTTPStatus.ACCEPTED, {"refresh": True})
            elif path == "/api/command":
                command = protocol.validate_command(body.get("command"))
                if protocol.command_requires_confirmation(command) and body.get("confirm") is not True:
                    raise APIError(HTTPStatus.CONFLICT, "Confirm this command before sending it to the receiver.", "confirmation_required")
                expect_response = protocol.classify_command(command) or body.get("expect_response") is True
                future = monitor.command(command, expect_response)
                try:
                    result = future.result(timeout=monitor.command_timeout(command) + monitor.timeout + 3)
                except TimeoutError as exc:
                    if future.cancel():
                        raise APIError(HTTPStatus.GATEWAY_TIMEOUT, "The queued command expired before it was sent.") from exc
                    raise APIError(HTTPStatus.GATEWAY_TIMEOUT, "The command started but no result is available. Check the receiver log before retrying.") from exc
                self._json(HTTPStatus.OK, result)
            else:
                raise APIError(HTTPStatus.NOT_FOUND, "Unknown API route.")
        except APIError as exc:
            self._json(exc.status, exc.payload())
        except MonitorError as exc:
            self._json(HTTPStatus.CONFLICT, {"error": str(exc)})
        except ValueError as exc:
            self._json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
        except (BrokenPipeError, ConnectionResetError, TimeoutError):
            return

    def _check_host(self):
        value = self.headers.get("Host", "")
        try:
            host = urlsplit(f"//{value}")
            valid = bool(host.hostname and not (host.username or host.password or host.path or host.query or host.fragment))
            if host.port is not None and host.port <= 0:
                valid = False
        except ValueError:
            valid = False
        if valid:
            if self.server.loopback_only and _is_loopback(host.hostname):
                return
            if not self.server.loopback_only:
                if host.hostname in self.server.local_names or host.hostname == f"{socket.gethostname().lower()}.local":
                    return
                try:
                    ipaddress.ip_address(host.hostname)
                except ValueError:
                    pass
                else:
                    return
        raise APIError(HTTPStatus.FORBIDDEN, "Open the dashboard using the server's IP address or local hostname.")

    def _local_client(self):
        return _is_loopback(self.client_address[0]) and _is_loopback(urlsplit(f"//{self.headers['Host']}").hostname)

    def _check_control(self):
        origin = self.headers.get("Origin")
        if origin and origin.lower() != f"http://{self.headers['Host'].lower()}":
            raise APIError(HTTPStatus.FORBIDDEN, "Send controls from the dashboard's own address.")
        if self._local_client():
            return
        token = self.server.token
        if not token:
            raise APIError(HTTPStatus.FORBIDDEN, "Remote access is read-only on this server.")
        supplied = self.headers.get("X-Control-Token", "")
        if not hmac.compare_digest(token.encode("utf-8"), supplied.encode("utf-8")):
            raise APIError(HTTPStatus.UNAUTHORIZED, "Enter the remote control token.")

    def _json_body(self):
        if self.headers.get_content_type() != "application/json":
            raise APIError(HTTPStatus.UNSUPPORTED_MEDIA_TYPE, "Use an application/json request body.")
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError as exc:
            raise APIError(HTTPStatus.BAD_REQUEST, "Invalid request length.") from exc
        if not 1 <= length <= 8192:
            raise APIError(HTTPStatus.BAD_REQUEST, "Send a JSON object of at most 8192 bytes.")
        try:
            body = json.loads(self.rfile.read(length))
        except (UnicodeError, json.JSONDecodeError) as exc:
            raise APIError(HTTPStatus.BAD_REQUEST, "Invalid JSON request body.") from exc
        if not isinstance(body, dict):
            raise APIError(HTTPStatus.BAD_REQUEST, "Send a JSON object.")
        return body

    def _passes(self, request):
        query = parse_qs(request.query, keep_blank_values=True)
        try:
            hours = int(query.get("hours", ["24"])[0])
        except ValueError as exc:
            raise APIError(HTTPStatus.BAD_REQUEST, "Enter the prediction window in whole hours.") from exc
        if not 1 <= hours <= 24:
            raise APIError(HTTPStatus.BAD_REQUEST, "Choose a prediction window from 1 to 24 hours.")
        predictor = self.server.pass_predictor
        if predictor is None:
            return {"status": "unavailable", "reason": "GPS pass predictions are unavailable.", "passes": []}
        state = self.server.monitor.snapshot()
        latest = state["latest"]
        position = latest.get("position") or {}
        latitude, longitude = position.get("latitude"), position.get("longitude")
        if latitude is None or longitude is None:
            return {"status": "waiting", "reason": "A receiver position is needed to predict GPS passes.", "passes": []}
        elevation_mask = latest.get("elevation_mask")
        mask_is_default = elevation_mask is None
        if elevation_mask is None:
            elevation_mask = 10
        result = predictor.predict(latitude, longitude, position.get("altitude_m") or 0.0, elevation_mask, hours=hours)
        return {**result, "demo": bool(state["connection"].get("demo")), "mask_is_default": mask_is_default}

    def _history(self, request):
        monitor = self.server.monitor
        query = parse_qs(request.query, keep_blank_values=True)
        try:
            hours = float(query.get("hours", ["1"])[0])
        except ValueError as exc:
            raise APIError(HTTPStatus.BAD_REQUEST, "Enter the history range in hours.") from exc
        if not math.isfinite(hours) or not 1 / 60 <= hours <= 24 * 365:
            raise APIError(HTTPStatus.BAD_REQUEST, "Choose a history range from 1 minute to 365 days.")
        demo = monitor.demo
        if request.path in {"/api/ntp-history", "/api/ntp-history.csv"}:
            return self._ntp_history(request.path, monitor.history, hours)
        if request.path == "/api/sky-history":
            return {"samples": monitor.history.sky(demo, hours)}
        if request.path == "/api/antenna-heatmap":
            if hours > 30 * 24:
                raise APIError(HTTPStatus.BAD_REQUEST, "Choose a heat map range up to 30 days.")
            return monitor.history.heatmap(demo, hours, self._history_prn(query))
        if request.path in {"/api/signal-history", "/api/signal-history.csv"}:
            return self._signal_history(request.path, monitor, demo, hours, query)
        metric = query.get("metric", [None])[0]
        if metric is not None and metric not in _METRIC_KEYS:
            raise APIError(HTTPStatus.BAD_REQUEST, "Unknown history metric.")
        metrics = _METRIC_KEYS if metric is None else (metric,)
        if request.path.endswith(".csv"):
            self._csv(monitor.history.raw_rows(demo, metrics, hours), demo)
            return None
        phase_alpha = None
        if "phase_alpha" in query:
            try:
                phase_alpha = float(query["phase_alpha"][0])
            except ValueError as exc:
                raise APIError(HTTPStatus.BAD_REQUEST, "Enter a numeric phase filter smoothing factor.") from exc
            if not 0 < phase_alpha <= 1:
                raise APIError(HTTPStatus.BAD_REQUEST, "Choose a phase filter smoothing factor above zero and at most one.")
        history, stats, start, end = monitor.history.series(demo, metrics, hours, phase_alpha)
        result = {"stats": stats, "start": start, "end": end, "recovery": monitor.history.recovery(demo, start, end)}
        if metric is not None:
            result.update(metric=metric, points=history[metric])
            if "phase_filtered" in history:
                result["filtered_points"] = history["phase_filtered"]
        else:
            result["series"] = history
        return result

    def _signal_history(self, path, monitor, demo, hours, query):
        prn = self._history_prn(query)
        if path.endswith(".csv"):
            if prn is None:
                raise APIError(HTTPStatus.BAD_REQUEST, "Choose a satellite PRN to export.")
            self._csv(monitor.history.raw_signal_rows(demo, hours, prn), demo, f"prn-{prn}-signal-history")
            return None
        result = monitor.history.signal(demo, hours, prn)
        result["recovery"] = monitor.history.recovery(demo, result["start"], result["end"])
        return result

    @staticmethod
    def _history_prn(query):
        if "prn" not in query:
            return None
        value = query["prn"][0]
        if not value.isascii() or not value.isdecimal() or len(value) > 2 or not 1 <= int(value) <= 99:
            raise APIError(HTTPStatus.BAD_REQUEST, "Enter a satellite PRN from 1 to 99.")
        return int(value)

    def _ntp_history(self, path, history, hours):
        network = self.server.network_time
        server = network.server if network is not None else None
        if path.endswith(".csv"):
            self._csv(history.raw_ntp_rows(server, hours), False, "history", source="ntp")
            return None
        result = history.ntp(server, hours)
        result["poll_interval_s"] = network.snapshot()["poll_interval_s"] if server else None
        return result

    def _asset(self, path):
        asset = (_STATIC / unquote(path.lstrip("/"))).resolve() if path != "/" else _STATIC / "index.html"
        if not asset.is_relative_to(_STATIC) or not asset.is_file():
            raise APIError(HTTPStatus.NOT_FOUND, "File not found.")
        try:
            body = asset.read_bytes()
        except OSError as exc:
            raise APIError(HTTPStatus.NOT_FOUND, "File could not be read.") from exc
        kind = mimetypes.guess_type(asset.name)[0] or "application/octet-stream"
        self._headers(HTTPStatus.OK, kind, len(body))
        self.wfile.write(body)

    def _csv(self, rows, demo, name="history", *, source=None):
        source = source or ("demo" if demo else "receiver")
        filename = f"gpscon-{source}-{name}.csv"
        self._headers(HTTPStatus.OK, "text/csv; charset=utf-8", disposition=f'attachment; filename="{filename}"')
        buffer = io.StringIO(newline="")
        writer = csv.writer(buffer)
        writer.writerow(("timestamp_utc", "epoch_seconds", "metric", "value"))
        for at, metric, value in rows:
            timestamp = datetime.fromtimestamp(at, timezone.utc).isoformat(timespec="milliseconds")
            writer.writerow((timestamp, at, metric, value))
            if buffer.tell() >= 32768:
                self.wfile.write(buffer.getvalue().encode("utf-8"))
                buffer.seek(0)
                buffer.truncate()
        self.wfile.write(buffer.getvalue().encode("utf-8"))

    def _json(self, status, value):
        data = json.dumps(value, allow_nan=False, separators=(",", ":")).encode("utf-8")
        self._headers(status, "application/json; charset=utf-8", len(data))
        self.wfile.write(data)

    def _headers(self, status, kind, length=None, disposition=None):
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        if length is not None:
            self.send_header("Content-Length", str(length))
        if disposition is not None:
            self.send_header("Content-Disposition", disposition)
        self.end_headers()

    def log_message(self, format, *args):
        # The dashboard polls every second. Avoid a console line for each refresh.
        pass
