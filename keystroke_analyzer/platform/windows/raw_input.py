"""Windows keyboard Raw Input (P1).

The module is import-safe on Linux: no WinDLL/user32/wtsapi32 object is loaded
until :class:`WindowsRawInputSource` starts on Windows.  Pure packet parsing
and device aliasing can be tested offline.
"""

from __future__ import annotations

import ctypes
import sys
import threading
import time
from collections.abc import Callable, Iterable
from ctypes import (
    POINTER,
    Structure,
    byref,
    c_int,
    c_int32,
    c_size_t,
    c_ssize_t,
    c_uint,
    c_uint16,
    c_uint32,
    c_void_p,
    c_wchar_p,
    sizeof,
)
from dataclasses import dataclass

from ...core import Action
from .keymap import KeySpec, normalize_selected_keys, selected_raw_lookup
from .records import CapturedKey

# Public Win32 constants used by the adapter.
RIM_TYPEKEYBOARD = 1
RID_INPUT = 0x10000003
RI_KEY_BREAK = 0x0001
RI_KEY_E0 = 0x0002
RI_KEY_E1 = 0x0004
KEYBOARD_OVERRUN_MAKE_CODE = 0xFF

WM_INPUT = 0x00FF
WM_INPUT_DEVICE_CHANGE = 0x00FE
WM_WTSSESSION_CHANGE = 0x02B1
WM_POWERBROADCAST = 0x0218
WM_CLOSE = 0x0010
WM_DESTROY = 0x0002

GIDC_REMOVAL = 0x0002
WTS_SESSION_LOCK = 0x0007
PBT_APMSUSPEND = 0x0004

RIDEV_REMOVE = 0x00000001
RIDEV_INPUTSINK = 0x00000100
RIDEV_DEVNOTIFY = 0x00002000
NOTIFY_FOR_THIS_SESSION = 0

# GET_RAWINPUT_CODE_WPARAM(wParam) returns the low byte.
RAWINPUT_CODE_MASK = 0xFF
RIM_INPUT = 0
RIM_INPUTSINK = 1


class CaptureError(RuntimeError):
    """The Windows capture source could not start or stop cleanly."""


class RawInputFormatError(ValueError):
    """A Raw Input packet did not have the expected keyboard layout."""


# Fixed-width Win32 types.  Avoid ctypes.c_long, whose size differs on Linux
# (8 bytes) from Windows (4 bytes), so offline packet tests use Windows layout.
DWORD = c_uint32
UINT = c_uint
USHORT = c_uint16
ULONG = c_uint32
HANDLE = c_void_p
HWND = c_void_p
HINSTANCE = c_void_p
LPCWSTR = c_wchar_p
LRESULT = c_ssize_t
WPARAM = c_size_t
LPARAM = c_ssize_t
LONG = c_int32


class RAWINPUTHEADER(Structure):
    _fields_ = [
        ("dwType", DWORD),
        ("dwSize", DWORD),
        ("hDevice", HANDLE),
        ("wParam", WPARAM),
    ]


class RAWKEYBOARD(Structure):
    _fields_ = [
        ("MakeCode", USHORT),
        ("Flags", USHORT),
        ("Reserved", USHORT),
        ("VKey", USHORT),
        ("Message", UINT),
        ("ExtraInformation", ULONG),
    ]


class RAWINPUT_KEYBOARD(Structure):
    """Header plus the keyboard arm of the RAWINPUT data union."""

    _fields_ = [
        ("header", RAWINPUTHEADER),
        ("keyboard", RAWKEYBOARD),
    ]


class RAWINPUTDEVICE(Structure):
    _fields_ = [
        ("usUsagePage", USHORT),
        ("usUsage", USHORT),
        ("dwFlags", DWORD),
        ("hwndTarget", HWND),
    ]


class POINT(Structure):
    _fields_ = [("x", LONG), ("y", LONG)]


class MSG(Structure):
    _fields_ = [
        ("hwnd", HWND),
        ("message", UINT),
        ("wParam", WPARAM),
        ("lParam", LPARAM),
        ("time", DWORD),
        ("pt", POINT),
        ("lPrivate", DWORD),
    ]


