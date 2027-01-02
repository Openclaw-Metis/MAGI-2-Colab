"""筆記本和說明是不是跟得上程式。"""
import base64
import io
import json
import re
import sys
import zipfile

import pytest
from conftest import ROOT

sys.path.insert(0, str(ROOT / "tools"))
import build_notebook  # noqa: E402

BOOK = json.loads((ROOT / "MAGI-2_聲畫台.ipynb").read_text(encoding="utf-8"))
CELLS = {c["id"]: "".join(c["source"]) for c in BOOK["cells"]}


def test_notebook_carries_the_current_app():
    packed = zipfile.ZipFile(io.BytesIO(base64.b64decode(re.search(r'^APP_ZIP = "(.+)"$', CELLS["01_install"], re.M)[1])))
    inside = {name: packed.read(name) for name in packed.namelist()}
    files = {f.relative_to(ROOT / "app").as_posix(): f.read_bytes() for f in (ROOT / "app").rglob("*") if f.is_file() and "__pycache__" not in f.parts}
    assert inside == files, "先跑 python tools/build_notebook.py"


def test_notebook_carries_the_current_cells():
    sources = {f.stem: f.read_text(encoding="utf-8").rstrip("\n") for f in (ROOT / "notebook").glob("*.*")}
    cells = {name: re.sub(r'^APP_ZIP = ".+"$', 'APP_ZIP = "__APP_ZIP__"', text, flags=re.M) for name, text in CELLS.items()}
    assert cells == sources, "先跑 python tools/build_notebook.py"


def test_limits_in_the_readme_match_the_program():
    text = (ROOT / "README.md").read_text(encoding="utf-8")
    assert build_notebook.limits() in text, "先跑 python tools/build_notebook.py"


@pytest.mark.parametrize("path", [p for p in [ROOT / "README.md", *(ROOT / "notebook").glob("*.md"), *(ROOT / "examples").glob("*.md")]], ids=lambda p: p.name)
def test_bold_text_is_rendered(path):
    """**標題：**後面緊接文字時不會變粗體，會露出星號。要空一格。"""
    for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        parts = line.split("**")
        for inside, after in zip(parts[1::2], parts[2::2]):
            assert not (re.search(r"[：，。、；！？）」]$", inside) and after and not re.match(r"[\s：，。、；！？）」]", after)), f"{path.name} 第 {n} 行：{inside}"
