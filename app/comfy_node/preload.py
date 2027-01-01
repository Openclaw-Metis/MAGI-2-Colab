"""把模型先讀進記憶體，留給第一支片用。放進去的格式和位置跟節點自己出片後留下的完全一樣，所以出片時會直接接手。"""
from __future__ import annotations

import os
import time
from concurrent.futures import ThreadPoolExecutor, as_completed

STATE = {"state": "idle", "loaded": 0, "total": 0, "seconds": 0.0, "note": ""}


class _CachedFile:
    """經過系統快取讀檔。剛下載完的權重多半還在快取裡，這樣讀不必再等硬碟；讀過的就從快取放掉，才不會佔兩份記憶體。"""

    def __init__(self, path) -> None:
        self.fd = os.open(str(path), os.O_RDONLY)

    def read_into(self, view: memoryview, offset: int) -> int:
        got = os.preadv(self.fd, [view], offset)
        os.posix_fadvise(self.fd, offset, got, os.POSIX_FADV_DONTNEED)
        return got

    def close(self) -> None:
        os.close(self.fd)


def load(find, model: dict) -> dict:
    """find：依結尾找到 MAGI-2 節點模組的函式。"""
    import comfy.model_management as mm
    import psutil

    ops, kept, advisor = find(".backend.entropack_ops"), find(".backend.kept_ram"), find(".backend.advisor")
    folder, swap, gib = str(model["model_path"]), model["swap"], 1 << 30
    device = mm.get_torch_device()
    hw = ops.detect_hardware_profile(device)
    have = kept.ep_slab_bytes(folder)
    wanted = int(swap.ram_cache_gb * gib) or int(0.5 * advisor._detect_ram()[0] * gib)
    limit = min(wanted, hw.ram_available_bytes + have - 12 * gib)  # 12 GB 是節點自己也會保留的量
    began = time.time()
    STATE.update(state="loading", loaded=have, total=max(limit, 1), seconds=0.0, note="")
    if have >= 0.95 * min(limit, sum(f.stat().st_size for f in model["model_path"].glob("*.safetensors"))):
        STATE.update(state="ready", total=have, note="模型已經在記憶體裡")
        return STATE
    kept.drop()
    reader = ops.EntroPackSlabReader(folder, device, ram_cache_bytes=limit, vram_cache_bytes=int(swap.vram_cache_gb * gib), io_threads=hw.recommended_io_threads, enable_ping_pong=False)
    files: dict = {}
    for name in set(reader.weight_map.values()):
        files[name] = _CachedFile(reader._base_dir / name)
    reader._direct_file = files.get
    plan = reader._slab_plan()
    keys = [k for k in reader._order if plan is None or (k not in plan.card and k not in plan.disk)]
    STATE.update(loaded=0, total=sum(reader._size[k] for k in keys))
    pool = ThreadPoolExecutor(max_workers=max(8, hw.recommended_io_threads), thread_name_prefix="studio-preload")
    try:
        for job in as_completed([pool.submit(reader._load_slab, k) for k in keys]):
            job.result()
            if psutil.virtual_memory().available < 6 * gib:  # 再讀下去系統會直接關掉 ComfyUI，其餘的出片時再讀
                STATE["note"] = "記憶體快滿了，先讀到這裡"
                pool.shutdown(wait=True, cancel_futures=True)
                break
            STATE.update(loaded=reader._ram_used, seconds=round(time.time() - began, 1))
            mm.throw_exception_if_processing_interrupted()
        STATE["state"] = "ready"
    except BaseException as exc:
        STATE.update(state="stopped", note=str(exc)[:200])  # 已經讀好的部分照樣留給第一支片
        raise
    finally:
        pool.shutdown(wait=True, cancel_futures=True)
        for f in files.values():
            f.close()
        kept.KEEP = True
        reader.close()  # 關閉時會把記憶體裡的部分交給 kept_ram
    return STATE
