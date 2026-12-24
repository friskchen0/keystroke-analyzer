"""Minimal tkinter diagnostic window for the P1 Windows input adapter.

The window has exactly four commands (start, pause, resume, end), a prominent
recording state, error/source status, and a read-only in-memory summary of the
current P0 session.  It has no history, export, whitelist-to-text or file UI.
"""

from __future__ import annotations

import tkinter as tk
from collections.abc import Mapping
from fractions import Fraction
from tkinter import font as tkfont
from tkinter import ttk

from ..core import SessionReport
from ..platform.windows.pipeline import (
    CaptureController,
    CapturePhase,
    ControllerError,
    DiagnosticSnapshot,
)

_ACTION_LABELS: Mapping[str, str] = {
    "start": "开始",
    "pause": "暂停",
    "resume": "恢复",
    "end": "结束",
}

_PHASE_LABELS: Mapping[CapturePhase, str] = {
    CapturePhase.STOPPED: "已停止（默认不记录）",
    CapturePhase.RECORDING: "记录中",
    CapturePhase.PAUSED: "已暂停",
    CapturePhase.ENDED: "已结束",
    CapturePhase.ERROR: "错误",
}

_PAUSE_REASONS: Mapping[str, str] = {
    "user": "已暂停",
    "lock": "已暂停（系统锁屏）",
    "sleep": "已暂停（系统休眠）",
    "error": "已暂停（采集错误）",
}


def button_states(snapshot: DiagnosticSnapshot) -> dict[str, bool]:
    """Return enabled states for the four UI commands."""

    if snapshot.error is not None or snapshot.pending_action is not None:
        return {"start": False, "pause": False, "resume": False, "end": False}
    phase = snapshot.phase
    return {
        "start": bool(
            snapshot.capture_ready and phase in (CapturePhase.STOPPED, CapturePhase.ENDED)
        ),
        "pause": phase is CapturePhase.RECORDING,
        "resume": phase is CapturePhase.PAUSED,
        "end": phase in (CapturePhase.RECORDING, CapturePhase.PAUSED),
    }


def status_text(snapshot: DiagnosticSnapshot) -> str:
    if snapshot.phase is CapturePhase.ERROR:
        return "错误"
    if snapshot.pending_action in _ACTION_LABELS:
        return f"正在{_ACTION_LABELS[snapshot.pending_action]}…"
    if snapshot.phase is CapturePhase.PAUSED and snapshot.pause_reason:
        return _PAUSE_REASONS.get(snapshot.pause_reason, "已暂停")
    return _PHASE_LABELS[snapshot.phase]


def _format_ms(value: int | Fraction | None) -> str:
    if value is None:
        return "—"
    return f"{float(value) / 1_000_000:.3f} ms"


def summary_text(
    report: SessionReport | None,
    selected_keys: tuple[str, ...],
    *,
    phase: CapturePhase,
) -> str:
    """Render a compact, read-only P0 summary for the diagnostic window."""

    if report is None:
        if phase is CapturePhase.RECORDING:
            return "记录中；暂停或结束后显示本次会话摘要。"
        if phase is CapturePhase.ERROR:
            return "会话因错误停止；没有可显示的摘要。"
        if phase is CapturePhase.PAUSED:
            return "已暂停；正在准备摘要。"
        if phase is CapturePhase.ENDED:
            return "已结束；没有可显示的摘要。"
        return "尚未开始。点击“开始”后才接收键盘事件。"

    lines: list[str] = []
    for key in selected_keys:
        item = report.keys.get(key)
        if item is None:
            continue
        lines.append(
            f"{key}: make {item.raw_make_count} / down {item.observed_down_count} / "
            f"重复 {item.repeated_make_count} / 未知 {item.unknown_origin_count} / "
            f"孤立 {item.orphan_break_count} / 完整 {item.complete_hold_count} / "
            f"截断 {item.censored_count}"
        )

    for first_key, second_key in (("A", "D"), ("W", "S")):
        overlap = report.overlaps[(first_key, second_key)].valid
        lines.append(
            f"{first_key}/{second_key}: 有效重叠 {overlap.count} 次 / "
            f"{_format_ms(overlap.total_ns)}"
        )
        for old_key, new_key in ((first_key, second_key), (second_key, first_key)):
            switch = report.switches[(old_key, new_key)]
            if switch.count:
                lines.append(
                    f"  {old_key}→{new_key}: {switch.count} 次 "
                    f"(+{switch.positive_count}/-{switch.negative_count}/"
                    f"0={switch.zero_count}), 均值 {_format_ms(switch.delta.mean_ns)}"
                )
            else:
                lines.append(f"  {old_key}→{new_key}: 0 次")

    lines.append(
        f"时长: 总 {_format_ms(report.total_duration_ns)} / "
        f"有效 {_format_ms(report.effective_duration_ns)}"
    )
    return "\n".join(lines)


