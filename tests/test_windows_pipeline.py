"""Offline P1 adapter/processor/controller tests (no Windows APIs)."""

from __future__ import annotations

import time
import unittest
from unittest.mock import PropertyMock, patch

from keystroke_analyzer.core import (
    Action,
    CensorReason,
    ControlKind,
    KeyInput,
    Session,
)
from keystroke_analyzer.platform.windows.app import start_capture_source
from keystroke_analyzer.platform.windows.pipeline import (
    CaptureController,
    CapturePhase,
    ControllerError,
    MailboxClosed,
    MailboxFailed,
    OperationMailbox,
    SessionProcessor,
)
from keystroke_analyzer.platform.windows.records import CapturedKey
from tests.support import SCAN_CODES, ms

BASE = 1_000_000_000
SCAN = {**SCAN_CODES, "UP": 0x48}


def captured(
    seq: int,
    offset_ms: int,
    key: str = "A",
    action: Action = Action.MAKE,
    *,
    device: str = "dev-1",
    e0: bool = False,
    e1: bool = False,
    base: int = BASE,
) -> CapturedKey:
    return CapturedKey(
        seq=seq,
        captured_ns=base + ms(offset_ms),
        device_id=device,
        key=key,
        action=action,
        scan_code=SCAN[key],
        e0=e0,
        e1=e1,
    )


