"""提示詞助手的推論程序：沿用 MAGI-2 已下載的 Qwen3.5-27B 文字編碼器，不另外下載語言模型。

文字編碼器檔案其實是完整的 Qwen3.5-27B（含視覺塔與 lm_head），節點只用到倒數第三層特徵。
這裡把同一個檔案整顆放上顯示卡並接回 lm_head，就能看圖、看影格、寫提示詞。
獨立成一個程序，是為了在出片途中也能改稿，並且隨時可以整個卸載，把顯示記憶體還給影片模型。
"""
from __future__ import annotations

import gc
import importlib
import importlib.util
import json
import os
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

COMFY = Path(os.environ.get("COMFY_DIR", "/content/ComfyUI"))
NODES = COMFY / "custom_nodes" / "MAGI-2-ComfyUI"
WEIGHTS = COMFY / "models" / "text_encoders" / "qwen3.5_27b_w4a8_int.safetensors"
TOKENIZER = COMFY / "models" / "text_encoders" / "Qwen3.5-27B"
PORT = int(os.environ.get("WRITER_PORT", "8191"))
EARS = "openai/whisper-large-v3-turbo"  # 1.6 GB，第一次聽聲音時才下載


def backend_module(name: str):
    """節點資料夾名稱含連字號，不能直接 import，所以替它的 backend 套件掛一個別名。"""
    alias = "magi2_node_backend"
    if alias not in sys.modules:
        spec = importlib.util.spec_from_file_location(
            alias, NODES / "backend" / "__init__.py", submodule_search_locations=[str(NODES / "backend")])
        module = importlib.util.module_from_spec(spec)
        sys.modules[alias] = module
        spec.loader.exec_module(module)
    return importlib.import_module(f"{alias}.{name}")


def speed_up_norms() -> None:
    """逐字生成時瓶頸在 CPU 發送小運算。RMSNorm 原本拆成六個運算、每個字呼叫兩百多次，換成單一核心。"""
    import torch
    from transformers.models.qwen3_5 import modeling_qwen3_5 as qwen

    def forward(self, x):
        return torch.nn.functional.rms_norm(x.float(), x.shape[-1:], 1.0 + self.weight.float(), self.eps).to(x.dtype)

    if hasattr(qwen, "Qwen3_5RMSNorm"):
        qwen.Qwen3_5RMSNorm.forward = forward


def copy_ahead(history: list, gram: int = 4, size: int = 20) -> list:
    """最後幾個字如果在前文出現過，就猜接下來也一樣。"""
    tail = history[-gram:]
    for i in range(len(history) - gram - 1, gram - 1, -1):
        if history[i - 1] == tail[-1] and history[i - gram:i] == tail:
            return history[i:i + size] if len(history) - i >= 3 else []
    return []


def snapshot(cache) -> list:
    """線性注意力層的狀態會累積，不能像一般快取那樣裁掉尾巴，所以先留一份。"""
    return [({k: v.clone() for k, v in layer.conv_states.items()}, {k: v.clone() for k, v in layer.recurrent_states.items()})
            if hasattr(layer, "recurrent_states") else layer.keys.shape[-2] for layer in cache.layers]


def restore(cache, saved: list) -> None:
    for layer, old in zip(cache.layers, saved):
        if isinstance(old, int):
            layer.keys, layer.values = layer.keys[..., :old, :], layer.values[..., :old, :]
        else:
            layer.conv_states, layer.recurrent_states = old


