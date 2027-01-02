"""組出提示詞助手的對話。規則本文讀自 SandAI-org/magi-skills，這裡只補上聲畫台需要的輸出格式。"""
from __future__ import annotations

import re
from pathlib import Path

DIVIDER = "===備註==="
REFS = "skills/magi2-prompt-guide-skill"

FORMAT = f"""你是 MAGI-2 的提示詞助手，在一個影片工作台裡工作。MAGI-2 會一次生成畫面和立體聲。
上面是 MAGI-2 官方提示詞指南，請照它的判斷標準做事。工作台另外規定輸出格式，因為時間軸會解析你的文字：

1. 只輸出提示詞本文，不要開場白、不要 Markdown 符號、不要程式碼框。
2. 章節標題用【】，依序只放需要的章節：{{sections}}
3. 【畫面過程】裡，每段先用獨立一行寫時間，格式固定為「0.0–2.5 秒」，下一行起寫內容。從 0.0 開始，首尾相接，最後一段結束在成片長度。
4. 【聲音】裡，一個聲音事件一行，格式固定為「0.0–5.0 秒 環境｜雨打在鐵皮屋簷上，持續、偏低」。種類只能是：環境、音效、對白、音樂。對白要寫出說話的人和引號裡的原句。沒有的種類不要列成「無」；要求安靜或無音樂時，在事件後面另起一行寫「無音樂」這類短句。
5. 使用者給的對白、歌詞、畫面文字原句照抄，不改寫、不翻譯、不增加。
6. 長度要配得上成片秒數：5 秒以內通常一到兩段，每段一個主要動作、一個主要運鏡。對白以每秒約四個中文字估算，說不完就縮短動作，不要改原句。
7. 片長超過 8 秒，或人物有轉身、走動、起身這類大動作時，【畫面過程】每一段提到人物，都用同一句簡短的外觀描述稱呼他，不要只寫「她」或「他」。這句描述由髮型、服裝顏色這類一眼認得出的特徵組成，只能取自使用者的想法、素材，或你在【主體與空間】寫下的設定。這樣人物在中段比較不會走樣。
8. 提示詞寫完後，另起一行輸出 {DIVIDER}，再用最多三行、每行一句，說明你補了哪些假設、還缺什麼，以及素材之間或素材和想法有衝突時你怎麼取捨。沒有就寫「無」。備註不會送進模型。
"""

SECTIONS = {
    "advanced": "【參考素材】【整體內容】【主體與空間】【攝影規劃】【畫面過程】【聲音】【全局畫面】【關鍵約束】",
    "basic": "【參考素材】【整體內容】【畫面過程】【聲音】【全局要求】。不得加入景別、角度、運鏡、焦點或切鏡，除非使用者自己寫了",
    "revise": "沿用原提示詞的章節",
}


def _context(data: dict) -> str:
    shape = {"wide": "16:9 橫式", "tall": "9:16 直式", "square": "1:1 方形"}[data.get("shape", "wide")]
    lines = [f"成片長度：{data.get('seconds', 5)} 秒，所有時間都不能超過它", f"畫幅：{shape}"]
    if data.get("first_frame"):
        lines.append("有指定首圖（第一張附圖）：第一格畫面就是它，從圖中看得到的狀態開始寫，不要重新設計人物和場景")
    if data.get("last_frame"):
        lines.append("有指定尾圖：影片要在最後自然走到那個畫面")
    if data.get("own_sound"):
        lines.append(f"使用者自備聲音，約 {data['own_sound'].get('duration', '?')} 秒，會原樣保留。畫面要配合它，【聲音】只描述聽得到什麼，不要新增其他聲音。音量起伏寫進事件的內容裡，不要自成一種聲音")
        if data["own_sound"].get("note"):
            lines.append(f"自備聲音的內容：{data['own_sound']['note']}")
        lines.append("【聲音】的時間要對上自備聲音裡說話和大聲的位置，畫面動作也要對準這些時間")
    for key, name in (("first_seen", "首圖"), ("last_seen", "尾圖")):
        if data.get(key):
            lines.append(f"{name}內容：" + data[key].replace("\n", "；"))
    for ref in data.get("references", []):
        lines.append(f"參考素材 {ref['tag']}：用途是{ref.get('role') or '未指定'}。{ref.get('note') or ''}")
        if ref.get("use"):
            lines.append(f"  只用這段素材的前 {ref['use']:g} 秒。後面的內容模型看不到，不要寫")
        if ref.get("seen"):
            lines.append("  素材內容：" + ref["seen"].replace("\n", "；"))
        if ref.get("sound"):
            lines.append("  這段影片的聲音也會給模型參考")
    if data.get("before"):
        lines.append("這支片緊接在上一支後面：首圖就是上一支的最後一格。從那個畫面繼續動，不要重演上一支的動作和台詞，人物外觀、場景、光線和聲音的質感都沿用。上一支的提示詞（只供對照）：" + data["before"].replace("\n", "；"))
    if data.get("references"):
        lines.append("提到參考素材時一律用上面的標籤原文（例如 @圖片1），不要發明不存在的標籤")
    else:
        lines.append("沒有參考素材，不要寫任何 @ 標籤")
    return "\n".join(lines)


