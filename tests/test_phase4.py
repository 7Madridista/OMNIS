"""Phase 4 tests: latency stats, cached grid overlay, benchmark suite, and Hinglish workflows."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock

import pytest

from omnis import file_ops
from omnis.benchmark import run_benchmarks
from omnis.browser import BrowserController
from omnis.config import OmnisConfig
from omnis.executor import ActionExecutor
from omnis.latency import LatencyTracker
from omnis.screen import AdaptiveScreenCapturer


def test_latency_tracker_summary() -> None:
    t = LatencyTracker()
    assert t.summary()["count"] == 0
    t.mark_input_received("voice")
    t.mark_first_action("open_url")
    t.mark_input_received("text")
    t.mark_first_action("show_message")
    s = t.summary()
    assert s["count"] == 2
    assert float(s["min_ms"]) <= float(s["avg_ms"]) <= float(s["max_ms"])


def test_screen_grid_overlay_is_cached() -> None:
    cap = AdaptiveScreenCapturer(max_width=640, jpeg_quality=60, draw_coord_grid=True)
    cap.capture_jpeg()
    first_cache_size = len(cap._grid_cache)
    cap.capture_jpeg()
    assert first_cache_size == 1
    assert len(cap._grid_cache) == 1


def test_hinglish_workflows_end_to_end(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    cfg = OmnisConfig(response_language="hinglish", typing_language="auto", speed_mode="lightning")
    assert "ROMANIZED HINGLISH" in cfg.build_system_instruction()

    # 1. Desktop organize workflow
    desk = tmp_path / "Desktop"
    desk.mkdir()
    (desk / "report.pdf").write_bytes(b"pdf")
    (desk / "pic.jpg").write_bytes(b"jpg")
    org = file_ops.organize_folder(str(desk))
    assert org["total_moved"] == 2
    assert (desk / "Documents" / "report.pdf").exists()
    assert (desk / "Images" / "pic.jpg").exists()

    # 2. WhatsApp Web draft -> confirm guardrail -> send workflow
    ex = ActionExecutor(speed_mode="lightning")
    browser = BrowserController(ex)
    monkeypatch.setattr(browser, "switch_browser_tab", lambda q: {"ok": True, "switched_to": "WhatsApp"})
    monkeypatch.setattr("omnis.browser.pyautogui.hotkey", MagicMock())
    monkeypatch.setattr("omnis.browser.pyautogui.write", MagicMock())
    monkeypatch.setattr("omnis.browser.pyautogui.press", MagicMock())
    monkeypatch.setattr("omnis.browser.time.sleep", lambda _: None)

    draft = browser.whatsapp_draft_message("Rahul", "10 min late aa raha hu")
    assert draft["drafted"] is True and draft["requires_confirmation"] is True
    assert browser.whatsapp_send_confirmed(confirm=False)["ok"] is False
    assert browser.whatsapp_send_confirmed(confirm=True)["sent"] is True

    # 3. Cross-tab web search & email draft workflow
    monkeypatch.setattr(ex, "open_url", lambda url: {"ok": True, "url": url})
    monkeypatch.setattr("omnis.browser.webbrowser.open", MagicMock(return_value=True))
    assert browser.web_search("gemini live api")["ok"] is True
    assert browser.draft_email("team@example.com", "Update", "Kaam ho gaya.")["requires_confirmation"] is True


def test_benchmark_runner_produces_stats() -> None:
    results = run_benchmarks(iterations=2)
    assert "screen_capture_raw" in results
    assert "screen_capture_cached_grid" in results
    assert "file_organize_and_search" in results
    assert "tool_dispatch_show_message" in results
    for stats in results.values():
        assert stats["avg_ms"] >= 0.0


def test_media_settings_and_maps_helpers(monkeypatch: pytest.MonkeyPatch) -> None:
    ex = ActionExecutor(speed_mode="lightning")
    assert ex.media_control("invalid")["ok"] is False

    startfile_mock = MagicMock()
    monkeypatch.setattr("omnis.executor.os.startfile", startfile_mock, raising=False)
    res_set = ex.open_settings_page("wifi")
    assert res_set["ok"] is True and res_set["uri"] == "ms-settings:network-wifi"
    startfile_mock.assert_called_once_with("ms-settings:network-wifi")

    monkeypatch.setattr(ex, "open_url", lambda url: {"ok": True, "url": url})
    res_map = ex.maps_directions("India Gate Delhi")
    assert res_map["ok"] is True
    assert "google.com/maps/search" in str(res_map["url"])
    assert "India+Gate+Delhi" in str(res_map["url"])

