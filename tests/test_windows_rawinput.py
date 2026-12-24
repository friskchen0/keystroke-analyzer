"""Offline Raw Input parsing and platform-isolation tests.

These tests never start real Windows Raw Input. The non-Windows start guard is
skipped on win32; Windows registration/input validation is the manual checklist
in reports/P1.md.
"""

from __future__ import annotations

import subprocess
import sys
import unittest

from keystroke_analyzer.core import Action
from keystroke_analyzer.platform.windows.raw_input import (
    DeviceRegistry,
    RawInputFormatError,
    CaptureError,
    GIDC_REMOVAL,
    PBT_APMSUSPEND,
    RAWINPUTHEADER,
    RAWINPUT_KEYBOARD,
    RAWKEYBOARD,
    RIM_INPUT,
    RIM_INPUTSINK,
    RIM_TYPEKEYBOARD,
    RI_KEY_BREAK,
    RI_KEY_E0,
    RI_KEY_E1,
    WM_INPUT,
    WM_INPUT_DEVICE_CHANGE,
    WM_POWERBROADCAST,
    WM_WTSSESSION_CHANGE,
    WTS_SESSION_LOCK,
    WindowsRawInputSource,
    parse_raw_keyboard,
    sizeof,
)


def make_packet(
    *,
    scan_code: int = 0x20,
    flags: int = 0,
    vkey: int = 0x44,
    device: int | None = 0x1234,
    dw_type: int = RIM_TYPEKEYBOARD,
    message: int = 0x0100,
) -> bytes:
    header = RAWINPUTHEADER()
    header.dwType = dw_type
    header.dwSize = sizeof(RAWINPUT_KEYBOARD)
    header.hDevice = device
    header.wParam = 0
    keyboard = RAWKEYBOARD()
    keyboard.MakeCode = scan_code
    keyboard.Flags = flags
    keyboard.Reserved = 0
    keyboard.VKey = vkey
    keyboard.Message = message
    keyboard.ExtraInformation = 0
    return bytes(RAWINPUT_KEYBOARD(header, keyboard))


class FakeUser32:
    """Record the WM_INPUT cleanup call without loading a Windows DLL."""

    def __init__(self, log: list[str] | None = None, *, fail_cleanup: bool = False) -> None:
        self.log = log
        self.fail_cleanup = fail_cleanup
        self.defproc_calls: list[tuple[int, int]] = []

    def DefWindowProcW(self, hwnd, message, wparam, lparam):
        self.defproc_calls.append((int(message), int(wparam)))
        if self.log is not None:
            self.log.append("defproc")
        if self.fail_cleanup:
            raise RuntimeError("cleanup failed")
        return 0


class RawInputParserTests(unittest.TestCase):
    def test_make_and_break_flags_are_preserved(self):
        make = parse_raw_keyboard(make_packet(flags=0))
        release = parse_raw_keyboard(make_packet(flags=RI_KEY_BREAK))
        self.assertIsNotNone(make)
        self.assertIsNotNone(release)
        self.assertFalse(make.is_break)
        self.assertTrue(release.is_break)
        self.assertEqual(make.scan_code, 0x20)
        self.assertEqual(make.vkey, 0x44)
        self.assertEqual(make.device_handle, 0x1234)

    def test_e0_and_e1_are_kept_separately_from_break(self):
        event = parse_raw_keyboard(
            make_packet(flags=RI_KEY_E0 | RI_KEY_E1 | RI_KEY_BREAK)
        )
        self.assertIsNotNone(event)
        self.assertTrue(event.e0)
        self.assertTrue(event.e1)
        self.assertTrue(event.is_break)
        self.assertFalse(parse_raw_keyboard(make_packet(flags=0)).e0)
        self.assertFalse(parse_raw_keyboard(make_packet(flags=0)).e1)

    def test_overrun_is_explicit(self):
        event = parse_raw_keyboard(make_packet(scan_code=0xFF))
        self.assertIsNotNone(event)
        self.assertTrue(event.is_overrun)

    def test_non_keyboard_packets_are_ignored(self):
        self.assertIsNone(parse_raw_keyboard(make_packet(dw_type=0)))
        header_only = RAWINPUTHEADER()
        header_only.dwType = 0
        self.assertIsNone(parse_raw_keyboard(bytes(header_only)))

    def test_short_or_unknown_packets_fail_closed(self):
        with self.assertRaises(RawInputFormatError):
            parse_raw_keyboard(b"\x00" * 8)
        event = parse_raw_keyboard(make_packet() + b"\x00" * 16)
        self.assertIsNotNone(event)
        self.assertEqual(event.scan_code, 0x20)

    def test_packet_sizes_use_windows_fixed_width_types(self):
        # Target is Windows x64: RAWINPUTHEADER 24 bytes, RAWKEYBOARD 16 bytes.
        self.assertEqual(sizeof(RAWINPUTHEADER), 24)
        self.assertEqual(sizeof(RAWKEYBOARD), 16)
        self.assertEqual(sizeof(RAWINPUT_KEYBOARD), 40)


