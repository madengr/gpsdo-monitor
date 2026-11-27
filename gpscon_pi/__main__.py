"""Start the receiver monitor and HTTP dashboard."""

import argparse
import ipaddress
import logging
import os
from pathlib import Path
import signal
import sqlite3
import sys

from . import protocol
from .history import History
from .monitor import Monitor
from .network_time import DEFAULT_NTP_SERVER, NetworkTime
from .passes import GPSPassPredictor
from .web import DashboardServer


def main(argv=None):
    parser = argparse.ArgumentParser(description="HP 58503A GPSDO monitor and touchscreen dashboard")
    startup = parser.add_mutually_exclusive_group()
    startup.add_argument("--demo", action="store_true", help="start with a simulated receiver")
    startup.add_argument("--port", help="open this serial device at startup")
    parser.add_argument("--baudrate", type=int, choices=(1200, 2400, 9600, 19200), default=9600)
    parser.add_argument("--bind", default="127.0.0.1", help="IP address to listen on (default 127.0.0.1)")
    parser.add_argument("--http-port", type=int, default=8765, help="HTTP port (default 8765)")
    parser.add_argument("--timeout", type=float, default=5.0, help="serial query timeout in seconds (default 5)")
    parser.add_argument("--poll-scale", type=float, default=1.0, help="multiply default poll intervals by this factor")
    parser.add_argument("--retry-seconds", type=float, default=5.0, help="initial reconnect delay (default 5); use 0 to disable")
    parser.add_argument("--history", default=str(Path.home() / ".gpscon-pi" / "history.sqlite3"), help="SQLite history path")
    parser.add_argument("--no-history", action="store_true", help="keep history in memory for this run")
    parser.add_argument("--retention-days", type=int, default=30, help="number of days of samples to retain (default 30)")
    parser.add_argument("--ntp-server", default=DEFAULT_NTP_SERVER, help=f"NTP server for comparison (default {DEFAULT_NTP_SERVER})")
    parser.add_argument("--no-network-time", action="store_true", help="disable Internet time and serial timecode comparison")
    args = parser.parse_args(argv)
    try:
        bind = ipaddress.ip_address(args.bind)
    except ValueError:
        parser.error("--bind requires an IPv4 or IPv6 address")
    if not 1 <= args.http_port <= 65535:
        parser.error("--http-port must be between 1 and 65535")
    if not 0.1 <= args.timeout <= 60:
        parser.error("--timeout must be between 0.1 and 60 seconds")
    if not 0.25 <= args.poll_scale <= 60:
        parser.error("--poll-scale must be between 0.25 and 60")
    if not 0 <= args.retry_seconds <= 60:
        parser.error("--retry-seconds must be between 0 and 60")
    if not 1 <= args.retention_days <= 365:
        parser.error("--retention-days must be between 1 and 365")

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    default_port = args.port or ("COM1" if os.name == "nt" else "/dev/ttyUSB0")
    history_path = ":memory:" if args.no_history else args.history
    try:
        history = History(history_path, args.retention_days, (metric["key"] for metric in protocol.METRICS))
    except (OSError, sqlite3.Error) as exc:
        print(f"Could not open history storage. {exc}", file=sys.stderr)
        return 1

    def record_ntp(server, sample):
        try:
            history.record_ntp(server, sample)
        except sqlite3.Error:
            logging.exception("Could not save the NTP sample")

    token = os.environ.get("GPSCON_CONTROL_TOKEN")
    network_time = NetworkTime(None if args.no_network_time else args.ntp_server, on_sample=record_ntp)
    tle_cache = None if args.no_history else Path(history_path).expanduser().with_name("gps-ops-tle.json")
    pass_predictor = GPSPassPredictor(tle_cache)
    monitor = Monitor(history, default_port, args.baudrate, args.timeout, args.poll_scale, args.retry_seconds,
                      measure_timecode=bool(network_time.server))
    try:
        with DashboardServer(str(bind), args.http_port, monitor, token, network_time, pass_predictor) as server:
            network_time.start()
            if args.port or args.demo:
                monitor.connect(default_port, args.baudrate, args.demo)
            display_host = "127.0.0.1" if bind.is_unspecified and bind.version == 4 else str(bind)
            if bind.version == 6:
                display_host = "[::1]" if bind.is_unspecified else f"[{bind}]"
            print(f"GPSCON Pi dashboard http://{display_host}:{args.http_port}", flush=True)
            if not bind.is_loopback:
                mode = "token-protected controls" if token else "read-only"
                print(f"Listening on {bind} with {mode} for remote browsers.", flush=True)
            signal.signal(signal.SIGTERM, _interrupted)
            server.serve_forever()
    except KeyboardInterrupt:
        pass
    except OSError as exc:
        print(f"Could not start the web server. {exc}", file=sys.stderr)
        return 1
    finally:
        network_time.close()
        monitor.close()
        history.close()
    return 0


def _interrupted(signum, frame):
    raise KeyboardInterrupt


if __name__ == "__main__":
    sys.exit(main())
