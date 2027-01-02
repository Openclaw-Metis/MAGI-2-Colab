"""把聲畫台的出片設定轉成 ComfyUI API 工作流。"""
from __future__ import annotations

import os
import re

DEFAULT_MODEL = "entropack_perexpert_2.2b_sharded"  # 換量化版只改筆記本的設定格
SIZES = {
    "wide": {"draft": (640, 352), "standard": (896, 512), "fine": (1280, 720)},
    "tall": {"draft": (352, 640), "standard": (512, 896), "fine": (720, 1280)},
    "square": {"draft": (480, 480), "standard": (672, 672), "fine": (960, 960)},
}
TAGS = {"圖片": "figure", "image": "figure", "影片": "video", "video": "video", "聲音": "audio", "audio": "audio"}
TAG = re.compile(r"@(圖片|影片|聲音|image|video|audio)\s?(\d+)", re.IGNORECASE)
KIND_NAMES = {"image": "圖片", "video": "影片", "audio": "聲音"}


def fill_tags(refs: list[dict], kinds: list[str | None]) -> None:
    """標記跟著素材走，所以網頁給的照用。沒有標記（腳本）、種類不對或重複的，才給一個沒人用的號碼。"""
    taken, lacking = set(), []
    for ref, kind in zip(refs, kinds):
        m = TAG.fullmatch(ref.get("tag") or "")
        if kind and (not m or TAGS[m[1].lower()] != TAGS[KIND_NAMES[kind]] or ref["tag"] in taken):
            lacking.append((ref, KIND_NAMES[kind]))
        else:
            taken.add(ref["tag"])
    for ref, name in lacking:
        ref["tag"] = next(t for n in range(1, len(refs) + len(taken) + 1) if (t := f"@{name}{n}") not in taken)
        taken.add(ref["tag"])


def to_model_prompt(text: str, tags: list[str]) -> str:
    """@圖片1 → figure_1。模型照素材送進去的順序編號，而標記跟著素材走、中間可能有空號，所以這裡依順序換算。
    指到已經拿掉的素材時只留下文字，否則會變成別張圖的編號。節點自己的轉換靠 \\b 判斷結尾，標籤後面緊接中文字時會漏掉，所以先在這裡轉好。"""
    count, number = {}, {}
    for m in filter(None, (TAG.fullmatch(t or "") for t in tags)):
        kind = TAGS[m[1].lower()]
        count[kind] = count.get(kind, 0) + 1
        number[kind, int(m[2])] = f"{kind}_{count[kind]}"
    return TAG.sub(lambda m: f" {number.get((TAGS[m[1].lower()], int(m[2])), m[1])} ", text).strip()


def frame_size(shape: str, quality: str) -> tuple[int, int]:
    return SIZES[shape][quality]


class Workflow(dict):
    """節點編號 → 節點。編號重複會直接報錯，不會悄悄蓋掉前一個。"""

    def add(self, name: str, kind: str, **inputs) -> str:
        if name in self:
            raise ValueError(f"工作流裡有兩個節點都叫 {name}")
        self[name] = {"class_type": kind, "inputs": inputs}
        return name


def load_model(model: str, compute: str, keep_in_ram: bool, budget: dict | None) -> dict:
    return {"model": model, "ram_gb": 0.0, "vram_preset": "Auto (Detect GPU)", "direct_io": os.environ.get("STUDIO_DIRECT_IO", "1") == "1",
            "keep_in_ram": keep_in_ram, "entropack_compute": compute, **(budget or {})}


def preload(model: str, compute: str, budget: dict) -> dict:
    g = Workflow()
    g.add("model", "MAGI2LoadModel", **load_model(model, compute, True, budget))
    g.add("preload", "StudioPreload", model=["model", 0])
    return g