class DeviceRegistryTests(unittest.TestCase):
    def test_ids_are_anonymous_monotonic_and_not_reused(self):
        registry = DeviceRegistry()
        first = registry.for_handle(11)
        self.assertEqual(first, "dev-1")
        self.assertEqual(registry.for_handle(11), "dev-1")
        second = registry.for_handle(22)
        self.assertEqual(second, "dev-2")
        self.assertEqual(registry.remove(11), "dev-1")
        self.assertIsNone(registry.remove(11))
        self.assertEqual(registry.for_handle(11), "dev-3")
        self.assertEqual(registry.remove(None), None)
        self.assertEqual(registry.for_handle(None), "dev-4")


class SelectedOnlySourceTests(unittest.TestCase):
    class FakeSource(WindowsRawInputSource):
        def __init__(self, packets: list[bytes], **kwargs) -> None:
            super().__init__(**kwargs)
            self._packets = list(packets)

        def _read_raw_input(self, user32, lparam: int) -> bytes:
            return self._packets.pop(0)

    def test_unselected_and_e0_variants_do_not_reach_sequence_or_callback(self):
        events = []
        errors = []
        source = self.FakeSource(
            [
                make_packet(scan_code=0x20, flags=0),
                make_packet(scan_code=0x20, flags=RI_KEY_E0),
                make_packet(scan_code=0x1E, flags=0),
                make_packet(scan_code=0x20, flags=RI_KEY_BREAK),
            ],
            selected_keys=("D",),
            on_key=lambda event: events.append(event) or True,
            on_device_removed=lambda device_id: None,
            on_auto_pause=lambda reason: None,
            on_error=errors.append,
        )
        for captured_ns in (1000, 2000, 3000, 4000):
            source._handle_raw_input(None, 0, captured_ns)
        self.assertEqual(errors, [])
        self.assertEqual([event.key for event in events], ["D", "D"])
        self.assertEqual([event.seq for event in events], [1, 2])
        self.assertEqual([event.captured_ns for event in events], [1000, 4000])
        self.assertEqual([event.action for event in events],
                         [Action.MAKE, Action.BREAK])
        self.assertFalse(events[0].e0)
        self.assertFalse(events[0].e1)

    def test_overrun_reports_error_without_emitting_a_key(self):
        events = []
        errors = []
        source = self.FakeSource(
            [make_packet(scan_code=0xFF)],
            selected_keys=("D",),
            on_key=lambda event: events.append(event) or True,
            on_device_removed=lambda device_id: None,
            on_auto_pause=lambda reason: None,
            on_error=errors.append,
        )
        source._handle_raw_input(None, 0, 1000)
        self.assertEqual(events, [])
        self.assertEqual(errors, ["键盘 overrun，无法保证输入完整性"])

    def test_callback_rejection_reports_queue_failure_and_stops_source(self):
        source = self.FakeSource(
            [make_packet(scan_code=0x20)],
            selected_keys=("D",),
            on_key=lambda event: False,
            on_device_removed=lambda device_id: None,
            on_auto_pause=lambda reason: None,
            on_error=lambda message: None,
        )
        errors = []
        source._on_error = errors.append
        source._handle_raw_input(None, 0, 1000)
        self.assertEqual(errors, ["输入队列不可用"])


