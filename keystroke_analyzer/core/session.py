"""Deterministic session state machine and report builder."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from enum import Enum, auto

from .errors import (
    InvalidInputError,
    NonIncreasingSequenceError,
    NonMonotonicTimeError,
    SessionStateError,
)
from .models import (
    Action,
    CensorReason,
    ControlKind,
    ControlRecord,
    CoreEvent,
    DEFAULT_SELECTED_KEYS,
    EventClass,
    HoldRecord,
    KeyInput,
    Segment,
    SegmentEndReason,
    SessionState,
    SwitchCancelReason,
)
from .stats import (
    AdjacentDownReport,
    DurationStats,
    KeyReport,
    OverlapReport,
    SessionReport,
    SwitchCancellationCounts,
    SwitchReport,
)

_PAIR_BY_KEY: Mapping[str, tuple[str, str]] = {
    "A": ("A", "D"),
    "D": ("A", "D"),
    "W": ("W", "S"),
    "S": ("W", "S"),
}
_SWITCH_DIRECTIONS: tuple[tuple[str, str], ...] = (
    ("A", "D"),
    ("D", "A"),
    ("W", "S"),
    ("S", "W"),
)
_OVERLAP_PAIRS: tuple[tuple[str, str], ...] = (("A", "D"), ("W", "S"))
_SWITCH_CANCEL_REASONS: tuple[SwitchCancelReason, ...] = tuple(SwitchCancelReason)


class _KeyState(Enum):
    UNKNOWN = auto()
    RELEASED = auto()
    DOWN_KNOWN = auto()
    DOWN_UNKNOWN = auto()


class _PairMode(Enum):
    INVALID = auto()
    NONE = auto()
    SOLE = auto()
    BOTH = auto()
    PENDING = auto()


@dataclass(slots=True)
class _Counters:
    raw_make: int = 0
    observed_down: int = 0
    repeated_make: int = 0
    unknown_origin: int = 0
    orphan_break: int = 0


@dataclass(frozen=True, slots=True)
class _OpenHold:
    started_ns: int
    origin_known: bool


@dataclass(frozen=True, slots=True)
class _SwitchRecord:
    segment_id: int
    device_id: str
    old_key: str
    new_key: str
    old_up_ns: int
    old_up_seq: int
    new_down_ns: int
    new_down_seq: int
    delta_ns: int


class _SwitchTracker:
    """Track one opposite-key pair for one device within one active segment.

    A switch candidate is opened either when the old key releases while the
    other key is known released (zero-overlap transition), or when the new key
    goes down while the old key is the only one down (overlap transition).
    """

    __slots__ = (
        "pair",
        "device_id",
        "_on_switch",
        "_on_cancel",
        "mode",
        "sole_key",
        "pending_old_key",
        "pending_old_up_ns",
        "pending_old_up_seq",
        "candidate_old_key",
        "candidate_new_key",
        "candidate_new_down_ns",
        "candidate_new_down_seq",
    )

    def __init__(
        self,
        pair: tuple[str, str],
        device_id: str,
        on_switch: Callable[
            [str, str, str, int, int, int, int],
            None,
        ],
        on_cancel: Callable[[SwitchCancelReason], None],
    ) -> None:
        self.pair = pair
        self.device_id = device_id
        self._on_switch = on_switch
        self._on_cancel = on_cancel
        self.mode = _PairMode.INVALID
        self.sole_key: str | None = None
        self.pending_old_key: str | None = None
        self.pending_old_up_ns: int | None = None
        self.pending_old_up_seq: int | None = None
        self.candidate_old_key: str | None = None
        self.candidate_new_key: str | None = None
        self.candidate_new_down_ns: int | None = None
        self.candidate_new_down_seq: int | None = None

    def _other(self, key: str) -> str:
        first, second = self.pair
        if key == first:
            return second
        if key == second:
            return first
        raise RuntimeError(f"key {key!r} is not part of pair {self.pair!r}")

    def _clear_pending(self) -> None:
        self.pending_old_key = None
        self.pending_old_up_ns = None
        self.pending_old_up_seq = None

    def _clear_candidate(self) -> None:
        self.candidate_old_key = None
        self.candidate_new_key = None
        self.candidate_new_down_ns = None
        self.candidate_new_down_seq = None

    def _set_invalid(self) -> None:
        self.mode = _PairMode.INVALID
        self.sole_key = None
        self._clear_pending()
        self._clear_candidate()

    def _cancel_open_candidate(self, reason: SwitchCancelReason) -> None:
        has_open = self.mode == _PairMode.PENDING or (
            self.mode == _PairMode.BOTH and self.candidate_old_key is not None
        )
        if has_open:
            self._on_cancel(reason)

    def reset_boundary(self) -> None:
        """Cancel an open candidate at a segment/device boundary."""

        self._cancel_open_candidate(SwitchCancelReason.BOUNDARY)
        self._set_invalid()

    def _resume_from_states(
        self, states: Mapping[str, _KeyState]
    ) -> None:
        first, second = self.pair
        first_down = states[first] == _KeyState.DOWN_KNOWN
        second_down = states[second] == _KeyState.DOWN_KNOWN
        self._clear_pending()
        self._clear_candidate()
        self.sole_key = None

        if first_down and second_down:
            self.mode = _PairMode.BOTH
        elif first_down:
            self.mode = _PairMode.SOLE
            self.sole_key = first
        elif second_down:
            self.mode = _PairMode.SOLE
            self.sole_key = second
        else:
            self.mode = _PairMode.NONE

    def _complete_switch(
        self,
        old_key: str,
        new_key: str,
        old_up_ns: int,
        old_up_seq: int,
        new_down_ns: int,
        new_down_seq: int,
    ) -> None:
        self._on_switch(
            self.device_id,
            old_key,
            new_key,
            old_up_ns,
            old_up_seq,
            new_down_ns,
            new_down_seq,
        )

    def on_event(
        self,
        changed_key: str,
        classification: EventClass,
        t_rel_ns: int,
        seq: int,
        states: Mapping[str, _KeyState],
    ) -> None:
        post_valid = all(
            states[key] in (_KeyState.RELEASED, _KeyState.DOWN_KNOWN)
            for key in self.pair
        )

        if not post_valid:
            if self.mode != _PairMode.INVALID:
                self._cancel_open_candidate(SwitchCancelReason.UNKNOWN_STATE)
                self._set_invalid()
            return

        if self.mode == _PairMode.INVALID:
            self._resume_from_states(states)
            return

        # Both keys were known before and remain known now.
        if classification == EventClass.OBSERVED_DOWN:
            if self.mode == _PairMode.NONE:
                self.mode = _PairMode.SOLE
                self.sole_key = changed_key
                return
            if self.mode == _PairMode.SOLE:
                if self.sole_key == changed_key:
                    raise RuntimeError("observed down while already the sole down key")
                self.mode = _PairMode.BOTH
                self.candidate_old_key = self.sole_key
                self.candidate_new_key = changed_key
                self.candidate_new_down_ns = t_rel_ns
                self.candidate_new_down_seq = seq
                self.sole_key = None
                return
            if self.mode == _PairMode.PENDING:
                if changed_key == self.pending_old_key:
                    self._on_cancel(SwitchCancelReason.OLD_KEY_PRESSED_AGAIN)
                    self.mode = _PairMode.SOLE
                    self.sole_key = changed_key
                    self._clear_pending()
                    return
                if (
                    self.pending_old_key is None
                    or self.pending_old_up_ns is None
                    or self.pending_old_up_seq is None
                ):
                    raise RuntimeError("pending switch is missing its old up event")
                self._complete_switch(
                    old_key=self.pending_old_key,
                    new_key=changed_key,
                    old_up_ns=self.pending_old_up_ns,
                    old_up_seq=self.pending_old_up_seq,
                    new_down_ns=t_rel_ns,
                    new_down_seq=seq,
                )
                self.mode = _PairMode.SOLE
                self.sole_key = changed_key
                self._clear_pending()
                return
            raise RuntimeError("observed down in an unexpected pair mode")

        if classification == EventClass.OBSERVED_UP:
            if self.mode == _PairMode.SOLE:
                if self.sole_key != changed_key:
                    raise RuntimeError("observed up for the non-sole key")
                self.mode = _PairMode.PENDING
                self.pending_old_key = changed_key
                self.pending_old_up_ns = t_rel_ns
                self.pending_old_up_seq = seq
                self.sole_key = None
                return
            if self.mode == _PairMode.BOTH:
                if self.candidate_old_key is not None:
                    if changed_key == self.candidate_new_key:
                        self._on_cancel(
                            SwitchCancelReason.REVERSE_KEY_RELEASED_FIRST
                        )
                        self.mode = _PairMode.SOLE
                        self.sole_key = self.candidate_old_key
                        self._clear_candidate()
                        return
                    if changed_key == self.candidate_old_key:
                        if (
                            self.candidate_new_key is None
                            or self.candidate_new_down_ns is None
                            or self.candidate_new_down_seq is None
                        ):
                            raise RuntimeError(
                                "overlap switch is missing its new down event"
                            )
                        self._complete_switch(
                            old_key=self.candidate_old_key,
                            new_key=self.candidate_new_key,
                            old_up_ns=t_rel_ns,
                            old_up_seq=seq,
                            new_down_ns=self.candidate_new_down_ns,
                            new_down_seq=self.candidate_new_down_seq,
                        )
                        self.mode = _PairMode.SOLE
                        self.sole_key = self.candidate_new_key
                        self._clear_candidate()
                        return
                    raise RuntimeError("up key is not part of the overlap candidate")
                self.mode = _PairMode.SOLE
                self.sole_key = self._other(changed_key)
                return
            raise RuntimeError("observed up in an unexpected pair mode")

        # Repeated makes, orphan breaks, and other non-state-changing events do
        # not open, complete, or cancel a switch by themselves.


class Session:
    """Deterministic session core.

    Only whitelisted events arriving while recording are retained or alter
    state.  Events ignored by the whitelist or arriving while paused have no
    state, statistics, or clock effect.  A selected event arriving before the
    session starts or after it ends raises ``SessionStateError``.
    """

    def __init__(
        self,
        selected_keys: Iterable[str] = DEFAULT_SELECTED_KEYS,
    ) -> None:
        if isinstance(selected_keys, str):
            raise ValueError("selected_keys must be an iterable of key names")
        keys = list(selected_keys)
        if not keys:
            raise ValueError("selected_keys must contain at least one key")
        seen: dict[str, None] = {}
        for key in keys:
            if not isinstance(key, str) or not key:
                raise ValueError("selected keys must be non-empty strings")
            seen.setdefault(key, None)

        self._selected_keys: tuple[str, ...] = tuple(sorted(seen))
        self._selected: frozenset[str] = frozenset(self._selected_keys)
        self._state = SessionState.NOT_STARTED
        self._utc_label: str | None = None

        self._last_time_ns = 0
        self._last_seq: int | None = None

        self._next_segment_id = 1
        self._active_segment_id: int | None = None
        self._active_segment_start_ns: int | None = None
        self._closed_segments: list[Segment] = []

        self._events: list[CoreEvent] = []
        self._holds: list[HoldRecord] = []
        self._control_records: list[ControlRecord] = []
        self._counters: dict[str, _Counters] = {
            key: _Counters() for key in self._selected_keys
        }
        self._key_states: dict[tuple[str, str], _KeyState] = {}
        self._open_holds: dict[tuple[str, str], _OpenHold] = {}

        self._last_observed_down: dict[str, tuple[str, int]] = {}
        self._adjacent_intervals: list[tuple[str, str, int]] = []
        self._trackers: dict[tuple[str, tuple[str, str]], _SwitchTracker] = {}
        self._switches: list[_SwitchRecord] = []
        self._used_new_down_seqs: set[int] = set()
        self._cancel_counts: dict[SwitchCancelReason, int] = {
            reason: 0 for reason in _SWITCH_CANCEL_REASONS
        }

    @property
    def state(self) -> SessionState:
        return self._state

    @property
    def selected_keys(self) -> tuple[str, ...]:
        return self._selected_keys

    @property
    def events(self) -> tuple[CoreEvent, ...]:
        """Accepted, retained, classified events in processing order."""

        return tuple(self._events)

    @property
    def control_records(self) -> tuple[ControlRecord, ...]:
        """Retained start/pause/resume/end/device-removal control boundaries.

        Each record carries the sequence of the last retained event before the
        control operation, so replay can restore the original event/control
        ordering without manufacturing a keyboard break.
        """

        return tuple(self._control_records)

    # ------------------------------------------------------------------
    # Lifecycle and boundaries
    # ------------------------------------------------------------------
    def start(self, *, utc_label: str | None = None) -> None:
        """Start a new session and its first active segment.

        ``utc_label`` is opaque metadata.  It is never parsed or used for
        timing, ordering, or statistics.
        """

        if self._state != SessionState.NOT_STARTED:
            raise SessionStateError("session has already been started")
        if utc_label is not None and not isinstance(utc_label, str):
            raise InvalidInputError("utc_label must be a string or None")

        self._utc_label = utc_label
        self._last_time_ns = 0
        self._last_seq = None
        self._state = SessionState.RECORDING
        self._open_segment(0)
        self._record_control(ControlKind.START, 0, utc_label=utc_label)

    def pause(self, t_rel_ns: int) -> None:
        """End the current active segment and censor its open holds."""

        if self._state != SessionState.RECORDING:
            raise SessionStateError("can only pause an active recording")
        self._validate_boundary_time(t_rel_ns)

        self._close_open_holds(CensorReason.PAUSE, t_rel_ns)
        self._reset_all_trackers()
        self._clear_recording_state()
        self._close_active_segment(t_rel_ns, SegmentEndReason.PAUSE)
        self._last_time_ns = t_rel_ns
        self._state = SessionState.PAUSED
        self._record_control(ControlKind.PAUSE, t_rel_ns)

    def resume(self, t_rel_ns: int) -> None:
        """Start a new segment with all key states unknown."""

        if self._state != SessionState.PAUSED:
            raise SessionStateError("can only resume a paused session")
        self._validate_boundary_time(t_rel_ns)

        self._last_time_ns = t_rel_ns
        self._state = SessionState.RECORDING
        self._open_segment(t_rel_ns)
        self._record_control(ControlKind.RESUME, t_rel_ns)

    def end(self, t_rel_ns: int) -> None:
        """Finish the session, censoring any holds still open."""

        if self._state not in (SessionState.RECORDING, SessionState.PAUSED):
            raise SessionStateError("session has not been started or is already ended")
        self._validate_boundary_time(t_rel_ns)

        if self._state == SessionState.RECORDING:
            self._close_open_holds(CensorReason.END, t_rel_ns)
            self._reset_all_trackers()
            self._clear_recording_state()
            self._close_active_segment(t_rel_ns, SegmentEndReason.END)
        self._last_time_ns = t_rel_ns
        self._state = SessionState.ENDED
        self._record_control(ControlKind.END, t_rel_ns)

    def device_removed(self, device_id: str, t_rel_ns: int) -> None:
        """Censor only one device's open holds and reset that device.

        The current segment continues for other devices.  The next event from
        this device starts from unknown state; no synthetic key-up is created.
        """

        if self._state != SessionState.RECORDING:
            raise SessionStateError("device removal is only handled while recording")
        self._require_nonempty_string("device_id", device_id)
        self._validate_boundary_time(t_rel_ns)

        self._close_open_holds(
            CensorReason.DEVICE_REMOVED, t_rel_ns, device_id=device_id
        )
        self._reset_trackers_for_device(device_id)
        self._clear_device_state(device_id)
        self._last_time_ns = t_rel_ns
        self._record_control(
            ControlKind.DEVICE_REMOVED, t_rel_ns, device_id=device_id
        )

    def _record_control(
        self,
        kind: ControlKind,
        t_rel_ns: int,
        *,
        device_id: str | None = None,
        utc_label: str | None = None,
    ) -> None:
        self._control_records.append(
            ControlRecord(
                kind=kind,
                t_rel_ns=t_rel_ns,
                after_seq=self._last_seq,
                device_id=device_id,
                utc_label=utc_label,
            )
        )

    # ------------------------------------------------------------------
    # Event entry and replay
    # ------------------------------------------------------------------
    @classmethod
    def replay(
        cls,
        selected_keys: Iterable[str],
        events: Iterable[KeyInput | CoreEvent],
        control_records: Iterable[ControlRecord],
    ) -> "Session":
        """Replay retained events and control boundaries in original order.

        ``events`` are the retained events (raw or classified) in increasing
        sequence order.  Every control record is applied after the retained
        event named by its ``after_seq`` (or before the first retained event
        when ``after_seq`` is ``None``).  Control records are not keyboard
        events, so replay does not invent a break for a removed device or for a
        censored hold.
        """

        replay_session = cls(selected_keys)
        controls_by_after: dict[int | None, list[ControlRecord]] = {}
        for record in control_records:
            if not isinstance(record, ControlRecord):
                raise InvalidInputError(
                    "control_records must contain ControlRecord instances"
                )
            if not isinstance(record.kind, ControlKind):
                raise InvalidInputError("control kind must be a ControlKind")
            if record.after_seq is not None:
                if isinstance(record.after_seq, bool) or not isinstance(
                    record.after_seq, int
                ):
                    raise InvalidInputError(
                        "control after_seq must be an integer or None"
                    )
            controls_by_after.setdefault(record.after_seq, []).append(record)

        for record in controls_by_after.pop(None, []):
            replay_session._apply_control_record(record)

        for event in events:
            raw_event = cls._as_replay_input(event)
            retained = replay_session.ingest(raw_event)
            if retained is None:
                raise InvalidInputError(
                    f"replay event sequence {raw_event.seq} was not retained"
                )
            for record in controls_by_after.pop(raw_event.seq, []):
                replay_session._apply_control_record(record)

        if controls_by_after:
            raise InvalidInputError(
                "control records reference event sequences missing from replay"
            )
        return replay_session

    @staticmethod
    def _as_replay_input(event: KeyInput | CoreEvent) -> KeyInput:
        if isinstance(event, KeyInput):
            return event
        if isinstance(event, CoreEvent):
            return KeyInput(
                seq=event.seq,
                t_rel_ns=event.t_rel_ns,
                device_id=event.device_id,
                scan_code=event.scan_code,
                extended=event.extended,
                key=event.key,
                action=event.action,
                e0=event.e0,
                e1=event.e1,
            )
        raise InvalidInputError("replay events must be KeyInput or CoreEvent")

    def _apply_control_record(self, record: ControlRecord) -> None:
        if record.kind is ControlKind.START:
            self.start(utc_label=record.utc_label)
        elif record.kind is ControlKind.PAUSE:
            self.pause(record.t_rel_ns)
        elif record.kind is ControlKind.RESUME:
            self.resume(record.t_rel_ns)
        elif record.kind is ControlKind.END:
            self.end(record.t_rel_ns)
        elif record.kind is ControlKind.DEVICE_REMOVED:
            if record.device_id is None:
                raise InvalidInputError(
                    "device_removed control record requires device_id"
                )
            self.device_removed(record.device_id, record.t_rel_ns)
        else:
            raise InvalidInputError("unknown control record kind")

    def ingest(self, event: KeyInput) -> CoreEvent | None:
        """Process one raw observation.

        Non-whitelisted keys are discarded before any order or state handling.
        Nothing about those keys, not even an aggregate count, is retained.
        Selected events arriving while paused are discarded without affecting
        state or the retained clock.
        """

        if not isinstance(event, KeyInput):
            raise InvalidInputError("event must be a KeyInput")
        if not isinstance(event.key, str) or not event.key:
            raise InvalidInputError("event key must be a non-empty string")

        # Whitelist rejection is intentionally the earliest semantic gate.
        if event.key not in self._selected:
            return None

        self._validate_event(event)

        if self._state == SessionState.PAUSED:
            return None
        if self._state != SessionState.RECORDING:
            raise SessionStateError(
                "events can only be retained while recording; "
                f"current state is {self._state.value}"
            )

        self._validate_stream_order(event)
        self._last_time_ns = event.t_rel_ns
        self._last_seq = event.seq
        return self._process_event(event)

    # ------------------------------------------------------------------
    # Event processing
    # ------------------------------------------------------------------
    def _process_event(self, event: KeyInput) -> CoreEvent:
        pair_key = (event.device_id, event.key)
        previous_state = self._key_states.get(pair_key, _KeyState.UNKNOWN)
        classification = self._classify(previous_state, event.action)

        counters = self._counters[event.key]
        if event.action == Action.MAKE:
            counters.raw_make += 1
            if classification == EventClass.OBSERVED_DOWN:
                counters.observed_down += 1
                self._open_holds[pair_key] = _OpenHold(
                    started_ns=event.t_rel_ns, origin_known=True
                )
                self._key_states[pair_key] = _KeyState.DOWN_KNOWN
                self._record_adjacent_down(event)
            elif classification == EventClass.UNKNOWN_ORIGIN:
                counters.unknown_origin += 1
                self._open_holds[pair_key] = _OpenHold(
                    started_ns=event.t_rel_ns, origin_known=False
                )
                self._key_states[pair_key] = _KeyState.DOWN_UNKNOWN
            elif classification == EventClass.REPEATED_MAKE:
                counters.repeated_make += 1
            else:
                raise RuntimeError("make classified as a break class")
        else:
            if classification == EventClass.OBSERVED_UP:
                open_hold = self._open_holds.pop(pair_key, None)
                if open_hold is None:
                    raise RuntimeError("observed up without an open hold")
                self._holds.append(
                    HoldRecord(
                        segment_id=self._require_active_segment_id(),
                        device_id=event.device_id,
                        key=event.key,
                        started_ns=open_hold.started_ns,
                        ended_ns=event.t_rel_ns,
                        origin_known=open_hold.origin_known,
                        censor_reason=None,
                    )
                )
                self._key_states[pair_key] = _KeyState.RELEASED
            elif classification == EventClass.ORPHAN_BREAK:
                counters.orphan_break += 1
                self._key_states[pair_key] = _KeyState.RELEASED
            else:
                raise RuntimeError("break classified as a make class")

        event_record = CoreEvent(
            seq=event.seq,
            t_rel_ns=event.t_rel_ns,
            segment_id=self._require_active_segment_id(),
            device_id=event.device_id,
            scan_code=event.scan_code,
            extended=event.extended,
            key=event.key,
            action=event.action,
            classification=classification,
            e0=event.e0,
            e1=event.e1,
        )
        self._events.append(event_record)
        self._update_trackers_for_event(event, classification)
        return event_record

    def _classify(self, previous_state: _KeyState, action: Action) -> EventClass:
        if action == Action.MAKE:
            if previous_state == _KeyState.UNKNOWN:
                return EventClass.UNKNOWN_ORIGIN
            if previous_state == _KeyState.RELEASED:
                return EventClass.OBSERVED_DOWN
            return EventClass.REPEATED_MAKE
        if previous_state in (_KeyState.DOWN_KNOWN, _KeyState.DOWN_UNKNOWN):
            return EventClass.OBSERVED_UP
        return EventClass.ORPHAN_BREAK

    def _record_adjacent_down(self, event: KeyInput) -> None:
        previous = self._last_observed_down.get(event.device_id)
        if previous is not None:
            previous_key, previous_t = previous
            self._adjacent_intervals.append(
                (previous_key, event.key, event.t_rel_ns - previous_t)
            )
        self._last_observed_down[event.device_id] = (event.key, event.t_rel_ns)

    # ------------------------------------------------------------------
    # Switch tracking
    # ------------------------------------------------------------------
    def _update_trackers_for_event(
        self, event: KeyInput, classification: EventClass
    ) -> None:
        pair = _PAIR_BY_KEY.get(event.key)
        if pair is None or not pair[0] in self._selected or not pair[1] in self._selected:
            return

        tracker_key = (event.device_id, pair)
        tracker = self._trackers.get(tracker_key)
        if tracker is None:
            tracker = _SwitchTracker(
                pair=pair,
                device_id=event.device_id,
                on_switch=self._record_switch,
                on_cancel=self._record_cancellation,
            )
            self._trackers[tracker_key] = tracker

        states = {
            key: self._key_states.get((event.device_id, key), _KeyState.UNKNOWN)
            for key in pair
        }
        tracker.on_event(
            changed_key=event.key,
            classification=classification,
            t_rel_ns=event.t_rel_ns,
            seq=event.seq,
            states=states,
        )

    def _record_switch(
        self,
        device_id: str,
        old_key: str,
        new_key: str,
        old_up_ns: int,
        old_up_seq: int,
        new_down_ns: int,
        new_down_seq: int,
    ) -> None:
        if new_down_seq in self._used_new_down_seqs:
            raise RuntimeError("a down event was assigned to more than one switch")
        self._used_new_down_seqs.add(new_down_seq)
        self._switches.append(
            _SwitchRecord(
                segment_id=self._require_active_segment_id(),
                device_id=device_id,
                old_key=old_key,
                new_key=new_key,
                old_up_ns=old_up_ns,
                old_up_seq=old_up_seq,
                new_down_ns=new_down_ns,
                new_down_seq=new_down_seq,
                delta_ns=new_down_ns - old_up_ns,
            )
        )

    def _record_cancellation(self, reason: SwitchCancelReason) -> None:
        self._cancel_counts[reason] += 1

    def _reset_all_trackers(self) -> None:
        for tracker in self._trackers.values():
            tracker.reset_boundary()
        self._trackers.clear()

    def _reset_trackers_for_device(self, device_id: str) -> None:
        for tracker_key in [key for key in self._trackers if key[0] == device_id]:
            self._trackers.pop(tracker_key).reset_boundary()

    # ------------------------------------------------------------------
    # State and hold cleanup
    # ------------------------------------------------------------------
    def _close_open_holds(
        self,
        reason: CensorReason,
        ended_ns: int,
        *,
        device_id: str | None = None,
    ) -> None:
        segment_id = self._require_active_segment_id()
        for open_key in list(self._open_holds):
            if device_id is not None and open_key[0] != device_id:
                continue
            open_hold = self._open_holds.pop(open_key)
            self._holds.append(
                HoldRecord(
                    segment_id=segment_id,
                    device_id=open_key[0],
                    key=open_key[1],
                    started_ns=open_hold.started_ns,
                    ended_ns=ended_ns,
                    origin_known=open_hold.origin_known,
                    censor_reason=reason,
                )
            )

    def _clear_recording_state(self) -> None:
        self._key_states.clear()
        self._open_holds.clear()
        self._last_observed_down.clear()

    def _clear_device_state(self, device_id: str) -> None:
        for key in [item for item in self._key_states if item[0] == device_id]:
            del self._key_states[key]
        for key in [item for item in self._open_holds if item[0] == device_id]:
            del self._open_holds[key]
        self._last_observed_down.pop(device_id, None)

    # ------------------------------------------------------------------
    # Segments and time
    # ------------------------------------------------------------------
    def _open_segment(self, started_ns: int) -> None:
        self._active_segment_id = self._next_segment_id
        self._active_segment_start_ns = started_ns
        self._next_segment_id += 1

    def _close_active_segment(
        self, ended_ns: int, reason: SegmentEndReason
    ) -> None:
        if self._active_segment_id is None or self._active_segment_start_ns is None:
            raise RuntimeError("no active segment to close")
        self._closed_segments.append(
            Segment(
                segment_id=self._active_segment_id,
                started_ns=self._active_segment_start_ns,
                ended_ns=ended_ns,
                end_reason=reason,
            )
        )
        self._active_segment_id = None
        self._active_segment_start_ns = None

    def _require_active_segment_id(self) -> int:
        if self._active_segment_id is None:
            raise RuntimeError("no active recording segment")
        return self._active_segment_id

    def _validate_boundary_time(self, t_rel_ns: int) -> None:
        self._require_int("t_rel_ns", t_rel_ns)
        if t_rel_ns < 0:
            raise InvalidInputError("t_rel_ns must be non-negative")
        if t_rel_ns < self._last_time_ns:
            raise NonMonotonicTimeError(
                f"boundary time {t_rel_ns} is earlier than "
                f"the last retained time {self._last_time_ns}"
            )

    def _validate_stream_order(self, event: KeyInput) -> None:
        if event.t_rel_ns < self._last_time_ns:
            raise NonMonotonicTimeError(
                f"event time {event.t_rel_ns} is earlier than "
                f"the last retained time {self._last_time_ns}"
            )
        if self._last_seq is not None and event.seq <= self._last_seq:
            raise NonIncreasingSequenceError(
                f"event sequence {event.seq} is not greater than "
                f"the last retained sequence {self._last_seq}"
            )

    # ------------------------------------------------------------------
    # Validation
    # ------------------------------------------------------------------
    def _validate_event(self, event: KeyInput) -> None:
        self._require_int("seq", event.seq)
        if event.seq < 0:
            raise InvalidInputError("seq must be non-negative")
        self._require_int("t_rel_ns", event.t_rel_ns)
        if event.t_rel_ns < 0:
            raise InvalidInputError("t_rel_ns must be non-negative")
        self._require_nonempty_string("device_id", event.device_id)
        self._require_int("scan_code", event.scan_code)
        if not 0 <= event.scan_code <= 0xFFFF:
            raise InvalidInputError("scan_code must be in 0..0xFFFF")
        if not isinstance(event.extended, bool):
            raise InvalidInputError("extended must be a bool")
        if not isinstance(event.e0, bool) or not isinstance(event.e1, bool):
            raise InvalidInputError("e0 and e1 must be bools")
        if not isinstance(event.key, str) or not event.key:
            raise InvalidInputError("key must be a non-empty string")
        if not isinstance(event.action, Action):
            raise InvalidInputError("action must be an Action")

    @staticmethod
    def _require_int(name: str, value: int) -> None:
        if isinstance(value, bool) or not isinstance(value, int):
            raise InvalidInputError(f"{name} must be an integer")

    @staticmethod
    def _require_nonempty_string(name: str, value: str) -> None:
        if not isinstance(value, str) or not value:
            raise InvalidInputError(f"{name} must be a non-empty string")

    # ------------------------------------------------------------------
    # Reporting
    # ------------------------------------------------------------------
    def report(self) -> SessionReport:
        """Build an immutable report snapshot."""

        holds = tuple(self._holds)
        segments = list(self._closed_segments)
        if self._active_segment_id is not None and self._active_segment_start_ns is not None:
            segments.append(
                Segment(
                    segment_id=self._active_segment_id,
                    started_ns=self._active_segment_start_ns,
                    ended_ns=None,
                    end_reason=None,
                )
            )

        effective = sum(
            segment.ended_ns - segment.started_ns
            for segment in self._closed_segments
            if segment.ended_ns is not None
        )
        if self._active_segment_id is not None and self._active_segment_start_ns is not None:
            effective += self._last_time_ns - self._active_segment_start_ns

        if self._state == SessionState.NOT_STARTED:
            total = 0
        else:
            total = self._last_time_ns

        key_reports: dict[str, KeyReport] = {}
        for key in self._selected_keys:
            key_holds = [hold for hold in holds if hold.key == key]
            complete_holds = [
                hold
                for hold in key_holds
                if hold.origin_known and hold.censor_reason is None
            ]
            unknown_origin_closed = [
                hold
                for hold in key_holds
                if not hold.origin_known and hold.censor_reason is None
            ]
            censored = [
                hold for hold in key_holds if hold.censor_reason is not None
            ]
            censored_known = [hold for hold in censored if hold.origin_known]
            censored_unknown = [hold for hold in censored if not hold.origin_known]
            counters = self._counters[key]
            key_reports[key] = KeyReport(
                key=key,
                raw_make_count=counters.raw_make,
                observed_down_count=counters.observed_down,
                repeated_make_count=counters.repeated_make,
                unknown_origin_count=counters.unknown_origin,
                orphan_break_count=counters.orphan_break,
                complete_hold_count=len(complete_holds),
                unknown_origin_closed_count=len(unknown_origin_closed),
                censored_count=len(censored),
                censored_known_origin_count=len(censored_known),
                censored_unknown_origin_count=len(censored_unknown),
                complete_hold_durations=DurationStats.from_values(
                    hold.ended_ns - hold.started_ns for hold in complete_holds
                ),
            )

        censored_by_reason = {reason: 0 for reason in CensorReason}
        for hold in holds:
            if hold.censor_reason is not None:
                censored_by_reason[hold.censor_reason] += 1

        return SessionReport(
            state=self._state,
            started=self._state != SessionState.NOT_STARTED,
            ended=self._state == SessionState.ENDED,
            utc_label=self._utc_label,
            total_duration_ns=total,
            effective_duration_ns=effective,
            segments=tuple(segments),
            selected_keys=self._selected_keys,
            keys=key_reports,
            adjacent_down=self._build_adjacent_report(),
            overlaps=self._build_overlap_reports(holds),
            switches=self._build_switch_reports(),
            switch_cancellations=SwitchCancellationCounts(
                old_key_pressed_again=self._cancel_counts[
                    SwitchCancelReason.OLD_KEY_PRESSED_AGAIN
                ],
                reverse_key_released_first=self._cancel_counts[
                    SwitchCancelReason.REVERSE_KEY_RELEASED_FIRST
                ],
                boundary=self._cancel_counts[SwitchCancelReason.BOUNDARY],
                unknown_state=self._cancel_counts[SwitchCancelReason.UNKNOWN_STATE],
            ),
            censored_by_reason=censored_by_reason,
        )

    def _build_adjacent_report(self) -> AdjacentDownReport:
        all_values: list[int] = []
        cross_values: list[int] = []
        same_values: list[int] = []
        buckets: dict[tuple[str, str], list[int]] = {
            (first, second): []
            for first in self._selected_keys
            for second in self._selected_keys
        }
        for first, second, interval in self._adjacent_intervals:
            all_values.append(interval)
            if first == second:
                same_values.append(interval)
            else:
                cross_values.append(interval)
            buckets[(first, second)].append(interval)

        return AdjacentDownReport(
            all=DurationStats.from_values(all_values),
            cross_key=DurationStats.from_values(cross_values),
            same_key=DurationStats.from_values(same_values),
            by_pair={
                pair: DurationStats.from_values(values)
                for pair, values in buckets.items()
            },
        )

    def _build_overlap_reports(
        self, holds: tuple[HoldRecord, ...]
    ) -> dict[tuple[str, str], OverlapReport]:
        reports: dict[tuple[str, str], OverlapReport] = {}
        for pair in _OVERLAP_PAIRS:
            valid: list[int] = []
            censored: list[int] = []
            unknown_origin: list[int] = []

            groups: dict[
                tuple[str, int], dict[str, list[HoldRecord]]
            ] = defaultdict(lambda: {pair[0]: [], pair[1]: []})
            for hold in holds:
                if hold.key in pair:
                    groups[(hold.device_id, hold.segment_id)][hold.key].append(hold)

            for by_key in groups.values():
                first_holds = sorted(
                    by_key[pair[0]], key=lambda item: (item.started_ns, item.ended_ns)
                )
                second_holds = sorted(
                    by_key[pair[1]], key=lambda item: (item.started_ns, item.ended_ns)
                )
                first_index = 0
                second_index = 0
                while first_index < len(first_holds) and second_index < len(second_holds):
                    first = first_holds[first_index]
                    second = second_holds[second_index]
                    overlap_start = max(first.started_ns, second.started_ns)
                    overlap_end = min(first.ended_ns, second.ended_ns)
                    if overlap_end > overlap_start:
                        duration = overlap_end - overlap_start
                        if not first.origin_known or not second.origin_known:
                            unknown_origin.append(duration)
                        elif (
                            first.censor_reason is None
                            and first.ended_ns == overlap_end
                        ) or (
                            second.censor_reason is None
                            and second.ended_ns == overlap_end
                        ):
                            # The overlap end is an observed break.  A later
                            # censor of the other hold must not retroactively
                            # invalidate an earlier fully observed overlap.
                            valid.append(duration)
                        else:
                            censored.append(duration)

                    if first.ended_ns < second.ended_ns:
                        first_index += 1
                    elif second.ended_ns < first.ended_ns:
                        second_index += 1
                    else:
                        first_index += 1
                        second_index += 1

            reports[pair] = OverlapReport(
                first_key=pair[0],
                second_key=pair[1],
                valid=DurationStats.from_values(valid),
                censored=DurationStats.from_values(censored),
                unknown_origin_excluded=DurationStats.from_values(unknown_origin),
            )
        return reports

    def _build_switch_reports(self) -> dict[tuple[str, str], SwitchReport]:
        buckets: dict[tuple[str, str], list[int]] = {
            pair: [] for pair in _SWITCH_DIRECTIONS
        }
        for record in self._switches:
            buckets[(record.old_key, record.new_key)].append(record.delta_ns)

        reports: dict[tuple[str, str], SwitchReport] = {}
        for pair in _SWITCH_DIRECTIONS:
            deltas = buckets[pair]
            reports[pair] = SwitchReport(
                old_key=pair[0],
                new_key=pair[1],
                count=len(deltas),
                delta=DurationStats.from_values(deltas),
                positive_count=sum(1 for value in deltas if value > 0),
                negative_count=sum(1 for value in deltas if value < 0),
                zero_count=sum(1 for value in deltas if value == 0),
            )
        return reports
