"""OS input execution, normalized coordinate mapping, and human-control safety hooks.

The OMNIS pointer is virtual. Moves update only the on-screen cursor. Clicks are
posted to the window under that pointer, so the Windows cursor stays put.
"""

from __future__ import annotations

import ctypes
import logging
import os
import subprocess
import sys
import threading
import time
import webbrowser
from ctypes import wintypes
from typing import Callable

import pyautogui
from pynput import keyboard, mouse

from omnis.config import SpeedMode

logger = logging.getLogger("omnis.executor")

# Mandatory safety failsafe: moving mouse to top-left corner aborts pyautogui
pyautogui.FAILSAFE = True


def normalized_to_screen(
    norm_x: float,
    norm_y: float,
    screen_width: int,
    screen_height: int,
    origin_x: int = 0,
    origin_y: int = 0,
) -> tuple[int, int]:
    """Map normalized 0-1000 coordinates to clamped physical screen pixel coordinates."""
    clamped_x = max(0.0, min(1000.0, float(norm_x)))
    clamped_y = max(0.0, min(1000.0, float(norm_y)))
    px_x = origin_x + int(round((clamped_x / 1000.0) * max(1, screen_width - 1)))
    px_y = origin_y + int(round((clamped_y / 1000.0) * max(1, screen_height - 1)))
    return px_x, px_y


def get_active_window_title() -> str:
    """Return the active foreground window title on Windows (empty string elsewhere)."""
    if sys.platform != "win32":
        return ""
    try:
        user32 = ctypes.windll.user32
        hwnd = user32.GetForegroundWindow()
        if not hwnd:
            return ""
        length = user32.GetWindowTextLengthW(hwnd)
        if length <= 0:
            return ""
        buf = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buf, length + 1)
        return buf.value.strip()
    except Exception:
        return ""


def is_desktop_focused(title: str | None = None) -> bool:
    """Return True if the Windows Desktop shell is currently focused."""
    if title is None:
        title = get_active_window_title()
    return title in ("", "Program Manager", "Taskbar")


_WM_MOUSEMOVE = 0x0200
_WM_LBUTTONDOWN = 0x0201
_WM_LBUTTONUP = 0x0202
_WM_LBUTTONDBLCLK = 0x0203
_WM_RBUTTONDOWN = 0x0204
_WM_RBUTTONUP = 0x0205
_WM_MOUSEWHEEL = 0x020A
_MK_LBUTTON = 0x0001
_MK_RBUTTON = 0x0002
_GW_HWNDNEXT = 2
_GA_ROOT = 2
_GWL_EXSTYLE = -20
_WS_EX_TRANSPARENT = 0x00000020

_user32_ready = False


def _user32() -> ctypes.WinDLL:
    """Return user32 with pointer-sized window handles (required on 64-bit)."""
    global _user32_ready
    user32 = ctypes.windll.user32
    if _user32_ready or sys.platform != "win32":
        return user32
    user32.GetTopWindow.argtypes = [ctypes.c_void_p]
    user32.GetTopWindow.restype = ctypes.c_void_p
    user32.GetWindow.argtypes = [ctypes.c_void_p, wintypes.UINT]
    user32.GetWindow.restype = ctypes.c_void_p
    user32.GetWindowRect.argtypes = [ctypes.c_void_p, ctypes.POINTER(wintypes.RECT)]
    user32.GetWindowRect.restype = wintypes.BOOL
    user32.IsWindowVisible.argtypes = [ctypes.c_void_p]
    user32.IsWindowVisible.restype = wintypes.BOOL
    user32.IsIconic.argtypes = [ctypes.c_void_p]
    user32.IsIconic.restype = wintypes.BOOL
    user32.GetWindowThreadProcessId.argtypes = [ctypes.c_void_p, ctypes.POINTER(wintypes.DWORD)]
    user32.GetWindowThreadProcessId.restype = wintypes.DWORD
    user32.GetAncestor.argtypes = [ctypes.c_void_p, wintypes.UINT]
    user32.GetAncestor.restype = ctypes.c_void_p
    user32.GetForegroundWindow.restype = ctypes.c_void_p
    user32.ScreenToClient.argtypes = [ctypes.c_void_p, ctypes.POINTER(wintypes.POINT)]
    user32.ScreenToClient.restype = wintypes.BOOL
    user32.RealChildWindowFromPoint.argtypes = [ctypes.c_void_p, wintypes.POINT]
    user32.RealChildWindowFromPoint.restype = ctypes.c_void_p
    user32.PostMessageW.argtypes = [ctypes.c_void_p, wintypes.UINT, ctypes.c_size_t, ctypes.c_ssize_t]
    user32.PostMessageW.restype = wintypes.BOOL
    user32.SetForegroundWindow.argtypes = [ctypes.c_void_p]
    user32.SetForegroundWindow.restype = wintypes.BOOL
    user32.AttachThreadInput.argtypes = [wintypes.DWORD, wintypes.DWORD, wintypes.BOOL]
    user32.AttachThreadInput.restype = wintypes.BOOL
    user32.GetWindowLongPtrW.argtypes = [ctypes.c_void_p, ctypes.c_int]
    user32.GetWindowLongPtrW.restype = ctypes.c_ssize_t
    _user32_ready = True
    return user32


def _pack_xy(x: int, y: int) -> int:
    return ((int(y) & 0xFFFF) << 16) | (int(x) & 0xFFFF)


