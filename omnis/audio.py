"""Microphone-only audio capture for OMNIS (zero speaker output)."""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Any, Callable

import numpy as np
import sounddevice as sd

logger = logging.getLogger("omnis.audio")

SAMPLE_RATE = 16000
CHANNELS = 1
DTYPE = "int16"
BLOCKSIZE = 320  # 20ms ultra-low-latency chunks at 16kHz


class MicStream:
    """Captures 16kHz mono PCM audio from the microphone without opening any output device."""

    def __init__(
        self,
        loop: asyncio.AbstractEventLoop,
        queue: asyncio.Queue[bytes],
        on_level: Callable[[float], None] | None = None,
    ) -> None:
        self._loop = loop
        self._queue = queue
        self._on_level = on_level
        self._last_level_emit: float = 0.0
        self._stream: sd.RawInputStream | None = None
        self.muted: bool = False

    def _callback(self, indata: Any, frames: int, time_info: Any, status: sd.CallbackFlags) -> None:
        if status:
            logger.debug("Audio input status: %s", status)
        if self.muted:
            return
        chunk = bytes(indata)
        if self._on_level is not None:
            now = time.monotonic()
            if now - self._last_level_emit >= 0.06:
                self._last_level_emit = now
                samples = np.frombuffer(chunk, dtype=np.int16)
                if samples.size > 0:
                    rms = float(np.sqrt(np.mean(samples.astype(np.float32) ** 2)))
                    level = min(1.0, rms / 4000.0)
                    self._on_level(level)
        if not self._loop.is_closed():
            self._loop.call_soon_threadsafe(self._enqueue_nowait, chunk)

    def _enqueue_nowait(self, chunk: bytes) -> None:
        if self._queue.full():
            try:
                self._queue.get_nowait()
            except asyncio.QueueEmpty:
                pass
        try:
            self._queue.put_nowait(chunk)
        except asyncio.QueueFull:
            pass

    def start(self) -> None:
        """Start capturing microphone audio."""
        if self._stream is not None:
            return
        self._stream = sd.RawInputStream(
            samplerate=SAMPLE_RATE,
            blocksize=BLOCKSIZE,
            channels=CHANNELS,
            dtype=DTYPE,
            callback=self._callback,
        )
        self._stream.start()
        logger.info("Microphone stream started (16kHz mono PCM, silent output mode).")

    def stop(self) -> None:
        """Stop and close the microphone stream."""
        if self._stream is not None:
            try:
                self._stream.stop()
                self._stream.close()
            except Exception as exc:
                logger.debug("Error closing mic stream: %s", exc)
            finally:
                self._stream = None

    def set_muted(self, muted: bool) -> None:
        """Mute or unmute microphone forwarding."""
        self.muted = muted
