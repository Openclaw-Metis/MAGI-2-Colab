"""把 app/ 和 notebook/ 組成單一的 .ipynb，並更新 README 的出片上限表。用法：python tools/build_notebook.py"""
import base64
import io
import json
import re
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT, README = ROOT / "MAGI-2_聲畫台.ipynb", ROOT / "README.md"
sys.path.insert(0, str(ROOT / "app"))

import machine  # noqa: E402


def app_zip() -> str:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        for f in sorted((ROOT / "app").rglob("*")):
            if f.is_file() and "__pycache__" not in f.parts:
                info = zipfile.ZipInfo(f.relative_to(ROOT / "app").as_posix(), (2027, 1, 1, 0, 0, 0))  # 固定時間，內容沒變就產出同一份
                info.compress_type = zipfile.ZIP_DEFLATED
                info.create_system = 3  # 預設會寫入打包的作業系統，在 Windows 和 Linux 上產出的檔案就不一樣
                z.writestr(info, f.read_bytes())
    return base64.b64encode(buf.getvalue()).decode()


def notebook() -> dict:
    cells = []
    for f in sorted((ROOT / "notebook").glob("*.*")):  # 不含 __pycache__
        text = f.read_text(encoding="utf-8").replace("__APP_ZIP__", app_zip() if f.name.startswith("01") else "__APP_ZIP__").rstrip("\n")
        cell = {"cell_type": "markdown" if f.suffix == ".md" else "code", "id": f.stem, "metadata": {}, "source": text.splitlines(keepends=True)}
        if f.suffix == ".py":
            compile(text, f.name, "exec")
            cell |= {"execution_count": None, "outputs": []}
            cell["metadata"] = {"cellView": "form"}
        cells.append(cell)
    return {"cells": cells, "metadata": {"accelerator": "GPU", "colab": {"gpuType": "G4", "provenance": [], "toc_visible": False}, "kernelspec": {"display_name": "Python 3", "name": "python3"}, "language_info": {"name": "python"}}, "nbformat": 4, "nbformat_minor": 5}


def limits() -> str:
    """README 的出片上限表。數字只寫在 app/machine.py 一個地方。"""
    rows = ["| | A100 大記憶體 | A100 標準記憶體 |", "|---|---|---|"]
    for quality, name in (("draft", "試片 640×352"), ("standard", "896×512"), ("fine", "1280×720")):
        for variants in (1, 2, 4):
            top = [machine.longest({"limits": machine.LIMITS[size]}, quality, variants) for size in ("large", "small")]
            rows.append(f"| {name}，一次 {variants} 版 | " + " | ".join(f"{t:g} 秒" if t else "不開放" for t in top) + " |")
    return "\n".join(rows)


def readme(text: str) -> str:
    return re.sub(r"(<!-- 出片上限：.*?-->\n).*?(<!-- /出片上限 -->)", lambda m: m[1] + limits() + "\n" + m[2], text, count=1, flags=re.S)


if __name__ == "__main__":
    OUT.write_text(json.dumps(notebook(), ensure_ascii=False, indent=1) + "\n", encoding="utf-8", newline="\n")
    README.write_text(readme(README.read_text(encoding="utf-8")), encoding="utf-8", newline="\n")
    print(OUT.name, f"{OUT.stat().st_size / 1024:.0f} KB")