class Writer:
    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.encoder = None
        self.head = None
        self.stop = threading.Event()
        self.state = "unloaded"

    def load(self) -> None:
        if self.encoder is not None:
            return
        import torch

        self.state = "loading"
        try:
            t0 = time.time()
            speed_up_norms()
            qwen = backend_module("qwen_w4a8")
            enc = qwen.W4A8JointTextEncoder(WEIGHTS, TOKENIZER, "cuda", stream_layers=False)
            enc._load_submodule_keys(enc.model.visual, "model.visual.", enc._vis_other_keys, "vis_other")
            for i, block in enumerate(enc.model.visual.blocks):
                enc._load_submodule_keys(block, f"model.visual.blocks.{i}.", enc._vis_block_keys.get(i, []), 1000 + i)
            self.head = enc.reader.read_tensor("lm_head.weight", "cuda").to(torch.bfloat16)
            self.encoder = enc
            self.state = "ready"
            print(f"[writer] 載入 {time.time() - t0:.1f}s，顯示記憶體 {torch.cuda.memory_allocated() / 2**30:.1f} GiB", flush=True)
        except BaseException:
            self.encoder = self.head = None
            self.state = "unloaded"
            gc.collect()
            torch.cuda.empty_cache()
            raise

    def unload(self) -> None:
        with self.lock:
            if self.encoder is None:
                return
            import torch

            self.encoder.close()
            self.encoder = self.head = None
            gc.collect()
            torch.cuda.empty_cache()
            self.state = "unloaded"

    def listen(self, path: str, gpu: bool) -> list[dict]:
        """自備聲音和聲音參考：聽出說了什麼、在第幾秒。用完就放掉，不長駐記憶體。"""
        import subprocess

        import numpy as np
        import torch
        from transformers import WhisperForConditionalGeneration, WhisperProcessor

        pcm = subprocess.run(["ffmpeg", "-loglevel", "error", "-t", "30", "-i", path, "-ac", "1", "-ar", "16000", "-f", "f32le", "-"], capture_output=True).stdout
        where, kind = ("cuda", torch.float16) if gpu else ("cpu", torch.float32)
        proc = WhisperProcessor.from_pretrained(EARS)
        ears = WhisperForConditionalGeneration.from_pretrained(EARS, dtype=kind).to(where)
        wave = proc(np.frombuffer(pcm, np.float32).copy(), sampling_rate=16000, return_tensors="pt", return_attention_mask=True)

        def hear(**more):
            out = []
            heard = ears.generate(input_features=wave["input_features"].to(where, kind), attention_mask=wave["attention_mask"].to(where),
                                  return_timestamps=True, return_token_timestamps=True, return_segments=True, **more)
            for part in heard["segments"][0]:
                text = proc.decode(part["tokens"], skip_special_tokens=True).strip()
                if any(c.isalnum() for c in text):  # 沒人說話時常只吐出標點
                    at = [float(t) for t in part["token_timestamps"]]  # 頭尾是段落標記，中間才是字
                    out.append({"a": at[1] if len(at) > 2 else float(part["start"]), "b": (at[-2] if len(at) > 2 else float(part["end"])) + 0.1, "text": text})
            return out

        said = hear()
        if any("\u4e00" <= c <= "\u9fff" for s in said for c in s["text"]):
            # 預設常寫成簡體，給繁體開頭再聽一次。確定有人說中文才這樣做，因為沒人說話時提示會引出幻聽
            said = hear(prompt_ids=proc.get_prompt_ids("以下是繁體中文的對話。", return_tensors="pt").to(where)) or said
        del ears
        gc.collect()
        torch.cuda.empty_cache()
        return said

    def generate(self, messages, max_new=2200, temperature=0.6, top_p=0.9, seed=0, lookup=True):
        """逐段產出文字。content 可以是字串，或 [{type:image,path} | {type:text,text}] 清單。"""
        import torch

        with self.lock:
            self.stop.clear()
            self.load()
            self.state = "writing"
            try:
                with torch.inference_mode():
                    yield from self._run(torch, messages, max_new, temperature, top_p, seed, lookup)
            finally:
                self.state = "ready" if self.encoder is not None else "unloaded"
                torch.cuda.empty_cache()

    def _run(self, torch, messages, max_new, temperature, top_p, seed, lookup):
        from PIL import Image

        enc, model, proc = self.encoder, self.encoder.model, self.encoder.processor
        chat = []
        for m in messages:
            source = [{"type": "text", "text": m["content"]}] if isinstance(m["content"], str) else m["content"]
            parts = []
            for p in source:
                if p["type"] == "image":
                    img = Image.open(p["path"]).convert("RGB")
                    img.thumbnail((768, 768))
                    parts.append({"type": "image", "image": img})
                else:
                    parts.append({"type": "text", "text": p["text"]})
            chat.append({"role": m["role"], "content": parts})
        inputs = proc.apply_chat_template(chat, tokenize=True, add_generation_prompt=True, return_dict=True,
                                          return_tensors="pt", enable_thinking=False)
        inputs = {k: (v if k.startswith("pixel_values") else v.to("cuda"))
                  for k, v in inputs.items() if isinstance(v, torch.Tensor)}
        helper = object.__new__(enc._JointTextEncoder)
        helper.model, helper.device = model, enc.device
        embeds, pos = enc._JointTextEncoder._embed(helper, inputs)
        if pos is None:  # 沒有附圖時，三個軸的位置都一樣
            pos = torch.arange(embeds.shape[1], device="cuda").expand(3, 1, -1)
        tok = proc.tokenizer
        ends = {tok.convert_tokens_to_ids("<|im_end|>"), tok.eos_token_id}
        rng = torch.Generator("cuda").manual_seed(seed or int(time.time()))
        t0 = time.time()
        out = model(inputs_embeds=embeds, position_ids=pos, attention_mask=inputs["attention_mask"], use_cache=True)
        cache, next_pos = out.cache, int(pos.max()) + 1
        made, shown, t1, calls = [], "", time.time(), 0
        history = inputs["input_ids"][0].tolist()

        def advance(tokens):
            """把 tokens 接到快取後面，回傳每個位置的輸出向量。"""
            nonlocal next_pos, calls
            at = torch.arange(next_pos, next_pos + len(tokens), device="cuda").expand(3, 1, -1)
            got = model(inputs_embeds=model.language_model.embed_tokens(torch.tensor([tokens], device="cuda")), position_ids=at,
                        cache=cache, use_cache=True)
            next_pos, calls = next_pos + len(tokens), calls + 1
            return got.last_hidden_state[0]

        def choose(hidden):
            logits = torch.nn.functional.linear(hidden[None], self.head).float()[0]
            if temperature <= 0:
                return int(logits.argmax())
            probs, order = torch.softmax(logits / temperature, -1).topk(64)
            keep = probs.cumsum(-1) - probs < top_p
            return int(order[torch.multinomial(probs * keep, 1, generator=rng)])

        token = choose(out.last_hidden_state[0, -1])
        while token not in ends and len(made) < max_new and not self.stop.is_set():
            made.append(token)
            history.append(token)
            draft = copy_ahead(history) if lookup else []
            if not draft:
                token = choose(advance([token])[-1])
            else:  # 修稿時大半文字和原稿相同：一次驗證一串，猜錯才退回
                saved, was = snapshot(cache), next_pos
                hidden, right = advance([token, *draft]), 0
                while True:
                    following = choose(hidden[right])
                    if right == len(draft) or following != draft[right] or following in ends:
                        break
                    right += 1
                if right < len(draft):
                    restore(cache, saved)
                    next_pos = was
                    advance([token, *draft[:right]])
                made += draft[:right]
                history += draft[:right]
                token = following
            text = tok.decode(made)
            if not text.endswith("\ufffd") and len(text) > len(shown):  # 一個中文字可能跨兩三個 token，湊齊才送出
                yield text[len(shown):]
                shown = text
        spent = max(1e-6, time.time() - t1)
        print(f"[writer] 輸入 {inputs['input_ids'].shape[1]} tokens（{t1 - t0:.1f}s），輸出 {len(made)} tokens，"
              f"{len(made) / spent:.1f} tok/s（{calls} 次運算），峰值 {torch.cuda.max_memory_allocated() / 2**30:.1f} GiB", flush=True)


