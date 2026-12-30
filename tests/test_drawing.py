"""Unit tests for CanvasDrawer and shape stroke builders (MS Paint / JS Paint)."""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest

from omnis.drawing import CanvasDrawer, build_strokes
from omnis.executor import ActionExecutor


def test_build_strokes_shapes_and_presets() -> None:
    assert len(build_strokes("circle")) == 1
    assert len(build_strokes("circle")[0]) >= 40
    assert len(build_strokes("smiley")) == 4
    assert len(build_strokes("house")) == 3
    assert len(build_strokes("sun")) == 9
    assert len(build_strokes("stick_figure")) == 4
    assert len(build_strokes("heart")) == 1
    assert len(build_strokes("star")) == 1
    assert build_strokes("polyline", points=[[100, 100], [200, 200], [300, 150]]) == [
        [(100.0, 100.0), (200.0, 200.0), (300.0, 150.0)]
    ]
    assert build_strokes("unknown_shape") == []


def test_canvas_drawer_executes_all_preset_strokes(monkeypatch: pytest.MonkeyPatch) -> None:
    ex = ActionExecutor(speed_mode="lightning")
    drawer = CanvasDrawer(ex)
    drag_mock = MagicMock()
    monkeypatch.setattr(drawer, "_stroke_drag", drag_mock)
    monkeypatch.setattr("omnis.drawing.time.sleep", lambda _: None)

    res = drawer.draw_shape("smiley", x=500, y=540, width=200, height=260)
    assert res["ok"] is True
    assert res["strokes_drawn"] == 4
    assert drag_mock.call_count == 4

    bad = drawer.draw_shape("nonexistent")
    assert bad["ok"] is False