class SourceMessageDispatchTests(unittest.TestCase):
    class FakeSource(SelectedOnlySourceTests.FakeSource):
        pass

    def test_device_removal_drops_anonymous_id_without_reusing_it(self):
        events = []
        removed = []
        source = self.FakeSource(
            [
                make_packet(scan_code=0x20, device=0xAA),
                make_packet(scan_code=0x20, device=0xAA),
            ],
            selected_keys=("D",),
            on_key=lambda event: events.append(event) or True,
            on_device_removed=removed.append,
            on_auto_pause=lambda reason: None,
            on_error=lambda message: None,
        )
        source._handle_raw_input(None, 0, 1000)
        source._window_message(
            None, 0, WM_INPUT_DEVICE_CHANGE, GIDC_REMOVAL, 0xAA
        )
        source._handle_raw_input(None, 0, 2000)
        self.assertEqual(removed, ["dev-1"])
        self.assertEqual([event.device_id for event in events],
                         ["dev-1", "dev-2"])

    def test_lock_suspend_pause_dispatch_and_unlock_resume_do_nothing(self):
        pauses = []
        source = self.FakeSource(
            [],
            selected_keys=("D",),
            on_key=lambda event: True,
            on_device_removed=lambda device_id: None,
            on_auto_pause=pauses.append,
            on_error=lambda message: None,
        )
        source._window_message(None, 0, WM_WTSSESSION_CHANGE, WTS_SESSION_LOCK, 0)
        source._window_message(None, 0, WM_WTSSESSION_CHANGE, 0x0008, 0)
        self.assertEqual(pauses, ["lock"])
        self.assertEqual(
            source._window_message(None, 0, WM_POWERBROADCAST, PBT_APMSUSPEND, 0),
            1,
        )
        source._window_message(None, 0, WM_POWERBROADCAST, 0x0012, 0)
        self.assertEqual(pauses, ["lock", "sleep"])


