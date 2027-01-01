"""把聲畫台的出片設定轉成 ComfyUI API 工作流。"""
from __future__ import annotations

import os
import re

MODEL = os.environ.get("MAGI2_MODEL", "entropack_perexpert_2.2b_sharded")  # 換量化版只改筆記本的設定格
SIZES = {
    "wide": {"draft": (640, 352), "standard": (896, 512), "fine": (1280, 720)},
    "tall": {"draft": (352, 640), "standard": (512, 896), "fine": (720, 1280)},
    "square": {"draft": (480, 480), "standard": (672, 672), "fine": (960, 960)},
}
TAGS = {"圖片": "figure", "image": "figure", "影片": "video", "video": "video", "聲音": "audio", "audio": "audio"}
TAG = re.compile(r"@(圖片|影片|聲音|image|video|audio)\s?(\d+)", re.IGNORECASE)


def to_model_prompt(text: str) -> str:
    """@圖片1 → figure_1。節點自己的轉換靠 \\b 判斷結尾，標籤後面緊接中文字時會漏掉，所以先在這裡轉好。"""
    return TAG.sub(lambda m: f" {TAGS[m[1].lower()]}_{m[2]} ", text).strip()


def frame_size(shape: str, quality: str) -> tuple[int, int]:
    return SIZES[shape][quality]


def load_model(compute: str, keep_in_ram: bool, budget: dict | None) -> dict:
    return {"class_type": "MAGI2LoadModel", "inputs": {
        "model": MODEL, "ram_gb": 0.0, "vram_preset": "Auto (Detect GPU)", "direct_io": os.environ.get("STUDIO_DIRECT_IO", "1") == "1",
        "keep_in_ram": keep_in_ram, "entropack_compute": compute, **(budget or {})}}


def preload(compute: str, budget: dict) -> dict:
    return {"1": load_model(compute, True, budget), "2": {"class_type": "StudioPreload", "inputs": {"model": ["1", 0]}}}


def build(job: dict, compute: str, keep_in_ram: bool, budget: dict | None = None) -> dict:
    """job 的素材欄位都是 ComfyUI input 資料夾裡的檔名，或 (種類, 絕對路徑, 要不要連影片的聲音一起參考)。"""
    width, height = frame_size(job["shape"], job["quality"])
    count = int(job.get("variants", 1))
    still = job.get("still", False)
    g: dict[str, dict] = {
        "1": load_model(compute, keep_in_ram, budget),
        "2": {"class_type": "MAGI2W4A8TextEncode", "inputs": {"text_encoder": "auto", "prompt": to_model_prompt(job["prompt"]), "tokenizer_dir": ""}},
        "3": {"class_type": "MAGI2EmptyLatent", "inputs": {
            "width": width, "height": height, "seconds": 0.0 if still else float(job["seconds"]), "fps": float(job["fps"]),
            "batch_size": count, "vae_name": "auto"}},
        "4": {"class_type": "StudioSampler", "inputs": {
            "model": ["1", 0], "positive": ["2", 0], "latent_image": ["3", 0], "seed": int(job["seed"]), "steps": int(job["steps"]),
            "sampler_name": "unipc2_bh2_logsnr", "scheduler": "magi2_shifted", "speed_mode": os.environ.get("STUDIO_SPEED_MODE", "Exact"), "live_metrics": True,
            "top_k": 8, "video_shift": 7.0, "audio_shift": 3.0, "attention_backend": "Mamad Attention", "grow": "Off"}},
    }
    if job.get("first_frame"):
        g["20"] = {"class_type": "LoadImage", "inputs": {"image": job["first_frame"]}}
        g["3"]["inputs"]["first_frame"] = ["20", 0]
    if job.get("last_frame") and not still:  # 單格沒有結尾，也沒有聲音
        g["21"] = {"class_type": "LoadImage", "inputs": {"image": job["last_frame"]}}
        g["22"] = {"class_type": "StudioLastFrame", "inputs": {"latent": ["3", 0], "image": ["21", 0]}}
        g["4"]["inputs"]["latent_image"] = ["22", 0]
    if job.get("own_sound") and not still:
        g["23"] = {"class_type": "LoadAudio", "inputs": {"audio": job["own_sound"]}}
        g["3"]["inputs"]["guide_audio"] = ["23", 0]
    previous = None
    for i, (kind, path, with_sound) in enumerate(job.get("references", [])):
        node = str(40 + i)
        g[node] = {"class_type": "MAGI2W4A8ReferenceMedia", "inputs": {f"{kind}_path": path, "include_video_audio": with_sound}}
        if previous:
            g[node]["inputs"]["prev_refs"] = [previous, 0]
        previous = node
    if previous:
        g["2"]["inputs"]["references"] = [previous, 0]
        g["30"] = {"class_type": "MAGI2W4A8EncodeReferences", "inputs": {
            "references": [previous, 0], "vae": "Wan2.2_VAE.pth", "audio_decoder": "ear_vae", "audio_stats_override": ""}}
        g["4"]["inputs"]["ref_latents"] = ["30", 0]
    for i in range(count):
        d, c, s = f"5{i}", f"6{i}", f"7{i}"
        g[d] = {"class_type": "MAGI2Decode", "inputs": {
            "samples": ["4", 0], "video_decoder": "auto", "audio_decoder": "auto", "tile_size": -1, "audio_stats_override": "", "clip_index": i}}
        if still:
            g[s] = {"class_type": "SaveImage", "inputs": {"images": [d, 0], "filename_prefix": f"studio/{job['id']}_{i}"}}
        else:
            picture = d
            if job.get("first_frame") or job.get("last_frame"):
                picture = f"8{i}"
                g[picture] = {"class_type": "StudioMatchLook", "inputs": {"images": [d, 0], "first": bool(job.get("first_frame")), "last": bool(job.get("last_frame"))}}
            g[f"9{i}"] = {"class_type": "StudioKeepClip", "inputs": {"samples": ["4", 0], "clip_index": i, "filename_prefix": f"studio/{job['id']}_{i}"}}
            g[f"tidy{i}"] = {"class_type": "StudioTidyEnd", "inputs": {"images": [picture, 0], "audio": [d, 1], "fps": [d, 2], "keep_end": bool(job.get("last_frame"))}}
            g[c] = {"class_type": "CreateVideo", "inputs": {"images": [f"tidy{i}", 0], "audio": [f"tidy{i}", 1], "fps": [f"tidy{i}", 2]}}
            g[s] = {"class_type": "SaveVideo", "inputs": {"video": [c, 0], "filename_prefix": f"studio/{job['id']}_{i}", "format": "mp4", "codec": "auto"}}
    return g


