"""Canvas drawing engine for MS Paint, JS Paint, Excalidraw, and any drawing app."""

from __future__ import annotations

import ctypes
import math
import sys
import time
from ctypes import wintypes
from typing import Any

from omnis.executor import ActionExecutor


def _circle_points(cx: float, cy: float, rx: float, ry: float, segments: int = 44) -> list[tuple[float, float]]:
    pts: list[tuple[float, float]] = []
    for i in range(segments + 1):
        a = (math.tau * i) / segments
        pts.append((cx + math.cos(a) * rx, cy + math.sin(a) * ry))
    return pts


def _arc_points(
    cx: float,
    cy: float,
    rx: float,
    ry: float,
    start_deg: float,
    end_deg: float,
    segments: int = 20,
) -> list[tuple[float, float]]:
    pts: list[tuple[float, float]] = []
    for i in range(segments + 1):
        a = math.radians(start_deg + (end_deg - start_deg) * (i / segments))
        pts.append((cx + math.cos(a) * rx, cy + math.sin(a) * ry))
    return pts


def _heart_points(cx: float, cy: float, rx: float, ry: float, segments: int = 48) -> list[tuple[float, float]]:
    pts: list[tuple[float, float]] = []
    for i in range(segments + 1):
        t = (math.tau * i) / segments
        hx = 16.0 * (math.sin(t) ** 3)
        hy = -(13.0 * math.cos(t) - 5.0 * math.cos(2 * t) - 2.0 * math.cos(3 * t) - math.cos(4 * t))
        pts.append((cx + (hx / 16.0) * rx, cy + (hy / 16.0) * ry))
    return pts


def _star_points(cx: float, cy: float, rx: float, ry: float, points_count: int = 5) -> list[tuple[float, float]]:
    pts: list[tuple[float, float]] = []
    total = points_count * 2
    for i in range(total + 1):
        a = -math.pi / 2 + (math.tau * i) / total
        scale = 1.0 if i % 2 == 0 else 0.42
        pts.append((cx + math.cos(a) * rx * scale, cy + math.sin(a) * ry * scale))
    return pts


def build_strokes(
    shape: str,
    x: float = 500.0,
    y: float = 520.0,
    width: float = 220.0,
    height: float = 260.0,
    points: list[list[float]] | None = None,
) -> list[list[tuple[float, float]]]:
    """Return one or more normalized (0-1000) stroke paths for a shape or preset."""
    kind = shape.strip().lower()
    rx = max(10.0, float(width) / 2.0)
    ry = max(10.0, float(height) / 2.0)
    cx, cy = float(x), float(y)

    if kind in ("polyline", "freehand", "stroke") and points:
        stroke = [(float(p[0]), float(p[1])) for p in points if len(p) >= 2]
        return [stroke] if len(stroke) >= 2 else []

    if kind in ("circle", "ellipse", "oval"):
        return [_circle_points(cx, cy, rx, ry)]

    if kind in ("rectangle", "rect", "square", "box"):
        l, r, t, b = cx - rx, cx + rx, cy - ry, cy + ry
        return [[(l, t), (r, t), (r, b), (l, b), (l, t)]]

    if kind == "triangle":
        return [[(cx, cy - ry), (cx + rx, cy + ry), (cx - rx, cy + ry), (cx, cy - ry)]]

    if kind == "star":
        return [_star_points(cx, cy, rx, ry)]

    if kind == "heart":
        return [_heart_points(cx, cy, rx, ry)]

    if kind == "line":
        return [[(cx - rx, cy - ry), (cx + rx, cy + ry)]]

    if kind == "smiley":
        head = _circle_points(cx, cy, rx, ry)
        left_eye = _circle_points(cx - rx * 0.35, cy - ry * 0.25, rx * 0.1, ry * 0.12, segments=14)
        right_eye = _circle_points(cx + rx * 0.35, cy - ry * 0.25, rx * 0.1, ry * 0.12, segments=14)
        smile = _arc_points(cx, cy + ry * 0.08, rx * 0.52, ry * 0.42, 20, 160, segments=20)
        return [head, left_eye, right_eye, smile]

    if kind == "house":
        l, r, t, b = cx - rx, cx + rx, cy - ry * 0.2, cy + ry
        roof = [(l - rx * 0.12, t), (cx, cy - ry), (r + rx * 0.12, t), (l - rx * 0.12, t)]
        walls = [(l, t), (r, t), (r, b), (l, b), (l, t)]
        door = [(cx - rx * 0.2, b), (cx - rx * 0.2, b - ry * 0.55), (cx + rx * 0.2, b - ry * 0.55), (cx + rx * 0.2, b)]
        return [walls, roof, door]

    if kind == "sun":
        rays: list[list[tuple[float, float]]] = [_circle_points(cx, cy, rx * 0.5, ry * 0.5, segments=28)]
        for i in range(8):
            a = (math.tau * i) / 8
            rays.append(
                [
                    (cx + math.cos(a) * rx * 0.65, cy + math.sin(a) * ry * 0.65),
                    (cx + math.cos(a) * rx, cy + math.sin(a) * ry),
                ]
            )
        return rays

    if kind == "stick_figure":
        head = _circle_points(cx, cy - ry * 0.65, rx * 0.28, ry * 0.28, segments=20)
        body = [(cx, cy - ry * 0.37), (cx, cy + ry * 0.35)]
        arms = [(cx - rx * 0.65, cy - ry * 0.05), (cx, cy - ry * 0.22), (cx + rx * 0.65, cy - ry * 0.05)]
        legs = [(cx - rx * 0.45, cy + ry), (cx, cy + ry * 0.35), (cx + rx * 0.45, cy + ry)]
        return [head, body, arms, legs]

    return []


