# 聲畫台：MAGI-2 的 Colab 工作台

用自己的 Google Colab 跑 [MAGI-2](https://huggingface.co/sand-ai/MAGI-2)，從一句話到有聲音的影片，全部在一個中文網頁裡完成。

MAGI-2 一次生成畫面和立體聲，所以聲畫台的中心是一條聲畫時間軸：每段畫面、對白、音效、環境聲和音樂都排在同一把時間尺上，拖動時間軸就是在改提示詞。

> **僅限非商業用途。** MAGI-2 採 MAGI Model Community License，模型和生成的影片都不能用於商業。詳見[授權與來源](#授權與來源)。

## 開始使用

1. 在 Colab 開啟 [`MAGI-2_聲畫台.ipynb`](https://colab.research.google.com/github/Openclaw-Metis/MAGI-2-Colab/blob/main/MAGI-2_%E8%81%B2%E7%95%AB%E5%8F%B0.ipynb)。
2. 「執行階段 → 變更執行階段類型」選 **G4**，或 **A100 加大量 RAM**。標準記憶體的 A100 和 L4 也能跑，要在 ① 勾選 `ALLOW_SLOW`，時間見[實測](#實測)。
3. 依序執行 ① 檢查與安裝、② 下載模型、③ 把模型讀進記憶體（可以跳過）、④ 啟動，再點出現的「打開聲畫台」。

每次開機都要重新下載約 167 GB。左側「🔑 密鑰」新增唯讀的 `HF_TOKEN`，下載比較不會被限速。

## 功能

| 功能 | 說明 |
|---|---|
| 純文字出片 | 只寫提示詞 |
| 首圖 | 從你的圖片開始動 |
| 尾圖（實驗） | 影片結束在你的圖片。模型原本沒有這個功能，結果不穩定，建議多試幾個種子 |
| 一次多版 | 同一份提示詞換種子，一次最多 4 版，時間只比 1 版多一點 |
| 參考素材 | 圖片、影片、聲音都可以，每個素材指定用途，提示詞裡寫 `@圖片1` |
| 自備聲音 | 保留你的配音或音樂，畫面配合它生成 |
| 素材分析 | 寫提示詞前，助手先看過圖片和影片、聽過聲音。看到和聽到的內容會列出來，改過再寫 |
| 提示詞助手 | 進階、基本、檢查、修片四種用法，看得到你放的圖和成片影格 |
| 標記與修片 | 在成片上標出哪一秒有什麼問題，助手修好後新舊並排給你選 |
| 先看一格 | 先生成一張靜態畫面，確認構圖和風格 |
| 逐步顯影 | 每走完一步更新會動的預覽，可以提早取消 |

提示詞助手不用金鑰，也不另外下載模型：它直接使用 MAGI-2 的文字編碼器，那個檔案本來就是完整的 Qwen3.5-27B。只有聽聲音時會另外載入 Whisper（約 1.6 GB）。

## 實測

**目前是測試版。** 在 Colab 的 A100（標準記憶體）和 L4 上跑過。G4 和 A100 加大量 RAM 還沒有實測，拿到機器後會補上。

| 項目 | A100，40 GB 顯示記憶體、83 GB 記憶體 | L4，22.5 GB 顯示記憶體、53 GB 記憶體 |
|---|---|---|
| ① 安裝 | 41 秒 | 約 1 分鐘 |
| ② 下載 167 GB（匿名） | 9.4 分鐘 | 約 13 分鐘 |
| ③ 讀進記憶體 | 約 3 分 20 秒，放 70 GB | 記憶體不夠，會自動跳過 |
| 5 秒試片，一次 1 版 | 約 21 分鐘 | 約 45 分鐘 |
| 5 秒試片，一次 4 版 | 約 28 分鐘，平均一版 7 分鐘 | 沒測 |
| 助手寫一次進階提示詞 | 約 2 分 20 秒 | 約 2 到 3 分鐘 |

試片是 640×352 或直式 352×640、12.5 格、8 步。

**為什麼慢：** 模型有 137 GB，這兩種機器的記憶體都裝不下，每一步都要從硬碟重讀 40 到 90 GB，而 Colab 的硬碟每秒只讀得到約 0.37 GB。顯示卡大半時間在等。所以：

- **一次出 4 版最划算。** 模型每一步只讀一次，4 版一起走，只比 1 版多花約三成時間。
- **加長或放大的代價也小，**<<LONG>>
- **整個模型裝得下的機器照理快很多。** G4 是 96 GB 顯示記憶體、約 176 GB 記憶體，A100 加大量 RAM 也夠。

**首圖和尾圖：** 固定圖片後，模型畫的部分原本會越來越銳利、反差越來越高，交界看得出跳一下。實驗找到兩個原因：模型看到的圖太乾淨，以及八步快速取樣外推過頭。現在出片時給模型看的那一份圖加 15% 雜訊，畫面改用一階取樣；成片裡的圖仍是原圖。

| 5 秒試片的中段 | 銳利度 | 反差 | 首圖交界的跳動 |
|---|---|---|---|
| 圖片本身 | 168 到 217 | 49 到 52 | |
| 修正前 | 390 到 506 | 59 到 67 | 17.6 |
| 修正後，四版中的第一版 | 173 到 224 | 48 到 54 | 7.3 |

同一場景的兩張圖，四個種子四版都順利走到尾圖。<<UNREL>>

還沒測過：<<TODO>>。

## 提示詞格式

時間軸認得兩種寫法，其他文字可以自由寫：

```text
【畫面過程】
0.0–2.5 秒
阿伯雙手捧著白瓷碗，緩緩推向女孩。

2.5–5.0 秒
女孩抬起頭，雙手接過碗。

【聲音】
0.0–5.0 秒 環境｜雨打在鐵皮屋簷上
2.5–5.0 秒 對白｜阿伯：「趁熱吃。」
```

想用 GPT、Gemini 或 Grok 寫提示詞，可以把[這份 Agent 指示](examples/MAGI-2%E6%8F%90%E7%A4%BA%E8%A9%9EAgent%E6%8C%87%E7%A4%BA.md)貼進自訂助手，它會照聲畫台的格式寫稿、檢查和修片。內容依官方的 magi-skills 整理，還沒有在這三個服務上實測。

## 修改這個專案

| 位置 | 內容 |
|---|---|
| `app/server.py` | 網頁伺服器、排程、素材與作品 |
| `app/graph.py` | 把設定轉成 ComfyUI 工作流 |
| `app/machine.py` | 看機器有多少資源，決定模型放哪裡 |
| `app/launch.py` | 啟動和看管背景程序，筆記本的 ③ 和 ④ 共用 |
| `app/writer.py` | 提示詞助手的推論程序 |
| `app/assistant.py` | 助手的規則與輸出格式 |
| `app/comfy_node/` | 固定首尾圖、預先讀取模型的節點 |
| `tools/experiments/` | 找出首圖變硬成因的實驗節點，平常用不到 |
| `app/static/` | 網頁 |
| `notebook/` | 筆記本每一格的原始內容 |
| `tools/bench.py` | 依序出片並記錄時間和記憶體的實測腳本 |
| `tools/measure_look.py` | 量成片的銳利度、反差和跳動 |

改完執行 `python tools/build_notebook.py`，會把 `app/` 包進筆記本，產生單一檔案。模型版本和各元件的固定版本都集中在 `notebook/01_install.py` 開頭。

## 授權與來源

這個專案只包含操作介面和筆記本，不包含任何模型權重。執行時會從原作者的位置下載下列元件，各自依其授權：

| 元件 | 來源 | 授權 |
|---|---|---|
| MAGI-2 模型與 TurboVAED | [Sand.ai](https://github.com/SandAI-org/MAGI-2) | MAGI Model Community License v1.0，非商業 |
| ComfyUI 節點與 Per-Expert EntroPack 量化權重 | [alisson-anjos/MAGI-2-ComfyUI](https://github.com/alisson-anjos/MAGI-2-ComfyUI) | MAGI Model Community License v1.0，非商業 |
| 提示詞規則 | [SandAI-org/magi-skills](https://github.com/SandAI-org/magi-skills) | 原專案未標示授權，這裡只在執行時下載，不收錄內容 |
| ComfyUI | [Comfy-Org/ComfyUI](https://github.com/Comfy-Org/ComfyUI) | GPL-3.0 |
| EntroPack | [modelscope/entropack](https://github.com/modelscope/entropack) | Apache-2.0 |
| 聽聲音的 Whisper large-v3-turbo | [openai/whisper-large-v3-turbo](https://huggingface.co/openai/whisper-large-v3-turbo) | MIT |
| Qwen3.5-27B、Wan2.2 VAE、εar-VAE | Alibaba Cloud、Alibaba Wan Team、εar-VAE 作者 | Apache-2.0 |

MAGI model is released under the MAGI Model Community License Agreement. Copyright © 2026 SANDAI PTE. LIMITED.

尾圖的編碼方式參考了 [mamad8c/ComfyUI-MAGI2-Mamad](https://github.com/mamad8c/ComfyUI-MAGI2-Mamad) 說明文件裡的做法，程式是自行撰寫的。本專案與 Sand.ai 無關，也未獲其背書。
