"""Read-only NTPv4 measurements for the dashboard's internet UTC reference."""

from dataclasses import dataclass
import math
import secrets
import socket
import struct
import sys
from threading import Event, Lock, Thread
from time import get_clock_info, perf_counter_ns, time_ns


DEFAULT_NTP_SERVER = "time.nist.gov"
DEFAULT_NTP_INTERVAL = 64.0
_NTP_EPOCH = 2_208_988_800
_NTP_ERA = 1 << 32
_NS_PER_SECOND = 1_000_000_000
_HEADER = struct.Struct("!BBbbiI4sQQQQ")
_ASSUMED_DRIFT = 15e-6


def _wall_clock():
    info = get_clock_info("time")
    if sys.platform != "win32" or "Precise" in info.implementation:
        return time_ns, info.resolution

    # Python on Windows used the coarser GetSystemTimeAsFileTime before 3.13.
    from ctypes import POINTER, WinDLL, byref
    from ctypes.wintypes import FILETIME

    try:
        precise_time = WinDLL("kernel32").GetSystemTimePreciseAsFileTime
    except (AttributeError, OSError):
        return time_ns, max(info.resolution, 0.015625)
    precise_time.argtypes = [POINTER(FILETIME)]
    precise_time.restype = None

    def read_file_time_ns():
        result = FILETIME()
        precise_time(byref(result))
        ticks = (result.dwHighDateTime << 32) | result.dwLowDateTime
        return (ticks - 116_444_736_000_000_000) * 100

    return read_file_time_ns, 1e-6


host_time_ns, _HOST_PRECISION = _wall_clock()


class NTPError(Exception):
    def __init__(self, message, address=None, retry_after=None, denied=False):
        super().__init__(message)
        self.address = address
        self.retry_after = retry_after
        self.denied = denied


@dataclass(frozen=True)
class NTPSample:
    address: str
    received_ns: int
    received_tick_ns: int
    offset_s: float
    delay_s: float
    stratum: int
    uncertainty_s: float
    reference_id: str
    leap: int


def _ntp_timestamp(unix_ns):
    unix_s, fraction_ns = divmod(unix_ns, _NS_PER_SECOND)
    seconds = (unix_s + _NTP_EPOCH) % _NTP_ERA
    fraction = fraction_ns * _NTP_ERA // _NS_PER_SECOND
    return (seconds << 32) | fraction