def build(job: dict, model: str, compute: str, keep_in_ram: bool, budget: dict | None = None) -> dict:
    """job 的素材欄位都是 ComfyUI input 資料夾裡的檔名，或 (種類, 絕對路徑, 要不要連影片的聲音一起參考)。"""
    width, height = frame_size(job["shape"], job["quality"])
    count, still = int(job.get("variants", 1)), job.get("still", False)
    first, last = bool(job.get("first_frame")), bool(job.get("last_frame")) and not still  # 單格沒有結尾，也沒有聲音
    g = Workflow()
    g.add("model", "MAGI2LoadModel", **load_model(model, compute, keep_in_ram, budget))
    g.add("prompt", "MAGI2W4A8TextEncode", text_encoder="auto", prompt=to_model_prompt(job["prompt"], [r["tag"] for r in job["refs"]]), tokenizer_dir="")
    g.add("canvas", "MAGI2EmptyLatent", width=width, height=height, seconds=0.0 if still else float(job["seconds"]), fps=float(job["fps"]), batch_size=count, vae_name="auto")
    g.add("sample", "StudioSampler", model=["model", 0], positive=["prompt", 0], latent_image=["canvas", 0], seed=int(job["seed"]), steps=int(job["steps"]),
          sampler_name="unipc2_bh2_logsnr", scheduler="magi2_shifted", speed_mode=os.environ.get("STUDIO_SPEED_MODE", "Exact"), live_metrics=True,
          top_k=8, video_shift=7.0, audio_shift=3.0, attention_backend="Mamad Attention", grow="Off")
    if first:
        g["canvas"]["inputs"]["first_frame"] = [g.add("open_first", "LoadImage", image=job["first_frame"]), 0]
    if last:
        g.add("open_last", "LoadImage", image=job["last_frame"])
        g["sample"]["inputs"]["latent_image"] = [g.add("last", "StudioLastFrame", latent=["canvas", 0], image=["open_last", 0]), 0]
    if job.get("own_sound") and not still:
        g["canvas"]["inputs"]["guide_audio"] = [g.add("open_sound", "LoadAudio", audio=job["own_sound"]), 0]
    previous = {}
    for i, (kind, path, with_sound) in enumerate(job.get("references", [])):
        previous = {"prev_refs": [g.add(f"ref_{i}", "MAGI2W4A8ReferenceMedia", include_video_audio=with_sound, **{f"{kind}_path": path}, **previous), 0]}
    if previous:
        g["prompt"]["inputs"]["references"] = previous["prev_refs"]
        g["sample"]["inputs"]["ref_latents"] = [g.add("references", "MAGI2W4A8EncodeReferences", references=previous["prev_refs"], vae="Wan2.2_VAE.pth", audio_decoder="ear_vae", audio_stats_override=""), 0]
    for i in range(count):
        finish(g, i, "sample", f"studio/{job['id']}_{i}", still, first, last)
    return g


def finish(g: Workflow, i: int, samples: str, prefix: str, still: bool, first: bool, last: bool, keep_clip: bool = True) -> None:
    """第 i 版從解碼到存檔。"""
    decode = g.add(f"decode_{i}", "MAGI2Decode", samples=[samples, 0], video_decoder="auto", audio_decoder="auto", tile_size=-1, audio_stats_override="", clip_index=i)
    if still:
        g.add(f"save_{i}", "SaveImage", images=[decode, 0], filename_prefix=prefix)
        return
    picture = g.add(f"look_{i}", "StudioMatchLook", images=[decode, 0], first=first, last=last) if first or last else decode
    if keep_clip:
        g.add(f"keep_{i}", "StudioKeepClip", samples=[samples, 0], clip_index=i, filename_prefix=prefix)
    tidy = g.add(f"tidy_{i}", "StudioTidyEnd", images=[picture, 0], audio=[decode, 1], fps=[decode, 2], keep_end=last)
    video = g.add(f"video_{i}", "CreateVideo", images=[tidy, 0], audio=[tidy, 1], fps=[tidy, 2])
    g.add(f"save_{i}", "SaveVideo", video=[video, 0], filename_prefix=prefix, format="mp4", codec="auto")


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


def enlarge(job: dict, clip_path: str, room_gb: float) -> dict:
    """用 MAGI-2 自家的放大模型把存下來的成片放大約 2.1 倍、格數加倍。聲音不變。"""
    g = Workflow()
    g.add("open_clip", "StudioOpenClip", path=clip_path, prompt=to_model_prompt(job["prompt"], [r["tag"] for r in job["refs"]]), room_gb=room_gb)
    g.add("enlarge", "MAGI2Refiner", samples=["open_clip", 0], positive=["open_clip", 1], **REFINER, size="Trained size (about 2.1x)", seed=int(job["seed"]),
          noise=220, text="Plain prompt", enabled=True, seconds_at_once=0.0, picture_parts=0)
    finish(g, 0, "enlarge", f"studio/{job['id']}_0", False, bool(job["assets"].get("first")), bool(job["assets"].get("last")), keep_clip=False)
    return g


STAGES = {"model": "準備模型", "prompt": "讀提示詞", "canvas": "準備首圖與聲音", "last": "準備尾圖", "references": "編碼參考素材", "sample": "顯影", "open_clip": "打開成片", "enlarge": "放大畫面"}


def stage_of(node: str) -> str:
    return STAGES.get(node) or ("讀取素材" if node.startswith(("open_", "ref_")) else "沖印與存檔")
