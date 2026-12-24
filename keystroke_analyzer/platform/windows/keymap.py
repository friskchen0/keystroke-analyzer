"""Explicit Windows Set-1 keyboard scan-code identities.

Raw Input prefixes E0/E1 are part of key identity.  A scan code is never
resolved without its exact prefix bits, so e.g. E0 0x20 cannot masquerade as
D.  Only keys in this table can be whitelisted by the P1 adapter.  The E1
Pause/Break sequence and the ambiguous special keys (Print Screen, Num Lock,
Pause, Scroll Lock) are intentionally unsupported in P1.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Final


class KeyMapError(ValueError):
    """A requested key is not in the supported P1 key table."""


@dataclass(frozen=True, slots=True)
class KeySpec:
    """One physical key identity for a Set-1 scan code and prefix bits."""

    key: str
    scan_code: int
    e0: bool = False
    e1: bool = False

    @property
    def raw_identity(self) -> tuple[int, bool, bool]:
        return (self.scan_code, self.e0, self.e1)


def _key(key: str, scan_code: int, *, e0: bool = False) -> KeySpec:
    # E1 keys are deliberately not present in the P1 whitelist table.
    return KeySpec(key, scan_code, e0=e0)


# Explicit table, not a scan-code-only lookup.  Keeping this as data makes the
# E0 collisions (Ctrl/Alt, Enter/Numpad Enter, arrows/numpad, etc.) visible.
_KEY_SPECS: Final[tuple[KeySpec, ...]] = (
    _key("ESC", 0x01),
    _key("1", 0x02),
    _key("2", 0x03),
    _key("3", 0x04),
    _key("4", 0x05),
    _key("5", 0x06),
    _key("6", 0x07),
    _key("7", 0x08),
    _key("8", 0x09),
    _key("9", 0x0A),
    _key("0", 0x0B),
    _key("BACKSPACE", 0x0E),
    _key("TAB", 0x0F),
    _key("Q", 0x10),
    _key("W", 0x11),
    _key("E", 0x12),
    _key("R", 0x13),
    _key("T", 0x14),
    _key("Y", 0x15),
    _key("U", 0x16),
    _key("I", 0x17),
    _key("O", 0x18),
    _key("P", 0x19),
    _key("ENTER", 0x1C),
    _key("LCTRL", 0x1D),
    _key("A", 0x1E),
    _key("S", 0x1F),
    _key("D", 0x20),
    _key("F", 0x21),
    _key("G", 0x22),
    _key("H", 0x23),
    _key("J", 0x24),
    _key("K", 0x25),
    _key("L", 0x26),
    _key("LSHIFT", 0x2A),
    _key("Z", 0x2C),
    _key("X", 0x2D),
    _key("C", 0x2E),
    _key("V", 0x2F),
    _key("B", 0x30),
    _key("N", 0x31),
    _key("M", 0x32),
    _key("RSHIFT", 0x36),
    _key("LALT", 0x38),
    _key("SPACE", 0x39),
    _key("CAPSLOCK", 0x3A),
    _key("F1", 0x3B),
    _key("F2", 0x3C),
    _key("F3", 0x3D),
    _key("F4", 0x3E),
    _key("F5", 0x3F),
    _key("F6", 0x40),
    _key("F7", 0x41),
    _key("F8", 0x42),
    _key("F9", 0x43),
    _key("F10", 0x44),
    _key("F11", 0x57),
    _key("F12", 0x58),
    _key("NUMPADENTER", 0x1C, e0=True),
    _key("RCTRL", 0x1D, e0=True),
    _key("RALT", 0x38, e0=True),
    _key("HOME", 0x47, e0=True),
    _key("UP", 0x48, e0=True),
    _key("PAGEUP", 0x49, e0=True),
    _key("LEFT", 0x4B, e0=True),
    _key("RIGHT", 0x4D, e0=True),
    _key("END", 0x4F, e0=True),
    _key("DOWN", 0x50, e0=True),
    _key("PAGEDOWN", 0x51, e0=True),
    _key("INSERT", 0x52, e0=True),
    _key("DELETE", 0x53, e0=True),
)

# Validated once so duplicate scan-code identities cannot silently share state.
_SPEC_BY_KEY: Final[dict[str, KeySpec]] = {}
_SPEC_BY_RAW: Final[dict[tuple[int, bool, bool], KeySpec]] = {}
for _spec in _KEY_SPECS:
    if _spec.key in _SPEC_BY_KEY:
        raise RuntimeError(f"duplicate key name: {_spec.key}")
    if _spec.raw_identity in _SPEC_BY_RAW:
        raise RuntimeError(f"duplicate raw key identity: {_spec.raw_identity}")
    _SPEC_BY_KEY[_spec.key] = _spec
    _SPEC_BY_RAW[_spec.raw_identity] = _spec

KEY_SPECS: Final[tuple[KeySpec, ...]] = _KEY_SPECS
SUPPORTED_KEYS: Final[tuple[str, ...]] = tuple(sorted(_SPEC_BY_KEY))
KEY_SPEC_BY_KEY: Final[Mapping[str, KeySpec]] = _SPEC_BY_KEY
KEY_SPEC_BY_RAW: Final[Mapping[tuple[int, bool, bool], KeySpec]] = _SPEC_BY_RAW


def lookup_key(
    scan_code: int,
    *,
    e0: bool = False,
    e1: bool = False,
) -> KeySpec | None:
    """Resolve a scan code only with its exact E0/E1 prefix bits."""

    return KEY_SPEC_BY_RAW.get((int(scan_code), bool(e0), bool(e1)))


def normalize_selected_keys(keys: Iterable[str]) -> tuple[str, ...]:
    """Validate, uppercase, deduplicate and sort a P1 key whitelist."""

    if isinstance(keys, str):
        raise KeyMapError("selected_keys must be an iterable of key names")
    normalized: set[str] = set()
    for raw_key in keys:
        if not isinstance(raw_key, str):
            raise KeyMapError("key names must be strings")
        key = raw_key.strip().upper()
        if not key:
            raise KeyMapError("empty key name in whitelist")
        if key not in KEY_SPEC_BY_KEY:
            raise KeyMapError(f"unsupported P1 key: {key}")
        normalized.add(key)
    if not normalized:
        raise KeyMapError("whitelist must contain at least one key")
    return tuple(sorted(normalized))


def parse_key_whitelist(text: str) -> tuple[str, ...]:
    """Parse a comma-separated command-line whitelist such as ``W,A,S,D``."""

    return normalize_selected_keys(part for part in text.split(","))


def selected_raw_lookup(
    selected_keys: Iterable[str],
) -> dict[tuple[int, bool, bool], KeySpec]:
    """Map raw (scan, E0, E1) tuples to whitelisted key specs."""

    result: dict[tuple[int, bool, bool], KeySpec] = {}
    for key in normalize_selected_keys(selected_keys):
        spec = KEY_SPEC_BY_KEY[key]
        result[spec.raw_identity] = spec
    return result
