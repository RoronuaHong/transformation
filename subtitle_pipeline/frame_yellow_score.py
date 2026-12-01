"""逐帧黄字清除评分：列出源片每一帧有黄字的帧，按清除率+画面保真打分。

用法：
  .venv/Scripts/python.exe frame_yellow_score.py \
      --source <source.mp4> --clean <clean.mp4> --out <yellow_scores.csv>

评分（0–100，越高越好）：
  total  = 严格黄字下降率 * 70 + 画面保真度 * 30
  宽松黄字仅作参考列：转场段米色墙会被它误检为黄字，不参与总分。
"""
from __future__ import annotations

import argparse
import csv
from pathlib import Path

import cv2
import numpy as np

TX = (208, 170, 230, 64)   # 字幕框
WM = (12, 13, 170, 36)     # 水印框
STRICT = ((18, 40), 120, 140)
WIDE = ((12, 50), 60, 90)


def yellow(im: np.ndarray, roi: tuple[int, int, int, int], spec) -> int:
    x, y, w, h = roi
    crop = im[y:y+h, x:x+w]
    hsv = cv2.cvtColor(crop, cv2.COLOR_BGR2HSV)
    (hlo, hhi), smin, vmin = spec
    m = ((hsv[:, :, 0] >= hlo) & (hsv[:, :, 0] <= hhi)
         & (hsv[:, :, 1] > smin) & (hsv[:, :, 2] > vmin))
    return int(m.sum())


def outside_mae(src: np.ndarray, fix: np.ndarray) -> float:
    """字幕框/水印框之外的像素差异（应接近 0）。"""
    mask = np.ones(src.shape[:2], np.uint8)
    x, y, w, h = TX
    mask[y:y+h, x:x+w] = 0
    wx, wy, ww, wh = WM
    mask[wy:wy+wh, wx:wx+ww] = 0
    d = cv2.absdiff(src, fix).astype(np.float32)
    return float(d[mask > 0].mean())


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--source", required=True)
    ap.add_argument("--clean", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--min-yellow", type=int, default=120,
                    help="源帧严格黄字像素超过该值才算『有黄字』")
    a = ap.parse_args()

    cs, cf = cv2.VideoCapture(a.source), cv2.VideoCapture(a.clean)
    rows = []
    fi = 0
    while True:
        ok1, s = cs.read()
        ok2, f = cf.read()
        if not (ok1 and ok2):
            break
        ys = yellow(s, TX, STRICT)
        if ys >= a.min_yellow:
            yf = yellow(f, TX, STRICT)
            ysw = yellow(s, TX, WIDE)
            yfw = yellow(f, TX, WIDE)
            r_strict = 1.0 - yf / max(ys, 1)
            r_wide = 1.0 - yfw / max(ysw, 1)
            keep = max(0.0, 1.0 - outside_mae(s, f) / 5.0)
            total = max(0.0, r_strict) * 70 + keep * 30
            rows.append({
                "frame": fi,
                "yellow_source": ys,
                "yellow_clean": yf,
                "yellow_source_wide": ysw,
                "yellow_clean_wide": yfw,
                "remove_strict": round(r_strict, 3),
                "remove_wide": round(r_wide, 3),
                "outside_mae": round(outside_mae(s, f), 3),
                "score": round(total, 1),
            })
        fi += 1
    cs.release()
    cf.release()

    out = Path(a.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", newline="", encoding="utf-8") as fp:
        w = csv.DictWriter(fp, fieldnames=list(rows[0].keys()) if rows else ["frame"])
        w.writeheader()
        w.writerows(rows)

    if rows:
        scores = [r["score"] for r in rows]
        print(f"有黄字帧数={len(rows)} 分数中位={np.median(scores):.1f} "
              f"最低={min(scores):.1f} 满分={sum(1 for s in scores if s >= 99):d}")
        print("最低分 15 帧：")
        for r in sorted(rows, key=lambda r: r["score"])[:15]:
            print(f"  f{r['frame']:4d} score={r['score']:5.1f} "
                  f"yellow {r['yellow_source']:5d}->{r['yellow_clean']:5d} "
                  f"wide {r['yellow_source_wide']:5d}->{r['yellow_clean_wide']:5d}")
    print("CSV ->", out)


if __name__ == "__main__":
    main()
