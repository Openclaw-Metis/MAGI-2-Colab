"""聲畫台伺服器：網頁、素材、排程、作品與提示詞助手。ComfyUI 和推論程序都只聽 127.0.0.1。"""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import os
import random
import re
import secrets
import shutil
import subprocess
import time
import uuid
import zipfile
from pathlib import Path

import aiohttp
from aiohttp import web

import assistant
import clips
import graph
import machine

HERE = Path(__file__).resolve().parent
COMFY_DIR = Path(os.environ.get("COMFY_DIR", "/content/ComfyUI"))
DATA = Path(os.environ.get("STUDIO_DATA", "/content/MAGI-2聲畫台"))
SKILL = Path(os.environ.get("SKILL_DIR", "/content/magi-skills"))
PORT = int(os.environ.get("STUDIO_PORT", "8190"))
PUBLIC_PORT = int(os.environ.get("STUDIO_PUBLIC_PORT", "8193"))
PASSWORD = os.environ.get("STUDIO_PASSWORD", "")
MODEL = os.environ.get("MAGI2_MODEL") or graph.DEFAULT_MODEL
COMFY, WRITER = "http://127.0.0.1:8188/api", "http://127.0.0.1:8191"
ASSETS, TAKES = DATA / "素材", DATA / "作品"
QUEUE = DATA / "排程.json"  # 還沒出完的工作，聲畫台重開後接著做
CACHE = Path("/tmp/studio")
INPUT = COMFY_DIR / "input"
MAX_UPLOAD = 300 * 2**20
AUTO_OFF = 60 * int(os.environ.get("STUDIO_AUTO_OFF", "0"))  # 閒置幾秒後筆記本會關機，0 是不關
UNDO_SECONDS = 8  # 刪除後幾秒內可以復原，過了檔案才真的刪掉
ENGINE_DOWN = "影片引擎在出片途中停掉了，通常是記憶體不夠。它會自動重開，並把模型讀回記憶體。等它好了，可以把長度、尺寸或版數調小一點再出一次。"


class EngineDown(RuntimeError):
    """ComfyUI 整個停掉，不是這支片的設定有錯。"""


def run(*cmd: str) -> str:
    return subprocess.run(cmd, capture_output=True, text=True).stdout


def probe(path: Path) -> dict:
    info = json.loads(run("ffprobe", "-v", "error", "-show_entries", "format=duration:stream=codec_type,width,height", "-of", "json", str(path)) or "{}")
    streams = info.get("streams", [])
    video = next((s for s in streams if s.get("codec_type") == "video"), {})
    return {"duration": round(float(info.get("format", {}).get("duration") or 0), 2), "width": video.get("width"), "height": video.get("height"),
            "has_audio": any(s.get("codec_type") == "audio" for s in streams), "has_video": bool(video)}


def save_json(path: Path, data: dict | list) -> None:
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(path)


def load_all(folder: Path) -> dict:
    out = {}
    for f in folder.glob("*.json"):
        try:
            out[f.stem] = json.loads(f.read_text(encoding="utf-8"))
        except ValueError:
            print("[studio] 略過讀不懂的紀錄", f.name, flush=True)
    return out


