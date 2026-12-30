"""Unit tests for TimerManager and Dual-Brain TaskPlanner."""

from __future__ import annotations

import threading
from unittest.mock import AsyncMock, MagicMock

import pytest

from omnis.planner import TaskPlanner
from omnis.timers import TimerManager


def test_timer_manager_set_list_cancel_and_fire() -> None:
    fired = threading.Event()
    fired_labels: list[str] = []

    def on_fire(label: str, secs: float) -> None:
        fired_labels.append(label)
        fired.set()

    tm = TimerManager(on_fire=on_fire)
    assert tm.set_timer(seconds=0)["ok"] is False

    res_long = tm.set_timer(minutes=10, label="Tea")
    assert res_long["ok"] is True
    assert tm.list_timers()["count"] == 1

    cancelled = tm.cancel_timer("Tea")
    assert cancelled["ok"] is True and cancelled["count"] == 1
    assert tm.list_timers()["count"] == 0

    res_fast = tm.set_timer(seconds=0.05, label="Quick")
    assert res_fast["ok"] is True
    assert fired.wait(timeout=1.5)
    assert fired_labels == ["Quick"]


@pytest.mark.asyncio
async def test_task_planner_executes_multistep_and_stops_for_confirmation() -> None:
    executed: list[tuple[str, dict]] = []

    async def fake_exec(name: str, args: dict) -> dict:
        executed.append((name, args))
        if name == "whatsapp_draft_message":
            return {"ok": True, "drafted": True, "requires_confirmation": True}
        return {"ok": True}

    progress: list[str] = []
    planner = TaskPlanner(
        api_key="test-key",
        execute_step=fake_exec,
        on_progress=progress.append,
    )
    planner._plan_sync = MagicMock(  # type: ignore[method-assign]
        return_value={
            "summary": "Open WhatsApp Web and draft message to Mom",
            "steps": [
                {"tool": "open_url", "args": {"url": "https://web.whatsapp.com"}, "note": "Open WhatsApp"},
                {
                    "tool": "whatsapp_draft_message",
                    "args": {"contact": "Mom", "message": "I will be late today"},
                    "note": "Draft message for Mom",
                },
                # Should NOT execute because previous step requires_confirmation
                {"tool": "whatsapp_send_confirmed", "args": {"confirm": True}, "note": "Send"},
            ],
        }
    )

    res = await planner.plan_and_execute("open whatsapp web and tell my mom I will be late today")
    assert res["ok"] is True
    assert res["requires_confirmation"] is True
    assert res["steps_executed"] == 2
    assert [name for name, _ in executed] == ["open_url", "whatsapp_draft_message"]
    assert any("Step 1/3" in p for p in progress)


@pytest.mark.asyncio
async def test_task_planner_blocks_auto_confirm_delete() -> None:
    exec_mock = AsyncMock(return_value={"ok": False, "requires_confirmation": True})
    planner = TaskPlanner(api_key="test-key", execute_step=exec_mock)
    planner._plan_sync = MagicMock(  # type: ignore[method-assign]
        return_value={
            "summary": "Delete file",
            "steps": [{"tool": "delete_item", "args": {"path": "C:\\foo.txt", "confirm": True}, "note": "Delete"}],
        }
    )
    await planner.plan_and_execute("delete foo.txt")
    # Planner must force confirm=False even if model returned confirm=True
    exec_mock.assert_awaited_once_with("delete_item", {"path": "C:\\foo.txt", "confirm": False})
