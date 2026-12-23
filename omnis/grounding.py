"""Precision visual grounding using gemini-3.5-flash-lite for exact UI element targeting."""

from __future__ import annotations

import asyncio
import json
import logging

from google import genai
from google.genai import types

from omnis.screen import AdaptiveScreenCapturer

logger = logging.getLogger("omnis.grounding")


class VisualGrounder:
    """Locates exact 0-1000 (x, y) coordinates of a described UI element on the current screen."""

    def __init__(
        self,
        api_key: str,
        screen: AdaptiveScreenCapturer,
        model: str = "gemini-3.5-flash-lite",
    ) -> None:
        self.api_key = api_key
        self.screen = screen
        self.model = model
        self._client = genai.Client(api_key=api_key) if api_key else None

    def _locate_sync(self, frame_bytes: bytes, target: str) -> tuple[float, float] | None:
        if self._client is None:
            return None
        resp = self._client.models.generate_content(
            model=self.model,
            contents=[
                types.Part.from_bytes(data=frame_bytes, mime_type="image/jpeg"),
                (
                    'Return ONLY JSON {"x": int, "y": int} (0-1000 normalized) '
                    f"for the exact center of: {target}"
                ),
            ],
            config=types.GenerateContentConfig(
                temperature=0.0,
                response_mime_type="application/json",
                thinking_config=types.ThinkingConfig(thinking_level="MINIMAL"),
            ),
        )
        raw = (resp.text or "").strip()
        data = json.loads(raw)
        if isinstance(data, list) and data:
            data = data[0]
        x = float(data["x"])
        y = float(data["y"])
        if 0.0 <= x <= 1000.0 and 0.0 <= y <= 1000.0:
            return x, y
        return None

    async def locate(self, target: str, timeout_sec: float = 4.5) -> tuple[float, float] | None:
        """Capture current screen and return pinpoint (x, y) for `target`, or None on fallback."""
        if self._client is None or not target.strip():
            return None
        try:
            frame_bytes, _ = await asyncio.to_thread(self.screen.capture_jpeg)
            return await asyncio.wait_for(
                asyncio.to_thread(self._locate_sync, frame_bytes, target.strip()),
                timeout=timeout_sec,
            )
        except Exception as exc:
            logger.debug("Visual grounding fallback for '%s': %s", target, exc)
            return None
