"""Retained control-boundary records and deterministic replay tests."""

from __future__ import annotations

import unittest

from keystroke_analyzer.core import (
    CensorReason,
    ControlKind,
    ControlRecord,
    InvalidInputError,
    Session,
    SessionState,
)
from tests.support import SessionScript, ms

BASE_NS = ms(10)


class ControlReplayTests(unittest.TestCase):
    def test_control_records_replay_device_removal_pause_resume_and_end(self):
        label = "2026-12-24T01:02:03Z"
        session = Session()
        session.start(utc_label=label)
        script = SessionScript(session)
        script.up("A", BASE_NS, device="dev-1")
        script.up("A", BASE_NS, device="dev-2")
        script.down("A", ms(20), device="dev-1")
        script.down("A", ms(30), device="dev-2")
        session.device_removed("dev-1", ms(40))
        script.down("A", ms(50), device="dev-1")
        session.pause(ms(60))
        self.assertIsNone(script.up("A", ms(70), device="dev-1"))
        session.resume(ms(80))
        script.up("A", ms(90), device="dev-2")
        script.up("A", ms(100), device="dev-1")
        session.end(ms(110))

        controls = session.control_records
        self.assertEqual(
            controls,
            (
                ControlRecord(
                    ControlKind.START,
                    0,
                    None,
                    utc_label=label,
                ),
                ControlRecord(
                    ControlKind.DEVICE_REMOVED,
                    ms(40),
                    4,
                    device_id="dev-1",
                ),
                ControlRecord(ControlKind.PAUSE, ms(60), 5),
                ControlRecord(ControlKind.RESUME, ms(80), 5),
                ControlRecord(ControlKind.END, ms(110), 8),
            ),
        )
        self.assertEqual([event.seq for event in session.events], [1, 2, 3, 4, 5, 7, 8])

        original_report = session.report()
        a = original_report.keys["A"]
        self.assertEqual(a.raw_make_count, 3)
        self.assertEqual(a.observed_down_count, 2)
        self.assertEqual(a.unknown_origin_count, 1)
        self.assertEqual(a.orphan_break_count, 4)
        self.assertEqual(a.complete_hold_count, 0)
        self.assertEqual(a.unknown_origin_closed_count, 0)
        self.assertEqual(a.censored_count, 3)
        self.assertEqual(a.censored_known_origin_count, 2)
        self.assertEqual(a.censored_unknown_origin_count, 1)
        self.assertIsNone(a.complete_hold_durations.mean_ns)
        self.assertEqual(original_report.censored_by_reason[CensorReason.DEVICE_REMOVED], 1)
        self.assertEqual(original_report.censored_by_reason[CensorReason.PAUSE], 2)
        self.assertEqual(original_report.total_duration_ns, ms(110))
        self.assertEqual(original_report.effective_duration_ns, ms(90))

        replayed = Session.replay(
            session.selected_keys,
            session.events,
            session.control_records,
        )
        self.assertEqual(replayed.state, SessionState.ENDED)
        self.assertEqual(replayed.events, session.events)
        self.assertEqual(replayed.control_records, session.control_records)
        self.assertEqual(replayed.report(), original_report)
        self.assertEqual(replayed.report().utc_label, label)
        self.assertFalse(
            any(
                event.action.value == "break"
                for event in replayed.events
                if event.t_rel_ns in (ms(40), ms(60))
            )
        )

    def test_replay_preserves_event_before_same_timestamp_pause(self):
        session = Session()
        session.start()
        script = SessionScript(session)
        script.up("A", BASE_NS)
        script.down("A", ms(20))
        session.pause(ms(20))
        session.end(ms(30))

        original_report = session.report()
        self.assertEqual(original_report.keys["A"].observed_down_count, 1)
        self.assertEqual(original_report.keys["A"].censored_known_origin_count, 1)
        self.assertEqual(session.control_records[1].kind, ControlKind.PAUSE)
        self.assertEqual(session.control_records[1].after_seq, 2)

        replayed = Session.replay(
            session.selected_keys,
            session.events,
            session.control_records,
        )
        self.assertEqual(replayed.events, session.events)
        self.assertEqual(replayed.control_records, session.control_records)
        self.assertEqual(replayed.report(), original_report)

    def test_replay_rejects_controls_that_reference_missing_events(self):
        session = Session()
        session.start()
        script = SessionScript(session)
        script.up("A", BASE_NS)
        session.pause(ms(20))
        session.end(ms(30))

        with self.assertRaises(InvalidInputError):
            Session.replay(
                session.selected_keys,
                (),
                session.control_records,
            )

    def test_replay_preserves_device_removal_before_same_timestamp_event(self):
        session = Session()
        session.start()
        script = SessionScript(session)
        script.up("A", BASE_NS)
        session.device_removed("dev-1", ms(20))
        script.down("A", ms(20))
        session.end(ms(30))

        self.assertEqual(session.control_records[1].kind, ControlKind.DEVICE_REMOVED)
        self.assertEqual(session.control_records[1].after_seq, 1)
        report = session.report()
        self.assertEqual(report.keys["A"].observed_down_count, 0)
        self.assertEqual(report.keys["A"].unknown_origin_count, 1)
        self.assertEqual(report.keys["A"].censored_unknown_origin_count, 1)
        self.assertEqual(report.censored_by_reason[CensorReason.DEVICE_REMOVED], 0)
        self.assertEqual(report.censored_by_reason[CensorReason.END], 1)

        replayed = Session.replay(
            session.selected_keys,
            session.events,
            session.control_records,
        )
        self.assertEqual(replayed.events, session.events)
        self.assertEqual(replayed.report(), report)


if __name__ == "__main__":
    unittest.main()