class WmInputCleanupTests(unittest.TestCase):
    class FakeSource(SelectedOnlySourceTests.FakeSource):
        pass

    def _make_source(self, packets, *, log=None, key_failure=False):
        if log is None:
            log = []
        events = []
        errors = []

        def on_key(event):
            events.append(event)
            log.append("key")
            if key_failure:
                raise RuntimeError("callback failed")
            return True

        def on_error(message):
            errors.append(message)
            log.append("error")

        source = self.FakeSource(
            packets,
            selected_keys=("D",),
            on_key=on_key,
            on_device_removed=lambda device_id: None,
            on_auto_pause=lambda reason: None,
            on_error=on_error,
        )
        return source, events, errors, log

    def test_rim_input_normal_path_cleans_up_once_after_processing(self):
        source, events, errors, log = self._make_source(
            [make_packet(scan_code=0x20)]
        )
        user32 = FakeUser32(log)
        result = source._dispatch_window_message(
            user32, 0x1234, WM_INPUT, RIM_INPUT, 0
        )
        self.assertEqual(result, 0)
        self.assertEqual(len(events), 1)
        self.assertEqual(errors, [])
        self.assertEqual(user32.defproc_calls, [(WM_INPUT, RIM_INPUT)])
        self.assertEqual(log, ["key", "defproc"])

    def test_rim_input_filtered_path_still_cleans_up_once(self):
        # 0x1E (A) is not in the selected D whitelist.
        source, events, errors, log = self._make_source(
            [make_packet(scan_code=0x1E)]
        )
        user32 = FakeUser32(log)
        result = source._dispatch_window_message(
            user32, 0x1234, WM_INPUT, RIM_INPUT, 0
        )
        self.assertEqual(result, 0)
        self.assertEqual(events, [])
        self.assertEqual(errors, [])
        self.assertEqual(user32.defproc_calls, [(WM_INPUT, RIM_INPUT)])
        self.assertEqual(log, ["defproc"])

    def test_rim_input_exception_path_cleans_up_once(self):
        source, events, errors, log = self._make_source(
            [make_packet(scan_code=0x20)],
            key_failure=True,
        )
        user32 = FakeUser32(log)
        result = source._dispatch_window_message(
            user32, 0x1234, WM_INPUT, RIM_INPUT, 0
        )
        self.assertEqual(result, 0)
        self.assertEqual(len(events), 1)
        self.assertEqual(len(errors), 1)
        self.assertIn("callback failed", errors[0])
        self.assertEqual(user32.defproc_calls, [(WM_INPUT, RIM_INPUT)])
        self.assertEqual(log, ["key", "error", "defproc"])

    def test_rim_inputsink_does_not_use_rim_input_cleanup(self):
        source, events, errors, log = self._make_source(
            [make_packet(scan_code=0x20)]
        )
        user32 = FakeUser32(log)
        result = source._dispatch_window_message(
            user32, 0x1234, WM_INPUT, RIM_INPUTSINK, 0
        )
        self.assertEqual(result, 0)
        self.assertEqual(len(events), 1)
        self.assertEqual(errors, [])
        self.assertEqual(user32.defproc_calls, [])
        self.assertEqual(log, ["key"])

    def test_cleanup_failure_is_not_retried(self):
        source, events, errors, log = self._make_source(
            [make_packet(scan_code=0x20)]
        )
        user32 = FakeUser32(log, fail_cleanup=True)
        result = source._dispatch_window_message(
            user32, 0x1234, WM_INPUT, RIM_INPUT, 0
        )
        self.assertEqual(result, 0)
        self.assertEqual(len(events), 1)
        self.assertEqual(len(errors), 1)
        self.assertIn("cleanup failed", errors[0])
        self.assertEqual(user32.defproc_calls, [(WM_INPUT, RIM_INPUT)])
        self.assertEqual(log, ["key", "defproc", "error"])


class WindowsSourceOfflineTests(unittest.TestCase):
    # Real Windows Raw Input registration is manual validation (reports/P1.md).
    # Unit tests must never reach WindowsRawInputSource.start() on win32.
    @unittest.skipIf(
        sys.platform == "win32",
        "Windows real Raw Input validation is manual; this test only checks the non-Windows guard.",
    )
    def test_source_refuses_to_start_off_windows(self):
        source = WindowsRawInputSource(
            ("W", "A", "S", "D"),
            on_key=lambda event: True,
            on_device_removed=lambda device_id: None,
            on_auto_pause=lambda reason: None,
            on_error=lambda message: None,
            ready_timeout_s=0.01,
        )
        with self.assertRaises(CaptureError) as raised:
            source.start()
        self.assertIn("Windows", str(raised.exception))

    def test_import_does_not_load_user32_or_instantiate_winapi(self):
        code = (
            "import sys\n"
            "import keystroke_analyzer.platform.windows.raw_input\n"
            "import keystroke_analyzer.platform.windows.keymap\n"
            "assert 'ctypes' in sys.modules\n"
            "print(any('user32' in name.lower() or 'wtsapi32' in name.lower() "
            "for name in sys.modules))\n"
        )
        result = subprocess.run(
            [sys.executable, "-c", code],
            cwd=".",
            check=True,
            text=True,
            capture_output=True,
        )
        self.assertEqual(result.stdout.strip(), "False")


if __name__ == "__main__":
    unittest.main()
