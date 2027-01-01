# 聲畫台：MAGI-2 的 Colab 工作台

用自己的 Google Colab 跑 [MAGI-2](https://huggingface.co/sand-ai/MAGI-2)，從一句話到有聲音的影片，全部在一個中文網頁裡完成。

MAGI-2 一次生成畫面和立體聲，所以聲畫台的中心是一條聲畫時間軸：每段畫面、對白、音效、環境聲和音樂都排在同一把時間尺上，拖動時間軸就是在改提示詞。

> **僅限非商業用途。** MAGI-2 採 MAGI Model Community License，模型和生成的影片都不能用於商業。詳見[授權與來源](#授權與來源)。

## 開始使用

1. 在 Colab 開啟 [`MAGI-2_聲畫台.ipynb`](https://colab.research.google.com/github/Openclaw-Metis/MAGI-2-Colab/blob/main/MAGI-2_%E8%81%B2%E7%95%AB%E5%8F%B0.ipynb)。
2. 「執行階段 → 變更執行階段類型」選 **G4**，或 **A100 加大量 RAM**。只有 L4 時也能跑，要在 ① 勾選 `ALLOW_SLOW`。
3. 依序執行 ① 檢查與安裝、② 下載模型、③ 啟動，再點出現的「打開聲畫台」。

每次開機都要重新下載約 167 GB。左側「🔑 密鑰」新增唯讀的 `HF_TOKEN`，下載比較不會被限速。

## 功能

| 功能 | 說明 |
|---|---|
| 純文字出片 | 只寫提示詞 |
| 首圖 | 從你的圖片開始動 |
| 尾圖（實驗） | 影片結束在你的圖片。模型原本沒有這個功能，結果不穩定，建議多試幾個種子 |
| 首尾圖修正 | 放了首圖或尾圖，模型畫的部分反差和銳利度會偏高，出片後自動拉回和圖片一致 |
| 參考素材 | 圖片、影片、聲音都可以，每個素材指定用途，提示詞裡寫 `@圖片1` |
| 自備聲音 | 保留你的配音或音樂，畫面配合它生成 |
| 素材分析 | 寫提示詞前，助手先看過圖片和影片、聽過聲音。看到和聽到的內容會列出來，改過再寫 |
| 提示詞助手 | 進階、基本、檢查、修片四種用法，看得到你放的圖和成片影格 |
| 標記與修片 | 在成片上標出哪一秒有什麼問題，助手修好後新舊並排給你選 |
| 先看一格 | 先生成一張靜態畫面，確認構圖和風格 |
| 逐步顯影 | 每走完一步更新會動的預覽，可以提早取消 |

提示詞助手不用金鑰，也不另外下載模型：它直接使用 MAGI-2 的文字編碼器，那個檔案本來就是完整的 Qwen3.5-27B。只有聽聲音時會另外載入 Whisper（約 1.6 GB）。

## 實測

**目前是測試版。** 主要功能在 Colab 的 L4 上跑過；G4 和 A100 加大量 RAM 還沒有實測，下面的建議是照模型大小推算的。拿到機器後會補上實測數字。

| 項目 | L4（22.5 GB 顯示記憶體、53 GB 記憶體） |
|---|---|
| 安裝 | 約 1 分鐘 |
| 下載 | 167 GB，匿名約 13 分鐘 |
| 下載後硬碟剩餘 | 約 80 GB |
| 5 秒有聲試片，640×352 或直式 352×640、12.5 格、8 步 | 約 45 分鐘，顯示記憶體峰值 13.7 GB |
| 直式，參考圖加自備聲音 | 人物像參考圖，開口的時間對上聲音裡的台詞，聲音原樣保留 |
| 助手寫一次進階提示詞 | 約 2 到 3 分鐘，顯示記憶體峰值 18 GB |

L4 慢，是因為記憶體裝不下整個模型，每一步都要從硬碟重讀約 100 GB。G4（96 GB 顯示記憶體、約 176 GB 記憶體）和 A100 加大量 RAM 裝得下，照理不需要重讀。

首圖加尾圖測過一組，兩張圖取自同一支片：修正前中段的銳利度是圖片的兩倍多、反差高約三成。修正後反差貼近圖片，銳利度降約三成，交界處的跳動少約三成，還看得出來。

還沒測過：先看一格、影片和聲音當參考素材、兩張不相干的圖當首尾圖、試片以外的尺寸、超過 5 秒的片長、25 格、16 步、一次出多支、存到 Google 雲端硬碟。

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
| `app/writer.py` | 提示詞助手的推論程序 |
| `app/assistant.py` | 助手的規則與輸出格式 |
| `app/comfy_node/` | 尾圖、首尾圖反差修正的節點 |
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
