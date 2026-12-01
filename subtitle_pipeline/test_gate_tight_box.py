"""通用回归：手动精调的水印框(tight)不应被 gates 强制撑高导致误伤。"""
from __future__ import annotations

import os
import sys
import cv2
import numpy as np

ROOT = os.path.dirname(__file__)
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from media_ops import ensure_top_up_watermark_min_h  # noqa: E402


def test_default_grows_short_box():
    """不带 tight：保持原行为（短框撑到最小高度）。"""
    box = {"x": 12, "y": 13, "w": 170, "h": 36, "role": "up_watermark"}
    out = ensure_top_up_watermark_min_h(box, 480, 852)
    assert out["h"] > 36, out


def test_tight_box_preserved():
    """tight:true：用户已按实际水印收紧，不应被撑高。"""
    box = {"x": 12, "y": 13, "w": 170, "h": 36, "role": "up_watermark", "tight": True}
    out = ensure_top_up_watermark_min_h(box, 480, 852)
    assert out["h"] == 36, out
    assert out["x"] == 12 and out["y"] == 13 and out["w"] == 170