class Studio:
    def __init__(self) -> None:
        for d in (ASSETS, TAKES, CACHE, INPUT):
            d.mkdir(parents=True, exist_ok=True)
        self.assets, self.takes = load_all(ASSETS), load_all(TAKES)
        for aid in [k for k, a in self.assets.items() if a.get("hidden")]:  # 舊版按了移除只是藏起來，檔案還在
            for name in (self.assets.pop(aid)["file"], f"{aid}.json"):
                (ASSETS / name).unlink(missing_ok=True)
        self.trash: dict[str, tuple[dict, dict, asyncio.Task]] = {}  # 剛刪、還能復原的：編號 → (原本在哪一份清單, 內容, 真的刪檔案的倒數)
        self.engine: dict = {"up": True}
        self.queue: list[dict] = []
        self.job: dict | None = None
        self.film: bytes | None = None
        self.film_id = 0
        self.errors: list[dict] = []
        self.write: dict = {"id": 0, "state": "idle", "text": ""}
        self.write_task: asyncio.Task | None = None
        self.wake = asyncio.Event()
        self.last_seen = time.time()
        self.machine = {"gpu": "", "vram_gb": 0.0, "compute": "BF16 (Exact)", "keep": False, "shares_card": False}
        self.events = None
        self.load = {}
        self.http: aiohttp.ClientSession | None = None

    # ---------- 機器 ----------
    async def watch_machine(self) -> None:
        import psutil

        while True:
            line = await asyncio.to_thread(run, "nvidia-smi", "--query-gpu=memory.used,utilization.gpu", "--format=csv,noheader,nounits")
            try:
                used, util = line.strip().split(",")
                disk = shutil.disk_usage("/content" if Path("/content").exists() else "/")
                self.load = {"vram": round(float(used) / 1024, 1), "util": int(util), "ram": round(psutil.virtual_memory().used / 2**30, 1), "disk_free": round(disk.free / 1e9)}
            except ValueError:
                pass
            await asyncio.sleep(3)

    async def watch_engine(self) -> None:
        """影片引擎還在不在，以及模型讀回記憶體的進度。"""
        while True:
            try:
                async with self.http.get(f"{COMFY}/studio/preload", timeout=aiohttp.ClientTimeout(total=30)) as r:
                    self.engine = {"up": True, **(await r.json())}
            except aiohttp.ClientConnectorError:
                self.engine = {"up": False}
            except (aiohttp.ClientError, asyncio.TimeoutError, ValueError):
                pass  # 忙著算的時候可能來不及回應，不算停掉
            await asyncio.sleep(3)

    @property
    def shares_card(self) -> bool:
        return self.machine["shares_card"]

    # ---------- 素材 ----------
    async def add_asset(self, request: web.Request) -> web.Response:
        kind, name = request.query.get("kind"), Path(request.query.get("name", "素材")).name[:80]
        if kind not in ("image", "video", "audio"):
            raise web.HTTPBadRequest(text="不支援這種素材")
        self.last_seen = time.time()
        aid = uuid.uuid4().hex[:10]
        raw, size = CACHE / f"{aid}.upload", 0
        with raw.open("wb") as f:
            async for chunk in request.content.iter_chunked(1 << 20):
                size += len(chunk)
                if size > MAX_UPLOAD:
                    raw.unlink(missing_ok=True)
                    raise web.HTTPRequestEntityTooLarge(max_size=MAX_UPLOAD, actual_size=size, text="檔案超過 300 MB")
                f.write(chunk)
        try:
            meta = await asyncio.to_thread(self.normalize, aid, kind, raw)
        except Exception as exc:
            print("[studio] 素材讀取失敗", repr(exc), flush=True)
            raise web.HTTPBadRequest(text="讀不懂這個檔案，請換成常見的圖片、影片或聲音格式")
        finally:
            raw.unlink(missing_ok=True)
        meta.update(id=aid, kind=kind, name=name, created=time.time())
        self.assets[aid] = meta
        save_json(ASSETS / f"{aid}.json", meta)
        return web.json_response(meta)

    def normalize(self, aid: str, kind: str, raw: Path) -> dict:
        """一律轉成節點讀得懂的格式；影片和聲音最多留 30 秒，這是模型的參考上限。"""
        if kind == "image":
            from PIL import Image, ImageOps

            img = ImageOps.exif_transpose(Image.open(raw)).convert("RGB")
            img.thumbnail((2048, 2048))
            img.save(ASSETS / f"{aid}.png")
            return {"file": f"{aid}.png", "width": img.width, "height": img.height}
        info = probe(raw)
        if kind == "video":
            if not info["has_video"]:
                raise ValueError("no video stream")
            out = ASSETS / f"{aid}.mp4"
            cmd = ["-t", "30", "-vf", "scale='min(1280,iw)':-2", "-c:v", "libx264", "-crf", "18", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k"]
        else:
            if not info["has_audio"]:
                raise ValueError("no audio stream")
            out = ASSETS / f"{aid}.wav"
            cmd = ["-t", "30", "-vn", "-ar", "44100", "-ac", "2"]
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(raw), *cmd, str(out)], check=True)
        meta = {"file": out.name, **probe(out)}
        if info["duration"] > 30.5:
            meta["cut_from"] = info["duration"]
        if kind == "audio":
            meta["peaks"] = self.peaks(out)
        return meta

    @staticmethod
    def peaks(path: Path, count: int = 240) -> list[float]:
        import numpy as np

        pcm = subprocess.run(["ffmpeg", "-loglevel", "error", "-i", str(path), "-ac", "1", "-ar", "8000", "-f", "s16le", "-"], capture_output=True).stdout
        wave = np.abs(np.frombuffer(pcm, dtype=np.int16).astype(np.float32)) / 32768
        if not wave.size:
            return []
        return [round(float(part.max()) if part.size else 0.0, 3) for part in np.array_split(wave, count)]

    def asset_path(self, aid: str) -> Path:
        if aid not in self.assets:
            raise web.HTTPBadRequest(text="有素材已經刪掉了，請重新上傳或換一個")
        return ASSETS / self.assets[aid]["file"]

    def to_comfy(self, aid: str) -> str:
        src = self.asset_path(aid)
        dst = INPUT / f"studio_{src.name}"
        if not dst.exists():
            shutil.copy(src, dst)
        return dst.name

    # ---------- 出片 ----------
    def read_job(self, d: dict) -> dict:
        """把網頁送來的設定整理成一份工作。試算和出片走同一條路，才不會一個說可以、一個說不行。"""
        job = {"prompt": str(d.get("prompt", "")), "start": d.get("start", "text"), "parent": d.get("parent"), "after": d.get("after"),
               "shape": d.get("shape", "wide"), "quality": d.get("quality", "draft"), "still": bool(d.get("still")),
               "seconds": min(30.0, max(1.0, float(d.get("seconds", 5)))), "fps": 25.0 if float(d.get("fps", 12.5)) == 25 else 12.5,
               "steps": 16 if int(d.get("steps", 8)) == 16 else 8, "variants": min(4, max(1, int(d.get("variants", 1))))}
        graph.frame_size(job["shape"], job["quality"])
        job["assets"] = {k: d.get(k) for k in ("first", "last", "sound")}
        job["refs"] = refs = [{"id": r.get("id"), "role": r.get("role"), "note": r.get("note"), "tag": r.get("tag"), "sound": bool(r.get("sound")), "use": float(r["use"]) if r.get("use") else None} for r in d.get("refs", [])]
        graph.fill_tags(refs, [self.assets.get(r["id"], {}).get("kind") for r in refs])
        return job

    def refusal(self, job: dict) -> dict | None:
        gone = [r.get("tag") or "參考素材" for r in job["refs"] if r["id"] not in self.assets] + [n for k, n in (("first", "首圖"), ("last", "尾圖"), ("sound", "自備聲音")) if job["assets"].get(k) and job["assets"][k] not in self.assets]
        if gone:
            return {"why": f"{'、'.join(gone)} 的素材已經刪掉了，拿掉它或換一個。", "options": []}
        return machine.refusal(self.machine, self.sized(job))

    def sized(self, job: dict) -> dict:
        """補上參考素材的種類、尺寸和長度，試算佔多少記憶體時要用。"""
        return {**job, "refs": [{**{k: self.assets[r["id"]].get(k) for k in ("kind", "width", "height", "duration")}, **r} for r in job["refs"] if r["id"] in self.assets]}

    async def add_job(self, request: web.Request) -> web.Response:
        d = await request.json()
        job = self.read_job(d)
        if not job["prompt"].strip():
            raise web.HTTPBadRequest(text="提示詞是空的")
        if no := self.refusal(job):
            raise web.HTTPBadRequest(text="".join([no["why"], *(["可以" + "，或".join(o["label"] for o in no["options"]) + "。"] if no["options"] else [])]))
        used = [*filter(None, job["assets"].values()), *(r["id"] for r in job["refs"])]
        job.update(id=uuid.uuid4().hex[:10], created=time.time(), seed=int(d["seed"]) % 2**32 if d.get("seed") not in (None, "") else random.randrange(2**32),
                   names={i: {k: self.assets[i].get(k) for k in ("name", "kind")} for i in used})  # 素材日後刪掉了，還說得出缺的是哪一個
        return self.line_up(job)

    def no_enlarge(self, take: dict) -> str | None:
        """這支片為什麼不能放大。網頁的按鈕和送出時用同一套判斷。"""
        if take["still"] or take.get("enlarged"):
            return "只有影片能放大" if take["still"] else "這支已經放大過"
        if take["fps"] != 12.5:
            return "每秒 12.5 格的片才能放大"
        if not take.get("clip"):
            return "這支是舊版出的，沒有留下放大用的資料"
        if self.load.get("disk_free", 99) < 10 and not graph.refiner_ready(COMFY_DIR):
            return "硬碟剩不到 10 GB，下載不了放大模型"
        return machine.no_room_to_enlarge(self.machine, take)

    async def enlarge_take(self, request: web.Request) -> web.Response:
        take = self.takes.get(request.match_info["id"])
        if why := "這支片已經刪掉了" if not take else self.no_enlarge(take):
            raise web.HTTPBadRequest(text=why)
        job = {k: take[k] for k in ("prompt", "start", "shape", "quality", "still", "seconds", "fps", "steps", "assets", "refs", "seed")}
        job.update({k: take[k] for k in ("after", "names") if take.get(k)})
        job.update(id=uuid.uuid4().hex[:10], created=time.time(), parent=take["id"], variants=1, enlarge=take["id"])
        return self.line_up(job)

    def line_up(self, job: dict) -> web.Response:
        self.last_seen = time.time()
        self.queue.append(job)
        self.save_queue()
        self.wake.set()
        return web.json_response(job)

    def save_queue(self) -> None:
        try:
            save_json(QUEUE, [j for j in (self.job, *self.queue) if j and not j.get("cancelled")])
        except OSError as exc:  # 雲端硬碟偶爾寫不進去，不能因此停掉出片
            print("[studio] 排程沒有存下來", exc, flush=True)

    def restore_queue(self) -> None:
        """聲畫台重開後接著做。正在算的那支如果還在 ComfyUI 裡會接回去，不在了就從頭算。"""
        try:
            saved = json.loads(QUEUE.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        for job in saved:
            job["restarts"] = job.get("restarts", 0) + bool(job.pop("began", None))  # 每次都停在同一支，多半就是它造成的
            if job["restarts"] > 2:
                why = "出這支片時聲畫台連續停掉三次，先不再重試。把長度、尺寸或版數調小一點再出一次。"
            elif job.get("enlarge"):
                why = None if job["enlarge"] in self.takes else "要放大的那支片已經刪掉了。"
            else:
                why = (self.refusal(job) or {}).get("why")
            if why:
                self.errors.append({"id": job["id"], "text": why, "at": time.time(), "job": job})
            else:
                self.queue.append(job)
        if self.queue:
            self.engine = {"up": False}  # 引擎可能也才剛開，等 watch_engine 連到它再送
        self.save_queue()

    def prepare(self, job: dict) -> dict:
        if job.get("enlarge"):
            return graph.enlarge(job, str(TAKES / f"{job['enlarge']}.pt"), round(machine.enlarge_need(job) + 10, 1))
        full = dict(job)
        a = job["assets"]
        for key, field in (("first", "first_frame"), ("last", "last_frame"), ("sound", "own_sound")):
            if a.get(key):
                full[field] = self.to_comfy(a[key])
        full["references"] = [(self.assets[r["id"]]["kind"], str(self.first_part(r["id"], r.get("use"))), bool(r.get("sound"))) for r in job["refs"]]
        return graph.build(full, MODEL, self.machine["compute"], self.machine["keep"], machine.budget(self.machine, self.sized(job)))

    def first_part(self, aid: str, seconds: float | None) -> Path:
        """參考影片或聲音只用前幾秒。"""
        src = self.asset_path(aid)
        if not seconds or seconds >= (self.assets[aid].get("duration") or 0):
            return src
        out = CACHE / f"{src.stem}_{seconds:g}s{src.suffix}"
        if not out.exists():
            part = CACHE / f"{uuid.uuid4().hex[:10]}{src.suffix}"  # 助手和出片可能同時要同一段，寫完才改成正式檔名
            subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(src), "-t", f"{seconds:g}", *(["-c:v", "libx264", "-crf", "18", "-c:a", "aac"] if src.suffix == ".mp4" else []), str(part)], check=True)
            part.replace(out)
        return out

    async def worker(self) -> None:
        while True:
            while not self.queue:
                self.wake.clear()
                await self.wake.wait()
            self.job = job = self.queue.pop(0)
            job.update(stage="排隊", began=time.time(), step=0, progress=0.0, eta=None)
            self.save_queue()
            self.film = None
            self.film_id += 1
            try:
                await self.render(job)
            except Exception as exc:
                down = isinstance(exc, (EngineDown, aiohttp.ClientConnectionError))
                text = ENGINE_DOWN if down else str(exc) or type(exc).__name__
                if "out of memory" in text.lower() or "allocation on device" in text.lower():
                    text = "顯示記憶體不夠，這支沒有算完。把長度、尺寸或版數調小一點再出一次。"
                if down:
                    self.engine = {"up": False}
                if not job.get("cancelled"):
                    print("[studio] 出片失敗", text, flush=True)
                    self.errors = [{"id": job["id"], "text": text[:600], "at": time.time(), "job": {k: v for k, v in job.items() if k != "preview"}}, *self.errors][:5]
            self.job = None  # 不放進 finally：聲畫台被中斷時要讓這支留在排程檔裡，重開後才接得回來
            self.save_queue()
            self.last_seen = time.time()

    async def render(self, job: dict) -> None:
        if not self.shares_card:
            while self.write["state"] == "running" and not job.get("cancelled"):  # 直接收起會讓寫到一半的稿子變成空白
                job["stage"] = "等助手寫完"
                await asyncio.sleep(0.5)
            if job.get("cancelled"):
                raise RuntimeError("已取消")
            job["began"] = time.time()
            job["stage"] = "收起提示詞助手"
            await self.writer_post("/unload")
        if job.get("enlarge") and not graph.refiner_ready(COMFY_DIR):
            job["stage"] = "下載放大模型，只有第一次需要（約 8 GB）"
            await asyncio.to_thread(graph.fetch_refiner, COMFY_DIR)
        while not self.engine["up"] and not job.get("cancelled"):  # 上一支把它弄停了，等筆記本重開它
            job["stage"] = "等影片引擎重開"
            await asyncio.sleep(1)
        if self.engine.get("state") == "loading":
            job["stage"] = "等模型讀進記憶體"
        job.setdefault("client", uuid.uuid4().hex)  # ComfyUI 只通知送出工作的那個編號，重開後要用同一個才接得回去
        if job.get("prompt_id"):  # 聲畫台重開前就送出了
            if await self.whereabouts(job["prompt_id"]) == "gone":
                del job["prompt_id"]
            else:
                job["began"] = job["sent"]
        while not await self.follow(job):  # 連線斷了但片還在算，接回去繼續看
            await asyncio.sleep(1)
            where = await self.whereabouts(job["prompt_id"])
            if where == "gone":
                raise EngineDown
            if where == "done":
                break
        pid = job["prompt_id"]
        async with self.http.get(f"{COMFY}/history/{pid}") as r:
            past = (await r.json()).get(pid, {})
        for kind, detail in (past.get("status") or {}).get("messages", []):
            if kind == "execution_error":  # 斷線時出的錯沒有收到通知
                raise RuntimeError(detail.get("exception_message") or "ComfyUI 回報錯誤")
        files = [(i, COMFY_DIR / "output" / f.get("subfolder", "") / f["filename"])
                 for i in range(job["variants"]) for group in past.get("outputs", {}).get(f"save_{i}", {}).values() if isinstance(group, list)
                 for f in group if isinstance(f, dict) and f.get("type") == "output" and str(f.get("filename")).endswith((".mp4", ".png"))]
        if not files:
            raise RuntimeError("ComfyUI 沒有產生檔案，請看筆記本最後一格的紀錄")
        job["stage"] = "存檔"
        for i, src in files:
            await asyncio.to_thread(self.keep_take, job, src, i)

    async def whereabouts(self, pid: str) -> str:
        """一份送出去的工作現在是 done（算完或出錯）、waiting（排隊或正在算）還是 gone（引擎重開過，不見了）。"""
        try:
            async with self.http.get(f"{COMFY}/queue") as r:
                waiting = await r.json()
            async with self.http.get(f"{COMFY}/history/{pid}") as r:
                done = pid in await r.json()
        except aiohttp.ClientError:
            raise EngineDown
        return "done" if done else "waiting" if any(pid in item for side in waiting.values() for item in side) else "gone"

    async def follow(self, job: dict) -> bool:
        """送出工作並看著它算完。已經有 prompt_id 表示送過了，只是重新連線。算完回傳 True，連線中斷回傳 False。"""
        pid = job.get("prompt_id")
        async with self.http.ws_connect(f"{COMFY}/ws?clientId={job['client']}", max_msg_size=0, heartbeat=30) as ws:
            self.events = ws
            if pid and await self.whereabouts(pid) != "waiting":  # 沒連線的空檔就算完了，不會再有通知
                return False
            if not pid:
                async with self.http.post(f"{COMFY}/prompt", json={"prompt": await asyncio.to_thread(self.prepare, job), "client_id": job["client"]}) as r:
                    answer = await r.json()
                    if r.status != 200:
                        nodes = answer.get("node_errors") or {}
                        detail = "；".join(e.get("details") or e.get("message", "") for n in nodes.values() for e in n.get("errors", []))
                        raise RuntimeError(detail or json.dumps(answer.get("error", answer), ensure_ascii=False))
                pid = job["prompt_id"] = answer["prompt_id"]
                job["sent"] = job["began"]
                self.save_queue()
                if job.get("cancelled"):  # 還在送出時就按了取消
                    await self.drop(pid)
            async for msg in ws:
                if msg.type is not aiohttp.WSMsgType.TEXT:
                    if msg.type in (aiohttp.WSMsgType.CLOSED, aiohttp.WSMsgType.ERROR):
                        break
                    continue
                event = json.loads(msg.data)
                kind, data = event.get("type"), event.get("data") or {}
                if kind == "magi2-live-monitor":
                    self.on_monitor(job, data)
                elif data.get("prompt_id") != pid:
                    continue
                elif kind == "progress" and job.get("enlarge"):
                    job["progress"] = round(data.get("value", 0) / max(1, data.get("max", 1)), 3)
                elif kind == "executing" and data.get("node"):
                    job["stage"] = graph.stage_of(str(data["node"]))
                elif kind == "execution_error":
                    raise RuntimeError(data.get("exception_message") or "ComfyUI 回報錯誤")
                elif kind == "execution_interrupted":
                    job["cancelled"] = True
                elif kind == "execution_success":
                    return True
                if job.get("cancelled"):
                    break
        if job.get("cancelled"):
            raise RuntimeError("已取消")
        return False

    def on_monitor(self, job: dict, d: dict) -> None:
        if d.get("film"):
            import base64

            self.film = base64.b64decode(d["film"].split(",", 1)[1])
            self.film_id += 1
            job["film_step"] = d.get("film_step")
        if d.get("phase") == "running":
            job.update(stage="顯影", step=d.get("step", 0), progress=round(d.get("cur", 0) / max(1, d.get("total", 1)), 4), eta=d.get("eta_s"), vram_peak=d.get("vram_peak_gb"))

    def keep_take(self, job: dict, src: Path, i: int) -> None:
        tid = f"{job['id']}-{i + 1}"
        dst = TAKES / f"{tid}{src.suffix}"
        if src.exists():  # 存到一半重開時，這支可能已經搬過去了
            shutil.move(str(src), str(dst))
        thumb = TAKES / f"{tid}.jpg"
        at = "0" if src.suffix == ".png" else str(round(min(1.0, job["seconds"] / 3), 2))
        run("ffmpeg", "-y", "-loglevel", "error", "-ss", at, "-i", str(dst), "-frames:v", "1", "-vf", "scale=360:-2", str(thumb))
        take = {k: job[k] for k in ("prompt", "start", "shape", "quality", "still", "seconds", "fps", "steps", "assets", "refs", "parent")}
        take.update({k: job[k] for k in ("after", "names") if job.get(k)})
        kept = src.with_name(f"{job['id']}_{i}.pt")  # 解碼前的成片，留著才能放大
        if kept.exists():
            shutil.move(str(kept), str(TAKES / f"{tid}.pt"))
        if job.get("enlarge"):
            take.update(fps=job["fps"] * 2, enlarged=True)
        take.update(clip=(TAKES / f"{tid}.pt").exists(), id=tid, file=dst.name, thumb=thumb.name, seed=(job["seed"] + i) % 2**32, created=time.time(), spent=round(time.time() - job["began"]), vram_peak=job.get("vram_peak"),
                    **{k: v for k, v in probe(dst).items() if k in ("width", "height")})
        if src.suffix == ".mp4":
            take["peaks"], take["duration"] = self.peaks(dst), probe(dst)["duration"]
        self.takes[tid] = take
        save_json(TAKES / f"{tid}.json", take)

    async def drop(self, pid: str) -> None:
        """還在 ComfyUI 排隊的就移出，正在算的就中斷。只針對這一支，才不會停到別的工作。"""
        async with self.http.post(f"{COMFY}/jobs/{pid}/cancel"):
            pass
        if self.events:
            await self.events.close()  # 移出排隊的工作不會再有任何通知

    async def cancel(self, request: web.Request) -> web.Response:
        jid = request.match_info["id"]
        if self.job and self.job["id"] == jid:
            self.job["cancelled"] = True
            if self.job.get("prompt_id"):
                await self.drop(self.job["prompt_id"])
        self.queue = [j for j in self.queue if j["id"] != jid]
        self.save_queue()
        return web.json_response({"ok": True})

    # ---------- 刪除、復原、下載 ----------
    def discard(self, shelf: dict, key: str, files: list[Path]) -> None:
        """先從清單拿掉，過幾秒檔案才真的刪，這段時間可以復原。"""

        async def later() -> None:
            await asyncio.sleep(UNDO_SECONDS)
            del self.trash[key]
            for path in files:
                path.unlink(missing_ok=True)

        self.trash[key] = (shelf, shelf.pop(key), asyncio.create_task(later()))

    async def undo(self, request: web.Request) -> web.Response:
        back = []
        for key in (await request.json())["ids"]:
            if gone := self.trash.pop(key, None):
                gone[2].cancel()  # 不取消的話，復原後再刪一次會被這個舊的倒數提早刪掉
                gone[0][key] = gone[1]
                back.append(key)
        return web.json_response({"ids": back})

    async def delete_takes(self, request: web.Request) -> web.Response:
        ids = [i for i in (await request.json())["ids"] if i in self.takes]
        busy = {j.get("enlarge") for j in (self.job, *self.queue) if j}
        if busy & set(ids):
            raise web.HTTPConflict(text="有一支正在放大或排隊放大，等它好了再刪")
        for tid in ids:
            take = self.takes[tid]
            self.discard(self.takes, tid, [TAKES / name for name in (take["file"], take["thumb"], f"{tid}.json", f"{tid}.pt")])
        return web.json_response({"ids": ids})

    def chosen(self, request: web.Request) -> list[dict]:
        """網址上指定的作品，照順序。沒指定就是全部，從最早的開始。"""
        ids = [i for i in request.query.get("ids", "").split(",") if i]
        takes = [self.takes[i] for i in ids if i in self.takes] if ids else sorted(self.takes.values(), key=lambda t: t["created"])
        if not takes:
            raise web.HTTPNotFound(text="沒有可以下載的作品")
        return takes

    async def download_zip(self, request: web.Request) -> web.StreamResponse:
        takes = self.chosen(request)

        def pack() -> Path:
            out = self.outbox(".zip")
            with zipfile.ZipFile(out, "w", zipfile.ZIP_STORED) as z:  # 影片已經壓縮過，再壓只是浪費時間
                for n, t in enumerate(takes, 1):
                    z.write(TAKES / t["file"], f"{n:02d}_{t['width']}x{t['height']}_seed{t['seed']}{Path(t['file']).suffix}")
            return out

        return attachment(await asyncio.to_thread(pack), f"magi2_{len(takes)}.zip")

    async def download_merged(self, request: web.Request) -> web.StreamResponse:
        takes = [t for t in self.chosen(request) if not t["still"]]
        if len(takes) < 2:
            raise web.HTTPBadRequest(text="要選兩支以上的影片才能合併")
        out = self.outbox(".mp4")
        try:
            await asyncio.to_thread(clips.merge, [TAKES / t["file"] for t in takes], [b.get("after") == a["id"] for a, b in zip(takes, takes[1:])], out)
        except subprocess.CalledProcessError as exc:
            print("[studio] 合併失敗", (exc.stderr or b"")[-800:], flush=True)
            raise web.HTTPInternalServerError(text="這幾支合併不起來，請改用分開下載")
        return attachment(out, f"magi2_merged_{len(takes)}.mp4")

    @staticmethod
    def outbox(suffix: str) -> Path:
        """下載用的臨時檔。一小時前的順手清掉。"""
        box = CACHE / "outbox"
        box.mkdir(exist_ok=True)
        for old in box.iterdir():
            if time.time() - old.stat().st_mtime > 3600:
                old.unlink(missing_ok=True)
        return box / f"{uuid.uuid4().hex[:10]}{suffix}"

    async def continue_take(self, request: web.Request) -> web.Response:
        """接著拍：最後一格變成下一支的首圖，說話聲變成音色參考。已經用自備聲音的片不必再參考音色。"""
        take = self.takes.get(request.match_info["id"])
        if not take or take["still"]:
            raise web.HTTPBadRequest(text="只有影片可以接著拍")
        src, name = TAKES / take["file"], f"種子 {take['seed']} 那支"
        frame, voice = CACHE / f"{take['id']}_end.png", CACHE / f"{take['id']}_voice.wav"
        await asyncio.to_thread(clips.last_frame, src, frame)
        out = {"first": await self.keep_asset("image", frame, f"{name}的最後一格", f"end:{take['id']}")}
        has_voice = any(x.get("role") == "音色" and x["id"] in self.assets for x in take["refs"])  # 一路接下去都用同一份聲音，才不會越接越走樣
        if not take["assets"].get("sound") and not has_voice and (part := clips.speaking_part(take["prompt"], take.get("duration") or take["seconds"])):
            await asyncio.to_thread(clips.cut_sound, src, voice, *part)
            out["voice"] = await self.keep_asset("audio", voice, f"{name}的說話聲", f"voice:{take['id']}")
        return web.json_response(out)

    # ---------- 提示詞助手 ----------
    async def writer_post(self, path: str) -> None:
        try:
            async with self.http.post(WRITER + path, json={}) as r:
                await r.read()
        except aiohttp.ClientError:
            pass

    def frames_of(self, path: Path, length: float, count: int = 6) -> list[tuple[str, str]]:
        out = []
        for i in range(count):
            t = length * (i + 0.5) / count
            shot = CACHE / f"look_{path.stem}_{i}.jpg"
            run("ffmpeg", "-y", "-loglevel", "error", "-ss", f"{t:.2f}", "-i", str(path), "-frames:v", "1", "-vf", "scale='min(512,iw)':-2", str(shot))
            if shot.exists():
                out.append((f"{t:.1f} 秒", str(shot)))
        return out

    def loudness(self, path: Path) -> str:
        """找出自備聲音裡明顯大聲和安靜的時段，讓畫面動作有時間可以對。"""
        import numpy as np

        pcm = subprocess.run(["ffmpeg", "-loglevel", "error", "-i", str(path), "-ac", "1", "-ar", "8000", "-f", "s16le", "-"], capture_output=True).stdout
        wave = np.frombuffer(pcm, dtype=np.int16).astype(np.float32) / 32768
        parts = [wave[i:i + 2000] for i in range(0, len(wave), 2000)]  # 每格 0.25 秒
        level = np.array([20 * np.log10(float(np.sqrt((p ** 2).mean())) + 1e-5) for p in parts if len(p) > 400])
        if level.size < 4 or level.max() - level.min() < 6:
            return "音量大致平均"
        names = np.where(level > level.max() - 5, 2, np.where(level < level.max() - 20, 0, 1))
        out, start = [], 0
        for i in range(1, len(names) + 1):
            if i == len(names) or names[i] != names[start]:
                if names[start] != 1:
                    out.append(f"{start / 4:.1f}–{i / 4:.1f} 秒{'大聲' if names[start] == 2 else '很安靜'}")
                start = i
        return "、".join(out[:10]) or "音量大致平均"

    async def look(self, w: dict, d: dict) -> None:
        """助手先看過、聽過每個素材再寫。結果存在素材上，同一段只看一次，使用者可以改。"""
        items = [(n, d.get(k), None) for k, n in (("first", "首圖"), ("last", "尾圖"), ("sound", "自備聲音"))] + [(r["tag"], r["id"], self.part_of(r)) for r in d.get("refs", [])]
        for label, aid, part in items:
            asset = self.assets.get(aid or "")
            if not asset or self.seen(aid, part) or w.get("stop"):
                continue
            w["stage"] = f"正在{'聽' if asset['kind'] == 'audio' else '看'}{label}"
            path = await asyncio.to_thread(self.first_part, aid, part)  # 只用前幾秒時，助手看到的也只有那幾秒
            if asset["kind"] == "audio":
                async with self.http.post(f"{WRITER}/listen", json={"path": str(path), "gpu": self.shares_card}) as r:
                    heard = await r.json()
                if heard.get("error"):
                    print("[studio] 聽不了素材", heard["error"], flush=True)
                said = "；".join(f"{s['a']:.1f}–{s['b']:.1f} 秒「{s['text']}」" for s in heard.get("segments", []))
                text = f"說話：{said or '沒有聽到清楚的話'}\n音量：{await asyncio.to_thread(self.loudness, path)}"
            else:
                frames = await asyncio.to_thread(self.frames_of, path, part or asset.get("duration") or 1) if asset["kind"] == "video" else [(label, str(path))]
                text = "".join([t async for t in self.stream(assistant.look_messages(asset["kind"], label, frames), 400, 0.2)]).strip()
            if text and not w.get("stop"):
                self.note_seen(asset, part, text)
                w.setdefault("seen", []).append({"id": aid, "use": part, "text": text})

    def part_of(self, ref: dict) -> float | None:
        """參考素材只用前幾秒時是幾秒，用全長是 None。"""
        use = float(ref.get("use") or 0)
        return use if 0 < use < (self.assets.get(ref["id"], {}).get("duration") or 0) else None

    def seen(self, aid: str | None, part: float | None) -> str | None:
        asset = self.assets.get(aid or "", {})
        return asset.get("seen_parts", {}).get(f"{part:g}") if part else asset.get("seen")

    @staticmethod
    def note_seen(asset: dict, part: float | None, text: str) -> None:
        if part:
            asset.setdefault("seen_parts", {})[f"{part:g}"] = text
        else:
            asset["seen"] = text
        save_json(ASSETS / f"{asset['id']}.json", asset)

    async def stream(self, messages: list, max_new: int = 2200, temperature: float = 0.6):
        body = {"messages": messages, "max_new": max_new, "temperature": temperature}
        async with self.http.post(f"{WRITER}/generate", json=body, timeout=aiohttp.ClientTimeout(total=None)) as r:
            async for line in r.content:
                piece = json.loads(line)
                if "error" in piece:
                    raise RuntimeError(piece["error"])
                yield piece.get("t", "")

    async def list_assets(self, request: web.Request) -> web.Response:
        return web.json_response(sorted(self.assets.values(), key=lambda a: -a["created"]))

    async def keep_asset(self, kind: str, path: Path, name: str, origin: str) -> dict:
        """把作品的一部分變成素材。origin 記著它從哪裡來，同一份只做一次。"""
        for asset in self.assets.values():
            if asset.get("origin") == origin:
                return asset
        aid = uuid.uuid4().hex[:10]
        asset = await asyncio.to_thread(self.normalize, aid, kind, path)
        asset.update(id=aid, kind=kind, name=name, created=time.time(), origin=origin)
        self.assets[aid] = asset
        save_json(ASSETS / f"{aid}.json", asset)
        return asset

    async def asset_from_take(self, request: web.Request) -> web.Response:
        """把試出的一格變成素材，才能放進首圖、尾圖或參考。"""
        take = self.takes.get(request.match_info["id"])
        if not take or not take["still"]:
            raise web.HTTPBadRequest(text="只有試出的一格可以當素材")
        return web.json_response(await self.keep_asset("image", TAKES / take["file"], f"試出的一格，種子 {take['seed']}", f"still:{take['id']}"))

    async def delete_asset(self, request: web.Request) -> web.Response:
        aid = request.match_info["id"]
        if any(aid in j.get("assets", {}).values() or any(r["id"] == aid for r in j.get("refs", [])) for j in (self.job, *self.queue) if j):
            raise web.HTTPConflict(text="正在出的片或排隊中的片還在用這個素材，等它出完再移除")
        if asset := self.assets.get(aid):
            self.discard(self.assets, aid, [ASSETS / asset["file"], ASSETS / f"{aid}.json", INPUT / f"studio_{asset['file']}"])
        return web.json_response({"ok": True})

    async def edit_asset(self, request: web.Request) -> web.Response:
        asset = self.assets.get(request.match_info["id"])
        if not asset:
            raise web.HTTPNotFound()
        d = await request.json()
        self.note_seen(asset, self.part_of({**d, "id": asset["id"]}), str(d.get("seen", ""))[:2000])
        return web.json_response({"ok": True})

    def helper_images(self, d: dict) -> list[tuple[str, str]]:
        if d["mode"] == "revise" and d.get("take") in self.takes:
            take = self.takes[d["take"]]
            marks = sorted({round(float(m["t"]), 2) for m in d.get("marks", [])})[:3]
            length = take.get("duration") or take["seconds"]
            times = sorted({max(0.0, min(length - 0.1, t + o)) for t in marks for o in (-0.4, 0, 0.4)}) or [length * k / 5 for k in range(1, 5)]
            out = []
            for i, t in enumerate(times[:9]):
                path = CACHE / f"frame_{take['id']}_{i}.jpg"
                path.unlink(missing_ok=True)
                run("ffmpeg", "-y", "-loglevel", "error", "-ss", f"{t:.2f}", "-i", str(TAKES / take["file"]), "-frames:v", "1", "-vf", "scale='min(640,iw)':-2", str(path))
                if path.exists():
                    out.append((f"成片 {t:.1f} 秒", str(path)))
            return out
        out = [(label, str(self.asset_path(d[key]))) for key, label in (("first", "首圖"), ("last", "尾圖")) if d.get(key)]
        for r in d.get("refs", []):
            if self.assets.get(r["id"], {}).get("kind") == "image" and len(out) < 8:
                out.append((r["tag"], str(self.asset_path(r["id"]))))
            elif self.assets.get(r["id"], {}).get("kind") == "video" and len(out) < 8:
                path = CACHE / f"ref_{r['id']}.jpg"
                run("ffmpeg", "-y", "-loglevel", "error", "-ss", "0.5", "-i", str(self.asset_path(r["id"])), "-frames:v", "1", str(path))
                if path.exists():
                    out.append((f"{r['tag']} 的其中一格", str(path)))
        return out

    async def start_write(self, request: web.Request) -> web.Response:
        d = await request.json()
        if self.write["state"] == "running":
            raise web.HTTPConflict(text="助手還在寫上一份")
        if self.job and not self.shares_card:
            raise web.HTTPConflict(text="這張顯示卡放不下助手和影片模型，等這支片出完再改稿")
        if d.get("mode") not in ("advanced", "basic", "revise", "review", "look"):
            raise web.HTTPBadRequest(text="不支援這種模式")
        self.write = {"id": self.write["id"] + 1, "state": "running", "mode": d["mode"], "text": "", "began": time.time()}
        self.write_task = asyncio.create_task(self.run_write(self.write, d))
        return web.json_response({"id": self.write["id"]})

    async def messages_for(self, d: dict) -> list[dict]:
        before = self.takes.get(d.get("after") or "")
        ctx = dict(d, before=before and before["prompt"], first_frame=d.get("first"), last_frame=d.get("last"), first_seen=self.seen(d.get("first"), None), last_seen=self.seen(d.get("last"), None),
                   references=[dict(r, use=self.part_of(r), seen=self.seen(r["id"], self.part_of(r))) for r in d.get("refs", [])])
        if d.get("sound"):
            ctx["own_sound"] = {"duration": self.assets.get(d["sound"], {}).get("duration"), "note": (self.seen(d["sound"], None) or "").replace("\n", "；")}
        return assistant.build_messages(ctx, SKILL, await asyncio.to_thread(self.helper_images, d))

    async def run_write(self, w: dict, d: dict) -> None:
        try:
            if not self.shares_card:  # 小卡先請 ComfyUI 把快取放掉
                async with self.http.post(f"{COMFY}/free", json={"unload_models": True, "free_memory": True}):
                    pass
            if d["mode"] != "revise":  # 修片時看的是成片的影格
                await self.look(w, d)
            if d["mode"] != "look" and not w.get("stop"):
                w["stage"] = {"revise": "正在看片修稿", "review": "正在檢查"}.get(d["mode"], "正在寫稿")
                async for piece in self.stream(await self.messages_for(d)):
                    w["text"] += piece
            if d["mode"] in ("advanced", "basic", "revise") and not w.get("stop"):
                w["dropped"] = assistant.dropped_quotes(d.get("prompt" if d["mode"] == "revise" else "idea") or "", w["text"].split(assistant.DIVIDER)[0])
            w["state"] = "stopped" if w.get("stop") else "done"
        except Exception as exc:
            w.update(state="error", error=str(exc)[:400] or "助手沒有回應")
        self.last_seen = time.time()
        w["spent"] = round(time.time() - w["began"], 1)

    async def get_write(self, request: web.Request) -> web.Response:
        return web.json_response({**self.write, "divider": assistant.DIVIDER})

    async def stop_write(self, request: web.Request) -> web.Response:
        self.write["stop"] = True
        await self.writer_post("/stop")
        return web.json_response({"ok": True})

    # ---------- 狀態 ----------
    async def state(self, request: web.Request) -> web.Response:
        slim = lambda j: {k: v for k, v in j.items() if k not in ("prompt",)} if j else None  # noqa: E731
        return web.json_response({
            "machine": self.machine, "load": self.load, "job": slim(self.job), "queue": [slim(j) for j in self.queue], "film": self.film_id if self.film else 0,
            "engine": self.engine, "max_seconds": machine.longest_clip(self.machine) if self.machine.get("limits") else 15, "off_in": max(0, AUTO_OFF - self.idle_for()) if AUTO_OFF and not self.busy() else None,
            "errors": self.errors, "takes": [{**t, "no_enlarge": self.no_enlarge(t)} for t in sorted(self.takes.values(), key=lambda t: -t["created"])], "writer": self.write["state"], "shares_card": self.shares_card,
            "saved_to": "雲端硬碟" if "/drive/" in str(DATA) else "暫存空間", "now": time.time()})

    def busy(self) -> bool:
        return bool(self.job or self.queue or self.write["state"] == "running")

    def idle_for(self) -> float:
        return 0 if self.busy() else time.time() - self.last_seen

    async def idle(self, request: web.Request) -> web.Response:
        return web.json_response({"idle": self.idle_for()})

    async def stay(self, request: web.Request) -> web.Response:
        self.last_seen = time.time()
        return web.json_response({"ok": True})

    async def estimate(self, request: web.Request) -> web.Response:
        job = self.read_job(await request.json())
        still, no_still = {**job, "still": True}, self.refusal({**job, "still": True})
        out = {"no": self.refusal(job), "no_still": no_still}
        if out["no"] and no_still:
            return web.json_response(out)
        if (seconds := machine.guess_seconds(self.machine, self.sized(job))) is not None:
            return web.json_response({**out, "seconds": seconds, "still": machine.guess_seconds(self.machine, self.sized(still))})
        w, h = graph.frame_size(job["shape"], job["quality"])  # 整個模型放得進記憶體時，節點會照之前出過的片按比例估
        params = {"model": MODEL, "speed_mode": "Exact", "width": w, "height": h, "seconds": job["seconds"], "fps": job["fps"], "steps": job["steps"], "batch": job["variants"]}
        try:
            async with self.http.get(f"{COMFY}/magi2/estimate", params=params) as r:
                seconds = (await r.json()).get("seconds")
            return web.json_response({**out, "seconds": seconds and seconds + machine.AROUND_STEPS})
        except (aiohttp.ClientError, ValueError):  # 引擎重開的時候估不出來，限制還是要回
            return web.json_response(out)

    async def get_film(self, request: web.Request) -> web.Response:
        if not self.film:
            raise web.HTTPNotFound()
        return web.Response(body=self.film, content_type="image/webp", headers={"Cache-Control": "no-store"})


