"""Dual-Brain TaskPlanner: breaks complex/multi-step goals into executable OMNIS tool steps."""

from __future__ import annotations

import asyncio
import json
import logging
from typing import Any, Callable

from google import genai
from google.genai import types

logger = logging.getLogger("omnis.planner")

_PLANNER_PROMPT = """You are OMNIS's Reasoning & Task Planner.
Given a user's high-level goal (in English or Hinglish), break it down into an ordered JSON array of concrete tool calls.

AVAILABLE TOOLS (use exact names and argument keys):
- open_url: {"url": str}
- open_app: {"app_name": str}
- open_path: {"path": str}
- youtube_search: {"query": str}
- web_search: {"query": str}
- list_browser_tabs: {}
- switch_browser_tab: {"query": str}
- close_browser_tab: {"query": str (optional)}
- whatsapp_draft_message: {"contact": str, "message": str}  (ALWAYS drafts without sending!)
- draft_email: {"to": str, "subject": str, "body": str}  (ALWAYS drafts without sending!)
- list_dir: {"path": str}
- create_folder: {"path": str}
- copy_item: {"src": str, "dst": str}
- move_item: {"src": str, "dst": str}
- rename_item: {"path": str, "new_name": str}
- search_files: {"query": str, "root": str (optional)}
- organize_folder: {"path": str}
- open_file: {"path": str}
- delete_item: {"path": str, "confirm": false}  (NEVER set confirm: true)
- window_control: {"action": "maximize"|"minimize"|"restore"|"close"}
- focus_window: {"title_query": str}
- adjust_volume: {"action": "up"|"down"|"mute"|"unmute", "steps": int}
- media_control: {"action": "play_pause"|"next"|"prev"|"stop"}
- open_settings_page: {"page": str}
- maps_directions: {"place": str}
- set_timer: {"hours": float, "minutes": float, "seconds": float, "label": str}
- list_timers: {}
- cancel_timer: {"label": str (optional)}
- type_text: {"text": str, "press_enter": bool}
- press_hotkey: {"keys": [str, ...]}
- press_key: {"key": str}
- draw_shape: {"shape": str, "x": float, "y": float, "width": float, "height": float, "points": [[x,y], ...] (optional)}

OUTPUT FORMAT (return ONLY valid JSON, no markdown):
{
  "summary": "Short 1-line plan summary",
  "steps": [
    {"tool": "<tool_name>", "args": {...}, "note": "Short human-readable step label"}
  ]
}

RULES:
- NEVER include `whatsapp_send_confirmed` with confirm=true or `delete_item` with confirm=true.
- For "open WhatsApp Web and tell my mom I'll be late today", use `whatsapp_draft_message` with contact="Mom" and the natural message (Romanized Hinglish if dictated in Hinglish, English if in English).
- For timers ("set timer for 10 minutes"), use `set_timer` with minutes=10.
- Keep steps minimal, ordered, and practical (1 to 8 steps).
"""


class TaskPlanner:
    """Uses a reasoning model (gemini-4-hydrogen -> gemini-3.5-flash-lite fallback) to plan & run multi-step tasks."""

    def __init__(
        self,
        api_key: str,
        execute_step: Callable[[str, dict[str, Any]], Any],
        on_progress: Callable[[str], None] | None = None,
        is_paused: Callable[[], bool] | None = None,
        models: tuple[str, ...] = ("gemini-3.5-flash-lite", "gemini-4-hydrogen"),
    ) -> None:
        self._client = genai.Client(api_key=api_key) if api_key else None
        self._execute_step = execute_step
        self._on_progress = on_progress
        self._is_paused = is_paused
        self._models = models

    def _plan_sync(self, goal: str, context: str) -> dict[str, Any]:
        if self._client is None:
            return {"summary": "", "steps": []}

        prompt = f"{_PLANNER_PROMPT}\nCURRENT CONTEXT: {context or 'Windows desktop'}\nUSER GOAL: {goal}"
        last_err: Exception | None = None
        for model in self._models:
            try:
                cfg_kwargs: dict[str, Any] = {
                    "temperature": 0.0,
                    "response_mime_type": "application/json",
                }
                if "flash-lite" in model:
                    cfg_kwargs["thinking_config"] = types.ThinkingConfig(thinking_level="MINIMAL")
                resp = self._client.models.generate_content(
                    model=model,
                    contents=prompt,
                    config=types.GenerateContentConfig(**cfg_kwargs),
                )
                data = json.loads((resp.text or "{}").strip())
                if isinstance(data, dict) and isinstance(data.get("steps"), list):
                    return data
            except Exception as exc:
                last_err = exc
                logger.warning("Planner model %s failed: %s", model, exc)
        if last_err:
            raise last_err
        return {"summary": "", "steps": []}

    async def plan_and_execute(self, goal: str, context: str = "") -> dict[str, object]:
        """Break `goal` into ordered tool calls and execute every step safely."""
        clean_goal = goal.strip()
        if not clean_goal:
            return {"ok": False, "error": "Empty goal"}
        if self._client is None:
            return {"ok": False, "error": "Planner unavailable (missing GEMINI_API_KEY)."}

        if self._on_progress:
            self._on_progress(f"Planning: {clean_goal[:40]}...")

        try:
            plan = await asyncio.wait_for(
                asyncio.to_thread(self._plan_sync, clean_goal, context),
                timeout=25.0,
            )
        except Exception as exc:
            return {"ok": False, "error": f"Planning failed: {exc}"}

        steps = list(plan.get("steps", []))[:8]
        if not steps:
            return {"ok": False, "error": "Could not build an action plan for that goal."}

        results: list[dict[str, Any]] = []
        requires_confirmation = False
        total = len(steps)

        for idx, step in enumerate(steps, start=1):
            if self._is_paused and self._is_paused():
                return {
                    "ok": False,
                    "paused": True,
                    "completed_steps": results,
                    "message": f"Paused at step {idx}/{total}.",
                }
            tool_name = str(step.get("tool", "")).strip()
            args = dict(step.get("args", {}) or {})
            note = str(step.get("note", tool_name))
            if not tool_name:
                continue

            # Hard safety: never auto-confirm sends/deletes inside a planned sequence
            if tool_name == "whatsapp_send_confirmed":
                args["confirm"] = False
            if tool_name == "delete_item":
                args["confirm"] = False

            if self._on_progress:
                self._on_progress(f"Step {idx}/{total}: {note}")

            res = await self._execute_step(tool_name, args)
            results.append({"step": idx, "tool": tool_name, "note": note, "result": res})

            if isinstance(res, dict) and res.get("requires_confirmation"):
                requires_confirmation = True
                break
            if idx < total:
                await asyncio.sleep(0.15)

        return {
            "ok": True,
            "summary": str(plan.get("summary", clean_goal)),
            "steps_executed": len(results),
            "requires_confirmation": requires_confirmation,
            "results": results,
        }
