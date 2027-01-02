"""聲畫台的小節點：尾圖（實驗），以及首尾圖的反差修正。

MAGI-2 的開源節點只會固定首圖，而且固定後畫面會變硬。這裡不改它的原始碼，只在取樣期間包住它用到的幾個函式。
"""
from __future__ import annotations

import os
import sys
from contextlib import contextmanager


def _module(suffix: str):
    for name, mod in list(sys.modules.items()):
        if mod is not None and name.endswith(suffix) and "MAGI" in name.upper():
            return mod
    raise RuntimeError("找不到 MAGI-2 節點，請先執行安裝那一格")


def _backend(name: str):
    """節點的模組有些要到第一次取樣才載入，所以用名稱匯入。"""
    import importlib

    return importlib.import_module(_module(".backend.pipeline").__name__.removesuffix("pipeline") + name)


def encode_last(image, width: int, height: int):
    """把圖片當成靜止短片的結尾編碼：除了第一格，每格潛空間代表四格畫面。"""
    import numpy as np
    import torch
    from PIL import Image

    pipeline = _module(".backend.pipeline")
    vae_mod, sampling = _module(".backend.native.vae2_2"), _module(".backend.native.sampling")
    import folder_paths

    device = pipeline.get_device()
    pipeline.free_memory(device, unload_models=True)
    pil = Image.fromarray((image[0].cpu().clamp(0, 1).numpy() * 255).round().astype(np.uint8))
    pil = sampling.resizecrop(pil, height, width).resize((width, height), Image.Resampling.LANCZOS)
    vae = vae_mod.get_vae2_2(folder_paths.get_full_path("vae", "Wan2.2_VAE.pth"), device, weight_dtype=torch.float32)
    x = torch.from_numpy(np.asarray(pil, dtype=np.float32) / 127.5 - 1).permute(2, 0, 1)[None, :, None]
    latent = vae.encode(x.expand(-1, -1, 9, -1, -1).to(device))[0][:, -1:].detach().cpu()
    del vae, x
    pipeline.free_memory(device, unload_models=False)
    return latent


@contextmanager
def held_ends(grid, first: bool, last, blur: float, euler: bool, seed: int):
    """固定首圖和尾圖。實測固定的圖太乾淨時，模型畫的部分反差和銳利度會衝高，交界跳一下，所以：
    模型看到的那一份圖加一點雜訊（blur），時間也照實標；畫面改用一階取樣（euler），不讓八步的外推再放大一次。成片裡的圖仍是原圖。
    節點自己會固定首圖。尾圖是每一步換成那張圖，再把速度改寫成「剛好走到尾圖」。
    單支走 Sequence.forward；一次多支時節點自己把每支接成一長串，只能從它取用的三個函式下手。"""
    import torch

    seq, rf = _backend("native.sequence"), _backend("unipc_rf")
    frames, row = grid[0], grid[1] * grid[2]
    forward, tokens, embed, Solver = seq.Sequence.forward, seq.tokens, seq.sinusoidal_embedding_1d, rf.UniPC2
    eps, state = {}, {"single": False, "joined": False}

    def softened(picture):
        if not blur:
            return picture
        if "noise" not in eps:
            eps["noise"] = torch.randn(picture.shape, generator=torch.Generator("cpu").manual_seed(seed))
        return (1 - blur) * picture + blur * eps["noise"].to(picture)

    def seen(video):
        """模型看到的潛空間"""
        head = softened(video[:, :1]) if first else video[:, :1]
        return torch.cat([head, video[:, 1:]] if last is None else [head, video[:, 1:-1], softened(last.to(video))], dim=1)

    def to_last(video, velocity, t):
        if last is None:
            return velocity
        velocity = velocity.clone()
        velocity[:, -1:] = (video[:, -1:] - last.to(video)) / max(float(t), 1e-4)
        return velocity

    def forward_held(self, model, video, video_t, audio, *args, **kwargs):
        times, t = video_t.clone(), float(video_t[-1])
        if first:
            times[0] = blur
        if last is not None:
            times[-1] = blur
        state["single"] = True
        try:
            v, a = forward(self, model, seen(video), times, audio, *args, **kwargs)
        finally:
            state["single"] = False
        return to_last(video, v, t), a

    def embed_held(dim, times):
        if not state["single"]:
            state["joined"] = True  # 多支時，每一步都先算時間再取潛空間；參考素材在這之前就取完了
            times = times.clone()
            if first:
                times[:row] = blur
            if last is not None:
                times[(frames - 1) * row: frames * row] = blur
        return embed(dim, times)

    def tokens_held(latent):
        return tokens(seen(latent) if state["joined"] and tuple(latent.shape[1:]) == tuple(grid) else latent)

    class SolverHeld(Solver):
        def advance(self, x, velocity, sigma, target):
            if x.ndim != 4:  # 聲音照舊
                return super().advance(x, velocity, sigma, target)
            velocity = to_last(x, velocity, sigma)
            return x - velocity.float() * (float(sigma) - float(target)) if euler else super().advance(x, velocity, sigma, target)

    seq.Sequence.forward, seq.tokens, seq.sinusoidal_embedding_1d, rf.UniPC2 = forward_held, tokens_held, embed_held, SolverHeld
    try:
        yield
    finally:
        seq.Sequence.forward, seq.tokens, seq.sinusoidal_embedding_1d, rf.UniPC2 = forward, tokens, embed, Solver


