"""實驗用：同一組雜訊一次出多支，每支用不同的固定首圖方式。modes 例：noise0.05,noise0.15,euler,free"""
import importlib
import sys
import torch

def _mod(suffix):  # 節點的模組要到第一次取樣才載入
    base = next(n for n, m in list(sys.modules.items()) if m is not None and n.endswith(".backend.pipeline") and "MAGI" in n.upper())
    return importlib.import_module(base.removesuffix(".backend.pipeline") + suffix)

class StudioExp:
    CATEGORY = "exp"; RETURN_TYPES = ("MAGI2_SAMPLES", "STRING"); FUNCTION = "sample"
    @classmethod
    def INPUT_TYPES(cls):
        import nodes
        t = nodes.NODE_CLASS_MAPPINGS["MAGI2Sampler"].INPUT_TYPES()
        return {**t, "required": {**t["required"], "modes": ("STRING", {"default": "free"})}}

    def sample(self, modes, **kw):
        import nodes
        modes = [m.strip() for m in modes.split(",")]; B = len(modes)
        seq, smp, uni = _mod(".backend.native.sequence"), _mod(".backend.native.sampling"), _mod(".backend.unipc_rf")
        o_tok, o_sin, o_noise, O = seq.tokens, seq.sinusoidal_embedding_1d, smp.sample_noise, uni.UniPC2
        st = {"tok": 0, "sin": 0, "sol": 0, "x": {}, "nv": 0, "eps": None}
        amount = lambda m: float(m[5:]) if m.startswith("noise") else 0.0
        seed0 = int(kw["seed"])

        def noise(shape, *, seed, stream, device):
            out = o_noise(shape, seed=seed0, stream=stream, device=device)
            if stream == "base_video":
                st["x"][st["nv"]] = out[0].clone(); st["nv"] += 1
                if st["eps"] is None:
                    st["eps"] = o_noise((1, shape[1], 1, *shape[3:]), seed=seed0 + 777, stream="base_video", device=device)[0]
            return out

        def tok(x):
            b = st["tok"] % B; st["tok"] += 1; m = modes[b]
            if m == "free":
                return o_tok(st["x"][b].to(x))
            s = amount(m)
            if s:
                x = torch.cat([(1 - s) * x[:, :1] + s * st["eps"].to(x), x[:, 1:]], dim=1)
            return o_tok(x)

        def sin(dim, t):
            hw = st["x"][0].shape[-1] * st["x"][0].shape[-2]
            b = st["sin"] % B; st["sin"] += 1; m = modes[b]; t = t.clone()
            assert float(t[0]) == 0 and float(t[hw]) > 0, "time layout"
            t[:hw] = t[hw] if m == "free" else amount(m)
            return o_sin(dim, t)

        class Solver(O):
            def __init__(s, *a, **k):
                super().__init__(*a, **k); s.b, s.kind = st["sol"] // 2, st["sol"] % 2; st["sol"] += 1
            def advance(s, x, v, t, t2):
                m = modes[s.b]
                if s.kind == 0 and m == "free":
                    st["x"][s.b] = super().advance(st["x"][s.b].to(x), v, t, t2); return st["x"][s.b]
                if s.kind == 0 and m == "euler":
                    return x - v * (t - t2).to(x)
                return super().advance(x, v, t, t2)

        pos = kw["positive"]; one = (pos.get("texts") or [pos["text"]])[0]; p = (pos.get("prompts") or [pos["prompt"]])[0]
        kw["positive"] = {**pos, "texts": [one] * B, "prompts": [p] * B}
        seq.tokens, seq.sinusoidal_embedding_1d, smp.sample_noise, uni.UniPC2 = tok, sin, noise, Solver
        try:
            out = nodes.NODE_CLASS_MAPPINGS["MAGI2Sampler"]().sample(**kw)
        finally:
            seq.tokens, seq.sinusoidal_embedding_1d, smp.sample_noise, uni.UniPC2 = o_tok, o_sin, o_noise, O
        print("[exp]", modes, {k: v for k, v in st.items() if isinstance(v, int)}, flush=True)
        return out

NODE_CLASS_MAPPINGS = {"StudioExp": StudioExp}