def _unix_ns(stamp, near_ns):
    seconds, fraction = divmod(stamp, _NTP_ERA)
    near_ntp_s = near_ns // _NS_PER_SECOND + _NTP_EPOCH
    era = (near_ntp_s - seconds + _NTP_ERA // 2) // _NTP_ERA
    unix_s = seconds + era * _NTP_ERA - _NTP_EPOCH
    return unix_s * _NS_PER_SECOND + (fraction * _NS_PER_SECOND + _NTP_ERA // 2) // _NTP_ERA


def _decode_reply(packet, origin, sent_ns, received_ns, received_tick_ns, address):
    if len(packet) < _HEADER.size:
        raise NTPError("The NTP response was shorter than its header.", address)
    (
        flags, stratum, poll, precision, root_delay, root_dispersion,
        ref_id, _, copied_origin, receive, transmit,
    ) = _HEADER.unpack_from(packet)
    version = (flags >> 3) & 7
    mode = flags & 7
    leap = flags >> 6
    if version not in (3, 4) or mode != 4:
        raise NTPError("The packet was not an NTP server response.", address)
    if copied_origin == 0 or copied_origin != origin:
        raise NTPError("The NTP response did not match the request timestamp.", address)
    if stratum == 0:
        code = ref_id.decode("ascii", errors="replace").strip("\x00 ")
        if code == "RATE":
            retry_after = 2 ** min(max(poll, 6), 13)
            raise NTPError("The NTP server requested a slower polling rate.", address, retry_after=retry_after)
        if code in {"DENY", "RSTR"}:
            raise NTPError(f"The NTP server refused this client ({code}).", address, denied=True)
        raise NTPError("The NTP server returned a stratum-zero response.", address)
    if leap == 3 or not 1 <= stratum <= 15:
        raise NTPError("The NTP server reported an unsynchronized clock.", address)
    if receive == 0 or transmit == 0:
        raise NTPError("The NTP response was missing a server timestamp.", address)

    server_receive_ns = _unix_ns(receive, sent_ns)
    server_transmit_ns = _unix_ns(transmit, server_receive_ns)
    server_elapsed_ns = server_transmit_ns - server_receive_ns
    round_trip_ns = received_ns - sent_ns - server_elapsed_ns
    server_precision = 2.0 ** precision
    if server_elapsed_ns < 0 or round_trip_ns / _NS_PER_SECOND < -max(0.001, server_precision + _HOST_PRECISION):
        raise NTPError("The NTP response had inconsistent timing fields.", address)

    offset = ((server_receive_ns - sent_ns) + (server_transmit_ns - received_ns)) / (2 * _NS_PER_SECOND)
    delay = max(0, round_trip_ns) / _NS_PER_SECOND
    uncertainty = (delay + max(0, root_delay) / 65536) / 2 + root_dispersion / 65536 + server_precision + _HOST_PRECISION
    reference = ref_id.rstrip(b"\x00 ")
    if stratum == 1 and reference and all(32 <= b <= 126 for b in reference):
        reference_id = reference.decode("ascii")
    else:
        reference_id = ref_id.hex().upper()
    return NTPSample(address, received_ns, received_tick_ns, offset, delay, stratum, uncertainty, reference_id, leap)


def _query(server, timeout, attempt, interval, stop=None):
    try:
        candidates = socket.getaddrinfo(server, 123, type=socket.SOCK_DGRAM)
    except socket.gaierror as exc:
        raise NTPError(f"Could not resolve NTP server {server}. {exc}") from exc
    if not candidates:
        raise NTPError(f"No address was returned for NTP server {server}.")
    if stop is not None and stop.is_set():
        raise NTPError("NTP polling stopped.")
    family, kind, protocol, _, destination = candidates[attempt % len(candidates)]
    address = destination[0]
    poll = math.ceil(math.log2(interval))
    precision = math.floor(math.log2(_HOST_PRECISION))
    packet = bytearray(_HEADER.pack(0x23, 0, poll, precision, 0, 0, b"\0" * 4, 0, 0, 0, 0))
    stamp_mask = (1 << 10) - 1
    nonce = secrets.randbits(10)
    try:
        # A connected UDP socket uses an ephemeral local port and only accepts this peer.
        with socket.socket(family, kind, protocol) as peer:
            peer.settimeout(timeout)
            peer.connect(destination)
            send_tick = perf_counter_ns()
            sent_ns = host_time_ns()
            origin = (_ntp_timestamp(sent_ns) & ~stamp_mask) | nonce
            struct.pack_into("!Q", packet, 40, origin)
            peer.send(packet)
            response = peer.recv(4096)
            received_ns = host_time_ns()
            received_tick = perf_counter_ns()
    except TimeoutError as exc:
        raise NTPError(f"No NTP reply from {address} on UDP 123 within {timeout:g} seconds.", address) from exc
    except OSError as exc:
        raise NTPError(f"NTP query to {address} failed. {exc}", address) from exc

    elapsed_ns = received_ns - sent_ns
    monotonic_elapsed_ns = received_tick - send_tick
    if elapsed_ns < 0 or abs(elapsed_ns - monotonic_elapsed_ns) > max(0.005, 4 * _HOST_PRECISION) * _NS_PER_SECOND:
        raise NTPError("The host clock changed during the NTP measurement.", address)
    return _decode_reply(response, origin, sent_ns, received_ns, received_tick, address)


class NetworkTime:
    """Poll one NTP server in a background thread without steering the host clock."""

    def __init__(self, server=DEFAULT_NTP_SERVER, interval=DEFAULT_NTP_INTERVAL, timeout=3.0, *, on_sample=None):
        if not 4 <= interval <= 7200 or not 0 < timeout <= 10:
            raise ValueError("Use an NTP poll interval of 4 to 7200 seconds and a timeout above zero up to 10 seconds.")
        self.server = server
        self.interval = interval
        self.timeout = timeout
        self._on_sample = on_sample
        self._lock = Lock()
        self._stop = Event()
        self._thread = None
        self._status = "waiting" if server else "disabled"
        self._sample = None
        self._error = None
        self._address = None
        self._cadence = interval

    def start(self):
        with self._lock:
            if self.server and self._thread is None and not self._stop.is_set():
                self._thread = Thread(target=self._run, name="network-time", daemon=True)
                self._thread.start()

    def close(self):
        self._stop.set()
        with self._lock:
            self._status = "disabled"
            self._error = None
            worker = self._thread
        if worker is not None:
            worker.join(timeout=0.25)

    def snapshot(self):
        with self._lock:
            status, sample, error, address, cadence = self._status, self._sample, self._error, self._address, self._cadence
        now = perf_counter_ns()
        max_age = 2 * cadence + self.timeout
        age = max(0, now - sample.received_tick_ns) / _NS_PER_SECOND if sample else None
        if status == "ready" and age > max_age:
            status = "error"
            error = "The last NTP sample is stale."
        sampled_at = sample.received_ns / _NS_PER_SECOND if sample else None
        utc_at_sample = sampled_at + sample.offset_s if sample else None
        return {
            "server": self.server,
            "address": sample.address if sample else address,
            "status": status,
            "error": error,
            "sampled_at": sampled_at,
            "age_s": age,
            "max_age_s": max_age,
            "utc_at_sample": utc_at_sample,
            "utc_now": utc_at_sample + age if sample else None,
            "monotonic_now": now / _NS_PER_SECOND,
            "offset_s": sample.offset_s if sample else None,
            "delay_s": sample.delay_s if sample else None,
            "uncertainty_s": sample.uncertainty_s + _ASSUMED_DRIFT * age if sample else None,
            "stratum": sample.stratum if sample else None,
            "reference_id": sample.reference_id if sample else None,
            "leap": sample.leap if sample else None,
            "poll_interval_s": cadence,
        }

    def _run(self):
        attempt = 0
        cadence = self.interval
        while not self._stop.is_set():
            with self._lock:
                if self._sample is None and self._status != "disabled":
                    self._status = "syncing"
            try:
                sample = _query(self.server, self.timeout, attempt, cadence, self._stop)
            except NTPError as exc:
                with self._lock:
                    if self._stop.is_set():
                        return
                    self._status = "error"
                    self._error = str(exc)
                    self._address = exc.address
                    if exc.retry_after is not None:
                        cadence = max(exc.retry_after, min(cadence * 2, 7200))
                        self._cadence = cadence
                if exc.denied:
                    return
                attempt += 1
            else:
                with self._lock:
                    if self._stop.is_set():
                        return
                    self._sample = sample
                    self._status = "ready"
                    self._error = None
                    if self._on_sample is not None:
                        self._on_sample(self.server, sample)
            self._stop.wait(cadence)
