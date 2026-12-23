"""Gemini Live API tool declarations and non-blocking dispatcher."""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from google.genai import types

from omnis.executor import ActionExecutor
from omnis.grounding import VisualGrounder
from omnis.latency import LatencyTracker
from omnis.overlay import OverlayBridge

logger = logging.getLogger("omnis.tools")


def get_live_tools() -> list[types.Tool]:
    """Return FunctionDeclarations for Phase 1 visual overlay and OS control."""
    decls = [
        types.FunctionDeclaration(
            name="show_message",
            description=(
                "Display a crisp, silent, click-through text card on screen. "
                "Use this for ALL replies to the user. Anchor near (x, y) when pointing at UI, "
                "or omit x and y to dock under the floating pill."
            ),
            parameters=types.Schema(
                type=types.Type.OBJECT,
                properties={
                    "text": types.Schema(type=types.Type.STRING, description="Short message to display."),
                    "x": types.Schema(type=types.Type.NUMBER, description="Optional normalized X (0-1000)."),
                    "y": types.Schema(type=types.Type.NUMBER, description="Optional normalized Y (0-1000)."),
                    "duration_sec": types.Schema(type=types.Type.NUMBER, description="Seconds before auto-hide (default 6)."),
                    "bg_color": types.Schema(type=types.Type.STRING, description="Hex background color (default #111827)."),
                    "text_color": types.Schema(type=types.Type.STRING, description="Hex text color (default #FFFFFF)."),
                },
                required=["text"],
            ),
        ),
        types.FunctionDeclaration(
            name="highlight_area",
            description="Draw a glowing rectangle or circle on screen to guide the user.",
            parameters=types.Schema(
                type=types.Type.OBJECT,
                properties={
                    "x": types.Schema(type=types.Type.NUMBER, description="Top-left normalized X (0-1000)."),
                    "y": types.Schema(type=types.Type.NUMBER, description="Top-left normalized Y (0-1000)."),
                    "width": types.Schema(type=types.Type.NUMBER, description="Normalized width (0-1000)."),
                    "height": types.Schema(type=types.Type.NUMBER, description="Normalized height (0-1000)."),
                    "label": types.Schema(type=types.Type.STRING, description="Optional short label."),
                    "color": types.Schema(type=types.Type.STRING, description="Hex color (default #38BDF8)."),
                    "shape": types.Schema(type=types.Type.STRING, description="'rect' or 'circle'."),
                },
                required=["x", "y", "width", "height"],
            ),
        ),
        types.FunctionDeclaration(
            name="draw_arrow",
            description="Draw a directional arrow on screen between two normalized coordinates.",
            parameters=types.Schema(
                type=types.Type.OBJECT,
                properties={
                    "from_x": types.Schema(type=types.Type.NUMBER, description="Start X (0-1000)."),
                    "from_y": types.Schema(type=types.Type.NUMBER, description="Start Y (0-1000)."),
                    "to_x": types.Schema(type=types.Type.NUMBER, description="Tip X (0-1000)."),
                    "to_y": types.Schema(type=types.Type.NUMBER, description="Tip Y (0-1000)."),
                    "label": types.Schema(type=types.Type.STRING, description="Optional short label."),
                    "color": types.Schema(type=types.Type.STRING, description="Hex color (default #F59E0B)."),
                },
                required=["from_x", "from_y", "to_x", "to_y"],
            ),
        ),
        types.FunctionDeclaration(
            name="clear_annotations",
            description="Clear all on-screen messages, highlights, and arrows.",
            parameters=types.Schema(type=types.Type.OBJECT, properties={}),
        ),
        types.FunctionDeclaration(
            name="move_cursor",
            description="Move the mouse cursor to normalized (x, y) coordinates (0-1000).",
            parameters=types.Schema(
                type=types.Type.OBJECT,
                properties={
                    "x": types.Schema(type=types.Type.NUMBER),
                    "y": types.Schema(type=types.Type.NUMBER),
                },
                required=["x", "y"],
            ),
        ),
        types.FunctionDeclaration(
            name="click_at",
            description=(
                "Click the mouse at normalized (x, y) coordinates (0-1000). "
                "ALWAYS pass `target` (a short description of the UI element, e.g. 'second Chrome profile Naman') "
                "for pinpoint accuracy."
            ),
            parameters=types.Schema(
                type=types.Type.OBJECT,
                properties={
                    "x": types.Schema(type=types.Type.NUMBER),
                    "y": types.Schema(type=types.Type.NUMBER),
                    "target": types.Schema(type=types.Type.STRING, description="Short visual description of the element to click."),
                    "button": types.Schema(type=types.Type.STRING, description="'left' or 'right'."),
                    "clicks": types.Schema(type=types.Type.INTEGER, description="1 or 2."),
                },
                required=["x", "y"],
            ),
        ),
        types.FunctionDeclaration(
            name="double_click_at",
            description="Double-click at normalized (x, y) coordinates (0-1000). Pass `target` for pinpoint accuracy.",
            parameters=types.Schema(
                type=types.Type.OBJECT,
                properties={
                    "x": types.Schema(type=types.Type.NUMBER),
                    "y": types.Schema(type=types.Type.NUMBER),
                    "target": types.Schema(type=types.Type.STRING),
                },
                required=["x", "y"],
            ),
        ),
        types.FunctionDeclaration(
            name="right_click_at",
            description="Right-click at normalized (x, y) coordinates (0-1000). Pass `target` for pinpoint accuracy.",
            parameters=types.Schema(
                type=types.Type.OBJECT,
                properties={
                    "x": types.Schema(type=types.Type.NUMBER),
                    "y": types.Schema(type=types.Type.NUMBER),
                    "target": types.Schema(type=types.Type.STRING),
                },
                required=["x", "y"],
            ),
        ),
        types.FunctionDeclaration(
            name="drag_from_to",
            description="Drag mouse from (from_x, from_y) to (to_x, to_y) in 0-1000 coordinates.",
            parameters=types.Schema(
                type=types.Type.OBJECT,
                properties={
                    "from_x": types.Schema(type=types.Type.NUMBER),
                    "from_y": types.Schema(type=types.Type.NUMBER),
                    "to_x": types.Schema(type=types.Type.NUMBER),
                    "to_y": types.Schema(type=types.Type.NUMBER),
                },
                required=["from_x", "from_y", "to_x", "to_y"],
            ),
        ),
        types.FunctionDeclaration(
            name="scroll_screen",
            description=(
                "Smoothly scroll the page ONCE and stop. Use `direction` ('down'|'up') and `speed` ('slow'|'medium'|'fast'). "
                "Keep `continuous=False` by default! Only set `continuous=True` if the user explicitly says 'keep scrolling' / 'continuously'."
            ),
            parameters=types.Schema(
                type=types.Type.OBJECT,
                properties={
                    "clicks": types.Schema(type=types.Type.INTEGER, description="Number of scroll notches (default 4)."),
                    "direction": types.Schema(type=types.Type.STRING, description="'down' or 'up'."),
                    "speed": types.Schema(type=types.Type.STRING, description="'slow', 'medium', or 'fast'."),
                    "continuous": types.Schema(type=types.Type.BOOLEAN, description="Default False. Only True if explicitly asked to keep scrolling."),
                    "x": types.Schema(type=types.Type.NUMBER),
                    "y": types.Schema(type=types.Type.NUMBER),
                },
            ),
        ),
        types.FunctionDeclaration(
            name="set_scroll_speed",
            description="Change scroll speed by voice ('slow', 'medium', 'fast') — works live even while scrolling.",
            parameters=types.Schema(
                type=types.Type.OBJECT,
                properties={
                    "speed": types.Schema(type=types.Type.STRING, description="'slow', 'medium', or 'fast'."),
                },
                required=["speed"],
            ),
        ),
        types.FunctionDeclaration(
            name="stop_scroll",
            description="Stop continuous scrolling immediately when the user says stop scrolling.",
            parameters=types.Schema(type=types.Type.OBJECT, properties={}),
        ),
        types.FunctionDeclaration(
            name="type_text",
            description=(
                "Type text into the currently focused field. Set `clear_existing=True` when replacing old text "
                "in a search bar (like YouTube or Google) so it clears previous text with Ctrl+A + Backspace first."
            ),
            parameters=types.Schema(
                type=types.Type.OBJECT,
                properties={
                    "text": types.Schema(type=types.Type.STRING),
                    "press_enter": types.Schema(type=types.Type.BOOLEAN),
                    "clear_existing": types.Schema(type=types.Type.BOOLEAN),
                },
                required=["text"],
            ),
        ),
        types.FunctionDeclaration(
            name="press_hotkey",
            description="Press a keyboard shortcut combination, e.g. ['ctrl', 't'] or ['alt', 'tab'].",
            parameters=types.Schema(
                type=types.Type.OBJECT,
                properties={
                    "keys": types.Schema(
                        type=types.Type.ARRAY,
                        items=types.Schema(type=types.Type.STRING),
                    )
                },
                required=["keys"],
            ),
        ),
        types.FunctionDeclaration(
            name="press_key",
            description="Press a single key, e.g. 'enter', 'tab', 'win', 'esc'.",
            parameters=types.Schema(
                type=types.Type.OBJECT,
                properties={"key": types.Schema(type=types.Type.STRING)},
                required=["key"],
            ),
        ),
        types.FunctionDeclaration(
            name="open_url",
            description=(
                "Open a website URL in a new browser tab ONCE (e.g. 'https://youtube.com', "
                "'https://web.whatsapp.com'). Prefer this over Ctrl+T + typing. Never call twice for the same URL."
            ),
            parameters=types.Schema(
                type=types.Type.OBJECT,
                properties={"url": types.Schema(type=types.Type.STRING)},
                required=["url"],
            ),
        ),
        types.FunctionDeclaration(
            name="open_app",
            description=(
                "Open ANY desktop application or system tool by name via Windows Search / direct launch "
                "(e.g. 'This PC', 'Notepad', 'Calculator', 'VS Code', 'Chrome', 'Spotify', 'Settings'). "
                "ALWAYS use this instead of clicking desktop icons unless the user explicitly says 'from desktop'."
            ),
            parameters=types.Schema(
                type=types.Type.OBJECT,
                properties={"app_name": types.Schema(type=types.Type.STRING)},
                required=["app_name"],
            ),
        ),
        types.FunctionDeclaration(
            name="open_path",
            description=(
                "Navigate File Explorer directly to a drive or folder path (e.g. 'E:\\', 'D:\\', 'C:\\Users\\Dell\\Downloads'). "
                "ALWAYS use this instead of double-clicking drive or folder icons when opening a drive or folder."
            ),
            parameters=types.Schema(
                type=types.Type.OBJECT,
                properties={"path": types.Schema(type=types.Type.STRING)},
                required=["path"],
            ),
        ),
        types.FunctionDeclaration(
            name="window_control",
            description=(
                "Control the active application window directly: 'maximize', 'minimize', 'restore', or 'close'. "
                "ALWAYS use this instead of clicking the top-right titlebar buttons."
            ),
            parameters=types.Schema(
                type=types.Type.OBJECT,
                properties={
                    "action": types.Schema(
                        type=types.Type.STRING,
                        description="One of: 'maximize', 'minimize', 'restore', 'close'.",
                    )
                },
                required=["action"],
            ),
        ),
        types.FunctionDeclaration(
            name="list_open_windows",
            description="List all visible open application window titles on the user's desktop.",
            parameters=types.Schema(type=types.Type.OBJECT, properties={}),
        ),
        types.FunctionDeclaration(
            name="focus_window",
            description="Bring an open window matching `title_query` (e.g. 'Chrome', 'WhatsApp', 'Explorer') to the front.",
            parameters=types.Schema(
                type=types.Type.OBJECT,
                properties={"title_query": types.Schema(type=types.Type.STRING)},
                required=["title_query"],
            ),
        ),
        types.FunctionDeclaration(
            name="adjust_volume",
            description="Increase, decrease, mute, or unmute the computer's sound volume.",
            parameters=types.Schema(
                type=types.Type.OBJECT,
                properties={
                    "action": types.Schema(type=types.Type.STRING, description="'up', 'down', 'mute', or 'unmute'."),
                    "steps": types.Schema(type=types.Type.INTEGER, description="Volume steps (default 5, ~10% change)."),
                },
                required=["action"],
            ),
        ),
        types.FunctionDeclaration(
            name="set_text_size",
            description="Increase, decrease, reset, or set the font/window size of OMNIS on-screen reply cards.",
            parameters=types.Schema(
                type=types.Type.OBJECT,
                properties={
                    "action": types.Schema(type=types.Type.STRING, description="'increase', 'decrease', 'reset', or 'set'."),
                    "size": types.Schema(type=types.Type.INTEGER, description="Optional explicit font size (9-28) when action='set'."),
                },
                required=["action"],
            ),
        ),
    ]
    return [types.Tool(function_declarations=decls)]


