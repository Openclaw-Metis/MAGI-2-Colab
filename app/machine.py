"""這台機器有多少資源，以及出片時模型該放多少在顯示記憶體和記憶體裡。"""
from __future__ import annotations

import os
import subprocess

import graph

TESTED = ("L4", "A100-SXM4-40GB")  # 完整跑過測試的顯示卡；其他卡在網頁上會提醒先出一支試片
MODEL_GB = 145  # 比最大的版本（2.2b，137 GB）多一點，夠了就不再多佔記憶體
DISK_GB_S = 0.36  # Colab 的硬碟，A100 和 L4 上量到的都差不多
SHARED_CARD_GB = 60  # 夠大才讓助手和出片同時佔用顯示卡；40 GB 的 A100 也要輪流用


def read() -> dict:
    import psutil

    line = subprocess.run(["nvidia-smi", "--query-gpu=name,memory.total,compute_cap", "--format=csv,noheader,nounits"], capture_output=True, text=True).stdout
    name, total, cap = [x.strip() for x in line.strip().split(",")]
    vram, ram = float(total) / 1024, psutil.virtual_memory().total / 2**30
    return {"gpu": name, "vram_gb": round(vram, 1), "ram_gb": round(ram, 1),
            # INT8 專家核心需要 RTX 40 系列以後的架構（8.9 以上）；A100 是 8.0，只能用 16 位元
            "compute": os.environ.get("STUDIO_COMPUTE") or ("INT8 (Fast)" if float(cap) >= 8.9 else "BF16 (Exact)"),
            "fits": ram - 18 > 140,  # 整個模型放得進記憶體
            "keep": ram > 75,  # 出完片把模型留在記憶體，下一支就不必重讀；更小的機器要把位子讓給助手
            "shares_card": vram >= SHARED_CARD_GB, "tested": any(n in name for n in TESTED)}


def tokens_of(job: dict) -> float:
    """每支片的長度，單位是千個 token。"""
    w, h = graph.frame_size(job["shape"], job["quality"])
    frames = 1 if job["still"] else int(job["seconds"] * job["fps"] / 4) + 2
    return frames * (w // 16) * (h // 16) / 1000 + 1.5 + 2 * len(job["refs"])


def room(m: dict, job: dict) -> tuple[float, float]:
    """(記憶體放多少權重, 顯示記憶體算完一步還能放多少權重)，單位 GB。"""
    tokens, clips = tokens_of(job), job["variants"]
    ram = float(min(MODEL_GB, max(8, int(m["ram_gb"] - 18 - (7 if clips > 1 else 0)))))  # 多支同時走，記憶體裡還要放每支的中間結果；少留 4 GB 時 A100 只剩 0.8 GB 可用
    # 一步運算要用的顯示記憶體：單支是節點作者量的公式，多支是在 A100 上五支一起出量到的
    working = 3.5 + 0.21 * tokens if clips == 1 else 4.0 + 0.092 * tokens * clips
    spare = m["vram_gb"] - working - (4.5 if clips == 1 else 8) - (24 if m["shares_card"] else 0)  # 配置器的碎片、搬運中的權重，以及同時在卡上的助手
    return ram, float(int(spare)) if working < m["vram_gb"] / 2 and spare >= 8 else 0.0


def budget(m: dict, job: dict) -> dict:
    """節點的自動值很保守，而 Colab 的硬碟每秒只讀得到約 0.25 到 0.4 GB，少讀 1 GB 每步就快 3 秒左右。"""
    if os.environ.get("STUDIO_AUTO_MEMORY") == "1":
        return {}
    ram, vram = room(m, job)
    if not vram:  # 更長更大的片走節點自己的分段規劃
        return {"ram_gb": ram}
    return {"ram_gb": ram, "vram_preset": "Manual", "vram_cache_gb": vram, "experts_per_batch": 128 if m["vram_gb"] >= 28 else 64, "token_chunk": 1024}


def guess_seconds(m: dict, job: dict) -> float | None:
    """整支片大約要多久。模型放不進記憶體時，時間幾乎都花在每一步重讀硬碟，和片長、尺寸、版數的關係很小；放得進的機器還沒量過，回傳 None。"""
    if m["fits"]:
        return None
    ram, vram = room(m, job)
    step = max(0.0, 137 - ram - vram) / DISK_GB_S + 0.25 * tokens_of(job) * job["variants"]
    return 70 + vram / DISK_GB_S + job["steps"] * step + (20 if job["still"] else 35) + 12 * job["variants"]


FIRST_JOB = {"shape": "wide", "quality": "draft", "still": False, "seconds": 5.0, "fps": 12.5, "refs": [], "variants": 1}  # 預先讀取時假設的第一支
