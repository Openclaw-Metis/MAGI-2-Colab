import asyncio
import json
import shutil

import pytest
from aiohttp import ClientSession, web
from aiohttp.test_utils import TestClient, TestServer
from conftest import BIG, ORDER, STANDARD, open_studio, until

import server


def put(studio, aid: str, kind: str, src=None, **more) -> None:
    suffix = {"image": ".png", "video": ".mp4", "audio": ".wav"}[kind]
    asset = {"id": aid, "kind": kind, "name": aid, "file": aid + suffix, "created": 0, **more}
    path = server.ASSETS / asset["file"]
    shutil.copy(src, path) if src else path.touch()
    studio.assets[aid] = asset
    server.save_json(server.ASSETS / f"{aid}.json", asset)


def take(studio, tid: str, **more) -> dict:
    t = {"id": tid, "file": f"{tid}.mp4", "thumb": f"{tid}.jpg", "created": 0, "still": False, "fps": 12.5, "clip": True, "shape": "wide", "quality": "standard", "seconds": 5.0, "prompt": "p",
         "start": "text", "steps": 8, "assets": {}, "refs": [], "seed": 1, **more}
    for name in (t["file"], t["thumb"], f"{tid}.pt"):
        (server.TAKES / name).touch()
    server.save_json(server.TAKES / f"{tid}.json", t)
    studio.takes[tid] = t
    return t


def line_up(studio, **more) -> dict:
    """和按下出片一樣，只是不經過網頁。"""
    job = studio.read_job({**ORDER, **more})
    job.update(id=more.get("id", "job"), created=0, seed=7)
    studio.line_up(job)
    return job


def on(studio, test) -> None:
    async def main():
        async with TestClient(TestServer(server.make_app(studio, False))) as page:
            await test(page)

    asyncio.run(main())


# ---------- 刪除與復原 ----------
def test_undo_cancels_the_old_countdown(studio, monkeypatch):
    monkeypatch.setattr(server, "UNDO_SECONDS", 0.4)
    take(studio, "t")

    async def test(page):
        await page.post("/api/takes/delete", json={"ids": ["t"]})
        await asyncio.sleep(0.25)
        assert await (await page.post("/api/undo", json={"ids": ["t"]})).json() == {"ids": ["t"]}
        await page.post("/api/takes/delete", json={"ids": ["t"]})
        await asyncio.sleep(0.25)  # 第一次刪除的倒數到了，第二次的還沒
        assert (server.TAKES / "t.mp4").exists()
        assert await (await page.post("/api/undo", json={"ids": ["t"]})).json() == {"ids": ["t"]}
        await asyncio.sleep(0.3)
        assert (server.TAKES / "t.mp4").exists() and "t" in studio.takes

    on(studio, test)


def test_files_go_away_when_nobody_undoes(studio, monkeypatch):
    monkeypatch.setattr(server, "UNDO_SECONDS", 0.05)
    take(studio, "t")

    async def test(page):
        await page.post("/api/takes/delete", json={"ids": ["t"]})
        await asyncio.sleep(0.2)
        assert not list(server.TAKES.iterdir()) and not studio.trash

    on(studio, test)


# ---------- 排程 ----------
def test_queue_survives_a_restart(studio):
    for n in "abc":
        line_up(studio, id=n)
    again = open_studio()
    assert [j["id"] for j in again.queue] == ["a", "b", "c"] and not again.engine["up"]  # 等連到引擎才送


def test_broken_or_missing_queue_file_is_ignored(studio):
    assert open_studio().queue == []
    server.QUEUE.write_text("{壞掉", encoding="utf-8")
    assert open_studio().queue == []


def test_restored_job_without_its_material_is_reported(studio):
    put(studio, "pic", "image")
    line_up(studio, first="pic")
    (server.ASSETS / "pic.json").unlink()
    again = open_studio()
    assert again.queue == [] and "首圖" in again.errors[0]["text"]


