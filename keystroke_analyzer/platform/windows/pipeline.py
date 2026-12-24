"""Bounded, ordered bridge from capture events into the P0 core.

The Windows message thread only delivers already-filtered events.  A single
processor thread owns ``Session`` and applies keyboard events, start/pause/
resume/end, device-removal and lock/sleep boundaries in one FIFO order.  Control
timestamps are sampled while the queue lock is held, so a control boundary and
its captured events cannot cross in time.
"""

from __future__ import annotations

import threading
import time
from collections import deque
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import datetime, timezone
from enum import StrEnum

from ...core import (
    ControlKind,
    KeyInput,
    Session,
    SessionReport,
)
from .records import CapturedKey

DEFAULT_MAX_EVENTS = 4096
DEFAULT_MAX_CONTROLS = 64


class CapturePhase(StrEnum):
    STOPPED = "stopped"
    RECORDING = "recording"
    PAUSED = "paused"
    ENDED = "ended"
    ERROR = "error"


class ControllerError(RuntimeError):
    """A UI command or controller operation was rejected/blocked."""


class MailboxClosed(Exception):
    """The operation mailbox was closed for shutdown."""


class MailboxFailed(Exception):
    """A fatal transport/processor error stopped the operation queue."""

    def __init__(self, message: str, timestamp_ns: int) -> None:
        super().__init__(message)
        self.message = message
        self.timestamp_ns = timestamp_ns


@dataclass(frozen=True, slots=True)
class ControlCommand:
    kind: ControlKind
    timestamp_ns: int
    ui_token: int | None = None
    device_id: str | None = None
    pause_reason: str | None = None


class OperationMailbox:
    """One FIFO with independent event/control bounds and timestamped controls.

    Controls can use reserved slots, but exceeding either bound is a fatal,
    visible overflow rather than a silent drop.  The worker wakes on every
    enqueue, failure, and close.
    """

    def __init__(
        self,
        *,
        max_events: int = DEFAULT_MAX_EVENTS,
        max_controls: int = DEFAULT_MAX_CONTROLS,
        clock: Callable[[], int] = time.perf_counter_ns,
    ) -> None:
        if max_events <= 0 or max_controls <= 0:
            raise ValueError("queue bounds must be positive")
        self._max_events = max_events
        self._max_controls = max_controls
        self._clock = clock
        self._condition = threading.Condition()
        self._items: deque[CapturedKey | ControlCommand] = deque()
        self._event_count = 0
        self._control_count = 0
        self._closed = False
        self._failure: str | None = None
        self._failure_timestamp_ns: int | None = None

    @property
    def failure_message(self) -> str | None:
        with self._condition:
            return self._failure

    @property
    def failure_timestamp_ns(self) -> int | None:
        with self._condition:
            return self._failure_timestamp_ns

    @property
    def pending_count(self) -> int:
        with self._condition:
            return len(self._items)

    def _set_failure_locked(self, message: str) -> None:
        if self._failure is None:
            self._failure = message
            self._failure_timestamp_ns = self._clock()
            self._condition.notify_all()

    def fail(self, message: str) -> str:
        """Mark a fatal queue/transport failure and return the first message."""

        with self._condition:
            self._set_failure_locked(message)
            return self._failure or message

    def put_event(self, event: CapturedKey) -> bool:
        with self._condition:
            if self._closed or self._failure is not None:
                return False
            if self._event_count >= self._max_events:
                self._set_failure_locked("输入队列溢出")
                return False
            self._items.append(event)
            self._event_count += 1
            self._condition.notify_all()
            return True

    def put_control(
        self,
        kind: ControlKind,
        *,
        ui_token: int | None = None,
        device_id: str | None = None,
        pause_reason: str | None = None,
    ) -> ControlCommand | None:
        with self._condition:
            if self._closed or self._failure is not None:
                return None
            if self._control_count >= self._max_controls:
                self._set_failure_locked("控制队列溢出")
                return None
            command = ControlCommand(
                kind=kind,
                timestamp_ns=int(self._clock()),
                ui_token=ui_token,
                device_id=device_id,
                pause_reason=pause_reason,
            )
            self._items.append(command)
            self._control_count += 1
            self._condition.notify_all()
            return command

    def get(self) -> CapturedKey | ControlCommand:
        with self._condition:
            while not self._items and self._failure is None and not self._closed:
                self._condition.wait()
            if self._failure is not None:
                failure_timestamp = self._failure_timestamp_ns
                if failure_timestamp is None:
                    failure_timestamp = int(self._clock())
                raise MailboxFailed(self._failure, failure_timestamp)
            if self._closed and not self._items:
                raise MailboxClosed()
            item = self._items.popleft()
            if isinstance(item, CapturedKey):
                self._event_count -= 1
            else:
                self._control_count -= 1
            self._condition.notify_all()
            return item

    def close(self) -> None:
        """Discard pending items and wake the worker for shutdown."""

        with self._condition:
            if self._closed:
                return
            self._closed = True
            self._items.clear()
            self._event_count = 0
            self._control_count = 0
            self._condition.notify_all()