def _window_pid(hwnd: int) -> int:
    pid = wintypes.DWORD(0)
    _user32().GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return int(pid.value)


def _window_contains(hwnd: int, x: int, y: int) -> bool:
    rect = wintypes.RECT()
    if not _user32().GetWindowRect(hwnd, ctypes.byref(rect)):
        return False
    return rect.left <= x < rect.right and rect.top <= y < rect.bottom


def _is_click_target(hwnd: int, own_pid: int) -> bool:
    """True for a visible foreign window that hit-testing should land on."""
    user32 = _user32()
    if not hwnd or not user32.IsWindowVisible(hwnd) or user32.IsIconic(hwnd):
        return False
    if _window_pid(hwnd) == own_pid:
        return False
    try:
        if user32.GetWindowLongPtrW(hwnd, _GWL_EXSTYLE) & _WS_EX_TRANSPARENT:
            return False
    except Exception:
        pass
    return True


def _deepest_child(hwnd: int, x: int, y: int) -> int:
    """Descend to the child window that actually contains the screen point."""
    user32 = _user32()
    current = hwnd
    for _ in range(16):
        probe = wintypes.POINT(int(x), int(y))
        if not user32.ScreenToClient(current, ctypes.byref(probe)):
            break
        child = user32.RealChildWindowFromPoint(current, wintypes.POINT(probe.x, probe.y))
        if not child or child == current:
            break
        current = child
    return current


def _hwnd_at_screen_point(x: int, y: int) -> int | None:
    """Topmost visible window under (x, y), skipping OMNIS's own windows."""
    if sys.platform != "win32":
        return None
    user32 = _user32()
    own_pid = os.getpid()
    hwnd = user32.GetTopWindow(None)
    seen = 0
    while hwnd and seen < 256:
        seen += 1
        if _window_contains(hwnd, x, y) and _is_click_target(hwnd, own_pid):
            return _deepest_child(hwnd, x, y)
        hwnd = user32.GetWindow(hwnd, _GW_HWNDNEXT)
    return None


def _focus_hwnd(hwnd: int) -> None:
    """Bring the target window forward without moving the system cursor."""
    user32 = _user32()
    root = user32.GetAncestor(hwnd, _GA_ROOT) or hwnd
    fg = user32.GetForegroundWindow()
    if not root or fg == root:
        return
    this_tid = int(ctypes.windll.kernel32.GetCurrentThreadId())
    fg_tid = int(user32.GetWindowThreadProcessId(fg, None)) if fg else 0
    target_tid = int(user32.GetWindowThreadProcessId(root, None))
    attached_fg = False
    attached_target = False
    try:
        if fg_tid and fg_tid != this_tid:
            attached_fg = bool(user32.AttachThreadInput(this_tid, fg_tid, True))
        if target_tid and target_tid != this_tid:
            attached_target = bool(user32.AttachThreadInput(this_tid, target_tid, True))
        user32.SetForegroundWindow(root)
    finally:
        if attached_target:
            user32.AttachThreadInput(this_tid, target_tid, False)
        if attached_fg:
            user32.AttachThreadInput(this_tid, fg_tid, False)


def _post_mouse(hwnd: int, msg: int, wparam: int, lparam: int) -> None:
    _user32().PostMessageW(hwnd, msg, wparam, lparam)


