"""實測腳本：聲畫台啟動後，在同一台機器依序出片，把時間和記憶體記到 results.jsonl。中斷後重跑會跳過做完的。
用法：python bench.py 資料夾 cold warm first firstlast …（第一個要先跑 cold，其他測試的圖片和聲音取自它）"""
import json
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

import psutil

API = "http://127.0.0.1:8190/"
WORK = Path(sys.argv[1])
LOG = WORK / "results.jsonl"
PROMPTS = json.loads((Path(__file__).parent / "bench_prompts.json").read_text(encoding="utf-8"))
uploaded: dict[str, str] = {}


def call(path, data=None, raw=None):
    body = raw if raw is not None else json.dumps(data).encode() if data is not None else None
    request = urllib.request.Request(API + path, data=body, headers={"Content-Type": "application/json"} if data is not None else {})
    return json.load(urllib.request.urlopen(request, timeout=600))


def ffmpeg(*args):
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", *map(str, args)], check=True)


def make(name: str) -> Path:
    out, clip = WORK / name, WORK / "cold.mp4"
    if out.exists():
        return out
    if name in ("palace.png", "flower.png"):  # 兩張不相干的照片，scikit-learn 內附
        from PIL import Image
        from sklearn.datasets import load_sample_image

        img = Image.fromarray(load_sample_image({"palace.png": "china.jpg", "flower.png": "flower.jpg"}[name]))
        h = img.width * 352 // 640
        img.crop((0, (img.height - h) // 2, img.width, (img.height + h) // 2)).resize((640, 352)).save(out)
    elif name == "first.png":
        ffmpeg("-i", clip, "-vf", "select=eq(n\\,0)", "-frames:v", 1, out)
    elif name == "last.png":
        ffmpeg("-i", clip, "-vf", "select=eq(n\\,64)", "-frames:v", 1, out)
    elif name == "girl.png":
        ffmpeg("-i", clip, "-vf", "select=eq(n\\,64),crop=260:300:340:0", "-frames:v", 1, out)
    elif name == "sound.wav":
        ffmpeg("-i", clip, "-vn", out)
    return out


def asset(name: str) -> str:
    if name not in uploaded:
        kind = "audio" if name.endswith(".wav") else "image"
        uploaded[name] = call(f"api/asset?kind={kind}&name={name}", raw=make(name).read_bytes())["id"]
    return uploaded[name]


def order(prompt: str, **more) -> dict:
    return {"prompt": PROMPTS[prompt], "shape": "wide", "quality": "draft", "seconds": 5, "fps": 12.5, "steps": 8, "seed": 42, "refs": [], **more}


TESTS = {
    "cold": lambda: order("noodles"),
    "warm": lambda: order("noodles", seed=43),
    "standard": lambda: order("noodles", quality="standard"),
    "fine": lambda: order("noodles", quality="fine"),
    "fps25": lambda: order("noodles", fps=25),
    "steps16": lambda: order("noodles", steps=16),
    "still": lambda: order("noodles", still=True),
    "variants2": lambda: order("noodles", variants=2),
    # 下面五支用來分辨首尾圖的反差從哪裡來
    "nopicture": lambda: order("pictures"),
    "first": lambda: order("pictures", first=asset("first.png")),
    "first_seed43": lambda: order("pictures", first=asset("first.png"), seed=43),
    "first_steps16": lambda: order("pictures", first=asset("first.png"), steps=16),
    "firstlast": lambda: order("pictures", first=asset("first.png"), last=asset("last.png")),
    "unrelated": lambda: order("palace", first=asset("palace.png"), last=asset("flower.png")),
    "station": lambda: order("station", shape="tall", sound=asset("sound.wav"), refs=[{"id": asset("girl.png"), "role": "人物外觀", "note": ""}]),
    **{f"long{n}": (lambda n=n: order(f"long{n}", seconds=n)) for n in (10, 15, 20, 30)},
}

WORK.mkdir(parents=True, exist_ok=True)
done = {json.loads(line)["name"] for line in LOG.read_text().splitlines()} if LOG.exists() else set()
for name in sys.argv[2:]:
    if name in done:
        continue
    known = {t["id"] for t in call("api/state")["takes"]}
    read0, began, peak, stages = psutil.disk_io_counters().read_bytes, time.time(), [0, 0], []
    call("api/render", TESTS[name]())
    while True:
        time.sleep(1)
        state = call("api/state")
        job = state["job"]
        peak = [max(peak[0], state["load"].get("vram") or 0), max(peak[1], state["load"].get("ram") or 0)]
        if job and (not stages or stages[-1][1:] != [job.get("stage"), job.get("step")]):
            stages.append([round(time.time() - began, 1), job.get("stage"), job.get("step")])
        if not job and not state["queue"]:
            break
    new = [t for t in state["takes"] if t["id"] not in known]
    for i, take in enumerate(new):
        target = WORK / f"{name}{'' if i == 0 else f'_{i + 1}'}{Path(take['file']).suffix}"
        target.write_bytes(urllib.request.urlopen(API + "take/" + take["file"]).read())
    row = {"name": name, "seconds": round(time.time() - began, 1), "vram_gb": peak[0], "ram_gb": peak[1], "read_gb": round((psutil.disk_io_counters().read_bytes - read0) / 1e9, 1),
           "error": None if new else (state["errors"] or [{}])[0].get("text", "沒有產出"), "compute": state["machine"]["compute"], "keep": state["machine"]["keep"], "stages": stages}
    with LOG.open("a") as f:
        f.write(json.dumps(row, ensure_ascii=False) + "\n")
    print(json.dumps(row, ensure_ascii=False), flush=True)