class SessionProcessor:
    """Pure, single-threaded P1-to-P0 translation layer.

    All timestamps here are absolute values on the same monotonic clock used by
    the capture source.  The processor converts them to the core's relative
    nanosecond timeline at session start.  It can be tested synchronously
    without threads or Windows.
    """

    def __init__(self, selected_keys: Iterable[str]) -> None:
        self._selected_keys = tuple(sorted(dict.fromkeys(selected_keys)))
        if not self._selected_keys:
            raise ValueError("selected_keys must not be empty")
        self._phase = CapturePhase.STOPPED
        self._session: Session | None = None
        self._session_start_ns: int | None = None
        self._accept_from_ns: int | None = None
        self._pause_reason: str | None = None
        self._event_count = 0

    @property
    def selected_keys(self) -> tuple[str, ...]:
        return self._selected_keys

    @property
    def phase(self) -> CapturePhase:
        return self._phase

    @property
    def pause_reason(self) -> str | None:
        return self._pause_reason

    @property
    def event_count(self) -> int:
        # O(1): never copy/scan Session.events from the capture hot path.
        return self._event_count

    def start(self, timestamp_ns: int, *, utc_label: str | None = None) -> bool:
        if self._phase not in (CapturePhase.STOPPED, CapturePhase.ENDED):
            return False
        session = Session(self._selected_keys)
        session.start(utc_label=utc_label)
        self._session = session
        self._session_start_ns = timestamp_ns
        self._accept_from_ns = timestamp_ns
        self._pause_reason = None
        self._event_count = 0
        self._phase = CapturePhase.RECORDING
        return True

    def ingest(self, event: CapturedKey) -> bool:
        if self._phase != CapturePhase.RECORDING:
            return False
        if self._session is None or self._accept_from_ns is None:
            return False
        if self._session_start_ns is None:
            return False
        if event.captured_ns < self._accept_from_ns:
            return False
        t_rel_ns = event.captured_ns - self._session_start_ns
        if t_rel_ns < 0:
            return False
        retained = self._session.ingest(
            KeyInput(
                seq=event.seq,
                t_rel_ns=t_rel_ns,
                device_id=event.device_id,
                scan_code=event.scan_code,
                extended=event.extended,
                key=event.key,
                action=event.action,
                e0=event.e0,
                e1=event.e1,
            )
        )
        if retained is None:
            return False
        self._event_count += 1
        return True

    def pause(self, timestamp_ns: int, reason: str) -> bool:
        if self._phase != CapturePhase.RECORDING or self._session is None:
            return False
        if self._session_start_ns is None:
            return False
        self._session.pause(timestamp_ns - self._session_start_ns)
        self._pause_reason = reason
        self._phase = CapturePhase.PAUSED
        return True

    def resume(self, timestamp_ns: int) -> bool:
        if self._phase != CapturePhase.PAUSED or self._session is None:
            return False
        if self._session_start_ns is None:
            return False
        self._session.resume(timestamp_ns - self._session_start_ns)
        self._accept_from_ns = timestamp_ns
        self._pause_reason = None
        self._phase = CapturePhase.RECORDING
        return True

    def end(self, timestamp_ns: int) -> bool:
        if self._phase not in (CapturePhase.RECORDING, CapturePhase.PAUSED):
            return False
        if self._session is None or self._session_start_ns is None:
            return False
        self._session.end(timestamp_ns - self._session_start_ns)
        self._pause_reason = None
        self._phase = CapturePhase.ENDED
        return True

    def device_removed(self, device_id: str, timestamp_ns: int) -> bool:
        if self._phase != CapturePhase.RECORDING or self._session is None:
            return False
        if self._session_start_ns is None:
            return False
        self._session.device_removed(device_id, timestamp_ns - self._session_start_ns)
        return True

    def report(self) -> SessionReport | None:
        return self._session.report() if self._session is not None else None

    def replay(self) -> Session | None:
        """Replay the retained session with the P0 replay contract."""

        if self._session is None:
            return None
        return Session.replay(
            self._session.selected_keys,
            self._session.events,
            self._session.control_records,
        )


