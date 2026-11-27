from datetime import datetime, timezone
from time import monotonic, sleep, time
import unittest
from unittest.mock import patch

from gpscon_pi.demo import DemoReceiver
from gpscon_pi.history import History
from gpscon_pi.monitor import Monitor
from gpscon_pi.protocol import Poll, parse_status
from gpscon_pi.recovery import RecoveryTimeline, annotate_holdover, demo_events
from gpscon_pi.transport import Reply


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        self.timeline = RecoveryTimeline()

    def observe(self, at, mode, ffom=None, *, tick=None, receiver_time=None, reference_valid=None):
        return self.timeline.observe(at, at if tick is None else tick, {
            "mode": mode, "ffom": ffom, "receiver_time": receiver_time,
            "reference_valid": reference_valid,
            "phase_ns": 20.5, "status_raw": "HP 58503A report",
        }, 20)

    def test_separates_holdover_relock_and_pll_stabilization(self):
        self.assertEqual(self.observe(100, "Locked", 0), ([], None))
        (holdover,), window = self.observe(104, "Holdover", 2)
        (recovery,), _ = self.observe(116, "Recovery", 1)
        (locked,), _ = self.observe(124, "Locked", 1)
        self.assertEqual(self.observe(128, "Locked"), ([], None))
        (stable,), _ = self.observe(132, "Locked", 0)
        self.assertEqual([event["kind"] for event in (holdover, recovery, locked, stable)],
                         ["holdover", "recovery", "locked", "stabilized"])
        self.assertEqual(len({event["episode_id"] for event in (holdover, recovery, locked, stable)}), 1)
        self.assertIsNotNone(window)
        self.assertEqual(locked["details"]["holdover_seconds"], 12)
        self.assertEqual(locked["details"]["recovery_seconds"], 8)
        self.assertEqual(locked["details"]["elapsed_to_lock_seconds"], 20)
        self.assertEqual(stable["details"]["elapsed_to_stable_seconds"], 28)
        self.assertEqual(stable["details"]["lock_to_stable_seconds"], 8)
        self.assertFalse(stable["details"]["stable_at_lock_observation"])
        self.assertEqual(stable["details"]["status_raw"], "HP 58503A report")

    def test_initial_holdover_and_missing_recovery_do_not_invent_duration(self):
        (holdover,), window = self.observe(100, "Holdover", 2)
        self.assertIsNone(window)
        self.assertFalse(holdover["details"]["start_observed"])
        (locked, stable), _ = self.observe(104, "Locked", 0)
        self.assertIsNone(locked["details"]["holdover_seconds"])
        self.assertIsNone(locked["details"]["recovery_seconds"])
        self.assertIsNone(stable["details"]["elapsed_to_stable_seconds"])
        self.assertTrue(stable["details"]["stable_at_lock_observation"])

    def test_unknown_mode_cannot_bridge_a_missing_observation(self):
        self.observe(100, "Locked", 0)
        (holdover,), _ = self.observe(104, "Holdover", 2)
        (interrupted,), _ = self.observe(108, "Power-up", 3)
        self.assertEqual(holdover["episode_id"], interrupted["episode_id"])
        self.assertEqual(interrupted["kind"], "interrupted")
        self.assertEqual(self.observe(112, "Locked", 0), ([], None))

    def test_status_gap_ends_previous_episode_at_last_sample(self):
        self.observe(100, "Locked", 0)
        (first,), _ = self.observe(104, "Holdover", 2)
        (interrupted, partial), window = self.observe(130, "Holdover", 2)
        self.assertIsNone(window)
        self.assertEqual(interrupted["episode_id"], first["episode_id"])
        self.assertEqual(interrupted["at"], 104)
        self.assertNotEqual(partial["episode_id"], first["episode_id"])
        self.assertFalse(partial["details"]["start_observed"])

    def test_false_start_gets_a_new_episode(self):
        self.observe(100, "Locked", 0)
        (first,), _ = self.observe(104, "Holdover", 2)
        self.observe(108, "Recovery", 1)
        (interrupted, second), _ = self.observe(112, "Holdover", 2)
        self.assertEqual(interrupted["episode_id"], first["episode_id"])
        self.assertNotEqual(second["episode_id"], first["episode_id"])
        self.assertTrue(second["details"]["start_observed"])

    def test_elapsed_uses_monotonic_axis_if_host_time_changes(self):
        self.observe(100, "Locked", 0, tick=100)
        self.observe(104, "Holdover", 2, tick=104)
        (locked, stable), _ = self.observe(68, "Locked", 0, tick=108)
        self.assertEqual(locked["details"]["elapsed_to_lock_seconds"], 4)
        self.assertEqual(stable["details"]["elapsed_to_stable_seconds"], 4)

    def test_reason_can_use_rollover_era_date_and_find_an_older_recent_entry(self):
        self.observe(100, "Locked", 0, receiver_time="2007-04-08T19:09:45+00:00")
        (holdover,), window = self.observe(104, "Holdover", 2, receiver_time="2007-04-08T19:09:49+00:00")
        raw = '"Log 221: 20070408.19:09:47: Holdover started, TI limit exceeded"'
        replies = {":DIAG:LOG:READ?": "Log 222:20070408.19:09:49:  Hardware failure", ":DIAG:LOG:READ? 221": raw}
        annotate_holdover(holdover, window, replies.__getitem__)
        self.assertEqual(holdover["reason"], "TI limit exceeded")
        self.assertEqual(holdover["details"]["diagnostic_log"], raw)

    def test_outdated_holdover_log_is_ignored(self):
        self.observe(100, "Locked", 0, receiver_time="2007-04-08T19:09:45+00:00")
        (holdover,), window = self.observe(104, "Holdover", 2, receiver_time="2007-04-08T19:09:49+00:00")
        replies = {":DIAG:LOG:READ?": "Log 1: 20070408.19:09:00: Holdover started, manual"}
        annotate_holdover(holdover, window, replies.__getitem__)
        self.assertIsNone(holdover["reason"])
        self.assertNotIn("diagnostic_log", holdover["details"])

    def test_gps_outage_duration_and_episode_are_independent_of_holdover(self):
        self.observe(100, "Locked", 0, reference_valid=True)
        (lost,), _ = self.observe(104, "Locked", 0, reference_valid=False)
        (holdover,), _ = self.observe(108, "Holdover", 2, reference_valid=False)
        (restored, recovery), _ = self.observe(112, "Recovery", 1, reference_valid=True)

        self.assertEqual((lost["kind"], restored["kind"]), ("reference_lost", "reference_restored"))
        self.assertEqual(lost["episode_id"], restored["episode_id"])
        self.assertNotEqual(lost["episode_id"], holdover["episode_id"])
        self.assertEqual(holdover["episode_id"], recovery["episode_id"])
        self.assertEqual(restored["duration_seconds"], 8)
        self.assertEqual(restored["details"]["outage_seconds"], 8)
        self.assertEqual(recovery["details"]["holdover_seconds"], 4)

    def test_manual_holdover_with_valid_reference_records_no_outage(self):
        self.observe(100, "Locked", 0, reference_valid=True)
        (holdover,), _ = self.observe(104, "Holdover", 2, reference_valid=True)
        (recovery,), _ = self.observe(108, "Recovery", 1, reference_valid=True)
        self.assertEqual((holdover["kind"], recovery["kind"]), ("holdover", "recovery"))

    def test_initial_invalid_and_unavailable_flag_make_no_inferred_outage(self):
        self.assertEqual(self.observe(100, "Power-up", 3, reference_valid=False), ([], None))
        self.assertEqual(self.observe(104, "Locked", 0, reference_valid=True), ([], None))
        self.assertEqual(self.observe(108, "Locked", 0), ([], None))
        self.assertEqual(self.observe(112, "Locked", 0, reference_valid=False), ([], None))
        self.assertEqual(self.observe(116, "Locked", 0, reference_valid=True), ([], None))

    def test_missing_flag_or_link_ends_the_outage_without_a_duration(self):
        self.observe(100, "Locked", 0, reference_valid=True)
        (lost,), _ = self.observe(104, "Locked", 0, reference_valid=False)
        (interrupted,), _ = self.observe(108, "Locked", 0)
        self.assertEqual(interrupted["episode_id"], lost["episode_id"])
        self.assertEqual(interrupted["kind"], "reference_interrupted")
        self.assertIsNone(interrupted["duration_seconds"])
        self.assertEqual(self.observe(112, "Locked", 0, reference_valid=True), ([], None))
        self.observe(116, "Locked", 0, reference_valid=False)
        (interrupted,) = self.timeline.interrupt(120, "Receiver disconnected.")
        self.assertEqual(interrupted["reason"], "Receiver disconnected.")

    def test_reference_observation_gap_does_not_infer_outage_end(self):
        self.observe(100, "Locked", 0, reference_valid=True)
        (lost,), _ = self.observe(104, "Locked", 0, reference_valid=False)
        (interrupted,), _ = self.observe(132, "Locked", 0, reference_valid=True)
        self.assertEqual((interrupted["kind"], interrupted["at"]), ("reference_interrupted", 104))
        self.assertEqual(interrupted["episode_id"], lost["episode_id"])

    def test_demo_incident_idempotent_and_in_recent_history(self):
        now = datetime(2026, 11, 22, tzinfo=timezone.utc).timestamp()
        snapshot = DemoReceiver().snapshot
        events = demo_events(now, snapshot)
        self.assertEqual(events, demo_events(now + 30, snapshot))
        self.assertEqual([event["kind"] for event in events],
                         ["reference_lost", "holdover", "reference_restored", "recovery", "locked", "stabilized"])
        self.assertLess(now - events[0]["at"], 3600)
        self.assertLess(events[-1]["at"], now)
        self.assertEqual(events[-1]["details"]["elapsed_to_stable_seconds"], 600)
        self.assertEqual(events[0]["details"]["tracked_count"], 0)
        self.assertFalse(events[0]["details"]["reference_valid"])

    def test_demo_commands_simulate_recovery_and_stabilization(self):
        receiver = DemoReceiver()
        with patch("gpscon_pi.demo.time", return_value=100):
            receiver.exchange(":SYNC:HOLD:INIT", False)
            self.assertEqual(receiver.snapshot(100)["mode"], "Holdover")
            receiver.exchange(":SYNC:HOLD:REC:INIT", False)
        self.assertEqual(receiver.snapshot(101)["mode"], "Recovery")
        self.assertEqual(receiver.snapshot(108)["ffom"], 1)
        self.assertEqual(receiver.snapshot(114)["ffom"], 0)

    def test_worker_records_status_transitions_and_reads_diagnostic_log(self):
        sent = []
        states = iter((("Locked", 0), ("Holdover", 2), ("Recovery", 1), ("Locked", 1)))

        class FakeReceiver:
            def exchange(self, command, expect_response, timeout=None):
                sent.append(command)
                if command == "*IDN?":
                    return Reply("HEWLETT-PACKARD,58503A,0,0")
                if command == ":DIAG:LOG:READ?":
                    return Reply("Log 222: 20070408.19:09:47: Holdover started, not tracking GPS")
                mode, ffom = next(states, ("Locked", 0))
                second = "46" if len(sent) == 2 else "47"
                reference = "Invalid" if mode == "Holdover" else "Valid"
                return Reply(f"Receiver Status\nACQUISITION [ GPS 1PPS {reference} ]\n>> {mode}  FFOM {ffom}\n"
                             f"UTC 19:09:{second} 8 APR 2007\nTracking: 4")

            def close(self):
                pass

        history = History(":memory:", 30, ("tracked_count",))
        self.addCleanup(history.close)
        polls = (Poll(":SYST:STAT?", "status", 0.015, parse_status),)
        with patch("gpscon_pi.monitor.protocol.POLLS", polls), \
             patch("gpscon_pi.monitor.SerialTransport", return_value=FakeReceiver()):
            monitor = Monitor(history, "fake", 9600, 0.2, 1, 0)
            self.addCleanup(monitor.close)
            monitor.connect("fake", 9600, False)
            deadline = monotonic() + 2
            while monotonic() < deadline:
                events = history.recovery(False, time() - 10, time())["events"]
                if len(events) == 6:
                    break
                sleep(0.01)
            self.assertEqual([event["kind"] for event in events],
                             ["reference_lost", "holdover", "reference_restored", "recovery", "locked", "stabilized"])
            self.assertEqual(events[1]["reason"], "not tracking GPS")
            self.assertEqual(sent[:4], ["*IDN?", ":SYST:STAT?", ":SYST:STAT?", ":DIAG:LOG:READ?"])


if __name__ == "__main__":
    unittest.main()
