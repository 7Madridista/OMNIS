"""Transparent click-through annotation overlay & silent visual message cards."""

from __future__ import annotations

import math
import time
import uuid
from dataclasses import dataclass, field

from PySide6.QtCore import QObject, QPoint, QRect, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QGuiApplication, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QPushButton, QWidget


@dataclass
class OverlayMessage:
    """Floating visual reply card."""

    item_id: str
    text: str
    x: int | None
    y: int | None
    expires_at: float
    bg_color: str = "#111827"
    text_color: str = "#FFFFFF"


@dataclass
class OverlayHighlight:
    """Glowing rectangle or circle highlight."""

    item_id: str
    x: int
    y: int
    width: int
    height: int
    label: str = ""
    color: str = "#38BDF8"
    shape: str = "rect"
    expires_at: float = field(default_factory=lambda: time.monotonic() + 12.0)


@dataclass
class OverlayArrow:
    """Directional arrow annotation."""

    item_id: str
    from_x: int
    from_y: int
    to_x: int
    to_y: int
    label: str = ""
    color: str = "#F59E0B"
    expires_at: float = field(default_factory=lambda: time.monotonic() + 12.0)


class OverlayBridge(QObject):
    """Thread-safe signal bridge from asyncio/worker threads to the Qt overlay."""

    show_message_sig = Signal(str, object, object, float, str, str)
    highlight_sig = Signal(float, float, float, float, str, str, str)
    arrow_sig = Signal(float, float, float, float, str, str)
    clear_sig = Signal()
    cursor_sig = Signal(int, int, bool)
    cursor_click_sig = Signal(int, int)
    set_text_size_sig = Signal(str, object)


class _DismissButton(QPushButton):
    """Small floating X button that stays clickable even though the canvas is click-through."""

    def __init__(self, item_id: str, on_dismiss: object) -> None:
        super().__init__("×")
        self.item_id = item_id
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, False)
        self.setFixedSize(20, 20)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setStyleSheet(
            "QPushButton {"
            "  background-color: rgba(17, 24, 39, 220);"
            "  color: #F9FAFB;"
            "  border: 1px solid rgba(255, 255, 255, 90);"
            "  border-radius: 10px;"
            "  font-weight: bold;"
            "  font-size: 12px;"
            "}"
            "QPushButton:hover { background-color: #EF4444; }"
        )
        self.clicked.connect(lambda: on_dismiss(self.item_id))  # type: ignore[operator]


