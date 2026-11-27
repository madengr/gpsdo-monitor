"""One-command-at-a-time RS-232 transport for the HP 58503A."""

from dataclasses import dataclass
import os
import re
import time


class LinkError(Exception):
    """The port could not be opened or has stopped working."""


class NoReply(Exception):
    """A query failed to return a complete reply in time."""


@dataclass(frozen=True)
class Reply:
    response: str
    prompt: str | None = None
    received_at: float | None = None
    timecode_window: tuple[float, float] | None = None

    @property
    def error_prompt(self):
        if self.prompt and self.prompt.upper().startswith("E"):
            return self.prompt
        return None


_PROMPT = rb"(?:scpi[ \t]*>|e[ \t]*[+-]?[0-9]+[ \t]*>)"
_END_PROMPT = re.compile(rb"(?:\A|[\r\n])[ \t]*(" + _PROMPT + rb")[ \t]*\Z", re.I)
_START_PROMPT = re.compile(rb"\A[ \r\n\t]*" + _PROMPT + rb"[ \r\n\t]*", re.I)
_TIMECODE_START = re.compile(rb'(?:\A|[\r\n>])[ \t]*"?(T)(?=2|\Z)')
_MAX_REPLY = 64 * 1024


def _unpack_reply(data, command, received_at=None, timecode_window=None):
    prompt_match = _END_PROMPT.search(data)
    prompt = None
    if prompt_match:
        prompt = prompt_match.group(1).decode("ascii")
        data = data[:prompt_match.start()]
    data = _START_PROMPT.sub(b"", data, count=1)
    lines = data.replace(b"\r\n", b"\n").replace(b"\r", b"\n").strip(b"\n").split(b"\n")
    if lines and lines[0].strip().lower() == command.encode("ascii").lower():
        lines = lines[1:]
    return Reply(b"\n".join(lines).decode("ascii", errors="replace").strip("\n"), prompt, received_at, timecode_window)


class SerialTransport:
    def __init__(self, port, baudrate, timeout):
        try:
            import serial
        except ImportError as exc:
            raise LinkError("Install pyserial to open a serial port.") from exc

        self.timeout = timeout
        self._prompt_mode = False
        try:
            self._port = serial.Serial(
                port=port,
                baudrate=baudrate,
                bytesize=serial.EIGHTBITS,
                parity=serial.PARITY_NONE,
                stopbits=serial.STOPBITS_ONE,
                timeout=0.05,
                write_timeout=1.0,
                xonxoff=False,
                rtscts=False,
                dsrdtr=False,
                exclusive=True if os.name != "nt" else None,
            )
        except (OSError, ValueError) as exc:
            raise LinkError(f"Could not open {port}. {exc}") from exc

    def exchange(self, command, expect_response, timeout=None):
        try:
            self._port.reset_input_buffer()
            timecode_sent = time.perf_counter() if command.upper() == ":PTIM:TCOD?" else None
            self._port.write(command.encode("ascii") + b"\r")
            return self._read_reply(command, expect_response, self.timeout if timeout is None else timeout, timecode_sent)
        except OSError as exc:
            raise LinkError(f"Serial communication failed. {exc}") from exc

    def _read_reply(self, command, expect_response, timeout, timecode_sent=None):
        deadline = time.monotonic() + (timeout if expect_response else min(timeout, 0.5))
        data = bytearray()
        received_at = None
        timecode_window = None
        last_byte = time.monotonic()
        while time.monotonic() < deadline:
            chunk = self._port.read(min(max(self._port.in_waiting, 1), 4096))
            if chunk:
                received_tick = time.perf_counter() if timecode_sent is not None and timecode_window is None else None
                if received_at is None:
                    received_at = time.time()
                last_byte = time.monotonic()
                previous_size = len(data)
                data.extend(chunk)
                if received_tick is not None:
                    marker = _TIMECODE_START.search(data)
                    if marker and marker.start(1) >= previous_size:
                        timecode_window = (timecode_sent, received_tick)
                if len(data) > _MAX_REPLY:
                    raise NoReply("The reply exceeded the receiver response buffer.")
                if _END_PROMPT.search(data):
                    reply = _unpack_reply(data, command, received_at, timecode_window)
                    if reply.response.strip() or reply.error_prompt or not expect_response:
                        self._prompt_mode = True
                        return reply
            elif not self._prompt_mode and data.endswith((b"\n", b"\r")) and time.monotonic() - last_byte >= 0.2:
                reply = _unpack_reply(data, command, received_at, timecode_window)
                if reply.response.strip():
                    return reply

        if expect_response:
            raise NoReply(f"No complete reply to {command} within {timeout:g} seconds.")
        return _unpack_reply(data, command, received_at, timecode_window)

    def close(self):
        self._port.close()


def available_ports():
    try:
        from serial.tools import list_ports
    except ImportError:
        return []
    try:
        return [{"device": port.device, "description": port.description} for port in sorted(list_ports.comports())]
    except OSError:
        return []
