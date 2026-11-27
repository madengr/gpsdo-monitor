from threading import Event
from time import monotonic, sleep
import unittest
from unittest.mock import patch

from gpscon_pi.history import History, _summarize
from gpscon_pi.monitor import Monitor
from gpscon_pi.protocol import Poll
from gpscon_pi.transport import LinkError, Reply, SerialTransport, _unpack_reply


class FramingTests(unittest.TestCase):
    def test_echo_and_error_prompt_preserve_multiline_payload(self):
        reply = _unpack_reply(b"scpi >:SYST:STAT?\r\nReceiver Status\r\n\r\n  ACQUISITION\r\nE-362> ", ":SYST:STAT?")
        self.assertEqual(reply.response, "Receiver Status\n\n  ACQUISITION")
        self.assertEqual(reply.error_prompt, "E-362>")

    def test_prompt_mode_waits_for_late_status_chunk(self):
        class FragmentedPort:
            def __init__(self):
                self.chunks = [(0, b"Receiver Status\r\n"), (0.25, b"  ACQUISITION\r\nscpi >")]
                self.start = monotonic()

            @property
            def in_waiting(self):
                if self.chunks and monotonic() - self.start >= self.chunks[0][0]:
                    return len(self.chunks[0][1])
                return 0

            def read(self, size):
                if self.in_waiting:
                    return self.chunks.pop(0)[1]
                sleep(0.01)
                return b""

        wire = SerialTransport.__new__(SerialTransport)
        wire._port = FragmentedPort()
        wire._prompt_mode = True
        reply = wire._read_reply(":SYST:STAT?", True, 0.75)
        self.assertEqual(reply.response, "Receiver Status\n  ACQUISITION")
        self.assertEqual(reply.prompt, "scpi >")

    def test_clock_marker_timestamp_ignores_echo_and_accepts_split_t2(self):
        class FragmentedPort:
            def __init__(self):
                self.chunks = [b":PTIM:TCOD?\r\n", b"T", b"220070408190949300004E\r\nE-362> "]

            @property
            def in_waiting(self):
                return len(self.chunks[0])

            def read(self, size):
                return self.chunks.pop(0)

        wire = SerialTransport.__new__(SerialTransport)
        wire._port = FragmentedPort()
        wire._prompt_mode = True
        with patch("gpscon_pi.transport.time.perf_counter", side_effect=[100.03, 100.52]):
            reply = wire._read_reply(":PTIM:TCOD?", True, 1, timecode_sent=100)
        self.assertEqual(reply.response, "T220070408190949300004E")
        self.assertEqual(reply.timecode_window, (100, 100.52))