@dataclass(frozen=True, slots=True)
class DiagnosticSnapshot:
    """Thread-safe state published for the diagnostic UI."""

    phase: CapturePhase
    capture_ready: bool
    error: str | None
    pending_action: str | None
    event_count: int
    pause_reason: str | None
    report: SessionReport | None
    notice: str | None
    selected_keys: tuple[str, ...]


class CaptureController:
    """Own the processor thread, bounded mailbox and diagnostic status.

    UI calls enqueue timestamped controls; source callbacks enqueue only
    whitelisted keyboard events and boundaries.  A UI command remains pending
    until the worker has processed it, which is the acknowledgement used to
    decide when pause/resume/end is complete.
    """

    def __init__(
        self,
        selected_keys: Iterable[str],
        *,
        clock: Callable[[], int] = time.perf_counter_ns,
        max_events: int = DEFAULT_MAX_EVENTS,
        max_controls: int = DEFAULT_MAX_CONTROLS,
        utc_label_factory: Callable[[], str] | None = None,
    ) -> None:
        self._selected_keys = tuple(sorted(dict.fromkeys(selected_keys)))
        if not self._selected_keys:
            raise ValueError("selected_keys must not be empty")
        self._clock = clock
        self._processor = SessionProcessor(self._selected_keys)
        self._mailbox = OperationMailbox(
            max_events=max_events,
            max_controls=max_controls,
            clock=clock,
        )
        self._utc_label_factory = utc_label_factory or self._default_utc_label

        self._lock = threading.RLock()
        self._worker: threading.Thread | None = None
        self._worker_started = False
        self._shutting_down = False
        self._capture_ready = False
        self._fatal_error: str | None = None
        self._pending_token: int | None = None
        self._pending_action: str | None = None
        self._next_token = 0

        self._phase = CapturePhase.STOPPED
        self._event_count = 0
        self._pause_reason: str | None = None
        self._report: SessionReport | None = None
        self._notice: str | None = None

    @staticmethod
    def _default_utc_label() -> str:
        return datetime.now(timezone.utc).isoformat(timespec="seconds")

    # ------------------------------------------------------------------
    # Lifecycle and source status
    # ------------------------------------------------------------------
    def start_worker(self) -> None:
        with self._lock:
            if self._shutting_down:
                raise ControllerError("controller is shutting down")
            if self._worker_started:
                return
            self._worker = threading.Thread(
                target=self._worker_main,
                name="keystroke-analyzer-processor",
                daemon=True,
            )
            self._worker_started = True
            self._worker.start()

    def mark_source_ready(self) -> None:
        with self._lock:
            if self._fatal_error is None and not self._shutting_down:
                self._capture_ready = True

    def report_source_error(self, message: str) -> None:
        """Record a fatal source/registration/thread failure."""

        with self._lock:
            if self._shutting_down:
                return
            first = self._fatal_error is None
            if first:
                self._fatal_error = message
            self._pending_token = None
            self._pending_action = None
        final_message = self._mailbox.fail(message)
        with self._lock:
            if self._fatal_error is None:
                self._fatal_error = final_message

    # ------------------------------------------------------------------
    # Source callbacks
    # ------------------------------------------------------------------
    def submit_key(self, event: CapturedKey) -> bool:
        if not self._mailbox.put_event(event):
            with self._lock:
                failure = self._mailbox.failure_message
                if failure is not None and self._fatal_error is None:
                    self._fatal_error = failure
                    self._pending_token = None
                    self._pending_action = None
            return False
        return True

    def submit_device_removed(self, device_id: str) -> bool:
        command = self._mailbox.put_control(
            ControlKind.DEVICE_REMOVED,
            device_id=device_id,
        )
        if command is None:
            self._note_queue_unavailable()
            return False
        return True

    def submit_auto_pause(self, reason: str) -> bool:
        command = self._mailbox.put_control(
            ControlKind.PAUSE,
            pause_reason=reason,
        )
        if command is None:
            self._note_queue_unavailable()
            return False
        return True

    # ------------------------------------------------------------------
    # UI commands
    # ------------------------------------------------------------------
    def start_session(self) -> None:
        with self._lock:
            if (
                self._fatal_error is not None
                or self._shutting_down
                or self._pending_token is not None
            ):
                raise ControllerError("session start is not available")
            if not self._capture_ready:
                raise ControllerError("capture source is not ready")
        self._enqueue_ui_command(ControlKind.START)

    def pause_session(self) -> None:
        self._enqueue_ui_command(ControlKind.PAUSE, pause_reason="user")

    def resume_session(self) -> None:
        self._enqueue_ui_command(ControlKind.RESUME)

    def end_session(self) -> None:
        self._enqueue_ui_command(ControlKind.END)

    def _enqueue_ui_command(
        self,
        kind: ControlKind,
        *,
        pause_reason: str | None = None,
    ) -> None:
        with self._lock:
            if self._fatal_error is not None or self._shutting_down:
                raise ControllerError("capture source is not available")
            if not self._worker_started:
                raise ControllerError("controller worker is not started")
            if self._pending_token is not None:
                raise ControllerError("another UI command is still pending")
            self._next_token += 1
            token = self._next_token
            self._pending_token = token
            self._pending_action = kind.value
        command = self._mailbox.put_control(
            kind,
            ui_token=token,
            pause_reason=pause_reason,
        )
        if command is None:
            with self._lock:
                if self._pending_token == token:
                    self._pending_token = None
                    self._pending_action = None
            self._note_queue_unavailable()
            raise ControllerError("capture queue is not available")

    # ------------------------------------------------------------------
    # Status
    # ------------------------------------------------------------------
    def snapshot(self) -> DiagnosticSnapshot:
        with self._lock:
            if self._fatal_error is not None:
                return DiagnosticSnapshot(
                    phase=CapturePhase.ERROR,
                    capture_ready=False,
                    error=self._fatal_error,
                    pending_action=None,
                    event_count=self._event_count,
                    pause_reason=self._pause_reason,
                    report=self._report,
                    notice=self._notice,
                    selected_keys=self._selected_keys,
                )
            return DiagnosticSnapshot(
                phase=self._phase,
                capture_ready=self._capture_ready,
                error=None,
                pending_action=self._pending_action,
                event_count=self._event_count,
                pause_reason=self._pause_reason,
                report=self._report,
                notice=self._notice,
                selected_keys=self._selected_keys,
            )

    # ------------------------------------------------------------------
    # Worker
    # ------------------------------------------------------------------
    def _worker_main(self) -> None:
        try:
            while True:
                try:
                    item = self._mailbox.get()
                except MailboxFailed as exc:
                    self._handle_mailbox_failure(exc)
                    return
                except MailboxClosed:
                    self._handle_shutdown()
                    return
                try:
                    if isinstance(item, CapturedKey):
                        self._process_key(item)
                    else:
                        self._process_control(item)
                except Exception as exc:  # processor must never leave a false "recording" UI
                    self._handle_worker_exception(exc)
                    return
        except Exception as exc:
            self._handle_worker_exception(exc)

    def _process_key(self, event: CapturedKey) -> None:
        self._processor.ingest(event)
        with self._lock:
            self._event_count = self._processor.event_count

    def _process_control(self, command: ControlCommand) -> None:
        accepted = False
        notice: str | None = None
        if command.kind is ControlKind.START:
            with self._lock:
                ready = self._capture_ready
            if ready and self._processor.phase in (
                CapturePhase.STOPPED,
                CapturePhase.ENDED,
            ):
                accepted = self._processor.start(
                    command.timestamp_ns,
                    utc_label=self._utc_label_factory(),
                )
                notice = None
        elif command.kind is ControlKind.PAUSE:
            accepted = self._processor.pause(
                command.timestamp_ns,
                command.pause_reason or "user",
            )
        elif command.kind is ControlKind.RESUME:
            accepted = self._processor.resume(command.timestamp_ns)
            if accepted:
                notice = None
        elif command.kind is ControlKind.END:
            accepted = self._processor.end(command.timestamp_ns)
            if accepted:
                notice = None
        elif command.kind is ControlKind.DEVICE_REMOVED:
            if command.device_id is None:
                raise ValueError("device_removed requires device_id")
            accepted = self._processor.device_removed(
                command.device_id,
                command.timestamp_ns,
            )
            if accepted:
                notice = f"设备 {command.device_id} 已移除"

        phase = self._processor.phase
        report = (
            self._processor.report()
            if phase in (CapturePhase.PAUSED, CapturePhase.ENDED)
            else None
        )
        pause_reason = self._processor.pause_reason
        event_count = self._processor.event_count

        with self._lock:
            self._phase = phase
            self._event_count = event_count
            self._pause_reason = pause_reason
            self._report = report
            if command.ui_token is not None and self._pending_token == command.ui_token:
                self._pending_token = None
                self._pending_action = None
            if command.kind is ControlKind.START and accepted:
                self._notice = None
            elif notice is not None:
                self._notice = notice
            elif command.kind in (ControlKind.RESUME, ControlKind.END, ControlKind.PAUSE):
                self._notice = None

        # If a device-removal failed only because the session was not recording,
        # it has no visible state effect and produces no notice.

    def _handle_mailbox_failure(self, failure: MailboxFailed) -> None:
        message = failure.message
        with self._lock:
            if self._fatal_error is None:
                self._fatal_error = message
            self._pending_token = None
            self._pending_action = None
        if self._processor.phase is CapturePhase.RECORDING:
            try:
                self._processor.pause(failure.timestamp_ns, "error")
            except Exception:
                pass
        self._publish_after_failure()
        self._mailbox.close()

    def _handle_worker_exception(self, exc: Exception) -> None:
        message = f"采集处理线程异常：{type(exc).__name__}: {exc}"
        with self._lock:
            if self._fatal_error is None:
                self._fatal_error = message
            self._pending_token = None
            self._pending_action = None
        self._mailbox.close()

    def _handle_shutdown(self) -> None:
        if self._processor.phase in (CapturePhase.RECORDING, CapturePhase.PAUSED):
            try:
                self._processor.end(int(self._clock()))
            except Exception:
                pass

    def _publish_after_failure(self) -> None:
        phase = self._processor.phase
        with self._lock:
            self._phase = phase
            self._event_count = self._processor.event_count
            self._pause_reason = self._processor.pause_reason
            self._report = (
                self._processor.report()
                if phase in (CapturePhase.PAUSED, CapturePhase.ENDED)
                else self._report
            )
            self._notice = "采集错误，已停止保存键盘事件"

    def _note_queue_unavailable(self) -> None:
        with self._lock:
            if self._fatal_error is None:
                self._fatal_error = self._mailbox.failure_message or "采集队列不可用"
                self._pending_token = None
                self._pending_action = None

    # ------------------------------------------------------------------
    # Shutdown
    # ------------------------------------------------------------------
    def shutdown(self) -> None:
        """Stop the worker.  Active sessions are ended without pretending up."""

        with self._lock:
            if self._shutting_down:
                worker = self._worker
            else:
                self._shutting_down = True
                self._pending_token = None
                self._pending_action = None
                worker = self._worker
        self._mailbox.close()
        if worker is not None and worker.is_alive() and worker is not threading.current_thread():
            worker.join(timeout=5.0)
            if worker.is_alive():
                raise ControllerError("processor thread did not exit")

    @property
    def selected_keys(self) -> tuple[str, ...]:
        return self._selected_keys
