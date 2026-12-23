"""OMNIS entry point: Qt overlay + Skydive-style floating pill + background asyncio Live loop."""

from __future__ import annotations

import asyncio
import logging
import sys
import threading

from PySide6.QtCore import QObject, QPoint, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QIcon, QKeySequence, QPainter, QPen, QPixmap, QShortcut
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from omnis.audio import MicStream
from omnis.config import OmnisConfig
from omnis.executor import ActionExecutor, HumanInputMonitor, get_active_window_title
from omnis.grounding import VisualGrounder
from omnis.latency import LatencyTracker
from omnis.live_client import OmnisLiveClient
from omnis.overlay import TransparentOverlay
from omnis.privacy import PrivacyGuard
from omnis.screen import AdaptiveScreenCapturer
from omnis.tools import ToolDispatcher

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("omnis.main")


def _create_mic_icon(muted: bool) -> QIcon:
    """Render a crisp vector microphone icon (active or muted with slash)."""
    size = 32
    pm = QPixmap(size, size)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)

    color = QColor("#FCA5A5") if muted else QColor("#F8FAFC")
    pen = QPen(color, 2.2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
    p.setPen(pen)

    # Mic capsule
    p.setBrush(color if not muted else Qt.BrushStyle.NoBrush)
    p.drawRoundedRect(QRectF(12.5, 5.5, 7.0, 11.5), 3.5, 3.5)

    # U-shaped cradle arc
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawArc(QRectF(9.0, 9.0, 14.0, 12.0), 0, -180 * 16)

    # Stand & base
    p.drawLine(16, 21, 16, 25)
    p.drawLine(12, 25, 20, 25)

    # Diagonal mute slash
    if muted:
        slash_pen = QPen(QColor("#EF4444"), 2.5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
        p.setPen(slash_pen)
        p.drawLine(6, 6, 26, 26)

    p.end()
    return QIcon(pm)


class HudBridge(QObject):
    """Thread-safe signals to update the top-center floating pill."""

    status_sig = Signal(str)
    input_tx_sig = Signal(str)
    output_tx_sig = Signal(str)
    stopped_state_sig = Signal(bool)
    clear_mic_sig = Signal()


class MinimalHudPill(QWidget):
    """Sleek draggable Skydive-style floating control pill."""

    def __init__(
        self,
        config: OmnisConfig,
        on_send_text: object,
        on_toggle_mute: object,
        on_toggle_privacy: object,
        on_toggle_lang: object,
        on_stop: object,
        on_start: object,
    ) -> None:
        super().__init__()
        self.bridge = HudBridge()
        self.bridge.status_sig.connect(self._set_status)
        self.bridge.input_tx_sig.connect(self._set_input_tx)
        self.bridge.output_tx_sig.connect(self._set_output_tx)
        self.bridge.stopped_state_sig.connect(self._set_stopped_state)
        self.bridge.clear_mic_sig.connect(self._reset_mic_caption)

        self._mic_clear_timer = QTimer(self)
        self._mic_clear_timer.setSingleShot(True)
        self._mic_clear_timer.timeout.connect(self._reset_mic_caption)

        self._on_send_text = on_send_text
        self._on_toggle_mute = on_toggle_mute
        self._on_toggle_privacy = on_toggle_privacy
        self._on_toggle_lang = on_toggle_lang
        self._on_stop = on_stop
        self._on_start = on_start
        self._muted = False
        self._privacy_shield = False
        self._stopped = False
        self._lang = config.response_language
        self._drag_offset: QPoint | None = None

        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)

        self.pill = QFrame()
        self.pill.setObjectName("pillContainer")
        self.pill.setStyleSheet(
            "#pillContainer {"
            "  background-color: rgba(15, 23, 42, 238);"
            "  border: 1px solid rgba(148, 163, 184, 70);"
            "  border-radius: 26px;"
            "}"
            "QLabel { color: #E2E8F0; font-family: 'Segoe UI'; background: transparent; }"
            "QLineEdit {"
            "  background-color: rgba(30, 41, 59, 220);"
            "  color: #F8FAFC;"
            "  border: 1px solid rgba(148, 163, 184, 55);"
            "  border-radius: 16px;"
            "  padding: 5px 12px;"
            "  font-family: 'Segoe UI';"
            "  font-size: 12px;"
            "}"
            "QLineEdit:focus { border: 1px solid #38BDF8; }"
        )
        outer.addWidget(self.pill)

        root = QVBoxLayout(self.pill)
        root.setContentsMargins(14, 8, 14, 8)
        root.setSpacing(3)

        top_row = QHBoxLayout()
        top_row.setSpacing(8)

        # Glowing status dot + label
        self.status_dot = QLabel("●")
        self.status_dot.setStyleSheet("color: #38BDF8; font-size: 11px;")
        top_row.addWidget(self.status_dot)

        self.status_lbl = QLabel("Starting")
        self.status_lbl.setStyleSheet("color: #F8FAFC; font-weight: 600; font-size: 12px;")
        self.status_lbl.setMinimumWidth(68)
        top_row.addWidget(self.status_lbl)

        # Text input
        self.input_box = QLineEdit()
        self.input_box.setPlaceholderText("Ask OMNIS or speak...")
        self.input_box.setMinimumWidth(230)
        self.input_box.returnPressed.connect(self._submit_text)
        top_row.addWidget(self.input_box)

        # Circular Mic Icon Button
        self.mic_btn = QPushButton()
        self.mic_btn.setFixedSize(34, 34)
        self.mic_btn.setIconSize(QSize(20, 20))
        self.mic_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.mic_btn.setToolTip("Mute / Unmute Mic (Ctrl+D)")
        self.mic_btn.clicked.connect(self._toggle_mute)
        self._apply_mic_style()
        top_row.addWidget(self.mic_btn)

        # Privacy Shield toggle button (pauses screen capture)
        self.privacy_btn = QPushButton("👁")
        self.privacy_btn.setFixedSize(34, 34)
        self.privacy_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.privacy_btn.setToolTip("Screen Vision ON (click to enable Privacy Shield)")
        self.privacy_btn.clicked.connect(self._toggle_privacy)
        self._apply_privacy_style()
        top_row.addWidget(self.privacy_btn)

        # Language toggle pill (EN / HI)
        self.lang_btn = QPushButton("EN" if self._lang == "english" else "HI")
        self.lang_btn.setFixedSize(36, 32)
        self.lang_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.lang_btn.setToolTip("Switch reply language: English / Romanized Hinglish")
        self.lang_btn.setStyleSheet(
            "QPushButton {"
            "  background-color: rgba(30, 41, 59, 230);"
            "  color: #38BDF8;"
            "  border: 1px solid rgba(56, 189, 248, 90);"
            "  border-radius: 16px;"
            "  font-weight: 700;"
            "  font-size: 11px;"
            "}"
            "QPushButton:hover { background-color: rgba(56, 189, 248, 40); }"
        )
        self.lang_btn.clicked.connect(self._toggle_lang)
        top_row.addWidget(self.lang_btn)

        # Stop / Start toggle pill button
        self.stop_btn = QPushButton("Stop")
        self.stop_btn.setFixedSize(56, 32)
        self.stop_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.stop_btn.setToolTip("Stop / Start OMNIS (Esc×2 or Ctrl+Space)")
        self._apply_stop_style()
        self.stop_btn.clicked.connect(self._toggle_stop_start)
        top_row.addWidget(self.stop_btn)

        # Quit (Exit OMNIS) button
        self.quit_btn = QPushButton("×")
        self.quit_btn.setFixedSize(30, 30)
        self.quit_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.quit_btn.setToolTip("Close & Exit OMNIS")
        self.quit_btn.setStyleSheet(
            "QPushButton {"
            "  background-color: rgba(51, 65, 85, 200);"
            "  color: #CBD5E1;"
            "  border: 1px solid rgba(148, 163, 184, 60);"
            "  border-radius: 15px;"
            "  font-weight: 700;"
            "  font-size: 15px;"
            "}"
            "QPushButton:hover { background-color: #DC2626; color: #FFFFFF; }"
        )
        self.quit_btn.clicked.connect(QApplication.quit)
        top_row.addWidget(self.quit_btn)

        root.addLayout(top_row)

        # Compact single-line live caption strip
        caption_row = QHBoxLayout()
        caption_row.setContentsMargins(6, 0, 6, 0)
        caption_row.setSpacing(12)

        self.mic_caption = QLabel("Mic: —")
        self.mic_caption.setStyleSheet("color: #94A3B8; font-size: 10px;")
        self.mic_caption.setWordWrap(False)
        caption_row.addWidget(self.mic_caption, 1)

        self.reply_caption = QLabel("Reply: —")
        self.reply_caption.setStyleSheet("color: #CBD5E1; font-size: 10px;")
        self.reply_caption.setWordWrap(False)
        caption_row.addWidget(self.reply_caption, 1)

        root.addLayout(caption_row)

        # Ctrl+D shortcut to toggle mic mute
        mute_shortcut = QShortcut(QKeySequence("Ctrl+D"), self)
        mute_shortcut.activated.connect(self._toggle_mute)

        self.setFixedWidth(636)
        self.adjustSize()
        screen = QApplication.primaryScreen()
        if screen is not None:
            geo = screen.geometry()
            self.move((geo.width() - self.width()) // 2, 12)

    def _apply_mic_style(self) -> None:
        self.mic_btn.setIcon(_create_mic_icon(self._muted))
        if self._muted:
            self.mic_btn.setStyleSheet(
                "QPushButton {"
                "  background-color: rgba(127, 29, 29, 210);"
                "  border: 1px solid rgba(248, 113, 113, 120);"
                "  border-radius: 17px;"
                "}"
                "QPushButton:hover { background-color: rgba(153, 27, 27, 230); }"
            )
        else:
            self.mic_btn.setStyleSheet(
                "QPushButton {"
                "  background-color: rgba(14, 116, 144, 210);"
                "  border: 1px solid rgba(56, 189, 248, 130);"
                "  border-radius: 17px;"
                "}"
                "QPushButton:hover { background-color: rgba(6, 182, 212, 220); }"
            )

    def mousePressEvent(self, event: object) -> None:  # noqa: N802
        if hasattr(event, "button") and event.button() == Qt.MouseButton.LeftButton:
            self._drag_offset = event.globalPosition().toPoint() - self.frameGeometry().topLeft()  # type: ignore[attr-defined]

    def mouseMoveEvent(self, event: object) -> None:  # noqa: N802
        if self._drag_offset is not None and hasattr(event, "globalPosition"):
            self.move(event.globalPosition().toPoint() - self._drag_offset)  # type: ignore[attr-defined]

    def mouseReleaseEvent(self, event: object) -> None:  # noqa: N802
        self._drag_offset = None

    def _apply_privacy_style(self) -> None:
        if self._privacy_shield:
            self.privacy_btn.setText("🔒")
            self.privacy_btn.setToolTip("Privacy Shield ON (screen hidden from AI)")
            self.privacy_btn.setStyleSheet(
                "QPushButton {"
                "  background-color: rgba(180, 83, 9, 220);"
                "  color: #FEF3C7;"
                "  border: 1px solid rgba(251, 191, 36, 140);"
                "  border-radius: 17px;"
                "  font-size: 14px;"
                "}"
                "QPushButton:hover { background-color: rgba(217, 119, 6, 230); }"
            )
        else:
            self.privacy_btn.setText("👁")
            self.privacy_btn.setToolTip("Screen Vision ON (click for Privacy Shield)")
            self.privacy_btn.setStyleSheet(
                "QPushButton {"
                "  background-color: rgba(30, 41, 59, 230);"
                "  color: #38BDF8;"
                "  border: 1px solid rgba(148, 163, 184, 70);"
                "  border-radius: 17px;"
                "  font-size: 14px;"
                "}"
                "QPushButton:hover { background-color: rgba(51, 65, 85, 230); }"
            )

    def _toggle_privacy(self) -> None:
        self._privacy_shield = not self._privacy_shield
        self._apply_privacy_style()
        self._on_toggle_privacy(self._privacy_shield)  # type: ignore[operator]

    def _apply_stop_style(self) -> None:
        if self._stopped:
            self.stop_btn.setText("Start")
            self.stop_btn.setStyleSheet(
                "QPushButton {"
                "  background-color: #16A34A;"
                "  color: #FFFFFF;"
                "  border: none;"
                "  border-radius: 16px;"
                "  font-weight: 700;"
                "  font-size: 11px;"
                "}"
                "QPushButton:hover { background-color: #22C55E; }"
            )
        else:
            self.stop_btn.setText("Stop")
            self.stop_btn.setStyleSheet(
                "QPushButton {"
                "  background-color: #DC2626;"
                "  color: #FFFFFF;"
                "  border: none;"
                "  border-radius: 16px;"
                "  font-weight: 700;"
                "  font-size: 11px;"
                "}"
                "QPushButton:hover { background-color: #EF4444; }"
            )

    def _set_stopped_state(self, stopped: bool) -> None:
        self._stopped = stopped
        self._apply_stop_style()

    def _toggle_stop_start(self) -> None:
        if self._stopped:
            self._on_start()  # type: ignore[operator]
        else:
            self._on_stop()  # type: ignore[operator]

    def _submit_text(self) -> None:
        text = self.input_box.text().strip()
        if text:
            self.input_box.clear()
            self._on_send_text(text)  # type: ignore[operator]

    def _toggle_mute(self) -> None:
        self._muted = not self._muted
        self._apply_mic_style()
        self._on_toggle_mute(self._muted)  # type: ignore[operator]

    def _toggle_lang(self) -> None:
        self._lang = "hinglish" if self._lang == "english" else "english"
        self.lang_btn.setText("EN" if self._lang == "english" else "HI")
        self._on_toggle_lang(self._lang)  # type: ignore[operator]

    def _set_status(self, text: str) -> None:
        self.status_lbl.setText(text)
        lower = text.lower()
        if "acting" in lower:
            self.status_dot.setStyleSheet("color: #F59E0B; font-size: 11px;")
        elif "paused" in lower or "error" in lower or "missing" in lower:
            self.status_dot.setStyleSheet("color: #EF4444; font-size: 11px;")
        elif "listening" in lower:
            self.status_dot.setStyleSheet("color: #10B981; font-size: 11px;")
        else:
            self.status_dot.setStyleSheet("color: #38BDF8; font-size: 11px;")

    def _set_input_tx(self, text: str) -> None:
        clean = text.strip()
        if len(clean) > 42:
            clean = "..." + clean[-39:]
        self.mic_caption.setText(f"Mic: {clean}")
        self._mic_clear_timer.start(2500)

    def _reset_mic_caption(self) -> None:
        self.mic_caption.setText("Mic: Listening...")

    def _set_output_tx(self, text: str) -> None:
        clean = text.strip()
        if len(clean) > 42:
            clean = "..." + clean[-39:]
        self.reply_caption.setText(f"Reply: {clean}")


def main() -> int:
    config = OmnisConfig.from_env()
    app = QApplication(sys.argv)

    overlay = TransparentOverlay()
    overlay.show()

    latency = LatencyTracker()
    privacy_guard = PrivacyGuard.from_env()
    hud_ref: list[MinimalHudPill] = []

    def on_privacy_state(blocked: bool, reason: str) -> None:
        if hud_ref:
            hud_ref[0].bridge.status_sig.emit("Privacy Shield" if blocked else "Listening")

    screen = AdaptiveScreenCapturer(
        base_fps=config.base_fps,
        burst_fps=config.burst_fps,
        jpeg_quality=config.jpeg_quality,
        max_width=config.max_screen_width,
        privacy_guard=privacy_guard,
        get_active_title=get_active_window_title,
        on_privacy_state=on_privacy_state,
    )
    executor = ActionExecutor(
        speed_mode=config.speed_mode,
        on_cursor_move=lambda x, y, v: overlay.bridge.cursor_sig.emit(x, y, v),
        on_cursor_click=lambda x, y: overlay.bridge.cursor_click_sig.emit(x, y),
        on_action_burst=lambda: screen.trigger_burst(2.0),
    )

    loop = asyncio.new_event_loop()
    audio_queue: asyncio.Queue[bytes] = asyncio.Queue(maxsize=32)
    mic = MicStream(loop=loop, queue=audio_queue)
    grounder = VisualGrounder(api_key=config.gemini_api_key, screen=screen) if config.gemini_api_key else None
    dispatcher = ToolDispatcher(
        executor=executor,
        overlay_bridge=overlay.bridge,
        latency=latency,
        grounder=grounder,
    )

    def handle_input_tx(text: str) -> None:
        executor.paused = False
        if hud_ref:
            hud_ref[0].bridge.input_tx_sig.emit(text)

    live_client = OmnisLiveClient(
        config=config,
        dispatcher=dispatcher,
        screen=screen,
        audio_queue=audio_queue,
        latency=latency,
        on_status=lambda s: hud_ref[0].bridge.status_sig.emit(s) if hud_ref else None,
        on_input_transcript=handle_input_tx,
        on_output_transcript=lambda t: hud_ref[0].bridge.output_tx_sig.emit(t) if hud_ref else None,
        on_turn_complete=lambda: hud_ref[0].bridge.clear_mic_sig.emit() if hud_ref else None,
    )

    def emergency_stop() -> None:
        executor.paused = True
        executor.stop_scroll()
        mic.set_muted(True)
        overlay.bridge.clear_sig.emit()
        if hud_ref:
            hud_ref[0].bridge.stopped_state_sig.emit(True)
            hud_ref[0].bridge.status_sig.emit("Stopped")

    def resume_omnis() -> None:
        executor.paused = False
        if hud_ref and not hud_ref[0]._muted:
            mic.set_muted(False)
        if hud_ref:
            hud_ref[0].bridge.stopped_state_sig.emit(False)
            hud_ref[0].bridge.status_sig.emit("Listening")

    def toggle_summon_stop() -> None:
        if executor.paused:
            resume_omnis()
        else:
            emergency_stop()

    def on_human_takeover() -> None:
        if live_client.is_acting:
            executor.paused = True
            if hud_ref:
                hud_ref[0].bridge.stopped_state_sig.emit(True)
                hud_ref[0].bridge.status_sig.emit("Paused")

    hud = MinimalHudPill(
        config=config,
        on_send_text=lambda txt: (
            resume_omnis(),
            asyncio.run_coroutine_threadsafe(live_client.send_text(txt), loop),
        ),
        on_toggle_mute=lambda m: mic.set_muted(m),
        on_toggle_privacy=lambda p: setattr(privacy_guard, "manual_shield", p),
        on_toggle_lang=lambda lang: asyncio.run_coroutine_threadsafe(
            live_client.update_response_language(lang), loop
        ),
        on_stop=emergency_stop,
        on_start=resume_omnis,
    )
    hud_ref.append(hud)
    hud.show()

    monitor = HumanInputMonitor(
        executor=executor,
        on_kill_switch=emergency_stop,
        on_summon_toggle=toggle_summon_stop,
        on_human_takeover=on_human_takeover,
    )
    monitor.start()

    try:
        mic.start()
    except Exception as exc:
        logger.warning("Mic failed to start: %s", exc)
        hud.bridge.status_sig.emit("Text mode")

    def run_bg_loop() -> None:
        asyncio.set_event_loop(loop)
        loop.run_until_complete(live_client.run())

    bg_thread = threading.Thread(target=run_bg_loop, daemon=True)
    bg_thread.start()

    exit_code = app.exec()
    live_client.stop()
    mic.stop()
    monitor.stop()
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
