"""Phase 2 unit tests for OMNIS: direct file mastery, browser tabs, WhatsApp Web, and email drafting."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock

import pytest

from omnis import file_ops
from omnis.browser import BrowserController
from omnis.executor import ActionExecutor
from omnis.latency import LatencyTracker
from omnis.tools import ToolDispatcher


def test_file_ops_crud_search_organize_and_delete_guard(tmp_path: Path) -> None:
    folder = tmp_path / "demo"
    assert file_ops.create_folder(str(folder))["ok"] is True

    f1 = folder / "photo.png"
    f2 = folder / "notes.txt"
    f3 = folder / "clip.mp4"
    f1.write_bytes(b"png")
    f2.write_text("hello", encoding="utf-8")
    f3.write_bytes(b"mp4")

    listed = file_ops.list_dir(str(folder))
    assert listed["ok"] is True and listed["total_files"] == 3

    copied = file_ops.copy_item(str(f2), str(folder / "notes_copy.txt"))
    assert copied["ok"] is True and (folder / "notes_copy.txt").exists()

    renamed = file_ops.rename_item(str(folder / "notes_copy.txt"), "notes_v2.txt")
    assert renamed["ok"] is True and (folder / "notes_v2.txt").exists()

    found = file_ops.search_files("notes_v2", root=str(tmp_path))
    assert found["ok"] is True and len(found["matches"]) == 1  # type: ignore[arg-type]

    org = file_ops.organize_folder(str(folder))
    assert org["ok"] is True
    assert (folder / "Images" / "photo.png").exists()
    assert (folder / "Documents" / "notes.txt").exists()
    assert (folder / "Videos" / "clip.mp4").exists()

    # Delete guardrail: must block when confirm=False
    blocked = file_ops.delete_item(str(folder / "Documents" / "notes.txt"), confirm=False)
    assert blocked["ok"] is False and blocked["requires_confirmation"] is True
    assert (folder / "Documents" / "notes.txt").exists()

    # Delete succeeds only when confirm=True
    deleted = file_ops.delete_item(str(folder / "Documents" / "notes.txt"), confirm=True)
    assert deleted["ok"] is True
    assert not (folder / "Documents" / "notes.txt").exists()


def test_browser_tabs_and_whatsapp_guardrails(monkeypatch: pytest.MonkeyPatch) -> None:
    ex = ActionExecutor(speed_mode="lightning")
    browser = BrowserController(ex)

    monkeypatch.setattr(
        browser,
        "_cdp_get",
        lambda ep: (
            [{"id": "t1", "type": "page", "title": "WhatsApp", "url": "https://web.whatsapp.com"}]
            if ep == "/json"
            else {}
        ),
    )
    monkeypatch.setattr(ex, "focus_window", lambda q: {"ok": True, "focused": "Chrome"})
    monkeypatch.setattr("omnis.browser.pyautogui.hotkey", MagicMock())
    monkeypatch.setattr("omnis.browser.pyautogui.write", MagicMock())
    monkeypatch.setattr("omnis.browser.pyautogui.press", MagicMock())
    monkeypatch.setattr("omnis.browser.time.sleep", lambda _: None)

    tabs = browser.list_browser_tabs()
    assert tabs["ok"] is True and tabs["source"] == "cdp"
    assert tabs["tabs"][0]["title"] == "WhatsApp"  # type: ignore[index]

    switched = browser.switch_browser_tab("WhatsApp")
    assert switched["ok"] is True and switched["method"] == "cdp"

    draft = browser.whatsapp_draft_message("Rahul", "10 min late aa raha hu")
    assert draft["ok"] is True and draft["requires_confirmation"] is True

    # Sending without confirm=True must be blocked
    blocked_send = browser.whatsapp_send_confirmed(confirm=False)
    assert blocked_send["ok"] is False and blocked_send["requires_confirmation"] is True

    sent = browser.whatsapp_send_confirmed(confirm=True)
    assert sent["ok"] is True and sent["sent"] is True


def test_draft_email_and_web_search(monkeypatch: pytest.MonkeyPatch) -> None:
    ex = ActionExecutor(speed_mode="lightning")
    browser = BrowserController(ex)
    open_mock = MagicMock(return_value=True)
    monkeypatch.setattr("omnis.browser.webbrowser.open", open_mock)
    monkeypatch.setattr(ex, "open_url", lambda url: {"ok": True, "url": url})

    email_res = browser.draft_email("rahul@example.com", "Meeting", "Running 10 mins late.")
    assert email_res["ok"] is True and email_res["requires_confirmation"] is True
    assert "mailto:rahul%40example.com" in open_mock.call_args.args[0]

    search_res = browser.web_search("latest gemini api")
    assert search_res["ok"] is True
    assert "latest+gemini+api" in str(search_res["url"])

    monkeypatch.setattr(browser, "_focus_browser_window", lambda: True)
    monkeypatch.setattr("omnis.browser.pyautogui.hotkey", MagicMock())
    monkeypatch.setattr("omnis.browser.pyautogui.write", MagicMock())
    monkeypatch.setattr("omnis.browser.pyautogui.press", MagicMock())
    monkeypatch.setattr("omnis.browser.time.sleep", lambda _: None)
    yt_res = browser.youtube_search("tmkoc")
    assert yt_res["ok"] is True and yt_res["method"] == "current_tab"
    assert "youtube.com/results?search_query=tmkoc" in str(yt_res["url"])


@pytest.mark.asyncio
async def test_phase2_tool_dispatcher_routing(tmp_path: Path) -> None:
    ex = ActionExecutor(speed_mode="lightning")
    dispatcher = ToolDispatcher(
        executor=ex,
        overlay_bridge=MagicMock(),
        latency=LatencyTracker(),
    )
    target_dir = tmp_path / "new_folder"
    res = await dispatcher.execute("create_folder", {"path": str(target_dir)})
    assert res["ok"] is True and target_dir.exists()
