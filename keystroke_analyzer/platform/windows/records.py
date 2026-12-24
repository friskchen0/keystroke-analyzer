"""Small immutable records shared by the P1 adapter and controller."""

from __future__ import annotations

from dataclasses import dataclass

from ...core import Action


@dataclass(frozen=True, slots=True)
class CapturedKey:
    """A whitelisted keyboard observation immediately after Raw Input decode.

    ``captured_ns`` is an absolute ``time.perf_counter_ns`` value.  The
    controller converts it to the core's relative nanoseconds at the session
    boundary.  No text, device path, or raw packet bytes are retained.
    """

    seq: int
    captured_ns: int
    device_id: str
    key: str
    action: Action
    scan_code: int
    e0: bool = False
    e1: bool = False

    @property
    def extended(self) -> bool:
        return bool(self.e0 or self.e1)