class MonitorLifecycleTests(unittest.TestCase):
    def setUp(self):
        self.history = History(":memory:", 30, ())
        self.addCleanup(self.history.close)
        self.monitor = Monitor(self.history, "fake", 9600, 0.5, 1, 0.08)
        self.addCleanup(self.monitor.close)

    def wait_for_status(self, status):
        deadline = monotonic() + 2
        while monotonic() < deadline:
            state = self.monitor.snapshot()["connection"]
            if state["status"] == status:
                return state
            sleep(0.01)
        self.fail(f"Expected {status}. Last state was {state}.")

    def test_status_completion_is_separate_from_sample_time_and_other_polls(self):
        fields = {"status_raw": "Receiver Status", "receiver_time": "2026-11-22T20:00:00+00:00"}
        status_poll = Poll(":SYST:STAT?", "status", 4, lambda _: fields)
        self.assertIsNone(self.monitor.snapshot()["status_poll"]["completed_at"])
        with patch("gpscon_pi.monitor.time", return_value=108):
            self.monitor._update(fields, 106, status_poll.key)
        with patch("gpscon_pi.monitor.time", return_value=111):
            self.monitor._poll_failed(status_poll, "No complete reply.")
            self.monitor._update({"efc_percent": 30}, 110, "efc")
        snapshot = self.monitor.snapshot()
        self.assertEqual(snapshot["status_poll"], {"completed_at": 108, "max_age_s": 6.5})
        self.assertEqual(snapshot["field_times"]["receiver_time"], 106)
        self.assertEqual(snapshot["updated_at"], 111)
        self.assertIn("status", snapshot["poll_errors"])

        with patch("gpscon_pi.monitor.time", return_value=116):
            self.monitor._update(fields, 114, status_poll.key)
        snapshot = self.monitor.snapshot()
        self.assertEqual(snapshot["status_poll"]["completed_at"], 116)
        self.assertEqual(snapshot["field_times"]["receiver_time"], 114)
        self.assertNotIn("status", snapshot["poll_errors"])

    def test_disconnect_closes_port_without_sending_queued_command(self):
        polling = Event()
        finished = Event()
        released = Event()
        sent = []

        class FakePort:
            def exchange(self, command, expect_response, timeout=None):
                sent.append(command)
                if command == "*IDN?":
                    return Reply("HEWLETT-PACKARD,58503A,0,0")
                polling.set()
                finished.wait(1)
                return Reply("1")

            def close(self):
                released.set()

        polls = (Poll(":SYST:STAT?", "status", 30, lambda _: {"status_raw": "Ready"}),)
        with patch("gpscon_pi.monitor.SerialTransport", return_value=FakePort()), patch("gpscon_pi.monitor.protocol.POLLS", polls):
            self.monitor.connect("fake", 9600, False)
            self.assertTrue(polling.wait(1))
            future = self.monitor.command(":GPS:POS?", True)
            self.monitor.disconnect()
            finished.set()
            self.assertIn("disconnected", future.result(1)["error"])
            self.assertTrue(released.wait(1))
            self.wait_for_status("disconnected")
            self.assertEqual(sent, ["*IDN?", ":SYST:STAT?"])

    def test_stop_cancels_automatic_retry(self):
        with patch("gpscon_pi.monitor.SerialTransport", side_effect=LinkError("Device missing")) as open_port:
            self.monitor.connect("missing", 9600, False)
            self.assertIsNotNone(self.wait_for_status("error")["retry_at"])
            deadline = monotonic() + 1
            while open_port.call_count < 2 and monotonic() < deadline:
                sleep(0.01)
            self.assertGreaterEqual(open_port.call_count, 2)
            self.monitor.disconnect()
            self.assertIsNone(self.wait_for_status("disconnected")["retry_at"])
            attempts = open_port.call_count
            sleep(0.2)
            self.assertEqual(open_port.call_count, attempts)

    def test_startup_retries_when_identity_query_returns_only_an_error_prompt(self):
        identity = "HEWLETT-PACKARD,58503A,0,3704-A"
        with patch("gpscon_pi.monitor.SerialTransport") as open_port, patch.object(self.monitor, "_polls", ()):
            exchange = open_port.return_value.exchange
            exchange.side_effect = [Reply("", "E-101>"), Reply(identity, "E-101>")]
            self.monitor.connect("fake", 9600, False)
            self.wait_for_status("connected")
            self.assertEqual(open_port.call_count, 2)
            self.assertEqual([attempt.args for attempt in exchange.call_args_list], [("*IDN?", True)] * 2)

    def test_startup_stops_when_identity_names_a_different_instrument(self):
        with patch("gpscon_pi.monitor.SerialTransport") as open_port:
            open_port.return_value.exchange.return_value = Reply("HEWLETT-PACKARD,53132A,0,0", "scpi >")
            self.monitor.connect("fake", 9600, False)
            state = self.wait_for_status("error")
            self.assertIn("53132A", state["error"])
            self.assertIsNone(state["retry_at"])
            open_port.assert_called_once()

    def test_same_error_prompt_makes_write_result_ambiguous(self):
        sent = []

        class StickyPromptPort:
            def exchange(self, command, expect_response, timeout=None):
                sent.append(command)
                identity = "HEWLETT-PACKARD,58503A,0,0" if command == "*IDN?" else ""
                return Reply(identity, "E-362>")

            def close(self):
                pass

        with patch("gpscon_pi.monitor.SerialTransport", return_value=StickyPromptPort()), patch("gpscon_pi.monitor.protocol.POLLS", ()):
            self.monitor.connect("fake", 9600, False)
            self.assertEqual(self.wait_for_status("connected")["prompt"], "E-362>")
            result = self.monitor.command(":GPS:REF:ADEL 70 NS", False).result(1)
            self.assertIsNone(result["error"])
            self.assertIn("Verify this write with a query", result["warning"])
            self.assertEqual(result["prompt"], "E-362>")
            self.assertEqual(sent, ["*IDN?", ":GPS:REF:ADEL 70 NS"])


class HistoryTests(unittest.TestCase):
    def test_history_keeps_endpoints_and_computes_sample_stddev(self):
        points, stats = _summarize([(2, 1.0), (3, 2.0), (4, 3.0), (5, 2.5)], 0, 10)
        self.assertEqual(points, [(2, 1.0), (4, 3.0), (5, 2.5)])
        self.assertEqual(stats["count"], 4)
        self.assertAlmostEqual(stats["stddev"], 0.8539125638)
        self.assertEqual(stats["last"], 2.5)

    def test_signal_history_reuses_legacy_sky_samples_and_keeps_modes_separate(self):
        history = History(":memory:", 30, ())
        self.addCleanup(history.close)
        with patch("gpscon_pi.history.time", return_value=100_000.0):
            history.record(False, 99_900, {"satellites": [{"prn": 4, "snr": 38}, {"prn": 9, "snr": None}]})
            history.record(True, 99_910, {"satellites": [{"prn": 4, "snr": 62}, {"prn": 13, "snr": 32}]})
            history.record(False, 99_940, {"satellites": [{"prn": 4, "snr": 42}, {"prn": 21, "snr": 39}]})
            history.record(False, 99_980, {"satellites": [{"prn": 4, "snr": None}, {"prn": 21, "snr": 37}]})
            result = history.signal(False, 1, 4)
            raw = list(history.raw_signal_rows(False, 1, 4))
            demo = history.signal(True, 1, None)
            untracked = history.signal(False, 1, 9)
        self.assertEqual(result["points"], [(99_900, 38), (99_940, 42)])
        self.assertEqual(result["prns"], [4, 21])
        self.assertEqual(result["stats"]["4"]["mean"], 40)
        self.assertEqual(raw, [(99_900, "prn_4_ss", 38), (99_940, "prn_4_ss", 42)])
        self.assertEqual(demo["prns"], [4, 13])
        self.assertEqual(demo["prn"], 4)
        self.assertEqual(demo["points"], [(99_910, 62)])
        self.assertEqual(untracked["prn"], 9)
        self.assertEqual(untracked["points"], [])


if __name__ == "__main__":
    unittest.main()