class TransparentOverlay(QWidget):
    """Full-screen transparent click-through overlay for messages, highlights, arrows, and AI cursor."""

    def __init__(self) -> None:
        super().__init__()
        self.bridge = OverlayBridge()
        self.bridge.show_message_sig.connect(self._on_show_message)
        self.bridge.highlight_sig.connect(self._on_highlight)
        self.bridge.arrow_sig.connect(self._on_arrow)
        self.bridge.clear_sig.connect(self.clear_annotations)
        self.bridge.cursor_sig.connect(self._on_cursor_move)
        self.bridge.cursor_click_sig.connect(self._on_cursor_click)
        self.bridge.set_text_size_sig.connect(self._on_set_text_size)

        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowTransparentForInput
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)

        screen = QGuiApplication.primaryScreen()
        if screen is not None:
            self.setGeometry(screen.geometry())

        self._messages: dict[str, OverlayMessage] = {}
        self._highlights: dict[str, OverlayHighlight] = {}
        self._arrows: dict[str, OverlayArrow] = {}
        self._dismiss_buttons: dict[str, _DismissButton] = {}
        self._cursor_pos: tuple[float, float] = (0.0, 0.0)
        self._cursor_target: tuple[float, float] = (0.0, 0.0)
        self._cursor_visible: bool = False
        self._cursor_expires_at: float = 0.0
        self._click_ripples: list[tuple[float, float, float]] = []  # (x, y, started_at)
        self._message_font_size: int = 11

        self._gc_timer = QTimer(self)
        self._gc_timer.timeout.connect(self._cleanup_expired)
        self._gc_timer.start(250)

        # 60 FPS smooth cursor & ripple animation timer
        self._anim_timer = QTimer(self)
        self._anim_timer.timeout.connect(self._tick_cursor_anim)
        self._anim_timer.start(16)

    def _norm_to_px(self, nx: float, ny: float) -> tuple[int, int]:
        w = max(1, self.width())
        h = max(1, self.height())
        return (
            int(round(max(0.0, min(1000.0, nx)) / 1000.0 * w)),
            int(round(max(0.0, min(1000.0, ny)) / 1000.0 * h)),
        )

    def _spawn_dismiss_button(self, item_id: str, px: int, py: int) -> None:
        btn = _DismissButton(item_id, self.dismiss_item)
        btn.move(max(0, min(self.width() - 22, px)), max(0, min(self.height() - 22, py)))
        btn.show()
        self._dismiss_buttons[item_id] = btn

    def dismiss_item(self, item_id: str) -> None:
        """Remove a specific message, highlight, or arrow and its X button."""
        self._messages.pop(item_id, None)
        self._highlights.pop(item_id, None)
        self._arrows.pop(item_id, None)
        btn = self._dismiss_buttons.pop(item_id, None)
        if btn is not None:
            btn.close()
            btn.deleteLater()
        self.update()

    def clear_annotations(self) -> None:
        """Clear all on-screen annotations and message cards."""
        self._messages.clear()
        self._highlights.clear()
        self._arrows.clear()
        for btn in self._dismiss_buttons.values():
            btn.close()
            btn.deleteLater()
        self._dismiss_buttons.clear()
        self.update()

    def _cleanup_expired(self) -> None:
        now = time.monotonic()
        if self._cursor_visible and now >= self._cursor_expires_at:
            self._cursor_visible = False
            self.update()
        expired = [
            *(k for k, v in self._messages.items() if v.expires_at <= now),
            *(k for k, v in self._highlights.items() if v.expires_at <= now),
            *(k for k, v in self._arrows.items() if v.expires_at <= now),
        ]
        for item_id in expired:
            self.dismiss_item(item_id)

    def _tick_cursor_anim(self) -> None:
        now = time.monotonic()
        dirty = False
        if self._cursor_visible:
            cx, cy = self._cursor_pos
            tx, ty = self._cursor_target
            dx, dy = tx - cx, ty - cy
            if abs(dx) > 0.4 or abs(dy) > 0.4:
                self._cursor_pos = (cx + dx * 0.35, cy + dy * 0.35)
                dirty = True
            elif (cx, cy) != (tx, ty):
                self._cursor_pos = (tx, ty)
                dirty = True
        if self._click_ripples:
            self._click_ripples = [r for r in self._click_ripples if (now - r[2]) < 0.45]
            dirty = True
        if dirty:
            self.update()

    def _on_cursor_move(self, norm_x: int, norm_y: int, visible: bool) -> None:
        px, py = self._norm_to_px(float(norm_x), float(norm_y))
        if not self._cursor_visible:
            self._cursor_pos = (float(px), float(py))
        self._cursor_target = (float(px), float(py))
        self._cursor_visible = visible
        self._cursor_expires_at = time.monotonic() + 2.0
        self.update()

    def _on_cursor_click(self, norm_x: int, norm_y: int) -> None:
        px, py = self._norm_to_px(float(norm_x), float(norm_y))
        self._cursor_target = (float(px), float(py))
        self._cursor_pos = (float(px), float(py))
        self._cursor_visible = True
        self._cursor_expires_at = time.monotonic() + 2.0
        self._click_ripples.append((float(px), float(py), time.monotonic()))
        self.update()

    def _on_set_text_size(self, action: str, size: object) -> None:
        act = action.strip().lower()
        if act == "increase":
            self._message_font_size = min(28, self._message_font_size + 2)
        elif act == "decrease":
            self._message_font_size = max(9, self._message_font_size - 2)
        elif act == "reset":
            self._message_font_size = 11
        elif act == "set" and size is not None:
            self._message_font_size = max(9, min(28, int(size)))  # type: ignore[arg-type]
        self.update()

    def _on_show_message(
        self,
        text: str,
        norm_x: object,
        norm_y: object,
        duration_sec: float,
        bg_color: str,
        text_color: str,
    ) -> None:
        item_id = f"msg_{uuid.uuid4().hex[:8]}"
        px_x: int | None = None
        px_y: int | None = None
        if norm_x is not None and norm_y is not None:
            px_x, px_y = self._norm_to_px(float(norm_x), float(norm_y))  # type: ignore[arg-type]
        else:
            # Docked near top-center under the floating pill
            px_x = self.width() // 2
            px_y = 92

        self._messages[item_id] = OverlayMessage(
            item_id=item_id,
            text=text,
            x=px_x,
            y=px_y,
            expires_at=time.monotonic() + max(1.5, duration_sec),
            bg_color=bg_color,
            text_color=text_color,
        )
        self._spawn_dismiss_button(item_id, min(self.width() - 24, px_x + 170), max(6, px_y - 8))
        self.update()

    def _on_highlight(
        self,
        x: float,
        y: float,
        width: float,
        height: float,
        label: str,
        color: str,
        shape: str,
    ) -> None:
        item_id = f"hl_{uuid.uuid4().hex[:8]}"
        px, py = self._norm_to_px(x, y)
        pw = max(16, int(round(width / 1000.0 * self.width())))
        ph = max(16, int(round(height / 1000.0 * self.height())))
        self._highlights[item_id] = OverlayHighlight(
            item_id=item_id,
            x=px,
            y=py,
            width=pw,
            height=ph,
            label=label,
            color=color,
            shape=shape,
        )
        self._spawn_dismiss_button(item_id, px + pw - 10, py - 10)
        self.update()

    def _on_arrow(
        self,
        from_x: float,
        from_y: float,
        to_x: float,
        to_y: float,
        label: str,
        color: str,
    ) -> None:
        item_id = f"arr_{uuid.uuid4().hex[:8]}"
        fx, fy = self._norm_to_px(from_x, from_y)
        tx, ty = self._norm_to_px(to_x, to_y)
        self._arrows[item_id] = OverlayArrow(
            item_id=item_id,
            from_x=fx,
            from_y=fy,
            to_x=tx,
            to_y=ty,
            label=label,
            color=color,
        )
        self._spawn_dismiss_button(item_id, (fx + tx) // 2, (fy + ty) // 2 - 12)
        self.update()

    def paintEvent(self, event: object) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        # Draw highlights
        for hl in self._highlights.values():
            color = QColor(hl.color)
            pen = QPen(color, 3)
            painter.setPen(pen)
            fill = QColor(color)
            fill.setAlpha(35)
            painter.setBrush(fill)
            rect = QRect(hl.x, hl.y, hl.width, hl.height)
            if hl.shape == "circle":
                painter.drawEllipse(rect)
            else:
                painter.drawRoundedRect(rect, 10, 10)
            if hl.label:
                self._draw_badge(painter, hl.x, max(4, hl.y - 28), hl.label, "#111827", "#FFFFFF")

        # Draw arrows
        for arr in self._arrows.values():
            color = QColor(arr.color)
            pen = QPen(color, 3.5)
            painter.setPen(pen)
            painter.drawLine(arr.from_x, arr.from_y, arr.to_x, arr.to_y)
            self._draw_arrowhead(painter, arr.from_x, arr.from_y, arr.to_x, arr.to_y, color)
            if arr.label:
                self._draw_badge(
                    painter,
                    (arr.from_x + arr.to_x) // 2,
                    (arr.from_y + arr.to_y) // 2 - 14,
                    arr.label,
                    "#111827",
                    "#FFFFFF",
                )

        # Draw floating message cards
        for msg in self._messages.values():
            cx = msg.x if msg.x is not None else self.width() // 2
            cy = msg.y if msg.y is not None else 92
            self._draw_message_card(painter, cx, cy, msg.text, msg.bg_color, msg.text_color)

        # Draw click ripples
        now = time.monotonic()
        for rx, ry, started_at in self._click_ripples:
            prog = min(1.0, (now - started_at) / 0.45)
            radius = int(10 + prog * 24)
            alpha = int(200 * (1.0 - prog))
            ripple_color = QColor(56, 189, 248, alpha)
            painter.setPen(QPen(ripple_color, 2.5))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawEllipse(QPoint(int(rx), int(ry)), radius, radius)

        # Draw custom OMNIS pointer cursor
        if self._cursor_visible:
            cx, cy = int(round(self._cursor_pos[0])), int(round(self._cursor_pos[1]))
            # Soft outer glow
            glow = QColor(56, 189, 248, 65)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(glow)
            painter.drawEllipse(QPoint(cx, cy), 14, 14)

            # Crisp vector arrow pointer
            arrow = QPainterPath()
            arrow.moveTo(cx, cy)
            arrow.lineTo(cx, cy + 20)
            arrow.lineTo(cx + 5, cy + 15)
            arrow.lineTo(cx + 10, cy + 23)
            arrow.lineTo(cx + 13, cy + 21)
            arrow.lineTo(cx + 8, cy + 13)
            arrow.lineTo(cx + 15, cy + 13)
            arrow.closeSubpath()
            painter.setPen(QPen(QColor("#FFFFFF"), 1.6))
            painter.setBrush(QColor("#0EA5E9"))
            painter.drawPath(arrow)

            # Compact "OMNIS" tag beside the cursor
            tag_rect = QRect(cx + 16, cy + 14, 46, 16)
            painter.setPen(QPen(QColor(56, 189, 248, 180), 1))
            painter.setBrush(QColor(15, 23, 42, 230))
            painter.drawRoundedRect(tag_rect, 6, 6)
            painter.setFont(QFont("Segoe UI", 7, QFont.Weight.Bold))
            painter.setPen(QColor("#E0F2FE"))
            painter.drawText(tag_rect, Qt.AlignmentFlag.AlignCenter, "OMNIS")

    def _draw_arrowhead(
        self,
        painter: QPainter,
        fx: int,
        fy: int,
        tx: int,
        ty: int,
        color: QColor,
    ) -> None:
        angle = math.atan2(ty - fy, tx - fx)
        size = 14.0
        p1 = QPoint(
            int(tx - size * math.cos(angle - math.pi / 6)),
            int(ty - size * math.sin(angle - math.pi / 6)),
        )
        p2 = QPoint(
            int(tx - size * math.cos(angle + math.pi / 6)),
            int(ty - size * math.sin(angle + math.pi / 6)),
        )
        path = QPainterPath()
        path.moveTo(tx, ty)
        path.lineTo(p1)
        path.lineTo(p2)
        path.closeSubpath()
        painter.fillPath(path, color)

    def _draw_badge(
        self,
        painter: QPainter,
        x: int,
        y: int,
        text: str,
        bg_hex: str,
        fg_hex: str,
    ) -> None:
        font = QFont("Segoe UI", 10, QFont.Weight.DemiBold)
        painter.setFont(font)
        fm = painter.fontMetrics()
        rect = fm.boundingRect(text)
        box = QRect(x, y, rect.width() + 18, rect.height() + 10)
        bg = QColor(bg_hex)
        bg.setAlpha(230)
        painter.setPen(QPen(QColor(255, 255, 255, 60), 1))
        painter.setBrush(bg)
        painter.drawRoundedRect(box, 8, 8)
        painter.setPen(QColor(fg_hex))
        painter.drawText(box, Qt.AlignmentFlag.AlignCenter, text)

    def _draw_message_card(
        self,
        painter: QPainter,
        center_x: int,
        top_y: int,
        text: str,
        bg_hex: str,
        fg_hex: str,
    ) -> None:
        font = QFont("Segoe UI", self._message_font_size, QFont.Weight.Medium)
        painter.setFont(font)
        fm = painter.fontMetrics()
        max_w = max(360, self._message_font_size * 34)
        text_rect = fm.boundingRect(QRect(0, 0, max_w, 600), Qt.TextFlag.TextWordWrap, text)
        card_w = max(140, text_rect.width() + 28)
        card_h = max(36, text_rect.height() + 20)
        left = max(12, min(self.width() - card_w - 12, center_x - card_w // 2))
        top = max(12, min(self.height() - card_h - 12, top_y))
        card = QRect(left, top, card_w, card_h)

        bg = QColor(bg_hex)
        bg.setAlpha(235)
        painter.setPen(QPen(QColor(255, 255, 255, 70), 1.2))
        painter.setBrush(bg)
        painter.drawRoundedRect(card, 12, 12)
        painter.setPen(QColor(fg_hex))
        painter.drawText(
            card.adjusted(14, 10, -14, -10),
            Qt.TextFlag.TextWordWrap | Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            text,
        )