QUOTED = re.compile(r"「([^「」]+)」|『([^『』]+)』|“([^“”]+)”|\"([^\"\n]+)\"")


def dropped_quotes(source: str, written: str) -> list[str]:
    """引號裡的台詞和畫面文字規定要照抄，助手偶爾會整句漏掉。標點和空白不算差別。"""
    bare = lambda s: re.sub(r"[\W_]+", "", s).lower()  # noqa: E731
    quotes = dict.fromkeys(next(filter(None, q)) for q in QUOTED.findall(source))
    return [q for q in quotes if bare(q) and bare(q) not in bare(written)]


ROLES = {"image": ["人物外觀", "場景", "物品", "畫風"], "video": ["動作", "運鏡", "人物外觀", "場景"]}


def look_messages(kind: str, label: str, frames: list[tuple[str, str]]) -> list[dict]:
    """寫提示詞之前先看素材。結果會給使用者看、可以改，再交給寫稿的那一步。"""
    motion = "動作：主體怎麼動，從哪裡到哪裡，快或慢。看不出來就寫看不出來\n運鏡：鏡頭怎麼動\n" if kind == "video" else ""
    system = ("你負責替影片製作整理素材。只寫畫面裡看得到的事實，不猜身分、職業、情緒原因或故事。用繁體中文（台灣用語），不要 Markdown。"
              "照下面的格式，每項一行，每行不超過 45 個字：\n主體：人數、外型、髮型、服裝與顏色，或物品的形狀與材質\n"
              f"{motion}場景：地點、前後景\n光線與構圖：光的方向和顏色、景別、畫面位置\n建議用途：從「{'、'.join(ROLES[kind])}」選一個")
    content = []
    for note, path in frames:
        content += [{"type": "text", "text": note + "："}, {"type": "image", "path": path}]
    content.append({"type": "text", "text": f"以上是素材「{label}」" + ("，依時間順序的影格。" if kind == "video" else "。") + "請整理。"})
    return [{"role": "system", "content": system}, {"role": "user", "content": content}]


def build_messages(data: dict, skill_dir: Path, images: list[tuple[str, str]]) -> list[dict]:
    """images：[(說明, 檔案路徑)]，助手看得到這些圖。"""
    root = skill_dir / REFS
    mode = data["mode"]
    files = {"advanced": ["SKILL.md", "references/advanced-structure.md", "references/creative-modes.md"],
             "basic": ["SKILL.md"], "revise": ["SKILL.md", "references/troubleshooting.md"],
             "review": ["SKILL.md", "references/troubleshooting.md"]}[mode]
    rules = "\n\n".join((root / f).read_text(encoding="utf-8") for f in files)
    english = data.get("language") == "en"
    language = "English" if english else "繁體中文（台灣用語）"
    if mode == "review":
        system = rules + "\n\n你是 MAGI-2 的提示詞助手。檢查使用者的提示詞，只列問題，不要改寫。每個問題一行，格式「位置｜問題｜怎麼改」，最多六行，最影響成片的排最前面。只列真的會影響成片的問題。沒有問題就只回「沒有發現會影響成片的問題」。用繁體中文（台灣用語），不要 Markdown。"
        ask = f"{_context(data)}\n\n要檢查的提示詞：\n{data['prompt']}"
    else:
        system = rules + "\n\n" + FORMAT.replace("{sections}", SECTIONS[mode]) + f"\n提示詞語言：{language}。"
        if mode == "revise":
            marks = "\n".join(f"- {m['t']:.1f} 秒附近：{m['label']}{'，' + m['note'] if m.get('note') else ''}" for m in data.get("marks", [])) or "- 使用者沒有標記位置"
            ask = (f"{_context(data)}\n\n原提示詞：\n{data['prompt']}\n\n成片後使用者標記的問題：\n{marks}\n"
                   f"使用者補充：{data.get('idea') or '無'}\n\n附圖是成片在標記位置的影格。先看影格確認問題，再修最可能的原因，已經有效的部分一字不動。"
                   "輸出修改後的完整提示詞，備註說明改了哪裡、為什麼。")
        else:
            ask = f"{_context(data)}\n\n使用者的想法：\n{data['idea']}"
            if data.get("prompt"):
                ask += f"\n\n目前的提示詞（可沿用其中已決定的內容）：\n{data['prompt']}"
            ask += f"\n\n請用{'進階' if mode == 'advanced' else '基本'}模式寫出完整提示詞。"
    if english and mode != "review":  # 規則和想法多半是中文，這句要放在最後、用英文寫，助手才不會跟著寫中文
        ask += ("\n\nWrite every sentence of the prompt in English, including the description of the reference material. "
                "Keep only these as specified above: the 【】 titles, the time lines, the sound kinds (環境、音效、對白、音樂), "
                f"the @ tags, the original words of dialogue, and {DIVIDER}. Write the notes after {DIVIDER} in 繁體中文.")
    content = []
    for label, path in images:
        content += [{"type": "text", "text": label + "："}, {"type": "image", "path": path}]
    content.append({"type": "text", "text": ask})
    return [{"role": "system", "content": system}, {"role": "user", "content": content}]
