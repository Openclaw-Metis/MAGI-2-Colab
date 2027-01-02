"""這台機器有多少資源，以及出片時模型該放多少在顯示記憶體和記憶體裡。"""
from __future__ import annotations

import math
import os
import subprocess

import graph

TESTED = ("A100-SXM4-40GB", "A100-SXM4-80GB")  # 完整跑過測試的顯示卡；其他卡在網頁上會提醒先出一支試片
# 一次最多算多少，單位是千個 token，參考素材也算在內。(只出一版, 一次多版的總和)
# 標準 A100 的數字是實際跑過的最大組合；再往上有兩次把記憶體用完，整個 ComfyUI 被系統關掉。裝得下整個模型的機器量到 87（30 秒試片、15 秒標準尺寸、15 秒試片兩版），記憶體還剩 17 GB 以上，再往上沒量過
LIMITS = {"small": (61, 83), "large": (90, 90)}
SIDE_MAX = 60  # 參考影片、參考聲音各自的總秒數上限，是模型規定的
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
            "limits": [float(x) for x in os.environ.get("STUDIO_LIMITS", "").split(",") if x] or LIMITS["large" if ram - 18 > 140 else "small"],
            "keep": ram > 75,  # 出完片把模型留在記憶體，下一支就不必重讀；更小的機器要把位子讓給助手
            "shares_card": vram >= SHARED_CARD_GB, "tested": any(n in name for n in TESTED)}


def ref_tokens(ref: dict) -> float:
    """一個參考素材佔多少，單位是千個 token。節點把圖片一律放大到約一百萬像素，影片最大 896×512、每秒 12.5 格。"""
    length = min(ref.get("use") or 30.0, ref.get("duration") or 0.0)
    sound = length * 44.1 / 1024
    if ref["kind"] == "image":
        return 4.1
    if ref["kind"] == "audio":
        return sound
    cells = min((ref.get("width") or 896) * (ref.get("height") or 512), 896 * 512) // 256
    return (math.ceil(length * 12.5 / 4) + 1) * cells / 1000 + (sound if ref.get("sound") else 0)


