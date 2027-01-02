"""測試不需要顯示卡、模型或 ComfyUI：機器用假的規格，ComfyUI 用一個假的伺服器代替。要裝 ffmpeg。"""
import asyncio
import json
import subprocess
import sys
from pathlib import Path

import pytest
from aiohttp import ClientSession, web
from aiohttp.test_utils import TestServer

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "app"))

import machine  # noqa: E402
import server  # noqa: E402

BIG = {"gpu": "NVIDIA A100-SXM4-80GB", "vram_gb": 80.0, "ram_gb": 167.1, "compute": "BF16 (Exact)", "fits": True, "limits": machine.LIMITS["large"], "keep": True, "shares_card": True, "tested": True}
STANDARD = {**BIG, "gpu": "NVIDIA A100-SXM4-40GB", "vram_gb": 40.0, "ram_gb": 83.5, "fits": False, "limits": machine.LIMITS["small"], "shares_card": False}
ORDER = {"prompt": "【畫面過程】\n0.0–2.0 秒\n阿伯端碗。", "seconds": 2, "seed": 7}


@pytest.fixture
def home(tmp_path, monkeypatch):
    for name, folder in {"ASSETS": "data/素材", "TAKES": "data/作品", "QUEUE": "data/排程.json", "CACHE": "cache", "COMFY_DIR": "comfy", "INPUT": "comfy/input"}.items():
        monkeypatch.setattr(server, name, tmp_path / folder)
    (tmp_path / "comfy/output/studio").mkdir(parents=True)
    return tmp_path


@pytest.fixture
def studio(home):
    return open_studio()


def open_studio(m: dict = BIG) -> server.Studio:
    """重開一次聲畫台：從磁碟讀回素材、作品和排程。"""
    s = server.Studio()
    s.machine = dict(m)
    s.restore_queue()
    return s


@pytest.fixture(scope="session")
def film(tmp_path_factory) -> Path:
    """一支 8 秒、有聲音的小影片。"""
    out = tmp_path_factory.mktemp("film") / "film.mp4"
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc2=s=160x96:r=12:d=8", "-f", "lavfi", "-i", "sine=f=300:r=44100:d=8",
                    "-pix_fmt", "yuv420p", "-c:a", "aac", str(out)], check=True)
    return out


class Comfy:
    """假的 ComfyUI。收到的工作會停在排隊，由測試決定什麼時候算完、出錯，或整個忘掉。"""

    def __init__(self, home: Path, film: Path):
        self.home, self.film = home, film
        self.sent, self.waiting, self.history, self.sockets = [], [], {}, {}

    def app(self) -> web.Application:
        app = web.Application()
        app.add_routes([web.get("/api/ws", self.ws), web.post("/api/prompt", self.prompt), web.get("/api/queue", self.queue), web.get("/api/history/{pid}", self.past), web.post("/api/jobs/{pid}/cancel", self.cancel)])
        return app

    async def ws(self, request):
        ws = web.WebSocketResponse()
        await ws.prepare(request)
        self.sockets[request.query["clientId"]] = ws
        async for _ in ws:
            pass
        return ws

    async def prompt(self, request):
        d = await request.json()
        pid = f"p{len(self.sent)}"
        self.sent.append({"pid": pid, "client": d["client_id"], "graph": d["prompt"]})
        self.waiting.append(pid)
        return web.json_response({"prompt_id": pid})

    async def queue(self, request):
        return web.json_response({"queue_running": [[0, p] for p in self.waiting], "queue_pending": []})

    async def past(self, request):
        pid = request.match_info["pid"]
        return web.json_response({pid: self.history[pid]} if pid in self.history else {})

    async def cancel(self, request):
        return web.json_response({})

    async def tell(self, job: dict, kind: str) -> None:
        await self.sockets[job["client"]].send_str(json.dumps({"type": kind, "data": {"prompt_id": job["pid"]}}))

    def finish(self, job: dict, error: str | None = None) -> None:
        self.waiting.remove(job["pid"])
        outputs = {}
        for name, node in reversed(job["graph"].items()):  # 順序故意和版次相反
            if name.startswith("save_") and not error:
                stem = node["inputs"]["filename_prefix"].split("/")[1]
                (self.home / "comfy/output/studio" / f"{stem}.mp4").write_bytes(self.film.read_bytes() + stem.encode())  # 結尾多幾個字，認得出是哪一版
                outputs[name] = {"images": [{"filename": f"{stem}.mp4", "subfolder": "studio", "type": "output"}]}
        self.history[job["pid"]] = {"outputs": outputs, "status": {"messages": [["execution_error", {"exception_message": error}]] if error else []}}


@pytest.fixture
def with_comfy(home, film, monkeypatch):
    """with_comfy(測試)：把假的 ComfyUI 開起來再跑，測試拿得到它和一個連線。"""

    def go(test):
        async def main():
            comfy = Comfy(home, film)
            async with TestServer(comfy.app()) as host, ClientSession() as http:
                monkeypatch.setattr(server, "COMFY", str(host.make_url("/api")))
                await asyncio.wait_for(test(comfy, http), 30)

        asyncio.run(main())

    return go


async def until(check) -> None:
    while not check():
        await asyncio.sleep(0.02)
