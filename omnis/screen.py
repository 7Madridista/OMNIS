"""Adaptive high-speed screen capture using mss and Pillow."""

from __future__ import annotations

import asyncio
import io
import threading
import time
from typing import Callable

import mss
import numpy as np
from PIL import Image, ImageDraw

from omnis.privacy import PrivacyGuard


class AdaptiveScreenCapturer:
    """Captures downscaled JPEG frames at adaptive FPS (idle vs motion/action burst)."""

    def __init__(
        self,
        base_fps: float = 1.0,
        burst_fps: float = 2.5,
        jpeg_quality: int = 65,
        max_width: int = 1280,
        monitor_index: int = 1,
        privacy_guard: PrivacyGuard | None = None,
        get_active_title: Callable[[], str] | None = None,
        on_privacy_state: Callable[[bool, str], None] | None = None,
        draw_coord_grid: bool = True,
    ) -> None:
        self.base_fps = max(0.2, base_fps)
        self.burst_fps = max(self.base_fps, burst_fps)
        self.jpeg_quality = max(20, min(95, jpeg_quality))
        self.max_width = max(320, max_width)
        self.monitor_index = monitor_index
        self.privacy_guard = privacy_guard
        self.get_active_title = get_active_title
        self.on_privacy_state = on_privacy_state
        self.draw_coord_grid = draw_coord_grid
        self._last_privacy_blocked: bool = False
        self._burst_until: float = 0.0
        self._prev_thumb: np.ndarray | None = None
        self._grid_cache: dict[tuple[int, int], Image.Image] = {}
        self._tls = threading.local()

    def trigger_burst(self, duration_sec: float = 2.0) -> None:
        """Temporarily bump capture FPS during AI actions or user interaction."""
        self._burst_until = max(self._burst_until, time.monotonic() + duration_sec)

    def _compute_motion(self, img: Image.Image) -> bool:
        """Detect significant screen change using a tiny 64x36 grayscale thumbnail."""
        thumb = np.asarray(img.resize((64, 36)).convert("L"), dtype=np.int16)
        if self._prev_thumb is None:
            self._prev_thumb = thumb
            return True
        diff = float(np.mean(np.abs(thumb - self._prev_thumb)))
        self._prev_thumb = thumb
        return diff > 2.5

    def capture_jpeg(self) -> tuple[bytes, bool]:
        """Capture a single downscaled JPEG frame and return (bytes, motion_detected)."""
        sct = getattr(self._tls, "sct", None)
        if sct is None:
            sct = mss.MSS()
            self._tls.sct = sct
        monitors = sct.monitors
        idx = self.monitor_index if self.monitor_index < len(monitors) else 0
        raw = sct.grab(monitors[idx])
        img = Image.frombytes("RGB", raw.size, raw.bgra, "raw", "BGRX")

        if img.width > self.max_width:
            ratio = self.max_width / float(img.width)
            new_size = (self.max_width, max(1, int(img.height * ratio)))
            img = img.resize(new_size, Image.Resampling.BILINEAR)

        motion = self._compute_motion(img)
        if motion:
            self.trigger_burst(1.5)

        if self.draw_coord_grid:
            self._overlay_coord_grid(img)

        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=self.jpeg_quality, optimize=False)
        return buf.getvalue(), motion

    def _get_grid_overlay(self, w: int, h: int) -> Image.Image:
        """Cache the RGBA 0-1000 coordinate grid per resolution to avoid redrawing every frame."""
        cached = self._grid_cache.get((w, h))
        if cached is not None:
            return cached
        overlay = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        draw = ImageDraw.Draw(overlay)
        line_color = (56, 189, 248, 45)
        badge_bg = (15, 23, 42, 165)
        text_color = (125, 211, 252, 220)

        for v in range(100, 1000, 100):
            px = int((v / 1000.0) * w)
            py = int((v / 1000.0) * h)
            draw.line([(px, 0), (px, h)], fill=line_color, width=1)
            draw.line([(0, py), (w, py)], fill=line_color, width=1)
            draw.rectangle([px + 2, 2, px + 28, 15], fill=badge_bg)
            draw.text((px + 4, 3), str(v), fill=text_color)
            draw.rectangle([2, py + 2, 28, py + 15], fill=badge_bg)
            draw.text((4, py + 3), str(v), fill=text_color)

        self._grid_cache[(w, h)] = overlay
        return overlay

    def _overlay_coord_grid(self, img: Image.Image) -> None:
        """Composite the cached subtle 0-1000 reference grid onto the outgoing frame."""
        w, h = img.size
        overlay = self._get_grid_overlay(w, h)
        composited = Image.alpha_composite(img.convert("RGBA"), overlay).convert("RGB")
        img.paste(composited)

    def current_interval(self) -> float:
        """Return sleep interval in seconds based on whether burst mode is active."""
        fps = self.burst_fps if time.monotonic() < self._burst_until else self.base_fps
        return 1.0 / fps

    async def stream_frames(
        self,
        on_frame: Callable[[bytes], asyncio.Future | object],
        stop_event: asyncio.Event,
    ) -> None:
        """Continuously capture and emit JPEG frames without blocking the event loop."""
        while not stop_event.is_set():
            t0 = time.monotonic()
            blocked = False
            reason = ""
            if self.privacy_guard is not None:
                title = self.get_active_title() if self.get_active_title else ""
                blocked, reason = self.privacy_guard.check_window_title(title)

            if blocked != self._last_privacy_blocked:
                self._last_privacy_blocked = blocked
                if self.on_privacy_state:
                    self.on_privacy_state(blocked, reason)

            if not blocked:
                frame_bytes, _ = await asyncio.to_thread(self.capture_jpeg)
                result = on_frame(frame_bytes)
                if asyncio.iscoroutine(result):
                    await result

            elapsed = time.monotonic() - t0
            sleep_for = max(0.05, self.current_interval() - elapsed)
            try:
                await asyncio.wait_for(stop_event.wait(), timeout=sleep_for)
            except asyncio.TimeoutError:
                pass