@dataclass(frozen=True, slots=True)
class RawKeyboardEvent:
    scan_code: int
    e0: bool
    e1: bool
    is_break: bool
    vkey: int
    message: int
    device_handle: int | None
    is_overrun: bool


def parse_raw_keyboard(raw_data: bytes) -> RawKeyboardEvent | None:
    """Decode an already-fetched RAWINPUT buffer.

    Returns ``None`` for a non-keyboard RAWINPUT type.  This does not call any
    Windows API, so it is covered by offline tests, but real GetRawInputData
    behavior remains Windows-unrun.
    """

    if not isinstance(raw_data, (bytes, bytearray, memoryview)):
        raise TypeError("raw_data must be bytes-like")
    header_minimum = sizeof(RAWINPUTHEADER)
    if len(raw_data) < header_minimum:
        raise RawInputFormatError(
            f"RAWINPUT buffer too short: {len(raw_data)} < {header_minimum}"
        )
    raw_bytes = bytes(raw_data)
    header_buffer = (ctypes.c_ubyte * len(raw_bytes)).from_buffer_copy(raw_bytes)
    header = ctypes.cast(header_buffer, POINTER(RAWINPUTHEADER)).contents
    if header.dwType != RIM_TYPEKEYBOARD:
        return None
    minimum = sizeof(RAWINPUTHEADER) + sizeof(RAWKEYBOARD)
    if len(raw_data) < minimum:
        raise RawInputFormatError(
            f"RAWINPUT keyboard buffer too short: {len(raw_data)} < {minimum}"
        )
    buffer = (ctypes.c_ubyte * len(raw_bytes)).from_buffer_copy(raw_bytes)
    packet = ctypes.cast(buffer, POINTER(RAWINPUT_KEYBOARD)).contents
    keyboard = packet.keyboard
    flags = int(keyboard.Flags)
    handle = packet.header.hDevice
    return RawKeyboardEvent(
        scan_code=int(keyboard.MakeCode),
        e0=bool(flags & RI_KEY_E0),
        e1=bool(flags & RI_KEY_E1),
        is_break=bool(flags & RI_KEY_BREAK),
        vkey=int(keyboard.VKey),
        message=int(keyboard.Message),
        device_handle=int(handle) if handle is not None else None,
        is_overrun=int(keyboard.MakeCode) == KEYBOARD_OVERRUN_MAKE_CODE,
    )


class DeviceRegistry:
    """Session-local anonymous device IDs; never stores device paths."""

    def __init__(self) -> None:
        self._ids: dict[int | None, str] = {}
        self._next_id = 1

    def for_handle(self, handle: int | None) -> str:
        existing = self._ids.get(handle)
        if existing is not None:
            return existing
        device_id = f"dev-{self._next_id}"
        self._next_id += 1
        self._ids[handle] = device_id
        return device_id

    def remove(self, handle: int | None) -> str | None:
        return self._ids.pop(handle, None)