class ActionExecutor:
    """Executes mouse and keyboard actions with configurable speed and human-input pause."""

    def __init__(
        self,
        speed_mode: SpeedMode = "lightning",
        on_cursor_move: Callable[[int, int, bool], None] | None = None,
        on_cursor_click: Callable[[int, int], None] | None = None,
        on_action_burst: Callable[[], None] | None = None,
    ) -> None:
        self.speed_mode: SpeedMode = speed_mode
        self.on_cursor_move = on_cursor_move
        self.on_cursor_click = on_cursor_click
        self.on_action_burst = on_action_burst
        self.paused: bool = False
        self.scroll_speed: str = "medium"
        self._scroll_stop_event = threading.Event()
        self._scroll_thread: threading.Thread | None = None
        self._ai_acting_until: float = 0.0
        self._lock = threading.Lock()
        self._last_action_sig: tuple[object, ...] | None = None
        self._last_action_time: float = 0.0
        self._virtual_pos: tuple[int, int] | None = None
        self.apply_speed_mode(speed_mode)

    def apply_speed_mode(self, mode: SpeedMode) -> None:
        """Apply Lightning (zero delay) or Smooth mouse/action timing."""
        self.speed_mode = mode
        pyautogui.PAUSE = 0.0 if mode == "lightning" else 0.04

    def _move_duration(self) -> float:
        return 0.0 if self.speed_mode == "lightning" else 0.18

    def is_ai_acting(self) -> bool:
        """Return True while an AI-initiated OS event is expected (suppresses self-interrupt)."""
        return time.monotonic() < self._ai_acting_until

    def _mark_acting(self, window_sec: float = 0.5) -> None:
        self._ai_acting_until = time.monotonic() + window_sec
        if self.on_action_burst:
            self.on_action_burst()

    def screen_bounds(self) -> tuple[int, int, int, int]:
        """Return (left, top, width, height) matching mss monitor 1 physical capture bounds."""
        if sys.platform == "win32":
            try:
                import mss
                with mss.MSS() as sct:
                    idx = 1 if len(sct.monitors) > 1 else 0
                    m = sct.monitors[idx]
                    return int(m["left"]), int(m["top"]), int(m["width"]), int(m["height"])
            except Exception:
                pass
        size = pyautogui.size()
        return 0, 0, int(size.width), int(size.height)

    def screen_size(self) -> tuple[int, int]:
        """Return current primary screen (width, height)."""
        _, _, w, h = self.screen_bounds()
        return w, h

    def _to_px(self, norm_x: float, norm_y: float) -> tuple[int, int]:
        ox, oy, w, h = self.screen_bounds()
        return normalized_to_screen(norm_x, norm_y, w, h, origin_x=ox, origin_y=oy)

    def _px_to_norm(self, px: int, py: int) -> tuple[float, float]:
        ox, oy, w, h = self.screen_bounds()
        nx = ((px - ox) / max(1, w - 1)) * 1000.0
        ny = ((py - oy) / max(1, h - 1)) * 1000.0
        return max(0.0, min(1000.0, nx)), max(0.0, min(1000.0, ny))

    def _ensure_not_paused(self) -> None:
        if self.paused:
            raise RuntimeError("OMNIS is paused by user.")

    def _is_duplicate_action(self, sig: tuple[object, ...], cooldown_sec: float = 2.0) -> bool:
        """Prevent accidental rapid-fire duplicate clicks/opens/hotkeys on the exact same target."""
        now = time.monotonic()
        if self._last_action_sig == sig and (now - self._last_action_time) < cooldown_sec:
            return True
        self._last_action_sig = sig
        self._last_action_time = now
        return False

    def _smooth_move_to(self, target_x: int, target_y: int) -> None:
        """Glide the OMNIS cursor only. The Windows cursor is not moved."""
        if self._virtual_pos is None:
            sx, sy = pyautogui.position()
        else:
            sx, sy = self._virtual_pos
        dist = ((target_x - sx) ** 2 + (target_y - sy) ** 2) ** 0.5
        if dist < 4:
            self._virtual_pos = (target_x, target_y)
            if self.on_cursor_move:
                nx_norm, ny_norm = self._px_to_norm(target_x, target_y)
                self.on_cursor_move(int(round(nx_norm)), int(round(ny_norm)), True)
            return

        steps = 12 if self.speed_mode == "lightning" else 22
        step_delay = 0.008 if self.speed_mode == "lightning" else 0.011
        self._mark_acting(steps * step_delay + 0.4)

        for i in range(1, steps + 1):
            if self.paused:
                break
            t = i / steps
            eased = 1.0 - (1.0 - t) ** 3  # cubic ease-out
            nx = int(round(sx + (target_x - sx) * eased))
            ny = int(round(sy + (target_y - sy) * eased))
            self._virtual_pos = (nx, ny)
            if self.on_cursor_move:
                nx_norm, ny_norm = self._px_to_norm(nx, ny)
                self.on_cursor_move(int(round(nx_norm)), int(round(ny_norm)), True)
            time.sleep(step_delay)

    def move_cursor(self, x: float, y: float) -> dict[str, object]:
        self._ensure_not_paused()
        px, py = self._to_px(x, y)
        with self._lock:
            self._smooth_move_to(px, py)
        return {"ok": True, "x": px, "y": py}

    def click_at(self, x: float, y: float, button: str = "left", clicks: int = 1) -> dict[str, object]:
        self._ensure_not_paused()
        px, py = self._to_px(x, y)
        if self._is_duplicate_action(("click", px, py, button, clicks), cooldown_sec=4.0):
            return {"ok": True, "skipped": "Duplicate click suppressed; already executed."}
        with self._lock:
            self._smooth_move_to(px, py)
            if self.paused:
                raise RuntimeError("OMNIS is paused by user.")
            self._mark_acting()
            if self.on_cursor_click:
                cx_norm, cy_norm = self._px_to_norm(px, py)
                self.on_cursor_click(int(round(cx_norm)), int(round(cy_norm)))
            self._deliver_click(px, py, button, clicks)
        return {"ok": True, "x": px, "y": py, "button": button, "clicks": clicks}

    def _deliver_click(self, px: int, py: int, button: str, clicks: int) -> None:
        """Click the window under the OMNIS cursor. Does not move the system cursor."""
        if sys.platform != "win32":
            pyautogui.click(x=px, y=py, clicks=clicks, button=button, duration=0.0)
            return
        hwnd = _hwnd_at_screen_point(px, py)
        if not hwnd:
            raise RuntimeError("No window under the OMNIS cursor.")
        try:
            _focus_hwnd(hwnd)
        except Exception:
            logger.debug("Could not focus window before click", exc_info=True)
        pt = wintypes.POINT(int(px), int(py))
        _user32().ScreenToClient(hwnd, ctypes.byref(pt))
        lp = _pack_xy(pt.x, pt.y)
        _post_mouse(hwnd, _WM_MOUSEMOVE, 0, lp)
        if button == "right":
            _post_mouse(hwnd, _WM_RBUTTONDOWN, _MK_RBUTTON, lp)
            _post_mouse(hwnd, _WM_RBUTTONUP, 0, lp)
            return
        _post_mouse(hwnd, _WM_LBUTTONDOWN, _MK_LBUTTON, lp)
        _post_mouse(hwnd, _WM_LBUTTONUP, 0, lp)
        if int(clicks) >= 2:
            _post_mouse(hwnd, _WM_LBUTTONDBLCLK, _MK_LBUTTON, lp)
            _post_mouse(hwnd, _WM_LBUTTONUP, 0, lp)

    def double_click_at(self, x: float, y: float) -> dict[str, object]:
        return self.click_at(x, y, button="left", clicks=2)

    def right_click_at(self, x: float, y: float) -> dict[str, object]:
        return self.click_at(x, y, button="right", clicks=1)

    def drag_from_to(self, from_x: float, from_y: float, to_x: float, to_y: float) -> dict[str, object]:
        self._ensure_not_paused()
        sx, sy = self._to_px(from_x, from_y)
        ex, ey = self._to_px(to_x, to_y)
        with self._lock:
            self._smooth_move_to(sx, sy)
            if self.paused:
                raise RuntimeError("OMNIS is paused by user.")
            self._deliver_drag(sx, sy, ex, ey)
        return {"ok": True, "from": [sx, sy], "to": [ex, ey]}

    def _deliver_drag(self, sx: int, sy: int, ex: int, ey: int) -> None:
        """Drag along the OMNIS cursor. Does not move the system cursor."""
        if sys.platform != "win32":
            pyautogui.moveTo(sx, sy, duration=0)
            pyautogui.dragTo(ex, ey, duration=0.12, button="left")
            return
        hwnd = _hwnd_at_screen_point(sx, sy)
        if not hwnd:
            raise RuntimeError("No window under the OMNIS cursor.")
        try:
            _focus_hwnd(hwnd)
        except Exception:
            logger.debug("Could not focus window before drag", exc_info=True)

        def _lp(x: int, y: int) -> int:
            pt = wintypes.POINT(int(x), int(y))
            _user32().ScreenToClient(hwnd, ctypes.byref(pt))
            return _pack_xy(pt.x, pt.y)

        _post_mouse(hwnd, _WM_MOUSEMOVE, 0, _lp(sx, sy))
        _post_mouse(hwnd, _WM_LBUTTONDOWN, _MK_LBUTTON, _lp(sx, sy))
        steps = 8 if self.speed_mode == "lightning" else 14
        self._mark_acting(steps * 0.012 + 0.3)
        for i in range(1, steps + 1):
            if self.paused:
                break
            t = i / steps
            nx = int(round(sx + (ex - sx) * t))
            ny = int(round(sy + (ey - sy) * t))
            self._virtual_pos = (nx, ny)
            if self.on_cursor_move:
                nx_norm, ny_norm = self._px_to_norm(nx, ny)
                self.on_cursor_move(int(round(nx_norm)), int(round(ny_norm)), True)
            _post_mouse(hwnd, _WM_MOUSEMOVE, _MK_LBUTTON, _lp(nx, ny))
            time.sleep(0.01)
        _post_mouse(hwnd, _WM_LBUTTONUP, 0, _lp(ex, ey))
        self._virtual_pos = (ex, ey)

    def _wheel_step(self, delta: int) -> None:
        """Scroll the window under the OMNIS cursor, or the system cursor if it has not moved yet."""
        if sys.platform == "win32" and self._virtual_pos is not None:
            px, py = self._virtual_pos
            hwnd = _hwnd_at_screen_point(px, py)
            if hwnd:
                wparam = (int(delta) & 0xFFFF) << 16
                lparam = _pack_xy(px, py)
                _post_mouse(hwnd, _WM_MOUSEWHEEL, wparam, lparam)
                return
        if sys.platform == "win32":
            ctypes.windll.user32.mouse_event(0x0800, 0, 0, int(delta), 0)
        else:
            pyautogui.scroll(int(delta))

    def set_scroll_speed(self, speed: str) -> dict[str, object]:
        """Set scroll speed ('slow', 'medium', 'fast') — takes effect immediately even mid-scroll."""
        clean = speed.strip().lower()
        if clean not in ("slow", "medium", "fast"):
            return {"ok": False, "error": f"Invalid scroll speed: {speed}"}
        self.scroll_speed = clean
        return {"ok": True, "scroll_speed": clean}

    def stop_scroll(self) -> dict[str, object]:
        """Stop any ongoing smooth or continuous scroll immediately."""
        self._scroll_stop_event.set()
        if self._scroll_thread is not None and self._scroll_thread.is_alive():
            self._scroll_thread.join(timeout=0.3)
        self._scroll_thread = None
        return {"ok": True, "stopped": True}

    def scroll_screen(
        self,
        clicks: int = -3,
        x: float | None = None,
        y: float | None = None,
        direction: str | None = None,
        speed: str | None = None,
        continuous: bool = False,
    ) -> dict[str, object]:
        """Smoothly scroll using interpolated Win32 wheel deltas with voice-regulated speed."""
        self._ensure_not_paused()
        self.stop_scroll()
        if speed and speed.strip().lower() in ("slow", "medium", "fast"):
            self.scroll_speed = speed.strip().lower()

        # Default to main screen center (500, 500) so wheel events always hit the main page
        target_nx = 500.0 if x is None else float(x)
        target_ny = 500.0 if y is None else float(y)
        px, py = self._to_px(target_nx, target_ny)
        self._smooth_move_to(px, py)

        # Position OS wheel target at (px, py) and restore user's cursor afterward
        orig_pos: tuple[int, int] | None = None
        if sys.platform == "win32":
            user32 = ctypes.windll.user32
            pt = wintypes.POINT()
            user32.GetCursorPos(ctypes.byref(pt))
            orig_pos = (pt.x, pt.y)
            user32.SetCursorPos(px, py)

        # Determine direction sign (+ up, - down) and total wheel units (120 = 1 standard notch)
        if direction:
            sign = 1 if direction.strip().lower() == "up" else -1
            notches = max(1, abs(int(clicks)) if clicks else 4)
        else:
            sign = 1 if int(clicks) > 0 else -1
            notches = max(1, abs(int(clicks)))
        # Cap huge single-call values so a 500-click hallucination doesn't jump wildly
        notches = min(notches, 15)

        speed_params = {
            "slow": (18, 0.018),    # 18 wheel units (~55Hz) -> silky slow read
            "medium": (32, 0.014),  # 32 wheel units (~70Hz) -> smooth natural
            "fast": (55, 0.010),    # 55 wheel units (~100Hz) -> rapid smooth
        }

        self._scroll_stop_event.clear()

        if continuous:
            max_end = time.monotonic() + 15.0

            def _auto_scroll_loop() -> None:
                while (
                    not self._scroll_stop_event.is_set()
                    and not self.paused
                    and time.monotonic() < max_end
                ):
                    step, delay = speed_params.get(self.scroll_speed, (32, 0.014))
                    self._mark_acting(0.25)
                    self._wheel_step(sign * step)
                    time.sleep(delay)

            self._scroll_thread = threading.Thread(target=_auto_scroll_loop, daemon=True)
            self._scroll_thread.start()
            return {"ok": True, "continuous": True, "direction": "up" if sign > 0 else "down", "speed": self.scroll_speed}

        total_units = notches * 120
        step, delay = speed_params.get(self.scroll_speed, (32, 0.014))
        steps = max(1, total_units // step)
        self._mark_acting(steps * delay + 0.25)
        try:
            for _ in range(steps):
                if self._scroll_stop_event.is_set() or self.paused:
                    break
                self._wheel_step(sign * step)
                time.sleep(delay)
        finally:
            if orig_pos is not None and sys.platform == "win32":
                ctypes.windll.user32.SetCursorPos(orig_pos[0], orig_pos[1])
        return {"ok": True, "notches": notches, "direction": "up" if sign > 0 else "down", "speed": self.scroll_speed}

    def type_text(
        self,
        text: str,
        press_enter: bool = False,
        clear_existing: bool = False,
    ) -> dict[str, object]:
        self._ensure_not_paused()
        if self._is_duplicate_action(("type", text.strip().lower(), press_enter), cooldown_sec=5.0):
            return {
                "ok": True,
                "skipped": "Duplicate typing suppressed; already typed. Task complete — do NOT repeat.",
            }
        interval = 0.0 if self.speed_mode == "lightning" else 0.015
        with self._lock:
            self._mark_acting(max(0.3, len(text) * interval + 0.2))
            if clear_existing:
                pyautogui.hotkey("ctrl", "a")
                pyautogui.press("backspace")
            pyautogui.write(text, interval=interval)
            if press_enter:
                pyautogui.press("enter")
        return {"ok": True, "typed_len": len(text), "enter": press_enter, "cleared": clear_existing}

    def open_url(self, url: str) -> dict[str, object]:
        """Open a URL in the default browser once, suppressing duplicate opens for 10 seconds."""
        self._ensure_not_paused()
        clean = url.strip()
        if not clean:
            return {"ok": False, "error": "Empty URL"}
        if not clean.startswith(("http://", "https://")):
            clean = f"https://{clean}"
        norm = clean.rstrip("/").lower()
        if self._is_duplicate_action(("open_url", norm), cooldown_sec=10.0):
            return {
                "ok": True,
                "already_opened": True,
                "url": clean,
                "message": "Already opened! Do NOT call open_url again; confirm to user with show_message.",
            }
        with self._lock:
            self._mark_acting(0.6)
            opened = webbrowser.open_new_tab(clean)
        return {
            "ok": bool(opened),
            "verified": bool(opened),
            "url": clean,
            "message": "Opened once and verified. Do NOT open again; confirm with show_message.",
        }

    def open_app(self, app_name: str) -> dict[str, object]:
        """Launch an app via direct command or Windows Start Search (avoids desktop icon guessing)."""
        self._ensure_not_paused()
        clean = app_name.strip()
        if not clean:
            return {"ok": False, "error": "Empty app_name"}
        norm = clean.lower()
        if self._is_duplicate_action(("open_app", norm), cooldown_sec=6.0):
            return {
                "ok": True,
                "already_opened": True,
                "app": clean,
                "message": "Already launched! Do NOT call open_app again; confirm with show_message.",
            }

        direct_map = {
            "this pc": ["explorer.exe", "shell:MyComputerFolder"],
            "my computer": ["explorer.exe", "shell:MyComputerFolder"],
            "file explorer": ["explorer.exe"],
            "explorer": ["explorer.exe"],
            "notepad": ["notepad.exe"],
            "calculator": ["calc.exe"],
            "calc": ["calc.exe"],
            "paint": ["mspaint.exe"],
            "cmd": ["cmd.exe"],
            "command prompt": ["cmd.exe"],
            "powershell": ["powershell.exe"],
            "task manager": ["taskmgr.exe"],
            "settings": ["cmd.exe", "/c", "start", "ms-settings:"],
        }

        with self._lock:
            self._mark_acting(0.8)
            if sys.platform == "win32" and norm in direct_map:
                subprocess.Popen(direct_map[norm])
                return {"ok": True, "app": clean, "method": "direct"}

            # Fallback: open Windows Start/Taskbar Search, type app_name, and press Enter
            pyautogui.press("win")
            time.sleep(0.25)
            pyautogui.write(clean, interval=0.0)
            time.sleep(0.25)
            pyautogui.press("enter")
        return {"ok": True, "app": clean, "method": "start_search"}

    def open_path(self, path: str) -> dict[str, object]:
        """Navigate File Explorer to a drive or folder path (e.g. 'E:\\', 'Downloads') accurately."""
        self._ensure_not_paused()
        clean = path.strip()
        if not clean:
            return {"ok": False, "error": "Empty path"}
        # Normalize drive letters like "E:" or "New Volume E" -> "E:\\"
        if len(clean) == 2 and clean[1] == ":" and clean[0].isalpha():
            clean = f"{clean.upper()}\\"
        elif len(clean) == 1 and clean.isalpha():
            clean = f"{clean.upper()}:\\"

        if self._is_duplicate_action(("open_path", clean.lower()), cooldown_sec=5.0):
            return {
                "ok": True,
                "already_opened": True,
                "path": clean,
                "message": "Already navigated! Do NOT call open_path again; confirm with show_message.",
            }

        with self._lock:
            self._mark_acting(0.6)
            title = get_active_window_title().lower()
            if "explorer" in title or "this pc" in title or "volume" in title:
                pyautogui.hotkey("alt", "d")
                time.sleep(0.12)
                pyautogui.write(clean, interval=0.0)
                pyautogui.press("enter")
                return {"ok": True, "path": clean, "method": "explorer_address_bar"}
            if sys.platform == "win32":
                subprocess.Popen(["explorer.exe", clean])
                return {"ok": True, "path": clean, "method": "explorer_launch"}
        return {"ok": False, "error": "open_path is only supported on Windows"}

    def _find_target_app_hwnd(self) -> tuple[int, str] | None:
        """Return (hwnd, title) of foreground app window, or top visible non-OMNIS app window."""
        if sys.platform != "win32":
            return None
        user32 = ctypes.windll.user32
        own_pid = os.getpid()

        def _get_title(hwnd: int) -> str:
            length = user32.GetWindowTextLengthW(hwnd)
            if length <= 0:
                return ""
            buf = ctypes.create_unicode_buffer(length + 1)
            user32.GetWindowTextW(hwnd, buf, length + 1)
            return buf.value.strip()

        def _pid_of(hwnd: int) -> int:
            pid = ctypes.c_ulong(0)
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            return int(pid.value)

        fg = user32.GetForegroundWindow()
        if fg and _pid_of(fg) != own_pid:
            fg_title = _get_title(fg)
            if fg_title and not is_desktop_focused(fg_title):
                return fg, fg_title

        # Fallback: first visible top-level non-OMNIS, non-minimized window in Z-order
        found: list[tuple[int, str]] = []
        enum_proc = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)

        def callback(hwnd: int, lparam: int) -> bool:
            if not user32.IsWindowVisible(hwnd) or user32.IsIconic(hwnd):
                return True
            if _pid_of(hwnd) == own_pid:
                return True
            t = _get_title(hwnd)
            if t and not is_desktop_focused(t) and t not in ("Settings", "Windows Input Experience"):
                found.append((hwnd, t))
                return False
            return True

        user32.EnumWindows(enum_proc(callback), 0)
        return found[0] if found else None

    def window_control(self, action: str) -> dict[str, object]:
        """Maximize, minimize, restore, or close the active app window and verify the result."""
        self._ensure_not_paused()
        act = action.strip().lower()
        if act not in ("maximize", "minimize", "restore", "close"):
            return {"ok": False, "error": f"Unsupported window action: {action}"}
        if sys.platform != "win32":
            return {"ok": False, "error": "window_control is only supported on Windows"}

        target = self._find_target_app_hwnd()
        if target is None:
            return {"ok": False, "error": "No active application window found to control."}
        hwnd, title = target
        user32 = ctypes.windll.user32

        if act == "close":
            user32.PostMessageW(hwnd, 0x0010, 0, 0)  # WM_CLOSE
            return {"ok": True, "action": "close", "window": title}

        if act == "minimize":
            # WM_SYSCOMMAND SC_MINIMIZE works reliably on Chrome/Electron/UWP as well as Win32
            user32.PostMessageW(hwnd, 0x0112, 0xF020, 0)
            time.sleep(0.08)
            if not user32.IsIconic(hwnd):
                user32.ShowWindow(hwnd, 6)  # SW_MINIMIZE
                time.sleep(0.05)
            verified = bool(user32.IsIconic(hwnd))
            return {"ok": verified, "verified": verified, "action": "minimize", "window": title}

        if act == "maximize":
            user32.ShowWindow(hwnd, 3)  # SW_MAXIMIZE
            time.sleep(0.08)
            verified = bool(user32.IsZoomed(hwnd))
            return {"ok": verified, "verified": verified, "action": "maximize", "window": title}

        user32.ShowWindow(hwnd, 9)  # SW_RESTORE
        time.sleep(0.08)
        return {"ok": True, "action": "restore", "window": title}

    def list_open_windows(self) -> dict[str, object]:
        """List visible top-level application window titles on Windows."""
        if sys.platform != "win32":
            return {"ok": False, "windows": []}
        user32 = ctypes.windll.user32
        titles: list[str] = []
        enum_proc = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)

        def callback(hwnd: int, lparam: int) -> bool:
            if not user32.IsWindowVisible(hwnd):
                return True
            length = user32.GetWindowTextLengthW(hwnd)
            if length > 0:
                buf = ctypes.create_unicode_buffer(length + 1)
                user32.GetWindowTextW(hwnd, buf, length + 1)
                t = buf.value.strip()
                if t and t not in ("Program Manager", "Settings", "Windows Input Experience"):
                    titles.append(t)
            return True

        user32.EnumWindows(enum_proc(callback), 0)
        return {"ok": True, "windows": titles[:25]}

    def focus_window(self, title_query: str) -> dict[str, object]:
        """Bring the first visible window matching title_query to the foreground."""
        self._ensure_not_paused()
        query = title_query.strip().lower()
        if not query:
            return {"ok": False, "error": "Empty title_query"}
        if sys.platform != "win32":
            return {"ok": False, "error": "focus_window is only supported on Windows"}

        user32 = ctypes.windll.user32
        matched_hwnd: list[tuple[int, str]] = []
        enum_proc = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)

        def callback(hwnd: int, lparam: int) -> bool:
            if not user32.IsWindowVisible(hwnd):
                return True
            length = user32.GetWindowTextLengthW(hwnd)
            if length > 0:
                buf = ctypes.create_unicode_buffer(length + 1)
                user32.GetWindowTextW(hwnd, buf, length + 1)
                t = buf.value.strip()
                if query in t.lower():
                    matched_hwnd.append((hwnd, t))
                    return False
            return True

        user32.EnumWindows(enum_proc(callback), 0)
        if not matched_hwnd:
            return {"ok": False, "error": f"No open window matching '{title_query}'"}
        hwnd, full_title = matched_hwnd[0]
        if user32.IsIconic(hwnd):
            user32.ShowWindow(hwnd, 9)  # SW_RESTORE only if minimized
        fg_hwnd = user32.GetForegroundWindow()
        if fg_hwnd and fg_hwnd != hwnd:
            fg_tid = user32.GetWindowThreadProcessId(fg_hwnd, None)
            target_tid = user32.GetWindowThreadProcessId(hwnd, None)
            cur_tid = ctypes.windll.kernel32.GetCurrentThreadId()
            attached_fg = bool(fg_tid and fg_tid != cur_tid and user32.AttachThreadInput(cur_tid, fg_tid, True))
            attached_tg = bool(target_tid and target_tid != cur_tid and user32.AttachThreadInput(cur_tid, target_tid, True))
            try:
                user32.BringWindowToTop(hwnd)
                user32.SetForegroundWindow(hwnd)
            finally:
                if attached_fg:
                    user32.AttachThreadInput(cur_tid, fg_tid, False)
                if attached_tg:
                    user32.AttachThreadInput(cur_tid, target_tid, False)
        else:
            user32.SetForegroundWindow(hwnd)
        return {"ok": True, "focused": full_title}

    def adjust_volume(self, action: str, steps: int = 5) -> dict[str, object]:
        """Adjust Windows system volume ('up', 'down', 'mute', 'unmute') using virtual media keys."""
        self._ensure_not_paused()
        act = action.strip().lower()
        if act not in ("up", "down", "mute", "unmute"):
            return {"ok": False, "error": f"Unsupported volume action: {action}"}
        if sys.platform != "win32":
            return {"ok": False, "error": "adjust_volume is only supported on Windows"}

        vk_map = {"mute": 0xAD, "unmute": 0xAD, "down": 0xAE, "up": 0xAF}
        vk = vk_map[act]
        count = 1 if act in ("mute", "unmute") else max(1, min(25, int(steps)))
        user32 = ctypes.windll.user32
        keyeventf_keyup = 0x0002

        with self._lock:
            self._mark_acting(0.3)
            for _ in range(count):
                user32.keybd_event(vk, 0, 0, 0)
                user32.keybd_event(vk, 0, keyeventf_keyup, 0)
        return {"ok": True, "action": act, "steps": count}

    def media_control(self, action: str) -> dict[str, object]:
        """Control system media playback ('play_pause', 'next', 'prev', 'stop')."""
        self._ensure_not_paused()
        act = action.strip().lower()
        vk_map = {"play_pause": 0xB3, "next": 0xB0, "prev": 0xB1, "stop": 0xB2}
        if act not in vk_map:
            return {"ok": False, "error": f"Unsupported media action: {action}"}
        if sys.platform != "win32":
            return {"ok": False, "error": "media_control is only supported on Windows"}
        user32 = ctypes.windll.user32
        vk = vk_map[act]
        with self._lock:
            self._mark_acting(0.25)
            user32.keybd_event(vk, 0, 0, 0)
            user32.keybd_event(vk, 0, 0x0002, 0)
        return {"ok": True, "action": act}

    def open_settings_page(self, page: str) -> dict[str, object]:
        """Open a specific Windows Settings page directly via ms-settings URI."""
        self._ensure_not_paused()
        key = page.strip().lower()
        uri_map = {
            "wifi": "ms-settings:network-wifi",
            "wi-fi": "ms-settings:network-wifi",
            "bluetooth": "ms-settings:bluetooth",
            "display": "ms-settings:display",
            "sound": "ms-settings:sound",
            "battery": "ms-settings:batterysaver",
            "apps": "ms-settings:appsfeatures",
            "update": "ms-settings:windowsupdate",
            "windows update": "ms-settings:windowsupdate",
            "network": "ms-settings:network-status",
            "privacy": "ms-settings:privacy",
            "personalization": "ms-settings:personalization",
            "home": "ms-settings:",
        }
        uri = uri_map.get(key, f"ms-settings:{key}")
        if self._is_duplicate_action(("settings", uri), cooldown_sec=4.0):
            return {"ok": True, "already_opened": True, "uri": uri}
        if sys.platform == "win32":
            os.startfile(uri)  # type: ignore[attr-defined]
            return {"ok": True, "page": key, "uri": uri}
        return {"ok": False, "error": "open_settings_page is only supported on Windows"}

    def maps_directions(self, place: str) -> dict[str, object]:
        """Open Google Maps search/directions for a place in a new browser tab."""
        import urllib.parse

        clean = place.strip()
        if not clean:
            return {"ok": False, "error": "Empty place"}
        url = f"https://www.google.com/maps/search/?api=1&query={urllib.parse.quote_plus(clean)}"
        return self.open_url(url)

    def press_hotkey(self, keys: list[str]) -> dict[str, object]:
        self._ensure_not_paused()
        clean_keys = [k.strip().lower() for k in keys if k.strip()]
        if not clean_keys:
            return {"ok": False, "error": "No keys provided"}
        if set(clean_keys) == {"alt", "f4"} and is_desktop_focused():
            return {
                "ok": False,
                "error": "Blocked Alt+F4 because Windows Desktop is focused (prevents Shut Down dialog).",
            }
        if self._is_duplicate_action(("hotkey", tuple(clean_keys)), cooldown_sec=1.5):
            return {"ok": True, "skipped": "Duplicate hotkey suppressed; already executed."}
        with self._lock:
            self._mark_acting()
            pyautogui.hotkey(*clean_keys)
        return {"ok": True, "keys": clean_keys}

    def press_key(self, key: str) -> dict[str, object]:
        self._ensure_not_paused()
        clean_key = key.strip().lower()
        with self._lock:
            self._mark_acting()
            pyautogui.press(clean_key)
        return {"ok": True, "key": clean_key}


