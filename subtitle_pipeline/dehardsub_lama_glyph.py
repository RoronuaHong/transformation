"""字幕/水印修复引擎：OCR 字形洞 + LaMa 生成式重建 + 颜色保真质量闸。

解决的问题（BV1W1t86wEg7《英雄：是时候舔点乱了！》逐帧核对后确认）：
- 旧 postfix 的 dialogue_text_residual 用整框 Navier-Stokes 补擦，动态画面
  286/296 帧梯度损失 >50%，人群/背景被抹成黑块 —— 已证明不可用。
- 直接从当前 clean（已擦坏）再修只会保留坏底，必须从 source 重新出片。
- 默认引擎 ocr_telea 在该视频 dialogue 框上 OCR 命中为 0，黄字根本没擦。

本引擎的策略：
1. 逐帧 OCR（不是固定帧号）找出字幕出现区间；短缺口按邻帧补齐。
2. OCR 行框内做笔画 mask（pad=4, close×2, dilate×3），只让 LaMa 重画笔画，
   框外背景 1:1 保留。
3. LaMa 输出只取 mask 内；用洞外环带中值的色度 + 受限亮度替换洞内像素，
   消除暗场紫蓝伪影与黑块，再做小半径羽化让补丁边界自然。
4. 质量闸：候选帧 OCR 仍检出文字 → 加大 mask 重试；仍失败则保留源帧
   （宁可留字，绝不毁画面）。记录每帧 OCR/颜色/时序指标。
5. 水印框用 tight 语义（regions.json 中 tight:true）做精确矩形 NS + 羽化，
   不再被 10% 画面高度规则撑成 85px 抹掉天空/建筑。

入口：
    .venv/Scripts/python.exe dehardsub_lama_glyph.py \
        --source <source.mp4> --regions <dehardsub_regions.json> --out <clean.mp4>
"""
from __future__ import annotations

import argparse
import json
import subprocess
from collections import deque
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parent
import sys

if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from glyph_detect import detect_text_boxes  # noqa: E402
from inpaint_lama import lama_inpaint  # noqa: E402
from media_ops import ensure_top_up_watermark_min_h  # noqa: E402

OCR_SCORE = 0.5
GAP_FILL = 5         # OCR 漏检 <=5 帧按区间补齐
MAX_RETRY_DIL = 5    # 质量闸失败后加大膨胀重试


def _ffmpeg() -> str:
    p = ROOT / ".venv/Lib/site-packages/static_ffmpeg/bin/win32/ffmpeg.exe"
    return str(p) if p.exists() else "ffmpeg"


def _ocr_boxes(frame: np.ndarray, box: dict[str, int] | None) -> list[dict[str, int]]:
    try:
        return detect_text_boxes(frame, score_thr=OCR_SCORE, limit_box=box) or []
    except Exception:
        return []


def _build_active(hits: list[int], total: int) -> list[int]:
    if not hits:
        return []
    active = set(hits)
    ordered = sorted(hits)
    for a, b in zip(ordered, ordered[1:]):
        if 0 < b - a <= GAP_FILL + 1:
            active.update(range(a + 1, b))
    return sorted(active)


def _stroke_mask(frame: np.ndarray, box: dict[str, int], *, dil: int) -> np.ndarray:
    gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY).astype(np.float32)
    H, W = gray.shape
    mask = np.zeros((H, W), np.uint8)
    for b in _ocr_boxes(frame, box):
        x0 = max(0, int(b["x"]) - 4)
        y0 = max(0, int(b["y"]) - 4)
        x1 = min(W, int(b["x"]) + int(b["w"]) + 4)
        y1 = min(H, int(b["y"]) + int(b["h"]) + 4)
        roi = gray[y0:y1, x0:x1]
        if roi.size == 0:
            continue
        med = float(np.median(roi))
        strokes = (np.abs(roi - med) > 35.0).astype(np.uint8) * 255
        strokes = cv2.morphologyEx(
            strokes, cv2.MORPH_CLOSE, np.ones((3, 3), np.uint8), iterations=2
        )
        if dil:
            strokes = cv2.dilate(strokes, np.ones((3, 3), np.uint8), iterations=dil)
        mask[y0:y1, x0:x1] = np.maximum(mask[y0:y1, x0:x1], strokes)
    return mask


