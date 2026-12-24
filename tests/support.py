"""Deterministic test helpers.  No OS input is injected."""

from __future__ import annotations

from collections.abc import Iterable

from keystroke_analyzer.core import Action, CoreEvent, KeyInput, Session

NS_PER_MS = 1_000_000

SCAN_CODES = {
    "A": 0x1E,
    "D": 0x20,
    "W": 0x11,
    "S": 0x1F,
    "Q": 0x10,
}


def ms(value: int) -> int:
    """Convert milliseconds to integer nanoseconds."""

    return value * NS_PER_MS


class SessionScript:
    """Feed deterministic events with monotonically increasing sequence numbers."""

    def __init__(self, session: Session) -> None:
        self.session = session
        self._next_seq = 0

    def _take_seq(self) -> int:
        self._next_seq += 1
        return self._next_seq

    def send(
        self,
        key: str,
        action: Action,
        t_rel_ns: int,
        *,
        device: str = "dev-1",
        scan_code: int | None = None,
        extended: bool = False,
    ) -> CoreEvent | None:
        event = KeyInput(
            seq=self._take_seq(),
            t_rel_ns=t_rel_ns,
            device_id=device,
            scan_code=SCAN_CODES.get(key, 0) if scan_code is None else scan_code,
            extended=extended,
            key=key,
            action=action,
        )
        return self.session.ingest(event)

    def down(
        self,
        key: str,
        t_rel_ns: int,
        *,
        device: str = "dev-1",
        scan_code: int | None = None,
        extended: bool = False,
    ) -> CoreEvent | None:
        return self.send(
            key,
            Action.MAKE,
            t_rel_ns,
            device=device,
            scan_code=scan_code,
            extended=extended,
        )

    def up(
        self,
        key: str,
        t_rel_ns: int,
        *,
        device: str = "dev-1",
        scan_code: int | None = None,
        extended: bool = False,
    ) -> CoreEvent | None:
        return self.send(
            key,
            Action.BREAK,
            t_rel_ns,
            device=device,
            scan_code=scan_code,
            extended=extended,
        )

    def baseline(
        self,
        keys: Iterable[str],
        t_rel_ns: int,
        *,
        device: str = "dev-1",
    ) -> list[CoreEvent | None]:
        return [self.up(key, t_rel_ns, device=device) for key in keys]
