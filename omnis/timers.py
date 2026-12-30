"""Background timer manager for OMNIS with on-screen + tray notification alerts."""

from __future__ import annotations

import threading
import time
import uuid
from dataclasses import dataclass
from typing import Callable


@dataclass
class ActiveTimer:
    """Represents a running countdown timer."""

    timer_id: str
    label: str
    total_seconds: float
    ends_at: float
    handle: threading.Timer


class TimerManager:
    """Manages non-blocking countdown timers that notify visually (no speaker audio needed)."""

    def __init__(self, on_fire: Callable[[str, float], None] | None = None) -> None:
        self._on_fire = on_fire
        self._timers: dict[str, ActiveTimer] = {}
        self._lock = threading.Lock()

    def set_timer(
        self,
        minutes: float = 0.0,
        seconds: float = 0.0,
        hours: float = 0.0,
        label: str = "Timer",
    ) -> dict[str, object]:
        """Start a countdown timer in the background."""
        total = max(0.0, float(hours) * 3600.0 + float(minutes) * 60.0 + float(seconds))
        if total <= 0.0:
            return {"ok": False, "error": "Timer duration must be greater than 0 seconds."}

        clean_label = (label or "Timer").strip()
        timer_id = f"tmr_{uuid.uuid4().hex[:6]}"
        ends_at = time.time() + total

        def _fire() -> None:
            with self._lock:
                self._timers.pop(timer_id, None)
            if self._on_fire is not None:
                self._on_fire(clean_label, total)

        handle = threading.Timer(total, _fire)
        handle.daemon = True
        with self._lock:
            self._timers[timer_id] = ActiveTimer(
                timer_id=timer_id,
                label=clean_label,
                total_seconds=total,
                ends_at=ends_at,
                handle=handle,
            )
        handle.start()
        return {
            "ok": True,
            "timer_id": timer_id,
            "label": clean_label,
            "duration_seconds": round(total, 1),
            "message": f"Timer '{clean_label}' started for {self._format_duration(total)}.",
        }

    def list_timers(self) -> dict[str, object]:
        """Return currently running timers with remaining seconds."""
        now = time.time()
        with self._lock:
            items = [
                {
                    "timer_id": t.timer_id,
                    "label": t.label,
                    "remaining_seconds": max(0, int(round(t.ends_at - now))),
                }
                for t in self._timers.values()
            ]
        return {"ok": True, "timers": items, "count": len(items)}

    def cancel_timer(self, label: str | None = None) -> dict[str, object]:
        """Cancel matching timer(s) by label, or all timers if label is omitted."""
        target = (label or "").strip().lower()
        cancelled: list[str] = []
        with self._lock:
            for tid in list(self._timers.keys()):
                t = self._timers[tid]
                if not target or target in t.label.lower() or target == tid.lower():
                    t.handle.cancel()
                    del self._timers[tid]
                    cancelled.append(t.label)
        return {"ok": True, "cancelled": cancelled, "count": len(cancelled)}

    def cancel_all(self) -> None:
        """Cancel all active timers cleanly on shutdown."""
        self.cancel_timer(None)

    @staticmethod
    def _format_duration(seconds: float) -> str:
        secs = int(round(seconds))
        h, rem = divmod(secs, 3600)
        m, s = divmod(rem, 60)
        parts: list[str] = []
        if h:
            parts.append(f"{h}h")
        if m:
            parts.append(f"{m}m")
        if s or not parts:
            parts.append(f"{s}s")
        return " ".join(parts)
