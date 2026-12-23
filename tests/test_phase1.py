"""Phase 1 unit tests for OMNIS."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from omnis.config import OmnisConfig
from omnis.executor import ActionExecutor, is_desktop_focused, normalized_to_screen
from omnis.latency import LatencyTracker
from omnis.live_client import OmnisLiveClient
from omnis.privacy import PrivacyGuard
from omnis.screen import AdaptiveScreenCapturer
from omnis.tools import ToolDispatcher, get_live_tools


def test_config_system_instruction_english_and_hinglish() -> None:
    cfg = OmnisConfig(response_language="english", typing_language="auto")
    inst_en = cfg.build_system_instruction()
    assert "SILENT VISUAL-FIRST MODE" in inst_en
    assert "show_message" in inst_en
    assert "natural English" in inst_en

    cfg.response_language = "hinglish"
    inst_hi = cfg.build_system_instruction()
    assert "ROMANIZED HINGLISH" in inst_hi
    assert "NEVER use Devanagari" in inst_hi


def test_normalized_to_screen_mapping() -> None:
    assert normalized_to_screen(0, 0, 1920, 1080) == (0, 0)
    assert normalized_to_screen(1000, 1000, 1920, 1080) == (1919, 1079)
    assert normalized_to_screen(500, 500, 1001, 1001) == (500, 500)
    # Out-of-bounds clamping
    assert normalized_to_screen(-50, 1500, 1920, 1080) == (0, 1079)


def test_executor_speed_modes_and_pause() -> None:
    ex = ActionExecutor(speed_mode="lightning")
    assert ex.speed_mode == "lightning"
    ex.apply_speed_mode("smooth")
    assert ex.speed_mode == "smooth"
    ex.paused = True
    with pytest.raises(RuntimeError, match="paused"):
        ex.move_cursor(100, 100)


def test_latency_tracker() -> None:
    tracker = LatencyTracker()
    tracker.mark_input_received("voice")
    ms = tracker.mark_first_action("click_at")
    assert ms is not None and ms >= 0.0
    # Second action in same turn does not overwrite first action latency
    assert tracker.mark_first_action("type_text") is None
    assert tracker.last_ms == ms


def test_adaptive_screen_capturer_jpeg() -> None:
    cap = AdaptiveScreenCapturer(base_fps=1.0, burst_fps=4.0, max_width=640)
    jpeg_bytes, _ = cap.capture_jpeg()
    assert jpeg_bytes[:2] == b"\xff\xd8"  # Valid JPEG SOI marker
    cap.trigger_burst(2.0)
    assert cap.current_interval() == pytest.approx(0.25)


@pytest.mark.asyncio
async def test_tool_dispatcher_show_message_and_latency() -> None:
    bridge = MagicMock()
    executor = ActionExecutor(speed_mode="lightning")
    latency = LatencyTracker()
    latency.mark_input_received("text")
    dispatcher = ToolDispatcher(executor=executor, overlay_bridge=bridge, latency=latency)

    res = await dispatcher.execute(
        "show_message",
        {"text": "Chrome khol diya!", "x": 500, "y": 200, "bg_color": "#111827"},
    )
    assert res == {"ok": True}
    bridge.show_message_sig.emit.assert_called_once_with(
        "Chrome khol diya!", 500, 200, 6.0, "#111827", "#FFFFFF"
    )
    assert latency.last_ms is not None


@pytest.mark.asyncio
async def test_live_client_discards_audio_and_emits_transcriptions() -> None:
    cfg = OmnisConfig(gemini_api_key="test-key", wake_word_enabled=False)
    dispatcher = MagicMock()
    dispatcher.execute = AsyncMock(return_value={"ok": True})
    screen = AdaptiveScreenCapturer()
    audio_q: asyncio.Queue[bytes] = asyncio.Queue()
    latency = LatencyTracker()

    in_tx: list[str] = []
    out_tx: list[str] = []
    client = OmnisLiveClient(
        config=cfg,
        dispatcher=dispatcher,
        screen=screen,
        audio_queue=audio_q,
        latency=latency,
        on_input_transcript=in_tx.append,
        on_output_transcript=out_tx.append,
    )

    fake_session = MagicMock()
    fake_session.send_tool_response = AsyncMock()

    # Simulate server response containing PCM audio (must be discarded), input/output transcripts, and a tool call
    fake_response = SimpleNamespace(
        server_content=SimpleNamespace(
            model_turn=SimpleNamespace(
                parts=[SimpleNamespace(inline_data=SimpleNamespace(data=b"\x00\x01\x02"), text=None)]
            ),
            input_transcription=SimpleNamespace(text="Chrome khol do"),
            output_transcription=SimpleNamespace(text="Opening Chrome"),
        ),
        tool_call=SimpleNamespace(
            function_calls=[
                SimpleNamespace(id="call_1", name="show_message", args={"text": "Opening Chrome"})
            ]
        ),
    )

    await client.handle_server_message(fake_session, fake_response)

    assert in_tx == ["Chrome khol do"]
    assert out_tx == ["Opening Chrome"]
    dispatcher.execute.assert_awaited_once_with("show_message", {"text": "Opening Chrome"})
    fake_session.send_tool_response.assert_awaited_once()
    assert len(get_live_tools()) == 1


def test_duplicate_action_guard_and_desktop_alt_f4_block(monkeypatch: pytest.MonkeyPatch) -> None:
    ex = ActionExecutor(speed_mode="lightning")
    delivered: list[tuple[int, int, str, int]] = []
    monkeypatch.setattr(
        ex,
        "_deliver_click",
        lambda px, py, button, clicks: delivered.append((px, py, button, clicks)),
    )
    monkeypatch.setattr("omnis.executor.time.sleep", lambda _: None)
    monkeypatch.setattr("omnis.executor.pyautogui.position", lambda: (0, 0))
    monkeypatch.setattr("omnis.executor.pyautogui.hotkey", MagicMock())

    first = ex.click_at(500, 500, clicks=2)
    second = ex.click_at(500, 500, clicks=2)
    assert first["ok"] is True
    assert "skipped" in second
    assert len(delivered) == 1

    assert is_desktop_focused("") is True
    assert is_desktop_focused("Program Manager") is True
    assert is_desktop_focused("File Explorer") is False

    monkeypatch.setattr("omnis.executor.is_desktop_focused", lambda: True)
    blocked = ex.press_hotkey(["alt", "f4"])
    assert blocked["ok"] is False
    assert "Blocked Alt+F4" in str(blocked["error"])


def test_open_url_and_type_text_idempotency(monkeypatch: pytest.MonkeyPatch) -> None:
    ex = ActionExecutor(speed_mode="lightning")
    open_mock = MagicMock(return_value=True)
    monkeypatch.setattr("omnis.executor.webbrowser.open_new_tab", open_mock)
    monkeypatch.setattr("omnis.executor.pyautogui.write", MagicMock())
    monkeypatch.setattr("omnis.executor.pyautogui.press", MagicMock())

    r1 = ex.open_url("youtube.com")
    r2 = ex.open_url("https://youtube.com/")
    assert r1["ok"] is True and r1["verified"] is True
    assert r2["ok"] is True and r2["already_opened"] is True
    open_mock.assert_called_once_with("https://youtube.com")

    t1 = ex.type_text("https://youtube.com", press_enter=True)
    t2 = ex.type_text("https://youtube.com", press_enter=True)
    assert t1["ok"] is True
    assert "skipped" in t2


def test_window_control_validation() -> None:
    ex = ActionExecutor(speed_mode="lightning")
    bad = ex.window_control("explode")
    assert bad["ok"] is False
    assert "Unsupported" in str(bad["error"])


def test_privacy_guard_and_list_windows() -> None:
    guard = PrivacyGuard()
    assert guard.check_window_title("YouTube - Google Chrome")[0] is False
    blocked, reason = guard.check_window_title("Bitwarden Password Manager")
    assert blocked is True
    assert "password" in reason.lower()

    guard.manual_shield = True
    assert guard.check_window_title("Notepad")[0] is True

    ex = ActionExecutor(speed_mode="lightning")
    res = ex.list_open_windows()
    assert res["ok"] is True
    assert isinstance(res["windows"], list)


def test_smooth_scroll_and_voice_speed(monkeypatch: pytest.MonkeyPatch) -> None:
    moves: list[tuple[int, int, bool]] = []
    ex = ActionExecutor(
        speed_mode="lightning",
        on_cursor_move=lambda x, y, v: moves.append((x, y, v)),
    )
    wheel_calls: list[int] = []
    monkeypatch.setattr(ex, "_wheel_step", lambda d: wheel_calls.append(d))
    monkeypatch.setattr("omnis.executor.time.sleep", lambda _: None)

    assert ex.set_scroll_speed("slow")["scroll_speed"] == "slow"
    res = ex.scroll_screen(clicks=2, direction="down")
    assert res["ok"] is True
    assert res["speed"] == "slow"
    assert len(moves) >= 1 and moves[-1][:2] == (500, 500)
    assert len(wheel_calls) > 5
    assert all(d < 0 for d in wheel_calls)

    bad = ex.set_scroll_speed("warp")
    assert bad["ok"] is False


def test_adjust_volume_validation() -> None:
    ex = ActionExecutor(speed_mode="lightning")
    bad = ex.adjust_volume("loud")
    assert bad["ok"] is False
    assert "Unsupported" in str(bad["error"])


@pytest.mark.asyncio
async def test_live_client_blocks_repeat_scroll_without_new_command() -> None:
    cfg = OmnisConfig(gemini_api_key="test-key", wake_word_enabled=False)
    dispatcher = MagicMock()
    dispatcher.execute = AsyncMock(return_value={"ok": True})
    client = OmnisLiveClient(
        config=cfg,
        dispatcher=dispatcher,
        screen=AdaptiveScreenCapturer(),
        audio_queue=asyncio.Queue(),
        latency=LatencyTracker(),
    )
    fake_session = MagicMock()
    fake_session.send_tool_response = AsyncMock()

    # User speaks once
    await client.handle_server_message(
        fake_session,
        SimpleNamespace(
            server_content=SimpleNamespace(
                model_turn=None,
                input_transcription=SimpleNamespace(text="scroll a little bit more"),
                output_transcription=None,
            ),
            tool_call=None,
        ),
    )

    scroll_msg = SimpleNamespace(
        server_content=None,
        tool_call=SimpleNamespace(
            function_calls=[SimpleNamespace(id="c1", name="scroll_screen", args={"direction": "down"})]
        ),
    )
    # First scroll executes; second scroll on same command is blocked
    await client.handle_server_message(fake_session, scroll_msg)
    await client.handle_server_message(fake_session, scroll_msg)
    assert dispatcher.execute.await_count == 1


def test_type_text_clear_existing(monkeypatch: pytest.MonkeyPatch) -> None:
    ex = ActionExecutor(speed_mode="lightning")
    hotkey_mock = MagicMock()
    press_mock = MagicMock()
    write_mock = MagicMock()
    monkeypatch.setattr("omnis.executor.pyautogui.hotkey", hotkey_mock)
    monkeypatch.setattr("omnis.executor.pyautogui.press", press_mock)
    monkeypatch.setattr("omnis.executor.pyautogui.write", write_mock)

    res = ex.type_text("new song", press_enter=True, clear_existing=True)
    assert res["ok"] is True and res["cleared"] is True
    hotkey_mock.assert_called_once_with("ctrl", "a")
    assert press_mock.call_args_list[0].args == ("backspace",)
    write_mock.assert_called_once_with("new song", interval=0.0)
    assert press_mock.call_args_list[1].args == ("enter",)


def test_smooth_custom_cursor_move_and_click(monkeypatch: pytest.MonkeyPatch) -> None:
    moves: list[tuple[int, int, bool]] = []
    clicks: list[tuple[int, int]] = []
    ex = ActionExecutor(
        speed_mode="lightning",
        on_cursor_move=lambda x, y, v: moves.append((x, y, v)),
        on_cursor_click=lambda x, y: clicks.append((x, y)),
    )
    monkeypatch.setattr("omnis.executor.pyautogui.position", lambda: (0, 0))
    os_click = MagicMock(side_effect=AssertionError("system cursor click"))
    os_move = MagicMock(side_effect=AssertionError("system cursor move"))
    monkeypatch.setattr("omnis.executor.pyautogui.click", os_click)
    monkeypatch.setattr("omnis.executor.pyautogui.moveTo", os_move)
    monkeypatch.setattr(ex, "_deliver_click", lambda px, py, button, clicks: None)
    monkeypatch.setattr("omnis.executor.time.sleep", lambda _: None)

    ex.click_at(500, 500)
    assert len(moves) >= 10
    assert len(clicks) == 1
    os_click.assert_not_called()
    os_move.assert_not_called()


@pytest.mark.asyncio
async def test_tool_dispatcher_set_text_size() -> None:
    bridge = MagicMock()
    dispatcher = ToolDispatcher(
        executor=ActionExecutor(speed_mode="lightning"),
        overlay_bridge=bridge,
        latency=LatencyTracker(),
    )
    res = await dispatcher.execute("set_text_size", {"action": "increase"})
    assert res == {"ok": True, "action": "increase"}
    bridge.set_text_size_sig.emit.assert_called_once_with("increase", None)


def test_open_app_direct_and_start_search(monkeypatch: pytest.MonkeyPatch) -> None:
    ex = ActionExecutor(speed_mode="lightning")
    popen_mock = MagicMock()
    monkeypatch.setattr("omnis.executor.subprocess.Popen", popen_mock)
    monkeypatch.setattr("omnis.executor.pyautogui.press", MagicMock())
    monkeypatch.setattr("omnis.executor.pyautogui.write", MagicMock())
    monkeypatch.setattr("omnis.executor.time.sleep", lambda _: None)

    r1 = ex.open_app("This PC")
    r2 = ex.open_app("this pc")
    assert r1["ok"] is True and r1["method"] == "direct"
    assert r2["ok"] is True and r2["already_opened"] is True
    popen_mock.assert_called_once_with(["explorer.exe", "shell:MyComputerFolder"])

    r3 = ex.open_app("Spotify")
    assert r3["ok"] is True and r3["method"] == "start_search"


@pytest.mark.asyncio
async def test_live_client_action_budget_and_turn_complete() -> None:
    cfg = OmnisConfig(gemini_api_key="test-key", wake_word_enabled=False)
    dispatcher = MagicMock()
    dispatcher.execute = AsyncMock(return_value={"ok": True})
    screen = AdaptiveScreenCapturer()
    monkeypatch_capture = MagicMock(return_value=(b"\xff\xd8\xff", False))
    screen.capture_jpeg = monkeypatch_capture  # type: ignore[method-assign]

    turn_done: list[bool] = []
    client = OmnisLiveClient(
        config=cfg,
        dispatcher=dispatcher,
        screen=screen,
        audio_queue=asyncio.Queue(),
        latency=LatencyTracker(),
        on_turn_complete=lambda: turn_done.append(True),
    )
    fake_session = MagicMock()
    fake_session.send_tool_response = AsyncMock()
    fake_session.send_realtime_input = AsyncMock()

    await client.handle_server_message(
        fake_session,
        SimpleNamespace(
            server_content=SimpleNamespace(
                model_turn=None,
                input_transcription=SimpleNamespace(text="open app and click"),
                output_transcription=None,
                turn_complete=False,
            ),
            tool_call=None,
        ),
    )

    # 3 distinct actions in one multi-step command -> all 3 execute!
    msg = SimpleNamespace(
        server_content=None,
        tool_call=SimpleNamespace(
            function_calls=[
                SimpleNamespace(id="1", name="open_path", args={"path": "Loki Season 1"}),
                SimpleNamespace(id="2", name="open_path", args={"path": "Loki Season 2"}),
                SimpleNamespace(id="3", name="open_path", args={"path": "Doraemon Movie"}),
            ]
        ),
    )
    await client.handle_server_message(fake_session, msg)
    assert dispatcher.execute.await_count == 3
    fake_session.send_realtime_input.assert_awaited()

    await client.handle_server_message(
        fake_session,
        SimpleNamespace(
            server_content=SimpleNamespace(
                model_turn=None,
                input_transcription=None,
                output_transcription=None,
                turn_complete=True,
            ),
            tool_call=None,
        ),
    )
    assert turn_done == [True]


def test_open_path_explorer_navigation(monkeypatch: pytest.MonkeyPatch) -> None:
    ex = ActionExecutor(speed_mode="lightning")
    hotkey_mock = MagicMock()
    write_mock = MagicMock()
    press_mock = MagicMock()
    monkeypatch.setattr("omnis.executor.get_active_window_title", lambda: "This PC - File Explorer")
    monkeypatch.setattr("omnis.executor.pyautogui.hotkey", hotkey_mock)
    monkeypatch.setattr("omnis.executor.pyautogui.write", write_mock)
    monkeypatch.setattr("omnis.executor.pyautogui.press", press_mock)
    monkeypatch.setattr("omnis.executor.time.sleep", lambda _: None)

    res = ex.open_path("E:")
    assert res["ok"] is True and res["method"] == "explorer_address_bar"
    hotkey_mock.assert_called_once_with("alt", "d")
    write_mock.assert_called_once_with("E:\\", interval=0.0)
    press_mock.assert_called_once_with("enter")


@pytest.mark.asyncio
async def test_tool_dispatcher_uses_visual_grounder(monkeypatch: pytest.MonkeyPatch) -> None:
    ex = ActionExecutor(speed_mode="lightning")
    click_mock = MagicMock(return_value={"ok": True, "x": 381, "y": 591})
    monkeypatch.setattr(ex, "click_at", click_mock)

    grounder = MagicMock()
    grounder.locate = AsyncMock(return_value=(381.0, 591.0))

    dispatcher = ToolDispatcher(
        executor=ex,
        overlay_bridge=MagicMock(),
        latency=LatencyTracker(),
        grounder=grounder,
    )
    await dispatcher.execute("click_at", {"x": 575, "y": 115, "target": "second Chrome profile Naman"})
    grounder.locate.assert_awaited_once_with("second Chrome profile Naman")
    click_mock.assert_called_once_with(381.0, 591.0, "left", 1)


@pytest.mark.asyncio
async def test_wake_word_gate_ignores_without_omnis() -> None:
    cfg = OmnisConfig(gemini_api_key="test-key", wake_word_enabled=True)
    dispatcher = MagicMock()
    dispatcher.execute = AsyncMock(return_value={"ok": True})
    client = OmnisLiveClient(
        config=cfg,
        dispatcher=dispatcher,
        screen=AdaptiveScreenCapturer(),
        audio_queue=asyncio.Queue(),
        latency=LatencyTracker(),
    )
    fake_session = MagicMock()
    fake_session.send_tool_response = AsyncMock()

    # Without saying "OMNIS" -> tool call must be ignored
    await client.handle_server_message(
        fake_session,
        SimpleNamespace(
            server_content=SimpleNamespace(
                model_turn=None,
                input_transcription=SimpleNamespace(text="hello how are you"),
                output_transcription=None,
                turn_complete=False,
            ),
            tool_call=SimpleNamespace(
                function_calls=[SimpleNamespace(id="1", name="open_url", args={"url": "youtube.com"})]
            ),
        ),
    )
    assert dispatcher.execute.await_count == 0

    # Saying "OMNIS" -> tool call executes
    await client.handle_server_message(
        fake_session,
        SimpleNamespace(
            server_content=SimpleNamespace(
                model_turn=None,
                input_transcription=SimpleNamespace(text="OMNIS open youtube"),
                output_transcription=None,
                turn_complete=True,
            ),
            tool_call=SimpleNamespace(
                function_calls=[SimpleNamespace(id="2", name="open_url", args={"url": "youtube.com"})]
            ),
        ),
    )
    assert dispatcher.execute.await_count == 1

    # Follow-up command within 5 seconds WITHOUT saying "OMNIS" -> still executes!
    await client.handle_server_message(
        fake_session,
        SimpleNamespace(
            server_content=SimpleNamespace(
                model_turn=None,
                input_transcription=SimpleNamespace(text="scroll down"),
                output_transcription=None,
                turn_complete=False,
            ),
            tool_call=SimpleNamespace(
                function_calls=[SimpleNamespace(id="3", name="scroll_screen", args={"direction": "down"})]
            ),
        ),
    )
    assert dispatcher.execute.await_count == 2















