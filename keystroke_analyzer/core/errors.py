"""Exceptions raised by the deterministic core."""

from __future__ import annotations


class CoreError(Exception):
    """Base class for core errors."""


class InvalidInputError(CoreError, ValueError):
    """An input event or clock value violates the core contract."""


class NonMonotonicTimeError(InvalidInputError):
    """A retained event or boundary moved the session clock backwards."""


class NonIncreasingSequenceError(InvalidInputError):
    """A retained event reused or lowered its sequence number."""


class SessionStateError(CoreError):
    """A lifecycle operation is invalid in the current session state."""