def tokens_of(job: dict) -> float:
    """每支片的長度，單位是千個 token，包含參考素材。"""
    w, h = graph.frame_size(job["shape"], job["quality"])
    frames = 1 if job["still"] else int(job["seconds"] * job["fps"] / 4) + 2
    return frames * (w // 16) * (h // 16) / 1000 + 1.5 + sum(map(ref_tokens, job["refs"]))


def over(m: dict, job: dict) -> bool:
    return tokens_of(job) * job["variants"] > m["limits"][job["variants"] > 1]


def refusal(m: dict, job: dict) -> dict | None:
    """這個組合能不能跑。不能就說明原因，並列出改哪一項就能跑、最多能到多少。"""
    for i, ref in enumerate(job["refs"]):
        if ref["kind"] != "image" and min(ref.get("use") or 30.0, ref.get("duration") or 0) < 2:
            return {"why": f"{ref.get('tag') or '參考素材'} 太短了，參考影片和聲音至少要 2 秒。", "options": []}
    for kind, name in (("video", "影片"), ("audio", "聲音")):
        total = sum(min(r.get("use") or 30.0, r["duration"]) for r in job["refs"] if r["kind"] == kind)
        if total > SIDE_MAX:
            return {"why": f"參考{name}加起來有 {total:.0f} 秒，模型最多收 {SIDE_MAX} 秒。", "options": []}
    if not over(m, job):
        return None
    options = []

    def offer(label: str, **change) -> bool:
        if fits := not over(m, {**job, **change}):
            options.append({"label": label, "set": change})
        return fits

    for n in range(job["variants"] - 1, 0, -1):
        if offer(f"改成 {n} 版", variants=n):
            break
    if not job["still"]:
        for half in range(int(job["seconds"] * 2) - 1, 3, -1):
            if offer(f"縮短到 {half / 2:g} 秒", seconds=half / 2):
                break
    sizes = list(graph.SIZES["wide"])
    for quality in reversed(sizes[:sizes.index(job["quality"])]):
        if offer(f"尺寸改成 {'×'.join(map(str, graph.frame_size(job['shape'], quality)))}", quality=quality):
            break
    if job["fps"] == 25 and not job["still"]:
        offer("改成每秒 12.5 格", fps=12.5)
    longest = max((r for r in job["refs"] if r["kind"] == "video"), key=lambda r: min(r.get("use") or 30.0, r["duration"]), default=None)
    if longest:
        for sec in range(math.ceil(min(longest.get("use") or 30.0, longest["duration"])) - 1, 1, -1):
            if offer(f"{longest.get('tag') or '參考影片'} 只用前 {sec} 秒", refs=[{**r, "use": sec} if r is longest else r for r in job["refs"]]):
                options[-1]["set"] = {"ref": longest["id"], "use": sec}
                break
    for quality in dict.fromkeys((job["quality"], "draft")):  # 只改一項還是太短，或根本不夠時，給一組一起改的
        if (job["variants"] == 1 and options) or any("variants" in o["set"] for o in options):
            break
        single = {**job, "variants": 1, "quality": quality, "fps": 12.5 if quality != job["quality"] else job["fps"]}
        for half in range(int(job["seconds"] * 2), 3, -1):
            if not over(m, {**single, "seconds": half / 2}):
                options.append({"label": f"改成 1 版、{'試片尺寸、' if quality != job['quality'] else ''}{half / 2:g} 秒", "set": {**{k: single[k] for k in ("variants", "quality", "fps")}, "seconds": half / 2}})
                break
    heavy = sum(map(ref_tokens, job["refs"])) > 30
    return {"why": f"參考素材太長，加上這個設定會超過這台機器的記憶體。{'' if options else '請先剪短或拿掉參考影片。'}" if heavy else "這個組合會超過這台機器的記憶體。", "options": options}


def longest_clip(m: dict) -> int:
    """最短邊的尺寸、只出一版時，長度可以拉到幾秒。模型本身最多 30 秒。"""
    job = {"shape": "wide", "quality": "draft", "still": False, "fps": 12.5, "refs": [], "variants": 1}
    return 30 if not over(m, {**job, "seconds": 30}) else 15


def longest(m: dict, quality: str, variants: int) -> float | None:
    """橫式、每秒 12.5 格、沒有參考素材時最長能出幾秒，以半秒為一格。README 的上限表由這裡產生。"""
    job = {"shape": "wide", "quality": quality, "still": False, "fps": 12.5, "refs": [], "variants": variants}
    return next((half / 2 for half in range(longest_clip(m) * 2, 1, -1) if not over(m, {**job, "seconds": half / 2})), None)


def room(m: dict, job: dict) -> tuple[float, float]:
    """(記憶體放多少權重, 顯示記憶體算完一步還能放多少權重)，單位 GB。"""
    tokens, clips = tokens_of(job), job["variants"]
    extra = 0.1 * max(0.0, tokens * clips - (60 if clips > 1 else 40))  # 片越長、版越多，每一步留在記憶體的中間結果越大，模型要多讓一點位子
    extra += 0.35 * max(0.0, m["ram_gb"] - 84)  # 鎖住的權重和搬運用的暫存實際多佔不少。167 GB 的機器只照 18 GB 留，讀到一半就把記憶體用完；留 21 GB 時 896×512、25 格只剩 4 GB
    ram = float(min(MODEL_GB, max(8, int(m["ram_gb"] - 18 - (7 if clips > 1 else 0) - extra))))  # 多支同時走時少留 4 GB，A100 就只剩 0.8 GB 可用
    # 一步運算要用的顯示記憶體：單支是節點作者量的公式，多支是在 A100 上五支一起出量到的
    working = 3.5 + 0.21 * tokens if clips == 1 else 4.0 + 0.092 * tokens * clips
    spare = m["vram_gb"] - working - (4.5 if clips == 1 else 8) - (24 if m["shares_card"] else 0)  # 配置器的碎片、搬運中的權重，以及同時在卡上的助手
    if m["fits"]:  # 顯示卡上的部分每支片都要重讀硬碟，記憶體裡的會留著，所以只把記憶體放不下的那一點放到卡上
        spare = min(spare, max(8.0, MODEL_GB - 6 - ram))
    return ram, float(int(spare)) if working < m["vram_gb"] / 2 and spare >= 8 else 0.0


def budget(m: dict, job: dict) -> dict:
    """節點的自動值很保守，而 Colab 的硬碟每秒只讀得到約 0.25 到 0.4 GB，少讀 1 GB 每步就快 3 秒左右。"""
    if os.environ.get("STUDIO_AUTO_MEMORY") == "1":
        return {}
    ram, vram = room(m, job)
    if not vram:  # 更長更大的片走節點自己的分段規劃
        return {"ram_gb": ram}
    return {"ram_gb": ram, "vram_preset": "Manual", "vram_cache_gb": vram, "experts_per_batch": 128 if m["vram_gb"] >= 28 else 64, "token_chunk": 1024}


def guess_seconds(m: dict, job: dict) -> float:
    """整支片大約要多久。模型放不進記憶體時，時間幾乎都花在每一步重讀硬碟，和片長、尺寸、版數的關係很小。"""
    size = tokens_of(job) * job["variants"]
    if m["fits"]:
        # 大記憶體的 A100 上十二組實測，誤差都在兩成以內；G4 還沒量過，先用同一組數字。
        # 節點自己也會估，但它拿最近的一支按大小等比放大，不管每一步固定要花的時間：只出過一張靜態圖時，15 秒試片會估成兩小時
        return 110 + 2.3 * size + job["steps"] * (13.5 + 0.62 * size)
    ram, vram = room(m, job)
    step = max(0.0, 137 - ram - vram) / DISK_GB_S + 0.25 * size
    return 70 + vram / DISK_GB_S + job["steps"] * step + (20 if job["still"] else 35) + 12 * job["variants"]


def enlarge_need(take: dict) -> float:
    """放大一支片要用多少記憶體，單位 GB。放大模型和取樣約 11 GB，放大後的畫面在解碼、修色、收尾時最多同時有三份。
    896×512、5 秒算出來是 20 GB，和實測相符。"""
    w, h = graph.frame_size(take["shape"], take["quality"])
    clip = take["seconds"] * take["fps"] * 2 * w * h * 2.125**2 * 3 * 4 / 2**30  # 長寬各約 2.1 倍、格數加倍，每個顏色 4 bytes
    return 11 + 3 * clip


def no_room_to_enlarge(m: dict, take: dict) -> str | None:
    need, have = enlarge_need(take), m["ram_gb"] - 18  # 影片模型會先讓位，其他程序照出片時一樣留 18 GB
    return f"放大這支要約 {need:.0f} GB 記憶體，這台最多騰得出 {have:.0f} GB" if need > have else None


FIRST_JOB = {"shape": "wide", "quality": "draft", "still": False, "seconds": 5.0, "fps": 12.5, "refs": [], "variants": 1}  # 預先讀取時假設的第一支
