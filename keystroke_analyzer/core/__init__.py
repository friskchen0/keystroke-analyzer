"""Platform-independent offline keyboard event core."""

from __future__ import annotations

from .errors import (
    CoreError,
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
from .session import Session
from .stats import (
    AdjacentDownReport,
    DurationStats,
    KeyReport,
    OverlapReport,
    SessionReport,
    SwitchCancellationCounts,
    SwitchReport,
)

__all__ = [
    "Action",
    "AdjacentDownReport",
    "CensorReason",
    "ControlKind",
    "ControlRecord",
    "CoreError",
    "CoreEvent",
    "DEFAULT_SELECTED_KEYS",
    "DurationStats",
    "EventClass",
    "HoldRecord",
    "InvalidInputError",
    "KeyInput",
    "KeyReport",
    "NonIncreasingSequenceError",
    "NonMonotonicTimeError",
    "OverlapReport",
    "Segment",
    "SegmentEndReason",
    "Session",
    "SessionReport",
    "SessionState",
    "SessionStateError",
    "SwitchCancellationCounts",
    "SwitchCancelReason",
    "SwitchReport",
]