class SessionProcessorTests(unittest.TestCase):
    def test_event_count_tracks_pause_resume_end_and_new_session(self):
        processor = SessionProcessor(("A",))
        self.assertEqual(processor.event_count, 0)
        self.assertTrue(processor.start(BASE))
        self.assertEqual(processor.event_count, 0)
        self.assertTrue(processor.ingest(captured(1, 10)))
        self.assertEqual(processor.event_count, 1)
        self.assertTrue(processor.pause(BASE + ms(20), "user"))
        self.assertEqual(processor.event_count, 1)
        self.assertFalse(processor.ingest(captured(2, 30)))
        self.assertEqual(processor.event_count, 1)
        self.assertTrue(processor.resume(BASE + ms(40)))
        self.assertEqual(processor.event_count, 1)
        self.assertFalse(processor.ingest(captured(3, 35)))
        self.assertEqual(processor.event_count, 1)
        self.assertTrue(processor.ingest(captured(4, 50)))
        self.assertEqual(processor.event_count, 2)
        self.assertTrue(processor.end(BASE + ms(60)))
        self.assertEqual(processor.event_count, 2)
        self.assertTrue(processor.start(BASE + ms(100)))
        self.assertEqual(processor.event_count, 0)

    def test_event_count_does_not_copy_session_history(self):
        processor = SessionProcessor(("A",))
        processor.start(BASE)
        with patch.object(Session, "events", new_callable=PropertyMock) as events_property:
            events_property.side_effect = AssertionError(
                "event_count must not copy or scan Session.events"
            )
            self.assertTrue(processor.ingest(captured(1, 10)))
            self.assertEqual(processor.event_count, 1)

    def test_relative_time_repeat_classification_and_replay(self):
        processor = SessionProcessor(("W", "A", "S", "D"))
        self.assertTrue(processor.start(BASE, utc_label="fixed-start"))
        self.assertTrue(processor.ingest(captured(1, 10, action=Action.BREAK)))
        self.assertTrue(processor.ingest(captured(2, 20)))
        self.assertTrue(processor.ingest(captured(3, 30)))
        self.assertTrue(processor.ingest(captured(4, 40, action=Action.BREAK)))
        self.assertTrue(processor.end(BASE + ms(100)))

        report = processor.report()
        self.assertIsNotNone(report)
        self.assertEqual(report.utc_label, "fixed-start")
        self.assertEqual(processor.event_count, 4)
        a_report = report.keys["A"]
        self.assertEqual(a_report.raw_make_count, 2)
        self.assertEqual(a_report.observed_down_count, 1)
        self.assertEqual(a_report.repeated_make_count, 1)
        self.assertEqual(a_report.complete_hold_count, 1)
        self.assertEqual(a_report.orphan_break_count, 1)
        self.assertEqual(a_report.complete_hold_durations.total_ns, ms(20))

        replayed = processor.replay()
        self.assertIsNotNone(replayed)
        self.assertEqual(replayed.report(), report)
        self.assertEqual([event.t_rel_ns for event in replayed.events],
                         [ms(10), ms(20), ms(30), ms(40)])
        self.assertEqual(
            [record.kind for record in replayed.control_records],
            [ControlKind.START, ControlKind.END],
        )

    def test_event_before_start_is_not_ingested(self):
        processor = SessionProcessor(("A",))
        processor.start(BASE)
        before = captured(1, 0, base=BASE - 1)
        self.assertFalse(processor.ingest(before))
        self.assertEqual(processor.event_count, 0)
        self.assertTrue(processor.end(BASE + ms(1)))

    def test_pause_ack_gate_blocks_paused_and_pre_resume_events(self):
        processor = SessionProcessor(("A",))
        processor.start(BASE)
        self.assertTrue(processor.ingest(captured(1, 50, action=Action.BREAK)))
        self.assertTrue(processor.ingest(captured(2, 100)))
        self.assertTrue(processor.ingest(captured(3, 200, action=Action.BREAK)))
        self.assertTrue(processor.pause(BASE + ms(300), "user"))
        self.assertEqual(processor.phase, CapturePhase.PAUSED)
        self.assertFalse(processor.ingest(captured(4, 400)))
        self.assertTrue(processor.resume(BASE + ms(500)))
        self.assertEqual(processor.phase, CapturePhase.RECORDING)
        # Captured before the resume boundary although processed after it.
        self.assertFalse(processor.ingest(captured(5, 450)))
        self.assertTrue(processor.ingest(captured(6, 550, action=Action.BREAK)))
        self.assertTrue(processor.ingest(captured(7, 600)))
        self.assertTrue(processor.end(BASE + ms(700)))

        report = processor.report()
        self.assertIsNotNone(report)
        a_report = report.keys["A"]
        self.assertEqual(a_report.raw_make_count, 2)
        self.assertEqual(a_report.observed_down_count, 2)
        self.assertEqual(a_report.unknown_origin_count, 0)
        self.assertEqual(a_report.orphan_break_count, 2)
        self.assertEqual(a_report.complete_hold_count, 1)
        self.assertEqual(a_report.censored_known_origin_count, 1)
        self.assertEqual(processor.event_count, 5)
        self.assertEqual(processor.replay().report(), report)
        self.assertEqual(
            [event.seq for event in processor.replay().events],
            [1, 2, 3, 6, 7],
        )

    def test_device_removal_and_auto_pause_are_boundaries(self):
        processor = SessionProcessor(("A",))
        processor.start(BASE)
        self.assertTrue(processor.ingest(captured(1, 10, action=Action.BREAK)))
        self.assertTrue(processor.ingest(captured(2, 20, action=Action.BREAK, device="dev-2")))
        self.assertTrue(processor.ingest(captured(3, 30, device="dev-1")))
        self.assertTrue(processor.ingest(captured(4, 40, device="dev-2")))
        self.assertTrue(processor.device_removed("dev-1", BASE + ms(50)))
        self.assertTrue(processor.pause(BASE + ms(60), "lock"))
        self.assertEqual(processor.phase, CapturePhase.PAUSED)
        self.assertEqual(processor.pause_reason, "lock")
        self.assertFalse(processor.ingest(captured(5, 70, action=Action.BREAK, device="dev-2")))
        # No source unlock callback exists; an event must not resurrect recording.
        self.assertEqual(processor.phase, CapturePhase.PAUSED)

        report = processor.report()
        a_report = report.keys["A"]
        self.assertEqual(a_report.censored_count, 2)
        self.assertEqual(report.censored_by_reason[CensorReason.DEVICE_REMOVED], 1)
        self.assertEqual(report.censored_by_reason[CensorReason.PAUSE], 1)
        replayed = processor.replay()
        self.assertIsNotNone(replayed)
        self.assertEqual(replayed.report(), report)
        self.assertEqual(
            [record.kind for record in replayed.control_records],
            [
                ControlKind.START,
                ControlKind.DEVICE_REMOVED,
                ControlKind.PAUSE,
            ],
        )

    def test_e0_is_preserved_and_e1_payload_remains_in_the_core_model(self):
        processor = SessionProcessor(("UP", "A"))
        processor.start(BASE)
        self.assertTrue(
            processor.ingest(
                captured(1, 10, key="UP", action=Action.BREAK, e0=True)
            )
        )
        self.assertTrue(processor.ingest(captured(2, 20, key="UP", e0=True)))
        processor.end(BASE + ms(30))
        up = processor.replay().events[0]
        self.assertTrue(up.extended)
        self.assertTrue(up.e0)
        self.assertFalse(up.e1)

        # E1 is not mapped by P1; this separately protects the P0 metadata
        # contract used to retain exact prefix bits if it is extended later.
        session = Session(("UP",))
        session.start(utc_label="metadata")
        session.ingest(
            KeyInput(
                seq=1,
                t_rel_ns=1,
                device_id="dev-1",
                scan_code=0x45,
                extended=True,
                key="UP",
                action=Action.MAKE,
                e0=False,
                e1=True,
            )
        )
        session.end(2)
        replayed = Session.replay(
            session.selected_keys, session.events, session.control_records
        )
        self.assertTrue(replayed.events[0].e1)
        self.assertFalse(replayed.events[0].e0)

    def test_new_session_after_end_is_independent(self):
        processor = SessionProcessor(("A",))
        processor.start(BASE)
        processor.ingest(captured(1, 10))
        processor.end(BASE + ms(20))
        self.assertEqual(processor.phase, CapturePhase.ENDED)
        self.assertTrue(processor.start(BASE + ms(100)))
        self.assertEqual(processor.phase, CapturePhase.RECORDING)
        self.assertEqual(processor.event_count, 0)
        self.assertIsNone(processor.report().utc_label)


