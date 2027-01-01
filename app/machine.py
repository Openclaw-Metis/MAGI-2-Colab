"""這台機器有多少資源，以及出片時模型該放多少在顯示記憶體和記憶體裡。"""
from __future__ import annotations

import os
import subprocess

import graph

TESTED = ("L4", "A100-SXM4-40GB")  # 完整跑過測試的顯示卡；其他卡在網頁上會提醒先出一支試片
MODEL_GB = 145  # 比最大的版本（2.2b，137 GB）多一點，夠了就不再多佔記憶體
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


def budget(m: dict, job: dict) -> dict:
    """節點的自動值很保守，而 Colab 的硬碟每秒只讀得到約 0.25 到 0.4 GB，少讀 1 GB 每步就快 3 秒左右。"""
    out: dict = {}
    if os.environ.get("STUDIO_AUTO_MEMORY") == "1":
        return out
    w, h = graph.frame_size(job["shape"], job["quality"])
    frames, clips = 1 if job["still"] else int(job["seconds"] * job["fps"] / 4) + 2, job["variants"]
    tokens = frames * (w // 16) * (h // 16) / 1000 + 1.5 + 2 * len(job["refs"])  # 千
    out["ram_gb"] = float(min(MODEL_GB, max(8, int(m["ram_gb"] - 18 - (4 if clips > 1 else 0)))))  # 多支同時走，記憶體裡也要放每支的中間結果
    # 一步運算要用的顯示記憶體（GB）：單支是節點作者量的公式，多支是在 A100 上五支一起出量到的
    working = 3.5 + 0.21 * tokens if clips == 1 else 4.0 + 0.092 * tokens * clips
    spare = m["vram_gb"] - working - (4.5 if clips == 1 else 8) - (24 if m["shares_card"] else 0)  # 配置器的碎片、搬運中的權重，以及同時在卡上的助手
    if working < m["vram_gb"] / 2 and spare >= 8:  # 更長更大的片走節點自己的分段規劃
        out |= {"vram_preset": "Manual", "vram_cache_gb": float(int(spare)), "experts_per_batch": 128 if m["vram_gb"] >= 28 else 64, "token_chunk": 1024}
    return out


FIRST_JOB = {"shape": "wide", "quality": "draft", "still": False, "seconds": 5.0, "fps": 12.5, "refs": [], "variants": 1}  # 預先讀取時假設的第一支
