"""Classification, unknown-state, repeat, censor, and device-boundary tests."""

from __future__ import annotations

import unittest
from fractions import Fraction

from keystroke_analyzer.core import (
    CensorReason,
    EventClass,
    SegmentEndReason,
    Session,
    SessionState,
)
from tests.support import SessionScript, ms

BASE_NS = ms(10)
T0_NS = ms(20)


class ClassificationTests(unittest.TestCase):
    def _new_session(self):
        session = Session()
        session.start(utc_label="2026-12-24T00:00:00Z")
        return session, SessionScript(session)

    def test_repeated_make_does_not_reset_down_or_add_a_down(self):
        session, script = self._new_session()
        script.up("A", BASE_NS)
        down = script.down("A", T0_NS)
        repeat_one = script.down("A", T0_NS + ms(40))
        repeat_two = script.down("A", T0_NS + ms(80))
        script.up("A", T0_NS + ms(100))
        session.end(T0_NS + ms(150))

        self.assertEqual(down.classification, EventClass.OBSERVED_DOWN)
        self.assertEqual(repeat_one.classification, EventClass.REPEATED_MAKE)
        self.assertEqual(repeat_two.classification, EventClass.REPEATED_MAKE)
        self.assertEqual(
            [event.classification for event in session.events],
            [
                EventClass.ORPHAN_BREAK,
                EventClass.OBSERVED_DOWN,
                EventClass.REPEATED_MAKE,
                EventClass.REPEATED_MAKE,
                EventClass.OBSERVED_UP,
            ],
        )

        report = session.report()
        a = report.keys["A"]
        self.assertEqual(a.raw_make_count, 3)
        self.assertEqual(a.observed_down_count, 1)
        self.assertEqual(a.repeated_make_count, 2)
        self.assertEqual(a.unknown_origin_count, 0)
        self.assertEqual(a.complete_hold_count, 1)
        self.assertEqual(a.complete_hold_durations.mean_ns, Fraction(ms(100), 1))
        self.assertEqual(a.complete_hold_durations.max_ns, ms(100))
        self.assertEqual(a.censored_count, 0)
        self.assertEqual(session.report().adjacent_down.all.count, 0)

    def test_first_make_is_unknown_origin_and_break_establishes_baseline(self):
        session, script = self._new_session()
        unknown = script.down("A", T0_NS)
        repeat = script.down("A", T0_NS + ms(20))
        script.up("A", T0_NS + ms(40))
        known = script.down("A", T0_NS + ms(60))
        script.up("A", T0_NS + ms(90))
        session.end(T0_NS + ms(120))

        self.assertEqual(unknown.classification, EventClass.UNKNOWN_ORIGIN)
        self.assertEqual(repeat.classification, EventClass.REPEATED_MAKE)
        self.assertEqual(known.classification, EventClass.OBSERVED_DOWN)

        report = session.report()
        a = report.keys["A"]
        self.assertEqual(a.raw_make_count, 3)
        self.assertEqual(a.observed_down_count, 1)
        self.assertEqual(a.repeated_make_count, 1)
        self.assertEqual(a.unknown_origin_count, 1)
        self.assertEqual(a.unknown_origin_closed_count, 1)
        self.assertEqual(a.complete_hold_count, 1)
        self.assertEqual(a.complete_hold_durations.mean_ns, ms(30))
        self.assertEqual(a.orphan_break_count, 0)
        self.assertEqual(a.censored_count, 0)

    def test_orphan_break_is_counted_and_establishes_released_baseline(self):
        session, script = self._new_session()
        first_orphan = script.up("A", T0_NS)
        script.down("A", T0_NS + ms(20))
        script.up("A", T0_NS + ms(50))
        second_orphan = script.up("A", T0_NS + ms(70))
        session.end(T0_NS + ms(100))

        self.assertEqual(first_orphan.classification, EventClass.ORPHAN_BREAK)
        self.assertEqual(second_orphan.classification, EventClass.ORPHAN_BREAK)

        report = session.report()
        a = report.keys["A"]
        self.assertEqual(a.orphan_break_count, 2)
        self.assertEqual(a.observed_down_count, 1)
        self.assertEqual(a.complete_hold_count, 1)
        self.assertEqual(a.complete_hold_durations.mean_ns, ms(30))

    def test_old_key_repress_cancels_release_switch_candidate(self):
        session, script = self._new_session()
        for key in ("A", "D"):
            script.up(key, BASE_NS)

        script.down("A", T0_NS)
        script.up("A", T0_NS + ms(100))
        script.down("A", T0_NS + ms(110))
        script.up("A", T0_NS + ms(130))
        script.down("D", T0_NS + ms(180))
        script.up("D", T0_NS + ms(230))
        session.end(T0_NS + ms(250))

        report = session.report()
        self.assertEqual(report.keys["A"].complete_hold_count, 2)
        self.assertEqual(report.switch_cancellations.old_key_pressed_again, 1)
        switch = report.switches[("A", "D")]
        self.assertEqual(switch.count, 1)
        self.assertEqual(switch.delta.mean_ns, ms(50))

    def test_unknown_origin_overlap_is_excluded_from_primary_overlap_and_switch(self):
        session, script = self._new_session()
        script.up("A", BASE_NS)
        script.down("A", T0_NS)
        script.down("D", T0_NS + ms(10))
        script.up("A", T0_NS + ms(20))
        script.up("D", T0_NS + ms(30))
        session.end(T0_NS + ms(60))

        report = session.report()
        self.assertEqual(report.keys["D"].unknown_origin_count, 1)
        self.assertEqual(report.keys["D"].complete_hold_count, 0)
        self.assertEqual(report.keys["D"].unknown_origin_closed_count, 1)
        self.assertEqual(report.keys["A"].complete_hold_count, 1)
        self.assertEqual(report.keys["A"].complete_hold_durations.mean_ns, ms(20))

        overlap = report.overlaps[("A", "D")]
        self.assertEqual(overlap.valid.count, 0)
        self.assertIsNone(overlap.valid.mean_ns)
        self.assertEqual(overlap.unknown_origin_excluded.count, 1)
        self.assertEqual(overlap.unknown_origin_excluded.mean_ns, ms(10))
        self.assertEqual(report.switches[("A", "D")].count, 0)