def _restore_color(
    src: np.ndarray, cand: np.ndarray, mask: np.ndarray
) -> np.ndarray:
    """只把洞内色度换成洞外环带中值，保留 LaMa 生成的亮度结构。

    早期版本还把亮度钳制到环带中值 ±1.5σ，结果亮场景下整块字幕区被
    抬成粉白平色块（预览 f554/f491），属于二次破坏 —— 已删除。
    """
    ys = cv2.cvtColor(src, cv2.COLOR_BGR2YCrCb).astype(np.float32)
    yo = cv2.cvtColor(cand, cv2.COLOR_BGR2YCrCb).astype(np.float32)
    dilated = cv2.dilate(mask, np.ones((21, 21), np.uint8)) > 0
    ring = dilated & (mask == 0)
    hole = mask > 0
    if int(ring.sum()) < 50 or int(hole.sum()) == 0:
        return cand
    med = np.median(ys[ring], axis=0)
    # 只在 LaMa 色度明显偏离环境时纠偏；全量替换会把亮场景推成粉白块。
    for ch in (1, 2):
        d = np.abs(yo[hole, ch] - med[ch])
        w = np.clip((d - 12.0) / 25.0, 0.0, 1.0) * 0.8
        yo[hole, ch] = yo[hole, ch] * (1.0 - w) + med[ch] * w
    fixed = cv2.cvtColor(np.clip(yo, 0, 255).astype(np.uint8), cv2.COLOR_YCrCb2BGR)
    out = src.copy()
    out[hole] = fixed[hole]
    soft = cv2.GaussianBlur(mask, (5, 5), 0).astype(np.float32) / 255.0
    a = soft[..., None]
    return np.clip(
        src.astype(np.float32) * (1.0 - a) + out.astype(np.float32) * a,
        0, 255,
    ).astype(np.uint8)


def _yellow_px(frame: np.ndarray, box: dict[str, int]) -> int:
    """严格黄字像素计数（排除米色墙面的低饱和误报）。"""
    x, y = box["x"], box["y"]
    hsv = cv2.cvtColor(frame[y:y+box["h"], x:x+box["w"]], cv2.COLOR_BGR2HSV)
    return int(
        ((hsv[:, :, 0] >= 18) & (hsv[:, :, 0] <= 40)
         & (hsv[:, :, 1] > 120) & (hsv[:, :, 2] > 140)).sum()
    )


def _right_edge_yellow(frame: np.ndarray, box: dict[str, int]) -> int:
    """右缘低饱和黄绿残影计数：转场帧 f271–295 有 1300–2100，正常帧≈0。"""
    x, y, w, h = box["x"], box["y"], box["w"], box["h"]
    ex = x + int(w * 0.85)
    roi = frame[y + 12:y + h + 2, ex:x + w + 4]
    hsv = cv2.cvtColor(roi, cv2.COLOR_BGR2HSV)
    return int(
        ((hsv[:, :, 0] >= 10) & (hsv[:, :, 0] <= 55)
         & (hsv[:, :, 1] > 55) & (hsv[:, :, 2] > 90)).sum()
    )


def _patch_right_edge(frame: np.ndarray, box: dict[str, int]) -> np.ndarray:
    """转场帧右缘残影补擦：整框 NS 后右缘留低饱和单字样残影（f277 实证，
    严格黄字阈值抓不到但肉眼可见），对右缘窄带再补一次 NS。
    """
    x, y, w, h = box["x"], box["y"], box["w"], box["h"]
    ex = x + int(w * 0.85)
    mask = np.zeros(frame.shape[:2], np.uint8)
    mask[y + 12:y + h + 2, ex:x + w + 4] = 255
    return _linebox_ns(frame, mask, soft_sigma=4)


def _color_mask(frame: np.ndarray, box: dict[str, int]) -> np.ndarray:
    """颜色掩膜：OCR 漏检的转场淡黄字兜底（f272–290 实证）。

    只取框内黄色 + 其邻域暗描边（黄字黑边），对米色墙有一定误检，但仅作为
    OCR/stroke/line 三种掩码都为空时的最后候选，且只作用于字幕出现区间。
    """
    x, y = box["x"], box["y"]
    h, w = box["h"], box["w"]
    roi = frame[y:y+h, x:x+w]
    hsv = cv2.cvtColor(roi, cv2.COLOR_BGR2HSV)
    yellow = cv2.inRange(hsv, np.array([12, 60, 90]), np.array([50, 255, 255])) > 0
    near = cv2.dilate(yellow.astype(np.uint8), np.ones((9, 9), np.uint8)) > 0
    gray = cv2.cvtColor(roi, cv2.COLOR_BGR2GRAY)
    m = ((yellow | ((gray < 100) & near)).astype(np.uint8) * 255)
    m = cv2.dilate(m, np.ones((3, 3), np.uint8), iterations=2)
    full = np.zeros(frame.shape[:2], np.uint8)
    # 上边界多给 6px：f274 残点在 (275,170)，比字幕框 y=170 还高，
    # 旧版从 y 开始导致顶部描边漏 2 行，补擦后仍留 51 个严格黄字像素。
    top = max(0, y - 6)
    full[top:top + m.shape[0], x:x + w] = m
    return full