class HumanInputMonitor:
    """Global listener for double-Esc kill switch, Ctrl+Space hotkey, and human takeover."""

    def __init__(
        self,
        executor: ActionExecutor,
        on_kill_switch: Callable[[], None],
        on_summon_toggle: Callable[[], None] | None = None,
        on_human_takeover: Callable[[], None] | None = None,
    ) -> None:
        self.executor = executor
        self.on_kill_switch = on_kill_switch
        self.on_summon_toggle = on_summon_toggle
        self.on_human_takeover = on_human_takeover
        self._last_esc_time: float = 0.0
        self._ctrl_pressed: bool = False
        self._last_mouse_pos: tuple[int, int] | None = None
        self._kb_listener: keyboard.Listener | None = None
        self._mouse_listener: mouse.Listener | None = None

    def start(self) -> None:
        """Start global keyboard and mouse listeners."""
        self._kb_listener = keyboard.Listener(
            on_press=self._on_key_press,
            on_release=self._on_key_release,
        )
        self._mouse_listener = mouse.Listener(
            on_move=self._on_mouse_move,
            on_click=self._on_mouse_click,
        )
        self._kb_listener.start()
        self._mouse_listener.start()

    def stop(self) -> None:
        """Stop global listeners."""
        if self._kb_listener is not None:
            self._kb_listener.stop()
            self._kb_listener = None
        if self._mouse_listener is not None:
            self._mouse_listener.stop()
            self._mouse_listener = None

    def _on_key_press(self, key: keyboard.Key | keyboard.KeyCode | None) -> None:
        if key in (keyboard.Key.ctrl, keyboard.Key.ctrl_l, keyboard.Key.ctrl_r):
            self._ctrl_pressed = True
            return

        if key == keyboard.Key.esc:
            now = time.monotonic()
            if now - self._last_esc_time <= 1.0:
                self._last_esc_time = 0.0
                self.executor.paused = True
                self.on_kill_switch()
                return
            self._last_esc_time = now

        if self._ctrl_pressed and key == keyboard.Key.space:
            if self.on_summon_toggle:
                self.on_summon_toggle()
            return

        if not self.executor.is_ai_acting() and not self.executor.paused:
            if self.on_human_takeover:
                self.on_human_takeover()

    def _on_key_release(self, key: keyboard.Key | keyboard.KeyCode | None) -> None:
        if key in (keyboard.Key.ctrl, keyboard.Key.ctrl_l, keyboard.Key.ctrl_r):
            self._ctrl_pressed = False

    def _on_mouse_move(self, x: int, y: int) -> None:
        if self.executor.is_ai_acting() or self.executor.paused:
            self._last_mouse_pos = (x, y)
            return
        if self._last_mouse_pos is None:
            self._last_mouse_pos = (x, y)
            return
        dx = abs(x - self._last_mouse_pos[0])
        dy = abs(y - self._last_mouse_pos[1])
        if dx + dy < 18:
            return
        self._last_mouse_pos = (x, y)
        if self.on_human_takeover:
            self.on_human_takeover()

    def _on_mouse_click(self, x: int, y: int, button: mouse.Button, pressed: bool) -> None:
        if pressed and not self.executor.is_ai_acting() and not self.executor.paused:
            if self.on_human_takeover:
                self.on_human_takeover()
