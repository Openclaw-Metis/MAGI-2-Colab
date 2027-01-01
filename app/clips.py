"""對成片做的剪輯：取最後一格、剪出說話的部分、把幾支接成一支。"""
from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

SPEECH = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*[–—\-~～至到]\s*(\d+(?:\.\d+)?)\s*(?:秒|s)?\s*對白\s*[｜|：:]", re.M)


def _ffmpeg(*args) -> None:
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", *map(str, args)], check=True, capture_output=True)


def last_frame(video: Path, out: Path) -> None:
    _ffmpeg("-sseof", "-1", "-i", video, "-update", "1", out)


def speaking_part(prompt: str, length: float) -> tuple[float, float] | None:
    """提示詞裡有對白的那一段，前後各多留一點。參考聲音至少要 2 秒，不夠就往兩邊補。沒有對白回傳 None。"""
    times = [(float(a), float(b)) for a, b in SPEECH.findall(prompt)]
    if not times or length < 2:
        return None
    a, b = max(0.0, min(t[0] for t in times) - 0.2), min(length, max(t[1] for t in times) + 0.2)
    if b - a < 2.1:
        a = max(0.0, min(a, length - 2.1))
        b = min(length, a + 2.1)
    return round(a, 2), round(b, 2)


def cut_sound(video: Path, out: Path, start: float, end: float) -> None:
    _ffmpeg("-ss", start, "-t", round(end - start, 2), "-i", video, "-vn", "-ac", "2", "-ar", "44100", out)


def _shape(video: Path) -> tuple[int, int, float]:
    d = json.loads(subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height,r_frame_rate", "-of", "json", str(video)], capture_output=True, text=True, check=True).stdout)["streams"][0]
    top, bottom = map(int, d["r_frame_rate"].split("/"))
    return d["width"], d["height"], top / bottom


def merge(videos: list[Path], joined: list[bool], out: Path) -> None:
    """依序接起來，尺寸跟第一支，格數取最高的。joined[i] 表示第 i+2 支是接著前一支拍的：它的第一格和前一支的最後一格相同，拿掉才不會頓一下。"""
    shapes = [_shape(v) for v in videos]
    (w, h, _), fps = shapes[0], max(s[2] for s in shapes)
    parts, names = [], ""
    for i, (_, _, own) in enumerate(shapes):
        skip = 1 / own if i and joined[i - 1] else 0
        parts.append(f"[{i}:v]trim=start={max(0, skip - 0.001):.4f},setpts=PTS-STARTPTS,scale={w}:{h}:force_original_aspect_ratio=decrease,pad={w}:{h}:(ow-iw)/2:(oh-ih)/2,setsar=1,fps={fps:g},format=yuv420p[v{i}]")
        fade = ("afade=t=in:d=0.02," if i else "") + "aresample=44100,aformat=channel_layouts=stereo"  # 極短的淡入，接點才不會有喀的一聲
        parts.append(f"[{i}:a]atrim=start={skip:.4f},asetpts=PTS-STARTPTS,{fade}[a{i}]")
        names += f"[v{i}][a{i}]"
    graph = ";".join([*parts, f"{names}concat=n={len(videos)}:v=1:a=1[v][a]"])
    _ffmpeg(*[x for v in videos for x in ("-i", v)], "-filter_complex", graph, "-map", "[v]", "-map", "[a]", "-c:v", "libx264", "-crf", "16", "-preset", "medium", "-c:a", "aac", "-b:a", "256k", "-movflags", "+faststart", out)
