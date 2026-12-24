"""Immutable statistics and report structures.

Durations are integer nanoseconds.  Means and medians are exact
``fractions.Fraction`` values so that large integer timestamps do not lose
precision.  Empty summaries use ``None`` for mean/median/min/max; their count
is zero and their (empty) sum is zero.  No NaN is used.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from fractions import Fraction

from .models import CensorReason, Segment, SessionState


@dataclass(frozen=True, slots=True)
class DurationStats:
    """Summary of a possibly empty multiset of durations in nanoseconds."""

    count: int
    total_ns: int
    min_ns: int | None
    max_ns: int | None
    mean_ns: Fraction | None
    median_ns: Fraction | None

    @classmethod
    def from_values(cls, values: Iterable[int]) -> "DurationStats":
        items = tuple(values)
        if not items:
            return cls(
                count=0,
                total_ns=0,
                min_ns=None,
                max_ns=None,
                mean_ns=None,
                median_ns=None,
            )

        ordered = sorted(items)
        count = len(ordered)
        middle = count // 2
        if count % 2:
            median = Fraction(ordered[middle], 1)
        else:
            median = Fraction(ordered[middle - 1] + ordered[middle], 2)
        total = sum(ordered)
        return cls(
            count=count,
            total_ns=total,
            min_ns=ordered[0],
            max_ns=ordered[-1],
            mean_ns=Fraction(total, count),
            median_ns=median,
        )


@dataclass(frozen=True, slots=True)
class KeyReport:
    """Per-key counters and complete-hold duration summary."""

    key: str
    raw_make_count: int
    observed_down_count: int
    repeated_make_count: int
    unknown_origin_count: int
    orphan_break_count: int
    complete_hold_count: int
    unknown_origin_closed_count: int
    censored_count: int
    censored_known_origin_count: int
    censored_unknown_origin_count: int
    complete_hold_durations: DurationStats


@dataclass(frozen=True, slots=True)
class AdjacentDownReport:
    """Intervals between adjacent eligible known-origin down events.

    ``all`` covers all selected keys.  ``cross_key`` and ``same_key`` split
    the same samples; ``by_pair`` contains every ordered pair of selected keys,
    including pairs with no samples.
    """

    all: DurationStats
    cross_key: DurationStats
    same_key: DurationStats
    by_pair: Mapping[tuple[str, str], DurationStats]


@dataclass(frozen=True, slots=True)
class OverlapReport:
    """Positive-duration overlaps for one opposite direction pair.

    ``valid`` contains known-origin overlaps whose start and end were both
    observed.  A participating hold that is censored later does not invalidate
    an overlap that already ended at an observed break.  ``censored`` contains
    known-origin overlaps whose end is a boundary rather than an observed break.
    ``unknown_origin_excluded`` contains overlaps involving at least one
    unknown-origin hold and is excluded from the other two summaries.
    """

    first_key: str
    second_key: str
    valid: DurationStats
    censored: DurationStats
    unknown_origin_excluded: DurationStats


@dataclass(frozen=True, slots=True)
class SwitchReport:
    """Switch statistics for one directed pair."""

    old_key: str
    new_key: str
    count: int
    delta: DurationStats
    positive_count: int
    negative_count: int
    zero_count: int


@dataclass(frozen=True, slots=True)
class SwitchCancellationCounts:
    """Counts of discarded switch candidates, by reason."""

    old_key_pressed_again: int
    reverse_key_released_first: int
    boundary: int
    unknown_state: int

    @property
    def total(self) -> int:
        return (
            self.old_key_pressed_again
            + self.reverse_key_released_first
            + self.boundary
            + self.unknown_state
        )


@dataclass(frozen=True, slots=True)
class SessionReport:
    """Snapshot of session timing and derived statistics.

    ``total_duration_ns`` is elapsed session time from the session start
    (including pauses and idle time up to the latest retained timestamp).
    ``effective_duration_ns`` is the sum of active recording segments.

    Final reports should be taken after pausing or ending; holds still open in
    an active segment are not counted as complete or censored until a boundary
    closes them.
    """

    state: SessionState
    started: bool
    ended: bool
    utc_label: str | None
    total_duration_ns: int
    effective_duration_ns: int
    segments: tuple[Segment, ...]
    selected_keys: tuple[str, ...]
    keys: Mapping[str, KeyReport]
    adjacent_down: AdjacentDownReport
    overlaps: Mapping[tuple[str, str], OverlapReport]
    switches: Mapping[tuple[str, str], SwitchReport]
    switch_cancellations: SwitchCancellationCounts
    censored_by_reason: Mapping[CensorReason, int]
