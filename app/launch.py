"""筆記本的 ③ 和 ④ 共用：啟動、重用和看管背景程序。程序編號記在檔案裡，重跑任何一格都找得到上一輪的程序。"""
from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
RUN = Path("/content/.studio")
COMFY = Path(os.environ.get("COMFY_DIR", "/content/ComfyUI"))
COMMANDS = {
    "ComfyUI": ([sys.executable, "main.py", "--listen", "127.0.0.1", "--port", "8188", "--disable-auto-launch"], COMFY),
    "提示詞助手": ([sys.executable, "writer.py"], HERE),
    "聲畫台": ([sys.executable, "server.py"], HERE),
}
CORE = tuple(COMMANDS)
PROBES = {"ComfyUI": "8188/api/system_stats", "提示詞助手": "8191/", "聲畫台": "8190/api/idle"}
LOGS = {"ComfyUI": "/content/comfyui.log", "提示詞助手": "/content/writer.log", "聲畫台": "/content/studio.log"}
env = dict(os.environ, COMFY_DIR=str(COMFY), SKILL_DIR="/content/magi-skills")


def ask(path: str, data: dict | None = None):
    body = json.dumps(data).encode() if data is not None else None
    return json.load(urllib.request.urlopen(urllib.request.Request("http://127.0.0.1:" + path, data=body, headers={"Content-Type": "application/json"}), timeout=15))


def tail(name: str, size: int = 2500) -> str:
    return Path(LOGS[name]).read_text(errors="ignore")[-size:] if Path(LOGS[name]).exists() else ""


def _pid(name: str) -> int | None:
    try:
        pid = int((RUN / name).read_text())
        return pid if Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0] != "Z" else None
    except (OSError, ValueError):
        return None


def stop(name: str) -> None:
    if pid := _pid(name):
        os.killpg(pid, signal.SIGTERM)
        for _ in range(40):
            if not _pid(name):
                return
            time.sleep(0.5)
        os.killpg(pid, signal.SIGKILL)
        time.sleep(1)


def start(name: str, reuse: bool = False) -> None:
    """獨立的程序群組：停止筆記本的格子時，出片不會被打斷。reuse 表示已經在跑就沿用，模型才不會從記憶體裡消失。"""
    if reuse and _pid(name):
        return
    stop(name)
    RUN.mkdir(exist_ok=True)
    cmd, cwd = COMMANDS[name]
    child = subprocess.Popen(cmd, cwd=str(cwd), env=env, stdout=open(LOGS[name], "a"), stderr=subprocess.STDOUT, start_new_session=True)
    (RUN / name).write_text(str(child.pid))


def wait(name: str) -> None:
    for _ in range(150):
        try:
            ask(PROBES[name])
            return print(name, "已啟動")
        except (OSError, ValueError):
            if not _pid(name):
                print(tail(name))
                raise SystemExit(f"{name} 沒有啟動成功，紀錄在上面")
            time.sleep(2)
    print(tail(name))
    raise SystemExit(f"{name} 等太久沒有回應，紀錄在上面")


def revive() -> None:
    for name in CORE:
        if not _pid(name):
            print(f"{name} 停掉了，正在重開。最後的紀錄：\n{tail(name, 800)}")
            start(name)


def free_ram() -> float:
    import psutil

    return psutil.virtual_memory().available / 2**30


def preload(model: str) -> None:
    """把模型讀進 ComfyUI 的記憶體。中途停止這一格也沒關係，已經讀好的部分照樣會用到。"""
    env["MAGI2_MODEL"] = os.environ["MAGI2_MODEL"] = model
    import graph
    import machine

    here = machine.read()
    if not model.startswith("entropack"):
        return print("這個模型版本不支援預先讀取，直接執行 ④ 就好。")
    if not here["keep"]:
        return print(f"這台機器只有 {here['ram_gb']:.0f} GB 記憶體，要留給提示詞助手，所以不預先讀取。直接執行 ④ 就好。")
    start("ComfyUI", reuse=True)
    wait("ComfyUI")
    job = ask("8188/api/prompt", {"prompt": graph.preload(here["compute"], machine.budget(here, machine.FIRST_JOB))})["prompt_id"]
    try:
        while True:
            time.sleep(2)
            s, past = ask("8188/api/studio/preload"), ask(f"8188/api/history/{job}")
            print(f"\r已讀 {s['loaded'] / 1e9:5.1f} / {s['total'] / 1e9:5.1f} GB｜{s['seconds']:4.0f} 秒｜記憶體還剩 {free_ram():4.1f} GB   ", end="")
            if job in past:
                break
    except KeyboardInterrupt:
        ask("8188/api/interrupt", {})
        return print("\n停止了。已經讀好的部分會留給第一支片，接著執行 ④。")
    print()
    if past[job]["status"]["status_str"] != "success":
        print(tail("ComfyUI", 1500))
        return print("沒有讀完，原因在上面。不影響使用，直接執行 ④，第一支片會自己載入。")
    print("整個模型都在記憶體裡了，接著執行 ④。" if here["fits"] else "能放的都放進記憶體了，這台機器裝不下整個模型，其餘會在出片時從硬碟讀。接著執行 ④。")