def test_job_that_keeps_taking_the_studio_down_is_dropped(studio):
    line_up(studio, id="bad")
    line_up(studio, id="good")
    for restart in range(3):
        saved = json.loads(server.QUEUE.read_text(encoding="utf-8"))
        saved[0]["began"] = 1.0  # 每次都停在第一支
        server.save_json(server.QUEUE, saved)
        again = open_studio()
        assert [j["id"] for j in again.queue] == (["bad", "good"] if restart < 2 else ["good"])
    assert again.errors[0]["id"] == "bad"


def test_versions_are_saved_in_order(studio, with_comfy):
    async def test(comfy, http):
        studio.http, job = http, line_up(studio, variants=3)
        work = asyncio.create_task(studio.worker())
        await until(lambda: comfy.sent)
        await asyncio.sleep(0.1)
        comfy.finish(comfy.sent[0])
        await comfy.tell(comfy.sent[0], "execution_success")
        await until(lambda: not studio.busy())
        work.cancel()
        assert {t: studio.takes[t]["seed"] for t in sorted(studio.takes)} == {f"{job['id']}-{i + 1}": 7 + i for i in range(3)}
        for i in range(3):
            assert (server.TAKES / f"{job['id']}-{i + 1}.mp4").read_bytes().endswith(f"{job['id']}_{i}".encode())
        assert json.loads(server.QUEUE.read_text(encoding="utf-8")) == []

    with_comfy(test)


async def interrupted(studio, comfy, http):
    """送出一支片，算到一半聲畫台就停了，再重開。回傳重開後的聲畫台。"""
    studio.http = http
    line_up(studio)
    work = asyncio.create_task(studio.worker())
    await until(lambda: studio.job and studio.job.get("prompt_id"))
    work.cancel()
    await asyncio.gather(work, return_exceptions=True)
    again = open_studio()
    again.http, again.engine = http, {"up": True}
    assert len(again.queue) == 1
    return again


def test_running_job_is_picked_up_again(studio, with_comfy):
    async def test(comfy, http):
        again = await interrupted(studio, comfy, http)
        comfy.sockets.clear()
        work = asyncio.create_task(again.worker())
        await until(lambda: comfy.sockets)
        await asyncio.sleep(0.1)
        comfy.finish(comfy.sent[0])
        await comfy.tell(comfy.sent[0], "execution_success")
        await until(lambda: again.takes)
        work.cancel()
        assert len(comfy.sent) == 1  # 沒有重算

    with_comfy(test)


def test_job_that_finished_while_away_is_collected(studio, with_comfy):
    async def test(comfy, http):
        again = await interrupted(studio, comfy, http)
        comfy.finish(comfy.sent[0])
        work = asyncio.create_task(again.worker())
        await until(lambda: again.takes)
        work.cancel()
        assert len(comfy.sent) == 1

    with_comfy(test)


def test_job_the_engine_forgot_is_sent_again(studio, with_comfy):
    async def test(comfy, http):
        again = await interrupted(studio, comfy, http)
        comfy.waiting.clear()
        work = asyncio.create_task(again.worker())
        await until(lambda: len(comfy.sent) == 2)
        work.cancel()

    with_comfy(test)


def test_error_during_a_lost_connection_is_shown(studio, with_comfy):
    async def test(comfy, http):
        again = await interrupted(studio, comfy, http)
        comfy.finish(comfy.sent[0], error="節點壞了")
        work = asyncio.create_task(again.worker())
        await until(lambda: again.errors)
        work.cancel()
        assert again.errors[0]["text"] == "節點壞了" and not again.takes

    with_comfy(test)