REFINER = {"refiner": "magi2_refiner/magi2_refiner_int8_convrot.safetensors", "one_step_lora": "magi2_refiner_distill_1step_lora.safetensors"}


def refiner_files(comfy) -> dict:
    return {f"magi2_refiner/{REFINER['refiner'].split('/')[1]}": comfy / "models/diffusion_models" / REFINER["refiner"], f"loras/{REFINER['one_step_lora']}": comfy / "models/loras" / REFINER["one_step_lora"]}


def refiner_ready(comfy) -> bool:
    return all(p.exists() for p in refiner_files(comfy).values())


def fetch_refiner(comfy) -> None:
    import shutil

    from huggingface_hub import hf_hub_download

    for name, target in refiner_files(comfy).items():
        if not target.exists():
            target.parent.mkdir(parents=True, exist_ok=True)
            got = hf_hub_download("Alissonerdx/MAGI-2-ComfyUI", name, local_dir=comfy / "models" / ".studio_download")
            shutil.move(got, target)  # 下載完整才搬過去，中斷時不會留下半個檔案


def enlarge(job: dict, clip_path: str) -> dict:
    """用 MAGI-2 自家的放大模型把存下來的成片放大約 2.1 倍、格數加倍。聲音不變。"""
    held = {"first": bool(job["assets"].get("first")), "last": bool(job["assets"].get("last"))}
    g = {
        "10": {"class_type": "StudioOpenClip", "inputs": {"path": clip_path, "prompt": to_model_prompt(job["prompt"])}},
        "11": {"class_type": "MAGI2Refiner", "inputs": {"samples": ["10", 0], "positive": ["10", 1], **REFINER, "size": "Trained size (about 2.1x)", "seed": int(job["seed"]),
                                                       "noise": 220, "text": "Plain prompt", "enabled": True, "seconds_at_once": 0.0, "picture_parts": 0}},
        "50": {"class_type": "MAGI2Decode", "inputs": {"samples": ["11", 0], "video_decoder": "auto", "audio_decoder": "auto", "tile_size": -1, "audio_stats_override": "", "clip_index": 0}},
        "90": {"class_type": "StudioTidyEnd", "inputs": {"images": ["50", 0], "audio": ["50", 1], "fps": ["50", 2], "keep_end": held["last"]}},
        "60": {"class_type": "CreateVideo", "inputs": {"images": ["90", 0], "audio": ["90", 1], "fps": ["90", 2]}},
        "70": {"class_type": "SaveVideo", "inputs": {"video": ["60", 0], "filename_prefix": f"studio/{job['id']}_0", "format": "mp4", "codec": "auto"}},
    }
    if any(held.values()):
        g["80"] = {"class_type": "StudioMatchLook", "inputs": {"images": ["50", 0], **held}}
        g["90"]["inputs"]["images"] = ["80", 0]
    return g


STAGES = {"10": "打開成片", "11": "放大畫面", "1": "準備模型", "2": "讀提示詞", "3": "準備首圖與聲音", "22": "準備尾圖", "30": "編碼參考素材", "4": "顯影"}


def stage_of(node: str) -> str:
    return STAGES.get(node) or ("讀取素材" if node.startswith(("2", "4")) else "沖印與存檔")
