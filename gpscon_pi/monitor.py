"""Serialize polls and operator commands through a single receiver worker."""

from collections import deque
from concurrent.futures import Future
from functools import partial
import logging
import re
import sqlite3
from threading import Condition, Thread
from time import monotonic, time

from . import protocol
from .demo import DemoReceiver
from .recovery import RecoveryTimeline, annotate_holdover, demo_events, demo_incident_at
from .transport import LinkError, NoReply, SerialTransport


_LOG = logging.getLogger(__name__)
_LONG_TEST = re.compile(r"(?:^|;)\s*(?:\*TST|:?DIAG(?:NOSTIC)?:TEST)\?")
_LONG_LOG = re.compile(r"(?:^|;)\s*:?DIAG(?:NOSTIC)?:LOG:READ:ALL\?")


class MonitorError(Exception):
    """An operation does not match the current connection state."""


class Monitor:
    def __init__(self, history, default_port, baudrate, timeout, poll_scale, retry_seconds, *, measure_timecode=False):
        self.history = history
        self.default_port = default_port
        self.baudrate = baudrate
        self.timeout = timeout
        self.poll_scale = poll_scale
        self.retry_seconds = retry_seconds
        self._polls = protocol.POLLS + (protocol.TIME_POLLS if measure_timecode else ())
        self._status_interval = next((poll.interval for poll in self._polls if poll.key == "status"), 4) * poll_scale
        self._recovery = RecoveryTimeline()
        self._condition = Condition()
        self._connection = _connection_state("disconnected", default_port, baudrate, False)
        self._latest = {}
        self._field_times = {}
        self._updated_at = None
        self._status_completed_at = None
        self._poll_errors = {}
        self._log = deque(maxlen=80)
        self._tasks = deque()
        self._manual_pending = False
        self._refresh_pending = False
        self._retry_deadline = None
        self._retry_delay = retry_seconds
        self._connect_settings = None
        self._stopping = False
        self._transport = None
        self._schedule = []
        self._unanswered = 0
        self._thread = Thread(target=self._run, name="receiver-worker")
        self._thread.start()

    def connect(self, port, baudrate, demo):
        with self._condition:
            if self._connection["status"] not in {"disconnected", "error"}:
                raise MonitorError("Disconnect the current receiver first.")
            self._connection = _connection_state("connecting", None if demo else port, baudrate, demo)
            self._latest.clear()
            self._field_times.clear()
            self._poll_errors.clear()
            self._log.clear()
            self._updated_at = None
            self._status_completed_at = None
            self._retry_deadline = None
            self._retry_delay = self.retry_seconds
            self._connect_settings = (port, baudrate, demo)
            self._tasks.append(("connect", self._connect_settings))
            self._condition.notify()

    def disconnect(self):
        with self._condition:
            if self._connection["status"] in {"disconnected", "disconnecting"}:
                return
            self._connection.update(status="disconnecting", error=None, retry_at=None)
            self._retry_deadline = None
            self._tasks.append(("disconnect", ()))
            self._condition.notify()

    def command(self, command, expect_response):
        with self._condition:
            if self._connection["status"] != "connected":
                raise MonitorError("Connect the receiver before sending a command.")
            if self._manual_pending:
                raise MonitorError("A receiver command is already in progress.")
            self._manual_pending = True
            future = Future()
            self._tasks.append(("command", (command, expect_response, future)))
            self._condition.notify()
            return future

    def command_timeout(self, command):
        command = command.upper()
        if _LONG_TEST.search(command):
            return max(self.timeout, 60)
        if _LONG_LOG.search(command):
            return max(self.timeout, 30)
        return self.timeout

    def refresh(self):
        with self._condition:
            if self._connection["status"] != "connected":
                raise MonitorError("Connect the receiver before refreshing telemetry.")
            if not self._refresh_pending:
                self._refresh_pending = True
                self._tasks.append(("refresh", ()))
                self._condition.notify()

    def snapshot(self):
        with self._condition:
            status_interval = max(0.25, self.poll_scale) if self._connection["demo"] else self._status_interval
            return {
                "connection": self._connection.copy(),
                "latest": self._latest.copy(),
                "updated_at": self._updated_at,
                "status_poll": {
                    "completed_at": self._status_completed_at,
                    # Allow a full serial reply and the browser's snapshot refresh.
                    "max_age_s": status_interval + self.timeout + 2,
                },
                "field_times": self._field_times.copy(),
                "poll_errors": self._poll_errors.copy(),
                "log": list(self._log),
            }

    @property
    def demo(self):
        with self._condition:
            return self._connection["demo"]

    def close(self):
        with self._condition:
            self._stopping = True
            self._condition.notify()
        self._thread.join()

    def _run(self):
        try:
            while True:
                with self._condition:
                    while not self._stopping and not self._tasks:
                        if self._retry_deadline is not None:
                            delay = self._retry_deadline - monotonic()
                            if delay <= 0:
                                self._retry_deadline = None
                                self._connection.update(status="connecting", retry_at=None)
                                self._tasks.append(("connect", self._connect_settings))
                                break
                            self._condition.wait(delay)
                            continue
                        if self._connection["status"] != "connected" or not self._schedule:
                            self._condition.wait()
                            continue
                        due, poll = min(self._schedule, key=lambda item: item[0])
                        delay = due - monotonic()
                        if delay <= 0:
                            self._schedule.remove((due, poll))
                            self._tasks.append(("poll", (poll,)))
                            break
                        self._condition.wait(delay)
                    if self._stopping:
                        return
                    action, arguments = self._tasks.popleft()
                if action == "connect":
                    self._open(*arguments)
                elif action == "disconnect":
                    self._disconnect()
                elif action == "command":
                    self._manual(*arguments)
                elif action == "refresh":
                    self._refresh()
                else:
                    self._poll(*arguments)
        finally:
            self._interrupt_recovery("Monitor stopped.")
            self._close_port()

    def _open(self, port, baudrate, demo):
        with self._condition:
            if self._connection["status"] != "connecting":
                return
        try:
            self._transport = DemoReceiver() if demo else SerialTransport(port, baudrate, self.timeout)
            reply = self._transport.exchange("*IDN?", True)
            self._note_prompt(reply)
            if not reply.response.strip():
                detail = reply.error_prompt or "empty response"
                self._link_failed(f"No instrument identity was received ({detail}).")
                return
            if "58503A" not in reply.response.upper():
                self._link_failed(f"The serial device did not identify as an HP 58503A ({reply.response[:160]}).", retry=False)
                return
        except (LinkError, NoReply) as exc:
            self._link_failed(str(exc))
            return
        with self._condition:
            if self._connection["status"] != "connecting":
                return
            self._connection.update(status="connected", error=None, retry_at=None)
            self._status_completed_at = None
            self._retry_delay = self.retry_seconds
        self._unanswered = 0
        try:
            self.history.close_open_recovery(demo)
        except sqlite3.Error:
            _LOG.exception("Could not close previous recovery events")
        if demo:
            now = time()
            try:
                self.history.seed_demo(partial(self._transport.snapshot, incident_at=demo_incident_at(now)))
                self.history.record_recovery(True, demo_events(now, self._transport.snapshot))
            except sqlite3.Error:
                _LOG.exception("Could not seed demo history")
            self._update(self._transport.snapshot(time()))
            self._schedule = [(monotonic() + 1, None)]
        else:
            self._update({"identity": reply.response})
            now = monotonic()
            self._schedule = [
                (now + (poll.interval * self.poll_scale if poll.command.upper() == "*IDN?" else index * 0.05), poll)
                for index, poll in enumerate(self._polls)
            ]

    def _disconnect(self):
        self._interrupt_recovery("Monitor disconnected.")
        self._close_port()
        with self._condition:
            self._connection.update(status="disconnected", error=None, retry_at=None)

    def _refresh(self):
        with self._condition:
            self._refresh_pending = False
            if self._connection["status"] != "connected":
                return
        now = monotonic()
        self._schedule = [(now if poll is None or poll.key == "status" else due, poll) for due, poll in self._schedule]

    def _close_port(self):
        if self._transport is not None:
            try:
                self._transport.close()
            except OSError:
                _LOG.exception("Could not close serial port")
            self._transport = None
        self._schedule.clear()

    def _link_failed(self, message, retry=True):
        self._interrupt_recovery(message)
        self._close_port()
        with self._condition:
            if self._connection["status"] != "disconnecting":
                retry_at = None
                if retry and self.retry_seconds and not self._connection["demo"]:
                    self._retry_deadline = monotonic() + self._retry_delay
                    retry_at = time() + self._retry_delay
                    self._retry_delay = min(self._retry_delay * 2, 60)
                self._connection.update(status="error", error=message, retry_at=retry_at)
        self._log_event("Connection", "", message, "system")

    def _poll(self, poll):
        if poll is None:
            self._update(self._transport.snapshot(time()))
            self._schedule.append((monotonic() + max(0.25, self.poll_scale), None))
            return
        try:
            reply = self._transport.exchange(poll.command, True)
            self._note_prompt(reply)
            self._unanswered = 0
            if not reply.response.strip():
                raise ValueError(_prompt_message(reply) or "Empty reply.")
            fields = poll.parse(reply.response)
            if not fields:
                raise ValueError("The receiver reply did not match the expected format.")
            if poll.key == "timecode":
                fields["timecode_window"] = reply.timecode_window
            self._update(fields, reply.received_at, poll.key)
        except LinkError as exc:
            self._link_failed(str(exc))
            return
        except NoReply as exc:
            self._unanswered += 1
            self._poll_failed(poll, str(exc))
            if self._unanswered >= 3:
                self._link_failed("The receiver stopped responding to serial queries.")
                return
        except (ValueError, TypeError) as exc:
            self._poll_failed(poll, str(exc))
        self._schedule.append((monotonic() + poll.interval * self.poll_scale, poll))

    def _poll_failed(self, poll, message):
        with self._condition:
            previous = self._poll_errors.get(poll.key)
            self._poll_errors[poll.key] = message
        if previous != message:
            self._log_event(poll.command, "", message, "system")
        if poll.key == "status":
            self._interrupt_recovery(f"Receiver status unavailable. {message}")

    def _manual(self, command, expect_response, future):
        if not future.set_running_or_notify_cancel():
            with self._condition:
                self._manual_pending = False
            return
        response = ""
        error = None
        warning = None
        prompt = None
        try:
            with self._condition:
                if self._connection["status"] != "connected":
                    raise MonitorError("The receiver disconnected before the command could run.")
            reply = self._transport.exchange(command, expect_response, self.command_timeout(command))
            response = reply.response
            prompt = reply.prompt
            previous_prompt = self._note_prompt(reply)
            if reply.error_prompt and not response:
                if previous_prompt == prompt and not protocol.classify_command(command):
                    warning = f"Receiver reports a queued error ({prompt}). Verify this write with a query."
                else:
                    error = _prompt_message(reply)
        except LinkError as exc:
            error = str(exc)
            self._link_failed(error)
        except (MonitorError, NoReply) as exc:
            error = str(exc)
        finally:
            entry = self._log_event(command, response, error, "manual", prompt, warning)
            with self._condition:
                self._manual_pending = False
            future.set_result(entry)

    def _update(self, fields, received_at=None, poll_key=None):
        tick = monotonic()
        at = time()
        sampled_at = received_at if received_at is not None else at
        with self._condition:
            demo = self._connection["demo"]
            self._latest.update(fields)
            self._field_times.update({key: sampled_at for key in fields})
            self._updated_at = at
            if "status_raw" in fields:
                self._status_completed_at = at
            if poll_key is not None:
                self._poll_errors.pop(poll_key, None)
        try:
            self.history.record(demo, sampled_at, fields)
        except sqlite3.Error as exc:
            error = str(exc)
            with self._condition:
                previous = self._poll_errors.get("history")
                self._poll_errors["history"] = error
            if previous != error:
                self._log_event("History", "", error, "system")
        else:
            with self._condition:
                self._poll_errors.pop("history", None)
        if "status_raw" in fields:
            self._observe_recovery(demo, sampled_at, tick, fields)

    def _observe_recovery(self, demo, at, tick, fields):
        with self._condition:
            if self._connection["status"] != "connected" or self._stopping:
                return
            efc_at = self._field_times.get("efc_percent")
            if efc_at is not None and 0 <= at - efc_at <= max(10, 10 * self.poll_scale):
                fields = {**fields, "efc_percent": self._latest["efc_percent"], "efc_sampled_at": efc_at}

        max_gap = max(12, 3 * self._status_interval, self._status_interval + 2 * self.timeout)
        events, window = self._recovery.observe(at, tick, fields, max_gap)
        holdover = next((event for event in events if event["kind"] == "holdover"), None)
        if holdover is not None:
            if demo:
                holdover["reason"] = fields.get("demo_holdover_reason")
            elif window is not None:
                try:
                    annotate_holdover(holdover, window, self._read_diagnostic_log)
                except (LinkError, NoReply):
                    # The status sample remains usable when the optional diagnostic read fails.
                    pass
        self._record_recovery(demo, events)

    def _read_diagnostic_log(self, command):
        with self._condition:
            if self._connection["status"] != "connected" or self._stopping or self._tasks:
                return ""
        reply = self._transport.exchange(command, True, min(self.timeout, 1.0))
        self._note_prompt(reply)
        return reply.response

    def _interrupt_recovery(self, reason):
        self._record_recovery(self.demo, self._recovery.interrupt(time(), reason))

    def _record_recovery(self, demo, events):
        if not events:
            return
        try:
            self.history.record_recovery(demo, events)
        except sqlite3.Error as exc:
            with self._condition:
                self._poll_errors["recovery_history"] = str(exc)
            _LOG.exception("Could not record receiver recovery events")
        else:
            with self._condition:
                self._poll_errors.pop("recovery_history", None)

    def _note_prompt(self, reply):
        with self._condition:
            previous = self._connection["prompt"]
            if reply.prompt:
                self._connection.update(prompt=reply.prompt, prompt_at=time())
            return previous

    def _log_event(self, command, response, error, source, prompt=None, warning=None):
        entry = {"at": time(), "command": command, "response": response, "error": error, "source": source, "prompt": prompt, "warning": warning}
        with self._condition:
            self._log.append(entry)
        return entry


def _connection_state(status, port, baudrate, demo):
    return {"status": status, "port": port, "baudrate": baudrate, "demo": demo, "error": None,
            "retry_at": None, "prompt": None, "prompt_at": None}


def _prompt_message(reply):
    if reply.error_prompt:
        return f"Receiver prompt {reply.error_prompt}. Read :SYST:ERR? for the queued error."
    return None
