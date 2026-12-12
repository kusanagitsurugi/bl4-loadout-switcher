"""Lightweight click-through Win32 HUD overlay for the active loadout badge.

Displays a small translucent badge (e.g. ``F1 — Основной``) in the bottom-left
corner of the game window without touching Unreal Engine HUD internals.
Runs in a dedicated daemon thread with its own Win32 message loop and hides
automatically whenever the game window is not focused or minimized.
"""

from __future__ import annotations

import builtins
import ctypes
from ctypes import wintypes
import os
import sys
import threading
import time
from typing import Any

_IS_WINDOWS = sys.platform == "win32"

# Win32 constants
_WS_POPUP = 0x80000000
_WS_EX_TOPMOST = 0x00000008
_WS_EX_TRANSPARENT = 0x00000020
_WS_EX_TOOLWINDOW = 0x00000080
_WS_EX_LAYERED = 0x00080000
_WS_EX_NOACTIVATE = 0x08000000

_SW_HIDE = 0
_SW_SHOWNOACTIVATE = 4

_HWND_TOPMOST = wintypes.HWND(-1)
_SWP_NOACTIVATE = 0x0010
_SWP_NOMOVE = 0x0002
_SWP_NOSIZE = 0x0001
_SWP_NOOWNERZORDER = 0x0200

_LWA_ALPHA = 0x00000002
_TRANSPARENT_BK = 1

_WM_DESTROY = 0x0002
_WM_PAINT = 0x000F
_WM_CLOSE = 0x0010
_WM_ERASEBKGND = 0x0014
_WM_TIMER = 0x0113
_WM_APP_REFRESH = 0x8001

_DT_TOP = 0x00000000
_DT_LEFT = 0x00000000
_DT_VCENTER = 0x00000004
_DT_SINGLELINE = 0x00000020
_DT_NOPREFIX = 0x00000800
_DT_CALCRECT = 0x00000400

_CLEARTYPE_QUALITY = 5
_FW_SEMIBOLD = 600
_DEFAULT_CHARSET = 1

_POLL_TIMER_ID = 1
_POLL_INTERVAL_MS = 250
_DEFAULT_POS_X = 0
_DEFAULT_POS_Y = 0
_PAD_X = 7
_PAD_Y = 3
_MIN_WIDTH = 64
_MAX_WIDTH = 760


