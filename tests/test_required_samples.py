"""Required fixed samples from the P0 task."""

from __future__ import annotations

import unittest
from fractions import Fraction

from keystroke_analyzer.core import Session, SessionState
from tests.support import SessionScript, ms

BASE_NS = ms(10)
T0_NS = ms(20)


class RequiredSampleTests(unittest.TestCase):
    def _new_session(self):
        session = Session()
        session.start(utc_label="2026-12-24T00:00:00Z")
        return session, SessionScript(session)

    def test_sample_one_no_overlap_positive_switch_delta(self):
        session, script = self._new_session()
        for key in ("A", "D"):
            script.up(key, BASE_NS)

        script.down("A", T0_NS)
        script.up("A", T0_NS + ms(100))
        script.down("D", T0_NS + ms(130))
        script.up("D", T0_NS + ms(200))
        session.end(T0_NS + ms(300))

        report = session.report()
        a = report.keys["A"]
        d = report.keys["D"]

        self.assertEqual(report.state, SessionState.ENDED)
        self.assertEqual(a.raw_make_count, 1)
        self.assertEqual(a.observed_down_count, 1)
        self.assertEqual(a.orphan_break_count, 1)
        self.assertEqual(a.complete_hold_count, 1)
        self.assertEqual(a.complete_hold_durations.mean_ns, Fraction(ms(100), 1))
        self.assertEqual(a.complete_hold_durations.median_ns, Fraction(ms(100), 1))
        self.assertEqual(a.complete_hold_durations.max_ns, ms(100))
        self.assertEqual(d.complete_hold_count, 1)
        self.assertEqual(d.complete_hold_durations.mean_ns, Fraction(ms(70), 1))
        self.assertEqual(d.complete_hold_durations.max_ns, ms(70))

        overlap = report.overlaps[("A", "D")]
        self.assertEqual(overlap.valid.count, 0)
        self.assertEqual(overlap.valid.total_ns, 0)
        self.assertIsNone(overlap.valid.mean_ns)
        self.assertEqual(overlap.valid.max_ns, None)

        switch = report.switches[("A", "D")]
        self.assertEqual(switch.count, 1)
        self.assertEqual(switch.delta.mean_ns, Fraction(ms(30), 1))
        self.assertEqual(switch.positive_count, 1)
        self.assertEqual(switch.negative_count, 0)
        self.assertEqual(switch.zero_count, 0)

        # This is the adjacent-down interval, distinct from switch Δ.
        adjacent = report.adjacent_down.by_pair[("A", "D")]
        self.assertEqual(adjacent.count, 1)
        self.assertEqual(adjacent.mean_ns, Fraction(ms(130), 1))

        self.assertEqual(report.effective_duration_ns, T0_NS + ms(300))
        self.assertEqual(report.total_duration_ns, T0_NS + ms(300))

    def test_sample_two_overlap_negative_switch_delta(self):
        session, script = self._new_session()
        for key in ("A", "D"):
            script.up(key, BASE_NS)

        script.down("A", T0_NS)
        script.down("D", T0_NS + ms(80))
        script.up("A", T0_NS + ms(100))
        script.up("D", T0_NS + ms(150))
        session.end(T0_NS + ms(250))

        report = session.report()
        self.assertEqual(report.keys["A"].complete_hold_durations.mean_ns, ms(100))
        self.assertEqual(report.keys["D"].complete_hold_durations.mean_ns, ms(70))

        overlap = report.overlaps[("A", "D")].valid
        self.assertEqual(overlap.count, 1)
        self.assertEqual(overlap.total_ns, ms(20))
        self.assertEqual(overlap.mean_ns, ms(20))

        switch = report.switches[("A", "D")]
        self.assertEqual(switch.count, 1)
        self.assertEqual(switch.delta.mean_ns, Fraction(-ms(20), 1))
        self.assertEqual(switch.positive_count, 0)
        self.assertEqual(switch.negative_count, 1)
        self.assertEqual(switch.zero_count, 0)

        adjacent = report.adjacent_down.by_pair[("A", "D")]
        self.assertEqual(adjacent.mean_ns, ms(80))

    def test_sample_three_short_reverse_press_is_overlap_not_switch(self):
        session, script = self._new_session()
        for key in ("A", "D"):
            script.up(key, BASE_NS)

        script.down("A", T0_NS)
        script.down("D", T0_NS + ms(50))
        script.up("D", T0_NS + ms(80))
        script.up("A", T0_NS + ms(100))
        session.end(T0_NS + ms(150))

        report = session.report()
        overlap = report.overlaps[("A", "D")].valid
        self.assertEqual(overlap.count, 1)
        self.assertEqual(overlap.total_ns, ms(30))
        self.assertEqual(overlap.mean_ns, ms(30))

        switch = report.switches[("A", "D")]
        self.assertEqual(switch.count, 0)
        self.assertEqual(switch.delta.count, 0)
        self.assertIsNone(switch.delta.mean_ns)
        self.assertEqual(switch.positive_count, 0)
        self.assertEqual(switch.negative_count, 0)
        self.assertEqual(switch.zero_count, 0)
        self.assertEqual(report.switch_cancellations.reverse_key_released_first, 1)

        self.assertEqual(report.keys["A"].complete_hold_durations.mean_ns, ms(100))
        self.assertEqual(report.keys["D"].complete_hold_durations.mean_ns, ms(30))

    def test_w_s_mirror_of_sample_two(self):
        session, script = self._new_session()
        for key in ("W", "S"):
            script.up(key, BASE_NS)

        script.down("W", T0_NS)
        script.down("S", T0_NS + ms(80))
        script.up("W", T0_NS + ms(100))
        script.up("S", T0_NS + ms(150))
        session.end(T0_NS + ms(250))

        report = session.report()
        self.assertEqual(report.keys["W"].complete_hold_durations.mean_ns, ms(100))
        self.assertEqual(report.keys["S"].complete_hold_durations.mean_ns, ms(70))

        overlap = report.overlaps[("W", "S")].valid
        self.assertEqual(overlap.count, 1)
        self.assertEqual(overlap.total_ns, ms(20))

        switch = report.switches[("W", "S")]
        self.assertEqual(switch.count, 1)
        self.assertEqual(switch.delta.mean_ns, ms(-20))
        self.assertEqual(switch.negative_count, 1)
        self.assertEqual(report.adjacent_down.by_pair[("W", "S")].mean_ns, ms(80))

        # A/D must not receive the W/S data.
        self.assertEqual(report.overlaps[("A", "D")].valid.count, 0)
        self.assertEqual(report.switches[("A", "D")].count, 0)

    def test_all_four_direction_pairs_complete_a_switch(self):
        for old_key, new_key in (
            ("A", "D"),
            ("D", "A"),
            ("W", "S"),
            ("S", "W"),
        ):
            with self.subTest(old_key=old_key, new_key=new_key):
                session, script = self._new_session()
                for key in (old_key, new_key):
                    script.up(key, BASE_NS)

                script.down(old_key, T0_NS)
                script.up(old_key, T0_NS + ms(100))
                script.down(new_key, T0_NS + ms(130))
                script.up(new_key, T0_NS + ms(200))
                session.end(T0_NS + ms(250))

                switch = session.report().switches[(old_key, new_key)]
                self.assertEqual(switch.count, 1)
                self.assertEqual(switch.delta.mean_ns, ms(30))
                self.assertEqual(switch.positive_count, 1)
                self.assertEqual(switch.negative_count, 0)
                self.assertEqual(switch.zero_count, 0)


if __name__ == "__main__":
    unittest.main()
