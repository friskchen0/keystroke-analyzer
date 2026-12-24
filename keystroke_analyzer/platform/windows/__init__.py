"""Windows keyboard Raw Input adapter.

P1 supports a fixed, explicit Set-1 scan-code table.  Windows API objects are
loaded lazily inside :class:`WindowsRawInputSource`; importing this package on
Linux does not load user32/wtsapi32.
"""

from __future__ import annotations

from .keymap import KeyMapError, KeySpec, normalize_selected_keys, parse_key_whitelist
from .raw_input import CaptureError, WindowsRawInputSource
from .pipeline import (
    CaptureController,
    CapturePhase,
    CapturedKey,
    DiagnosticSnapshot,
    OperationMailbox,
    SessionProcessor,
)

__all__ = [
    "CaptureController",
    "CaptureError",
    "CapturePhase",
    "CapturedKey",
    "DiagnosticSnapshot",
    "KeyMapError",
    "KeySpec",
    "OperationMailbox",
    "SessionProcessor",
    "WindowsRawInputSource",
    "normalize_selected_keys",
    "parse_key_whitelist",
]
