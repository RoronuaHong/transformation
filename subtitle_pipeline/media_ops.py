"""WF-04 enhance / WF-05 compress / WF-06 concat — local ffmpeg only."""

from __future__ import annotations

import base64
import json
import os
import re
import shutil
import subprocess
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from fetch_media import find_ffmpeg
from job_layout import job_media_dir

STRENGTHS = ("light", "medium", "strong")
DEFAULT_STRENGTH = "medium"
DEFAULT_COMPRESS_HEIGHT = 720
DEFAULT_CRF = 28
DEFAULT_AUDIO_K = 96
MIN_CONCAT = 2
REMIX_W = 1080
REMIX_H = 1920
REMIX_TEMPLATE = "vertical_notes"
DEFAULT_INTRO_SEC = 2.5
HARDSUB_CROP_RATIO = 0.14
# 稠密字幕时间轴扫描：全片单 pass 解码底部字幕带，按此帧率取样评分。
# 只判“有没有字幕”用 detect_hardsubs（5 点采样）；要“字幕在哪几秒”必须用稠密扫描。
CAPTION_SCAN_FPS = float(os.environ.get("VITUAL_CAPTION_SCAN_FPS", "2") or 2)
# 0.28 missed BV1P6 bilingual outline caps (~score 0.20–0.27 at t≈8).
CAPTION_SCAN_HIT = 0.20
# 字幕覆盖率超过该比例 → 认为“几乎全程有字幕”，分段重编码毫无意义，直接全程处理。
DENSE_COVERAGE_FULL = float(os.environ.get("VITUAL_CAPTION_FULL_COVERAGE", "0.75") or 0.75)
HARDSUB_VLM_MODEL = os.environ.get("VITUAL_DEHARDSUB_VLM", "gemma4:e2b")
# Multi-model watermark QA (any dirty vote wins). Override with comma list.
HARDSUB_VLM_QA_MODELS = [
    m.strip()
    for m in (
        os.environ.get("VITUAL_DEHARDSUB_VLM_QA_MODELS")
        or "gemma4:e2b,qwen2.5vl:3b"
    ).split(",")
    if m.strip()
]
DEHARDSUB_MODES = ("auto", "vlm", "band", "delogo", "fill", "crop")
DEHARDSUB_ENGINES = ("lama", "ocr_telea")
POSTPROC_MODES = ("fast", "balanced", "quality")
DEFAULT_DEHARDSUB_ENGINE = (
    str(os.environ.get("VITUAL_DEHARDSUB_ENGINE", "ocr_telea") or "ocr_telea").strip().lower()
)


def _default_dehardsub_engine_for(src) -> str:
    """来源判定默认去字幕引擎。

    B站 任务（路径含 bilibili / BV号 / b23）走 ``ocr_telea``（白字硬字幕首选路线，
    避免 STTN tiles 平灰块）。其余内容沿用全局默认（现已是 ``ocr_telea``，
    2026-10-22 起定为默认首选：OCR 细字形洞 + TELEA 逐帧填充，优于 STTN 平灰块）。
    STTN 已彻底移除（不再有任何引擎/回退路径）。
    """
    s = str(src).lower().replace("\\", "/")
    if "bilibili" in s or "bv1" in s or "b23" in s:
        return "ocr_telea"
    return DEFAULT_DEHARDSUB_ENGINE
DEFAULT_CLEAN_PASSES = max(1, int(os.environ.get("VITUAL_CLEAN_PASSES", "2") or 2))
# 去马赛克引擎：
#   lama（优先通用）= LaMa ONNX 单帧填洞（身体/屏幕/文字块/任意马赛克）
#   codeformer = 仅人脸 ROI
#   opencv = 中值/inpaint 兜底
DEMOSAIC_ENGINES = ("opencv", "codeformer", "lama")
DEFAULT_DEMOSAIC_ENGINE = (
    str(os.environ.get("VITUAL_DEMOSAIC_ENGINE", "lama") or "lama").strip().lower()
)
# 去模糊引擎：走 ONNX（mmcv/BasicVSR++ 在本环境装不上）。
# basicvsr++ 为别名，实际复用 realesrgan 的超分去模糊权重。
DEBLUR_ENGINES = ("realesrgan", "basicvsr++")
DEFAULT_DEBLUR_ENGINE = (
    str(os.environ.get("VITUAL_DEBLUR_ENGINE", "realesrgan") or "realesrgan")
    .strip()
    .lower()
)
CLIPS_META_NAME = "clips_meta.json"


class MediaOpsError(ValueError):
    """Invalid media-workflow options or missing inputs."""


def job_concat_dir(work_dir: Path) -> Path:
    d = job_media_dir(work_dir) / "concat"
    d.mkdir(parents=True, exist_ok=True)
    return d


def job_enhance_dir(work_dir: Path) -> Path:
    d = job_media_dir(work_dir) / "enhance"
    d.mkdir(parents=True, exist_ok=True)
    return d


def job_compress_dir(work_dir: Path) -> Path:
    d = job_media_dir(work_dir) / "compress"
    d.mkdir(parents=True, exist_ok=True)
    return d


def job_remix_dir(work_dir: Path) -> Path:
    d = job_media_dir(work_dir) / "remix"
    d.mkdir(parents=True, exist_ok=True)
    return d


def job_dehardsub_dir(work_dir: Path) -> Path:
    d = job_media_dir(work_dir) / "dehardsub"
    d.mkdir(parents=True, exist_ok=True)
    return d


def job_deblur_dir(work_dir: Path) -> Path:
    d = job_media_dir(work_dir) / "deblur"
    d.mkdir(parents=True, exist_ok=True)
    return d


def list_clip_mp4s(work_dir: Path) -> list[Path]:
    clips = job_media_dir(work_dir) / "clips"
    if not clips.is_dir():
        return []
    return sorted(p for p in clips.glob("range_*.mp4") if p.is_file() and p.stat().st_size > 800)


def _pick_mode(src: dict[str, Any]) -> str:
    raw = str(src.get("postproc_mode") or src.get("mode") or "balanced").strip().lower()
    if raw not in POSTPROC_MODES:
        return "balanced"
    return raw


def _mode_default(src: dict[str, Any], mode: str, key: str, default: Any) -> Any:
    if key in src and src.get(key) is not None:
        return src.get(key)
    table: dict[str, dict[str, Any]] = {
        "fast": {
            "enhance_max_height": 720,
            "dehardsub_mode": "fill",
            "dehardsub_passes": 1,
            "dehardsub_demosaic": False,
            "dehardsub_engine": "ocr_telea",
            "deblur_demosaic": False,
                "dehardsub_polish_residual_floor": 1.0,
                "dehardsub_dialogue_short_route": "flat",
        },
        "balanced": {
            "enhance_max_height": 720,
            "dehardsub_mode": "band",
            "dehardsub_passes": 1,
            "dehardsub_demosaic": False,
            "dehardsub_engine": "ocr_telea",
            "deblur_demosaic": False,
                "dehardsub_polish_residual_floor": 0.02,
                "dehardsub_dialogue_short_route": "flat",
        },
        "quality": {
            "enhance_max_height": 1080,
            "dehardsub_mode": "auto",
            "dehardsub_passes": 1,
            "dehardsub_demosaic": True,
            "dehardsub_engine": "ocr_telea",
            "deblur_demosaic": True,
            # up_watermark may OCR-empty → boxfill; residual LaMa polish still helps logos.
            "dehardsub_polish_residual_floor": 0.02,
            "dehardsub_dialogue_short_route": "auto",
        },
    }
    return table.get(mode, {}).get(key, default)


def normalize_media_opts(raw: dict | None = None) -> dict[str, Any]:
    src = raw if isinstance(raw, dict) else {}
    postproc_mode = _pick_mode(src)
    strength = str(src.get("enhance_strength") or DEFAULT_STRENGTH).strip().lower()
    if strength not in STRENGTHS:
        strength = DEFAULT_STRENGTH
    try:
        height = int(src.get("compress_height", DEFAULT_COMPRESS_HEIGHT))
    except (TypeError, ValueError):
        height = DEFAULT_COMPRESS_HEIGHT
    if height < 0:
        height = 0
    if height not in (0, 480, 720, 1080, 1440):
        height = DEFAULT_COMPRESS_HEIGHT
    try:
        crf = int(src.get("compress_crf", DEFAULT_CRF))
    except (TypeError, ValueError):
        crf = DEFAULT_CRF
    crf = max(18, min(32, crf))
    try:
        max_h = int(_mode_default(src, postproc_mode, "enhance_max_height", 1080))
    except (TypeError, ValueError):
        max_h = 1080
    max_h = max(240, min(2160, max_h))
    burn = src.get("remix_burn_subs", True)
    if isinstance(burn, str):
        burn = burn.strip().lower() not in ("0", "false", "no", "off")
    try:
        intro = float(src.get("remix_intro_sec", DEFAULT_INTRO_SEC))
    except (TypeError, ValueError):
        intro = DEFAULT_INTRO_SEC
    intro = max(0.0, min(8.0, intro))
    crop_raw = src.get("remix_crop_hardsubs", True)
    if isinstance(crop_raw, str):
        crop_raw = crop_raw.strip().lower() not in ("0", "false", "no", "off")
    title = str(src.get("remix_title") or "").strip()
    remix_lang = str(src.get("remix_lang") or "").strip() or None
    force_dehardsub = src.get("dehardsub_force", False)
    if isinstance(force_dehardsub, str):
        force_dehardsub = force_dehardsub.strip().lower() not in ("0", "false", "no", "off")
    require_confirm = src.get("dehardsub_require_confirm", True)
    if isinstance(require_confirm, str):
        require_confirm = require_confirm.strip().lower() not in (
            "0", "false", "no", "off"
        )
    try:
        dehardsub_ratio = float(src.get("dehardsub_ratio", HARDSUB_CROP_RATIO))
    except (TypeError, ValueError):
        dehardsub_ratio = HARDSUB_CROP_RATIO
    dehardsub_ratio = max(0.06, min(0.28, float(dehardsub_ratio)))
    dehardsub_mode = str(
        _mode_default(src, postproc_mode, "dehardsub_mode", "auto") or "auto"
    ).strip().lower()
    if dehardsub_mode not in DEHARDSUB_MODES:
        dehardsub_mode = "auto"
    dehardsub_vlm_model = str(
        src.get("dehardsub_vlm_model") or HARDSUB_VLM_MODEL
    ).strip() or HARDSUB_VLM_MODEL
    try:
        dehardsub_passes = int(
            _mode_default(src, postproc_mode, "dehardsub_passes", DEFAULT_CLEAN_PASSES)
        )
    except (TypeError, ValueError):
        dehardsub_passes = DEFAULT_CLEAN_PASSES
    dehardsub_passes = max(1, min(6, dehardsub_passes))
    demosaic = _mode_default(src, postproc_mode, "dehardsub_demosaic", True)
    if isinstance(demosaic, str):
        demosaic = demosaic.strip().lower() not in ("0", "false", "no", "off")
    dehardsub_engine = str(
        _mode_default(src, postproc_mode, "dehardsub_engine", DEFAULT_DEHARDSUB_ENGINE)
        or DEFAULT_DEHARDSUB_ENGINE
    ).strip().lower()
    if dehardsub_engine not in DEHARDSUB_ENGINES:
        dehardsub_engine = "ocr_telea"
    dialogue_short_route = str(
        _mode_default(src, postproc_mode, "dehardsub_dialogue_short_route", "auto") or "auto"
    ).strip().lower()
    if dialogue_short_route not in ("auto", "flat", "tiles"):
        dialogue_short_route = "auto"
    try:
        dehardsub_polish_residual_floor = float(
            _mode_default(src, postproc_mode, "dehardsub_polish_residual_floor", 0.012)
        )
    except (TypeError, ValueError):
        dehardsub_polish_residual_floor = 0.012
    dehardsub_polish_residual_floor = max(0.0, min(1.0, dehardsub_polish_residual_floor))
    demosaic_engine = str(
        src.get("dehardsub_demosaic_engine")
        or src.get("deblur_demosaic_engine")
        or DEFAULT_DEMOSAIC_ENGINE
    ).strip().lower()
    if demosaic_engine not in DEMOSAIC_ENGINES:
        demosaic_engine = "lama"
    deblur = src.get("deblur", False)
    if isinstance(deblur, str):
        deblur = deblur.strip().lower() not in ("0", "false", "no", "off")
    deblur_engine = str(
        src.get("deblur_engine") or DEFAULT_DEBLUR_ENGINE
    ).strip().lower()
    if deblur_engine not in DEBLUR_ENGINES:
        deblur_engine = DEFAULT_DEBLUR_ENGINE
    # Product: 「去模糊」= 去马赛克 + 超分去模糊；默认开 demosaic。
    # 「去烧录字幕」也默认顺带 demosaic（dehardsub_demosaic）。
    deblur_demosaic = _mode_default(src, postproc_mode, "deblur_demosaic", True)
    if isinstance(deblur_demosaic, str):
        deblur_demosaic = deblur_demosaic.strip().lower() not in (
            "0",
            "false",
            "no",
            "off",
        )
    plats_raw = src.get("publish_platforms") or []
    if isinstance(plats_raw, str):
        plats_raw = [p.strip() for p in plats_raw.replace(";", ",").split(",") if p.strip()]
    if not isinstance(plats_raw, list):
        plats_raw = []
    from publish_accounts import PUBLISH_PLATFORMS

    plats = []
    for item in plats_raw:
        p = str(item).strip().lower()
        if p in PUBLISH_PLATFORMS and p not in plats:
            plats.append(p)
    return {
        "enhance_strength": strength,
        "enhance_max_height": max_h,
        "compress_height": height,
        "compress_crf": crf,
        "remix_burn_subs": bool(burn),
        "remix_intro_sec": intro,
        "remix_crop_hardsubs": bool(crop_raw),
        "remix_title": title,
        "remix_lang": remix_lang,
        "postproc_mode": postproc_mode,
        "dehardsub_force": bool(force_dehardsub),
        "dehardsub_require_confirm": bool(require_confirm),
        "dehardsub_ratio": dehardsub_ratio,
        "dehardsub_mode": dehardsub_mode,
        "dehardsub_vlm_model": dehardsub_vlm_model,
        "dehardsub_passes": dehardsub_passes,
        "dehardsub_demosaic": bool(demosaic),
        "dehardsub_engine": dehardsub_engine,
        "dehardsub_polish_residual_floor": dehardsub_polish_residual_floor,
        "dehardsub_dialogue_short_route": dialogue_short_route,
        "dehardsub_demosaic_engine": demosaic_engine,
        "deblur": bool(deblur),
        "deblur_engine": deblur_engine,
        "deblur_demosaic": bool(deblur_demosaic),
        "deblur_demosaic_engine": demosaic_engine,
        "publish_platforms": plats,
    }


def even_height_vf(max_height: int) -> str:
    h = max(240, int(max_height))
    return f"scale=-2:trunc(min(ih\\,{h})/2)*2"


def enhance_vf(strength: str = DEFAULT_STRENGTH, max_height: int = 1080) -> str:
    cap = even_height_vf(max_height)
    s = (strength or DEFAULT_STRENGTH).strip().lower()
    if s == "light":
        return f"unsharp=5:5:0.5:5:5:0.0,{cap}"
    if s == "strong":
        return f"scale=iw*1.5:-2:flags=lanczos,unsharp=5:5:1.2:5:5:0.0,{cap}"
    return f"unsharp=5:5:1.0:5:5:0.0,{cap}"


def compress_vf(max_height: int) -> str | None:
    if int(max_height) <= 0:
        return None
    return even_height_vf(max_height)


def concat_filter(count: int, height: int = 720) -> str:
    n = int(count)
    if n < MIN_CONCAT:
        raise MediaOpsError(f"concat needs at least {MIN_CONCAT} clips")
    h = max(240, int(height) or DEFAULT_COMPRESS_HEIGHT)
    even = f"trunc({h}/2)*2"
    parts: list[str] = []
    for i in range(n):
        parts.append(
            f"[{i}:v]scale=-2:{even},setsar=1,fps=30,format=yuv420p,setpts=PTS-STARTPTS[v{i}]"
        )
        parts.append(
            f"[{i}:a]aresample=44100:async=1,aformat=sample_fmts=fltp:channel_layouts=stereo,"
            f"asetpts=PTS-STARTPTS[a{i}]"
        )
    pairs = "".join(f"[v{i}][a{i}]" for i in range(n))
    parts.append(f"{pairs}concat=n={n}:v=1:a=1[v][a]")
    return ";".join(parts)


def wrap_title(text: str, width: int = 16, max_lines: int = 4) -> list[str]:
    """Greedy wrap for 9:16 title cards (one CJK/latin char = one column)."""
    t = " ".join((text or "").split())
    if not t:
        return []
    chunks: list[str] = []
    rest = t
    while rest and len(chunks) < max_lines:
        if len(rest) <= width:
            chunks.append(rest)
            rest = ""
            break
        chunks.append(rest[:width])
        rest = rest[width:]
    if rest:
        last = chunks[-1] if chunks else ""
        chunks[-1] = last[: max(1, width - 1)] + "…"
    return chunks


def ass_escape(text: str) -> str:
    return (
        (text or "")
        .replace("\\", r"\\")
        .replace("{", r"\{")
        .replace("}", r"\}")
        .replace("\n", r"\N")
    )


def hardsub_crop_vf(ratio: float = HARDSUB_CROP_RATIO) -> str:
    """Legacy: drop the bottom band (shrinks frame). Prefer delogo on a tight box."""
    keep = max(0.5, min(0.95, 1.0 - float(ratio)))
    return f"crop=iw:trunc(ih*{keep}/2)*2:0:0"