class OperationMailboxTests(unittest.TestCase):
    class Clock:
        def __init__(self, value: int = 0) -> None:
            self.value = value

        def __call__(self) -> int:
            return self.value

    def test_event_overflow_is_fatal_and_loses_no_control_ack(self):
        clock = self.Clock(123)
        mailbox = OperationMailbox(max_events=1, max_controls=1, clock=clock)
        self.assertTrue(mailbox.put_event(captured(1, 0)))
        self.assertFalse(mailbox.put_event(captured(2, 1)))
        self.assertEqual(mailbox.failure_message, "输入队列溢出")
        self.assertEqual(mailbox.failure_timestamp_ns, 123)
        self.assertIsNone(mailbox.put_control(ControlKind.PAUSE))
        with self.assertRaises(MailboxFailed) as raised:
            mailbox.get()
        self.assertEqual(raised.exception.message, "输入队列溢出")

    def test_control_timestamps_are_assigned_at_enqueue(self):
        clock = self.Clock(10)
        mailbox = OperationMailbox(max_events=4, max_controls=4, clock=clock)
        first = mailbox.put_control(ControlKind.START)
        clock.value = 20
        second = mailbox.put_control(ControlKind.PAUSE)
        self.assertEqual(first.timestamp_ns, 10)
        self.assertEqual(second.timestamp_ns, 20)
        self.assertEqual(mailbox.get().kind, ControlKind.START)
        self.assertEqual(mailbox.get().timestamp_ns, 20)

    def test_control_overflow_and_close_are_not_silent(self):
        mailbox = OperationMailbox(max_events=2, max_controls=1)
        self.assertIsNotNone(mailbox.put_control(ControlKind.START))
        self.assertIsNone(mailbox.put_control(ControlKind.PAUSE))
        self.assertEqual(mailbox.failure_message, "控制队列溢出")
        mailbox.close()
        with self.assertRaises(MailboxFailed):
            mailbox.get()

        clean = OperationMailbox(max_events=2, max_controls=2)
        clean.close()
        with self.assertRaises(MailboxClosed):
            clean.get()


class ControllerOverflowTests(unittest.TestCase):
    def test_submit_key_overflow_is_visible_without_a_worker(self):
        controller = CaptureController(("A",), max_events=1)
        self.addCleanup(controller.shutdown)
        self.assertTrue(controller.submit_key(captured(1, 0)))
        self.assertFalse(controller.submit_key(captured(2, 1)))
        snapshot = controller.snapshot()
        self.assertIs(snapshot.phase, CapturePhase.ERROR)
        self.assertEqual(snapshot.error, "输入队列溢出")
        self.assertIsNone(snapshot.pending_action)