# ---------- 助手先看素材 ----------
def test_writer_only_sees_the_part_that_is_used(studio, film):
    put(studio, "v", "video", film, duration=8.0)
    shown = []

    async def stream(messages, *_):
        shown.append([c["text"] for c in messages[1]["content"] if c["type"] == "text"][:-1])
        yield f"第 {len(shown)} 次"

    studio.stream = stream

    async def look(use):
        w = {}
        await studio.look(w, {"refs": [{"tag": "@影片1", "id": "v", "use": use}]})
        return w.get("seen")

    async def test():
        assert await look(3) == [{"id": "v", "use": 3.0, "text": "第 1 次"}]
        assert max(float(t.split()[0]) for t in shown[0]) < 3
        assert await look(3) is None  # 同一段只看一次
        assert await look(None) == [{"id": "v", "use": None, "text": "第 2 次"}]
        assert max(float(t.split()[0]) for t in shown[1]) > 5
        assert (studio.seen("v", 3.0), studio.seen("v", None)) == ("第 1 次", "第 2 次")

    asyncio.run(test())
    assert open_studio().seen("v", 3.0) == "第 1 次"


def test_writer_only_hears_the_part_that_is_used(studio, film, monkeypatch):
    wav = server.CACHE / "whole.wav"
    server.run("ffmpeg", "-y", "-loglevel", "error", "-i", str(film), "-vn", str(wav))
    put(studio, "a", "audio", wav, duration=8.0)
    heard = []

    async def listen(request):
        heard.append(server.probe(server.Path((await request.json())["path"]))["duration"])
        return web.json_response({"segments": []})

    async def test():
        app = web.Application()
        app.add_routes([web.post("/listen", listen)])
        async with TestServer(app) as host, ClientSession() as studio.http:
            monkeypatch.setattr(server, "WRITER", str(host.make_url("")).rstrip("/"))
            await studio.look({}, {"refs": [{"tag": "@聲音1", "id": "a", "use": 3}]})

    asyncio.run(test())
    assert heard == [pytest.approx(3, abs=0.1)]


# ---------- 放大 ----------
@pytest.mark.parametrize("more, why", [({}, None), ({"fps": 25.0}, "12.5"), ({"enlarged": True}, "放大過"), ({"clip": False}, "舊版"), ({"still": True}, "影片")])
def test_page_and_server_agree_on_what_can_be_enlarged(studio, more, why):
    take(studio, "t", **more)

    async def test(page):
        shown = (await (await page.get("/api/state")).json())["takes"][0]["no_enlarge"]
        answer = await page.post("/api/take/t/enlarge")
        assert answer.status == (400 if why else 200)
        assert (why in shown and await answer.text() == shown) if why else shown is None

    on(studio, test)


def test_enlarging_is_refused_without_enough_disk_or_memory(home):
    studio = open_studio(STANDARD)
    t = take(studio, "t")
    studio.load = {"disk_free": 5}
    assert "硬碟" in studio.no_enlarge(t)
    studio.load = {"disk_free": 50}
    assert studio.no_enlarge(t) is None
    studio.machine["ram_gb"] = 30.0
    assert "記憶體" in studio.no_enlarge(t)


def test_order_is_checked_before_it_is_queued(studio):
    async def test(page):
        assert (await page.post("/api/render", json={**ORDER, "prompt": " "})).status == 400
        assert (await page.post("/api/render", json={**ORDER, "seconds": 30, "quality": "fine"})).status == 400
        assert not studio.queue
        assert (await page.post("/api/render", json=ORDER)).status == 200
        assert len(studio.queue) == 1

    on(studio, test)


# ---------- 預估時間 ----------
@pytest.mark.parametrize("m", [BIG, STANDARD], ids=["大記憶體", "標準"])
def test_estimate_does_not_need_the_engine(home, m):
    async def test(page):  # 這裡沒有 ComfyUI
        got = await (await page.post("/api/estimate", json={**ORDER, "seconds": 15})).json()
        assert got["no"] is None and 400 < got["seconds"] < 2000
        assert ("still" in got) != m["fits"]

    on(open_studio(m), test)