class StudioLastFrame:
    CATEGORY = "MAGI-2 Studio"
    RETURN_TYPES = ("MAGI2_LATENT",)
    FUNCTION = "apply"

    @classmethod
    def INPUT_TYPES(cls):
        return {"required": {"latent": ("MAGI2_LATENT",), "image": ("IMAGE",)}}

    def apply(self, latent, image):
        return ({**latent, "studio_last": encode_last(image, latent["width"], latent["height"])},)


HELD_BLUR, HELD_EULER = float(os.environ.get("STUDIO_HELD_BLUR", "0.15")), os.environ.get("STUDIO_HELD_EULER", "1") == "1"
LUMA = (0.299, 0.587, 0.114)


def _soft(y):
    import cv2

    return cv2.GaussianBlur(y, (0, 0), 1.0)


def _ease(x, a: float, b: float):
    import numpy as np

    t = np.clip((x - a) / (b - a), 0, 1)
    return t * t * (3 - 2 * t)


def _lift(near, picture):
    """每一級明度要加減多少，才會和圖片的明暗分布一致。只看中間 2% 到 98%，接近白色的地方不動，燈光才不會變髒。"""
    import numpy as np

    x = np.linspace(0, 1, 1024)
    points = np.array([0.02, 0.1, 0.25, 0.4, 0.55, 0.7, 0.85, 0.95, 0.98])
    source, target = np.quantile(near, points), np.quantile(picture, points)
    kernel = np.exp(-0.5 * (np.arange(-240, 241) / 80) ** 2)
    add = np.convolve(np.pad(np.interp(x, source, target - source), 240, "edge"), kernel / kernel.sum(), "valid") * (1 - _ease(x, 0.72, 0.95))
    return (np.maximum.accumulate(np.clip(x + add, 0, 1)) - x).astype(np.float32)


def match_look(frames, first: bool, last: bool):
    """固定首圖或尾圖時，模型自己畫的部分反差和銳利度會比圖片高，交界看得出跳一下。
    用緊鄰圖片的三格和圖片比較，算出差多少，再把中間整段拉回來；兩端都有圖時逐格過渡。只改明度，顏色按比例收斂。"""
    import numpy as np

    n = len(frames)
    if n < 16 or not (first or last):
        return frames
    luma = np.array(LUMA, np.float32)
    held, fixes = (n - 4 if last else n), []  # 最後一格潛空間解出四格，都是尾圖
    for used, near, picture in ((first, frames[1:4], frames[0]), (last, frames[held - 4:held - 1], frames[-1])):
        if not used:
            continue
        near_y, picture_y = near @ luma, picture @ luma
        add = _lift(near_y, picture_y)
        toned = near_y + add[(near_y * 1023).astype(np.int32)]
        fine = np.mean([np.square(y - _soft(y)).mean() for y in toned])
        detail = float(np.clip(np.sqrt(np.square(picture_y - _soft(picture_y)).mean() / max(fine, 1e-9)), 0.7, 1))
        color = float(np.clip((picture - picture_y[..., None]).std() / max(float((near - near_y[..., None]).std()), 1e-6), 0.7, 1))
        fixes.append((add, detail, color))
    start, out = (1 if first else 0), frames.copy()

    def fix(i: int) -> None:
        w = (i - start) / max(1, held - 1 - start)
        add, detail, color = (a * (1 - w) + b * w for a, b in zip(fixes[0], fixes[-1]))
        frame = frames[i]
        y = frame @ luma
        bright = _ease(y, 0.72, 0.95)
        t = y + add[(y * 1023).astype(np.int32)]
        soft = _soft(t)
        t = soft + (t - soft) * (detail + (1 - detail) * bright)
        fixed = np.clip(t[..., None] + (frame - y[..., None]) * (color + (1 - color) * bright)[..., None], 0, 1)
        out[i] = (fixed + frame) / 2 if last and i == held - 1 else fixed  # 這一格解碼時已經混進尾圖，只修一半

    from concurrent.futures import ThreadPoolExecutor

    with ThreadPoolExecutor(min(12, os.cpu_count() or 4)) as pool:  # 放大後的片有一百多格大圖，單執行緒要好幾分鐘
        list(pool.map(fix, range(start, held)))
    return out