def _linebox_ns(base: np.ndarray, mask: np.ndarray, *, soft_sigma: int = 10) -> np.ndarray:
    """行框 NS：暗场景下比 LaMa 生成块更不突兀的兜底修复。

    柔化（sigma=10）把 NS 留下的硬边糊带摊成接近背景的暗过渡，f522 实测
    比原始 NS 块自然；黄字/水印仍完全消失。
    """
    ns = cv2.inpaint(base, mask, 5, cv2.INPAINT_NS)
    if soft_sigma <= 0:
        return ns
    blurred = cv2.GaussianBlur(ns, (0, 0), soft_sigma)
    out = base.copy()
    out[mask > 0] = blurred[mask > 0]
    return out


def _line_mask(frame: np.ndarray, box: dict[str, int]) -> np.ndarray:
    """OCR 行框整行掩码：笔画细化失败时的兜底（边缘帧实测有效）。"""
    H, W = frame.shape[:2]
    mask = np.zeros((H, W), np.uint8)
    for b in _ocr_boxes(frame, box):
        x0 = max(0, int(b["x"]) - 3)
        y0 = max(0, int(b["y"]) - 3)
        x1 = min(W, int(b["x"]) + int(b["w"]) + 3)
        y1 = min(H, int(b["y"]) + int(b["h"]) + 3)
        mask[y0:y1, x0:x1] = 255
    return mask


def _wm_box(box: dict, H: int, W: int) -> tuple[int, int, int, int]:
    b = ensure_top_up_watermark_min_h(box, W, H)
    x0 = max(0, int(b["x"]))
    y0 = max(0, int(b["y"]))
    x1 = min(W, x0 + int(b["w"]))
    y1 = min(H, y0 + int(b["h"]))
    return x0, y0, x1, y1


