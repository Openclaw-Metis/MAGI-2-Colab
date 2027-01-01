"""替 check_ui.py 做三件假作品：兩支影片（第二支接在第一支後面）和一格靜態畫面。用法：python fake_takes.py 資料夾"""
import json
import subprocess
import sys
import time
from pathlib import Path

home = Path(sys.argv[1]) / "作品"
home.mkdir(parents=True, exist_ok=True)


def ffmpeg(*args) -> None:
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", *map(str, args)], check=True)


PROMPT = "【畫面過程】\n0.0–5.0 秒\n阿伯端碗。\n\n【聲音】\n1.5–3.0 秒 對白｜阿伯：「趁熱吃。」"
for n, (w, h, fps, length, still) in enumerate([(640, 352, 12.5, 5, False), (896, 512, 24, 4, False), (640, 352, 12.5, 5, True)], 1):
    file = home / f"fake-{n}.{'png' if still else 'mp4'}"
    if still:
        ffmpeg("-f", "lavfi", "-i", f"mandelbrot=s={w}x{h}", "-frames:v", 1, file)
    else:
        ffmpeg("-f", "lavfi", "-i", f"testsrc2=s={w}x{h}:r={fps}:d={length}", "-f", "lavfi", "-i", f"sine=f={n * 300}:r=44100:d={length}", "-pix_fmt", "yuv420p", "-c:a", "aac", file)
        (home / f"fake-{n}.pt").touch()
    ffmpeg("-i", file, "-frames:v", 1, "-vf", "scale=360:-2", home / f"fake-{n}.jpg")
    take = {"id": f"fake-{n}", "prompt": PROMPT, "start": "text", "shape": "wide", "quality": "draft" if w == 640 else "standard", "still": still, "seconds": float(length), "fps": 25.0 if fps == 24 else fps, "steps": 8,
            "assets": {"first": "gone" if n == 2 else None, "last": None, "sound": None}, "names": {"gone": {"name": "舊首圖.png", "kind": "image"}, "gone2": {"name": "女孩.png", "kind": "image"}},
            "refs": [{"id": "gone2", "role": "人物外觀", "note": ""}] if n == 2 else [], "parent": None, "after": "fake-1" if n == 2 else None, "clip": not still, "file": file.name, "thumb": f"fake-{n}.jpg", "seed": n,
            "created": time.time() - 400 + n * 60, "spent": 1200, "width": w, "height": h, "duration": None if still else float(length)}
    (home / f"fake-{n}.json").write_text(json.dumps(take, ensure_ascii=False), encoding="utf-8")
