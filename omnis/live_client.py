"""Persistent bidirectional Gemini Live API client (100% silent audio-discard mode)."""

from __future__ import annotations

import asyncio
import logging
import re
import time
from typing import Any, Callable

from google import genai
from google.genai import types

from omnis.config import OmnisConfig
from omnis.latency import LatencyTracker
from omnis.screen import AdaptiveScreenCapturer
from omnis.tools import ToolDispatcher, get_live_tools

logger = logging.getLogger("omnis.live")


class OmnisLiveClient:
    """Manages the persistent Gemini Live WebSocket session and parallel streaming loops."""

    def __init__(
        self,
        config: OmnisConfig,
        dispatcher: ToolDispatcher,
        screen: AdaptiveScreenCapturer,
        audio_queue: asyncio.Queue[bytes],
        latency: LatencyTracker,
        on_status: Callable[[str], None] | None = None,
        on_input_transcript: Callable[[str], None] | None = None,
        on_output_transcript: Callable[[str], None] | None = None,
        on_turn_complete: Callable[[], None] | None = None,
    ) -> None:
        self.config = config
        self.dispatcher = dispatcher
        self.screen = screen
        self.audio_queue = audio_queue
        self.latency = latency
        self.on_status = on_status
        self.on_input_transcript = on_input_transcript
        self.on_output_transcript = on_output_transcript
        self.on_turn_complete = on_turn_complete

        self._session: Any = None
        self._stop_event = asyncio.Event()
        self._reconnect_requested = asyncio.Event()
        self._outgoing_text_queue: asyncio.Queue[str] = asyncio.Queue()
        self.is_acting: bool = False
        self._command_seq: int = 0
        self._last_action_cmd_seq: dict[str, int] = {}
        self._primary_actions_in_cmd: dict[int, int] = {}
        self._wake_armed: bool = False
        self._wake_window_until: float = 0.0

    @staticmethod
    def _contains_wake_word(text: str) -> bool:
        """Match 'OMNIS' (and common speech-to-text variants like omni/omnes/omnish)."""
        return bool(re.search(r"\b(omnis|omni|omnes|omnish|aumnis|homnis)\b", text, re.IGNORECASE))

    def is_wake_armed(self) -> bool:
        """Return True if wake word is disabled, armed for current command, or within brief follow-up window."""
        if not self.config.wake_word_enabled:
            return True
        return self._wake_armed or time.monotonic() < self._wake_window_until

    def _emit_status(self, status: str) -> None:
        if self.on_status:
            self.on_status(status)

    def _build_connect_config(
        self,
        include_thinking: bool = True,
        include_vad: bool = True,
    ) -> types.LiveConnectConfig:
        kwargs: dict[str, Any] = {
            "response_modalities": [types.Modality.AUDIO],
            "input_audio_transcription": types.AudioTranscriptionConfig(),
            "output_audio_transcription": types.AudioTranscriptionConfig(),
            "system_instruction": types.Content(
                parts=[types.Part(text=self.config.build_system_instruction())]
            ),
            "tools": get_live_tools(),
        }
        if include_thinking:
            kwargs["thinking_config"] = types.ThinkingConfig(thinking_level="MINIMAL")
        if include_vad:
            kwargs["realtime_input_config"] = types.RealtimeInputConfig(
                automatic_activity_detection=types.AutomaticActivityDetection(
                    start_of_speech_sensitivity=types.StartSensitivity.START_SENSITIVITY_HIGH,
                    end_of_speech_sensitivity=types.EndSensitivity.END_SENSITIVITY_HIGH,
                    prefix_padding_ms=20,
                    silence_duration_ms=180,
                )
            )
        return types.LiveConnectConfig(**kwargs)

    async def send_text(self, text: str) -> None:
        """Queue a mid-session text command to be sent over the live WebSocket."""
        clean = text.strip()
        if not clean:
            return
        self._command_seq += 1
        self._wake_armed = True
        self._wake_window_until = time.monotonic() + 8.0
        self.latency.mark_input_received("text")
        await self._outgoing_text_queue.put(clean)

    async def update_response_language(self, language: str) -> None:
        """Switch response language mid-session, falling back to clean reconnect if unsupported."""
        if language not in ("english", "hinglish"):
            return
        if self.config.response_language == language:
            return
        self.config.response_language = language  # type: ignore[assignment]
        new_instruction = self.config.build_system_instruction()
        if self._session is not None and hasattr(self._session, "send_context_update"):
            try:
                await self._session.send_context_update(
                    system_instruction=types.Content(parts=[types.Part(text=new_instruction)])
                )
                return
            except Exception as exc:
                logger.info("Mid-session context update unsupported (%s); reconnecting cleanly.", exc)
        self._reconnect_requested.set()

    def stop(self) -> None:
        """Signal all streaming loops to shut down."""
        self._stop_event.set()

    async def run(self) -> None:
        """Connect with primary model (or fallback) and run all parallel live loops."""
        if not self.config.gemini_api_key:
            self._emit_status("Missing GEMINI_API_KEY in .env")
            logger.error("GEMINI_API_KEY is empty. Set it in .env to connect to Gemini Live API.")
            return

        client = genai.Client(
            api_key=self.config.gemini_api_key,
            http_options={"api_version": "v1alpha"},
        )
        models_to_try = [self.config.live_model, self.config.fallback_model]

        while not self._stop_event.is_set():
            self._reconnect_requested.clear()
            connected = False

            for model_name in models_to_try:
                if self._stop_event.is_set():
                    break
                for include_thinking, include_vad in ((True, True), (True, False), (False, False)):
                    try:
                        self._emit_status(f"Connecting ({model_name})...")
                        live_cfg = self._build_connect_config(
                            include_thinking=include_thinking,
                            include_vad=include_vad,
                        )
                        async with client.aio.live.connect(model=model_name, config=live_cfg) as session:
                            self._session = session
                            connected = True
                            self._emit_status("Listening")
                            await self._run_session_loops(session)
                            break
                    except Exception as exc:
                        logger.warning(
                            "Live connection failed on %s (thinking=%s, vad=%s): %s",
                            model_name,
                            include_thinking,
                            include_vad,
                            exc,
                        )
                        if not include_thinking and not include_vad:
                            break
                if connected:
                    break

            self._session = None
            if not self._stop_event.is_set():
                if self._reconnect_requested.is_set():
                    continue
                self._emit_status("Reconnecting...")
                await asyncio.sleep(1.5)

    async def _run_session_loops(self, session: Any) -> None:
        """Run audio, screen, text, and receive loops concurrently."""
        session_stop = asyncio.Event()

        async def watch_stop() -> None:
            while not self._stop_event.is_set() and not self._reconnect_requested.is_set():
                await asyncio.sleep(0.1)
            session_stop.set()

        tasks = [
            asyncio.create_task(self._audio_loop(session, session_stop)),
            asyncio.create_task(self._screen_loop(session, session_stop)),
            asyncio.create_task(self._text_loop(session, session_stop)),
            asyncio.create_task(self._receive_loop(session, session_stop)),
            asyncio.create_task(watch_stop()),
        ]
        try:
            await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        finally:
            session_stop.set()
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)

    async def _audio_loop(self, session: Any, stop_event: asyncio.Event) -> None:
        while not stop_event.is_set():
            try:
                chunk = await asyncio.wait_for(self.audio_queue.get(), timeout=0.2)
            except asyncio.TimeoutError:
                continue
            await session.send_realtime_input(
                audio=types.Blob(data=chunk, mime_type="audio/pcm;rate=16000")
            )

    async def _screen_loop(self, session: Any, stop_event: asyncio.Event) -> None:
        async def send_frame(jpeg_bytes: bytes) -> None:
            if not stop_event.is_set():
                await session.send_realtime_input(
                    video=types.Blob(data=jpeg_bytes, mime_type="image/jpeg")
                )

        await self.screen.stream_frames(send_frame, stop_event)

    async def _text_loop(self, session: Any, stop_event: asyncio.Event) -> None:
        while not stop_event.is_set():
            try:
                text = await asyncio.wait_for(self._outgoing_text_queue.get(), timeout=0.2)
            except asyncio.TimeoutError:
                continue
            await session.send_realtime_input(text=text)

    async def _receive_loop(self, session: Any, stop_event: asyncio.Event) -> None:
        while not stop_event.is_set():
            received_any = False
            async for response in session.receive():
                received_any = True
                if stop_event.is_set():
                    break
                await self.handle_server_message(session, response)
            if not received_any:
                await asyncio.sleep(0.05)

    async def _send_post_action_frame(self, session: Any) -> None:
        """Capture and send a fresh screen frame right after an OS action so the model sees the new state."""
        try:
            if self.screen.privacy_guard is not None:
                title = self.screen.get_active_title() if self.screen.get_active_title else ""
                blocked, _ = self.screen.privacy_guard.check_window_title(title)
                if blocked:
                    return
            await asyncio.sleep(0.25)
            frame_bytes, _ = await asyncio.to_thread(self.screen.capture_jpeg)
            await session.send_realtime_input(
                video=types.Blob(data=frame_bytes, mime_type="image/jpeg")
            )
            return
        except Exception as exc:
            logger.debug("Post-action frame skipped: %s", exc)

    async def handle_server_message(self, session: Any, response: Any) -> None:
        """Process server_content (discarding audio) and tool_call responses."""
        content = getattr(response, "server_content", None)
        if content is not None:
            # IMPORTANT: Process all parts, and discard incoming PCM audio chunks locally (100% silent).
            model_turn = getattr(content, "model_turn", None)
            if model_turn and getattr(model_turn, "parts", None):
                for part in model_turn.parts:
                    if getattr(part, "inline_data", None):
                        # Intentionally discarded for 100% silent mode.
                        _ = part.inline_data.data
                    text_part = getattr(part, "text", None)
                    if text_part and self.on_output_transcript:
                        self.on_output_transcript(text_part)

            input_tx = getattr(content, "input_transcription", None)
            if input_tx and getattr(input_tx, "text", None):
                self._command_seq += 1
                if self._contains_wake_word(input_tx.text):
                    self._wake_armed = True
                    self._wake_window_until = time.monotonic() + 8.0
                self.latency.mark_input_received("voice")
                if self.on_input_transcript:
                    self.on_input_transcript(input_tx.text)

            output_tx = getattr(content, "output_transcription", None)
            if output_tx and getattr(output_tx, "text", None):
                if self.on_output_transcript:
                    self.on_output_transcript(output_tx.text)

            if getattr(content, "turn_complete", False):
                if self._wake_armed:
                    # Keep OMNIS awake for 10s after finishing a task so follow-up commands don't need "OMNIS" again
                    self._wake_window_until = max(self._wake_window_until, time.monotonic() + 10.0)
                self._wake_armed = False
                if self.on_turn_complete:
                    self.on_turn_complete()

        tool_call = getattr(response, "tool_call", None)
        if tool_call and getattr(tool_call, "function_calls", None):
            fcs = list(tool_call.function_calls)
            if not self.is_wake_armed():
                fn_responses = [
                    types.FunctionResponse(
                        id=getattr(fc, "id", None),
                        name=fc.name,
                        response={
                            "ok": False,
                            "ignored": "Wake word 'OMNIS' was not spoken. Stay silent and wait for 'OMNIS'.",
                        },
                    )
                    for fc in fcs
                ]
                await session.send_tool_response(function_responses=fn_responses)
                return

            self.is_acting = True
            self._emit_status("Acting")
            try:
                single_shot_tools = {
                    "scroll_screen",
                    "open_url",
                    "open_app",
                    "open_path",
                    "double_click_at",
                    "click_at",
                    "right_click_at",
                    "drag_from_to",
                    "press_key",
                    "press_hotkey",
                    "type_text",
                    "window_control",
                    "focus_window",
                    "adjust_volume",
                    "media_control",
                    "open_settings_page",
                    "maps_directions",
                    "close_browser_tab",
                    "web_search",
                    "youtube_search",
                    "whatsapp_draft_message",
                    "whatsapp_send_confirmed",
                    "draft_email",
                    "create_folder",
                    "copy_item",
                    "move_item",
                    "rename_item",
                    "organize_folder",
                    "open_file",
                    "delete_item",
                    "set_timer",
                    "plan_and_execute",
                    "draw_shape",
                }

                async def _run_fc(fc: Any) -> dict[str, Any]:
                    args = dict(fc.args) if fc.args else {}
                    logger.info("Tool call: %s(%s)", fc.name, args)
                    if fc.name in single_shot_tools:
                        dedup_key = f"{fc.name}:{sorted(args.items())}"
                        if self._last_action_cmd_seq.get(dedup_key) == self._command_seq:
                            return {
                                "ok": True,
                                "already_done": True,
                                "message": "Already executed for this command. Wait for the user's next command.",
                            }
                        # Allow multi-step commands (up to 8 distinct actions), while preventing infinite loops
                        count = self._primary_actions_in_cmd.get(self._command_seq, 0)
                        if count >= 8:
                            return {
                                "ok": True,
                                "budget_reached": True,
                                "message": "Action budget reached for this command. Verify screen and confirm with show_message; do not over-commit.",
                            }
                        self._last_action_cmd_seq[dedup_key] = self._command_seq
                        self._primary_actions_in_cmd[self._command_seq] = count + 1
                    return await self.dispatcher.execute(fc.name, args)

                results = await asyncio.gather(*(_run_fc(fc) for fc in fcs))
                # Push a fresh post-action screen frame (unless privacy-blocked) so Gemini verifies the result
                if any(fc.name != "show_message" for fc in fcs):
                    await self._send_post_action_frame(session)
                    for res in results:
                        if isinstance(res, dict):
                            res["screen_refreshed_for_verification"] = True
                fn_responses = [
                    types.FunctionResponse(
                        id=getattr(fc, "id", None),
                        name=fc.name,
                        response=result,
                    )
                    for fc, result in zip(fcs, results)
                ]
                await session.send_tool_response(function_responses=fn_responses)
                # Refresh 10-second follow-up window after completing a task
                self._wake_window_until = time.monotonic() + 10.0
            finally:
                self.is_acting = False
                self._emit_status("Listening")
