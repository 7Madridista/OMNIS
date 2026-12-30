"""Phase 4 latency benchmark suite for OMNIS local subsystems."""

from __future__ import annotations

import asyncio
import tempfile
import time
from pathlib import Path
from unittest.mock import MagicMock

from omnis import file_ops
from omnis.executor import ActionExecutor
from omnis.latency import LatencyTracker
from omnis.screen import AdaptiveScreenCapturer
from omnis.tools import ToolDispatcher


def _time_fn(fn: object, iterations: int = 5) -> dict[str, float]:
    samples: list[float] = []
    for _ in range(iterations):
        t0 = time.perf_counter()
        fn()  # type: ignore[operator]
        samples.append((time.perf_counter() - t0) * 1000.0)
    return {
        "min_ms": round(min(samples), 2),
        "avg_ms": round(sum(samples) / len(samples), 2),
        "max_ms": round(max(samples), 2),
    }


def run_benchmarks(iterations: int = 5) -> dict[str, dict[str, float]]:
    """Run safe local latency benchmarks without modifying any user files."""
    results: dict[str, dict[str, float]] = {}

    cap_grid = AdaptiveScreenCapturer(max_width=1280, jpeg_quality=65, draw_coord_grid=True)
    cap_raw = AdaptiveScreenCapturer(max_width=1280, jpeg_quality=65, draw_coord_grid=False)
    # Warm up thread-local mss handle & grid cache
    cap_grid.capture_jpeg()
    cap_raw.capture_jpeg()

    results["screen_capture_raw"] = _time_fn(cap_raw.capture_jpeg, iterations=iterations)
    results["screen_capture_cached_grid"] = _time_fn(cap_grid.capture_jpeg, iterations=iterations)

    ex = ActionExecutor(speed_mode="lightning")
    results["screen_bounds_dpi"] = _time_fn(ex.screen_bounds, iterations=iterations)
    results["list_open_windows"] = _time_fn(ex.list_open_windows, iterations=iterations)

    def _bench_file_ops() -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name, content in (("a.png", b"x"), ("b.txt", b"y"), ("c.mp4", b"z")):
                (root / name).write_bytes(content)
            file_ops.organize_folder(str(root))
            file_ops.search_files("b.txt", root=str(root))

    results["file_organize_and_search"] = _time_fn(_bench_file_ops, iterations=iterations)

    tracker = LatencyTracker()
    dispatcher = ToolDispatcher(executor=ex, overlay_bridge=MagicMock(), latency=tracker)

    async def _bench_dispatch() -> None:
        for _ in range(iterations):
            tracker.mark_input_received("bench")
            await dispatcher.execute("show_message", {"text": "Benchmark OK"})

    asyncio.run(_bench_dispatch())
    summary = tracker.summary()
    results["tool_dispatch_show_message"] = {
        "min_ms": float(summary["min_ms"]),
        "avg_ms": float(summary["avg_ms"]),
        "max_ms": float(summary["max_ms"]),
    }
    return results


def main() -> None:
    print("=== OMNIS Phase 4 Local Latency Benchmark ===")
    print(f"{'Subsystem':<30} {'Min (ms)':>10} {'Avg (ms)':>10} {'Max (ms)':>10}")
    print("-" * 64)
    for name, stats in run_benchmarks().items():
        print(f"{name:<30} {stats['min_ms']:>10.2f} {stats['avg_ms']:>10.2f} {stats['max_ms']:>10.2f}")


if __name__ == "__main__":
    main()
