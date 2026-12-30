"""Latency tracking utilities for OMNIS."""

from __future__ import annotations

import logging
import time
from collections import deque
from dataclasses import dataclass

logger = logging.getLogger("omnis.latency")


@dataclass
class LatencySample:
    """Single end-to-end reaction time measurement."""

    label: str
    elapsed_ms: float
    timestamp: float


class LatencyTracker:
    """Tracks reaction latency from command/speech receipt to first executed action."""

    def __init__(self, max_samples: int = 100) -> None:
        self._turn_start: float | None = None
        self._turn_label: str = ""
        self._first_action_recorded: bool = False
        self.samples: deque[LatencySample] = deque(maxlen=max_samples)

    def mark_input_received(self, label: str = "command") -> None:
        """Mark the timestamp when user voice/text input was received."""
        self._turn_start = time.perf_counter()
        self._turn_label = label
        self._first_action_recorded = False

    def mark_first_action(self, action_name: str) -> float | None:
        """Record elapsed ms for the first action after input; returns ms or None if already recorded."""
        if self._turn_start is None or self._first_action_recorded:
            return None
        elapsed_ms = (time.perf_counter() - self._turn_start) * 1000.0
        self._first_action_recorded = True
        sample = LatencySample(
            label=f"{self._turn_label}->{action_name}",
            elapsed_ms=elapsed_ms,
            timestamp=time.time(),
        )
        self.samples.append(sample)
        logger.info("Latency [%s]: %.1f ms", sample.label, elapsed_ms)
        return elapsed_ms

    @property
    def last_ms(self) -> float | None:
        """Return the most recent measured latency in milliseconds."""
        return self.samples[-1].elapsed_ms if self.samples else None

    def summary(self) -> dict[str, float | int]:
        """Return aggregate latency statistics (count, min_ms, avg_ms, max_ms, last_ms)."""
        if not self.samples:
            return {"count": 0, "min_ms": 0.0, "avg_ms": 0.0, "max_ms": 0.0, "last_ms": 0.0}
        values = [s.elapsed_ms for s in self.samples]
        return {
            "count": len(values),
            "min_ms": round(min(values), 2),
            "avg_ms": round(sum(values) / len(values), 2),
            "max_ms": round(max(values), 2),
            "last_ms": round(values[-1], 2),
        }