class ControllerTests(unittest.TestCase):
    class Clock:
        def __init__(self, value: int = 0) -> None:
            self.value = value

        def __call__(self) -> int:
            return self.value

    def setUp(self) -> None:
        self.clock = self.Clock(BASE)
        self.controller = CaptureController(
            ("W", "A", "S", "D"),
            clock=self.clock,
            max_events=64,
            max_controls=8,
            utc_label_factory=lambda: "fixed",
        )
        self.controller.start_worker()
        self.addCleanup(self._shutdown)

    def _shutdown(self) -> None:
        try:
            self.controller.shutdown()
        except Exception:
            pass

    def _wait(self, predicate, *, timeout: float = 2.0) -> None:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if predicate():
                return
            time.sleep(0.002)
        self.fail("controller state did not arrive")

    def test_start_is_rejected_until_source_is_ready(self):
        with self.assertRaises(ControllerError):
            self.controller.start_session()
        self.controller.mark_source_ready()
        self.clock.value = BASE
        self.controller.start_session()
        self._wait(lambda: self.controller.snapshot().phase is CapturePhase.RECORDING)

    def test_pause_ack_and_later_events_do_not_enter_session(self):
        self.controller.mark_source_ready()
        self.clock.value = BASE
        self.controller.start_session()
        self._wait(
            lambda: self.controller.snapshot().phase is CapturePhase.RECORDING
            and self.controller.snapshot().pending_action is None
        )
        self.assertTrue(self.controller.submit_key(captured(1, 100)))
        self._wait(lambda: self.controller.snapshot().event_count == 1)

        self.clock.value = BASE + ms(200)
        self.controller.pause_session()
        self._wait(
            lambda: self.controller.snapshot().phase is CapturePhase.PAUSED
            and self.controller.snapshot().pending_action is None
        )
        self.assertEqual(self.controller.snapshot().pause_reason, "user")
        self.assertTrue(
            self.controller.submit_key(captured(2, 300, action=Action.BREAK))
        )
        self.clock.value = BASE + ms(400)
        self.controller.end_session()
        self._wait(
            lambda: self.controller.snapshot().phase is CapturePhase.ENDED
            and self.controller.snapshot().pending_action is None
        )
        snapshot = self.controller.snapshot()
        self.assertEqual(snapshot.event_count, 1)
        a_report = snapshot.report.keys["A"]
        self.assertEqual(a_report.raw_make_count, 1)
        self.assertEqual(a_report.censored_unknown_origin_count, 1)

    def test_source_error_is_visible_and_blocks_further_commands(self):
        self.controller.mark_source_ready()
        self.clock.value = BASE
        self.controller.start_session()
        self._wait(lambda: self.controller.snapshot().phase is CapturePhase.RECORDING)
        self.controller.report_source_error("simulated registration failure")
        self._wait(lambda: self.controller.snapshot().phase is CapturePhase.ERROR)
        snapshot = self.controller.snapshot()
        self.assertEqual(snapshot.error, "simulated registration failure")
        self.assertIsNone(snapshot.pending_action)
        with self.assertRaises(ControllerError):
            self.controller.start_session()

    def test_worker_exception_becomes_error_instead_of_recording(self):
        self.controller.mark_source_ready()
        self.clock.value = BASE
        self.controller.start_session()
        self._wait(lambda: self.controller.snapshot().phase is CapturePhase.RECORDING)
        self.assertTrue(self.controller.submit_key(captured(1, 100)))
        self._wait(lambda: self.controller.snapshot().event_count == 1)
        # A synthetic out-of-order event reaches P0 and raises; the worker must
        # fail closed rather than continue displaying a normal recording state.
        self.assertTrue(self.controller.submit_key(captured(2, 50, action=Action.BREAK)))
        self._wait(lambda: self.controller.snapshot().phase is CapturePhase.ERROR)
        self.assertIn("采集处理线程异常", self.controller.snapshot().error)

    def test_auto_pause_reason_and_explicit_resume(self):
        self.controller.mark_source_ready()
        self.clock.value = BASE
        self.controller.start_session()
        self._wait(lambda: self.controller.snapshot().phase is CapturePhase.RECORDING)
        self.assertTrue(self.controller.submit_auto_pause("lock"))
        self._wait(
            lambda: self.controller.snapshot().phase is CapturePhase.PAUSED
            and self.controller.snapshot().pending_action is None
        )
        self.assertEqual(self.controller.snapshot().pause_reason, "lock")
        self.clock.value = BASE + ms(100)
        self.controller.resume_session()
        self._wait(lambda: self.controller.snapshot().phase is CapturePhase.RECORDING)
        self.assertIsNone(self.controller.snapshot().pause_reason)


class StartupFailureTests(unittest.TestCase):
    class FailingSource:
        def start(self) -> None:
            raise RuntimeError("register failed")

    class GoodSource:
        def start(self) -> None:
            return None

    class StubController:
        def __init__(self) -> None:
            self.errors: list[str] = []
            self.ready = False

        def report_source_error(self, message: str) -> None:
            self.errors.append(message)

        def mark_source_ready(self) -> None:
            self.ready = True

    def test_start_failure_is_reported_and_not_ready(self):
        controller = self.StubController()
        self.assertFalse(start_capture_source(self.FailingSource(), controller))
        self.assertFalse(controller.ready)
        self.assertEqual(len(controller.errors), 1)
        self.assertIn("register failed", controller.errors[0])

    def test_success_marks_source_ready(self):
        controller = self.StubController()
        self.assertTrue(start_capture_source(self.GoodSource(), controller))
        self.assertTrue(controller.ready)
        self.assertEqual(controller.errors, [])


if __name__ == "__main__":
    unittest.main()