class DiagnosticApp:
    """Four-command diagnostic window; all Session work stays in the worker."""

    POLL_MS = 100

    def __init__(self, root: tk.Tk, controller: CaptureController) -> None:
        self.root = root
        self.controller = controller
        self._command_error: str | None = None
        self._closing = False

        root.title("Keystroke Analyzer — P1 输入诊断")
        root.minsize(620, 430)
        root.protocol("WM_DELETE_WINDOW", self._on_close)

        outer = ttk.Frame(root, padding=12)
        outer.pack(fill="both", expand=True)

        self._status_var = tk.StringVar(value="已停止（默认不记录）")
        self._error_var = tk.StringVar(value="")
        self._detail_var = tk.StringVar(value="")
        self._summary_var = tk.StringVar(value="尚未开始。")

        self._status_font = tkfont.nametofont("TkDefaultFont").copy()
        self._status_font.configure(size=16, weight="bold")
        self._status_label = tk.Label(
            outer,
            textvariable=self._status_var,
            font=self._status_font,
            anchor="w",
        )
        self._status_label.pack(fill="x", pady=(0, 6))

        self._error_label = tk.Label(
            outer,
            textvariable=self._error_var,
            fg="#b00020",
            anchor="w",
            justify="left",
            wraplength=570,
        )
        self._error_label.pack(fill="x")

        button_row = ttk.Frame(outer)
        button_row.pack(fill="x", pady=10)
        self._buttons: dict[str, ttk.Button] = {
            "start": ttk.Button(button_row, text="开始", command=self._start),
            "pause": ttk.Button(button_row, text="暂停", command=self._pause),
            "resume": ttk.Button(button_row, text="恢复", command=self._resume),
            "end": ttk.Button(button_row, text="结束", command=self._end),
        }
        for index, name in enumerate(("start", "pause", "resume", "end")):
            self._buttons[name].grid(row=0, column=index, padx=(0, 8), sticky="w")

        ttk.Label(outer, textvariable=self._detail_var, anchor="w").pack(fill="x")
        ttk.Label(
            outer,
            text="本次会话摘要（只读，仅内存；无历史或导出）",
            anchor="w",
        ).pack(fill="x", pady=(12, 4))

        summary_frame = ttk.Frame(outer)
        summary_frame.pack(fill="both", expand=True)
        self._summary = tk.Text(
            summary_frame,
            height=12,
            wrap="word",
            state="disabled",
            padx=8,
            pady=6,
        )
        self._summary.pack(side="left", fill="both", expand=True)
        scrollbar = ttk.Scrollbar(
            summary_frame, orient="vertical", command=self._summary.yview
        )
        scrollbar.pack(side="right", fill="y")
        self._summary.configure(yscrollcommand=scrollbar.set)

        self._render(self.controller.snapshot())
        self._after_id: str | None = self.root.after(self.POLL_MS, self._poll)

    # ------------------------------------------------------------------
    # UI helpers
    # ------------------------------------------------------------------
    def _command(self, action) -> None:
        try:
            action()
        except ControllerError as exc:
            self._command_error = f"命令未执行：{exc}"
        else:
            self._command_error = None
        self._refresh()

    def _start(self) -> None:
        self._command(self.controller.start_session)

    def _pause(self) -> None:
        self._command(self.controller.pause_session)

    def _resume(self) -> None:
        self._command(self.controller.resume_session)

    def _end(self) -> None:
        self._command(self.controller.end_session)

    def _on_close(self) -> None:
        self._closing = True
        if self._after_id is not None:
            try:
                self.root.after_cancel(self._after_id)
            except tk.TclError:
                pass
            self._after_id = None
        self.root.destroy()

    def _poll(self) -> None:
        if self._closing:
            return
        self._after_id = None
        self._refresh()
        if not self._closing:
            self._after_id = self.root.after(self.POLL_MS, self._poll)

    def _refresh(self) -> None:
        if self._closing:
            return
        snapshot = self.controller.snapshot()
        self._render(snapshot)

    def _render(self, snapshot: DiagnosticSnapshot) -> None:
        self._status_var.set(status_text(snapshot))
        error = snapshot.error or self._command_error or ""
        self._error_var.set(f"错误：{error}" if error else "")

        capture_text = "已就绪" if snapshot.capture_ready else "不可用"
        self._detail_var.set(
            f"白名单：{' '.join(snapshot.selected_keys)}  |  "
            f"已保留事件：{snapshot.event_count}  |  捕获：{capture_text}"
        )
        if snapshot.notice:
            self._detail_var.set(self._detail_var.get() + f"  |  {snapshot.notice}")

        states = button_states(snapshot)
        for name, enabled in states.items():
            self._buttons[name].configure(state="normal" if enabled else "disabled")

        if snapshot.phase is CapturePhase.RECORDING:
            color = "#b00020"
        elif snapshot.phase is CapturePhase.PAUSED:
            color = "#a35b00"
        elif snapshot.phase is CapturePhase.ERROR:
            color = "#b00020"
        else:
            color = "#333333"
        self._status_label.configure(fg=color)
        self.root.title(f"Keystroke Analyzer — P1 输入诊断 — {status_text(snapshot)}")

        text = summary_text(
            snapshot.report,
            snapshot.selected_keys,
            phase=snapshot.phase,
        )
        self._summary.configure(state="normal")
        self._summary.delete("1.0", "end")
        self._summary.insert("1.0", text)
        self._summary.configure(state="disabled")


def run_diagnostic(controller: CaptureController) -> None:
    """Run the P1 diagnostic window on the calling (Tk main) thread."""

    root = tk.Tk()
    DiagnosticApp(root, controller)
    root.mainloop()