class WindowsRawInputSource:
    """Hidden-window Raw Input message thread.

    The thread receives *all* keyboard Raw Input messages but calls ``on_key``
    only for keys in the selected whitelist that have an exact supported
    scan-code/E0/E1 identity.  Non-selected keys are not converted to text,
    assigned a device ID, numbered, logged, or queued.
    """

    def __init__(
        self,
        selected_keys: Iterable[str],
        *,
        on_key: Callable[[CapturedKey], bool],
        on_device_removed: Callable[[str], None],
        on_auto_pause: Callable[[str], None],
        on_error: Callable[[str], None],
        clock: Callable[[], int] = time.perf_counter_ns,
        ready_timeout_s: float = 5.0,
    ) -> None:
        self._selected_keys = normalize_selected_keys(selected_keys)
        self._selected_raw: dict[tuple[int, bool, bool], KeySpec] = (
            selected_raw_lookup(self._selected_keys)
        )
        self._on_key = on_key
        self._on_device_removed = on_device_removed
        self._on_auto_pause = on_auto_pause
        self._on_error = on_error
        self._clock = clock
        self._ready_timeout_s = ready_timeout_s

        self._devices = DeviceRegistry()
        self._next_seq = 1
        self._lock = threading.RLock()
        self._started = False
        self._stopping = False
        self._failed = False
        self._thread: threading.Thread | None = None
        self._ready_event = threading.Event()
        self._startup_error: str | None = None
        self._hwnd: int | None = None
        self._user32: object | None = None
        self._wtsapi32: object | None = None
        self._wndproc_ref = None

    # ------------------------------------------------------------------
    # Public lifecycle
    # ------------------------------------------------------------------
    def start(self) -> None:
        if sys.platform != "win32":
            raise CaptureError("Windows Raw Input source can only start on Windows")
        with self._lock:
            if self._started:
                raise CaptureError("Raw Input source already started")
            self._started = True
            self._stopping = False
            self._failed = False
            self._startup_error = None
            self._ready_event.clear()
            self._thread = threading.Thread(
                target=self._thread_main,
                name="keystroke-analyzer-raw-input",
                daemon=True,
            )
            thread = self._thread
            thread.start()

        if not self._ready_event.wait(self._ready_timeout_s):
            self.stop()
            raise CaptureError("Raw Input 启动超时")
        with self._lock:
            startup_error = self._startup_error
        if startup_error is not None:
            self.stop()
            raise CaptureError(startup_error)
        if not thread.is_alive():
            raise CaptureError("Raw Input 消息线程未保持运行")

    def stop(self) -> None:
        with self._lock:
            if not self._started:
                return
            if self._stopping:
                thread = self._thread
                hwnd = self._hwnd
            else:
                self._stopping = True
                thread = self._thread
                hwnd = self._hwnd
        if thread is None:
            return
        if thread.is_alive() and hwnd and self._user32 is not None:
            try:
                self._user32.PostMessageW(c_void_p(hwnd), WM_CLOSE, 0, 0)
            except Exception:
                pass
        if thread.is_alive() and thread is not threading.current_thread():
            thread.join(timeout=5.0)
            if thread.is_alive():
                raise CaptureError("Raw Input 消息线程未能在超时前退出")
        with self._lock:
            self._started = False

    # ------------------------------------------------------------------
    # Thread setup and message loop
    # ------------------------------------------------------------------
    def _thread_main(self) -> None:
        startup_error: str | None = None
        user32 = None
        wtsapi32 = None
        kernel32 = None
        class_name = f"KeystrokeAnalyzerRawInput-{id(self):x}"
        hinstance = None
        hwnd = None
        raw_registered = False
        wts_registered = False
        wndproc_cb = None
        ready = False
        try:
            user32 = ctypes.WinDLL("user32", use_last_error=True)
            wtsapi32 = ctypes.WinDLL("wtsapi32", use_last_error=True)
            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            self._user32 = user32
            self._wtsapi32 = wtsapi32

            self._configure_prototypes(user32, wtsapi32, kernel32)
            hinstance = kernel32.GetModuleHandleW(None)
            if not hinstance:
                raise CaptureError(
                    f"GetModuleHandleW failed: error {ctypes.get_last_error()}"
                )

            wndproc_type = ctypes.WINFUNCTYPE(
                LRESULT,
                HWND,
                UINT,
                WPARAM,
                LPARAM,
            )

            # WNDCLASSEXW is defined inside the Windows-only path because its
            # callback field requires WINFUNCTYPE, unavailable on Linux.
            class WNDCLASSEXW(Structure):
                _fields_ = [
                    ("cbSize", UINT),
                    ("style", UINT),
                    ("lpfnWndProc", wndproc_type),
                    ("cbClsExtra", c_int),
                    ("cbWndExtra", c_int),
                    ("hInstance", HINSTANCE),
                    ("hIcon", HANDLE),
                    ("hCursor", HANDLE),
                    ("hbrBackground", HANDLE),
                    ("lpszMenuName", LPCWSTR),
                    ("lpszClassName", LPCWSTR),
                    ("hIconSm", HANDLE),
                ]

            user32.RegisterClassExW.argtypes = [POINTER(WNDCLASSEXW)]

            def window_proc(hwnd_value, message, wparam, lparam):
                try:
                    return self._dispatch_window_message(
                        user32,
                        hwnd_value,
                        int(message),
                        int(wparam),
                        int(lparam),
                    )
                except Exception as exc:
                    self._fail(
                        "Windows 消息处理异常："
                        f"{type(exc).__name__}: {exc}"
                    )
                    # _dispatch_window_message owns the normal and exceptional
                    # DefWindowProc fallback.  Returning here avoids a second
                    # WM_INPUT cleanup call when a fallback/cleanup itself fails.
                    return 0

            wndproc_cb = wndproc_type(window_proc)
            with self._lock:
                self._wndproc_ref = wndproc_cb
            window_class = WNDCLASSEXW()
            window_class.cbSize = sizeof(WNDCLASSEXW)
            window_class.style = 0
            window_class.lpfnWndProc = wndproc_cb
            window_class.cbClsExtra = 0
            window_class.cbWndExtra = 0
            window_class.hInstance = hinstance
            window_class.hIcon = None
            window_class.hCursor = None
            window_class.hbrBackground = None
            window_class.lpszMenuName = None
            window_class.lpszClassName = class_name
            window_class.hIconSm = None
            if not user32.RegisterClassExW(byref(window_class)):
                raise CaptureError(
                    "RegisterClassExW failed: "
                    f"error {ctypes.get_last_error()}"
                )

            hwnd = user32.CreateWindowExW(
                0,
                class_name,
                "Keystroke Analyzer Raw Input",
                0,
                0,
                0,
                0,
                0,
                None,
                None,
                hinstance,
                None,
            )
            if not hwnd:
                raise CaptureError(
                    f"CreateWindowExW failed: error {ctypes.get_last_error()}"
                )
            hwnd = int(hwnd)
            with self._lock:
                self._hwnd = hwnd

            if not wtsapi32.WTSRegisterSessionNotification(
                c_void_p(hwnd), NOTIFY_FOR_THIS_SESSION
            ):
                raise CaptureError(
                    "WTSRegisterSessionNotification failed: "
                    f"error {ctypes.get_last_error()}"
                )
            wts_registered = True

            raw_device = RAWINPUTDEVICE(
                0x01,
                0x06,
                RIDEV_INPUTSINK | RIDEV_DEVNOTIFY,
                c_void_p(hwnd),
            )
            if not user32.RegisterRawInputDevices(
                byref(raw_device), 1, sizeof(RAWINPUTDEVICE)
            ):
                raise CaptureError(
                    "RegisterRawInputDevices keyboard failed: "
                    f"error {ctypes.get_last_error()}"
                )
            raw_registered = True

            ready = True
            self._ready_event.set()
            self._message_loop(user32)
        except Exception as exc:
            if not ready:
                startup_error = f"{type(exc).__name__}: {exc}"
            elif not self._stopping:
                self._fail(f"Raw Input 线程异常：{type(exc).__name__}: {exc}")
        finally:
            if not ready:
                with self._lock:
                    self._startup_error = startup_error or "Raw Input 启动失败"
                self._ready_event.set()
            try:
                if raw_registered and user32 is not None:
                    remove_device = RAWINPUTDEVICE(
                        0x01, 0x06, RIDEV_REMOVE, None
                    )
                    user32.RegisterRawInputDevices(
                        byref(remove_device), 1, sizeof(RAWINPUTDEVICE)
                    )
            except Exception:
                pass
            try:
                if wts_registered and wtsapi32 is not None:
                    wtsapi32.WTSUnRegisterSessionNotification(c_void_p(hwnd))
            except Exception:
                pass
            try:
                if hwnd and user32 is not None:
                    user32.DestroyWindow(c_void_p(hwnd))
            except Exception:
                pass
            try:
                if user32 is not None:
                    user32.UnregisterClassW(class_name, hinstance)
            except Exception:
                pass
            with self._lock:
                self._hwnd = None
                self._user32 = None
                self._wtsapi32 = None
                self._wndproc_ref = None
            if ready and not self._stopping and not self._failed:
                self._fail("Raw Input 消息线程已退出")

    def _configure_prototypes(self, user32, wtsapi32, kernel32) -> None:
        user32.RegisterClassExW.argtypes = [c_void_p]
        user32.RegisterClassExW.restype = USHORT
        # RegisterClassExW's real pointer type is installed closer to its call
        # site, where the Windows-only WNDCLASSEXW type exists.
        user32.UnregisterClassW.argtypes = [LPCWSTR, HINSTANCE]
        user32.UnregisterClassW.restype = c_int
        user32.CreateWindowExW.argtypes = [
            DWORD,
            LPCWSTR,
            LPCWSTR,
            DWORD,
            c_int,
            c_int,
            c_int,
            c_int,
            HWND,
            c_void_p,
            HINSTANCE,
            c_void_p,
        ]
        user32.CreateWindowExW.restype = HWND
        user32.DefWindowProcW.argtypes = [HWND, UINT, WPARAM, LPARAM]
        user32.DefWindowProcW.restype = LRESULT
        user32.DestroyWindow.argtypes = [HWND]
        user32.DestroyWindow.restype = c_int
        user32.GetMessageW.argtypes = [POINTER(MSG), HWND, UINT, UINT]
        user32.GetMessageW.restype = c_int
        user32.DispatchMessageW.argtypes = [POINTER(MSG)]
        user32.DispatchMessageW.restype = LRESULT
        user32.PostQuitMessage.argtypes = [c_int]
        user32.PostQuitMessage.restype = None
        user32.PostMessageW.argtypes = [HWND, UINT, WPARAM, LPARAM]
        user32.PostMessageW.restype = c_int
        user32.RegisterRawInputDevices.argtypes = [
            POINTER(RAWINPUTDEVICE),
            UINT,
            UINT,
        ]
        user32.RegisterRawInputDevices.restype = c_int
        user32.GetRawInputData.argtypes = [
            c_void_p,
            UINT,
            c_void_p,
            POINTER(UINT),
            UINT,
        ]
        user32.GetRawInputData.restype = UINT
        wtsapi32.WTSRegisterSessionNotification.argtypes = [HWND, DWORD]
        wtsapi32.WTSRegisterSessionNotification.restype = c_int
        wtsapi32.WTSUnRegisterSessionNotification.argtypes = [HWND]
        wtsapi32.WTSUnRegisterSessionNotification.restype = c_int
        kernel32.GetModuleHandleW.argtypes = [LPCWSTR]
        kernel32.GetModuleHandleW.restype = HINSTANCE

    def _message_loop(self, user32) -> None:
        message = MSG()
        while True:
            result = user32.GetMessageW(byref(message), None, 0, 0)
            if result == -1:
                raise CaptureError(
                    f"GetMessageW failed: error {ctypes.get_last_error()}"
                )
            if result == 0:
                return
            # No TranslateMessage: this window is an input sink and must not
            # turn raw messages into text or WM_CHAR.
            user32.DispatchMessageW(byref(message))

    def _dispatch_window_message(
        self,
        user32,
        hwnd: int,
        message: int,
        wparam: int,
        lparam: int,
    ) -> int:
        """Call WindowProc logic with the correct single fallback path.

        WM_INPUT has its own cleanup contract: only RIM_INPUT requires a
        DefWindowProc call after processing, and it must happen exactly once
        even on exception.  Other messages fall back to DefWindowProc on an
        unexpected exception here.
        """

        try:
            return self._window_message(user32, hwnd, message, wparam, lparam)
        except Exception as exc:
            self._fail(
                "Windows 消息处理异常："
                f"{type(exc).__name__}: {exc}"
            )
            if message == WM_INPUT:
                # _handle_wm_input's finally already attempted cleanup.  Never
                # retry DefWindowProc after a cleanup failure (double-cleanup).
                return 0
            return user32.DefWindowProcW(
                c_void_p(hwnd), message, wparam, lparam
            )

    def _window_message(
        self,
        user32,
        hwnd: int,
        message: int,
        wparam: int,
        lparam: int,
    ) -> int:
        if message == WM_INPUT:
            return self._handle_wm_input(user32, hwnd, wparam, lparam)
        if message == WM_INPUT_DEVICE_CHANGE:
            if wparam == GIDC_REMOVAL:
                device_id = self._devices.remove(lparam)
                if device_id is not None:
                    self._on_device_removed(device_id)
            return 0
        if message == WM_WTSSESSION_CHANGE:
            if wparam == WTS_SESSION_LOCK:
                self._on_auto_pause("lock")
            # Unlock deliberately does not resume recording.
            return 0
        if message == WM_POWERBROADCAST:
            if wparam == PBT_APMSUSPEND:
                self._on_auto_pause("sleep")
            # Resume notifications deliberately do not resume recording.
            return 1
        if message == WM_CLOSE:
            user32.DestroyWindow(c_void_p(hwnd))
            return 0
        if message == WM_DESTROY:
            user32.PostQuitMessage(0)
            return 0
        return user32.DefWindowProcW(
            c_void_p(hwnd), message, wparam, lparam
        )

    def _handle_wm_input(
        self,
        user32,
        hwnd: int,
        wparam: int,
        lparam: int,
    ) -> int:
        """Process WM_INPUT and perform RIM_INPUT cleanup exactly once.

        Microsoft requires DefWindowProcW for RIM_INPUT (foreground) after the
        application processes WM_INPUT so the system can perform cleanup.
        RIM_INPUTSINK (background) does not have that requirement.  The
        finally block runs for selected keys, filtered packets and processing
        errors; a cleanup failure is reported by _dispatch_window_message and
        is never retried.
        """

        cleanup_required = (wparam & RAWINPUT_CODE_MASK) == RIM_INPUT
        try:
            captured_ns = int(self._clock())
            self._handle_raw_input(user32, lparam, captured_ns)
        except Exception as exc:
            self._fail(
                "Windows 消息处理异常："
                f"{type(exc).__name__}: {exc}"
            )
        finally:
            if cleanup_required:
                user32.DefWindowProcW(
                    c_void_p(hwnd), WM_INPUT, wparam, lparam
                )
        return 0

    def _handle_raw_input(self, user32, lparam: int, captured_ns: int) -> None:
        try:
            raw_data = self._read_raw_input(user32, lparam)
            raw_event = parse_raw_keyboard(raw_data)
        except CaptureError:
            raise
        except Exception as exc:
            self._fail(f"Raw Input 数据异常：{type(exc).__name__}: {exc}")
            return
        if raw_event is None:
            return
        if raw_event.is_overrun:
            self._fail("键盘 overrun，无法保证输入完整性")
            return
        # MakeCode 0 is used by some multimedia buttons; VKey >= 0xFF is not a
        # supported legacy key.  Neither is mapped to a whitelist key.
        if raw_event.scan_code == 0 or raw_event.vkey >= 0xFF:
            return
        spec = self._selected_raw.get(
            (raw_event.scan_code, raw_event.e0, raw_event.e1)
        )
        if spec is None:
            return

        seq = self._next_seq
        self._next_seq += 1
        event = CapturedKey(
            seq=seq,
            captured_ns=captured_ns,
            device_id=self._devices.for_handle(raw_event.device_handle),
            key=spec.key,
            action=Action.BREAK if raw_event.is_break else Action.MAKE,
            scan_code=spec.scan_code,
            e0=spec.e0,
            e1=spec.e1,
        )
        if not self._on_key(event):
            if not self._stopping:
                self._fail("输入队列不可用")

    @staticmethod
    def _read_raw_input(user32, lparam: int) -> bytes:
        hraw = c_void_p(lparam)
        size = UINT(0)
        header_size = sizeof(RAWINPUTHEADER)
        result = user32.GetRawInputData(
            hraw, RID_INPUT, None, byref(size), header_size
        )
        if result == 0xFFFFFFFF:
            raise CaptureError(
                "GetRawInputData(size) failed: "
                f"error {ctypes.get_last_error()}"
            )
        if size.value == 0:
            raise CaptureError("GetRawInputData returned an empty buffer")
        buffer = ctypes.create_string_buffer(size.value)
        copied = user32.GetRawInputData(
            hraw,
            RID_INPUT,
            ctypes.cast(buffer, c_void_p),
            byref(size),
            header_size,
        )
        if copied == 0xFFFFFFFF:
            raise CaptureError(
                "GetRawInputData(data) failed: "
                f"error {ctypes.get_last_error()}"
            )
        if copied == 0 or copied > size.value:
            raise CaptureError(
                f"GetRawInputData returned an invalid size: {copied}"
            )
        return bytes(buffer.raw[:copied])

    def _fail(self, message: str) -> None:
        with self._lock:
            if self._stopping or self._failed:
                return
            self._failed = True
            hwnd = self._hwnd
        try:
            self._on_error(message)
        except Exception:
            pass
        finally:
            if hwnd and self._user32 is not None:
                try:
                    self._user32.PostMessageW(c_void_p(hwnd), WM_CLOSE, 0, 0)
                except Exception:
                    pass