class CanvasDrawer:
    """Executes smooth multi-stroke mouse drags inside MS Paint, JS Paint, and any canvas app."""

    def __init__(self, executor: ActionExecutor) -> None:
        self.executor = executor

    def _stroke_drag(self, px_points: list[tuple[int, int]], step_delay: float) -> None:
        if len(px_points) < 2:
            return
        if sys.platform != "win32":
            return
        user32 = ctypes.windll.user32
        sx, sy = px_points[0]
        user32.SetCursorPos(sx, sy)
        if self.executor.on_cursor_move:
            nx, ny = self.executor._px_to_norm(sx, sy)
            self.executor.on_cursor_move(int(round(nx)), int(round(ny)), True)
        time.sleep(0.02)
        user32.mouse_event(0x0002, 0, 0, 0, 0)  # MOUSEEVENTF_LEFTDOWN
        try:
            for px, py in px_points[1:]:
                if self.executor.paused:
                    break
                self.executor._mark_acting(0.3)
                user32.SetCursorPos(px, py)
                if self.executor.on_cursor_move:
                    nx, ny = self.executor._px_to_norm(px, py)
                    self.executor.on_cursor_move(int(round(nx)), int(round(ny)), True)
                time.sleep(step_delay)
        finally:
            user32.mouse_event(0x0004, 0, 0, 0, 0)  # MOUSEEVENTF_LEFTUP

    def draw_shape(
        self,
        shape: str,
        x: float = 500.0,
        y: float = 540.0,
        width: float = 200.0,
        height: float = 260.0,
        points: list[Any] | None = None,
    ) -> dict[str, object]:
        """Draw a shape, preset ('smiley', 'house', 'sun', 'star', 'heart', 'stick_figure'), or freehand polyline."""
        self.executor._ensure_not_paused()
        strokes = build_strokes(shape, x=x, y=y, width=width, height=height, points=points)
        if not strokes:
            return {"ok": False, "error": f"Unknown shape or empty points: {shape}"}

        step_delay = 0.008 if self.executor.speed_mode == "lightning" else 0.015
        orig_pos: tuple[int, int] | None = None
        if sys.platform == "win32":
            pt = wintypes.POINT()
            ctypes.windll.user32.GetCursorPos(ctypes.byref(pt))
            orig_pos = (pt.x, pt.y)

        drawn_strokes = 0
        try:
            for stroke in strokes:
                if self.executor.paused:
                    break
                px_pts = [self.executor._to_px(nx, ny) for nx, ny in stroke]
                self._stroke_drag(px_pts, step_delay=step_delay)
                drawn_strokes += 1
                time.sleep(0.03)
        finally:
            if orig_pos is not None and sys.platform == "win32":
                ctypes.windll.user32.SetCursorPos(orig_pos[0], orig_pos[1])

        return {"ok": True, "shape": shape, "strokes_drawn": drawn_strokes}