class StudioMatchLook:
    CATEGORY = "MAGI-2 Studio"
    RETURN_TYPES = ("IMAGE",)
    FUNCTION = "apply"

    @classmethod
    def INPUT_TYPES(cls):
        return {"required": {"images": ("IMAGE",), "first": ("BOOLEAN", {"default": True}), "last": ("BOOLEAN", {"default": False})}}

    def apply(self, images, first, last):
        import numpy as np
        import torch

        frames = images.cpu().float().clamp(0, 1).numpy().astype(np.float32)
        return (torch.from_numpy(match_look(frames, first, last)),)


def spare_ram() -> None:
    """把上一支片用過、已經沒有內容的鎖定記憶體還給系統。不還的話，每出一支就少留約 10 GB 的模型在記憶體裡，每一步多讀十幾秒硬碟。"""
    import ctypes
    import gc

    import psutil
    import torch

    before = psutil.virtual_memory().available
    gc.collect()
    if hasattr(torch._C, "_host_emptyCache"):
        torch._C._host_emptyCache()
    try:
        ctypes.CDLL("libc.so.6").malloc_trim(0)
    except OSError:
        pass
    print(f"[studio] 收回記憶體 {(psutil.virtual_memory().available - before) / 2**30:.1f} GB", flush=True)


class StudioSampler:
    """原本的 MAGI2Sampler，加上固定首圖和尾圖的做法。兩者都沒有時完全等於原節點。"""

    CATEGORY = "MAGI-2 Studio"
    RETURN_TYPES = ("MAGI2_SAMPLES", "STRING")
    FUNCTION = "sample"

    @classmethod
    def INPUT_TYPES(cls):
        import nodes

        return nodes.NODE_CLASS_MAPPINGS["MAGI2Sampler"].INPUT_TYPES()

    def sample(self, **kwargs):
        import nodes

        run, latent = nodes.NODE_CLASS_MAPPINGS["MAGI2Sampler"]().sample, kwargs["latent_image"]
        spare_ram()
        last, first = latent.get("studio_last"), latent.get("first_frame") is not None
        seconds, fps = float(latent["seconds"]), float(latent["fps"])
        if last is None and not first or not seconds:
            return run(**kwargs)
        grid = (_backend("native.sampling").latent_lengths(seconds, fps, 4)[0], latent["height"] // 16, latent["width"] // 16)
        with held_ends(grid, first, last, HELD_BLUR, HELD_EULER, int(kwargs["seed"])):
            return run(**kwargs)


class StudioTidyEnd:
    CATEGORY = "MAGI-2 Studio"
    RETURN_TYPES = ("IMAGE", "AUDIO", "FLOAT")
    FUNCTION = "apply"

    @classmethod
    def INPUT_TYPES(cls):
        return {"required": {"images": ("IMAGE",), "audio": ("AUDIO",), "fps": ("FLOAT", {"default": 12.5, "forceInput": True}), "keep_end": ("BOOLEAN", {"default": False})}}

    def apply(self, images, audio, fps, keep_end):
        from .tidy import frames_to_keep

        small = (images[:, ::8, ::8].mean(-1) * 255).cpu().numpy()
        keep, new_fps = frames_to_keep(small, fps, keep_end)
        if len(keep) == len(images):
            return (images, audio, fps)
        print(f"[studio] 收尾：{len(images)} 格留 {len(keep)} 格，每秒 {fps:g} 變 {new_fps:g} 格", flush=True)
        sound = audio["waveform"][..., :round(len(keep) / new_fps * audio["sample_rate"])].contiguous()
        return (images[keep], {"waveform": sound, "sample_rate": audio["sample_rate"]}, new_fps)


class StudioKeepClip:
    """把解碼前的成片存成小檔案（試片約 1 MB），之後要放大就不必重新出片。"""

    CATEGORY = "MAGI-2 Studio"
    RETURN_TYPES = ()
    FUNCTION = "apply"
    OUTPUT_NODE = True

    @classmethod
    def INPUT_TYPES(cls):
        return {"required": {"samples": ("MAGI2_SAMPLES",), "clip_index": ("INT", {"default": 0, "min": 0, "max": 15}), "filename_prefix": ("STRING", {"default": "studio/clip"})}}

    def apply(self, samples, clip_index, filename_prefix):
        from pathlib import Path

        import folder_paths
        import torch

        video, audio = (samples.get("video_lats") or [samples["video_lat"]]), (samples.get("audio_lats") or [samples["audio_lat"]])
        path = Path(folder_paths.get_output_directory()) / f"{filename_prefix}.pt"
        path.parent.mkdir(parents=True, exist_ok=True)
        torch.save({"video": video[clip_index].detach().cpu().half().clone(), "audio": audio[clip_index].detach().cpu().float().clone(), "fps": float(samples["fps"]),
                    "width": int(samples["width"]), "height": int(samples["height"]), "model_path": str(samples["model_path"]), "code_dir": str(samples["code_dir"])}, path)
        return {"ui": {"clip": [{"filename": path.name, "subfolder": str(Path(filename_prefix).parent), "type": "output"}]}}


class StudioOpenClip:
    CATEGORY = "MAGI-2 Studio"
    RETURN_TYPES = ("MAGI2_SAMPLES", "MAGI2_COND")
    FUNCTION = "apply"

    @classmethod
    def INPUT_TYPES(cls):
        return {"required": {"path": ("STRING", {"default": ""}), "prompt": ("STRING", {"default": "", "multiline": True}), "room_gb": ("FLOAT", {"default": 30.0, "min": 0.0, "max": 1000.0})}}

    def apply(self, path, prompt, room_gb):
        from pathlib import Path

        import psutil
        import torch

        d = torch.load(path, map_location="cpu", weights_only=True)
        if psutil.virtual_memory().available < room_gb * 2**30:  # 放大模型和它的中間結果放不下時，先讓影片模型讓位
            _backend("kept_ram").drop()
            spare_ram()
        video = d["video"].float()
        samples = {"video_lat": video, "audio_lat": d["audio"], "video_lats": [video], "audio_lats": [d["audio"]], "batch_size": 1, "fps": d["fps"], "width": d["width"], "height": d["height"],
                   "model_path": Path(d["model_path"]), "code_dir": Path(d["code_dir"]), "recommended_tile_size": 0}
        return (samples, {"text": None, "texts": [None], "prompt": prompt, "prompts": [prompt]})  # 放大模型會自己重讀提示詞


class StudioPreload:
    CATEGORY = "MAGI-2 Studio"
    RETURN_TYPES = ()
    FUNCTION = "apply"
    OUTPUT_NODE = True

    @classmethod
    def INPUT_TYPES(cls):
        return {"required": {"model": ("MAGI2_MODEL",)}}

    @classmethod
    def IS_CHANGED(cls, **_):
        return float("nan")  # 每次都要確認模型還在不在記憶體，不能用上次的結果

    def apply(self, model):
        from . import preload

        return {"ui": {"preload": [dict(preload.load(_module, model))]}}


def _routes() -> None:
    from aiohttp import web
    from server import PromptServer

    from . import preload

    @PromptServer.instance.routes.get("/studio/preload")
    async def state(_request):
        return web.json_response(preload.STATE)


try:
    _routes()
except ImportError:  # 單獨測試這個檔案時沒有 ComfyUI
    pass

NODE_CLASS_MAPPINGS = {"StudioLastFrame": StudioLastFrame, "StudioSampler": StudioSampler, "StudioMatchLook": StudioMatchLook, "StudioPreload": StudioPreload, "StudioTidyEnd": StudioTidyEnd, "StudioKeepClip": StudioKeepClip, "StudioOpenClip": StudioOpenClip}
