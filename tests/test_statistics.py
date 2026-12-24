"""Statistical summaries, empty samples, medians, and integer precision."""

from __future__ import annotations

import unittest
from fractions import Fraction

from keystroke_analyzer.core import (
    CensorReason,
    DurationStats,
    SegmentEndReason,
    Session,
    SessionState,
)
from tests.support import SessionScript, ms

BASE_NS = ms(10)
T0_NS = ms(20)


class StatisticsTests(unittest.TestCase):
    def _new_session(self):
        session = Session()
        session.start(utc_label="2026-12-24T00:00:00Z")
        return session, SessionScript(session)

    def test_empty_session_uses_zero_counts_and_null_means(self):
        session = Session()
        session.start(utc_label="2026-12-24T00:00:00Z")
        session.end(0)
        report = session.report()

        self.assertEqual(report.state, SessionState.ENDED)
        self.assertTrue(report.started)
        self.assertTrue(report.ended)
        self.assertEqual(session.events, ())
        self.assertEqual(report.total_duration_ns, 0)
        self.assertEqual(report.effective_duration_ns, 0)
        self.assertEqual(len(report.segments), 1)
        self.assertEqual(report.segments[0].segment_id, 1)
        self.assertEqual(report.segments[0].started_ns, 0)
        self.assertEqual(report.segments[0].ended_ns, 0)
        self.assertEqual(report.segments[0].end_reason, SegmentEndReason.END)

        for key in ("A", "D", "S", "W"):
            key_report = report.keys[key]
            self.assertEqual(key_report.raw_make_count, 0)
            self.assertEqual(key_report.observed_down_count, 0)
            self.assertEqual(key_report.repeated_make_count, 0)
            self.assertEqual(key_report.unknown_origin_count, 0)
            self.assertEqual(key_report.orphan_break_count, 0)
            self.assertEqual(key_report.complete_hold_count, 0)
            self.assertEqual(key_report.censored_count, 0)
            self.assertEqual(key_report.complete_hold_durations.count, 0)
            self.assertEqual(key_report.complete_hold_durations.total_ns, 0)
            self.assertIsNone(key_report.complete_hold_durations.mean_ns)
            self.assertIsNone(key_report.complete_hold_durations.median_ns)
            self.assertIsNone(key_report.complete_hold_durations.min_ns)
            self.assertIsNone(key_report.complete_hold_durations.max_ns)

        for pair in (("A", "D"), ("W", "S")):
            overlap = report.overlaps[pair]
            self.assertEqual(overlap.valid.count, 0)
            self.assertEqual(overlap.valid.total_ns, 0)
            self.assertIsNone(overlap.valid.mean_ns)
            self.assertIsNone(overlap.censored.mean_ns)
            self.assertIsNone(overlap.unknown_origin_excluded.mean_ns)

        for pair in (("A", "D"), ("D", "A"), ("W", "S"), ("S", "W")):
            switch = report.switches[pair]
            self.assertEqual(switch.count, 0)
            self.assertEqual(switch.delta.count, 0)
            self.assertIsNone(switch.delta.mean_ns)
            self.assertEqual(switch.positive_count, 0)
            self.assertEqual(switch.negative_count, 0)
            self.assertEqual(switch.zero_count, 0)

        adjacent = report.adjacent_down
        self.assertEqual(adjacent.all.count, 0)
        self.assertIsNone(adjacent.all.mean_ns)
        self.assertEqual(adjacent.cross_key.count, 0)
        self.assertIsNone(adjacent.cross_key.mean_ns)
        self.assertEqual(adjacent.same_key.count, 0)
        self.assertIsNone(adjacent.same_key.mean_ns)
        self.assertEqual(len(adjacent.by_pair), 16)
        for pair_stats in adjacent.by_pair.values():
            self.assertEqual(pair_stats.count, 0)
            self.assertIsNone(pair_stats.mean_ns)

        self.assertEqual(report.switch_cancellations.total, 0)
        self.assertTrue(all(value == 0 for value in report.censored_by_reason.values()))
        self.assertEqual(set(report.censored_by_reason), set(CensorReason))

    def test_report_before_start_has_no_segments_and_null_means(self):
        report = Session().report()
        self.assertEqual(report.state, SessionState.NOT_STARTED)
        self.assertFalse(report.started)
        self.assertFalse(report.ended)
        self.assertEqual(report.segments, ())
        self.assertEqual(report.total_duration_ns, 0)
        self.assertEqual(report.effective_duration_ns, 0)
        self.assertEqual(report.keys["A"].raw_make_count, 0)
        self.assertIsNone(report.keys["A"].complete_hold_durations.mean_ns)
        self.assertEqual(report.overlaps[("A", "D")].valid.count, 0)
        self.assertEqual(report.switches[("A", "D")].count, 0)

    def test_adjacent_down_sequence_is_filtered_before_adjacency(self):
        session, script = self._new_session()
        script.up("A", BASE_NS)
        script.down("A", T0_NS)
        script.down("D", T0_NS + ms(10))
        script.up("D", T0_NS + ms(20))
        script.down("D", T0_NS + ms(30))
        script.up("D", T0_NS + ms(40))
        script.up("A", T0_NS + ms(50))
        session.end(ms(100))

        report = session.report()
        # The unknown-origin D make is not an eligible down, so the eligible
        # sequence is A@20ms then D@50ms.  This is a deliberate P0 rule.
        adjacent = report.adjacent_down.by_pair[("A", "D")]
        self.assertEqual(adjacent.count, 1)
        self.assertEqual(adjacent.mean_ns, ms(30))

        self.assertEqual(report.keys["D"].unknown_origin_count, 1)
        self.assertEqual(report.keys["D"].observed_down_count, 1)
        self.assertEqual(report.keys["D"].unknown_origin_closed_count, 1)
        self.assertEqual(report.keys["D"].complete_hold_count, 1)
        self.assertEqual(report.keys["D"].complete_hold_durations.mean_ns, ms(10))
        self.assertEqual(report.keys["A"].complete_hold_durations.mean_ns, ms(50))

        overlap = report.overlaps[("A", "D")]
        self.assertEqual(overlap.valid.count, 1)
        self.assertEqual(overlap.valid.mean_ns, ms(10))
        self.assertEqual(overlap.unknown_origin_excluded.count, 1)
        self.assertEqual(overlap.unknown_origin_excluded.mean_ns, ms(10))
        self.assertEqual(report.switches[("A", "D")].count, 0)

    def test_even_count_median_uses_average_of_middle_values(self):
        session, script = self._new_session()
        script.up("A", BASE_NS)
        script.down("A", T0_NS)
        script.up("A", T0_NS + ms(10))
        script.down("A", T0_NS + ms(20))
        script.up("A", T0_NS + ms(40))
        script.down("A", T0_NS + ms(50))
        script.up("A", T0_NS + ms(80))
        script.down("A", T0_NS + ms(90))
        script.up("A", T0_NS + ms(130))
        session.end(ms(200))

        report = session.report()
        a = report.keys["A"]
        durations = a.complete_hold_durations
        self.assertEqual(a.raw_make_count, 4)
        self.assertEqual(a.observed_down_count, 4)
        self.assertEqual(a.complete_hold_count, 4)
        self.assertEqual(durations.count, 4)
        self.assertEqual(durations.total_ns, ms(100))
        self.assertEqual(durations.mean_ns, Fraction(ms(25), 1))
        self.assertEqual(durations.median_ns, Fraction(ms(25), 1))
        self.assertEqual(durations.min_ns, ms(10))
        self.assertEqual(durations.max_ns, ms(40))

        # Four distinct presses of the same key produce three adjacent-down
        # intervals; the same-key series is separate from cross-key series.
        same_key = report.adjacent_down.by_pair[("A", "A")]
        self.assertEqual(same_key.count, 3)
        self.assertEqual(same_key.mean_ns, Fraction(ms(30), 1))
        self.assertEqual(same_key.median_ns, Fraction(ms(30), 1))
        self.assertEqual(same_key.max_ns, ms(40))
        self.assertEqual(report.adjacent_down.same_key.count, 3)
        self.assertEqual(report.adjacent_down.cross_key.count, 0)
        self.assertEqual(report.adjacent_down.all.count, 3)

    def test_large_integer_hold_duration_is_exact(self):
        base = 1 << 60
        duration = (1 << 62) + 7
        session, script = self._new_session()
        script.up("A", base)
        script.down("A", base + 3)
        script.up("A", base + 3 + duration)
        end = base + 3 + duration + 11
        session.end(end)

        report = session.report()
        a = report.keys["A"]
        stats = a.complete_hold_durations
        self.assertEqual(a.complete_hold_count, 1)
        self.assertEqual(stats.count, 1)
        self.assertEqual(stats.total_ns, duration)
        self.assertEqual(stats.mean_ns, Fraction(duration, 1))
        self.assertEqual(stats.median_ns, Fraction(duration, 1))
        self.assertEqual(stats.min_ns, duration)
        self.assertEqual(stats.max_ns, duration)
        self.assertEqual(report.total_duration_ns, end)
        self.assertEqual(report.effective_duration_ns, end)

    def test_large_integer_switch_delta_and_adjacent_interval_are_exact(self):
        base = 1 << 60
        a_down = base + 5
        a_up = a_down + 1_000
        delta = (1 << 53) + 9
        d_down = a_up + delta
        d_up = d_down + 100
        end = d_up + 1

        session, script = self._new_session()
        for key in ("A", "D"):
            script.up(key, base)
        script.down("A", a_down)
        script.up("A", a_up)
        script.down("D", d_down)
        script.up("D", d_up)
        session.end(end)

        report = session.report()
        switch = report.switches[("A", "D")]
        self.assertEqual(switch.count, 1)
        self.assertEqual(switch.delta.mean_ns, Fraction(delta, 1))
        self.assertEqual(switch.delta.max_ns, delta)
        self.assertEqual(switch.positive_count, 1)
        self.assertEqual(
            report.adjacent_down.by_pair[("A", "D")].mean_ns,
            Fraction(1_000 + delta, 1),
        )

    def test_duration_stats_directly_handles_even_median_and_empty_values(self):
        empty = DurationStats.from_values([])
        self.assertEqual(empty.count, 0)
        self.assertEqual(empty.total_ns, 0)
        self.assertIsNone(empty.mean_ns)
        self.assertIsNone(empty.median_ns)
        self.assertIsNone(empty.min_ns)
        self.assertIsNone(empty.max_ns)

        stats = DurationStats.from_values([4, 1, 3, 2])
        self.assertEqual(stats.count, 4)
        self.assertEqual(stats.total_ns, 10)
        self.assertEqual(stats.mean_ns, Fraction(5, 2))
        self.assertEqual(stats.median_ns, Fraction(5, 2))
        self.assertEqual(stats.min_ns, 1)
        self.assertEqual(stats.max_ns, 4)


if __name__ == "__main__":
    unittest.main()