def _wipe_watermark(frame: np.ndarray, box: dict) -> np.ndarray:
    H, W = frame.shape[:2]
    x0, y0, x1, y1 = _wm_box(box, H, W)
    if x1 <= x0 or y1 <= y0:
        return frame
    mask = np.zeros((H, W), np.uint8)
    mask[y0:y1, x0:x1] = 255
    ns = cv2.inpaint(frame, mask, 5, cv2.INPAINT_NS)
    k = max(9, (min(y1 - y0, x1 - x0) // 3) | 1)
    soft = cv2.GaussianBlur(mask, (k, k), 0).astype(np.float32) / 255.0
    return np.clip(
        frame.astype(np.float32) * (1 - soft[..., None])
        + ns.astype(np.float32) * soft[..., None],
        0, 255,
    ).astype(np.uint8)


def run(
    source: str | Path,
    regions: str | Path,
    out: str | Path,
    *,
    stats_out: str | Path | None = None,
    preview_out: str | Path | None = None,
) -> dict:
    source, out = Path(source), Path(out)
    data = json.loads(Path(regions).read_text(encoding="utf-8"))
    boxes = data.get("boxes") or []
    dialogue = next((b for b in boxes if b.get("role") == "dialogue"), None)
    watermark = [b for b in boxes if b.get("role") == "up_watermark"]
    if not dialogue:
        raise ValueError("regions.json 缺少 dialogue 框")

    dbox = {k: int(dialogue[k]) for k in ("x", "y", "w", "h")}
    cap = cv2.VideoCapture(str(source))
    fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
    W, H = int(cap.get(3)), int(cap.get(4))
    total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
    frames: list[np.ndarray] = []
    while True:
        ok, f = cap.read()
        if not ok:
            break
        frames.append(f)
    cap.release()
    total = len(frames)
    print(f"[lama_glyph] frames={total} size={W}x{H} dialogue={dbox}", flush=True)

    # 1) 逐帧 OCR 定位字幕出现区间（不硬编码帧号）
    hits: list[int] = []
    for i, f in enumerate(frames):
        if _ocr_boxes(f, dbox):
            hits.append(i)
    active = set(_build_active(hits, total))
    print(f"[lama_glyph] OCR hits={len(hits)} active={len(active)} "
          f"range={(min(active), max(active)) if active else None}", flush=True)

    # 2) 逐帧修复
    tmp = Path(str(out) + ".raw.avi")
    vw = cv2.VideoWriter(str(tmp), cv2.VideoWriter_fourcc(*"MJPG"), fps, (W, H))
    accepted: list[int] = []
    retried: list[int] = []
    yellow_accepted: list[int] = []
    dark_route: list[int] = []
    color_route: list[int] = []
    kept_source: list[int] = []
    residual: list[int] = []
    prev_out: np.ndarray | None = None
    prev_s: np.ndarray | None = None
    prev_c: np.ndarray | None = None
    flick: list[dict] = []
    bx, by, bw, bh = dbox["x"], dbox["y"], dbox["w"], dbox["h"]
    for i, f in enumerate(frames):
        # BUGFIX: 字幕帧必须用「已擦水印」的 base 做后续修复。旧代码虽然先擦了
        # 水印到 cur，但在字幕命中帧又用原始 f 调 LaMa，整个 cur 被覆盖，
        # 导致 f208–556 的水印原样留在成品里（用户截图 f277/f522 实证）。
        base = f
        for b in watermark:
            base = _wipe_watermark(base, b)
        cur = base
        if i in active:
            cand = None
            # 淡出帧字幕会下移超出 dbox（f556 y=193..251 > 框底 234），
            # 用 OCR 框实际范围扩展工作框，避免漏擦。
            work = dict(dbox)
            obs = _ocr_boxes(base, dbox)
            if obs:
                ob_bottom = max(int(b["y"]) + int(b["h"]) for b in obs)
                if ob_bottom > work["y"] + work["h"]:
                    work["h"] = min(H - work["y"], ob_bottom - work["y"] + 6)
            ys = _yellow_px(base, work)
            # 暗场景 LaMa 易出蓝黑生成块，整行 NS 作为兜底；亮 scene 走 LaMa。
            ring = cv2.cvtColor(
                base[by:by+bh, bx:bx+bw], cv2.COLOR_BGR2GRAY
            )
            dark = float(np.median(ring)) < 55
            if dark:
                dark_route.append(i)
            # 精细笔画 mask（dil=2）+ LaMa 先上：实测比整行 NS 保留更多背景纹理
            # （f315/f405 对比：衣服/墙面轮廓回来，不再一整片糊带），且去字更全。
            masks = [(_stroke_mask(base, work, dil=d), "lama")
                     for d in (2, 3, MAX_RETRY_DIL)]
            if dark:
                masks.append((_line_mask(base, work), "ns"))
            else:
                masks.append((_line_mask(base, work), "lama"))
            # OCR 漏检的转场淡黄字（f272–290）：前面掩码全空，必须用颜色掩膜
            masks.append((_color_mask(base, work), "ns"))
            for mi, (mask, engine) in enumerate(masks):
                if int((mask > 0).sum()) == 0:
                    continue
                if engine == "ns":
                    c = _linebox_ns(base, mask)
                else:
                    c = _restore_color(base, lama_inpaint(base, mask), mask)
                yc = _yellow_px(c, work)
                # 质量闸必须看黄字像素下降；旧版仅凭「OCR 清零」放行，而
                # 转场帧 OCR 本来就漏检，导致带字原帧被当成成功帧（用户实证）。
                # 闸门必须收到 95%：旧的 60% 让转场帧降 69% 就放行，
                # 右侧单字残留（f272/274/275/276 实证），颜色掩膜没机会上场。
                yellow_gone = ys > 100 and (1 - yc / max(ys, 1)) >= 0.95
                if yellow_gone:
                    cand = c
                    if mi > 0:
                        retried.append(i)
                    break
            if cand is not None:
                # 右缘低饱和残影（f277 实证）：严格黄字闸抓不到，但宽阈值在
                # 转场帧有 1300–2100 像素、正常帧≈0。只对这些帧补右缘窄带。
                if _right_edge_yellow(cand, dbox) > 300:
                    cand = _patch_right_edge(cand, dbox)
                    color_route.append(i)
                cur = cand
                accepted.append(i)
            else:
                kept_source.append(i)
        if prev_out is not None and i in active and prev_s is not None and prev_c is not None:
            gs = cv2.cvtColor(f[by:by+bh, bx:bx+bw], cv2.COLOR_BGR2GRAY)
            gc = cv2.cvtColor(cur[by:by+bh, bx:bx+bw], cv2.COLOR_BGR2GRAY)
            flick.append({
                "frame": i,
                "src_delta": round(float(cv2.absdiff(gs, prev_s).mean()), 2),
                "out_delta": round(float(cv2.absdiff(gc, prev_c).mean()), 2),
            })
        prev_s = cv2.cvtColor(f[by:by+bh, bx:bx+bw], cv2.COLOR_BGR2GRAY)
        prev_c = cv2.cvtColor(cur[by:by+bh, bx:bx+bw], cv2.COLOR_BGR2GRAY)
        prev_out = cur
        if _ocr_boxes(cur, dbox):
            residual.append(i)
        vw.write(cur)
        if i % 50 == 0:
            print(f"  frame {i}/{total} accepted={len(accepted)} kept={len(kept_source)}", flush=True)
    vw.release()

    cmd = [
        _ffmpeg(), "-y", "-i", str(tmp), "-i", str(source),
        "-map", "0:v:0", "-map", "1:a:0?",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "18",
        "-pix_fmt", "yuv420p", "-c:a", "aac", str(out),
    ]
    subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    tmp.unlink(missing_ok=True)

    stats = {
        "engine": "lama_glyph_qa",
        "source": str(source),
        "out": str(out),
        "regions": str(regions),
        "frames": total,
        "dialogue_box": dbox,
        "watermark_boxes": watermark,
        "ocr_hits": hits,
        "active_frames": sorted(active),
        "accepted": accepted,
        "retried": retried,
        "yellow_accepted": yellow_accepted,
        "dark_route": dark_route,
        "color_route": color_route,
        "kept_source": kept_source,
        "ocr_residual_after": residual,
        "flicker_samples": flick,
        "thresholds": {"ocr_score": OCR_SCORE, "gap_fill": GAP_FILL},
    }
    if stats_out:
        Path(stats_out).write_text(json.dumps(stats, ensure_ascii=False, indent=1), encoding="utf-8")
    if preview_out:
        _write_preview(frames, out, preview_out, dbox, accepted)
    print(
        f"[lama_glyph] accepted={len(accepted)} retried={len(retried)} "
        f"kept_source={len(kept_source)} residual={len(residual)} → {out}",
        flush=True,
    )
    return stats


def _write_preview(frames, out, path, box, accepted):
    cap = cv2.VideoCapture(str(out))
    got: dict[int, np.ndarray] = {}
    picks = accepted[::max(1, len(accepted) // 8)][:8] if accepted else []
    i = 0
    while True:
        ok, f = cap.read()
        if not ok:
            break
        if i in picks:
            got[i] = f
        i += 1
    cap.release()
    x, y, w, h = box["x"], box["y"], box["w"], box["h"]
    z = 2
    rows = []
    for i in picks:
        if i not in got or i >= len(frames):
            continue
        rows.append((i, frames[i][y:y+h, x:x+w], got[i][y:y+h, x:x+w]))
    if not rows:
        return
    sheet = np.zeros((len(rows) * (h * z + 16), w * z * 2 + 8, 3), np.uint8)
    for k, (i, a, b) in enumerate(rows):
        y0 = k * (h * z + 16)
        sheet[y0+16:y0+16+h*z, :w*z] = cv2.resize(a, (w*z, h*z), interpolation=cv2.INTER_NEAREST)
        sheet[y0+16:y0+16+h*z, w*z+8:] = cv2.resize(b, (w*z, h*z), interpolation=cv2.INTER_NEAREST)
        cv2.putText(sheet, f"f{i} SRC", (2, y0+12), 0, .4, (0, 0, 255), 1)
        cv2.putText(sheet, f"f{i} FIX", (w*z+10, y0+12), 0, .4, (0, 0, 255), 1)
    cv2.imwrite(str(path), sheet, [cv2.IMWRITE_JPEG_QUALITY, 92])


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--source", required=True)
    ap.add_argument("--regions", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--stats", default=None)
    ap.add_argument("--preview", default=None)
    a = ap.parse_args()
    run(a.source, a.regions, a.out, stats_out=a.stats, preview_out=a.preview)


if __name__ == "__main__":
    main()