def attachment(path: Path, name: str) -> web.FileResponse:
    return web.FileResponse(path, headers={"Content-Disposition": f'attachment; filename="{name}"'})


def file_route(folder: Path):
    async def handler(request: web.Request) -> web.StreamResponse:
        name = request.match_info["name"]
        path = folder / name
        if not re.fullmatch(r"[\w-]+\.(png|jpg|mp4|wav)", name) or not path.is_file():
            raise web.HTTPNotFound()
        headers = {"Cache-Control": "private, max-age=86400"}
        if request.query.get("download"):
            headers["Content-Disposition"] = f'attachment; filename="magi2_{name}"'
        return web.FileResponse(path, headers=headers)

    return handler


def password_gate():
    """只用在對外的備援網址。密碼錯太多次就暫停收件，避免被猜。"""
    key, wrong = secrets.token_bytes(32), []
    token = hmac.new(key, PASSWORD.encode(), hashlib.sha256).hexdigest()
    page = (HERE / "static" / "login.html").read_text(encoding="utf-8")

    @web.middleware
    async def gate(request: web.Request, handler):
        if hmac.compare_digest(request.cookies.get("studio", ""), token):
            return await handler(request)
        message = ""
        by_form, by_link = request.method == "POST" and request.path == "/login", request.method == "GET" and "key" in request.query
        if by_form or by_link:  # 連結可以直接帶密碼：https://…/?key=密碼。驗過就轉走，網址列不會留著它
            wrong[:] = [t for t in wrong if time.time() - t < 300]
            given = str((await request.post()).get("password", "")) if by_form else request.query["key"]
            if len(wrong) >= 8:
                message = "錯太多次了，五分鐘後再試"
            elif hmac.compare_digest(given.encode(), PASSWORD.encode()):
                reply = web.HTTPSeeOther("/")
                reply.set_cookie("studio", token, httponly=True, samesite="Lax", secure=True, max_age=86400)
                raise reply
            else:
                wrong.append(time.time())
                message = "密碼不對，請看筆記本印出來的那一組"
        if request.path.startswith(("/api", "/media", "/take", "/download", "/merge")):
            raise web.HTTPUnauthorized()
        return web.Response(text=page.replace("<!--message-->", message), content_type="text/html", status=401 if message else 200)

    return gate