class ToolDispatcher:
    """Routes Gemini Live tool calls to the transparent overlay or OS executor."""

    def __init__(
        self,
        executor: ActionExecutor,
        overlay_bridge: OverlayBridge,
        latency: LatencyTracker,
        grounder: VisualGrounder | None = None,
    ) -> None:
        self.executor = executor
        self.overlay_bridge = overlay_bridge
        self.latency = latency
        self.grounder = grounder

    async def _resolve_coords(self, args: dict[str, Any]) -> tuple[float, float]:
        x = float(args["x"])
        y = float(args["y"])
        target = str(args.get("target", "") or "").strip()
        if target and self.grounder is not None:
            located = await self.grounder.locate(target)
            if located is not None:
                return located
        return x, y

    async def execute(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        """Execute a tool call asynchronously without blocking the event loop."""
        self.latency.mark_first_action(name)

        try:
            if name == "show_message":
                self.overlay_bridge.show_message_sig.emit(
                    str(args.get("text", "")),
                    args.get("x"),
                    args.get("y"),
                    float(args.get("duration_sec", 6.0)),
                    str(args.get("bg_color", "#111827")),
                    str(args.get("text_color", "#FFFFFF")),
                )
                return {"ok": True}

            if name == "highlight_area":
                self.overlay_bridge.highlight_sig.emit(
                    float(args["x"]),
                    float(args["y"]),
                    float(args["width"]),
                    float(args["height"]),
                    str(args.get("label", "")),
                    str(args.get("color", "#38BDF8")),
                    str(args.get("shape", "rect")),
                )
                return {"ok": True}

            if name == "draw_arrow":
                self.overlay_bridge.arrow_sig.emit(
                    float(args["from_x"]),
                    float(args["from_y"]),
                    float(args["to_x"]),
                    float(args["to_y"]),
                    str(args.get("label", "")),
                    str(args.get("color", "#F59E0B")),
                )
                return {"ok": True}

            if name == "clear_annotations":
                self.overlay_bridge.clear_sig.emit()
                return {"ok": True}

            if name == "move_cursor":
                return await asyncio.to_thread(self.executor.move_cursor, args["x"], args["y"])

            if name == "click_at":
                x, y = await self._resolve_coords(args)
                return await asyncio.to_thread(
                    self.executor.click_at,
                    x,
                    y,
                    str(args.get("button", "left")),
                    int(args.get("clicks", 1)),
                )

            if name == "double_click_at":
                x, y = await self._resolve_coords(args)
                return await asyncio.to_thread(self.executor.double_click_at, x, y)

            if name == "right_click_at":
                x, y = await self._resolve_coords(args)
                return await asyncio.to_thread(self.executor.right_click_at, x, y)

            if name == "drag_from_to":
                return await asyncio.to_thread(
                    self.executor.drag_from_to,
                    args["from_x"],
                    args["from_y"],
                    args["to_x"],
                    args["to_y"],
                )

            if name == "scroll_screen":
                return await asyncio.to_thread(
                    self.executor.scroll_screen,
                    int(args.get("clicks", 4)),
                    args.get("x"),
                    args.get("y"),
                    args.get("direction"),
                    args.get("speed"),
                    bool(args.get("continuous", False)),
                )

            if name == "set_scroll_speed":
                return await asyncio.to_thread(self.executor.set_scroll_speed, str(args["speed"]))

            if name == "stop_scroll":
                return await asyncio.to_thread(self.executor.stop_scroll)

            if name == "type_text":
                return await asyncio.to_thread(
                    self.executor.type_text,
                    str(args.get("text", "")),
                    bool(args.get("press_enter", False)),
                    bool(args.get("clear_existing", False)),
                )

            if name == "press_hotkey":
                return await asyncio.to_thread(
                    self.executor.press_hotkey,
                    list(args.get("keys", [])),
                )

            if name == "press_key":
                return await asyncio.to_thread(self.executor.press_key, str(args["key"]))

            if name == "open_url":
                return await asyncio.to_thread(self.executor.open_url, str(args["url"]))

            if name == "open_app":
                return await asyncio.to_thread(self.executor.open_app, str(args["app_name"]))

            if name == "open_path":
                return await asyncio.to_thread(self.executor.open_path, str(args["path"]))

            if name == "window_control":
                return await asyncio.to_thread(self.executor.window_control, str(args["action"]))

            if name == "list_open_windows":
                return await asyncio.to_thread(self.executor.list_open_windows)

            if name == "focus_window":
                return await asyncio.to_thread(self.executor.focus_window, str(args["title_query"]))

            if name == "adjust_volume":
                return await asyncio.to_thread(
                    self.executor.adjust_volume,
                    str(args["action"]),
                    int(args.get("steps", 5)),
                )

            if name == "set_text_size":
                self.overlay_bridge.set_text_size_sig.emit(
                    str(args["action"]),
                    args.get("size"),
                )
                return {"ok": True, "action": str(args["action"])}

            return {"ok": False, "error": f"Unknown tool: {name}"}
        except Exception as exc:
            logger.warning("Tool %s failed: %s", name, exc)
            return {"ok": False, "error": str(exc)}
