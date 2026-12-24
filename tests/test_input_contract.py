"""Input contract, ordering, whitelist, and timestamp tests."""

from __future__ import annotations

import unittest

from keystroke_analyzer.core import (
    Action,
    EventClass,
    KeyInput,
    NonIncreasingSequenceError,
    NonMonotonicTimeError,
    Session,
    SessionState,
)
from tests.support import SessionScript, ms

BASE_NS = ms(10)
T0_NS = ms(20)


class InputContractTests(unittest.TestCase):
    def _new_session(self, label: str | None = "2026-12-24T00:00:00Z"):
        session = Session()
        session.start(utc_label=label)
        return session, SessionScript(session)

    def test_unselected_key_is_dropped_without_state_clock_or_stats_effect(self):
        session, script = self._new_session()
        script.up("A", BASE_NS)

        # The Q event is far in the future.  Because non-whitelisted keys are
        # rejected at the entrance, it must not advance the retained clock.
        dropped = script.down("Q", ms(1_000))
        self.assertIsNone(dropped)

        script.down("A", T0_NS)
        script.up("A", T0_NS + ms(30))
        session.end(ms(100))

        self.assertEqual(
            [event.key for event in session.events],
            ["A", "A", "A"],
        )
        self.assertEqual(
            [event.classification for event in session.events],
            [
                EventClass.ORPHAN_BREAK,
                EventClass.OBSERVED_DOWN,
                EventClass.OBSERVED_UP,
            ],
        )
        self.assertNotIn("Q", session.report().keys)
        self.assertEqual(session.report().keys["A"].complete_hold_durations.mean_ns, ms(30))
        self.assertEqual(session.report().total_duration_ns, ms(100))

    def test_event_preserves_sequence_segment_device_scan_and_extended_fields(self):
        # P0 deliberately does not validate a scan-code-to-key mapping; this
        # checks only that the raw fields survive the core boundary.
        session, script = self._new_session()
        script.up("A", BASE_NS, device="dev-7")
        event = script.down(
            "A",
            T0_NS,
            device="dev-7",
            scan_code=0x4B,
            extended=True,
        )
        script.up("A", T0_NS + ms(50), device="dev-7")
        session.end(T0_NS + ms(100))

        self.assertIsNotNone(event)
        self.assertEqual(event.seq, 2)
        self.assertEqual(event.t_rel_ns, T0_NS)
        self.assertEqual(event.segment_id, 1)
        self.assertEqual(event.device_id, "dev-7")
        self.assertEqual(event.scan_code, 0x4B)
        self.assertTrue(event.extended)
        self.assertEqual(event.key, "A")
        self.assertEqual(event.action, Action.MAKE)
        self.assertEqual(event.classification, EventClass.OBSERVED_DOWN)

    def test_non_increasing_sequence_is_rejected_without_mutation(self):
        session, script = self._new_session()
        script.up("A", BASE_NS)

        duplicate_sequence = KeyInput(
            seq=1,
            t_rel_ns=ms(30),
            device_id="dev-1",
            scan_code=0x1E,
            extended=False,
            key="A",
            action=Action.MAKE,
        )
        with self.assertRaises(NonIncreasingSequenceError):
            session.ingest(duplicate_sequence)

        self.assertEqual(len(session.events), 1)
        session.end(ms(50))
        report = session.report()
        self.assertEqual(report.keys["A"].raw_make_count, 0)
        self.assertEqual(report.keys["A"].complete_hold_count, 0)

    def test_reversed_time_is_rejected_without_completing_a_hold(self):
        session, script = self._new_session()
        script.up("A", BASE_NS)
        script.down("A", T0_NS)

        with self.assertRaises(NonMonotonicTimeError):
            script.up("A", ms(15))

        self.assertEqual(len(session.events), 2)
        session.end(ms(50))
        report = session.report()
        self.assertEqual(report.keys["A"].complete_hold_count, 0)
        self.assertEqual(report.keys["A"].censored_known_origin_count, 1)
        self.assertIsNone(report.keys["A"].complete_hold_durations.mean_ns)

    def test_reversed_boundary_time_is_rejected_without_ending_recording(self):
        session, script = self._new_session()
        script.up("A", BASE_NS)
        script.down("A", T0_NS)

        with self.assertRaises(NonMonotonicTimeError):
            session.pause(ms(15))

        self.assertEqual(session.state, SessionState.RECORDING)
        session.end(ms(50))
        report = session.report()
        self.assertEqual(report.keys["A"].complete_hold_count, 0)
        self.assertEqual(report.keys["A"].censored_known_origin_count, 1)

    def test_same_timestamp_is_ordered_by_increasing_sequence(self):
        timestamp = ms(200)
        times = {}

        for order in (
            ("A-down", "D-down", "A-up", "D-up"),
            ("A-down", "D-down", "D-up", "A-up"),
        ):
            session, script = self._new_session()
            for key in ("A", "D"):
                script.up(key, BASE_NS)

            for action in order:
                key, direction = action.split("-")
                if direction == "down":
                    script.down(key, timestamp)
                else:
                    script.up(key, timestamp)
            session.end(timestamp + ms(100))

            report = session.report()
            times[order] = report

            if order[2:] == ("A-up", "D-up"):
                switch = report.switches[("A", "D")]
                self.assertEqual(switch.count, 1)
                self.assertEqual(switch.delta.mean_ns, 0)
                self.assertEqual(switch.zero_count, 1)
                self.assertEqual(report.switch_cancellations.reverse_key_released_first, 0)
            else:
                self.assertEqual(report.switches[("A", "D")].count, 0)
                self.assertEqual(
                    report.switch_cancellations.reverse_key_released_first,
                    1,
                )

            self.assertEqual(report.keys["A"].complete_hold_count, 1)
            self.assertEqual(report.keys["D"].complete_hold_count, 1)
            self.assertEqual(report.keys["A"].complete_hold_durations.mean_ns, 0)
            self.assertEqual(report.keys["D"].complete_hold_durations.mean_ns, 0)
            self.assertEqual(report.overlaps[("A", "D")].valid.count, 0)

            post_baseline = session.events[2:]
            self.assertEqual([event.t_rel_ns for event in post_baseline], [timestamp] * 4)
            self.assertEqual(
                [event.seq for event in post_baseline],
                sorted(event.seq for event in post_baseline),
            )

        self.assertEqual(times[("A-down", "D-down", "A-up", "D-up")].switches[("A", "D")].count, 1)
        self.assertEqual(times[("A-down", "D-down", "D-up", "A-up")].switches[("A", "D")].count, 0)

    def test_utc_label_is_stored_as_metadata(self):
        session, script = self._new_session(label="2026-12-24T05:06:07Z")
        script.up("A", BASE_NS)
        script.down("A", T0_NS)
        script.up("A", T0_NS + ms(25))
        session.end(T0_NS + ms(50))

        report = session.report()
        self.assertEqual(report.utc_label, "2026-12-24T05:06:07Z")
        self.assertEqual(report.keys["A"].complete_hold_durations.mean_ns, ms(25))
        self.assertTrue(all(event.t_rel_ns >= 0 for event in session.events))


if __name__ == "__main__":
    unittest.main()