class BoundaryTests(unittest.TestCase):
    def _new_session(self):
        session = Session()
        session.start(utc_label="2026-12-24T00:00:00Z")
        return session, SessionScript(session)

    def test_pause_internal_release_is_not_recorded_or_stitched(self):
        session, script = self._new_session()
        for key in ("A", "D"):
            script.up(key, BASE_NS)
        script.down("A", T0_NS)
        session.pause(ms(100))

        self.assertIsNone(script.up("A", ms(150)))
        session.resume(ms(200))
        script.down("A", ms(250))
        script.up("A", ms(300))
        session.end(ms(400))

        report = session.report()
        a = report.keys["A"]
        self.assertEqual(report.state, SessionState.ENDED)
        self.assertEqual(a.raw_make_count, 2)
        self.assertEqual(a.observed_down_count, 1)
        self.assertEqual(a.unknown_origin_count, 1)
        self.assertEqual(a.unknown_origin_closed_count, 1)
        self.assertEqual(a.complete_hold_count, 0)
        self.assertIsNone(a.complete_hold_durations.mean_ns)
        self.assertEqual(a.censored_count, 1)
        self.assertEqual(a.censored_known_origin_count, 1)
        self.assertEqual(a.censored_unknown_origin_count, 0)

        self.assertEqual([event.segment_id for event in session.events], [1, 1, 1, 2, 2])
        self.assertNotIn(ms(150), [event.t_rel_ns for event in session.events])
        self.assertEqual(report.censored_by_reason[CensorReason.PAUSE], 1)
        self.assertEqual(report.censored_by_reason[CensorReason.END], 0)

        self.assertEqual(report.total_duration_ns, ms(400))
        self.assertEqual(report.effective_duration_ns, ms(300))
        self.assertEqual(
            [segment.end_reason for segment in report.segments],
            [SegmentEndReason.PAUSE, SegmentEndReason.END],
        )
        self.assertEqual(report.segments[0].ended_ns, ms(100))
        self.assertEqual(report.segments[1].started_ns, ms(200))

    def test_pause_with_two_held_keys_censors_overlap_without_fake_up(self):
        session, script = self._new_session()
        for key in ("A", "D"):
            script.up(key, BASE_NS)
        script.down("A", T0_NS)
        script.down("D", T0_NS + ms(30))
        session.pause(ms(100))
        session.end(ms(150))

        report = session.report()
        overlap = report.overlaps[("A", "D")]
        self.assertEqual(overlap.valid.count, 0)
        self.assertIsNone(overlap.valid.mean_ns)
        self.assertEqual(overlap.censored.count, 1)
        self.assertEqual(overlap.censored.mean_ns, ms(50))
        self.assertEqual(report.switches[("A", "D")].count, 0)
        self.assertEqual(report.switch_cancellations.boundary, 1)

        self.assertEqual(report.keys["A"].complete_hold_count, 0)
        self.assertEqual(report.keys["D"].complete_hold_count, 0)
        self.assertEqual(report.keys["A"].censored_known_origin_count, 1)
        self.assertEqual(report.keys["D"].censored_known_origin_count, 1)
        self.assertEqual(report.censored_by_reason[CensorReason.PAUSE], 2)
        self.assertEqual(report.censored_by_reason[CensorReason.END], 0)
        self.assertEqual(
            [event.classification for event in session.events],
            [
                EventClass.ORPHAN_BREAK,
                EventClass.ORPHAN_BREAK,
                EventClass.OBSERVED_DOWN,
                EventClass.OBSERVED_DOWN,
            ],
        )
        self.assertEqual(report.total_duration_ns, ms(150))
        self.assertEqual(report.effective_duration_ns, ms(100))

    def test_later_censor_does_not_retroactively_invalidate_completed_overlap(self):
        for case in ("a_releases_first", "d_releases_first"):
            with self.subTest(case=case):
                session, script = self._new_session()
                for key in ("A", "D"):
                    script.up(key, BASE_NS)
                script.down("A", T0_NS)
                script.down("D", T0_NS + ms(30))
                script.up("A" if case == "a_releases_first" else "D", T0_NS + ms(80))
                session.pause(ms(150))
                session.end(ms(200))

                report = session.report()
                overlap = report.overlaps[("A", "D")]
                self.assertEqual(overlap.valid.count, 1)
                self.assertEqual(overlap.valid.mean_ns, ms(50))
                self.assertEqual(overlap.censored.count, 0)
                self.assertEqual(overlap.unknown_origin_excluded.count, 0)
                self.assertEqual(report.censored_by_reason[CensorReason.PAUSE], 1)

                closed_key = "A" if case == "a_releases_first" else "D"
                censored_key = "D" if case == "a_releases_first" else "A"
                self.assertEqual(report.keys[closed_key].complete_hold_count, 1)
                self.assertEqual(report.keys[censored_key].complete_hold_count, 0)
                self.assertEqual(
                    report.keys[censored_key].censored_known_origin_count, 1
                )

    def test_completed_switch_survives_a_later_censored_new_direction_hold(self):
        session, script = self._new_session()
        for key in ("A", "D"):
            script.up(key, BASE_NS)
        script.down("A", T0_NS)
        script.up("A", T0_NS + ms(100))
        script.down("D", T0_NS + ms(130))
        session.pause(ms(200))
        session.end(ms(250))

        report = session.report()
        self.assertEqual(report.keys["A"].complete_hold_count, 1)
        self.assertEqual(report.keys["D"].complete_hold_count, 0)
        self.assertEqual(report.keys["D"].censored_known_origin_count, 1)
        self.assertEqual(report.censored_by_reason[CensorReason.PAUSE], 1)

        switch = report.switches[("A", "D")]
        self.assertEqual(switch.count, 1)
        self.assertEqual(switch.delta.mean_ns, ms(30))
        self.assertEqual(len(session.events), 5)

    def test_end_while_known_hold_is_open_censors_it(self):
        session, script = self._new_session()
        script.up("A", BASE_NS)
        script.down("A", T0_NS)
        session.end(ms(100))

        report = session.report()
        a = report.keys["A"]
        self.assertEqual(a.raw_make_count, 1)
        self.assertEqual(a.observed_down_count, 1)
        self.assertEqual(a.complete_hold_count, 0)
        self.assertIsNone(a.complete_hold_durations.mean_ns)
        self.assertEqual(a.censored_count, 1)
        self.assertEqual(a.censored_known_origin_count, 1)
        self.assertEqual(a.censored_unknown_origin_count, 0)
        self.assertEqual(report.censored_by_reason[CensorReason.END], 1)
        self.assertEqual(len(session.events), 2)
        self.assertEqual(session.events[-1].classification, EventClass.OBSERVED_DOWN)

    def test_end_while_unknown_origin_hold_is_open_censors_it(self):
        session, script = self._new_session()
        script.down("A", T0_NS)
        session.end(ms(100))

        report = session.report()
        a = report.keys["A"]
        self.assertEqual(a.raw_make_count, 1)
        self.assertEqual(a.observed_down_count, 0)
        self.assertEqual(a.unknown_origin_count, 1)
        self.assertEqual(a.complete_hold_count, 0)
        self.assertEqual(a.censored_count, 1)
        self.assertEqual(a.censored_known_origin_count, 0)
        self.assertEqual(a.censored_unknown_origin_count, 1)
        self.assertEqual(a.complete_hold_durations.count, 0)
        self.assertIsNone(a.complete_hold_durations.mean_ns)
        self.assertEqual(report.censored_by_reason[CensorReason.END], 1)

    def test_devices_do_not_share_down_state_overlap_switch_or_adjacency(self):
        session, script = self._new_session()
        script.up("A", BASE_NS, device="dev-1")
        script.up("D", BASE_NS, device="dev-2")
        script.down("A", T0_NS, device="dev-1")
        script.down("D", T0_NS + ms(80), device="dev-2")
        script.up("A", T0_NS + ms(100), device="dev-1")
        script.up("D", T0_NS + ms(150), device="dev-2")
        session.end(T0_NS + ms(200))

        report = session.report()
        self.assertEqual(report.keys["A"].complete_hold_durations.mean_ns, ms(100))
        self.assertEqual(report.keys["D"].complete_hold_durations.mean_ns, ms(70))
        self.assertEqual(report.overlaps[("A", "D")].valid.count, 0)
        self.assertEqual(report.switches[("A", "D")].count, 0)
        self.assertEqual(report.switches[("D", "A")].count, 0)
        self.assertEqual(report.adjacent_down.all.count, 0)
        self.assertEqual(report.adjacent_down.by_pair[("A", "D")].count, 0)
        self.assertEqual(report.adjacent_down.by_pair[("D", "A")].count, 0)

    def test_adjacency_does_not_stitch_across_pause(self):
        session, script = self._new_session()
        script.up("A", BASE_NS)
        script.down("A", T0_NS)
        session.pause(ms(100))
        session.resume(ms(200))
        script.up("A", ms(210))
        script.down("A", ms(250))
        script.up("A", ms(300))
        session.end(ms(350))

        report = session.report()
        a = report.keys["A"]
        self.assertEqual(a.raw_make_count, 2)
        self.assertEqual(a.observed_down_count, 2)
        self.assertEqual(a.orphan_break_count, 2)
        self.assertEqual(a.complete_hold_count, 1)
        self.assertEqual(a.complete_hold_durations.mean_ns, ms(50))
        self.assertEqual(a.censored_count, 1)
        self.assertEqual(report.adjacent_down.all.count, 0)
        self.assertEqual(report.adjacent_down.by_pair[("A", "A")].count, 0)
        self.assertEqual(report.total_duration_ns, ms(350))
        self.assertEqual(report.effective_duration_ns, ms(250))

    def test_device_removal_censors_only_that_device_and_resets_its_state(self):
        session, script = self._new_session()
        for device in ("dev-1", "dev-2"):
            script.up("A", BASE_NS, device=device)
        script.down("A", T0_NS, device="dev-1")
        script.down("A", T0_NS + ms(10), device="dev-2")

        session.device_removed("dev-1", ms(100))
        script.down("A", ms(150), device="dev-1")
        script.up("A", ms(200), device="dev-2")
        script.up("A", ms(250), device="dev-1")
        session.end(ms(300))

        report = session.report()
        a = report.keys["A"]
        self.assertEqual(a.raw_make_count, 3)
        self.assertEqual(a.observed_down_count, 2)
        self.assertEqual(a.unknown_origin_count, 1)
        self.assertEqual(a.unknown_origin_closed_count, 1)
        self.assertEqual(a.complete_hold_count, 1)
        self.assertEqual(a.complete_hold_durations.mean_ns, ms(170))
        self.assertEqual(a.censored_count, 1)
        self.assertEqual(a.censored_known_origin_count, 1)
        self.assertEqual(report.censored_by_reason[CensorReason.DEVICE_REMOVED], 1)
        self.assertEqual(report.censored_by_reason[CensorReason.END], 0)
        self.assertEqual(report.effective_duration_ns, ms(300))
        self.assertEqual(len(report.segments), 1)
        self.assertEqual(
            [event.segment_id for event in session.events],
            [1, 1, 1, 1, 1, 1, 1],
        )


if __name__ == "__main__":
    unittest.main()
