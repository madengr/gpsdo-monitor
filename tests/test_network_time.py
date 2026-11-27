from threading import Event
import unittest
from unittest.mock import patch

from gpscon_pi import network_time as ntp


class NetworkPacketTests(unittest.TestCase):
    sent = 1_795_000_000_000_000_000
    received = sent + 24_000_000
    tick = 3_000_000_000
    address = "192.0.2.1"
    stamp = ntp._ntp_timestamp(sent)

    def packet(self, flags=0x24, stratum=1, origin=None, receive=None, transmit=None, ref=b"NIST", poll=6):
        return ntp._HEADER.pack(
            flags, stratum, poll, -20, 1966, 131, ref, 0,
            self.stamp if origin is None else origin,
            ntp._ntp_timestamp(self.sent + 15_000_000) if receive is None else receive,
            ntp._ntp_timestamp(self.sent + 19_000_000) if transmit is None else transmit,
        )

    def decode(self, packet):
        return ntp._decode_reply(packet, self.stamp, self.sent, self.received, self.tick, self.address)

    def test_four_timestamps_and_root_distance(self):
        sample = self.decode(self.packet())
        self.assertAlmostEqual(sample.offset_s, 0.005)
        self.assertAlmostEqual(sample.delay_s, 0.020)
        expected = (0.020 + 1966 / 65536) / 2 + 131 / 65536 + 2**-20 + ntp._HOST_PRECISION
        self.assertAlmostEqual(sample.uncertainty_s, expected)
        self.assertEqual(sample.address, self.address)
        self.assertEqual(sample.reference_id, "NIST")

    def test_invalid_packets_cannot_supply_a_sample(self):
        invalid = (
            (b"", "shorter"),
            (self.packet(flags=0x23), "not an NTP server response"),
            (self.packet(origin=0), "did not match"),
            (self.packet(origin=self.stamp + 1), "did not match"),
            (self.packet(flags=0xE4), "unsynchronized"),
            (self.packet(stratum=16), "unsynchronized"),
            (self.packet(receive=0), "missing"),
            (self.packet(transmit=ntp._ntp_timestamp(self.sent)), "inconsistent"),
        )
        for packet, message in invalid:
            with self.subTest(message=message), self.assertRaisesRegex(ntp.NTPError, message):
                self.decode(packet)

    def test_only_valid_origin_accepts_kiss_of_death(self):
        with self.assertRaises(ntp.NTPError) as rate:
            self.decode(self.packet(stratum=0, ref=b"RATE", poll=8))
        self.assertEqual(rate.exception.retry_after, 256)
        with self.assertRaises(ntp.NTPError) as wrong_origin:
            self.decode(self.packet(stratum=0, ref=b"RATE", origin=self.stamp - 1))
        self.assertIsNone(wrong_origin.exception.retry_after)
        with self.assertRaises(ntp.NTPError) as refused:
            self.decode(self.packet(stratum=0, ref=b"DENY"))
        self.assertTrue(refused.exception.denied)

    def test_ntp_epoch_unfolding_across_2036(self):
        boundary_ns = (ntp._NTP_ERA - ntp._NTP_EPOCH) * ntp._NS_PER_SECOND
        for delta_ns in (-15_000_000, 55_000_000):
            unix_ns = boundary_ns + delta_ns
            self.assertEqual(ntp._unix_ns(ntp._ntp_timestamp(unix_ns), boundary_ns), unix_ns)


class NetworkServiceTests(unittest.TestCase):
    def test_snapshot_uses_monotonic_anchor_and_expires_sample(self):
        service = ntp.NetworkTime()
        service._sample = ntp.NTPSample("192.0.2.1", 2_000_000_000, 3_000_000_000, 0.005, 0.020, 1, 0.015, "NIST", 0)
        service._status = "ready"
        with patch.object(ntp, "perf_counter_ns", return_value=5_000_000_000):
            snapshot = service.snapshot()
        self.assertEqual(snapshot["sampled_at"], 2.0)
        self.assertEqual(snapshot["monotonic_now"], 5.0)
        self.assertEqual(snapshot["age_s"], 2.0)
        self.assertAlmostEqual(snapshot["utc_now"], 4.005)
        self.assertGreater(snapshot["uncertainty_s"], 0.015)
        with patch.object(ntp, "perf_counter_ns", return_value=200_000_000_000):
            self.assertEqual(service.snapshot()["status"], "error")

    def test_start_once_and_stop_without_waiting_for_poll_interval(self):
        service = ntp.NetworkTime()
        queried = Event()

        def deny(*_):
            queried.set()
            raise ntp.NTPError("NTP refused", denied=True)

        with patch.object(ntp, "_query", side_effect=deny) as query:
            service.start()
            service.start()
            self.assertTrue(queried.wait(1))
            service.close()
            self.assertEqual(query.call_count, 1)
        self.assertEqual(service.snapshot()["status"], "disabled")


if __name__ == "__main__":
    unittest.main()
