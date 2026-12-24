"""Windows 11 source-run entry point for the P1 diagnostic capture window.

Run from the repository root:

    python -m keystroke_analyzer.platform.windows.app --keys W,A,S,D

No third-party package, elevated privilege, or persistent file is required in
P1.  There is no capture before the user presses "开始".
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence

from .keymap import KeyMapError, parse_key_whitelist
from .pipeline import CaptureController
from .raw_input import WindowsRawInputSource


def start_capture_source(source, controller) -> bool:
    """Start a source and propagate startup/registration failures visibly."""

    try:
        source.start()
    except Exception as exc:
        controller.report_source_error(f"采集启动失败：{exc}")
        return False
    controller.mark_source_ready()
    return True


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="keystroke-analyzer-p1",
        description=(
            "P1 Windows Raw Input diagnostic window. "
            "Records only explicitly whitelisted keys."
        ),
    )
    parser.add_argument(
        "--keys",
        default="W,A,S,D",
        metavar="KEY,KEY,...",
        help=(
            "Comma-separated whitelist (default: W,A,S,D). Supported names are "
            "A-Z, 1-9/0, ESC, TAB, BACKSPACE, SPACE, CAPSLOCK, ENTER, "
            "NUMPADENTER, LCTRL/RCTRL, LSHIFT/RSHIFT, LALT/RALT, arrows, "
            "HOME/END/PAGEUP/PAGEDOWN/INSERT/DELETE and F1-F12."
        ),
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if sys.platform != "win32":
        print(
            "P1 Raw Input capture is Windows-only; "
            f"current platform is {sys.platform}.",
            file=sys.stderr,
        )
        return 2
    try:
        selected_keys = parse_key_whitelist(args.keys)
    except KeyMapError as exc:
        print(f"Invalid key whitelist: {exc}", file=sys.stderr)
        return 2

    controller = CaptureController(selected_keys)
    source = WindowsRawInputSource(
        selected_keys,
        on_key=controller.submit_key,
        on_device_removed=controller.submit_device_removed,
        on_auto_pause=controller.submit_auto_pause,
        on_error=controller.report_source_error,
    )
    controller.start_worker()
    try:
        # Start capture before opening the window so the first screen can show
        # either "stopped" or a real registration error, never a false ready
        # state.  The source is not recording until the user presses 开始.
        start_capture_source(source, controller)
        from ...ui.diagnostic import run_diagnostic

        run_diagnostic(controller)
        return 0
    finally:
        try:
            source.stop()
        except Exception as exc:
            print(f"Capture source did not stop cleanly: {exc}", file=sys.stderr)
        try:
            controller.shutdown()
        except Exception as exc:
            print(f"Processor did not stop cleanly: {exc}", file=sys.stderr)


if __name__ == "__main__":
    raise SystemExit(main())
