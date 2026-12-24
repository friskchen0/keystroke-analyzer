"""Core data model for the offline keystroke analyzer.

The core deliberately contains no Windows, tkinter, wall-clock, or storage
dependencies.  Callers supply integer timestamps relative to the session start.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Final

DEFAULT_SELECTED_KEYS: Final[tuple[str, ...]] = ("A", "D", "W", "S")


class Action(StrEnum):
    """The two raw keyboard actions retained by the core."""

    MAKE = "make"
    BREAK = "break"


class EventClass(StrEnum):
    """Derived classification of an accepted, active, whitelisted event."""

    OBSERVED_DOWN = "observed_down"
    UNKNOWN_ORIGIN = "unknown_origin"
    REPEATED_MAKE = "repeated_make"
    OBSERVED_UP = "observed_up"
    ORPHAN_BREAK = "orphan_break"


class SessionState(StrEnum):
    NOT_STARTED = "not_started"
    RECORDING = "recording"
    PAUSED = "paused"
    ENDED = "ended"


class CensorReason(StrEnum):
    """Why an observed hold was closed without a real break event."""

    PAUSE = "pause"
    END = "end"
    DEVICE_REMOVED = "device_removed"


class SegmentEndReason(StrEnum):
    PAUSE = "pause"
    END = "end"


class ControlKind(StrEnum):
    """Retainable control-boundary operations for deterministic replay."""

    START = "start"
    PAUSE = "pause"
    RESUME = "resume"
    END = "end"
    DEVICE_REMOVED = "device_removed"


@dataclass(frozen=True, slots=True)
class ControlRecord:
    """A retained control boundary, ordered relative to retained events.

    ``after_seq`` is the sequence number of the last retained event seen before
    this control operation, or ``None`` if no retained event preceded it.  The
    record is kept separately from keyboard events: censoring a hold or removing
    a device does not create a synthetic key-up event.
    """

    kind: ControlKind
    t_rel_ns: int
    after_seq: int | None
    device_id: str | None = None
    utc_label: str | None = None


class SwitchCancelReason(StrEnum):
    OLD_KEY_PRESSED_AGAIN = "old_key_pressed_again"
    REVERSE_KEY_RELEASED_FIRST = "reverse_key_released_first"
    BOUNDARY = "boundary"
    UNKNOWN_STATE = "unknown_state"


@dataclass(frozen=True, slots=True)
class KeyInput:
    """Caller-supplied raw observation.

    Segment assignment and derived classification are added by ``Session``.
    ``device_id`` is an opaque, session-local anonymous identifier.  Scan code
    and extended flags are preserved, but state isolation uses (device, key).
    ``e0``/``e1`` are optional exact prefix flags; ``extended`` is retained for
    compatibility and is the combined E0-or-E1 marker in adapter events.
    """

    seq: int
    t_rel_ns: int
    device_id: str
    scan_code: int
    extended: bool
    key: str
    action: Action
    # Platform adapters can retain the exact Windows Raw Input prefix bits.
    # ``extended`` remains the combined compatibility flag (E0 or E1).
    e0: bool = False
    e1: bool = False


@dataclass(frozen=True, slots=True)
class CoreEvent:
    """An accepted event retained by the core, plus derived classification."""

    seq: int
    t_rel_ns: int
    segment_id: int
    device_id: str
    scan_code: int
    extended: bool
    key: str
    action: Action
    classification: EventClass
    e0: bool = False
    e1: bool = False


@dataclass(frozen=True, slots=True)
class Segment:
    """A contiguous active recording segment.

    While the segment is still active, ``ended_ns`` and ``end_reason`` are
    ``None``.  Pausing ends the segment; resuming starts a new segment.
    """

    segment_id: int
    started_ns: int
    ended_ns: int | None
    end_reason: SegmentEndReason | None


@dataclass(frozen=True, slots=True)
class HoldRecord:
    """A hold closed by a break or by a non-key boundary.

    ``censor_reason is None`` means an observed break ended the hold.  For a
    censored hold, ``ended_ns`` is the boundary time, not a fabricated key-up.
    """

    segment_id: int
    device_id: str
    key: str
    started_ns: int
    ended_ns: int
    origin_known: bool
    censor_reason: CensorReason | None
