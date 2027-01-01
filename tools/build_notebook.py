"""把 app/ 和 notebook/ 組成單一的 .ipynb。用法：python tools/build_notebook.py"""
import base64
import io
import json
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "MAGI-2_聲畫台.ipynb"


def app_zip() -> str:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        for f in sorted((ROOT / "app").rglob("*")):
            if f.is_file() and "__pycache__" not in f.parts:
                info = zipfile.ZipInfo(f.relative_to(ROOT / "app").as_posix(), (2027, 1, 1, 0, 0, 0))  # 固定時間，內容沒變就產出同一份
                info.compress_type = zipfile.ZIP_DEFLATED
                z.writestr(info, f.read_bytes())
    return base64.b64encode(buf.getvalue()).decode()


cells = []
for f in sorted((ROOT / "notebook").iterdir()):
    text = f.read_text(encoding="utf-8").replace("__APP_ZIP__", app_zip() if f.name.startswith("01") else "__APP_ZIP__").rstrip("\n")
    cell = {"cell_type": "markdown" if f.suffix == ".md" else "code", "id": f.stem, "metadata": {}, "source": text.splitlines(keepends=True)}
    if f.suffix == ".py":
        compile(text, f.name, "exec")
        cell |= {"execution_count": None, "outputs": []}
        cell["metadata"] = {"cellView": "form"}
    cells.append(cell)
book = {"cells": cells, "metadata": {"accelerator": "GPU", "colab": {"gpuType": "G4", "provenance": [], "toc_visible": False}, "kernelspec": {"display_name": "Python 3", "name": "python3"}, "language_info": {"name": "python"}}, "nbformat": 4, "nbformat_minor": 5}
OUT.write_text(json.dumps(book, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
print(OUT.name, f"{OUT.stat().st_size / 1024:.0f} KB")