def probe_video_wh(path: Path) -> tuple[int, int] | None:
    """Return (width, height) from ffmpeg -i probe."""
    if not path.is_file():
        return None
    try:
        ffmpeg = find_ffmpeg()
    except FileNotFoundError:
        return None
    r = subprocess.run(
        [ffmpeg, "-hide_banner", "-i", str(path)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    err = (r.stderr or "") + (r.stdout or "")
    m = re.search(r"Stream #.*Video:.*?,\s*(\d{2,5})x(\d{2,5})", err)
    if not m:
        return None
    return int(m.group(1)), int(m.group(2))


def hardsub_band_box(
    width: int,
    height: int,
    ratio: float = HARDSUB_CROP_RATIO,
) -> dict[str, int]:
    """Legacy full-width bottom band (fallback when locate fails)."""
    w = max(2, int(width))
    h = max(2, int(height))
    ratio = max(0.06, min(0.28, float(ratio)))
    band_h = max(8, int(round(h * ratio)))
    if band_h % 2:
        band_h += 1
    band_h = min(band_h, h - 2)
    y = h - band_h
    x = 1
    box_w = max(2, w - 2)
    return {"x": x, "y": y, "w": box_w, "h": band_h, "width": w, "height": h}


def _clamp_delogo_box(box: dict[str, int], width: int, height: int) -> dict[str, int]:
    """ffmpeg delogo needs 1px margin from every edge."""
    w = max(2, int(width))
    h = max(2, int(height))
    x = max(1, min(w - 3, int(box.get("x", 1))))
    y = max(1, min(h - 3, int(box.get("y", 1))))
    bw = max(2, int(box.get("w", 2)))
    bh = max(2, int(box.get("h", 2)))
    if x + bw >= w:
        bw = w - x - 1
    if y + bh >= h:
        bh = h - y - 1
    bw = max(2, bw)
    bh = max(2, bh)
    return {"x": x, "y": y, "w": bw, "h": bh, "width": w, "height": h}


def box_from_norm(
    width: int,
    height: int,
    *,
    x: float,
    y: float,
    w: float,
    h: float,
    pad: float = 0.01,
) -> dict[str, int]:
    """Normalized fractions → pixel box with small padding."""
    x = max(0.0, min(0.98, float(x) - pad))
    y = max(0.0, min(0.98, float(y) - pad * 0.5))
    w = max(0.02, min(1.0 - x, float(w) + 2 * pad))
    h = max(0.02, min(1.0 - y, float(h) + pad))
    return _clamp_delogo_box(
        {
            "x": int(round(x * width)),
            "y": int(round(y * height)),
            "w": int(round(w * width)),
            "h": int(round(h * height)),
        },
        width,
        height,
    )


def hardsub_delogo_vf(width: int, height: int, ratio: float = HARDSUB_CROP_RATIO) -> str:
    """ffmpeg delogo on legacy full-width band."""
    box = hardsub_band_box(width, height, ratio)
    return hardsub_delogo_vf_box(box)


def hardsub_delogo_vf_box(box: dict[str, int]) -> str:
    return f"delogo=x={box['x']}:y={box['y']}:w={box['w']}:h={box['h']}:show=0"


def hardsub_fill_filter(
    width: int,
    height: int,
    ratio: float = HARDSUB_CROP_RATIO,
) -> str:
    """Cover caption band with blurred pixels cloned from just above (full frame)."""
    return hardsub_fill_filter_box(width, height, hardsub_band_box(width, height, ratio))


def hardsub_fill_filter_box(width: int, height: int, box: dict[str, int]) -> str:
    band_h = int(box["h"])
    band_y = int(box["y"])
    src_y = max(0, band_y - max(8, band_h))
    return (
        f"[0:v]split=2[base][ref];"
        f"[ref]crop={width}:{band_h}:0:{src_y},gblur=sigma=14:steps=2[fill];"
        f"[base][fill]overlay=0:{band_y}:format=auto,format=yuv420p[vout]"
    )


def _grab_gray_frame(video: Path, t_sec: float, *, width: int, height: int) -> bytes | None:
    try:
        ffmpeg = find_ffmpeg()
    except FileNotFoundError:
        return None
    cmd = [
        ffmpeg,
        "-hide_banner",
        "-loglevel",
        "error",
        "-ss",
        f"{max(0.0, float(t_sec)):.3f}",
        "-i",
        str(video),
        "-frames:v",
        "1",
        "-vf",
        f"format=gray,scale={width}:{height}",
        "-f",
        "rawvideo",
        "-pix_fmt",
        "gray",
        "pipe:1",
    ]
    r = subprocess.run(cmd, capture_output=True)
    if r.returncode != 0 or not r.stdout or len(r.stdout) != width * height:
        return None
    return r.stdout


def _grab_jpeg_frame(video: Path, t_sec: float, dest: Path) -> Path | None:
    try:
        ffmpeg = find_ffmpeg()
    except FileNotFoundError:
        return None
    dest.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        ffmpeg,
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-ss",
        f"{max(0.0, float(t_sec)):.3f}",
        "-i",
        str(video),
        "-frames:v",
        "1",
        "-q:v",
        "3",
        str(dest),
    ]
    r = subprocess.run(cmd, capture_output=True)
    if r.returncode != 0 or not dest.is_file() or dest.stat().st_size < 200:
        return None
    return dest


def locate_hardsub_box_band(
    video: Path,
    width: int,
    height: int,
) -> dict[str, Any] | None:
    """Locate a tight bottom-center caption box via bright-pixel scan (no LLM)."""
    video = Path(video)
    dur = probe_duration_sec(video) or 0.0
    if dur <= 0.4:
        return None
    aw, ah = 320, 180
    y0s: list[int] = []
    y1s: list[int] = []
    x0s: list[int] = []
    x1s: list[int] = []
    for t in [dur * x for x in (0.15, 0.3, 0.45, 0.6, 0.75, 0.9)]:
        raw = _grab_gray_frame(video, t, width=aw, height=ah)
        if raw is None:
            continue
        # Bottom 22%, center 80% — avoid left tier labels / logos / mid-frame UI.
        y_lo = int(ah * 0.78)
        x_lo, x_hi = int(aw * 0.12), int(aw * 0.88)
        region_w = x_hi - x_lo
        region_h = ah - y_lo
        region = memoryview(raw)
        # row scores
        row_score = [0.0] * region_h
        for ry in range(region_h):
            off = (y_lo + ry) * aw + x_lo
            row = region[off : off + region_w]
            bright = sum(1 for b in row if b >= 205) / max(1, region_w)
            row_score[ry] = bright
        peak = max(row_score) if row_score else 0.0
        if peak < 0.015:
            continue
        thr = max(0.015, peak * 0.4)
        rows = [i for i, s in enumerate(row_score) if s >= thr]
        if not rows:
            continue
        ry0, ry1 = rows[0], rows[-1] + 1
        pad = max(2, (ry1 - ry0) // 2 + 2)
        ry0 = max(0, ry0 - pad)
        ry1 = min(region_h, ry1 + pad)
        col_score = [0.0] * region_w
        for ry in range(ry0, ry1):
            off = (y_lo + ry) * aw + x_lo
            row = region[off : off + region_w]
            for cx, b in enumerate(row):
                if b >= 205:
                    col_score[cx] += 1.0
        cpeak = max(col_score) if col_score else 0.0
        if cpeak <= 0:
            cx0, cx1 = 0, region_w
        else:
            cthr = max(1.0, cpeak * 0.25)
            cols = [i for i, s in enumerate(col_score) if s >= cthr]
            if not cols:
                cx0, cx1 = 0, region_w
            else:
                cx0, cx1 = cols[0], cols[-1] + 1
                cpad = max(4, (cx1 - cx0) // 8)
                cx0 = max(0, cx0 - cpad)
                cx1 = min(region_w, cx1 + cpad)
        y0s.append(y_lo + ry0)
        y1s.append(y_lo + ry1)
        x0s.append(x_lo + cx0)
        x1s.append(x_lo + cx1)
    if not y0s:
        return None
    nx0, nx1 = min(x0s) / aw, max(x1s) / aw
    ny0, ny1 = min(y0s) / ah, max(y1s) / ah
    box = box_from_norm(
        width, height, x=nx0, y=ny0, w=nx1 - nx0, h=ny1 - ny0, pad=0.008
    )
    return {
        "box": box,
        "norm": {"x": nx0, "y": ny0, "w": nx1 - nx0, "h": ny1 - ny0},
        "hits": len(y0s),
        "source": "band",
    }


def _ollama_host() -> str:
    return os.environ.get("OLLAMA_HOST", "http://127.0.0.1:11434").rstrip("/")


def _ollama_vision_bbox(
    jpeg: Path,
    *,
    model: str,
    timeout: int = 180,
) -> dict[str, Any] | None:
    """Ask a local vision model for a normalized subtitle box."""
    b64 = base64.b64encode(jpeg.read_bytes()).decode("ascii")
    prompt = (
        "Locate the white dialogue subtitle near the BOTTOM of the frame "
        "(Chinese/English burned-in caption with outline). "
        "IGNORE logos, watermarks, usernames, and left-side UI labels. "
        'Reply JSON only: {"has_subs":true,"x":0.2,"y":0.85,"w":0.6,"h":0.08} '
        "x,y,w,h are fractions of image width/height; y is usually > 0.72. "
        "If none: {\"has_subs\":false,\"x\":0,\"y\":0,\"w\":0,\"h\":0}."
    )
    body = {
        "model": model,
        "stream": False,
        "format": "json",
        "options": {"temperature": 0.0},
        "messages": [{"role": "user", "content": prompt, "images": [b64]}],
    }
    req = urllib.request.Request(
        f"{_ollama_host()}/api/chat",
        data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, OSError):
        return None
    msg = data.get("message") or {}
    text = (msg.get("content") or "").strip()
    if not text:
        text = (msg.get("thinking") or "").strip()
    if not text:
        return None
    try:
        from pipeline import extract_json_object

        parsed = extract_json_object(text)
    except Exception:
        try:
            parsed = json.loads(text)
        except json.JSONDecodeError:
            m = re.search(r"\{[\s\S]*\}", text)
            if not m:
                return None
            try:
                parsed = json.loads(m.group(0))
            except json.JSONDecodeError:
                return None
    if not isinstance(parsed, dict) or not parsed.get("has_subs"):
        return None
    try:
        x, y, w, h = float(parsed["x"]), float(parsed["y"]), float(parsed["w"]), float(parsed["h"])
    except (KeyError, TypeError, ValueError):
        return None
    # Reject boxes that are clearly not bottom dialogue captions.
    if y < 0.72 or h > 0.22 or w < 0.08 or h < 0.02:
        return None
    if y + h > 1.05:
        return None
    return {"x": x, "y": y, "w": w, "h": h}


def vlm_qa_watermark_crop(
    jpeg: Path,
    *,
    model: str = HARDSUB_VLM_MODEL,
    timeout: int = 90,
) -> dict[str, Any]:
    """Ask local vision model if a corner-watermark crop looks clean.

    Used after up_watermark boxfill so Morphic dark-rect / topL blob / glyph
    ghosts are caught by a real look (``用大模型去看``), not only pixel metrics.
    """
    import base64
    import json
    import re
    import urllib.error
    import urllib.request

    b64 = base64.b64encode(Path(jpeg).read_bytes()).decode("ascii")
    prompt = (
        "This is a TOP-CORNER crop from a video after watermark removal. "
        "Decide if cleanup FAILED. Fail signs: readable logo/text leftover "
        "(including 'Made with Morphic', bilibili, Poootaaaato, @handles), "
        "ghost letter shapes, dark rectangular patch, blurry fog blob, "
        "or smeared inpainting that does not match the background. "
        'Reply JSON only: {"clean":true,"issues":[]} or '
        '{"clean":false,"issues":["dark_rect","ghost_text","fog_blob","logo_left"]}.'
    )
    body = {
        "model": model,
        "stream": False,
        "format": "json",
        "options": {"temperature": 0.0},
        "messages": [{"role": "user", "content": prompt, "images": [b64]}],
    }
    req = urllib.request.Request(
        f"{_ollama_host()}/api/chat",
        data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, OSError) as exc:
        return {"clean": True, "issues": [], "error": str(exc)[:160], "model": model}
    msg = data.get("message") or {}
    text = (msg.get("content") or "").strip() or (msg.get("thinking") or "").strip()
    if not text:
        return {"clean": True, "issues": [], "error": "empty", "model": model}
    try:
        from pipeline import extract_json_object

        parsed = extract_json_object(text)
    except Exception:
        try:
            parsed = json.loads(text)
        except json.JSONDecodeError:
            m = re.search(r"\{[\s\S]*\}", text)
            if not m:
                return {"clean": True, "issues": [], "error": "parse", "model": model}
            try:
                parsed = json.loads(m.group(0))
            except json.JSONDecodeError:
                return {"clean": True, "issues": [], "error": "parse", "model": model}
    if not isinstance(parsed, dict):
        return {"clean": True, "issues": [], "error": "not_dict", "model": model}
    clean = parsed.get("clean")
    if isinstance(clean, str):
        clean = clean.strip().lower() in ("1", "true", "yes", "clean")
    issues = parsed.get("issues") or []
    if not isinstance(issues, list):
        issues = [str(issues)]
    return {
        "clean": bool(clean) if clean is not None else True,
        "issues": [str(x)[:48] for x in issues[:6]],
        "model": model,
    }


def vlm_qa_watermark_crop_multi(
    jpeg: Path,
    *,
    models: list[str] | None = None,
    timeout: int = 45,
) -> dict[str, Any]:
    """Multi-model watermark QA — dirty if **any** model votes failed.

    Single-model checks miss Morphic leftovers (BV1P6). Ensemble gemma4 +
    qwen2.5vl by default; override via ``VITUAL_DEHARDSUB_VLM_QA_MODELS``.
    """
    mods = [m for m in (models or HARDSUB_VLM_QA_MODELS) if m]
    if not mods:
        mods = [HARDSUB_VLM_MODEL]
    votes: list[dict[str, Any]] = []
    issues: list[str] = []
    for mod in mods:
        one = vlm_qa_watermark_crop(jpeg, model=mod, timeout=timeout)
        votes.append(one)
        if one.get("clean") is False:
            for iss in one.get("issues") or []:
                s = str(iss)
                if s and s not in issues:
                    issues.append(s)
    dirty_n = sum(1 for v in votes if v.get("clean") is False)
    # Any dirty vote fails; all-error/empty → treat as clean (metric still runs).
    clean = dirty_n == 0
    return {
        "clean": clean,
        "issues": issues[:8],
        "votes": votes,
        "models": mods,
        "dirty_votes": dirty_n,
    }


def locate_hardsub_box_vlm(
    video: Path,
    width: int,
    height: int,
    *,
    model: str = HARDSUB_VLM_MODEL,
    work_dir: Path | None = None,
) -> dict[str, Any] | None:
    """Sample frames → Ollama vision → union of valid bottom caption boxes."""
    video = Path(video)
    dur = probe_duration_sec(video) or 0.0
    if dur <= 0.4:
        return None
    tmp = Path(work_dir) / "dehardsub" / "_vlm" if work_dir else video.parent / "_vlm_frames"
    tmp.mkdir(parents=True, exist_ok=True)
    norms: list[dict[str, float]] = []
    for i, frac in enumerate((0.25, 0.5, 0.75)):
        jpg = tmp / f"frame_{i}.jpg"
        if _grab_jpeg_frame(video, dur * frac, jpg) is None:
            continue
        hit = _ollama_vision_bbox(jpg, model=model)
        if hit:
            norms.append(hit)
    if not norms:
        return None
    x0 = min(n["x"] for n in norms)
    y0 = min(n["y"] for n in norms)
    x1 = max(n["x"] + n["w"] for n in norms)
    y1 = max(n["y"] + n["h"] for n in norms)
    box = box_from_norm(width, height, x=x0, y=y0, w=x1 - x0, h=y1 - y0, pad=0.012)
    return {
        "box": box,
        "norm": {"x": x0, "y": y0, "w": x1 - x0, "h": y1 - y0},
        "hits": len(norms),
        "samples": 3,
        "model": model,
        "source": "vlm",
    }


def locate_hardsub_box_top_title(
    video: Path,
    width: int,
    height: int,
) -> dict[str, Any] | None:
    """Locate persistent top-left title overlays (yellow/white outlined meme text).

    Dialogue VLM deliberately ignores these; many Bilibili skits keep a static
    title in the top ~22% for the whole clip.
    """
    import cv2
    import numpy as np

    video = Path(video)
    dur = probe_duration_sec(video) or 0.0
    if dur <= 0.4:
        return None
    hits: list[tuple[int, int, int, int]] = []
    for frac in (0.2, 0.45, 0.7):
        raw = _grab_bgr_frame(video, dur * frac)
        if raw is None:
            continue
        if raw.shape[1] != width or raw.shape[0] != height:
            raw = cv2.resize(raw, (width, height), interpolation=cv2.INTER_AREA)
        y1 = max(24, int(height * 0.24))
        x1 = max(48, int(width * 0.78))
        roi = raw[0:y1, 0:x1]
        b, g, r = cv2.split(roi)
        # Prefer yellow title paint; white alone is too noisy (ceilings/windows).
        yellow = (
            (r > 170)
            & (g > 150)
            & (b < 150)
            & ((r.astype(np.int16) + g.astype(np.int16)) > (2 * b.astype(np.int16) + 30))
        )
        mask = yellow.astype(np.uint8) * 255
        mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, np.ones((3, 5), np.uint8), iterations=2)
        mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, np.ones((2, 2), np.uint8), iterations=1)
        if float((mask > 0).mean()) < 0.003 or float((mask > 0).mean()) > 0.28:
            continue
        n_cc, labels, stats, _ = cv2.connectedComponentsWithStats(mask, connectivity=8)
        # Merge left-side yellow components into one title strip (don't keep only the largest glyph).
        keep: list[tuple[int, int, int, int]] = []
        for i in range(1, n_cc):
            area = int(stats[i, cv2.CC_STAT_AREA])
            if area < 40:
                continue
            bx = int(stats[i, cv2.CC_STAT_LEFT])
            by = int(stats[i, cv2.CC_STAT_TOP])
            bw = int(stats[i, cv2.CC_STAT_WIDTH])
            bh = int(stats[i, cv2.CC_STAT_HEIGHT])
            if bx > int(x1 * 0.55):
                continue
            if bh > int(y1 * 0.9):
                continue
            keep.append((bx, by, bx + bw, by + bh))
        if not keep:
            continue
        bx0 = min(k[0] for k in keep)
        by0 = min(k[1] for k in keep)
        bx1 = max(k[2] for k in keep)
        by1 = max(k[3] for k in keep)
        if (bx1 - bx0) < 40 or (by1 - by0) < 16:
            continue
        if (bx1 - bx0) > int(x1 * 0.92):
            continue
        pad_x, pad_y = 14, 10
        hits.append(
            (
                max(0, bx0 - pad_x),
                max(0, by0 - pad_y),
                min(x1, bx1 + pad_x),
                min(y1, by1 + pad_y),
            )
        )
    if len(hits) < 2:
        return None
    x0 = min(h[0] for h in hits)
    y0 = min(h[1] for h in hits)
    x1 = max(h[2] for h in hits)
    y1 = max(h[3] for h in hits)
    # Reject absurdly wide "titles" (ceiling reflections / UI chrome).
    if (x1 - x0) > int(width * 0.72):
        return None
    box = clamp_hardsub_box(
        {"x": x0, "y": y0, "w": max(8, x1 - x0), "h": max(8, y1 - y0)},
        width,
        height,
        zone="top",
        max_h_ratio=0.16,
        max_h_px=160,
    )
    return {
        "box": box,
        "norm": {
            "x": box["x"] / width,
            "y": box["y"] / height,
            "w": box["w"] / width,
            "h": box["h"] / height,
        },
        "hits": len(hits),
        "source": "top_title",
        "zone": "top",
        "role": "title",
    }


def locate_hardsub_box_watermark(
    video: Path,
    width: int,
    height: int,
) -> dict[str, Any] | None:
    """Bottom-right channel watermark / bilibili credit (optional burn-in)."""
    import cv2
    import numpy as np

    video = Path(video)
    dur = probe_duration_sec(video) or 0.0
    if dur <= 0.4:
        return None
    hits: list[tuple[int, int, int, int]] = []
    for frac in (0.3, 0.55, 0.8):
        raw = _grab_bgr_frame(video, dur * frac)
        if raw is None:
            continue
        if raw.shape[1] != width or raw.shape[0] != height:
            raw = cv2.resize(raw, (width, height), interpolation=cv2.INTER_AREA)
        y0 = int(height * 0.88)
        x0 = int(width * 0.68)
        roi = raw[y0:height, x0:width]
        gray = cv2.cvtColor(roi, cv2.COLOR_BGR2GRAY)
        # Watermarks are often thin bright glyphs with a dark outline. Prefer a
        # tighter lower-right ROI and accept either bright fill or bright edge
        # strokes near dark pixels so faint outlined credits are still caught.
        bright = gray >= 185
        dark = gray <= 105
        near_dark = cv2.dilate(dark.astype(np.uint8), np.ones((3, 3), np.uint8), iterations=1) > 0
        edge = cv2.morphologyEx(gray, cv2.MORPH_GRADIENT, np.ones((3, 3), np.uint8))
        mask = ((bright & near_dark) | (bright & (edge >= 20))).astype(np.uint8) * 255
        mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, np.ones((2, 4), np.uint8), iterations=1)
        mask = cv2.dilate(mask, np.ones((2, 2), np.uint8), iterations=1)
        frac_m = float((mask > 0).mean())
        if frac_m < 0.001 or frac_m > 0.18:
            continue
        n_cc, labels, stats, _ = cv2.connectedComponentsWithStats(mask, connectivity=8)
        keep = np.zeros_like(mask)
        for i in range(1, n_cc):
            area = int(stats[i, cv2.CC_STAT_AREA])
            if area < 16:
                continue
            bx = int(stats[i, cv2.CC_STAT_LEFT])
            by = int(stats[i, cv2.CC_STAT_TOP])
            bw = int(stats[i, cv2.CC_STAT_WIDTH])
            bh = int(stats[i, cv2.CC_STAT_HEIGHT])
            if bx + bw < int(roi.shape[1] * 0.45):
                continue
            if by + bh < int(roi.shape[0] * 0.18):
                continue
            keep[labels == i] = 255
        ys, xs = np.where(keep > 0)
        if len(xs) < 16:
            continue
        pad = 8
        hits.append(
            (
                x0 + max(0, int(xs.min()) - pad),
                y0 + max(0, int(ys.min()) - pad),
                x0 + min(roi.shape[1], int(xs.max()) + pad + 1),
                y0 + min(roi.shape[0], int(ys.max()) + pad + 1),
            )
        )
    if not hits:
        return None
    x0 = min(h[0] for h in hits)
    y0 = min(h[1] for h in hits)
    x1 = max(h[2] for h in hits)
    y1 = max(h[3] for h in hits)
    if len(hits) == 1 and (x1 - x0) < max(48, width // 24):
        return None
    box = clamp_hardsub_box(
        {"x": x0, "y": y0, "w": max(8, x1 - x0), "h": max(8, y1 - y0)},
        width,
        height,
        zone="bottom",
        max_h_ratio=0.08,
        max_h_px=90,
        min_y_ratio=0.85,
    )
    return {
        "box": box,
        "norm": {
            "x": box["x"] / width,
            "y": box["y"] / height,
            "w": box["w"] / width,
            "h": box["h"] / height,
        },
        "hits": len(hits),
        "source": "watermark",
        "zone": "bottom",
        "role": "watermark",
    }


def locate_hardsub_box_up_watermark(
    video: Path,
    width: int,
    height: int,
    *,
    side: str = "right",
) -> dict[str, Any] | None:
    """Top-corner UP-master watermark (e.g. Bilibili / Morphic credit).

    The generic top-title detector only catches yellow text in the top-LEFT and
    the bottom-right detector only covers the lower corner, so the persistent
    top-right copyright credit is currently missed entirely (visible in clean
    output). Scan the top-corner ROI for bright outlined glyphs (white/colored)
    and return a static region.

    Sampling includes early fracs (watermarks are usually present from t≈0).
    ROI depth is ~10%H so soft logo underbellies (Morphic ~y42–52 on 480p) are
    not clipped; top-band clustering still rejects avatar / UI rows below.
    """
    import cv2
    import numpy as np

    video = Path(video)
    dur = probe_duration_sec(video) or 0.0
    if dur <= 0.4:
        return None
    left = str(side).strip().lower() == "left"
    # Early + mid + late: BV1P6 corner marks are solid at frac≈0.05; old
    # (0.3,0.55,0.8) never saw the leftmost Poootaaaato glyph extent.
    sample_fracs = (0.05, 0.12, 0.22, 0.38, 0.55, 0.72, 0.88)
    hits: list[tuple[int, int, int, int]] = []
    for frac in sample_fracs:
        raw = _grab_bgr_frame(video, dur * frac)
        if raw is None:
            continue
        if raw.shape[1] != width or raw.shape[0] != height:
            raw = cv2.resize(raw, (width, height), interpolation=cv2.INTER_AREA)
        y0 = max(0, int(height * 0.002))
        # 0.05H≈24px on 480p clipped Morphic underbelly; 0.10H≈48 covers it
        # while top-band clustering still stops before avatars (~y>55).
        y1 = max(y0 + 28, min(height, int(round(height * 0.10))))
        # Keep each side in its corner half — a 0.58W left ROI swallowed mid-frame
        # highlights and ballooned Poootaaaato to w≈445 on BV1P6.
        x0 = 0 if left else int(width * 0.50)
        x1 = int(width * 0.48) if left else width
        roi = raw[y0:y1, x0:x1]
        gray = cv2.cvtColor(roi, cv2.COLOR_BGR2GRAY)
        # Soft translucent credits often sit 165–185; keep edge/outline gate so
        # bright walls don't flood the mask.
        bright = gray >= 165
        dark = gray <= 110
        near_dark = cv2.dilate(dark.astype(np.uint8), np.ones((3, 3), np.uint8), iterations=1) > 0
        edge = cv2.morphologyEx(gray, cv2.MORPH_GRADIENT, np.ones((3, 3), np.uint8))
        mask = ((bright & near_dark) | (bright & (edge >= 16))).astype(np.uint8) * 255
        mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, np.ones((2, 5), np.uint8), iterations=1)
        mask = cv2.dilate(mask, np.ones((2, 2), np.uint8), iterations=1)
        frac_m = float((mask > 0).mean())
        if frac_m < 0.0008 or frac_m > 0.28:
            continue
        n_cc, labels, stats, _ = cv2.connectedComponentsWithStats(mask, connectivity=8)
        keep = np.zeros_like(mask)
        rw = int(roi.shape[1])
        for i in range(1, n_cc):
            area = int(stats[i, cv2.CC_STAT_AREA])
            if area < 12:
                continue
            bx = int(stats[i, cv2.CC_STAT_LEFT])
            bw = int(stats[i, cv2.CC_STAT_WIDTH])
            by = int(stats[i, cv2.CC_STAT_TOP])
            bh = int(stats[i, cv2.CC_STAT_HEIGHT])
            # Reject tall mid-ROI blobs (ceiling lamps / UI) — logos are short.
            if bh > max(22, int((y1 - y0) * 0.72)):
                continue
            # Corner preference: left keeps near-left mass; right keeps near-right.
            if left:
                if bx > int(rw * 0.78):
                    continue
            elif bx + bw < int(rw * 0.18):
                continue
            # Prefer components that touch the outer edge of the corner.
            if left and (bx > int(rw * 0.55)) and area < 80:
                continue
            if (not left) and (bx + bw < int(rw * 0.45)) and area < 80:
                continue
            keep[labels == i] = 255
        # 只取【最顶部】的字行簇：UP 水印文字在头像/在线人数/关闭按钮的上方，
        # 直接取并集会把那些大块亮色内容一并纳入框，STTN 会把头像涂抹毁掉
        # （实测 clip15 clean 顶部头像/1853 计数被涂成白色色块）。
        ys_all, _ = np.where(keep > 0)
        if len(ys_all) < 12:
            continue
        rh = keep.shape[0]
        row_proj = np.zeros(rh, dtype=int)
        np.add.at(row_proj, ys_all, 1)
        clusters: list[list[int]] = []
        start = None
        for yi in range(rh):
            if row_proj[yi] > 0:
                if start is None:
                    start = yi
            elif start is not None:
                clusters.append([start, yi])
                start = None
        if start is not None:
            clusters.append([start, rh])
        if not clusters:
            continue
        merged_c = [list(clusters[0])]
        for c in clusters[1:]:
            # 间距阈值 3：文字行与下方头像行通常只隔 ~4px，阈值大了会把头像
            # 一并并进顶部簇（实测 clip15 框被撑到 y38-128 连头像一起毁）。
            if c[0] - merged_c[-1][1] < 3:
                merged_c[-1][1] = c[1]
            else:
                merged_c.append(list(c))
        top_band = merged_c[0]
        # Cap band height so a merged logo+halo stays a thin strip.
        max_band = max(18, min(rh, int(round(height * 0.095))))
        if top_band[1] - top_band[0] > max_band:
            top_band = [top_band[0], top_band[0] + max_band]
        keep = keep[top_band[0] : top_band[1], :]
        ys, xs = np.where(keep > 0)
        if len(xs) < 12:
            continue
        pad_x = 10
        pad_y = 6
        # 注意 keep 已被切成顶部字行带，ys 相对 top_band[0]，需加回偏移。
        hx0 = x0 + max(0, int(xs.min()) - pad_x)
        hy0 = y0 + top_band[0] + max(0, int(ys.min()) - pad_y)
        hx1 = x0 + min(roi.shape[1], int(xs.max()) + pad_x + 1)
        hy1 = y0 + top_band[0] + min(keep.shape[0], int(ys.max()) + pad_y + 1)
        # Anchor to the outer corner so soft left logo stems (x≈8–20) are
        # not lost when mid-string glyphs dominate the CC mass.
        if left:
            hx0 = min(hx0, max(0, x0 + int(xs.min()) - pad_x))
            if int(xs.min()) <= max(14, int(rw * 0.08)):
                hx0 = 0
        else:
            if int(xs.max()) >= rw - max(14, int(rw * 0.08)):
                hx1 = width
        hits.append((hx0, hy0, hx1, hy1))
    if not hits:
        return None
    # Robust union: drop a single outlier hit that is >2× taller/wider than the
    # median (scene-text flash in one sample).
    def _hw(hh: tuple[int, int, int, int]) -> tuple[int, int]:
        return max(1, hh[2] - hh[0]), max(1, hh[3] - hh[1])

    ws = sorted(_hw(h)[0] for h in hits)
    hs = sorted(_hw(h)[1] for h in hits)
    med_w, med_h = ws[len(ws) // 2], hs[len(hs) // 2]
    stable = [
        h
        for h in hits
        if _hw(h)[0] <= med_w * 2.2 + 20 and _hw(h)[1] <= med_h * 2.0 + 10
    ] or hits
    # Prefer the *tight* corner envelope: take the median outer edge and the
    # 75th-percentile inward edge so one wide sample can't dominate.
    if left:
        x0s = sorted(h[0] for h in stable)
        x1s = sorted(h[2] for h in stable)
        y0s = sorted(h[1] for h in stable)
        y1s = sorted(h[3] for h in stable)
        x0a = x0s[0]  # leftmost outer
        x1a = x1s[max(0, (len(x1s) * 3) // 4)]  # p75 inward
        y0a = y0s[0]
        y1a = y1s[max(0, (len(y1s) * 3) // 4)]
        if x0a <= 6:
            x0a = 0
    else:
        x0s = sorted(h[0] for h in stable)
        x1s = sorted(h[2] for h in stable)
        y0s = sorted(h[1] for h in stable)
        y1s = sorted(h[3] for h in stable)
        x0a = x0s[min(len(x0s) - 1, len(x0s) // 4)]  # p25 inward
        x1a = x1s[-1]
        y0a = y0s[0]
        y1a = y1s[max(0, (len(y1s) * 3) // 4)]
        if x1a >= width - 6:
            x1a = width
    # Cap corner strip width — logos rarely span >42% of the frame.
    max_w = max(96, int(round(width * 0.42)))
    if x1a - x0a > max_w:
        if left:
            x1a = x0a + max_w
        else:
            x0a = x1a - max_w
    box = clamp_hardsub_box(
        {"x": x0a, "y": y0a, "w": max(8, x1a - x0a), "h": max(8, y1a - y0a)},
        width,
        height,
        zone="top",
        max_h_ratio=0.14,
        max_h_px=96,
        min_y_ratio=0.0,
    )
    # D4: never ship h≈28 top strips — logo underbelly spills outside (BV1P6).
    box = ensure_top_up_watermark_min_h(box, width, height)
    return {
        "box": box,
        "norm": {
            "x": box["x"] / width,
            "y": box["y"] / height,
            "w": box["w"] / width,
            "h": box["h"] / height,
        },
        "hits": len(stable),
        "source": "up_watermark",
        "zone": "top",
        "role": "up_watermark",
        "side": "left" if left else "right",
    }


def top_up_watermark_min_h(height: int) -> int:
    """Minimum top-strip height: ~v2 thin bar (≥32 on ≥400p), else ~8%H.

    min_h=48 grew process boxes to h≈58 and copyfill pasted a thick forehead
    band (BV1P6 visual vs clean_demo_v2). Prefer thin strip like v2 h≈28–40.
    """
    ratio = max(8, int(round(int(height) * 0.08)))
    if int(height) >= 400:
        return max(32, ratio)
    return ratio


def ensure_top_up_watermark_min_h(
    box: dict[str, int],
    width: int,
    height: int,
    *,
    min_h_ratio: float = 0.10,
    min_h_px: int | None = None,
) -> dict[str, int]:
    """Grow short top-edge up_watermark boxes so glyphs+outline fit.

    ``tight=True`` marks a manually refined box whose ink was measured from the
    source frame (e.g. a 480x852 portrait where the watermark is only ~27px but
    the generic 10%%H rule would force 85px and erase 58px of real sky).  Such
    boxes are returned unchanged: respect the human measurement.
    """
    b = {k: int(box[k]) for k in ("x", "y", "w", "h")}
    if box.get("tight"):
        b["tight"] = True
        return b
    y0 = int(b["y"])
    if y0 > max(4, int(round(height * 0.12))):
        return b
    need = (
        int(min_h_px)
        if min_h_px is not None
        else top_up_watermark_min_h(height)
    )
    need = max(need, int(round(height * float(min_h_ratio))))
    need = min(need, max(8, height - y0))
    if int(b["h"]) < need:
        b["h"] = need
    # max_h must stay above min_h (0.14×H on short test clips).
    max_h_ratio = max(0.14, (need + 2) / float(max(1, height)))
    return clamp_hardsub_box(
        b,
        width,
        height,
        zone="top",
        max_h_ratio=max_h_ratio,
        max_h_px=max(96, need + 8),
        min_y_ratio=0.0,
    )


def build_dehardsub_gates(
    video: Path,
    boxes: list[dict],
    *,
    width: int | None = None,
    height: int | None = None,
) -> dict[str, Any]:
    """Evaluate confirm/process gates (D4). ``ok`` False → block unless force."""
    video = Path(video)
    wh = probe_video_wh(video) if (width is None or height is None) else (width, height)
    if wh is None:
        return {
            "ok": False,
            "top_min_h_ok": False,
            "outside_box_bright_blobs": 0,
            "spill_warnings": [],
            "reasons": ["cannot_probe_video"],
        }
    width, height = int(wh[0]), int(wh[1])
    # Normalize top boxes before measuring spill.
    norm_boxes: list[dict] = []
    for b in boxes:
        bb = {
            "x": int(b["x"]),
            "y": int(b["y"]),
            "w": int(b["w"]),
            "h": int(b["h"]),
            "role": b.get("role", "dialogue"),
        }
        if b.get("tight"):
            bb["tight"] = True
        if bb["role"] == "up_watermark":
            grown = ensure_top_up_watermark_min_h(bb, width, height)
            grown["role"] = "up_watermark"
            norm_boxes.append(grown)
        else:
            norm_boxes.append(bb)
    spill_warnings = scan_up_watermark_spill(video, norm_boxes)
    top_min_h_ok = True
    reasons: list[str] = []
    need = top_up_watermark_min_h(height)
    for b in norm_boxes:
        if b.get("role") != "up_watermark":
            continue
        if b.get("tight"):
            continue  # 人工按水印实测收紧的框，跳过通用最小高度约束
        if int(b.get("y") or 0) > max(4, int(height * 0.12)):
            continue
        if int(b.get("h") or 0) < need:
            top_min_h_ok = False
            reasons.append(f"top_min_h {b.get('h')}<{need}")
            break
    if spill_warnings:
        reasons.append(f"spill_warnings={len(spill_warnings)}")
    ok = top_min_h_ok and not spill_warnings
    return {
        "ok": ok,
        "top_min_h_ok": top_min_h_ok,
        "outside_box_bright_blobs": len(spill_warnings),
        "spill_warnings": spill_warnings,
        "reasons": reasons,
        "boxes_normalized": norm_boxes,
    }


def scan_up_watermark_spill(
    video: Path,
    boxes: list[dict],
    *,
    spill_px: int = 16,
    bright_thr: int = 180,
    samples: int = 5,
) -> list[dict[str, Any]]:
    """Warn when bright ink below a top up_watermark box rivals ink inside (D4)."""
    import cv2
    import numpy as np

    video = Path(video)
    dur = probe_duration_sec(video) or 0.0
    if dur <= 0.2:
        return []
    wh = probe_video_wh(video)
    if wh is None:
        return []
    width, height = int(wh[0]), int(wh[1])
    fracs = np.linspace(0.15, 0.85, max(3, int(samples)))
    warnings: list[dict[str, Any]] = []
    for i, b in enumerate(boxes):
        if str(b.get("role") or "") != "up_watermark":
            continue
        x, y, w, h = int(b["x"]), int(b["y"]), int(b["w"]), int(b["h"])
        if y > max(4, int(height * 0.12)):
            continue
        ink_in = 0
        ink_sp = 0
        n = 0
        for f in fracs:
            raw = _grab_bgr_frame(video, dur * float(f))
            if raw is None:
                continue
            if raw.shape[1] != width or raw.shape[0] != height:
                raw = cv2.resize(raw, (width, height), interpolation=cv2.INTER_AREA)
            gray = cv2.cvtColor(raw, cv2.COLOR_BGR2GRAY)
            bright = gray > int(bright_thr)
            y1 = min(height, y + h)
            y2 = min(height, y + h + int(spill_px))
            x1 = min(width, x + w)
            ink_in += int(bright[y:y1, x:x1].sum())
            if y2 > y1:
                ink_sp += int(bright[y1:y2, x:x1].sum())
            n += 1
        if n < 1:
            continue
        # Spill comparable to in-box ink → box too short / misaligned.
        if ink_in > 80 and ink_sp > ink_in * 0.45:
            warnings.append(
                {
                    "box_index": i,
                    "box": {"x": x, "y": y, "w": w, "h": h},
                    "ink_in": ink_in,
                    "ink_spill": ink_sp,
                    "spill_px": int(spill_px),
                }
            )
    return warnings


def locate_at_watermarks_ocr(
    video: Path,
    width: int,
    height: int,
    *,
    samples: int = 8,
    min_hits: int = 4,
) -> list[dict[str, Any]]:
    """Persistent ``@xxx`` credits anywhere on frame (UP-master watermarks).

    Corner detectors cover ``XXXbilibili`` and similar static corner marks, but
    creators also burn ``@handle`` into the middle/side of the picture. OCR with
    recognition is required for those: geometry-only detectors cannot separate
    them from legit scene text. Only text repeated at a stable position across
    sampled frames is returned.
    """
    import cv2
    import numpy as np

    try:
        from glyph_detect import _get_ocr
    except Exception:
        return []
    try:
        ocr = _get_ocr()
    except Exception:
        return []
    dur = probe_duration_sec(video) or 0.0
    if dur <= 0.5:
        return []
    clusters: dict[tuple, dict[str, Any]] = {}
    fracs = np.linspace(0.08, 0.92, max(4, int(samples)))
    for f in fracs:
        raw = _grab_bgr_frame(video, dur * float(f))
        if raw is None:
            continue
        if raw.shape[1] != width or raw.shape[0] != height:
            raw = cv2.resize(raw, (width, height), interpolation=cv2.INTER_AREA)
        try:
            res, _ = ocr(raw, use_det=True, use_cls=False, use_rec=True)
        except Exception:
            continue
        for item in res or []:
            if not isinstance(item, (list, tuple)) or len(item) < 3:
                continue
            txt = str(item[1] or "").strip()
            if "@" not in txt:
                continue
            try:
                score = float(item[2])
            except (TypeError, ValueError):
                continue
            if score < 0.25:
                continue
            pts = np.asarray(item[0], dtype=np.float32)
            if pts.ndim != 2 or pts.shape[1] != 2 or pts.shape[0] < 3:
                continue
            x0, y0 = pts.min(axis=0)
            x1, y1 = pts.max(axis=0)
            bx = {
                "x": int(max(0, x0)),
                "y": int(max(0, y0)),
                "w": int(min(width, x1 + 1) - max(0, x0)),
                "h": int(min(height, y1 + 1) - max(0, y0)),
            }
            if bx["w"] < 8 or bx["h"] < 6:
                continue
            # OCR text varies across frames (@0x / @ox / @0x.diabto); the
            # *position* is the stable identity of a burned-in credit.
            key = ("@", int(bx["x"] // 16), int(bx["y"] // 16))
            c = clusters.setdefault(key, {"n": 0, "boxes": []})
            c["n"] += 1
            c["boxes"].append(bx)
    need = max(2, int(min_hits))
    out: list[dict[str, Any]] = []
    for (_txt, _gx, _gy), c in sorted(
        clusters.items(), key=lambda kv: -kv[1]["n"]
    ):
        if c["n"] < need:
            continue
        bs = c["boxes"]
        x0 = min(b["x"] for b in bs)
        y0 = min(b["y"] for b in bs)
        x1 = max(b["x"] + b["w"] for b in bs)
        y1 = max(b["y"] + b["h"] for b in bs)
        pad = 6
        box = {
            "x": int(max(0, x0 - pad)),
            "y": int(max(0, y0 - pad)),
            "w": int(min(width, x1 + pad) - max(0, x0 - pad)),
            "h": int(min(height, y1 + pad) - max(0, y0 - pad)),
        }
        if box["w"] < 8 or box["h"] < 6:
            continue
        cy = box["y"] + box["h"] / 2
        out.append(
            {
                "box": box,
                "norm": {
                    "x": box["x"] / width,
                    "y": box["y"] / height,
                    "w": box["w"] / width,
                    "h": box["h"] / height,
                },
                "hits": int(c["n"]),
                "source": "ocr_at",
                "zone": "top" if cy < height * 0.25 else (
                    "bottom" if cy > height * 0.75 else "middle"
                ),
                "role": "up_watermark",
            }
        )
        if len(out) >= 4:
            break
    return out


def resolve_hardsub_box(
    video: Path,
    width: int,
    height: int,
    *,
    mode: str,
    ratio: float = HARDSUB_CROP_RATIO,
    vlm_model: str = HARDSUB_VLM_MODEL,
    work_dir: Path | None = None,
) -> dict[str, Any]:
    """Pick primary (dialogue) caption box: vlm → band → ratio.

    Prefer ``resolve_hardsub_boxes`` when callers can handle multi-region.
    """
    boxes = resolve_hardsub_boxes(
        video,
        width,
        height,
        mode=mode,
        ratio=ratio,
        vlm_model=vlm_model,
        work_dir=work_dir,
    )
    primary = next((b for b in boxes if b.get("role") == "dialogue"), boxes[0])
    return primary


def expand_dialogue_box_full_line(
    video: Path,
    width: int,
    height: int,
    seed: dict[str, int],
) -> dict[str, int]:
    """Expand/repair dialogue box so a full bottom caption line is covered.

    Band/VLM/tighten often clip long lines or get carved by watermark. Rescan the
    bottom band for outlined white glyphs and take their horizontal union.
    """
    import cv2
    import numpy as np

    dur = probe_duration_sec(video) or 0.0
    if dur <= 0.4:
        return clamp_hardsub_box(seed, width, height, zone="bottom")

    y_lo = int(height * 0.78)
    x_lo = int(width * 0.08)
    x_hi = int(width * 0.92)
    xs0: list[int] = []
    ys0: list[int] = []
    xs1: list[int] = []
    ys1: list[int] = []
    for frac in (0.2, 0.4, 0.55, 0.7, 0.85):
        raw = _grab_bgr_frame(video, dur * frac)
        if raw is None:
            continue
        if raw.shape[1] != width or raw.shape[0] != height:
            raw = cv2.resize(raw, (width, height), interpolation=cv2.INTER_AREA)
        roi = raw[y_lo:height, x_lo:x_hi]
        gray = cv2.cvtColor(roi, cv2.COLOR_BGR2GRAY)
        # White fill + dark outline captions.
        bright = gray >= 200
        dark = gray <= 70
        near_dark = cv2.dilate(dark.astype(np.uint8), np.ones((3, 3), np.uint8), iterations=2) > 0
        mask = (bright & near_dark).astype(np.uint8) * 255
        mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, np.ones((3, 7), np.uint8), iterations=2)
        if float((mask > 0).mean()) < 0.004:
            continue
        # Drop right-edge watermark cluster (far right, short).
        n_cc, labels, stats, _ = cv2.connectedComponentsWithStats(mask, connectivity=8)
        keep = np.zeros_like(mask)
        for i in range(1, n_cc):
            area = int(stats[i, cv2.CC_STAT_AREA])
            if area < 20:
                continue
            bx = int(stats[i, cv2.CC_STAT_LEFT])
            by = int(stats[i, cv2.CC_STAT_TOP])
            bw = int(stats[i, cv2.CC_STAT_WIDTH])
            bh = int(stats[i, cv2.CC_STAT_HEIGHT])
            # Skip small far-right credit blobs.
            if (
                bx > int((x_hi - x_lo) * 0.72)
                and bw < int((x_hi - x_lo) * 0.28)
                and bh < int((height - y_lo) * 0.42)
            ):
                continue
            # Keep tiny bottom-row dots that belong to outlined captions.
            if area < 60 and by < int((height - y_lo) * 0.18):
                continue
            keep[labels == i] = 255
        if int(keep.max()) == 0:
            continue
        ys, xs = np.where(keep > 0)
        if len(xs) < 30:
            continue
        # 只取【最底部字幕簇】作字幕范围：按行投影找连续有字行块，合并间距<45px 的
        # 相邻块（兼容两行字幕）；上方弹幕是独立高位块，被天然排除。逐帧都只取
        # 最底部块，跨帧再取中位(见下)，可抗弹幕每帧漂移的 outlier。
        rh = keep.shape[0]
        row_proj = np.zeros(rh, dtype=int)
        np.add.at(row_proj, ys, 1)
        clusters: list[list[int]] = []
        start = None
        for yi in range(rh):
            if row_proj[yi] > 0:
                if start is None:
                    start = yi
            elif start is not None:
                clusters.append([start, yi])
                start = None
        if start is not None:
            clusters.append([start, rh])
        if not clusters:
            continue
        merged_c = [list(clusters[0])]
        for c in clusters[1:]:
            if c[0] - merged_c[-1][1] < 45:
                merged_c[-1][1] = c[1]
            else:
                merged_c.append(list(c))
        bot = merged_c[-1]
        xs0.append(x_lo + int(xs.min()))
        xs1.append(x_lo + int(xs.max()) + 1)
        ys0.append(y_lo + int(bot[0]))
        ys1.append(y_lo + int(bot[1]))

    if not xs0:
        return clamp_hardsub_box(seed, width, height, zone="bottom")

    # 跨帧取【中位】位置：字幕固定在底部 → 中位即字幕带；弹幕每帧漂移 → 中位抗
    # 1~2 个 outlier。框只贴合字幕本身，不外扩到上方弹幕、也不下探到半透明 UI 栏
    # （UI 栏被纳入正是 clean 在 y1813-1823 涂抹出亮痕的根因）。
    ys0v = int(np.median(ys0))
    ys1v = int(np.median(ys1))
    # 允许底部取更大值以覆盖两行/降部，但仅当距中位 ≤45px（防弹幕 outlier 拉高）。
    cand = [v for v in ys1 if v - ys0v < 45]
    if cand:
        ys1v = max(ys1v, max(cand))
    glyph_h = max(1, ys1v - ys0v)
    pad_x = max(14, (max(xs1) - min(xs0)) // 24)
    pad_y_top = max(12, glyph_h // 3)   # 上留白：覆盖上伸笔画
    pad_y_bot = 8                        # 下留白：仅盖降部，绝不探入半透明 UI 栏(y≥1813)
    box_top = max(y_lo, ys0v - pad_y_top)
    box_bot = min(height, ys1v + pad_y_bot)
    box = {
        "x": max(0, min(xs0) - pad_x),
        "y": box_top,
        "w": min(width, max(xs1) + pad_x) - max(0, min(xs0) - pad_x),
        "h": box_bot - box_top,
    }
    # 宽度与 seed 取并集（防止长行被裁）；高度严格以字幕簇为准，不向 seed 底边生长。
    sx, sy, sw, sh = int(seed["x"]), int(seed["y"]), int(seed["w"]), int(seed["h"])
    x0 = min(box["x"], sx)
    x1 = max(box["x"] + box["w"], sx + sw)
    merged = {
        "x": max(0, x0 - 6),
        "y": max(y_lo, box_top - 4),
        "w": min(width, x1 + 6) - max(0, x0 - 6),
        "h": min(height, box_bot + 2) - max(y_lo, box_top - 4),
    }
    return clamp_hardsub_box(
        merged, width, height, zone="bottom", max_h_ratio=0.14, max_h_px=160
    )


def detect_dialogue_box_ocr(
    video: Path,
    width: int,
    height: int,
    *,
    samples: int = 12,
) -> dict[str, Any] | None:
    """OCR-based dialogue subtitle locator (primary; replaces fragile band scan).

    Samples frames, runs RapidOCR, keeps lower-region text lines, then clusters the
    detected boxes by vertical overlap. The dialogue subtitle is the *bottom-most*
    persistent cluster (largest y-center); on-screen labels and danmaku sit higher up
    and are ignored. Returns ``{"box": {...}, "hits": int, "source": "ocr"}`` or ``None``.
    """
    import cv2
    import numpy as np

    try:
        from glyph_detect import detect_text_boxes, GlyphDetectUnavailable
    except Exception:
        return None
    dur = probe_duration_sec(video) or 0.0
    if dur <= 0.5:
        return None
    boxes: list[dict[str, int]] = []
    fracs = np.linspace(0.08, 0.95, max(4, samples))
    for f in fracs:
        raw = _grab_bgr_frame(video, dur * float(f))
        if raw is None:
            continue
        if raw.shape[1] != width or raw.shape[0] != height:
            raw = cv2.resize(raw, (width, height), interpolation=cv2.INTER_AREA)
        try:
            bs = detect_text_boxes(raw)
        except GlyphDetectUnavailable:
            return None
        except Exception:
            continue
        for b in bs:
            cy = b["y"] + b["h"] / 2
            if cy > height * 0.45:  # lower ~55% only (dialogue subtitle)
                boxes.append({
                    "x": int(b["x"]), "y": int(b["y"]),
                    "w": int(b["w"]), "h": int(b["h"]),
                })
    if len(boxes) < 3:
        return None

    # Cluster by vertical overlap (1D on y). Relative-overlap>0.3 merges the same
    # line across frames into one cluster but keeps distinct lines apart.
    clusters: list[dict] = []
    for b in sorted(boxes, key=lambda q: q["y"]):
        by0, by1 = b["y"], b["y"] + b["h"]
        placed = False
        for c in clusters:
            ov = min(by1, c["y1"]) - max(by0, c["y0"])
            ref = min(by1 - by0, c["y1"] - c["y0"])
            if ov > 0 and (ov / ref) > 0.3:
                c["y0"] = min(c["y0"], by0)
                c["y1"] = max(c["y1"], by1)
                c["xs"].append(b["x"])
                c["xs1"].append(b["x"] + b["w"])
                c["n"] += 1
                placed = True
                break
        if not placed:
            clusters.append({
                "y0": by0, "y1": by1,
                "xs": [b["x"]], "xs1": [b["x"] + b["w"]], "n": 1,
            })
    # A real burnt subtitle persists across many frames (n>=2); lone danmaku won't.
    clusters = [c for c in clusters if c["n"] >= 2]
    if not clusters:
        return None
    # The dialogue subtitle is the bottom-most persistent cluster (largest center).
    best = max(clusters, key=lambda c: (c["y0"] + c["y1"]) / 2)
    y0, y1 = best["y0"], best["y1"]
    if (y1 - y0) < 8:  # a single thin sliver is not a real subtitle line
        return None
    pad_top = max(24, int((y1 - y0) // 3))
    pad_bot = 16
    x0, x1 = min(best["xs"]), max(best["xs1"])
    box = {
        "x": max(1, int(x0 - 10)),
        "y": max(1, int(y0 - pad_top)),
        "w": min(width - 2, int(x1 + 10) - max(1, int(x0 - 10))),
        "h": min(height - 2, int(y1 + pad_bot) - max(1, int(y0 - pad_top))),
    }
    return {
        "box": clamp_hardsub_box(box, width, height, zone="bottom"),
        "hits": len(boxes),
        "source": "ocr",
    }


def resolve_hardsub_boxes(
    video: Path,
    width: int,
    height: int,
    *,
    mode: str,
    ratio: float = HARDSUB_CROP_RATIO,
    vlm_model: str = HARDSUB_VLM_MODEL,
    work_dir: Path | None = None,
) -> list[dict[str, Any]]:
    """Locate all burned-in text regions: dialogue + top title + watermark."""
    mode_s = (mode or "vlm").strip().lower()
    dialogue: dict[str, Any] | None = None
    # OCR primary (2026-10-19): directly locate the burnt subtitle glyph band; far
    # more robust than the brightness band scan that drifted to the wrong strip.
    ocr_d = detect_dialogue_box_ocr(video, width, height)
    if ocr_d and ocr_d.get("box"):
        dialogue = ocr_d
    if dialogue is None:
        if mode_s == "vlm":
            dialogue = locate_hardsub_box_vlm(
                video, width, height, model=vlm_model, work_dir=work_dir
            )
            if dialogue is None:
                dialogue = locate_hardsub_box_band(video, width, height)
        elif mode_s == "band":
            dialogue = locate_hardsub_box_band(video, width, height)

    out: list[dict[str, Any]] = []
    if dialogue and dialogue.get("box"):
        seed = dialogue["box"]
        if dialogue.get("source") == "ocr":
            # OCR already returns the precise glyph band — use it directly; skip the
            # brightness tighten/expand that previously drifted the box off-subtitle.
            full = clamp_hardsub_box(seed, width, height, zone="bottom")
        else:
            tight = tighten_hardsub_box(video, width, height, seed, zone="bottom")
            # Repair clipped long lines (do not trust watermark carve / short VLM).
            full = expand_dialogue_box_full_line(video, width, height, tight)
        row = dict(dialogue)
        row["box_seed"] = {
            "x": int(seed["x"]),
            "y": int(seed["y"]),
            "w": int(seed["w"]),
            "h": int(seed["h"]),
        }
        row["box"] = full
        row["norm"] = {
            "x": full["x"] / width,
            "y": full["y"] / height,
            "w": full["w"] / width,
            "h": full["h"] / height,
        }
        row["tightened"] = True
        row["zone"] = "bottom"
        row["role"] = "dialogue"
        out.append(row)
    else:
        seed = hardsub_band_box(width, height, ratio)
        full = expand_dialogue_box_full_line(video, width, height, seed)
        out.append(
            {
                "box": full,
                "norm": {
                    "x": full["x"] / width,
                    "y": full["y"] / height,
                    "w": full["w"] / width,
                    "h": full["h"] / height,
                },
                "hits": 0,
                "source": "ratio+expand",
                "zone": "bottom",
                "role": "dialogue",
            }
        )

    # Always try top title + watermark (independent of dialogue mode).
    top = locate_hardsub_box_top_title(video, width, height)
    if top and top.get("box"):
        seed = top["box"]
        tight = tighten_hardsub_box(video, width, height, seed, zone="top")
        # Cap absurd title widths (ceiling false positives).
        if int(tight["w"]) > int(width * 0.55):
            tight = dict(tight)
            tight["w"] = int(width * 0.55)
            tight = clamp_hardsub_box(tight, width, height, zone="top")
        top = dict(top)
        top["box_seed"] = seed
        top["box"] = tight
        top["tightened"] = True
        out.append(top)

    mark = locate_hardsub_box_watermark(video, width, height)
    if mark and mark.get("box"):
        # Keep the full watermark box even when it overlaps dialogue. The cleanup
        # pipeline handles regions sequentially, so a dedicated static watermark
        # pass is more reliable than carving the box down to a thin right-edge
        # sliver that misses most glyphs.
        mark = dict(mark)
        mark["box"] = clamp_hardsub_box(
            dict(mark["box"]),
            width,
            height,
            zone="bottom",
            max_h_ratio=0.08,
            max_h_px=90,
            min_y_ratio=0.85,
        )
        out.append(mark)

    # 顶部两侧 UP 主水印（"XXXbilibili"）：左上白描边标题此前被只认黄字的
    # top-title 漏掉，右上由专用探测器覆盖。两者都走字形洞，只去文字。
    for side in ("right", "left"):
        up = locate_hardsub_box_up_watermark(video, width, height, side=side)
        if up and up.get("box"):
            out.append(dict(up))

    # 画面中部/侧边的 "@handle" 固定水印：必须靠带识别的 OCR，不能按位置框瞎猜。
    for at_box in locate_at_watermarks_ocr(video, width, height):
        if at_box.get("box"):
            out.append(at_box)

    return out


def _encode_dehardsub_fill(
    ffmpeg: str,
    src: Path,
    dest: Path,
    *,
    width: int,
    height: int,
    box: dict[str, int],
) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    fc = hardsub_fill_filter_box(width, height, box)
    cmd = [
        ffmpeg,
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-i",
        str(src),
        "-filter_complex",
        fc,
        "-map",
        "[vout]",
    ]
    if has_audio_stream(src):
        cmd.extend(["-map", "0:a:0", "-c:a", "aac", "-b:a", f"{DEFAULT_AUDIO_K}k"])
    else:
        cmd.append("-an")
    cmd.extend(
        [
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-crf",
            "18",
            "-movflags",
            "+faststart",
            str(dest),
        ]
    )
    _run_ffmpeg(cmd)
    if not dest.is_file() or dest.stat().st_size < 800:
        raise RuntimeError(f"dehardsub fill produced empty file: {dest}")


def _encode_dehardsub_delogo(
    ffmpeg: str,
    src: Path,
    dest: Path,
    *,
    box: dict[str, int],
) -> None:
    vf = hardsub_delogo_vf_box(box)
    _x264_out(ffmpeg, src, dest, vf=vf, crf=18)


def _hardsub_chroma_mask(bgr: Any) -> Any:
    """True where pixels look like colorful UI / avatar (must not be inpainted)."""
    import cv2
    import numpy as np

    b = bgr[:, :, 0].astype(np.int16)
    g = bgr[:, :, 1].astype(np.int16)
    r = bgr[:, :, 2].astype(np.int16)
    chroma = (np.abs(r - g) > 18) | (np.abs(g - b) > 18) | (np.abs(r - b) > 18)
    return cv2.dilate(chroma.astype(np.uint8), np.ones((5, 5), np.uint8), iterations=2) > 0


def _hardsub_glyph_mask(gray: Any, bgr: Any | None = None) -> Any:
    """Mask hardsub line as a padded strip (not glyph-shaped).

    Glyph-shaped fills leave dark gaps between letters that still read as
    character silhouettes. Expand the swallowed glyph islands to a rectangle
    (left avatars / chroma UI still protected).
    """
    import cv2
    import numpy as np

    # Adaptive to compressed 1080p: pure white is rare; bg is usually dark UI.
    bg_est = float(np.percentile(gray, 40))
    thr = max(170.0, min(210.0, bg_est + 90.0))
    bright = gray >= thr
    # Anti-aliased fringe next to bright cores.
    near_core = cv2.dilate(bright.astype(np.uint8), np.ones((3, 3), np.uint8), iterations=1) > 0
    bright |= (gray >= max(140.0, thr - 35.0)) & near_core
    h, w = gray.shape
    left = min(180, max(48, w // 5))
    edge = max(12, w // 14)
    if bgr is not None:
        protect = _hardsub_chroma_mask(bgr)
        bright[protect] = False
        # Captions sit in the center; always spare left avatars / tier icons.
        bright[:, :left] = False
        bright[:, w - edge :] = False
    if not np.any(bright):
        return np.zeros_like(gray, dtype=np.uint8)
    core = bright.astype(np.uint8) * 255
    core = cv2.morphologyEx(core, cv2.MORPH_CLOSE, np.ones((3, 3), np.uint8), iterations=1)
    # Swallow black outline + compression ringing around letters.
    mask = cv2.dilate(core, np.ones((7, 7), np.uint8), iterations=2)
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, np.ones((9, 5), np.uint8), iterations=1)
    # Merge into one strip so fill is not letter-shaped.
    ys = np.where(mask.max(axis=1) > 0)[0]
    xs = np.where(mask.max(axis=0) > 0)[0]
    if ys.size and xs.size:
        y0 = max(0, int(ys.min()) - 4)
        y1 = min(h, int(ys.max()) + 5)
        x0 = max(left, int(xs.min()) - 12)
        x1 = min(w - edge, int(xs.max()) + 12)
        strip = np.zeros_like(mask)
        strip[y0:y1, x0:x1] = 255
        mask = strip
    if bgr is not None:
        mask[_hardsub_chroma_mask(bgr)] = 0
        mask[:, :left] = 0
        mask[:, w - edge :] = 0
    return mask


def _restore_hardsub_roi(
    roi: Any,
    mask_u8: Any,
    bg: Any | None,
) -> tuple[Any, Any]:
    """Restore glyph pixels: solid median on flat UI bands, else inpaint + temporal."""
    import cv2
    import numpy as np

    out = roi.copy()
    m = mask_u8 > 0
    if bg is None:
        bg = roi.astype(np.float32)

    if not np.any(m):
        bg = bg * 0.9 + roi.astype(np.float32) * 0.1
        return out, bg

    gray = cv2.cvtColor(roi, cv2.COLOR_BGR2GRAY)
    keep = ~m
    fill = None
    uniform = False
    # Sample true bg far from glyphs so black outlines don't poison the fill color.
    dist = cv2.distanceTransform(keep.astype(np.uint8), cv2.DIST_L2, 5)
    far = (dist >= 8) & (gray < 130) & (gray > 20)
    if float(far.mean()) < 0.02:
        far = keep & (gray < 130) & (gray > 20)
    if float(far.mean()) >= 0.02:
        var = float(np.var(gray[far]))
        uniform = var < 160.0
        fill = np.median(roi[far].reshape(-1, 3), axis=0).astype(np.uint8)

    if uniform and fill is not None:
        # Row-wise median from far pixels (or global fill) keeps horizontal grain
        # better than stamping one color, while staying silhouette-free.
        for ry in range(out.shape[0]):
            if not np.any(m[ry]):
                continue
            far_r = far[ry] if far is not None else None
            if far_r is not None and int(far_r.sum()) >= 8:
                row_fill = np.median(roi[ry][far_r].reshape(-1, 3), axis=0).astype(np.uint8)
            else:
                row_fill = fill
            out[ry, m[ry]] = row_fill
    else:
        spatial = cv2.inpaint(roi, mask_u8, 9, cv2.INPAINT_TELEA)
        out[m] = spatial[m]
        bg_u8 = np.clip(bg, 0, 255).astype(np.uint8)
        bg_gray = cv2.cvtColor(bg_u8, cv2.COLOR_BGR2GRAY)
        use_temporal = m & (bg_gray < 170)
        if np.any(use_temporal):
            blend = spatial.astype(np.float32) * 0.35 + bg_u8.astype(np.float32) * 0.65
            out[use_temporal] = np.clip(blend, 0, 255).astype(np.uint8)[use_temporal]

    # Kill leftover structure (dark ghosts) inside the strip mask.
    if fill is not None:
        g2 = cv2.cvtColor(out, cv2.COLOR_BGR2GRAY)
        fill_g = float(np.median(fill))
        resid = m & (np.abs(g2.astype(np.float32) - fill_g) > 6)
        if np.any(resid):
            out[resid] = fill

    bg = bg.copy()
    clean = cv2.cvtColor(out, cv2.COLOR_BGR2GRAY) < 170
    bg[clean] = bg[clean] * 0.7 + out[clean].astype(np.float32) * 0.3
    return out, bg


def refine_hardsub_box_glyphs(
    video: Path,
    width: int,
    height: int,
    seed: dict[str, int],
) -> dict[str, int]:
    """Small pad around seed only — do not enlarge into the picture above captions."""
    sx, sy, sw, sh = int(seed["x"]), int(seed["y"]), int(seed["w"]), int(seed["h"])
    pad_x, pad_y = 4, max(2, min(6, sh // 3))
    return _clamp_delogo_box(
        {
            "x": max(1, sx - pad_x),
            "y": max(1, sy - pad_y),
            "w": sw + 2 * pad_x,
            "h": sh + 2 * pad_y,
        },
        width,
        height,
    )


def clamp_hardsub_box(
    box: dict[str, int],
    width: int,
    height: int,
    *,
    max_h_ratio: float = 0.14,
    max_h_px: int = 160,
    min_y_ratio: float = 0.72,
    zone: str = "bottom",
) -> dict[str, int]:
    """Reject oversized boxes. ``zone``: bottom | top | any (no y floor/ceiling)."""
    b = {
        "x": int(box["x"]),
        "y": int(box["y"]),
        "w": int(box["w"]),
        "h": int(box["h"]),
    }
    zone_s = (zone or "bottom").strip().lower()
    max_h = max(24, min(int(max_h_px), int(height * max_h_ratio)))
    if b["h"] > max_h:
        if zone_s == "top":
            # Keep top edge (title sits near the upper edge).
            b["h"] = max_h
        else:
            bottom = b["y"] + b["h"]
            b["h"] = max_h
            b["y"] = max(0, bottom - max_h)
    if zone_s == "bottom":
        min_y = int(height * min_y_ratio)
        if b["y"] < min_y:
            grow = min_y - b["y"]
            b["y"] = min_y
            b["h"] = max(16, b["h"] - grow)
    elif zone_s == "top":
        max_y = int(height * 0.28)
        if b["y"] + b["h"] > max_y:
            b["h"] = max(16, max_y - b["y"])
    return _clamp_delogo_box(b, width, height)


def tighten_hardsub_box(
    video: Path,
    width: int,
    height: int,
    seed: dict[str, int],
    *,
    samples: int = 5,
    zone: str = "bottom",
) -> dict[str, int]:
    """Shrink seed to glyph extent across sampled frames (+ small pad).

    If glyphs cannot be found, still clamp height so VLM cannot return a 20% band.
    """
    import cv2
    import numpy as np

    seed_c = clamp_hardsub_box(seed, width, height, zone=zone)
    dur = probe_duration_sec(video) or 0.0
    if dur <= 0.4:
        return seed_c

    xs0: list[int] = []
    ys0: list[int] = []
    xs1: list[int] = []
    ys1: list[int] = []
    fracs = [0.2, 0.35, 0.5, 0.65, 0.8][: max(1, samples)]
    for frac in fracs:
        raw = _grab_bgr_frame(video, dur * frac)
        if raw is None:
            continue
        if raw.shape[1] != width or raw.shape[0] != height:
            raw = cv2.resize(raw, (width, height), interpolation=cv2.INTER_AREA)
        y0 = max(0, int(seed_c["y"]))
        x0 = max(0, int(seed_c["x"]))
        y1 = min(height, y0 + max(1, int(seed_c["h"])))
        x1 = min(width, x0 + max(1, int(seed_c["w"])))
        roi = raw[y0:y1, x0:x1]
        if roi.size < 16:
            continue
        gray = cv2.cvtColor(roi, cv2.COLOR_BGR2GRAY)
        bg = float(np.median(gray))
        # Bright or dark glyphs vs local background.
        mask = (np.abs(gray.astype(np.float32) - bg) > 55.0).astype(np.uint8) * 255
        # Also keep yellow title paint (high R/G, low B).
        bch, gch, rch = cv2.split(roi)
        yellow = (
            (rch > 170)
            & (gch > 150)
            & (bch < 150)
            & ((rch.astype(np.int16) + gch.astype(np.int16)) > (2 * bch.astype(np.int16) + 30))
        )
        mask = np.maximum(mask, (yellow.astype(np.uint8) * 255))
        mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, np.ones((3, 3), np.uint8), iterations=1)
        if float((mask > 0).mean()) < 0.004 or float((mask > 0).mean()) > 0.55:
            continue
        ys, xs = np.where(mask > 0)
        if len(xs) < 8:
            continue
        xs0.append(x0 + int(xs.min()))
        xs1.append(x0 + int(xs.max()) + 1)
        ys0.append(y0 + int(ys.min()))
        ys1.append(y0 + int(ys.max()) + 1)

    if not xs0:
        return seed_c

    pad_x = max(6, (max(xs1) - min(xs0)) // 20)
    pad_y = max(4, (max(ys1) - min(ys0)) // 6)
    tight = {
        "x": max(0, min(xs0) - pad_x),
        "y": max(0, min(ys0) - pad_y),
        "w": min(width, max(xs1) + pad_x) - max(0, min(xs0) - pad_x),
        "h": min(height, max(ys1) + pad_y) - max(0, min(ys0) - pad_y),
    }
    return clamp_hardsub_box(tight, width, height, zone=zone)


def _grab_bgr_frame(video: Path, t_sec: float) -> Any | None:
    """Best-effort BGR frame at t; None on failure."""
    import tempfile

    import cv2

    with tempfile.TemporaryDirectory(prefix="vitual_hs_") as td:
        jpg = Path(td) / "f.jpg"
        if _grab_jpeg_frame(video, t_sec, jpg) is None:
            return None
        return cv2.imread(str(jpg), cv2.IMREAD_COLOR)


def _encode_dehardsub_inpaint(
    ffmpeg: str,
    src: Path,
    dest: Path,
    *,
    box: dict[str, int],
) -> None:
    """Remove hardsub glyphs inside box via temporal/spatial fill (full frame kept)."""
    import cv2
    import numpy as np

    dest.parent.mkdir(parents=True, exist_ok=True)
    cap = cv2.VideoCapture(str(src))
    if not cap.isOpened():
        raise RuntimeError(f"cannot open video for inpaint: {src}")
    fps = float(cap.get(cv2.CAP_PROP_FPS) or 25.0)
    if fps <= 1e-3:
        fps = 25.0
    w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH) or box.get("width") or 0)
    h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT) or box.get("height") or 0)
    if w < 2 or h < 2:
        cap.release()
        raise RuntimeError(f"bad video size for inpaint: {src}")
    x, y, bw, bh = int(box["x"]), int(box["y"]), int(box["w"]), int(box["h"])
    x = max(0, min(w - 2, x))
    y = max(0, min(h - 2, y))
    bw = max(2, min(w - x, bw))
    bh = max(2, min(h - y, bh))
    cmd = [
        ffmpeg,
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-f",
        "rawvideo",
        "-pix_fmt",
        "bgr24",
        "-s",
        f"{w}x{h}",
        "-r",
        f"{fps:.4f}",
        "-i",
        "pipe:0",
        "-i",
        str(src),
        "-map",
        "0:v:0",
    ]
    if has_audio_stream(src):
        cmd.extend(["-map", "1:a:0?", "-c:a", "aac", "-b:a", f"{DEFAULT_AUDIO_K}k"])
    else:
        cmd.append("-an")
    cmd.extend(
        [
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-crf",
            "18",
            "-pix_fmt",
            "yuv420p",
            "-movflags",
            "+faststart",
            "-shortest",
            str(dest),
        ]
    )
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=subprocess.PIPE)
    assert proc.stdin is not None
    bg: Any | None = None
    frames = 0
    try:
        while True:
            ok, frame = cap.read()
            if not ok:
                break
            roi = frame[y : y + bh, x : x + bw]
            gray = cv2.cvtColor(roi, cv2.COLOR_BGR2GRAY)
            mask_u8 = _hardsub_glyph_mask(gray, bgr=roi)
            if int(mask_u8.max()) > 0:
                restored, bg = _restore_hardsub_roi(roi, mask_u8, bg)
                frame[y : y + bh, x : x + bw] = restored
            elif bg is None:
                bg = roi.astype(np.float32)
            else:
                bg = bg * 0.9 + roi.astype(np.float32) * 0.1
            proc.stdin.write(np.ascontiguousarray(frame).tobytes())
            frames += 1
    except Exception:
        proc.kill()
        raise
    finally:
        cap.release()
        try:
            proc.stdin.close()
        except Exception:
            pass
    stderr = proc.communicate(timeout=180)[1]
    if proc.returncode != 0 or frames < 1:
        err = (stderr or b"").decode("utf-8", errors="replace")[:400]
        raise RuntimeError(f"dehardsub inpaint ffmpeg failed ({proc.returncode}): {err}")
    if not dest.is_file() or dest.stat().st_size < 800:
        raise RuntimeError(f"dehardsub inpaint produced empty file: {dest}")


def _bottom_band_gray_bytes(
    video: Path,
    t_sec: float,
    *,
    band_ratio: float = 0.18,
    width: int = 160,
) -> bytes | None:
    """Grab one grayscale bottom-band frame as raw bytes (no Pillow)."""
    try:
        ffmpeg = find_ffmpeg()
    except FileNotFoundError:
        return None
    h = max(12, int(round(width * float(band_ratio) * 2.2)))
    vf = (
        f"crop=iw:trunc(ih*{band_ratio:.3f}/2)*2:0:ih-trunc(ih*{band_ratio:.3f}/2)*2,"
        f"format=gray,scale={width}:{h}"
    )
    cmd = [
        ffmpeg,
        "-hide_banner",
        "-loglevel",
        "error",
        "-ss",
        f"{max(0.0, float(t_sec)):.3f}",
        "-i",
        str(video),
        "-frames:v",
        "1",
        "-vf",
        vf,
        "-f",
        "rawvideo",
        "-pix_fmt",
        "gray",
        "pipe:1",
    ]
    r = subprocess.run(cmd, capture_output=True)
    if r.returncode != 0 or not r.stdout:
        return None
    return r.stdout


# 底带亮像素占比上限：字幕字形是细笔画，即便密集也填不满整个底带
# （实测 B 站片段底带 bright_frac≈0.03-0.08）。整片发亮的底带（白底网页/
# 过曝/雪景，实测录屏样例 0.65）亮的是**背景**而非字形 —— 按亮度线性打分
# 会饱和成 1.0 假阳性，让管线对无字幕视频触发破坏性修复。超过此上限直接
# 判 0 分。偏安全取向：假阳性破坏画面，假阴性只是漏处理罕见的实心底字幕。
HARDSUB_MAX_BAND_BRIGHT = 0.5


def score_hardsub_band(raw: bytes) -> dict[str, float]:
    """Heuristic: burned captions → bright glyphs + high local contrast in bottom band."""
    if not raw:
        return {"score": 0.0, "mean": 0.0, "std": 0.0, "bright_frac": 0.0}
    n = len(raw)
    mean = sum(raw) / n
    var = sum((b - mean) ** 2 for b in raw) / n
    std = var**0.5
    bright = sum(1 for b in raw if b >= 200) / n
    # Mid-bright: outlined / soft bilingual captions (BV1P6 "We're good") sit
    # below 200 and were invisible to the hard threshold alone.
    mid = sum(1 for b in raw if b >= 165) / n
    if bright > HARDSUB_MAX_BAND_BRIGHT:
        return {"score": 0.0, "mean": round(mean, 2), "std": round(std, 2),
                "bright_frac": round(bright, 4), "note": "solid_bright"}
    score = min(1.0, bright * 5.0 + mid * 2.0 + min(std, 70.0) / 140.0)
    return {
        "score": round(score, 4),
        "mean": round(mean, 2),
        "std": round(std, 2),
        "bright_frac": round(bright, 4),
    }


# 局部性判别阈值：底部亮带 bright_frac 超过整帧 bright_frac 的此倍数才算
# 「局部化字幕带」。字幕字形是空间局部的（底部亮、其余暗）；白底页面/过曝
# 场景则整帧都亮（实测网页录屏 band 0.873 vs frame 0.481 = 1.82 倍 → 抑制；
# 实心字幕条 fixture ≈5.6 倍 → 保留检出）。取 2.5 居中，且偏安全：
# 假阳性会对无字幕视频触发破坏性修复，假阴性只是跳过。
HARDSUB_LOCALITY_RATIO = 2.5


def detect_hardsubs(
    video: Path,
    *,
    samples: int = 5,
    band_ratio: float = 0.18,
) -> dict[str, Any]:
    """Judge whether the video has bottom-burned captions (no OCR model)."""
    video = Path(video)
    dur = probe_duration_sec(video) or 0.0
    if dur <= 0.4 or not video.is_file():
        return {
            "detected": False,
            "score": 0.0,
            "hits": 0,
            "samples": 0,
            "reason": "no_duration",
        }
    n = max(3, min(8, int(samples)))
    times = [dur * (i + 1) / (n + 1) for i in range(n)]
    frame_scores: list[float] = []
    details: list[dict[str, float]] = []
    for t in times:
        raw = _bottom_band_gray_bytes(video, t, band_ratio=band_ratio)
        if raw is None:
            continue
        row = score_hardsub_band(raw)
        row["t_sec"] = round(float(t), 3)
        frame_scores.append(float(row["score"]))
        details.append(row)
    if not frame_scores:
        return {
            "detected": False,
            "score": 0.0,
            "hits": 0,
            "samples": 0,
            "reason": "probe_failed",
        }
    avg = sum(frame_scores) / len(frame_scores)
    hits = sum(1 for s in frame_scores if s >= 0.28)
    need_hits = max(2, len(frame_scores) // 2)
    detected = avg >= 0.24 and hits >= need_hits
    return {
        "detected": detected,
        "score": round(avg, 4),
        "hits": hits,
        "samples": len(frame_scores),
        "need_hits": need_hits,
        "band_ratio": band_ratio,
        "frames": details,
        "reason": ("hardsub_band" if detected
                   else "solid_bright"
                   if any(d.get("note") == "solid_bright" for d in details)
                   else "below_threshold"),
    }


def scan_caption_timeline(
    video: Path,
    *,
    band_ratio: float = 0.18,
    fps: float | None = None,
    hit_threshold: float = CAPTION_SCAN_HIT,
    width: int = 160,
) -> dict[str, Any]:
    """全片单 pass 稠密扫描底部字幕带，返回“字幕真实出现的时间点”列表。

    detect_hardsubs 只均匀采 5 个点，回答的是“这片子有没有硬字幕”；
    把它当成时间序列用会严重漏判：5.5 分钟连排字幕只得到 5 个 ±1.4s 窗口
    （覆盖率 ~4%）→ 96% 的画面根本没处理。这里整片解码一次（缩到
    160px 宽的灰度小图），逐帧评分，得到真实的字幕时间轴。
    """
    video = Path(video)
    if not video.is_file():
        return {"hits": [], "hits_n": 0, "frames": 0, "hit_frac": 0.0, "reason": "no_file"}
    try:
        ffmpeg = find_ffmpeg()
    except FileNotFoundError:
        return {"hits": [], "hits_n": 0, "frames": 0, "hit_frac": 0.0, "reason": "no_ffmpeg"}
    scan_fps = float(fps or CAPTION_SCAN_FPS or 2.0)
    if scan_fps <= 0:
        scan_fps = 2.0
    h = max(12, int(round(width * float(band_ratio) * 2.2)))
    band_h = f"trunc(ih*{band_ratio:.3f}/2)*2"
    vf = f"crop=iw:{band_h}:0:ih-{band_h},format=gray,fps={scan_fps:.3f},scale={width}:{h}"
    cmd = [
        ffmpeg,
        "-hide_banner",
        "-loglevel",
        "error",
        "-i",
        str(video),
        "-vf",
        vf,
        "-an",
        "-f",
        "rawvideo",
        "-pix_fmt",
        "gray",
        "pipe:1",
    ]
    try:
        r = subprocess.run(cmd, capture_output=True)
    except Exception as exc:  # pragma: no cover - defensive
        return {"hits": [], "hits_n": 0, "frames": 0, "hit_frac": 0.0, "reason": f"error:{exc}"}
    raw = r.stdout or b""
    frame_len = width * h
    if r.returncode != 0 or len(raw) < frame_len:
        return {
            "hits": [],
            "hits_n": 0,
            "frames": 0,
            "hit_frac": 0.0,
            "reason": "scan_failed",
        }
    hits: list[float] = []
    total = 0
    for idx in range(0, len(raw) - frame_len + 1, frame_len):
        total += 1
        score = float(score_hardsub_band(raw[idx : idx + frame_len]).get("score") or 0.0)
        if score >= float(hit_threshold):
            hits.append(round((idx // frame_len) / scan_fps, 3))
    if not total:
        return {"hits": [], "hits_n": 0, "frames": 0, "hit_frac": 0.0, "reason": "no_frames"}
    return {
        "hits": hits,
        "hits_n": len(hits),
        "frames": total,
        "hit_frac": round(len(hits) / total, 4),
        "fps": scan_fps,
        "band_ratio": band_ratio,
        "reason": "caption_timeline",
    }


def _merge_time_windows(
    hits: list[float],
    duration: float,
    *,
    pad: float = 1.4,
    merge_gap: float = 4.0,
    min_len: float = 2.0,
) -> list[tuple[float, float]]:
    if duration <= 0.1 or not hits:
        return []
    spans: list[tuple[float, float]] = []
    for t in sorted(max(0.0, min(duration, float(x))) for x in hits):
        start = max(0.0, t - pad)
        end = min(duration, t + pad)
        if not spans:
            spans.append((start, end))
            continue
        prev_s, prev_e = spans[-1]
        if start <= prev_e + merge_gap:
            spans[-1] = (prev_s, max(prev_e, end))
        else:
            spans.append((start, end))
    out: list[tuple[float, float]] = []
    for start, end in spans:
        if end - start < min_len:
            mid = (start + end) / 2.0
            start = max(0.0, mid - min_len / 2.0)
            end = min(duration, start + min_len)
        out.append((round(start, 3), round(end, 3)))
    return out


def expand_windows_fade_hold(
    windows: list[tuple[float, float]],
    duration: float,
    *,
    hold_sec: float = 0.25,
) -> list[tuple[float, float]]:
    """D11: pad each window by ±hold so faint fade-in/out frames stay in-band."""
    if not windows or duration <= 0.1:
        return list(windows or [])
    hold = max(0.0, float(hold_sec))
    expanded: list[tuple[float, float]] = []
    for s, e in windows:
        expanded.append(
            (max(0.0, float(s) - hold), min(float(duration), float(e) + hold))
        )
    # Re-merge overlaps / near-gaps after pad (same gap policy as timeline merge).
    expanded.sort()
    merged: list[tuple[float, float]] = []
    gap = 2.0
    for s, e in expanded:
        if not merged or s > merged[-1][1] + gap:
            merged.append((round(s, 3), round(e, 3)))
        else:
            merged[-1] = (merged[-1][0], round(max(merged[-1][1], e), 3))
    return merged


def build_wipe_plan(
    boxes: list[dict],
    *,
    active_windows: list[tuple[float, float]] | None = None,
    duration_sec: float = 0.0,
) -> list[dict[str, Any]]:
    """D10: light WipePlan — per-track role + remove|keep (+ advisory windows).

    Process currently enforces ``action`` only (drop keep tracks). Dialogue
    time-gating uses caption ``active_windows`` in hybrid/OCR, not per-track
    ``windows`` (those are confirm/meta hints until a fuller WipePlan lands).
    """
    wins = [
        {"start": float(s), "end": float(e)} for s, e in (active_windows or [])
    ]
    full = (
        [{"start": 0.0, "end": round(float(duration_sec), 3)}]
        if float(duration_sec) > 0.1
        else []
    )
    plan: list[dict[str, Any]] = []
    for i, b in enumerate(boxes or []):
        role = str(b.get("role") or "dialogue").strip().lower() or "dialogue"
        action = str(b.get("action") or "remove").strip().lower()
        if action not in ("remove", "keep"):
            action = "remove"
        # Dialogue follows caption timeline; static overlays cover the whole clip.
        track_wins = wins if role == "dialogue" and wins else (full or wins)
        plan.append(
            {
                "id": f"{role}_{i}",
                "role": role,
                "action": action,
                "box": {
                    "x": int(b["x"]),
                    "y": int(b["y"]),
                    "w": int(b["w"]),
                    "h": int(b["h"]),
                },
                "windows": track_wins,
            }
        )
    return plan


def filter_boxes_by_wipe_plan(
    boxes: list[dict],
    wipe_plan: list[dict] | None = None,
) -> list[dict]:
    """Drop tracks marked ``action=keep`` (confirm-editable)."""
    keep_ids: set[str] = set()
    keep_roles_idx: set[tuple[str, int]] = set()
    for t in wipe_plan or []:
        if str(t.get("action") or "remove").lower() != "keep":
            continue
        tid = str(t.get("id") or "")
        if tid:
            keep_ids.add(tid)
        role = str(t.get("role") or "")
        # Fallback match by role+ordinal in id suffix.
        if "_" in tid:
            try:
                keep_roles_idx.add((role, int(tid.rsplit("_", 1)[-1])))
            except ValueError:
                pass
    out: list[dict] = []
    for i, b in enumerate(boxes or []):
        role = str(b.get("role") or "dialogue").strip().lower() or "dialogue"
        if str(b.get("action") or "remove").lower() == "keep":
            continue
        if f"{role}_{i}" in keep_ids or (role, i) in keep_roles_idx:
            continue
        out.append(b)
    return out


def _count_frames(ffmpeg: str, path: Path) -> int:
    """解码到 null 统计视频帧数（无 ffprobe 时用）。"""
    try:
        r = subprocess.run(
            [ffmpeg, "-hide_banner", "-i", str(path), "-map", "0:v:0", "-f", "null", "-"],
            capture_output=True,
            text=True,
            timeout=3600,
        )
    except Exception:
        return 0
    m = re.findall(r"frame=\s*(\d+)", r.stderr or "")
    return int(m[-1]) if m else 0


def _concat_demuxer(paths: list[Path], dest: Path) -> Path:
    if not paths:
        raise MediaOpsError("concat demuxer needs at least one clip")
    ffmpeg = find_ffmpeg()
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    list_path = dest.with_name(f"{dest.stem}_files.txt")
    body = []
    for path in paths:
        p = Path(path).resolve().as_posix().replace("'", "'\\''")
        body.append(f"file '{p}'")
    list_path.write_text("\n".join(body) + "\n", encoding="utf-8")
    cmd = [
        ffmpeg,
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-f",
        "concat",
        "-safe",
        "0",
        "-i",
        str(list_path),
        "-c",
        "copy",
        str(dest),
    ]
    try:
        _run_ffmpeg(cmd)
    finally:
        list_path.unlink(missing_ok=True)
    # 可靠性修复：`-c copy` 的 concat 在分段编码器/封装不同时会【静默截断】——
    # 典型如 AV1/VP9 源的 keep 段（流拷贝保留原编码）+ H.264 重编码的热窗段，
    # 或 SPS/PPS 不一致；MP4 单一 moov 无法表示两套参数，结果只保留首段、其后全丢。
    # 校验输出帧数，若丢帧则改用 concat 滤镜（逐段独立解码 → 拼接 → 一次性重编码），
    # 编码器无关且始终全长（代价：keep 段被重编码为 crf16 近无损，而非比特一致）。
    if len(paths) > 1:
        try:
            expected = sum(_count_frames(ffmpeg, p) for p in paths)
            got = _count_frames(ffmpeg, dest)
            if expected and got < int(expected * 0.98):
                n = len(paths)
                fcmd = [ffmpeg, "-y", "-hide_banner", "-loglevel", "error"]
                for p in paths:
                    fcmd += ["-i", str(p)]
                common = [
                    "-c:v", "libx264", "-preset", "veryfast", "-crf", "16",
                    "-pix_fmt", "yuv420p",
                ]
                # 优先带音频拼接；若分段缺音频则退化为仅视频。
                fc_v = "".join(f"[{i}:v]" for i in range(n)) + f"concat=n={n}:v=1:a=1[v][a]"
                fcmd += ["-filter_complex", fc_v, "-map", "[v]", "-map", "[a]",
                         *common, "-c:a", "aac", "-b:a", "128k", str(dest)]
                try:
                    _run_ffmpeg(fcmd)
                except Exception:
                    fc_v0 = "".join(f"[{i}:v]" for i in range(n)) + f"concat=n={n}:v=1:a=0[v]"
                    fcmd0 = [ffmpeg, "-y", "-hide_banner", "-loglevel", "error"]
                    for p in paths:
                        fcmd0 += ["-i", str(p)]
                    fcmd0 += ["-filter_complex", fc_v0, "-map", "[v]", *common, str(dest)]
                    _run_ffmpeg(fcmd0)
        except Exception:
            pass
    if not dest.is_file() or dest.stat().st_size < 800:
        raise RuntimeError(f"concat demuxer produced empty file: {dest}")
    return dest


def _render_fast_box_segments(
    ffmpeg: str,
    src: Path,
    dest: Path,
    *,
    vf: str,
    report: dict[str, Any],
    hot_label: str,
    hits: list[float] | None = None,
) -> bool:
    """Fast-path: only re-encode hit windows; copy the rest.

    Conservative by design: this is only used for lightweight box-only routes.
    If the timeline says captions appear almost all the time, caller should fall
    back to the simpler full-video filter.

    ``hits`` should come from :func:`scan_caption_timeline` (dense). Passing the
    5 sparse detect points here is what produced ~4% coverage on a 5-minute clip
    with continuous captions — the rest of the video was silently left dirty.
    """
    duration = probe_duration_sec(src) or 0.0
    if hits is None:
        hits = [
            float(row.get("t_sec"))
            for row in report.get("frames") or []
            if float(row.get("score") or 0.0) >= 0.28 and row.get("t_sec") is not None
        ]
    windows = _merge_time_windows(hits, duration)
    if not windows:
        return False
    # P0.5: snap window edges to keyframes so clean (non-subtitle) segments can be
    # stream-copied pixel-losslessly with no boundary glitch. Falls back to crf16
    # re-encode when keyframes are unavailable or the source isn't yuv420p.
    use_copy = False
    keyframes = _keyframe_times(ffmpeg, src)
    if keyframes and _video_pix_fmt(ffmpeg, src) == "yuv420p":
        kf = sorted(keyframes)
        def _down(t: float) -> float:
            return max([x for x in kf if x <= t] + [0.0])
        def _up(t: float) -> float:
            return min([x for x in kf if x >= t] + [duration])
        orig_windows = list(windows)
        snapped = [(max(0.0, _down(s)), min(duration, _up(e))) for s, e in windows]
        merged: list[tuple[float, float]] = []
        for s, e in snapped:
            if merged and s <= merged[-1][1] + 0.05:
                merged[-1] = (merged[-1][0], max(merged[-1][1], e))
            else:
                merged.append((s, e))
        # 吸附膨胀守卫：关键帧稀疏的源（如单 GOP 短片/测试片）会把窗口末端
        # 一路吸到 duration，令覆盖虚增、误触发下方「全程都脏」回退（实测
        # 10s 单 GOP fixture：5.6s 覆盖被吸成 10s → 分段路由退化为全程 fill）。
        # 覆盖膨胀超阈值时放弃流拷贝，回退 unsnap 窗口 + crf16 重编（仍全长近无损）。
        cov_snap = sum(e - s for s, e in merged)
        cov_orig = sum(e - s for s, e in orig_windows)
        if cov_snap <= cov_orig * 1.5 + 1.0:
            windows = merged
            use_copy = True
        else:
            windows = orig_windows
            use_copy = False
    covered = sum(max(0.0, end - start) for start, end in windows)
    if duration <= 0.1 or covered >= duration * 0.85:
        return False
    seg_dir = dest.parent / "_fast_segments"
    seg_dir.mkdir(parents=True, exist_ok=True)
    for old in seg_dir.glob("*.mp4"):
        old.unlink(missing_ok=True)

    pieces: list[Path] = []
    cursor = 0.0
    part_idx = 0
    for start, end in windows:
        if start > cursor + 0.05:
            clean_part = seg_dir / f"{part_idx:03d}_keep.mp4"
            if use_copy:
                _x264_out_range(ffmpeg, src, clean_part, start=cursor, end=start, vf=None, crf=16, copy_video=True)
            else:
                _x264_out_range(ffmpeg, src, clean_part, start=cursor, end=start, vf=None, crf=16)
            pieces.append(clean_part)
            part_idx += 1
        hot_part = seg_dir / f"{part_idx:03d}_{hot_label}.mp4"
        _x264_out_range(ffmpeg, src, hot_part, start=start, end=end, vf=vf, crf=18)
        pieces.append(hot_part)
        part_idx += 1
        cursor = end
    if cursor < duration - 0.05:
        tail = seg_dir / f"{part_idx:03d}_keep.mp4"
        if use_copy:
            _x264_out_range(ffmpeg, src, tail, start=cursor, end=duration, vf=None, crf=16, copy_video=True)
        else:
            _x264_out_range(ffmpeg, src, tail, start=cursor, end=duration, vf=None, crf=16)
        pieces.append(tail)

    _concat_demuxer(pieces, dest)
    report["fast_windows"] = [{"start": s, "end": e} for s, e in windows]
    report["fast_window_coverage_sec"] = round(covered, 3)
    report["fast_window_total_sec"] = round(duration, 3)
    report["fast_segment_count"] = len(pieces)
    report["fast_copy_clean"] = use_copy
    return True


def _draw_region_preview(video: Path, boxes: list[dict], out_path: Path) -> bool:
    """Draw region boxes on a sampled frame for human review."""
    import cv2

    dur = probe_duration_sec(video) or 0.0
    if dur <= 0.5:
        return False
    fr = _grab_bgr_frame(video, dur * 0.3)
    if fr is None:
        fr = _grab_bgr_frame(video, dur * 0.5)
    if fr is None:
        return False
    colors = {
        "dialogue": (0, 0, 255),
        "title": (0, 200, 255),
        "watermark": (255, 0, 0),
        "up_watermark": (255, 0, 255),
    }
    for b in boxes:
        c = colors.get(b.get("role"), (0, 255, 0))
        x, y, w, h = int(b["x"]), int(b["y"]), int(b["w"]), int(b["h"])
        cv2.rectangle(fr, (x, y), (x + w, y + h), c, 6)
        cv2.putText(
            fr, b.get("role", ""),
            (x, max(0, y - 10)), cv2.FONT_HERSHEY_SIMPLEX, 1.2, c, 3,
        )
    out_path.parent.mkdir(parents=True, exist_ok=True)
    cv2.imwrite(str(out_path), fr)
    return True


def detect_dehardsub_regions(
    work_dir: Path,
    *,
    mode: str = "auto",
    ratio: float = HARDSUB_CROP_RATIO,
    vlm_model: str | None = None,
) -> dict[str, Any]:
    """Stage 1 of the detect → confirm → process flow.

    Resolve subtitle regions (OCR-primary) and persist them for human review:
    writes ``media/dehardsub/dehardsub_regions.json`` (``confirmed:false``) and a
    ``dehardsub_regions_preview.jpg`` with the boxes drawn. Returns the payload.
    """
    work_dir = Path(work_dir)
    dest_dir = job_dehardsub_dir(work_dir)
    dest_dir.mkdir(parents=True, exist_ok=True)
    from note_frames import existing_source_video

    src = existing_source_video(work_dir)
    if src is None or not src.is_file():
        raise FileNotFoundError(f"dehardsub needs a source video in {work_dir}")
    wh = probe_video_wh(src)
    if wh is None:
        raise RuntimeError("cannot probe video size")
    width, height = wh
    located = resolve_hardsub_boxes(
        src, width, height, mode=mode, ratio=ratio,
        vlm_model=vlm_model or HARDSUB_VLM_MODEL, work_dir=work_dir,
    )
    boxes = []
    for loc in located:
        b = loc.get("box") or {}
        role = loc.get("role", "dialogue")
        box = {
            "x": int(b["x"]), "y": int(b["y"]),
            "w": int(b["w"]), "h": int(b["h"]),
            "role": role,
        }
        if role == "up_watermark":
            box = ensure_top_up_watermark_min_h(box, width, height)
            box["role"] = "up_watermark"
        boxes.append(box)
    gates = build_dehardsub_gates(src, boxes, width=width, height=height)
    # Prefer normalized (min_h grown) boxes for preview/confirm.
    if gates.get("boxes_normalized"):
        boxes = list(gates["boxes_normalized"])
    duration_sec = float(probe_duration_sec(src) or 0.0)
    wipe_plan = build_wipe_plan(boxes, duration_sec=duration_sec)
    payload = {
        "confirmed": False,
        "detected_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "width": width,
        "height": height,
        "note": (
            "Review dehardsub_regions_preview.jpg. Edit boxes / wipe_plan "
            "(action remove|keep) if needed, set confirmed:true, then process."
            + (
                " BLOCKED: fix top watermark height/spill before confirm "
                f"({', '.join(gates.get('reasons') or [])})."
                if not gates.get("ok")
                else ""
            )
        ),
        "boxes": boxes,
        "wipe_plan": wipe_plan,
        "gates": {
            "ok": bool(gates.get("ok")),
            "outside_box_bright_blobs": int(gates.get("outside_box_bright_blobs") or 0),
            "top_min_h_ok": bool(gates.get("top_min_h_ok")),
            "spill_warnings": gates.get("spill_warnings") or [],
            "reasons": gates.get("reasons") or [],
        },
    }
    (dest_dir / "dehardsub_regions.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    _draw_region_preview(src, boxes, dest_dir / "dehardsub_regions_preview.jpg")
    return payload


def strip_hardsubs(
    work_dir: Path,
    *,
    video: Path | None = None,
    force: bool = False,
    ratio: float = HARDSUB_CROP_RATIO,
    mode: str = "auto",
    vlm_model: str | None = None,
    passes: int | None = None,
    demosaic: bool = True,
    engine: str | None = None,
    demosaic_engine: str | None = None,
    polish_residual_floor: float = 0.012,
    dialogue_short_route: str = "auto",
    boxes_override: list[dict] | None = None,
    detect_only: bool = False,
    require_confirm: bool = False,
) -> tuple[Path, dict[str, Any]]:
    """Remove burned-in captions (+ optional mosaic) — keep full frame.

    ``mode``:
      - auto (default): 逐框路由（字形洞 + 中值板 clean plate + OCR+TELEA），不依赖 STTN
      - vlm / band: 同上路由；定位经 VLM 或亮带
      - delogo / fill / crop: legacy 单遍路径
    ``engine``: ``ocr_telea``（默认首选）或 ``lama``。
    STTN/ProPainter/opencv/diffusion 已移除，只保留 ocr_telea/LaMa 路线。
    """
    from note_frames import existing_source_video

    work_dir = Path(work_dir)
    src = Path(video) if video else existing_source_video(work_dir)
    if src is None or not src.is_file():
        raise FileNotFoundError(f"dehardsub needs a source video in {work_dir}")
    started = time.perf_counter()
    dest_dir = job_dehardsub_dir(work_dir)
    dest = dest_dir / "clean.mp4"
    meta_path = dest_dir / "dehardsub_meta.json"
    progress_path = dest_dir / "dehardsub_progress.json"
    progress_path.unlink(missing_ok=True)
    mode_s = (mode or "auto").strip().lower()
    if mode_s not in DEHARDSUB_MODES:
        mode_s = "auto"
    model = (vlm_model or HARDSUB_VLM_MODEL).strip() or HARDSUB_VLM_MODEL
    max_passes = DEFAULT_CLEAN_PASSES if passes is None else max(1, min(6, int(passes)))
    engine_s = (engine or _default_dehardsub_engine_for(src)).strip().lower()
    if engine_s not in DEHARDSUB_ENGINES:
        engine_s = "ocr_telea"
    demosaic_engine_s = (demosaic_engine or DEFAULT_DEMOSAIC_ENGINE).strip().lower()
    if demosaic_engine_s not in DEMOSAIC_ENGINES:
        demosaic_engine_s = "lama"
    report = detect_hardsubs(src, band_ratio=max(0.12, float(ratio)))
    report.update(
        {
            "src": src.name,
            "force": bool(force),
            "ratio": round(float(ratio), 4),
            "mode": mode_s,
            "vlm_model": model,
            "passes": max_passes,
            "demosaic": bool(demosaic),
            "engine": engine_s,
            "progress_file": progress_path.name,
        }
    )

    # 弱检测漏判保护：detect_hardsubs 只均匀采 5 点，连排/局部字幕易漏判。
    # 5 点未命中时改用稠密全片扫描（scan_caption_timeline）复核是否真有字幕；
    # 显式 boxes_override / force 也应强制去字。避免「有字幕却被判定为无 → 漏去字」。
    _dense_holder = [None]

    def _ensure_dense():
        if _dense_holder[0] is None:
            _dense_holder[0] = scan_caption_timeline(
                src, band_ratio=max(0.12, float(ratio))
            )
        return _dense_holder[0]

    _has_captions = bool(report.get("detected")) or bool(boxes_override) or bool(force)
    if not _has_captions:
        _d = _ensure_dense()
        if int(_d.get("hits_n", 0) or 0) >= 2 and float(_d.get("hit_frac", 0.0) or 0.0) >= 0.01:
            _has_captions = True

    if not _has_captions and mode_s not in ("auto",):
        # auto still runs mosaic scan even if hardsub heuristic misses
        report["action"] = "skip"
        report["elapsed_sec"] = round(time.perf_counter() - started, 3)
        _write_meta(meta_path, report)
        print(
            f"[dehardsub] skip — no burned captions "
            f"(score={report.get('score')} hits={report.get('hits')}/{report.get('samples')})"
        )
        return src, report

    # auto: always attempt multipass when forced OR hardsubs detected OR demosaic on
    if mode_s == "auto" and not _has_captions and not demosaic:
        report["action"] = "skip"
        report["elapsed_sec"] = round(time.perf_counter() - started, 3)
        _write_meta(meta_path, report)
        print("[dehardsub] skip — nothing to clean")
        return src, report

    wh = probe_video_wh(src)
    if wh is None:
        raise RuntimeError(f"cannot probe video size: {src}")
    width, height = wh
    report["src_size"] = f"{width}x{height}"

    # ---- detect → confirm → process gate (2026-10-19) ----
    if detect_only:
        payload = detect_dehardsub_regions(
            work_dir, mode=mode_s, ratio=ratio, vlm_model=model
        )
        report["action"] = "detect_only"
        report["awaiting_confirm"] = True
        report["regions"] = payload["boxes"]
        _write_meta(meta_path, report)
        print(
            f"[dehardsub] detected {len(payload['boxes'])} region(s); "
            f"preview: media/dehardsub/dehardsub_regions_preview.jpg"
        )
        return src, report
    if require_confirm and not boxes_override:
        rj = dest_dir / "dehardsub_regions.json"
        if not (rj.is_file() and json.loads(rj.read_text(encoding="utf-8")).get("confirmed")):
            payload = detect_dehardsub_regions(
                work_dir, mode=mode_s, ratio=ratio, vlm_model=model
            )
            report["action"] = "awaiting_confirm"
            report["awaiting_confirm"] = True
            report["regions"] = payload["boxes"]
            _write_meta(meta_path, report)
            print(
                f"[dehardsub] awaiting confirmation: {len(payload['boxes'])} region(s); "
                f"edit media/dehardsub/dehardsub_regions.json (set confirmed:true) then re-run"
            )
            return src, report
        boxes_override = json.loads(rj.read_text(encoding="utf-8")).get("boxes")

    # D4: hard-block process when top watermark min_h/spill gates fail (unless force).
    _gate_boxes = boxes_override
    rj_gate = dest_dir / "dehardsub_regions.json"
    if _gate_boxes is None and rj_gate.is_file():
        try:
            _gate_boxes = json.loads(rj_gate.read_text(encoding="utf-8")).get("boxes")
        except Exception:
            _gate_boxes = None
    if _gate_boxes:
        gates = build_dehardsub_gates(src, _gate_boxes, width=width, height=height)
        report["gates"] = {
            "ok": bool(gates.get("ok")),
            "top_min_h_ok": bool(gates.get("top_min_h_ok")),
            "outside_box_bright_blobs": int(gates.get("outside_box_bright_blobs") or 0),
            "reasons": list(gates.get("reasons") or []),
            "spill_warnings": gates.get("spill_warnings") or [],
        }
        if gates.get("boxes_normalized"):
            boxes_override = list(gates["boxes_normalized"])
            # Persist grown boxes so next confirm/preview matches process.
            if rj_gate.is_file():
                try:
                    data_g = json.loads(rj_gate.read_text(encoding="utf-8"))
                    data_g["boxes"] = boxes_override
                    data_g["gates"] = report["gates"]
                    rj_gate.write_text(
                        json.dumps(data_g, ensure_ascii=False, indent=2),
                        encoding="utf-8",
                    )
                except Exception:
                    pass
        if (not gates.get("ok")) and (not force):
            report["action"] = "gates_blocked"
            report["quality"] = "degraded"
            report["quality_note"] = (
                "dehardsub gates blocked: " + ", ".join(gates.get("reasons") or [])
            )
            _write_meta(meta_path, report)
            print(
                f"[dehardsub] BLOCKED by gates: {report['quality_note']} "
                f"(pass force=True to override)",
                flush=True,
            )
            return dest if dest.is_file() else src, report

    ffmpeg = find_ffmpeg()
    encode_dest = dest
    if src.resolve() == dest.resolve():
        encode_dest = dest_dir / "_clean_next.mp4"

    box: dict[str, int] = hardsub_band_box(width, height, ratio)
    action = "skip"
    duration_sec = probe_duration_sec(src) or 0.0
    sparse_hits = [
        float(row.get("t_sec"))
        for row in report.get("frames") or []
        if float(row.get("score") or 0.0) >= 0.28 and row.get("t_sec") is not None
    ]
    # detect_hardsubs 只采 5 个点 → 那是“有没有字幕”的存在性信号，不是时间轴。
    # 真正决定“字幕在哪几秒”要用稠密扫描，否则 5 分钟连排字幕只处理 14 秒。
    scan = _ensure_dense()
    report["timeline"] = {
        "frames": scan.get("frames"),
        "hits": scan.get("hits_n"),
        "hit_frac": scan.get("hit_frac"),
        "fps": scan.get("fps"),
        "reason": scan.get("reason"),
    }
    dense_hits = [float(t) for t in (scan.get("hits") or [])]
    timeline_hits = dense_hits or sparse_hits
    active_windows = _merge_time_windows(timeline_hits, duration_sec)
    # D11: hold faint fade edges so OCR-weak lead/trail frames stay in-window.
    active_windows = expand_windows_fade_hold(
        active_windows, duration_sec, hold_sec=0.25
    )
    if active_windows:
        report["active_windows"] = [{"start": s, "end": e} for s, e in active_windows]
    covered_sec = sum(max(0.0, end - start) for start, end in active_windows)
    caption_coverage = (covered_sec / duration_sec) if duration_sec > 0 else 0.0
    report["caption_coverage"] = round(caption_coverage, 4)
    report["caption_covered_sec"] = round(covered_sec, 3)

    # D10: WipePlan — merge regions.json plan + filter keep tracks before process.
    wipe_plan_src: list[dict] = []
    if rj_gate.is_file():
        try:
            wipe_plan_src = list(
                json.loads(rj_gate.read_text(encoding="utf-8")).get("wipe_plan") or []
            )
        except Exception:
            wipe_plan_src = []
    plan_boxes = list(boxes_override or _gate_boxes or [])
    wipe_plan = build_wipe_plan(
        plan_boxes,
        active_windows=active_windows,
        duration_sec=float(duration_sec or 0.0),
    )
    # Preserve explicit keep actions from confirm file; stamp onto boxes too.
    if wipe_plan_src:
        by_id = {str(t.get("id")): t for t in wipe_plan_src if t.get("id")}
        for t in wipe_plan:
            prev = by_id.get(str(t.get("id")))
            if prev and str(prev.get("action") or "").lower() in ("remove", "keep"):
                t["action"] = str(prev.get("action")).lower()
        if boxes_override is not None:
            for i, b in enumerate(boxes_override):
                role = str(b.get("role") or "dialogue").strip().lower() or "dialogue"
                tid = f"{role}_{i}"
                prev = by_id.get(tid)
                if prev and str(prev.get("action") or "").lower() == "keep":
                    b["action"] = "keep"
    if boxes_override is not None:
        before_n = len(boxes_override)
        boxes_override = filter_boxes_by_wipe_plan(boxes_override, wipe_plan)
        if len(boxes_override) < before_n:
            print(
                f"[dehardsub] wipe_plan keep: skipped "
                f"{before_n - len(boxes_override)} track(s)",
                flush=True,
            )
    report["wipe_plan"] = wipe_plan
    # Persist refreshed plan (windows + actions) back into regions.json.
    if rj_gate.is_file():
        try:
            data_w = json.loads(rj_gate.read_text(encoding="utf-8"))
            data_w["wipe_plan"] = wipe_plan
            rj_gate.write_text(
                json.dumps(data_w, ensure_ascii=False, indent=2), encoding="utf-8"
            )
        except Exception:
            pass
    if float(polish_residual_floor) >= 0.99:
        print(
            f"[dehardsub] polish=off (polish_residual_floor="
            f"{float(polish_residual_floor):.3f})",
            flush=True,
        )
    report["polish_residual_floor"] = float(polish_residual_floor)

    if mode_s == "crop":
        box = hardsub_band_box(width, height, ratio)
        report["box"] = box
        report["box_source"] = "ratio"
        _x264_out(ffmpeg, src, encode_dest, vf=hardsub_crop_vf(ratio), crf=23)
        action = "crop"
    elif mode_s == "delogo":
        box = hardsub_band_box(width, height, ratio)
        report["box"] = box
        report["box_source"] = "ratio"
        _encode_dehardsub_delogo(ffmpeg, src, encode_dest, box=box)
        action = "delogo"
    elif mode_s == "fill":
        located = resolve_hardsub_box(
            src, width, height, mode="band", ratio=ratio, work_dir=work_dir
        )
        box = located["box"]
        # located box 只覆盖采样帧里出现的字形范围；字幕/弹幕可能横向贴到画面
        # 右缘（采样帧没盖住就残留，实测右缘 80px 的“生日快乐”漏掉）。
        # fill 路由本来就是整条底部带处理 → 宽度放宽到全宽，高度仍贴合字形。
        box = {**box, "x": 1, "w": width - 2}
        box = _clamp_delogo_box(box, width, height)
        report["box"] = box
        report["box_source"] = located.get("source")
        report["locate"] = {k: located.get(k) for k in ("norm", "hits", "source")}
        if caption_coverage >= DENSE_COVERAGE_FULL:
            # 字幕几乎全程都在 → “只重编码命中窗口”省不了时间，分段反而漏掉大量画面。
            # 直接全程 delogo（比纯色 fill 更保背景）。
            _encode_dehardsub_delogo(ffmpeg, src, encode_dest, box=box)
            action = "delogo_full"
        else:
            try:
                if _render_fast_box_segments(
                    ffmpeg,
                    src,
                    encode_dest,
                    vf=hardsub_delogo_vf_box(box),
                    report=report,
                    hot_label="delogo",
                    hits=timeline_hits,
                ):
                    action = "delogo_segments"
                elif _render_fast_box_segments(
                    ffmpeg,
                    src,
                    encode_dest,
                    vf=hardsub_fill_filter_box(width, height, box),
                    report=report,
                    hot_label="fill",
                    hits=timeline_hits,
                ):
                    action = "fill_segments"
                else:
                    _encode_dehardsub_fill(
                        ffmpeg, src, encode_dest, width=width, height=height, box=box
                    )
                    action = "fill"
            except RuntimeError:
                _encode_dehardsub_delogo(ffmpeg, src, encode_dest, box=box)
                action = "delogo_fallback"
    else:
        # auto / vlm / band → multipass hardsub (+ mosaic)
        from visual_cleanup import run_multipass_cleanup

        locate_mode = "vlm" if mode_s in ("auto", "vlm") else "band"
        try:
            cleanup = run_multipass_cleanup(
                src,
                encode_dest,
                work_dir=work_dir,
                locate_mode=locate_mode,
                vlm_model=model,
                ratio=ratio,
                max_passes=max_passes,
                demosaic=bool(demosaic),
                dehardsub=bool(_has_captions) or (mode_s != "auto"),
                engine=engine_s,
                demosaic_engine=demosaic_engine_s,
                polish_residual_floor=float(polish_residual_floor),
                active_windows=active_windows,
                dialogue_short_route=str(dialogue_short_route or "auto"),
                progress_path=progress_path,
                boxes_override=boxes_override,
            )
            report.update(cleanup)
            box = cleanup.get("box") or box
            action = str(cleanup.get("action") or "multipass_cleanup")
        except Exception as exc:
            import traceback

            print(f"[dehardsub] multipass failed ({exc}); falling back to single inpaint")
            # Errno 22 这类瞬时故障不打印 traceback 就永远查不到根因。
            traceback.print_exc()
            located = resolve_hardsub_box(
                src,
                width,
                height,
                mode=locate_mode,
                ratio=ratio,
                vlm_model=model,
                work_dir=work_dir,
            )
            box = refine_hardsub_box_glyphs(src, width, height, located["box"])
            report["box"] = box
            report["box_seed"] = located.get("box")
            report["box_source"] = located.get("source")
            try:
                _encode_dehardsub_inpaint(ffmpeg, src, encode_dest, box=box)
                action = f"inpaint_{located.get('source') or 'box'}"
            except Exception as exc2:
                print(f"[dehardsub] inpaint failed ({exc2}); falling back to delogo")
                _encode_dehardsub_delogo(ffmpeg, src, encode_dest, box=box)
                action = f"delogo_{located.get('source') or 'box'}"

    if encode_dest.resolve() != dest.resolve():
        from _inpaint_shared import replace_file_robust
        replace_file_robust(encode_dest, dest)

    # 通用后处理：切镜重复帧 / 水印白糊斑（opt-out: VITUAL_DEHARDSUB_POSTFIX=0）。
    # 检测全部相对 source + regions.json，不含视频特定值；只改命中的帧。
    try:
        from dehardsub_postfix import postfix_enabled, run_postfix
        if postfix_enabled():
            regions_path = dest_dir / "dehardsub_regions.json"
            if regions_path.exists():
                postfix_tmp = dest_dir / "_clean_postfix.mp4"
                final_stats = run_postfix(
                    src, dest, postfix_tmp, regions_path,
                    stats_out=dest_dir / "dehardsub_postfix.json",
                )
                if postfix_tmp.exists() and postfix_tmp.stat().st_size > 0:
                    from _inpaint_shared import replace_file_robust
                    replace_file_robust(postfix_tmp, dest)
                report["postfix"] = {
                    k: final_stats.get(k) for k in
                    ("cut_repeat_frames", "watermark_smear", "bright_watermark_residual",
                     "dark_patch_frames", "source_frames", "clean_frames",
                     "output_frames", "frame_alignment")
                }
    except Exception as exc:  # 后处理失败不影响主产物
        print(f"[dehardsub] postfix skipped: {exc}", flush=True)
        report["postfix_error"] = str(exc)

    # 官方审阅产物：帧准确并排视频 + 全帧风险排序（opt-out: VITUAL_DEHARDSUB_REVIEW=0）。
    # 风险分只用于优先复核，不是画质分；最终以肉眼验收为准。
    try:
        if os.environ.get("VITUAL_DEHARDSUB_REVIEW", "1").strip().lower() not in ("0", "false", "no", "off"):
            from dehardsub_review import build_review_pair, score_risk
            regions_path = dest_dir / "dehardsub_regions.json"
            if regions_path.exists():
                review_path = dest_dir / "dehardsub_review.mp4"
                risk_csv = dest_dir / "frame_risk.csv"
                risk_json = dest_dir / "frame_risk_top.json"
                risk_sheet = dest_dir / "frame_risk_top12.jpg"
                rv = build_review_pair(src, dest, review_path)
                rs = score_risk(src, dest, regions_path, out_csv=risk_csv,
                                out_json=risk_json, out_sheet=risk_sheet)
                report["review"] = {
                    "video": review_path.name,
                    "aligned": rv["aligned"],
                    "frames": rv["written_frames"],
                    "risk_csv": risk_csv.name,
                    "risk_json": risk_json.name,
                    "risk_sheet": risk_sheet.name,
                    "frames_scored": rs["frames_scored"],
                }
    except Exception as exc:  # 审阅产物失败不影响主产物
        print(f"[dehardsub] review skipped: {exc}", flush=True)
        report["review_error"] = str(exc)

    out_wh = probe_video_wh(dest)
    report["action"] = action
    report["dest"] = dest.name
    report["bytes"] = dest.stat().st_size
    report["elapsed_sec"] = round(time.perf_counter() - started, 3)
    report["out_size"] = f"{out_wh[0]}x{out_wh[1]}" if out_wh else None
    report["clock"] = inherit_clock(src)
    if "box" not in report:
        report["box"] = box
    quality = str(report.get("quality") or "ok")
    if quality == "degraded":
        print(
            f"[dehardsub] QUALITY degraded: {report.get('quality_note') or 'polish skipped'}",
            flush=True,
        )
    # Keep a durable progress sidecar for UI/ops (include quality).
    try:
        progress_path.write_text(
            json.dumps(
                {
                    "kind": f"dehardsub_{engine_s}",
                    "status": "done",
                    "quality": quality,
                    "quality_note": report.get("quality_note") or "",
                    "polish_applied": bool(report.get("polish_applied")),
                    "route": report.get("action") or action,
                    "note": report.get("quality_note")
                    or (
                        "residual LaMa polish applied"
                        if report.get("polish_applied")
                        else ""
                    ),
                },
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )
    except OSError:
        pass
    _write_meta(meta_path, report)
    print(
        f"[dehardsub] {action} passes={report.get('pass_count') or 1} "
        f"box={box.get('x')},{box.get('y')} {box.get('w')}x{box.get('h')} "
        f"{report.get('src_size')}→{report.get('out_size')} "
        f"quality={quality} "
        f"→ {dest.name} (score={report.get('score')} hits={report.get('hits')})"
    )
    return dest, report


def remix_body_vf(*, crop_hardsubs: bool, ass_path: Path | None) -> str:
    parts: list[str] = []
    if crop_hardsubs:
        parts.append(hardsub_crop_vf())
    parts.append(vertical_pad_vf())
    if ass_path is not None:
        parts.append(_subtitles_vf(ass_path))
    return ",".join(parts)


def clips_meta_path(work_dir: Path) -> Path:
    return job_media_dir(work_dir) / "clips" / CLIPS_META_NAME


def write_clips_meta(work_dir: Path, spans: list[tuple[float, float]]) -> Path:
    clips_dir = job_media_dir(work_dir) / "clips"
    clean: list[dict[str, float | str]] = []
    for i, (start, end) in enumerate(spans):
        start_f = float(start)
        end_f = float(end)
        if end_f <= start_f:
            continue
        clip_path = clips_dir / f"range_{i:02d}.mp4"
        probed = probe_duration_sec(clip_path) if clip_path.is_file() else None
        dur = probed if probed and probed > 0.05 else max(0.05, end_f - start_f)
        clean.append(
            {
                "file": f"range_{i:02d}.mp4",
                "start": round(start_f, 3),
                "end": round(end_f, 3),
                "duration": round(dur, 3),
            }
        )
    dest = clips_meta_path(work_dir)
    dest.parent.mkdir(parents=True, exist_ok=True)
    _write_meta(dest, {"clock": "clips", "spans": clean})
    return dest


def load_clip_spans(work_dir: Path) -> list[tuple[float, float]]:
    path = clips_meta_path(work_dir)
    if path.is_file():
        try:
            data = json.loads(path.read_text(encoding="utf-8-sig"))
        except (OSError, json.JSONDecodeError, TypeError, ValueError):
            data = {}
        rows = data.get("spans") if isinstance(data, dict) else None
        out: list[tuple[float, float]] = []
        if isinstance(rows, list):
            for row in rows:
                if not isinstance(row, dict):
                    continue
                try:
                    start = float(row.get("start"))
                    end = float(row.get("end"))
                except (TypeError, ValueError):
                    continue
                if end > start >= 0:
                    out.append((start, end))
        if out:
            return out
    return _clip_spans_from_notes(work_dir)


def _clip_spans_from_notes(work_dir: Path) -> list[tuple[float, float]]:
    notes = Path(work_dir) / "notes"
    if not notes.is_dir():
        return []
    wanted = len(list_clip_mp4s(work_dir))
    if wanted <= 0:
        return []
    for lang in ("zh", "zh-Hant", "en"):
        path = notes / lang / "summary.json"
        if not path.is_file():
            continue
        try:
            data = json.loads(path.read_text(encoding="utf-8-sig"))
        except (OSError, json.JSONDecodeError, TypeError, ValueError):
            continue
        points = data.get("key_points") if isinstance(data, dict) else None
        if not isinstance(points, list):
            continue
        spans: list[tuple[float, float]] = []
        for row in points:
            if not isinstance(row, dict):
                continue
            clip = str(row.get("clip") or "")
            if "range_" not in clip:
                continue
            try:
                start = float(row.get("start_sec", row.get("start")))
                end = float(row.get("end_sec", row.get("end")))
            except (TypeError, ValueError):
                continue
            if end > start >= 0:
                spans.append((start, end))
        if len(spans) == wanted:
            return spans
    return []


def caption_clock_for_body(work_dir: Path, body: Path | None) -> str:
    """Return 'clips' when burned cues must use concatenated-range clock."""
    from note_frames import existing_source_video

    if body is None:
        return "source"
    body = Path(body)
    source = existing_source_video(work_dir)
    try:
        if source is not None and body.resolve() == source.resolve():
            return "source"
    except OSError:
        pass
    if body.name.lower().startswith("range_"):
        return "clips"
    meta_clock = _clock_from_sidecar(body)
    if meta_clock:
        return meta_clock
    if body.name in {"concat.mp4", "_clips.mp4"}:
        return "clips"
    if body.name == "_src_av.mp4":
        # No sidecar: remux of clip body still needs clips clock (name alone looks like source).
        if load_clip_spans(work_dir):
            return "clips"
        return "source"
    media = job_media_dir(work_dir)
    concat = media / "concat" / "concat.mp4"
    if concat.is_file() and body.name in {"enhanced.mp4", "compressed.mp4", "concat.mp4"}:
        return "clips"
    if not body.exists() and "concat" in body.as_posix().replace("\\", "/"):
        return "clips"
    return "source"


def _clock_from_sidecar(video: Path) -> str | None:
    names = {
        "concat.mp4": "concat_meta.json",
        "enhanced.mp4": "enhance_meta.json",
        "compressed.mp4": "compress_meta.json",
        "_src_av.mp4": "_src_av_meta.json",
        "_clips.mp4": "concat_meta.json",
    }
    meta_name = names.get(video.name)
    if not meta_name:
        return None
    meta = video.parent / meta_name
    if video.name == "_clips.mp4" and not meta.is_file():
        meta = video.parent.parent / "concat" / "concat_meta.json"
    if not meta.is_file():
        return None
    try:
        data = json.loads(meta.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError, TypeError, ValueError):
        return None
    clock = str(data.get("clock") or "").strip().lower()
    if clock in {"clips", "source"}:
        return clock
    return None


def inherit_clock(src: Path) -> str:
    if src.name.lower().startswith("range_") or src.name in {"concat.mp4", "_clips.mp4"}:
        return "clips"
    return _clock_from_sidecar(src) or "source"


_DURATION_RE = re.compile(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)")


def _ffprobe_bin(ffmpeg: str) -> str | None:
    exe = Path(ffmpeg)
    names = ("ffprobe.exe", "ffprobe") if exe.suffix.lower() == ".exe" else ("ffprobe", "ffprobe.exe")
    for name in names:
        cand = exe.with_name(name)
        if cand.is_file():
            return str(cand)
    which = shutil.which("ffprobe") or shutil.which("ffprobe.exe")
    return which


def _parse_duration_text(raw: str | None) -> float | None:
    text = (raw or "").strip().splitlines()
    if not text:
        return None
    token = text[0].strip().lower()
    if token in {"n/a", "nan", ""}:
        return None
    try:
        dur = float(token)
    except ValueError:
        return None
    return dur if dur > 0.05 else None


def probe_duration_sec(path: Path) -> float | None:
    """Video-clock duration of an encoded file. None if it cannot be probed.

    Prefers the video stream so AAC padding does not stretch the overlay shift.
    """
    if not path.is_file():
        return None
    try:
        ffmpeg = find_ffmpeg()
    except FileNotFoundError:
        return None
    probe = _ffprobe_bin(ffmpeg)
    if probe:
        for args in (
            [
                probe,
                "-v",
                "error",
                "-select_streams",
                "v:0",
                "-show_entries",
                "stream=duration",
                "-of",
                "default=noprint_wrappers=1:nokey=1",
                str(path),
            ],
            [
                probe,
                "-v",
                "error",
                "-show_entries",
                "format=duration",
                "-of",
                "default=noprint_wrappers=1:nokey=1",
                str(path),
            ],
        ):
            r = subprocess.run(
                args,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
            )
            dur = _parse_duration_text(r.stdout)
            if dur:
                return dur
    r = subprocess.run(
        [ffmpeg, "-hide_banner", "-i", str(path)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    blob = f"{r.stderr or ''}\n{r.stdout or ''}"
    m = _DURATION_RE.search(blob)
    if not m:
        return None
    h, mi, s = int(m.group(1)), int(m.group(2)), float(m.group(3))
    dur = h * 3600 + mi * 60 + s
    return dur if dur > 0.05 else None


def scale_span_durations(durs: list[float], body_dur: float | None) -> list[float]:
    """Stretch clip lengths so their sum matches the encoded body the player shows."""
    if not durs:
        return durs
    total = sum(durs)
    try:
        target = float(body_dur) if body_dur is not None else 0.0
    except (TypeError, ValueError):
        target = 0.0
    if total <= 0.05 or target <= 0.05:
        return durs
    scale = target / total
    if abs(scale - 1.0) < 0.001:
        return durs
    return [d * scale for d in durs]


def intro_duration_in_remix(remix: Path, body: Path, fallback: float) -> float:
    """Intro length on the concatenated remix clock (remix minus encoded body)."""
    remix_d = probe_duration_sec(remix)
    body_d = probe_duration_sec(body)
    if remix_d and body_d and remix_d > body_d + 0.04:
        return round(remix_d - body_d, 3)
    try:
        fb = float(fallback)
    except (TypeError, ValueError):
        fb = 0.0
    return fb if fb > 0 else 0.0


_SILENCE_START_RE = re.compile(r"silence_start:\s*([-0-9.]+)")
_SILENCE_END_RE = re.compile(r"silence_end:\s*([0-9.]+)")


def probe_stream_duration_sec(path: Path, stream: str = "a:0") -> float | None:
    """Duration of one stream (default audio). Overlay must follow the audio clock."""
    if not path.is_file():
        return None
    try:
        ffmpeg = find_ffmpeg()
    except FileNotFoundError:
        return None
    probe = _ffprobe_bin(ffmpeg)
    if probe:
        r = subprocess.run(
            [
                probe,
                "-v",
                "error",
                "-select_streams",
                stream,
                "-show_entries",
                "stream=duration",
                "-of",
                "default=noprint_wrappers=1:nokey=1",
                str(path),
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        dur = _parse_duration_text(r.stdout)
        if dur:
            return dur
        r = subprocess.run(
            [
                probe,
                "-v",
                "error",
                "-show_entries",
                "format=duration",
                "-of",
                "default=noprint_wrappers=1:nokey=1",
                str(path),
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        dur = _parse_duration_text(r.stdout)
        if dur:
            return dur
    # No ffprobe / N/A stream duration: fall back to container Duration from ffmpeg -i.
    return probe_duration_sec(path)


def has_audio_stream(path: Path) -> bool:
    """True when ffmpeg reports an audio stream (works without ffprobe)."""
    if not path.is_file():
        return False
    try:
        ffmpeg = find_ffmpeg()
    except FileNotFoundError:
        return False
    try:
        r = subprocess.run(
            [ffmpeg, "-hide_banner", "-i", str(path)],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=30,
        )
    except Exception:
        return False
    blob = f"{r.stderr or ''}\n{r.stdout or ''}"
    return bool(re.search(r"Stream #.*Audio:", blob))


def clamp_overlay_cues(
    cues: list[dict],
    duration: float | None,
    *,
    tol: float = 0.12,
) -> list[dict]:
    """Drop/clamp cues that run past the playing file so mid/tail cannot hang off-end."""
    try:
        limit = float(duration) if duration is not None else 0.0
    except (TypeError, ValueError):
        limit = 0.0
    if limit <= 0.05:
        return cues
    out: list[dict] = []
    for row in cues:
        try:
            start = float(row["start"])
            end = float(row["end"])
        except (KeyError, TypeError, ValueError):
            continue
        if start >= limit - 0.01:
            continue
        end = min(end, limit + tol)
        if end <= start:
            continue
        item = dict(row)
        item["start"] = round(start, 3)
        item["end"] = round(end, 3)
        out.append(item)
    return out


def parse_leading_silence_sec(log: str) -> float | None:
    """First silence_end when the file starts silent (intro card). None otherwise."""
    starts = [float(x) for x in _SILENCE_START_RE.findall(log or "")]
    ends = [float(x) for x in _SILENCE_END_RE.findall(log or "")]
    if not starts or not ends:
        return None
    if starts[0] > 0.08:
        return None
    end = ends[0]
    return end if end > 0.04 else None


def probe_leading_silence_sec(path: Path) -> float | None:
    """When speech/audio begins after a silent intro, on the playing file's audio clock."""
    if not path.is_file():
        return None
    try:
        ffmpeg = find_ffmpeg()
    except FileNotFoundError:
        return None
    r = subprocess.run(
        [
            ffmpeg,
            "-hide_banner",
            "-i",
            str(path),
            "-af",
            "silencedetect=noise=-40dB:d=0.08",
            "-f",
            "null",
            "-",
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    return parse_leading_silence_sec(f"{r.stderr or ''}\n{r.stdout or ''}")


def overlay_intro_sec(
    remix: Path,
    body: Path,
    fallback: float,
    *,
    requested: float | None = None,
) -> float:
    """Intro length for overlay cues: leading silence of remix, else audio remix−body.

    Captions must start when the viewer hears the body, not when a sidecar file
    reports a container duration.
    """
    try:
        expect = float(requested if requested and requested > 0 else fallback or 0)
    except (TypeError, ValueError):
        expect = 0.0
    silence = probe_leading_silence_sec(remix)
    if silence is not None:
        if expect > 0 and abs(silence - expect) <= 0.55:
            return round(silence, 3)
        remix_d = probe_duration_sec(remix) or 0.0
        if expect <= 0 and 0.04 < silence < max(0.2, remix_d * 0.45):
            return round(silence, 3)
    ra = probe_stream_duration_sec(remix, "a:0")
    ba = probe_stream_duration_sec(body, "a:0")
    if ra and ba and ra > ba + 0.04:
        audio_diff = round(ra - ba, 3)
        if expect <= 0 or abs(audio_diff - expect) <= 0.8:
            return audio_diff
    return intro_duration_in_remix(remix, body, fallback)


def clip_span_durations(work_dir: Path, spans: list[tuple[float, float]]) -> list[float]:
    path = clips_meta_path(work_dir)
    if path.is_file():
        try:
            data = json.loads(path.read_text(encoding="utf-8-sig"))
        except (OSError, json.JSONDecodeError, TypeError, ValueError):
            data = {}
        rows = data.get("spans") if isinstance(data, dict) else None
        if isinstance(rows, list) and len(rows) == len(spans):
            stored: list[float] = []
            for row in rows:
                if not isinstance(row, dict):
                    stored = []
                    break
                try:
                    dur = float(row.get("duration"))
                except (TypeError, ValueError):
                    stored = []
                    break
                if dur <= 0.05:
                    stored = []
                    break
                stored.append(dur)
            if len(stored) == len(spans):
                return stored
    clips = job_media_dir(work_dir) / "clips"
    out: list[float] = []
    for i, (start, end) in enumerate(spans):
        probed = probe_duration_sec(clips / f"range_{i:02d}.mp4")
        if probed and probed > 0.05:
            out.append(probed)
        else:
            out.append(max(0.05, float(end) - float(start)))
    return out


def _vtt_timestamp(sec: float) -> str:
    t = max(0.0, float(sec))
    h = int(t // 3600)
    m = int((t % 3600) // 60)
    s = t % 60
    return f"{h:02d}:{m:02d}:{s:06.3f}"


def write_overlay_cues(
    dest_json: Path,
    dest_vtt: Path,
    cues: list[dict],
    *,
    intro_sec: float,
    clock: str,
) -> None:
    payload = {
        "clock": "remix",
        "source_clock": clock,
        "intro_sec": round(float(intro_sec), 3),
        "overlay": True,
        "audio_clock": True,
        "cues": cues,
    }
    dest_json.parent.mkdir(parents=True, exist_ok=True)
    dest_json.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    lines = ["WEBVTT", ""]
    for i, row in enumerate(cues, start=1):
        text = str(row.get("text") or "").strip()
        if not text:
            continue
        start = float(row["start"])
        end = float(row["end"])
        if end <= start:
            continue
        ident = str(row.get("kind") or "cue")
        lines.append(f"{i}-{ident}")
        lines.append(f"{_vtt_timestamp(start)} --> {_vtt_timestamp(end)}")
        lines.append(text.replace("\n", " "))
        lines.append("")
    dest_vtt.write_text("\n".join(lines).strip() + "\n", encoding="utf-8")


def caption_events_for_body(
    work_dir: Path,
    srt: Path,
    *,
    body: Path | None = None,
    shift: float = 0.0,
    timeline_dur: float | None = None,
    clock: str | None = None,
) -> list[tuple[float, float, str, str]]:
    from pipeline import parse_srt
    from segment_subs import remap_cues_to_spans

    segs = parse_srt(srt)
    clock_name = clock or caption_clock_for_body(work_dir, body)
    if clock_name == "clips":
        spans = load_clip_spans(work_dir)
        if spans:
            durs = scale_span_durations(clip_span_durations(work_dir, spans), timeline_dur)
            segs = remap_cues_to_spans(segs, spans, durations=durs)
    out: list[tuple[float, float, str, str]] = []
    for seg in segs:
        text = str(seg.get("text") or "").strip()
        if not text:
            continue
        start = float(seg["start"]) + float(shift)
        end = float(seg["end"]) + float(shift)
        if end > start:
            out.append((start, end, "Caption", text))
    return out


def vertical_pad_vf(width: int = REMIX_W, height: int = REMIX_H) -> str:
    w = max(2, int(width) // 2 * 2)
    h = max(2, int(height) // 2 * 2)
    return (
        f"scale={w}:{h}:force_original_aspect_ratio=decrease,"
        f"pad={w}:{h}:(ow-iw)/2:(oh-ih)/2:black,setsar=1,fps=30,format=yuv420p"
    )


def _sec_to_ass(t: float) -> str:
    t = max(0.0, float(t))
    h = int(t // 3600)
    m = int((t % 3600) // 60)
    s = t % 60
    return f"{h}:{m:02d}:{s:05.2f}"


def write_ass_file(
    dest: Path,
    events: list[tuple[float, float, str, str]],
    *,
    width: int = REMIX_W,
    height: int = REMIX_H,
) -> Path:
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    dialogues = []
    for start, end, style, text in events:
        if end <= start:
            continue
        body = ass_escape("\\N".join(wrap_title(text, width=18, max_lines=6) or [text]))
        if style == "Title":
            body = ass_escape("\\N".join(wrap_title(text, width=16, max_lines=4) or [text]))
        dialogues.append(
            f"Dialogue: 0,{_sec_to_ass(start)},{_sec_to_ass(end)},{style},,0,0,0,,{body}"
        )
    header = (
        "[Script Info]\n"
        "ScriptType: v4.00+\n"
        f"PlayResX: {int(width)}\n"
        f"PlayResY: {int(height)}\n"
        "WrapStyle: 2\n"
        "ScaledBorderAndShadow: yes\n\n"
        "[V4+ Styles]\n"
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, "
        "BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, "
        "BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding\n"
        "Style: Title,Microsoft YaHei,64,&H00FFFFFF,&H000000FF,&H64000000,&H64000000,"
        "-1,0,0,0,100,100,0,0,1,3,0,5,70,70,0,1\n"
        "Style: Caption,Microsoft YaHei,42,&H00FFFFFF,&H000000FF,&H64000000,&H64000000,"
        "-1,0,0,0,100,100,0,0,1,2,0,2,48,48,90,1\n\n"
        "[Events]\n"
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
    )
    dest.write_text(header + "\n".join(dialogues) + "\n", encoding="utf-8")
    return dest


def _subtitles_vf(ass_path: Path) -> str:
    p = ass_path.resolve().as_posix().replace("\\", "/")
    p = p.replace(":", r"\:")
    return f"subtitles='{p}'"


def load_note_hook(work_dir: Path, prefer: str | None = None) -> dict[str, str]:
    notes = Path(work_dir) / "notes"
    order: list[str] = []
    if prefer:
        order.append(prefer)
    order.extend(["zh", "zh-Hant", "en"])
    if notes.is_dir():
        order.extend(p.name for p in notes.iterdir() if p.is_dir())
    seen: set[str] = set()
    for lang in order:
        if not lang or lang in seen:
            continue
        seen.add(lang)
        path = notes / lang / "summary.json"
        if not path.is_file():
            continue
        try:
            data = json.loads(path.read_text(encoding="utf-8-sig"))
        except (OSError, json.JSONDecodeError, TypeError, ValueError):
            continue
        if not isinstance(data, dict):
            continue
        title = str(data.get("title") or "").strip()
        one = str(data.get("one_liner") or data.get("keypoints_intro") or "").strip()
        if title or one:
            return {"lang": lang, "title": title or one, "one_liner": one or title}
    return {"lang": prefer or "zh", "title": "", "one_liner": ""}


def find_remix_srt(work_dir: Path, lang: str | None = None) -> Path | None:
    from job_layout import list_locale_srts, locale_srt_path

    if lang:
        p = locale_srt_path(work_dir, lang)
        if p.is_file() and p.stat().st_size > 8:
            return p
    srts = list_locale_srts(work_dir)
    for key in (lang, "zh", "zh-Hant", "en"):
        if key and key in srts:
            return srts[key]
    if srts:
        return next(iter(srts.values()))
    return None


def _caption_events(srt: Path, shift: float) -> list[tuple[float, float, str, str]]:
    from pipeline import parse_srt

    out: list[tuple[float, float, str, str]] = []
    for seg in parse_srt(srt):
        text = str(seg.get("text") or "").strip()
        if not text:
            continue
        start = float(seg["start"]) + shift
        end = float(seg["end"]) + shift
        out.append((start, end, "Caption", text))
    return out


def ensure_video_has_audio(
    work_dir: Path,
    video: Path,
    *,
    clock: str | None = None,
) -> Path:
    """Mux job WAV onto a video-only file so intro concat can bind [0:a]/[1:a]."""
    video = Path(video)
    if has_audio_stream(video):
        return video
    from job_layout import existing_wav

    wav = existing_wav(work_dir)
    if wav is None or not wav.is_file():
        return video
    clock_name = (clock or caption_clock_for_body(work_dir, video) or "source").strip().lower()
    if clock_name not in {"clips", "source"}:
        clock_name = "source"
    dest = job_remix_dir(work_dir) / "_src_av.mp4"
    ffmpeg = find_ffmpeg()
    # Prefer video length so a longer wav cannot stretch a short clip body.
    vid_dur = probe_duration_sec(video)
    cmd = [
        ffmpeg,
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-i",
        str(video),
        "-i",
        str(wav),
        "-map",
        "0:v:0",
        "-map",
        "1:a:0",
        "-c:v",
        "copy",
        "-c:a",
        "aac",
        "-b:a",
        f"{DEFAULT_AUDIO_K}k",
        "-ar",
        "44100",
        "-ac",
        "2",
        "-shortest",
        "-movflags",
        "+faststart",
    ]
    if vid_dur and vid_dur > 0.05:
        cmd.extend(["-t", f"{vid_dur:.3f}"])
    cmd.append(str(dest))
    _run_ffmpeg(cmd)
    _write_meta(
        dest.with_name("_src_av_meta.json"),
        {"clock": clock_name, "src": video.name, "bytes": dest.stat().st_size if dest.is_file() else 0},
    )
    return dest


def _encode_clip(
    ffmpeg: str,
    dest: Path,
    *,
    inputs: list[str],
    vf: str | None,
    duration: float | None = None,
    audio_af: str | None = None,
) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    cmd = [ffmpeg, "-y", "-hide_banner", "-loglevel", "error", *inputs]
    if vf:
        cmd.extend(["-vf", vf])
    if audio_af:
        cmd.extend(["-af", audio_af])
    if duration is not None:
        cmd.extend(["-t", f"{float(duration):.6f}", "-shortest"])
    cmd.extend(
        [
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-crf",
            "23",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-b:a",
            f"{DEFAULT_AUDIO_K}k",
            "-ar",
            "44100",
            "-ac",
            "2",
            # Cut AAC encoder delay so intro container ≈ silence_end.
            "-muxdelay",
            "0",
            "-muxpreload",
            "0",
            "-movflags",
            "+faststart",
            str(dest),
        ]
    )
    _run_ffmpeg(cmd)
    if not dest.is_file() or dest.stat().st_size < 800:
        raise RuntimeError(f"ffmpeg produced empty file: {dest}")


def snap_duration_to_fps(sec: float, fps: float = 30.0) -> float:
    """Snap seconds to an integer frame count so lavfi color/anullsrc share one clock."""
    try:
        s = float(sec)
    except (TypeError, ValueError):
        return 0.0
    if s <= 0:
        return 0.0
    rate = float(fps) if fps and fps > 0 else 30.0
    frames = max(1, int(round(s * rate)))
    return frames / rate


def encode_intro_card(
    ffmpeg: str,
    dest: Path,
    *,
    duration: float,
    width: int = REMIX_W,
    height: int = REMIX_H,
    fps: float = 30.0,
) -> float:
    """Encode a silent title-card clip with frame-exact duration (reduces AAC skew)."""
    dur = snap_duration_to_fps(duration, fps=fps)
    if dur <= 0:
        raise ValueError("intro duration must be > 0")
    af = (
        f"atrim=0:{dur:.6f},asetpts=PTS-STARTPTS,"
        f"apad=whole_dur={dur:.6f}"
    )
    inputs = [
        "-f",
        "lavfi",
        "-i",
        f"color=c=0x111111:s={width}x{height}:d={dur:.6f}:r={fps:g}",
        "-f",
        "lavfi",
        "-i",
        f"anullsrc=r=44100:cl=stereo:d={dur:.6f}",
    ]
    _encode_clip(
        ffmpeg,
        dest,
        inputs=inputs,
        vf=None,
        duration=dur,
        audio_af=af,
    )
    return probe_duration_sec(dest) or dur


def resolve_remix_body(work_dir: Path, *, working: Path | None = None) -> Path | None:
    from note_frames import existing_source_video

    source = existing_source_video(work_dir)
    clips = list_clip_mp4s(work_dir)
    if working is not None and working.is_file():
        if source is None or working.resolve() != source.resolve():
            return working
    if len(clips) >= MIN_CONCAT:
        return concat_videos(
            clips,
            job_remix_dir(work_dir) / "_clips.mp4",
            height=DEFAULT_COMPRESS_HEIGHT,
        )
    if len(clips) == 1:
        return clips[0]
    if working is not None and working.is_file():
        return working
    return source


def remix_vertical_notes(
    work_dir: Path,
    dest: Path | None = None,
    *,
    body: Path | None = None,
    media_opts: dict | None = None,
) -> Path:
    """WF-07 template vertical_notes: 9:16 canvas, title card, captions as overlay (not burned)."""
    work_dir = Path(work_dir)
    opts = normalize_media_opts(media_opts)
    remix_dir = job_remix_dir(work_dir)
    dest = Path(dest) if dest else remix_dir / "remix.mp4"
    src = Path(body) if body else resolve_remix_body(work_dir)
    if src is None or not src.is_file():
        raise FileNotFoundError(src or work_dir)
    # Clock must follow the body we resolved (e.g. _clips.mp4), not a remuxed
    # sidecar name like _src_av.mp4 — otherwise full-timeline SRT is hung on a short cut.
    clock = caption_clock_for_body(work_dir, src)
    src = ensure_video_has_audio(work_dir, src, clock=clock)

    hook = load_note_hook(work_dir, prefer=opts.get("remix_lang") or None)
    title = opts.get("remix_title") or hook.get("one_liner") or hook.get("title") or src.stem
    intro_sec = float(opts.get("remix_intro_sec") or 0)
    if not str(title).strip():
        intro_sec = 0.0

    ffmpeg = find_ffmpeg()
    intro_path = remix_dir / "_intro.mp4"
    body_path = remix_dir / "_body.mp4"
    crop_hardsubs = bool(opts.get("remix_crop_hardsubs", True))
    srt = find_remix_srt(work_dir, hook.get("lang") or opts.get("remix_lang"))

    body_vf = remix_body_vf(crop_hardsubs=crop_hardsubs, ass_path=None)
    pad_only = vertical_pad_vf()

    try:
        _encode_clip(ffmpeg, body_path, inputs=["-i", str(src)], vf=body_vf)
    except RuntimeError:
        if crop_hardsubs:
            try:
                _encode_clip(ffmpeg, body_path, inputs=["-i", str(src)], vf=pad_only)
                crop_hardsubs = False
            except RuntimeError:
                raise
        else:
            raise

    pieces: list[Path] = []
    intro_actual = 0.0
    intro_requested = 0.0
    if intro_sec > 0:
        intro_requested = snap_duration_to_fps(intro_sec)
        try:
            intro_actual = encode_intro_card(
                ffmpeg,
                intro_path,
                duration=intro_requested,
            )
            pieces.append(intro_path)
            intro_sec = intro_requested
        except RuntimeError:
            intro_sec = 0.0
            intro_actual = 0.0
            intro_requested = 0.0

    pieces.append(body_path)
    if len(pieces) == 1:
        if pieces[0].resolve() != dest.resolve():
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(pieces[0], dest)
        intro_actual = 0.0
    else:
        concat_videos(pieces, dest, height=REMIX_H)
        intro_actual = overlay_intro_sec(
            dest, body_path, intro_actual, requested=intro_sec
        )

    remix_audio = probe_stream_duration_sec(dest, "a:0") or probe_duration_sec(dest)
    if remix_audio and remix_audio > intro_actual:
        body_dur = remix_audio - intro_actual
    else:
        body_dur = probe_duration_sec(body_path)
    overlay_cues: list[dict] = []
    if intro_actual > 0 and str(title).strip():
        overlay_cues.append(
            {
                "start": 0.0,
                "end": round(intro_actual, 3),
                "kind": "title",
                "text": str(title).strip(),
            }
        )
    if srt is not None:
        for start, end, _style, text in caption_events_for_body(
            work_dir,
            srt,
            body=src,
            shift=intro_actual,
            timeline_dur=body_dur,
            clock=clock,
        ):
            overlay_cues.append(
                {
                    "start": round(start, 3),
                    "end": round(end, 3),
                    "kind": "caption",
                    "text": text,
                }
            )
    remix_limit = probe_duration_sec(dest) or remix_audio
    overlay_cues = clamp_overlay_cues(overlay_cues, remix_limit)
    write_overlay_cues(
        remix_dir / "remix_cues.json",
        remix_dir / "remix.vtt",
        overlay_cues,
        intro_sec=intro_actual,
        clock=clock,
    )
    for stale in ("captions.ass", "intro.ass"):
        (remix_dir / stale).unlink(missing_ok=True)

    _write_meta(
        remix_dir / "remix_meta.json",
        {
            "template": REMIX_TEMPLATE,
            "src": src.name,
            "title": title,
            "one_liner": hook.get("one_liner") or title,
            "notes_lang": hook.get("lang"),
            "intro_sec": intro_actual or intro_sec,
            "intro_requested": intro_requested or intro_sec,
            "burn_subs": False,
            "overlay": True,
            "crop_hardsubs": bool(crop_hardsubs),
            "caption_clock": clock,
            "srt": srt.name if srt else None,
            "clips": [src.name],
            "size": f"{REMIX_W}x{REMIX_H}",
            "bytes": dest.stat().st_size if dest.is_file() else 0,
        },
    )
    purged = purge_stale_locale_remixes(remix_dir)
    if purged:
        print(f"[remix] purged locale artifacts: {purged}")
    return dest


CANONICAL_REMIX_FILES = frozenset(
    {
        "remix.mp4",
        "remix.vtt",
        "remix_cues.json",
        "remix_meta.json",
        "preview.html",
        "concat_meta.json",
    }
)


def purge_stale_locale_remixes(remix_dir: Path) -> list[str]:
    """Drop remix_<lang>.* leftovers; site only serves remix.mp4 / cues / vtt."""
    remix_dir = Path(remix_dir)
    if not remix_dir.is_dir():
        return []
    removed: list[str] = []
    for path in remix_dir.iterdir():
        if not path.is_file():
            continue
        name = path.name
        if name.startswith("_") or name in CANONICAL_REMIX_FILES:
            continue
        if name.startswith("remix_"):
            path.unlink(missing_ok=True)
            removed.append(name)
    return removed


def write_media_status(work_dir: Path, payload: dict) -> Path:
    """Persist postproc/remix outcome next to media/ (job may still be content-done)."""
    path = job_media_dir(work_dir) / "media_status.json"
    data = dict(payload)
    data.setdefault("updated_at", time.time())
    _write_meta(path, data)
    return path


def _write_meta(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def _run_ffmpeg(cmd: list[str]) -> None:
    r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if r.returncode != 0:
        err = (r.stderr or r.stdout or "ffmpeg failed").strip()
        raise RuntimeError(err[-2000:])


def _x264_out(
    ffmpeg: str,
    src: Path,
    dest: Path,
    *,
    vf: str | None,
    crf: int,
    audio_k: int = DEFAULT_AUDIO_K,
) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    cmd = [ffmpeg, "-y", "-hide_banner", "-loglevel", "error", "-i", str(src)]
    if vf:
        cmd.extend(["-vf", vf])
    cmd.extend(
        [
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-crf",
            str(int(crf)),
            "-c:a",
            "aac",
            "-b:a",
            f"{int(audio_k)}k",
            "-movflags",
            "+faststart",
            str(dest),
        ]
    )
    _run_ffmpeg(cmd)
    if not dest.is_file() or dest.stat().st_size < 800:
        raise RuntimeError(f"ffmpeg produced empty file: {dest}")


def _keyframe_times_ffmpeg(ffmpeg: str, src: Path) -> list[float] | None:
    """Keyframe timestamps using only ffmpeg (no ffprobe): dump I-frame pts_time via showinfo."""
    try:
        r = subprocess.run(
            [
                ffmpeg,
                "-hide_banner",
                "-i",
                str(src),
                "-vf",
                "select=eq(pict_type\\,I),showinfo",
                "-f",
                "null",
                "-",
            ],
            capture_output=True,
            text=True,
            timeout=300,
        )
    except Exception:
        return None
    out: list[float] = []
    for line in (r.stderr or "").splitlines():
        m = re.search(r"pts_time:([0-9]+(?:\.[0-9]+)?)", line)
        if m:
            try:
                out.append(float(m.group(1)))
            except ValueError:
                continue
    return out or None


def _keyframe_times(ffmpeg: str, src: Path) -> list[float] | None:
    """Dense list of keyframe timestamps (seconds); tries ffprobe, falls back to ffmpeg-only."""
    probe = _ffprobe_bin(ffmpeg)
    if probe:
        try:
            r = subprocess.run(
                [
                    probe,
                    "-v",
                    "error",
                    "-select_streams",
                    "v:0",
                    "-skip_frame",
                    "nokey",
                    "-show_entries",
                    "frame=pts_time",
                    "-of",
                    "csv=p=0",
                    str(src),
                ],
                capture_output=True,
                text=True,
                timeout=120,
            )
            if r.returncode == 0 and r.stdout:
                out: list[float] = []
                for line in r.stdout.splitlines():
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        out.append(float(line))
                    except ValueError:
                        continue
                if out:
                    return out
        except Exception:
            pass
    return _keyframe_times_ffmpeg(ffmpeg, src)


def _video_pix_fmt_ffmpeg(ffmpeg: str, src: Path) -> str | None:
    """Pixel format via ffmpeg -i parse (no ffprobe needed)."""
    try:
        r = subprocess.run(
            [ffmpeg, "-hide_banner", "-i", str(src)],
            capture_output=True,
            text=True,
            timeout=60,
        )
    except Exception:
        return None
    m = re.search(r",\s*(yuv\w+)\b", r.stderr or "")
    return m.group(1) if m else None


def _video_pix_fmt(ffmpeg: str, src: Path) -> str | None:
    """Video stream pixel format; tries ffprobe, falls back to ffmpeg-only parse."""
    probe = _ffprobe_bin(ffmpeg)
    if probe:
        try:
            r = subprocess.run(
                [
                    probe,
                    "-v",
                    "error",
                    "-select_streams",
                    "v:0",
                    "-show_entries",
                    "stream=pix_fmt",
                    "-of",
                    "csv=p=0",
                    str(src),
                ],
                capture_output=True,
                text=True,
                timeout=60,
            )
            if r.returncode == 0 and r.stdout.strip():
                return r.stdout.strip()
        except Exception:
            pass
    return _video_pix_fmt_ffmpeg(ffmpeg, src)


def _x264_out_range(
    ffmpeg: str,
    src: Path,
    dest: Path,
    *,
    start: float,
    end: float,
    vf: str | None,
    crf: int,
    audio_k: int = DEFAULT_AUDIO_K,
    copy_video: bool = False,
) -> None:
    span = max(0.0, float(end) - float(start))
    if span <= 0.03:
        raise RuntimeError(f"invalid ffmpeg range: {start}..{end}")
    dest.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        ffmpeg,
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-ss",
        f"{max(0.0, float(start)):.3f}",
        "-i",
        str(src),
        "-t",
        f"{span:.3f}",
    ]
    if vf:
        cmd.extend(["-vf", vf])
    if copy_video:
        cmd.extend(
            [
                "-c:v",
                "copy",
                "-c:a",
                "aac",
                "-b:a",
                f"{int(audio_k)}k",
                "-movflags",
                "+faststart",
                str(dest),
            ]
        )
    else:
        cmd.extend(
            [
                "-c:v",
                "libx264",
                "-preset",
                "veryfast",
                "-crf",
                str(int(crf)),
                "-force_key_frames",
                "0",
                "-c:a",
                "aac",
                "-b:a",
                f"{int(audio_k)}k",
                "-movflags",
                "+faststart",
                str(dest),
            ]
        )
    _run_ffmpeg(cmd)
    if not dest.is_file() or dest.stat().st_size < 800:
        raise RuntimeError(f"ffmpeg range produced empty file: {dest}")


def enhance_video(
    src: Path,
    dest: Path,
    *,
    strength: str = DEFAULT_STRENGTH,
    max_height: int = 1080,
) -> Path:
    src = Path(src)
    dest = Path(dest)
    if not src.is_file():
        raise FileNotFoundError(src)
    opts = normalize_media_opts({"enhance_strength": strength, "enhance_max_height": max_height})
    vf = enhance_vf(opts["enhance_strength"], opts["enhance_max_height"])
    ffmpeg = find_ffmpeg()
    _x264_out(ffmpeg, src, dest, vf=vf, crf=23)
    _write_meta(
        dest.with_name("enhance_meta.json"),
        {
            "src": src.name,
            "strength": opts["enhance_strength"],
            "max_height": opts["enhance_max_height"],
            "vf": vf,
            "clock": inherit_clock(src),
            "bytes": dest.stat().st_size,
        },
    )
    return dest


def compress_video(
    src: Path,
    dest: Path,
    *,
    max_height: int = DEFAULT_COMPRESS_HEIGHT,
    crf: int = DEFAULT_CRF,
) -> Path:
    src = Path(src)
    dest = Path(dest)
    if not src.is_file():
        raise FileNotFoundError(src)
    opts = normalize_media_opts({"compress_height": max_height, "compress_crf": crf})
    vf = compress_vf(opts["compress_height"])
    ffmpeg = find_ffmpeg()
    _x264_out(ffmpeg, src, dest, vf=vf, crf=opts["compress_crf"])
    _write_meta(
        dest.with_name("compress_meta.json"),
        {
            "src": src.name,
            "max_height": opts["compress_height"],
            "crf": opts["compress_crf"],
            "vf": vf,
            "clock": inherit_clock(src),
            "bytes": dest.stat().st_size,
        },
    )
    return dest


def concat_videos(
    clips: list[Path],
    dest: Path,
    *,
    height: int = DEFAULT_COMPRESS_HEIGHT,
) -> Path:
    dest = Path(dest)
    paths = [Path(p) for p in clips if Path(p).is_file()]
    if len(paths) < MIN_CONCAT:
        raise MediaOpsError(f"concat needs at least {MIN_CONCAT} clips, got {len(paths)}")
    ffmpeg = find_ffmpeg()
    dest.parent.mkdir(parents=True, exist_ok=True)
    fc = concat_filter(len(paths), height)
    cmd = [ffmpeg, "-y", "-hide_banner", "-loglevel", "error"]
    for p in paths:
        cmd.extend(["-i", str(p)])
    cmd.extend(
        [
            "-filter_complex",
            fc,
            "-map",
            "[v]",
            "-map",
            "[a]",
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-crf",
            "23",
            "-c:a",
            "aac",
            "-b:a",
            f"{DEFAULT_AUDIO_K}k",
            "-movflags",
            "+faststart",
            str(dest),
        ]
    )
    _run_ffmpeg(cmd)
    if not dest.is_file() or dest.stat().st_size < 800:
        raise RuntimeError(f"concat produced empty file: {dest}")
    _write_meta(
        dest.with_name("concat_meta.json"),
        {
            "clips": [p.name for p in paths],
            "height": height,
            "clock": "clips",
            "bytes": dest.stat().st_size,
        },
    )
    return dest


def cut_range_clips(
    work_dir: Path,
    clips: list[dict] | None,
    *,
    video: Path | None = None,
    max_dur: float = 60.0,
) -> list[Path]:
    """Cut range_XX.mp4 without requiring notes JSON."""
    from note_frames import existing_source_video, extract_video_clip

    spans: list[tuple[float, float]] = []
    for row in clips or []:
        if not isinstance(row, dict):
            continue
        try:
            start = float(row.get("start"))
            end = float(row.get("end"))
        except (TypeError, ValueError):
            continue
        if end > start >= 0:
            spans.append((start, end))
    if not spans:
        return []
    src = video or existing_source_video(work_dir)
    if src is None:
        raise FileNotFoundError(f"no source video in {work_dir}")
    if video is None:
        clean = job_media_dir(work_dir) / "dehardsub" / "clean.mp4"
        if clean.is_file() and clean.stat().st_size > 800:
            src = clean
    src = ensure_video_has_audio(work_dir, src)
    clips_dir = job_media_dir(work_dir) / "clips"
    clips_dir.mkdir(parents=True, exist_ok=True)
    for old in clips_dir.glob("range_*.mp4"):
        old.unlink(missing_ok=True)
    out: list[Path] = []
    used: list[tuple[float, float]] = []
    cap = max(1.0, min(60.0, float(max_dur)))
    for i, (start, end) in enumerate(spans):
        actual_end = min(end, start + cap)
        dest = clips_dir / f"range_{i:02d}.mp4"
        extract_video_clip(src, start, actual_end, dest, max_dur=float(max_dur))
        out.append(dest)
        used.append((start, actual_end))
    if used:
        write_clips_meta(work_dir, used)
    return out


def demosaic_video(
    src: Path,
    dest: Path,
    *,
    work_dir: Path,
    demosaic_engine: str | None = None,
    passes: int | None = None,
) -> dict[str, Any]:
    """去马赛克 only（不处理烧录字幕）。供「去模糊」阶段前置调用。"""
    from visual_cleanup import run_multipass_cleanup

    src = Path(src)
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    engine = (demosaic_engine or DEFAULT_DEMOSAIC_ENGINE).strip().lower()
    if engine not in DEMOSAIC_ENGINES:
        engine = "lama"
    max_passes = DEFAULT_CLEAN_PASSES if passes is None else max(1, min(6, int(passes)))
    report = run_multipass_cleanup(
        src,
        dest,
        work_dir=work_dir,
        locate_mode="band",
        max_passes=max_passes,
        demosaic=True,
        dehardsub=False,
        engine="ocr_telea",
        demosaic_engine=engine,
    )
    meta_path = dest.with_name("demosaic_meta.json")
    _write_meta(
        meta_path,
        {
            "src": src.name,
            "dest": dest.name,
            "demosaic_engine": engine,
            **report,
        },
    )
    return report


def resolve_working_video(
    work_dir: Path,
    *,
    input_from: str | None = None,
) -> Path | None:
    """Prefer explicit handoff key, else last postproc product, else source."""
    from note_frames import existing_source_video
    from workflows import INPUT_AUTO, INPUT_SOURCE, artifact_path_for

    key = (input_from or "").strip()
    if key and key not in (INPUT_AUTO,):
        hit = artifact_path_for(work_dir, key)
        if hit is not None:
            return hit
        if key == INPUT_SOURCE:
            return existing_source_video(work_dir)
        # Fall through to auto chain if override missing on disk.

    for rel in (
        Path("remix") / "remix.mp4",
        Path("compress") / "compressed.mp4",
        Path("enhance") / "enhanced.mp4",
        Path("deblur") / "deblurred.mp4",
        Path("concat") / "concat.mp4",
        Path("dehardsub") / "clean.mp4",
    ):
        p = job_media_dir(work_dir) / rel
        if p.is_file() and p.stat().st_size > 800:
            return p
    return existing_source_video(work_dir)


def run_postproc(
    work_dir: Path,
    enabled: frozenset[str],
    *,
    media_opts: dict | None = None,
    clip_ranges: list[dict] | None = None,
    input_from: str | None = None,
    input_video: Path | None = None,
) -> dict[str, Path]:
    """Run dehardsub → concat → enhance → compress → remix. Missing steps are skipped."""
    from note_frames import existing_source_video

    started = time.perf_counter()
    opts = normalize_media_opts(media_opts)
    produced: dict[str, Path] = {}
    stage_timings: dict[str, float] = {}

    def _write_live_status(current_stage: str | None, status: str = "running") -> None:
        write_media_status(
            work_dir,
            {
                "status": status,
                "postproc_mode": str(opts.get("postproc_mode") or "balanced"),
                "enabled": sorted(enabled),
                "current_stage": current_stage,
                "produced": {k: v.name for k, v in produced.items()},
                "stage_timings_sec": stage_timings,
                "elapsed_sec": round(time.perf_counter() - started, 3),
            },
        )

    _write_live_status(None, status="running")
    source = existing_source_video(work_dir)
    if input_video is not None and Path(input_video).is_file():
        working: Path | None = Path(input_video)
    else:
        working = resolve_working_video(work_dir, input_from=input_from) or source

    if "dehardsub" in enabled:
        stage_started = time.perf_counter()
        _write_live_status("dehardsub", status="running")
        seed = working if working is not None else source
        if seed is None:
            raise FileNotFoundError(f"dehardsub needs a source video in {work_dir}")
        boxes_override: list[dict] | None = None
        if bool(opts.get("dehardsub_require_confirm")):
            regions_path = job_dehardsub_dir(work_dir) / "dehardsub_regions.json"
            payload: dict = {}
            if regions_path.is_file():
                try:
                    payload = json.loads(regions_path.read_text(encoding="utf-8"))
                except (OSError, ValueError, TypeError):
                    payload = {}
            if not (payload.get("confirmed") and payload.get("boxes")):
                detect_dehardsub_regions(
                    work_dir,
                    mode=str(opts.get("dehardsub_mode") or "auto"),
                    ratio=float(opts.get("dehardsub_ratio") or HARDSUB_CROP_RATIO),
                    vlm_model=str(opts.get("dehardsub_vlm_model") or HARDSUB_VLM_MODEL),
                )
                preview = job_dehardsub_dir(work_dir) / "dehardsub_regions_preview.jpg"
                status_payload = {
                    "postproc": "awaiting_confirm",
                    "awaiting_confirm": True,
                    "stages": [],
                    "produced": {},
                    "remix": "skipped",
                    "regions": str(regions_path),
                    "preview": str(preview) if preview.is_file() else None,
                }
                _write_live_status("dehardsub", status="awaiting_confirm")
                write_media_status(work_dir, status_payload)
                print(
                    "[dehardsub] awaiting confirmation: "
                    f"{regions_path} / {preview} — confirm boxes then requeue job"
                )
                return produced
            boxes_override = list(payload["boxes"])
        cleaned, report = strip_hardsubs(
            work_dir,
            video=seed,
            force=bool(opts.get("dehardsub_force")),
            ratio=float(opts.get("dehardsub_ratio") or HARDSUB_CROP_RATIO),
            mode=str(opts.get("dehardsub_mode") or "auto"),
            vlm_model=str(opts.get("dehardsub_vlm_model") or HARDSUB_VLM_MODEL),
            passes=int(opts.get("dehardsub_passes") or DEFAULT_CLEAN_PASSES),
            demosaic=bool(opts.get("dehardsub_demosaic", True)),
            engine=str(opts.get("dehardsub_engine") or DEFAULT_DEHARDSUB_ENGINE),
            polish_residual_floor=float(opts.get("dehardsub_polish_residual_floor") or 0.012),
            dialogue_short_route=str(opts.get("dehardsub_dialogue_short_route") or "auto"),
            demosaic_engine=str(
                opts.get("dehardsub_demosaic_engine") or DEFAULT_DEMOSAIC_ENGINE
            ),
            boxes_override=boxes_override,
            require_confirm=False,
        )
        if report.get("action") not in (None, "skip") and cleaned.is_file():
            produced["dehardsub"] = cleaned
            working = cleaned
        stage_timings["dehardsub"] = round(time.perf_counter() - stage_started, 3)
        _write_live_status("dehardsub", status="running")

    if "concat" in enabled:
        stage_started = time.perf_counter()
        _write_live_status("concat", status="running")
        clips = list_clip_mp4s(work_dir)
        if len(clips) < MIN_CONCAT and clip_ranges:
            clips = cut_range_clips(work_dir, clip_ranges, video=working or source)
        if len(clips) < MIN_CONCAT:
            raise MediaOpsError(
                f"concat needs at least {MIN_CONCAT} MP4 ranges, got {len(clips)}"
            )
        dest = job_concat_dir(work_dir) / "concat.mp4"
        concat_videos(clips, dest, height=opts["compress_height"] or DEFAULT_COMPRESS_HEIGHT)
        produced["concat"] = dest
        working = dest
        stage_timings["concat"] = round(time.perf_counter() - stage_started, 3)
        _write_live_status("concat", status="running")

    if "deblur" in enabled:
        stage_started = time.perf_counter()
        _write_live_status("deblur", status="running")
        if working is None:
            raise FileNotFoundError(f"deblur needs a source video in {work_dir}")
        # 「去模糊」= 去马赛克 + 超分去模糊。缺 ONNX 时仍保留 demosaic 产物。
        deblur_src = working
        if bool(opts.get("deblur_demosaic", True)):
            pre = job_deblur_dir(work_dir) / "_demosaic.mp4"
            try:
                demosaic_video(
                    working,
                    pre,
                    work_dir=work_dir,
                    demosaic_engine=str(
                        opts.get("deblur_demosaic_engine")
                        or opts.get("dehardsub_demosaic_engine")
                        or DEFAULT_DEMOSAIC_ENGINE
                    ),
                    passes=int(opts.get("dehardsub_passes") or DEFAULT_CLEAN_PASSES),
                )
                if pre.is_file() and pre.stat().st_size > 800:
                    deblur_src = pre
                    print(f"[postproc] deblur demosaic ok → {pre.name}")
            except Exception as exc:  # noqa: BLE001
                print(f"[postproc] deblur demosaic skipped ({exc})")
        if str(opts.get("postproc_mode") or "balanced") == "fast":
            from deblur_basicvsr import deblur_video_ffmpeg

            dest = job_deblur_dir(work_dir) / "deblurred.mp4"
            deblur_video_ffmpeg(deblur_src, dest, strength=opts["enhance_strength"])
            produced["deblur"] = dest
            working = dest
        else:
            try:
                from deblur_basicvsr import DeblurUnavailable, deblur_video

                dest = job_deblur_dir(work_dir) / "deblurred.mp4"
                deblur_video(
                    deblur_src,
                    dest,
                    engine=str(opts.get("deblur_engine") or DEFAULT_DEBLUR_ENGINE),
                    max_height=int(opts.get("enhance_max_height") or 720),
                )
                produced["deblur"] = dest
                working = dest
            except ImportError:
                print("[postproc] deblur skipped (module unavailable)")
                if deblur_src is not working and deblur_src.is_file():
                    dest = job_deblur_dir(work_dir) / "deblurred.mp4"
                    if deblur_src.resolve() != dest.resolve():
                        import shutil

                        shutil.copy2(deblur_src, dest)
                    produced["deblur"] = dest
                    working = dest
            except Exception as exc:  # noqa: BLE001
                from deblur_basicvsr import DeblurUnavailable  # noqa: F401

                if isinstance(exc, DeblurUnavailable):
                    print(f"[postproc] deblur skipped ({exc})")
                    if deblur_src is not working and deblur_src.is_file():
                        dest = job_deblur_dir(work_dir) / "deblurred.mp4"
                        if deblur_src.resolve() != dest.resolve():
                            import shutil

                            shutil.copy2(deblur_src, dest)
                        produced["deblur"] = dest
                        working = dest
                else:
                    raise
        stage_timings["deblur"] = round(time.perf_counter() - stage_started, 3)
        _write_live_status("deblur", status="running")

    if "enhance" in enabled:
        stage_started = time.perf_counter()
        _write_live_status("enhance", status="running")
        if working is None:
            raise FileNotFoundError(f"enhance needs a source video in {work_dir}")
        dest = job_enhance_dir(work_dir) / "enhanced.mp4"
        enhance_video(
            working,
            dest,
            strength=opts["enhance_strength"],
            max_height=opts["enhance_max_height"],
        )
        produced["enhance"] = dest
        working = dest
        stage_timings["enhance"] = round(time.perf_counter() - stage_started, 3)
        _write_live_status("enhance", status="running")

    if "compress" in enabled:
        stage_started = time.perf_counter()
        _write_live_status("compress", status="running")
        if working is None:
            raise FileNotFoundError(f"compress needs a source video in {work_dir}")
        dest = job_compress_dir(work_dir) / "compressed.mp4"
        compress_video(
            working,
            dest,
            max_height=opts["compress_height"],
            crf=opts["compress_crf"],
        )
        produced["compress"] = dest
        working = dest
        stage_timings["compress"] = round(time.perf_counter() - stage_started, 3)
        _write_live_status("compress", status="running")

    if "remix" in enabled:
        stage_started = time.perf_counter()
        _write_live_status("remix", status="running")
        body = resolve_remix_body(work_dir, working=working)
        if body is None:
            raise FileNotFoundError(f"remix needs a source video in {work_dir}")
        dest = job_remix_dir(work_dir) / "remix.mp4"
        remix_opts = dict(opts)
        # Avoid double-cropping when dehardsub already removed the bottom band.
        clean = job_media_dir(work_dir) / "dehardsub" / "clean.mp4"
        if clean.is_file() and body.resolve() == clean.resolve():
            remix_opts["remix_crop_hardsubs"] = False
        elif clean.is_file() and "dehardsub" in enabled:
            # Body may be compress/enhance of clean — still skip hardsub crop.
            meta = clean.with_name("dehardsub_meta.json")
            if meta.is_file():
                try:
                    data = json.loads(meta.read_text(encoding="utf-8"))
                    if data.get("action") not in (None, "skip"):
                        remix_opts["remix_crop_hardsubs"] = False
                except (OSError, json.JSONDecodeError, TypeError, ValueError):
                    pass
        remix_vertical_notes(work_dir, dest, body=body, media_opts=remix_opts)
        produced["remix"] = dest
        stage_timings["remix"] = round(time.perf_counter() - stage_started, 3)
        _write_live_status("remix", status="running")

    write_media_status(
        work_dir,
        {
            "status": "done",
            "postproc_mode": str(opts.get("postproc_mode") or "balanced"),
            "enabled": sorted(enabled),
            "current_stage": None,
            "produced": {k: v.name for k, v in produced.items()},
            "stage_timings_sec": stage_timings,
            "elapsed_sec": round(time.perf_counter() - started, 3),
        },
    )
    return produced


def copy_derived_to_site(work_dir: Path, slug: str, site_public: Path) -> int:
    media = job_media_dir(work_dir)
    dest = Path(site_public) / "derived" / slug
    dest.mkdir(parents=True, exist_ok=True)
    n = 0
    mapping = {
        "clean.mp4": media / "dehardsub" / "clean.mp4",
        "dehardsub_meta.json": media / "dehardsub" / "dehardsub_meta.json",
        "deblurred.mp4": media / "deblur" / "deblurred.mp4",
        "concat.mp4": media / "concat" / "concat.mp4",
        "enhanced.mp4": media / "enhance" / "enhanced.mp4",
        "compressed.mp4": media / "compress" / "compressed.mp4",
        "remix.mp4": media / "remix" / "remix.mp4",
        "remix_cues.json": media / "remix" / "remix_cues.json",
        "remix.vtt": media / "remix" / "remix.vtt",
    }
    keep: set[str] = set()

    def _atomic_copy(src: Path, dst: Path) -> None:
        tmp = dst.with_suffix(dst.suffix + f".tmp.{os.getpid()}")
        try:
            tmp.write_bytes(src.read_bytes())
            os.replace(tmp, dst)
        finally:
            tmp.unlink(missing_ok=True)

    for name, src in mapping.items():
        min_n = 20 if name.endswith((".json", ".vtt")) else 800
        if src.is_file() and src.stat().st_size > min_n:
            _atomic_copy(src, dest / name)
            keep.add(name)
            n += 1
    for old in dest.glob("*.mp4"):
        if old.name not in keep:
            old.unlink(missing_ok=True)
    for extra in ("remix_cues.json", "remix.vtt"):
        if extra not in keep:
            (dest / extra).unlink(missing_ok=True)
    report = media / "publish" / "report.json"
    report_name = "publish-report.json"
    if report.is_file() and report.stat().st_size > 20:
        _atomic_copy(report, dest / report_name)
        n += 1
    else:
        (dest / report_name).unlink(missing_ok=True)
    return n


def derived_public_urls(slug: str, site_public: Path) -> dict[str, str]:
    dest = Path(site_public) / "derived" / slug
    out: dict[str, str] = {}
    for name, key in (
        ("clean.mp4", "dehardsub"),
        ("deblurred.mp4", "deblur"),
        ("concat.mp4", "concat"),
        ("enhanced.mp4", "enhance"),
        ("compressed.mp4", "compress"),
        ("remix.mp4", "remix"),
        ("remix_cues.json", "remix_cues"),
        ("remix.vtt", "remix_vtt"),
        ("publish-report.json", "publish"),
    ):
        p = dest / name
        min_n = 20 if name.endswith((".json", ".vtt")) else 800
        if p.is_file() and p.stat().st_size > min_n:
            out[key] = f"/derived/{slug}/{name}"
    return out