if _IS_WINDOWS:
    _user32 = ctypes.WinDLL("user32", use_last_error=True)
    _gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

    _WNDPROC = ctypes.WINFUNCTYPE(
        ctypes.c_ssize_t,
        wintypes.HWND,
        wintypes.UINT,
        wintypes.WPARAM,
        wintypes.LPARAM,
    )

    class _WNDCLASSEXW(ctypes.Structure):
        _fields_ = [
            ("cbSize", wintypes.UINT),
            ("style", wintypes.UINT),
            ("lpfnWndProc", _WNDPROC),
            ("cbClsExtra", ctypes.c_int),
            ("cbWndExtra", ctypes.c_int),
            ("hInstance", wintypes.HINSTANCE),
            ("hIcon", wintypes.HICON),
            ("hCursor", wintypes.HICON),
            ("hbrBackground", wintypes.HBRUSH),
            ("lpszMenuName", wintypes.LPCWSTR),
            ("lpszClassName", wintypes.LPCWSTR),
            ("hIconSm", wintypes.HICON),
        ]

    class _PAINTSTRUCT(ctypes.Structure):
        _fields_ = [
            ("hdc", wintypes.HDC),
            ("fErase", wintypes.BOOL),
            ("rcPaint", wintypes.RECT),
            ("fRestore", wintypes.BOOL),
            ("fIncUpdate", wintypes.BOOL),
            ("rgbReserved", ctypes.c_byte * 32),
        ]

    _user32.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    _user32.DefWindowProcW.restype = ctypes.c_ssize_t
    _user32.RegisterClassExW.argtypes = [ctypes.POINTER(_WNDCLASSEXW)]
    _user32.RegisterClassExW.restype = wintypes.ATOM
    _user32.UnregisterClassW.argtypes = [wintypes.LPCWSTR, wintypes.HINSTANCE]
    _user32.CreateWindowExW.argtypes = [
        wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
        ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
        wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE, wintypes.LPVOID,
    ]
    _user32.CreateWindowExW.restype = wintypes.HWND
    _user32.DestroyWindow.argtypes = [wintypes.HWND]
    _user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
    _user32.SetWindowPos.argtypes = [
        wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.UINT
    ]
    _user32.SetLayeredWindowAttributes.argtypes = [wintypes.HWND, wintypes.COLORREF, ctypes.c_ubyte, wintypes.DWORD]
    _user32.SetWindowRgn.argtypes = [wintypes.HWND, wintypes.HRGN, wintypes.BOOL]
    _user32.BeginPaint.argtypes = [wintypes.HWND, ctypes.POINTER(_PAINTSTRUCT)]
    _user32.BeginPaint.restype = wintypes.HDC
    _user32.EndPaint.argtypes = [wintypes.HWND, ctypes.POINTER(_PAINTSTRUCT)]
    _user32.FillRect.argtypes = [wintypes.HDC, ctypes.POINTER(wintypes.RECT), wintypes.HBRUSH]
    _user32.FrameRect.argtypes = [wintypes.HDC, ctypes.POINTER(wintypes.RECT), wintypes.HBRUSH]
    _user32.DrawTextW.argtypes = [wintypes.HDC, wintypes.LPCWSTR, ctypes.c_int, ctypes.POINTER(wintypes.RECT), wintypes.UINT]
    _user32.InvalidateRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT), wintypes.BOOL]
    _user32.GetForegroundWindow.restype = wintypes.HWND
    _user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    _user32.IsIconic.argtypes = [wintypes.HWND]
    _user32.GetClientRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    _user32.ClientToScreen.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.POINT)]
    _user32.GetDC.argtypes = [wintypes.HWND]
    _user32.GetDC.restype = wintypes.HDC
    _user32.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
    _user32.SetTimer.argtypes = [wintypes.HWND, ctypes.c_size_t, wintypes.UINT, ctypes.c_void_p]
    _user32.KillTimer.argtypes = [wintypes.HWND, ctypes.c_size_t]
    _user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    _user32.GetMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT]
    _user32.TranslateMessage.argtypes = [ctypes.POINTER(wintypes.MSG)]
    _user32.DispatchMessageW.argtypes = [ctypes.POINTER(wintypes.MSG)]
    _user32.PostQuitMessage.argtypes = [ctypes.c_int]

    _gdi32.CreateSolidBrush.argtypes = [wintypes.COLORREF]
    _gdi32.CreateSolidBrush.restype = wintypes.HBRUSH
    _gdi32.CreateRoundRectRgn.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int]
    _gdi32.CreateRoundRectRgn.restype = wintypes.HRGN
    _gdi32.CreateFontW.restype = wintypes.HFONT
    _gdi32.SelectObject.argtypes = [wintypes.HDC, wintypes.HGDIOBJ]
    _gdi32.SelectObject.restype = wintypes.HGDIOBJ
    _gdi32.DeleteObject.argtypes = [wintypes.HGDIOBJ]
    _gdi32.SetBkMode.argtypes = [wintypes.HDC, ctypes.c_int]
    _gdi32.SetTextColor.argtypes = [wintypes.HDC, wintypes.COLORREF]
    _kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
    _kernel32.GetModuleHandleW.restype = wintypes.HINSTANCE


