"""實測腳本：聲畫台啟動後，在同一台機器依序出片，把時間和記憶體記到 results.jsonl。中斷後重跑會跳過做完的。
結果依機器、模型和聲畫台版本分資料夾放，換了其中一項就重新量，不會和之前的混在一起。
用法：python bench.py 資料夾 [--polite] cold warm first firstlast …
第一個要先跑 cold，其他測試的圖片和聲音取自它。--polite 會等沒人使用滿五分鐘才出片，中途有人排隊就讓出。"""
import json
import re
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

import psutil

API = "http://127.0.0.1:8190/"
POLITE = "--polite" in sys.argv
PROMPTS = json.loads((Path(__file__).parent / "bench_prompts.json").read_text(encoding="utf-8"))
uploaded: dict[str, str] = {}


def call(path, data=None, raw=None):
    body = raw if raw is not None else json.dumps(data).encode() if data is not None else None
    request = urllib.request.Request(API + path, data=body, headers={"Content-Type": "application/json"} if data is not None else {})
    return json.load(urllib.request.urlopen(request, timeout=600))


MACHINE = {k: call("api/state")["machine"][k] for k in ("gpu", "ram_gb", "compute", "model", "version")}
WORK = Path(sys.argv[1]) / re.sub(r"[^\w.]+", "-", "_".join(str(v) for v in MACHINE.values()))
LOG = WORK / "results.jsonl"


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


def wait_for_quiet(seconds: int = 300) -> None:
    while call("api/idle")["idle"] < seconds:
        time.sleep(10)


def order(prompt: str, **more) -> dict:
    return {"prompt": PROMPTS[prompt], "shape": "wide", "quality": "draft", "seconds": 5, "fps": 12.5, "steps": 8, "seed": 42, "refs": [], **more}


def settings(job: dict) -> dict:
    """素材編號每次上傳都不一樣，換回檔名才能和之前的結果比。"""
    text = json.dumps(job, ensure_ascii=False)
    for name, aid in uploaded.items():
        text = text.replace(aid, name)
    return json.loads(text)


TESTS = {
    "cold": lambda: order("noodles"),
    "warm": lambda: order("noodles", seed=43),
    "standard": lambda: order("noodles", quality="standard"),
    "fine": lambda: order("noodles", quality="fine"),
    "fps25": lambda: order("noodles", fps=25),
    "steps16": lambda: order("noodles", steps=16),
    "still": lambda: order("noodles", still=True, variants=4),
    "firstlast4": lambda: order("pictures", first=asset("first.png"), last=asset("last.png"), variants=4),
    "unrelated4": lambda: order("palace", first=asset("palace.png"), last=asset("flower.png"), variants=4),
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
done = [(row["name"], row["settings"]) for row in map(json.loads, LOG.read_text(encoding="utf-8").splitlines()) if not row["error"]] if LOG.exists() else []
for name in [a for a in sys.argv[2:] if not a.startswith("--")]:
    wanted = settings(TESTS[name]())
    if (name, wanted) in done:
        continue
    if POLITE:
        wait_for_quiet()
    read0, began, peak, stages = psutil.disk_io_counters().read_bytes, time.time(), [0, 0], []
    mine = call("api/render", TESTS[name]())["id"]
    while True:
        time.sleep(1)
        state = call("api/state")
        job = state["job"]
        if POLITE and job and job["id"] == mine and any(j["id"] != mine for j in state["queue"]) and job.get("progress", 0) < 0.8:
            call(f"api/cancel/{mine}", {})  # 有人在排隊就先讓，等機器空下來再從頭跑
            print(name, "讓出", flush=True)
            wait_for_quiet()
            began, stages = time.time(), []
            mine = call("api/render", TESTS[name]())["id"]
            continue
        peak = [max(peak[0], state["load"].get("vram") or 0), max(peak[1], state["load"].get("ram") or 0)]
        if job and (not stages or stages[-1][1:] != [job.get("stage"), job.get("step")]):
            stages.append([round(time.time() - began, 1), job.get("stage"), job.get("step")])
        if not any(j and j["id"] == mine for j in (job, *state["queue"])):  # 別人也可能同時在排片，只看自己這一支
            break
    new = sorted((t for t in state["takes"] if t["id"].startswith(mine)), key=lambda t: t["id"])
    for i, take in enumerate(new):
        target = WORK / f"{name}{'' if i == 0 else f'_{i + 1}'}{Path(take['file']).suffix}"
        target.write_bytes(urllib.request.urlopen(API + "take/" + take["file"]).read())
    row = {"name": name, "seconds": round(time.time() - began, 1), "vram_gb": peak[0], "ram_gb": peak[1], "read_gb": round((psutil.disk_io_counters().read_bytes - read0) / 1e9, 1),
           "error": None if new else (state["errors"] or [{}])[0].get("text", "沒有產出"), "machine": MACHINE, "keep": state["machine"]["keep"], "settings": wanted, "stages": stages}
    with LOG.open("a", encoding="utf-8") as f:
        f.write(json.dumps(row, ensure_ascii=False) + "\n")
    print(json.dumps(row, ensure_ascii=False), flush=True)
