#@title ① 檢查環境並安裝（不符合就停下，不會安裝）
#@markdown 模型版本。預設是同尺寸裡誤差最低的一版。
MODEL = "entropack-pe-2.2b"  #@param ["entropack-pe-2.2b", "entropack-pe-1.8b", "qtip2"]
#@markdown 模型放不進記憶體時仍然安裝。能跑，但每一步都要重讀硬碟：5 秒試片在 A100 標準記憶體約 21 分鐘，L4 約 45 分鐘。
ALLOW_SLOW = False  #@param {type:"boolean"}
import base64, hashlib, io, os, shutil, signal, subprocess, sys, zipfile
from pathlib import Path

# 版本集中在這裡；要換量化版或更新節點，只改這一段
MODELS = {  # 下載代號：(資料夾, 模型 GB, 是否需要 EntroPack)
    "entropack-pe-2.2b": ("entropack_perexpert_2.2b_sharded", 147, True),
    "entropack-pe-1.8b": ("entropack_perexpert_1.8b_sharded", 124, True),
    "qtip2": ("qtip_2bit_sharded", 137, False),
}
PINS = {
    "https://github.com/Comfy-Org/ComfyUI.git": ("/content/ComfyUI", "507b58302b1a4c466d64be50aca5173c88c30da6"),
    "https://github.com/alisson-anjos/MAGI-2-ComfyUI.git": ("/content/ComfyUI/custom_nodes/MAGI-2-ComfyUI", "ff1651ba0ff699a66b2719bc91eee39fe4ee9bf3"),
    "https://github.com/SandAI-org/magi-skills.git": ("/content/magi-skills", "b47bb56045b5883916eadb902b3f74066e563b4c"),
}
FOLDER, SIZE_GB, NEEDS_ENTROPACK = MODELS[MODEL]
COMFY, NODES, APP = Path("/content/ComfyUI"), Path("/content/ComfyUI/custom_nodes/MAGI-2-ComfyUI"), Path("/content/magi2-app")

def query(field):
    r = subprocess.run(["nvidia-smi", f"--query-gpu={field}", "--format=csv,noheader,nounits"], capture_output=True, text=True) if shutil.which("nvidia-smi") else None
    return r.stdout.strip().splitlines()[0] if r and r.returncode == 0 and r.stdout.strip() else ""

if not query("name"):
    raise SystemExit("沒有顯示卡。請到「執行階段 → 變更執行階段類型」選 G4，再重跑這格。")
gpu, vram, driver = query("name"), float(query("memory.total")) / 1024, query("driver_version")
ram = os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") / 2**30
free = shutil.disk_usage("/content").free / 1e9
print(f"顯示卡 {gpu}｜顯示記憶體 {vram:.0f} GB｜記憶體 {ram:.0f} GB｜硬碟可用 {free:.0f} GB｜驅動 {driver}")
have = (COMFY / "models/diffusion_models" / FOLDER / "model.safetensors.index.json").exists()
if not have and free < SIZE_GB + 32:
    raise SystemExit(f"硬碟只剩 {free:.0f} GB，這一版連同文字編碼器需要約 {SIZE_GB + 32} GB。請換一台執行階段。")
if vram + ram < SIZE_GB * 0.93 + 45:  # 放不進記憶體的部分，每一步都要從硬碟重讀
    print("這台機器的記憶體裝不下整個模型，每一步都要從硬碟重讀，所以比較慢。一次出 4 版最划算，花的時間和 1 版差不多。")
    if not ALLOW_SLOW:
        raise SystemExit("建議改選 G4，或 A100 加大量 RAM。真的要用這台，勾選 ALLOW_SLOW 再重跑。沒有安裝任何東西。")

def run(*cmd):
    r = subprocess.run([str(c) for c in cmd], capture_output=True, text=True)
    if r.returncode:
        print((r.stdout + r.stderr)[-3000:])
        raise SystemExit("安裝停在這一步：" + " ".join(map(str, cmd))[:160])
    return r.stdout

print("安裝 ComfyUI 與 MAGI-2 節點…")
for url, (dest, commit) in PINS.items():
    if not Path(dest, ".git").exists():
        run("git", "init", "-q", dest)
        run("git", "-C", dest, "remote", "add", "origin", url)
    run("git", "-C", dest, "fetch", "-q", "--depth", "1", "origin", commit)
    run("git", "-C", dest, "checkout", "-q", commit)
pip = [sys.executable, "-m", "pip", "install", "-q"]
run(*pip, "-r", COMFY / "requirements.txt", "-r", NODES / "requirements.txt")
import torch
if NEEDS_ENTROPACK:
    cupy = "cupy-cuda13x>=14" if (torch.version.cuda or "").startswith("13") else "cupy-cuda12x<14"
    run(*pip, "dahuffman==0.4.2", cupy)
    run(*pip, "--no-deps", "entropack==0.1.10")  # 不帶相依套件，才不會動到 PyTorch

# 聲畫台本體：下一行是 app/ 資料夾的壓縮檔，原始碼在專案頁
APP_ZIP = "__APP_ZIP__"
mark, version = APP / ".version", hashlib.sha256(APP_ZIP.encode()).hexdigest()
if not mark.exists() or mark.read_text() != version:
    for f in Path("/content/.studio").glob("*"):  # 換了版本才收掉正在跑的舊程序
        try:
            os.killpg(int(f.read_text()), signal.SIGTERM)
        except (OSError, ValueError):
            pass
    sys.modules.pop("launch", None)
    shutil.rmtree(APP, ignore_errors=True)
    zipfile.ZipFile(io.BytesIO(base64.b64decode(APP_ZIP))).extractall(APP)
    mark.write_text(version)
link = COMFY / "custom_nodes" / "magi2_studio"
if not link.is_symlink():
    link.symlink_to(APP / "comfy_node", target_is_directory=True)
print("安裝完成，接著執行 ②")