def make_app(studio: Studio, gated: bool) -> web.Application:
    app = web.Application(client_max_size=MAX_UPLOAD, middlewares=[password_gate()] if gated else [])

    async def index(request: web.Request) -> web.Response:
        return web.FileResponse(HERE / "static" / "index.html", headers={"Cache-Control": "no-store"})

    app.add_routes([
        web.get("/", index), web.static("/static", HERE / "static"),
        web.get("/api/state", studio.state), web.get("/api/idle", studio.idle), web.post("/api/estimate", studio.estimate), web.post("/api/stay", studio.stay), web.get("/api/film", studio.get_film),
        web.post("/api/asset", studio.add_asset), web.post("/api/asset/{id}", studio.edit_asset), web.delete("/api/asset/{id}", studio.delete_asset), web.get("/api/assets", studio.list_assets),
        web.post("/api/take/{id}/asset", studio.asset_from_take), web.post("/api/take/{id}/enlarge", studio.enlarge_take), web.post("/api/render", studio.add_job), web.post("/api/cancel/{id}", studio.cancel),
        web.post("/api/take/{id}/continue", studio.continue_take), web.post("/api/takes/delete", studio.delete_takes), web.post("/api/undo", studio.undo),
        web.get("/download", studio.download_zip), web.get("/merge", studio.download_merged),
        web.post("/api/write", studio.start_write), web.get("/api/write", studio.get_write), web.post("/api/write/stop", studio.stop_write),
        web.get("/media/{name}", file_route(ASSETS)), web.get("/take/{name}", file_route(TAKES))])
    return app


async def main() -> None:
    studio = Studio()
    version = HERE / ".version"  # 筆記本安裝時寫的，是 app/ 壓縮檔的雜湊
    studio.machine = {**machine.read(), "model": MODEL, "version": version.read_text()[:12] if version.exists() else ""}
    studio.restore_queue()
    studio.http = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=None, sock_connect=10))
    for gated, port in ((False, PORT), *(((True, PUBLIC_PORT),) if PASSWORD else ())):
        runner = web.AppRunner(make_app(studio, gated), access_log=None)
        await runner.setup()
        await web.TCPSite(runner, "127.0.0.1", port).start()
    print(f"[studio] http://127.0.0.1:{PORT}  {studio.machine}", flush=True)
    await asyncio.gather(studio.worker(), studio.watch_machine(), studio.watch_engine())


if __name__ == "__main__":
    asyncio.run(main())
