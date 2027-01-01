"""聲畫台的小節點：尾圖（實驗），以及首尾圖的反差修正。

MAGI-2 的開源節點只會固定首圖。這裡不改它的原始碼，而是在取樣時包住 Sequence.forward：
每一步都把最後一格潛空間換成乾淨的尾圖、時間設為 0，再把該格的速度改寫成「剛好走到尾圖」。
"""
from __future__ import annotations

import sys
from contextlib import contextmanager


def _module(suffix: str):
    for name, mod in list(sys.modules.items()):
        if mod is not None and name.endswith(suffix) and "MAGI" in name.upper():
            return mod
    raise RuntimeError("找不到 MAGI-2 節點，請先執行安裝那一格")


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
def held_last(latent):
    import torch

    cls = _module(".backend.native.sequence").Sequence
    original = cls.forward

    def forward(self, model, video, video_t, audio, *args, **kwargs):
        last = latent.to(video)
        t = float(video_t[-1])
        mine, times = torch.cat([video[:, :-1], last], dim=1), video_t.clone()
        times[-1] = 0
        v, a = original(self, model, mine, times, audio, *args, **kwargs)
        v = v.clone()
        v[:, -1:] = (video[:, -1:] - last) / max(t, 1e-4)
        return v, a

    cls.forward = forward
    try:
        yield
    finally:
        cls.forward = original


class StudioLastFrame:
    CATEGORY = "MAGI-2 Studio"
    RETURN_TYPES = ("MAGI2_LATENT",)
    FUNCTION = "apply"

    @classmethod
    def INPUT_TYPES(cls):
        return {"required": {"latent": ("MAGI2_LATENT",), "image": ("IMAGE",)}}

    def apply(self, latent, image):
        return ({**latent, "studio_last": encode_last(image, latent["width"], latent["height"])},)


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
    for i in range(start, held):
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


class StudioSampler:
    """原本的 MAGI2Sampler，加上尾圖。沒有尾圖時完全等於原節點。"""

    CATEGORY = "MAGI-2 Studio"
    RETURN_TYPES = ("MAGI2_SAMPLES", "STRING")
    FUNCTION = "sample"

    @classmethod
    def INPUT_TYPES(cls):
        import nodes

        return nodes.NODE_CLASS_MAPPINGS["MAGI2Sampler"].INPUT_TYPES()

    def sample(self, **kwargs):
        import nodes

        run = nodes.NODE_CLASS_MAPPINGS["MAGI2Sampler"]().sample
        last = kwargs["latent_image"].get("studio_last")
        if last is None:
            return run(**kwargs)
        with held_last(last):
            return run(**kwargs)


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

NODE_CLASS_MAPPINGS = {"StudioLastFrame": StudioLastFrame, "StudioSampler": StudioSampler, "StudioMatchLook": StudioMatchLook, "StudioPreload": StudioPreload}