WRITER = Writer()


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args) -> None:
        pass

    def _json(self, data, code=200) -> None:
        body = json.dumps(data, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:
        self._json({"state": WRITER.state})

    def do_POST(self) -> None:
        data = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
        if self.path == "/unload":
            WRITER.stop.set()
            WRITER.unload()
            return self._json({"ok": True})
        if self.path == "/stop":
            WRITER.stop.set()
            return self._json({"ok": True})
        if self.path == "/listen":
            try:
                return self._json({"segments": WRITER.listen(data["path"], bool(data.get("gpu")))})
            except Exception as exc:
                return self._json({"error": f"{type(exc).__name__}: {exc}"})
        if self.path != "/generate":
            return self._json({"error": "not found"}, 404)
        self.send_response(200)
        self.send_header("Content-Type", "application/x-ndjson; charset=utf-8")
        self.end_headers()  # HTTP/1.0：連線關閉就是結尾
        pieces = WRITER.generate(data["messages"], int(data.get("max_new", 2200)), float(data.get("temperature", 0.6)),
                                 float(data.get("top_p", 0.9)), int(data.get("seed", 0)), bool(data.get("lookup", True)))
        try:
            for piece in pieces:
                self.wfile.write((json.dumps({"t": piece}, ensure_ascii=False) + "\n").encode())
                self.wfile.flush()
            self.wfile.write(b'{"done": true}\n')
        except (BrokenPipeError, ConnectionResetError):
            WRITER.stop.set()
        except Exception as exc:
            import traceback

            traceback.print_exc()
            self.wfile.write((json.dumps({"error": f"{type(exc).__name__}: {exc}"}, ensure_ascii=False) + "\n").encode())
        finally:
            pieces.close()  # 使用者中途關頁時也要放掉鎖


if __name__ == "__main__":
    sys.path.insert(0, str(COMFY))
    print(f"[writer] 127.0.0.1:{PORT}", flush=True)
    ThreadingHTTPServer(("127.0.0.1", PORT), Handler).serve_forever()