class _OverlayController:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._enabled = True
        self._text = ""
        self._flash_text = ""
        self._flash_until = 0.0
        self._pos_x = _DEFAULT_POS_X
        self._pos_y = _DEFAULT_POS_Y
        self._thread: threading.Thread | None = None
        self._hwnd: Any = None
        self._stop_requested = False
        self._own_pid = os.getpid()

    def set_state(
        self,
        *,
        enabled: bool | None = None,
        text: str | None = None,
        pos_x: int | None = None,
        pos_y: int | None = None,
    ) -> None:
        with self._lock:
            if enabled is not None:
                self._enabled = bool(enabled)
            if text is not None:
                self._text = str(text).strip()
            if pos_x is not None:
                self._pos_x = max(0, int(pos_x))
            if pos_y is not None:
                self._pos_y = max(0, int(pos_y))
            is_enabled = self._enabled
            has_flash = bool(self._flash_text) and time.monotonic() < self._flash_until
            should_run = (is_enabled and bool(self._text)) or has_flash
            hwnd = self._hwnd
            running = self._thread is not None and self._thread.is_alive()

        if not _IS_WINDOWS:
            return

        if not should_run:
            if not is_enabled:
                self.stop()
            elif hwnd is not None:
                _user32.PostMessageW(hwnd, _WM_APP_REFRESH, 0, 0)
            return

        if not running:
            self._start_thread()
        elif hwnd is not None:
            _user32.PostMessageW(hwnd, _WM_APP_REFRESH, 0, 0)

    def flash(self, text: str, duration: float = 5.0) -> None:
        clean = str(text or "").strip()
        if not clean:
            return
        with self._lock:
            self._flash_text = clean
            self._flash_until = time.monotonic() + max(0.5, float(duration))
            hwnd = self._hwnd
            running = self._thread is not None and self._thread.is_alive()

        if not _IS_WINDOWS:
            return
        if not running:
            self._start_thread()
        elif hwnd is not None:
            _user32.PostMessageW(hwnd, _WM_APP_REFRESH, 0, 0)

    def stop(self) -> None:
        with self._lock:
            self._stop_requested = True
            hwnd = self._hwnd
            thread = self._thread
            self._hwnd = None
            self._thread = None

        if _IS_WINDOWS and hwnd is not None:
            _user32.PostMessageW(hwnd, _WM_CLOSE, 0, 0)
        if thread is not None and thread.is_alive() and thread is not threading.current_thread():
            thread.join(timeout=1.5)

    def _start_thread(self) -> None:
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return
            self._stop_requested = False
            self._thread = threading.Thread(
                target=self._run_loop,
                name="loadout_switcher_overlay",
                daemon=True,
            )
            self._thread.start()

    def _snapshot(self) -> tuple[bool, str, bool, int, int]:
        now = time.monotonic()
        with self._lock:
            if self._flash_text and now < self._flash_until:
                return True, self._flash_text, self._stop_requested, self._pos_x, self._pos_y
            self._flash_text = ""
            self._flash_until = 0.0
            return self._enabled, self._text, self._stop_requested, self._pos_x, self._pos_y

    def _run_loop(self) -> None:
        hinst = _kernel32.GetModuleHandleW(None)
        class_name = f"BL4LoadoutOverlay_{os.getpid()}_{threading.get_ident()}"

        bg_brush = _gdi32.CreateSolidBrush(0x001E1814)      # Dark slate (BGR)
        border_brush = _gdi32.CreateSolidBrush(0x006A5A46)  # Muted steel border (BGR)
        accent_brush = _gdi32.CreateSolidBrush(0x0045B8F5)  # Warm gold/amber accent bar (BGR)
        font = _gdi32.CreateFontW(
            -12, 0, 0, 0, _FW_SEMIBOLD, 0, 0, 0,
            _DEFAULT_CHARSET, 0, 0, _CLEARTYPE_QUALITY, 0, "Segoe UI",
        )

        last_geom = (0, 0, 0, 0)
        last_visible = False
        last_text = ""

        def _measure_size(hwnd: Any, text: str) -> tuple[int, int]:
            hdc = _user32.GetDC(hwnd)
            if not hdc:
                return _MIN_WIDTH, 22
            try:
                old_font = _gdi32.SelectObject(hdc, font)
                rc = wintypes.RECT(0, 0, _MAX_WIDTH - (_PAD_X * 2 + 8), 22)
                calc_flags = _DT_CALCRECT | _DT_LEFT | _DT_NOPREFIX
                if "\n" not in text:
                    calc_flags |= _DT_SINGLELINE
                _user32.DrawTextW(hdc, text, len(text), ctypes.byref(rc), calc_flags)
                _gdi32.SelectObject(hdc, old_font)
                w = max(_MIN_WIDTH, min(_MAX_WIDTH, rc.right + _PAD_X * 2 + 8))
                h = max(20, rc.bottom + _PAD_Y * 2)
                return w, h
            finally:
                _user32.ReleaseDC(hwnd, hdc)

        def _sync_window(hwnd: Any) -> None:
            nonlocal last_geom, last_visible, last_text
            enabled, text, stop_req, pos_x, pos_y = self._snapshot()
            if stop_req:
                _user32.PostMessageW(hwnd, _WM_CLOSE, 0, 0)
                return

            if not enabled or not text:
                if last_visible:
                    _user32.ShowWindow(hwnd, _SW_HIDE)
                    last_visible = False
                return

            fg = _user32.GetForegroundWindow()
            pid = wintypes.DWORD(0)
            if fg:
                _user32.GetWindowThreadProcessId(fg, ctypes.byref(pid))

            if not fg or pid.value != self._own_pid or _user32.IsIconic(fg):
                if last_visible:
                    _user32.ShowWindow(hwnd, _SW_HIDE)
                    last_visible = False
                return

            client_rc = wintypes.RECT()
            if not _user32.GetClientRect(fg, ctypes.byref(client_rc)):
                return
            origin = wintypes.POINT(0, 0)
            if not _user32.ClientToScreen(fg, ctypes.byref(origin)):
                return

            w, h = _measure_size(hwnd, text)
            max_x = max(0, client_rc.right - w)
            max_y = max(0, client_rc.bottom - h)
            x = origin.x + max(0, min(pos_x, max_x))
            y = origin.y + max(0, min(pos_y, max_y))

            geom = (x, y, w, h)
            if geom != last_geom:
                _user32.SetWindowPos(
                    hwnd,
                    _HWND_TOPMOST,
                    x,
                    y,
                    w,
                    h,
                    _SWP_NOACTIVATE | _SWP_NOOWNERZORDER,
                )
                rgn = _gdi32.CreateRoundRectRgn(0, 0, w + 1, h + 1, 4, 4)
                if rgn:
                    _user32.SetWindowRgn(hwnd, rgn, True)
                last_geom = geom

            if not last_visible:
                _user32.ShowWindow(hwnd, _SW_SHOWNOACTIVATE)
                last_visible = True

            if text != last_text:
                last_text = text
                _user32.InvalidateRect(hwnd, None, True)

        def _wnd_proc(hwnd: Any, msg: int, wparam: int, lparam: int) -> int:
            if msg == _WM_ERASEBKGND:
                return 1
            if msg == _WM_PAINT:
                ps = _PAINTSTRUCT()
                hdc = _user32.BeginPaint(hwnd, ctypes.byref(ps))
                if hdc:
                    try:
                        rc = wintypes.RECT()
                        _user32.GetClientRect(hwnd, ctypes.byref(rc))
                        _user32.FillRect(hdc, ctypes.byref(rc), bg_brush)
                        _user32.FrameRect(hdc, ctypes.byref(rc), border_brush)
                        bar = wintypes.RECT(1, 1, 4, max(2, rc.bottom - 1))
                        _user32.FillRect(hdc, ctypes.byref(bar), accent_brush)

                        _, text, _, _, _ = self._snapshot()
                        multiline = "\n" in text
                        text_rc = wintypes.RECT(
                            _PAD_X + 2,
                            _PAD_Y if multiline else _PAD_Y - 1,
                            max(_PAD_X + 8, rc.right - _PAD_X),
                            max(_PAD_Y + 8, rc.bottom - _PAD_Y + (0 if multiline else 1)),
                        )
                        draw_flags = _DT_LEFT | _DT_NOPREFIX | (_DT_TOP if multiline else (_DT_VCENTER | _DT_SINGLELINE))
                        old_font = _gdi32.SelectObject(hdc, font)
                        _gdi32.SetBkMode(hdc, _TRANSPARENT_BK)
                        _gdi32.SetTextColor(hdc, 0x00F4F4F4)
                        _user32.DrawTextW(
                            hdc,
                            text,
                            len(text),
                            ctypes.byref(text_rc),
                            draw_flags,
                        )
                        _gdi32.SelectObject(hdc, old_font)
                    finally:
                        _user32.EndPaint(hwnd, ctypes.byref(ps))
                return 0
            if msg == _WM_TIMER or msg == _WM_APP_REFRESH:
                _sync_window(hwnd)
                return 0
            if msg == _WM_CLOSE:
                _user32.DestroyWindow(hwnd)
                return 0
            if msg == _WM_DESTROY:
                _user32.KillTimer(hwnd, _POLL_TIMER_ID)
                _user32.PostQuitMessage(0)
                return 0
            return _user32.DefWindowProcW(hwnd, msg, wparam, lparam)

        wnd_proc_ref = _WNDPROC(_wnd_proc)
        wc = _WNDCLASSEXW()
        wc.cbSize = ctypes.sizeof(_WNDCLASSEXW)
        wc.lpfnWndProc = wnd_proc_ref
        wc.hInstance = hinst
        wc.lpszClassName = class_name

        atom = _user32.RegisterClassExW(ctypes.byref(wc))
        if not atom:
            for obj in (bg_brush, border_brush, accent_brush, font):
                _gdi32.DeleteObject(obj)
            return

        hwnd = None
        try:
            ex_style = (
                _WS_EX_LAYERED
                | _WS_EX_TRANSPARENT
                | _WS_EX_TOPMOST
                | _WS_EX_TOOLWINDOW
                | _WS_EX_NOACTIVATE
            )
            hwnd = _user32.CreateWindowExW(
                ex_style,
                class_name,
                "BL4LoadoutOverlay",
                _WS_POPUP,
                0,
                0,
                _MIN_WIDTH,
                32,
                None,
                None,
                hinst,
                None,
            )
            if not hwnd:
                return

            _user32.SetLayeredWindowAttributes(hwnd, 0, 215, _LWA_ALPHA)
            with self._lock:
                self._hwnd = hwnd
                stop_now = self._stop_requested

            if stop_now:
                _user32.DestroyWindow(hwnd)
            else:
                _user32.SetTimer(hwnd, _POLL_TIMER_ID, _POLL_INTERVAL_MS, None)
                _sync_window(hwnd)

            msg = wintypes.MSG()
            while _user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                _user32.TranslateMessage(ctypes.byref(msg))
                _user32.DispatchMessageW(ctypes.byref(msg))
        finally:
            with self._lock:
                self._hwnd = None
            _user32.UnregisterClassW(class_name, hinst)
            for obj in (bg_brush, border_brush, accent_brush, font):
                if obj:
                    _gdi32.DeleteObject(obj)


_PREV_CONTROLLER = getattr(builtins, "_loadout_switcher_overlay_ctrl", None)
if _PREV_CONTROLLER is not None and hasattr(_PREV_CONTROLLER, "stop"):
    try:
        _PREV_CONTROLLER.stop()
    except Exception:
        pass

_CONTROLLER = _OverlayController()
builtins._loadout_switcher_overlay_ctrl = _CONTROLLER


def update_badge(
    text: str | None,
    *,
    enabled: bool | None = None,
    pos_x: int | None = None,
    pos_y: int | None = None,
) -> None:
    """Update the displayed HUD badge text, visibility toggle, and coordinates."""
    _CONTROLLER.set_state(enabled=enabled, text=text, pos_x=pos_x, pos_y=pos_y)


def flash_badge(text: str, *, duration: float = 5.0) -> None:
    """Temporarily display ``text`` in the overlay badge, then revert."""
    _CONTROLLER.flash(text, duration=duration)


def stop() -> None:
    """Stop the overlay window and background Win32 thread cleanly."""
    _CONTROLLER.stop()
