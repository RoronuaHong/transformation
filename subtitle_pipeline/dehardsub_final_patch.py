"""去字幕工作流收尾定点补丁：处理边界帧残留（f30/f274/f556）。

这些帧的共同特征：字幕处于淡入/淡出或压缩伪影极值，主流程的 OCR/严格黄字闸
判定不稳定。补丁只改这几帧，用颜色掩膜 + 局部 NS，不重跑全片。

用法：
  .venv/Scripts/python.exe dehardsub_final_patch.py --video <clean.mp4> \
      --source <source.mp4> [--frames 30,274,556]
"""
from __future__ import annotations

import argparse
import subprocess
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parent
import sys
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from dehardsub_lama_glyph import _linebox_ns, _yellow_px  # noqa: E402

DEFAULT_FRAMES = (30, 274, 556)


def patch_frame(frame: np.ndarray, fi: int) -> np.ndarray:
    if fi == 556:
        # 淡出帧：字幕下移 y193–251，取低饱和字幕黄绿，排除高饱和安全帽
        x, y, w, h = 206, 172, 244, 82
        roi = frame[y:y+h, x:x+w]
        hsv = cv2.cvtColor(roi, cv2.COLOR_BGR2HSV)
        H, S, V = hsv[:, :, 0], hsv[:, :, 1], hsv[:, :, 2]
        sub = (H >= 12) & (H <= 55) & (S >= 35) & (S <= 145) & (V >= 60) & (V <= 215)
        hat = (S > 145) & (V > 190)
        yellow = (sub & ~hat).astype(np.uint8)
        near = cv2.dilate(yellow, np.ones((9, 9), np.uint8)) > 0
        g = cv2.cvtColor(roi, cv2.COLOR_BGR2GRAY)
        m = ((yellow > 0) | ((g < 110) & near & ~hat)).astype(np.uint8) * 255
        m = cv2.dilate(m, np.ones((3, 3), np.uint8), iterations=1)
        mask = np.zeros(frame.shape[:2], np.uint8)
        mask[y:y+h, x:x+w] = m
        return _linebox_ns(frame, mask, soft_sigma=3)
    # 单点严格残留（f30/f274）：连通块局部小框
    hsv = cv2.cvtColor(frame, cv2.COLOR_BGR2HSV)
    ym = ((hsv[:, :, 0] >= 18) & (hsv[:, :, 0] <= 40)
          & (hsv[:, :, 1] > 120) & (hsv[:, :, 2] > 140)).astype(np.uint8)
    n, lab, st, cen = cv2.connectedComponentsWithStats(ym, 8)
    mask = np.zeros(frame.shape[:2], np.uint8)
    for k in range(1, n):
        x, y, w, h, a = map(int, st[k])
        if a >= 8 and 150 <= y <= 260 and 180 <= x <= 470:
            mask[max(0, y-8):y+h+8, max(0, x-8):x+w+8] = 255
    if int((mask > 0).sum()) == 0:
        return frame
    return _linebox_ns(frame, mask, soft_sigma=3)


def run(video: Path, source: Path, frames: list[int]) -> None:
    cap = cv2.VideoCapture(str(video))
    fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
    out_frames: list[np.ndarray] = []
    while True:
        ok, f = cap.read()
        if not ok:
            break
        out_frames.append(f)
    cap.release()
    print(f"[patch] frames={len(out_frames)} fps={fps} targets={frames}")
    for fi in frames:
        if 0 <= fi < len(out_frames):
            before = _yellow_px(out_frames[fi], {"x": 208, "y": 170, "w": 230, "h": 64})
            out_frames[fi] = patch_frame(out_frames[fi], fi)
            after = _yellow_px(out_frames[fi], {"x": 208, "y": 170, "w": 230, "h": 64})
            print(f"  f{fi}: {before}->{after}")

    tmp = video.with_suffix(".patch.avi")
    vw = cv2.VideoWriter(str(tmp), cv2.VideoWriter_fourcc(*"MJPG"), fps,
                         (out_frames[0].shape[1], out_frames[0].shape[0]))
    for f in out_frames:
        vw.write(f)
    vw.release()
    ff = ROOT / ".venv/Lib/site-packages/static_ffmpeg/bin/win32/ffmpeg.exe"
    exe = str(ff) if ff.is_file() else "ffmpeg"
    subprocess.run([exe, "-y", "-i", str(tmp), "-i", str(source),
                    "-map", "0:v:0", "-map", "1:a:0?",
                    "-c:v", "libx264", "-crf", "18", "-pix_fmt", "yuv420p",
                    "-c:a", "aac", str(video)],
                   check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    tmp.unlink(missing_ok=True)
    print(f"[patch] done -> {video}")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--video", required=True)
    ap.add_argument("--source", required=True)
    ap.add_argument("--frames", default=",".join(map(str, DEFAULT_FRAMES)))
    a = ap.parse_args()
    frames = [int(x) for x in a.frames.split(",") if x.strip()]
    run(Path(a.video), Path(a.source), frames)


if __name__ == "__main__":
    main()
