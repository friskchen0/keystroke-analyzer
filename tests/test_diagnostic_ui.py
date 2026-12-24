"""Pure diagnostic-UI state/formatting tests.  No Tk window is created here."""

from __future__ import annotations

import unittest

from keystroke_analyzer.core import Session
from keystroke_analyzer.platform.windows.pipeline import (
    CapturePhase,
    DiagnosticSnapshot,
)
from keystroke_analyzer.ui.diagnostic import (
    button_states,
    status_text,
    summary_text,
)
from tests.support import SessionScript, ms


def snapshot(
    phase: CapturePhase,
    *,
    ready: bool = True,
    error: str | None = None,
    pending: str | None = None,
    report=None,
) -> DiagnosticSnapshot:
    return DiagnosticSnapshot(
        phase=phase,
        capture_ready=ready,
        error=error,
        pending_action=pending,
        event_count=0,
        pause_reason=None,
        report=report,
        notice=None,
        selected_keys=("A", "D", "S", "W"),
    )


class ButtonStateTests(unittest.TestCase):
    def test_stopped_accepts_start_only_when_source_ready(self):
        stopped = snapshot(CapturePhase.STOPPED)
        self.assertEqual(
            button_states(stopped),
            {"start": True, "pause": False, "resume": False, "end": False},
        )
        not_ready = snapshot(CapturePhase.STOPPED, ready=False)
        self.assertFalse(button_states(not_ready)["start"])

    def test_recording_paused_and_ended_states(self):
        recording = button_states(snapshot(CapturePhase.RECORDING))
        self.assertEqual(
            recording,
            {"start": False, "pause": True, "resume": False, "end": True},
        )
        paused = button_states(snapshot(CapturePhase.PAUSED))
        self.assertEqual(
            paused,
            {"start": False, "pause": False, "resume": True, "end": True},
        )
        ended = button_states(snapshot(CapturePhase.ENDED))
        self.assertEqual(
            ended,
            {"start": True, "pause": False, "resume": False, "end": False},
        )

    def test_pending_error_disables_all_commands(self):
        self.assertEqual(
            button_states(snapshot(CapturePhase.RECORDING, pending="pause")),
            {"start": False, "pause": False, "resume": False, "end": False},
        )
        self.assertEqual(
            button_states(
                snapshot(CapturePhase.ERROR, ready=False, error="failed")
            ),
            {"start": False, "pause": False, "resume": False, "end": False},
        )


class StatusTextTests(unittest.TestCase):
    def test_pending_auto_pause_and_error_text(self):
        self.assertEqual(
            status_text(snapshot(CapturePhase.RECORDING, pending="pause")),
            "正在暂停…",
        )
        paused = DiagnosticSnapshot(
            phase=CapturePhase.PAUSED,
            capture_ready=True,
            error=None,
            pending_action=None,
            event_count=0,
            pause_reason="lock",
            report=None,
            notice=None,
            selected_keys=("A",),
        )
        self.assertEqual(status_text(paused), "已暂停（系统锁屏）")
        self.assertEqual(
            status_text(snapshot(CapturePhase.ERROR, ready=False, error="failed")),
            "错误",
        )


class SummaryTests(unittest.TestCase):
    def test_read_only_summary_is_compact_and_uses_p0_report(self):
        session = Session(("A", "D", "W", "S"))
        script = SessionScript(session)
        session.start(utc_label="fixed")
        script.baseline(("A", "D", "W", "S"), ms(10))
        script.down("A", ms(100))
        script.down("D", ms(120))
        script.up("A", ms(140))
        script.up("D", ms(160))
        session.end(ms(200))
        report = session.report()
        text = summary_text(report, session.selected_keys, phase=CapturePhase.ENDED)
        self.assertIn("A: make 1", text)
        self.assertIn("A/D: 有效重叠 1 次 / 20.000 ms", text)
        self.assertIn("A→D: 1 次", text)
        self.assertIn("时长: 总 200.000 ms", text)

    def test_recording_and_stopped_have_clear_placeholders(self):
        self.assertIn(
            "记录中",
            summary_text(None, ("A",), phase=CapturePhase.RECORDING),
        )
        self.assertIn(
            "尚未开始",
            summary_text(None, ("A",), phase=CapturePhase.STOPPED),
        )
        self.assertIn(
            "错误",
            summary_text(None, ("A",), phase=CapturePhase.ERROR),
        )


if __name__ == "__main__":
    unittest.main()
