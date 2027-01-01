#@title ③ 啟動聲畫台
#@markdown 作品和素材存到「我的雲端硬碟/MAGI-2聲畫台」，關機後還在。第一次會請你授權。
SAVE_TO_DRIVE = True  #@param {type:"boolean"}
#@markdown 打不開網頁時再勾（例如瀏覽器登入的 Google 帳號和 Colab 不同）。會多給一個有密碼的 cloudflare 網址。
BACKUP_URL = False  #@param {type:"boolean"}
#@markdown 閒置幾分鐘後自動關機，省運算單元。0 是不自動關。只在作品存到雲端硬碟時生效。
AUTO_OFF_MINUTES = 45  #@param {type:"integer"}
import json, re, secrets, signal, subprocess, sys, time, urllib.request
import os
from pathlib import Path

data = Path("/content/MAGI-2聲畫台")
if SAVE_TO_DRIVE:
    try:
        from google.colab import drive
        drive.mount("/content/drive")
        data = Path("/content/drive/MyDrive/MAGI-2聲畫台")
    except Exception as e:
        print("沒有掛上雲端硬碟，這次的作品只存在暫存空間，關機就會消失：", e)
data.mkdir(parents=True, exist_ok=True)

for name, old in globals().get("procs", {}).items():  # 重跑這格時先收掉上一輪
    if old.poll() is None:
        os.killpg(old.pid, signal.SIGTERM)
        old.wait()
password = secrets.token_urlsafe(9) if BACKUP_URL else ""
env = dict(os.environ, COMFY_DIR=str(COMFY), STUDIO_DATA=str(data), SKILL_DIR="/content/magi-skills", STUDIO_PASSWORD=password, MAGI2_MODEL=FOLDER)
COMMANDS = {
    "ComfyUI": ([sys.executable, "main.py", "--listen", "127.0.0.1", "--port", "8188", "--disable-auto-launch"], COMFY),
    "提示詞助手": ([sys.executable, "writer.py"], APP),
    "聲畫台": ([sys.executable, "server.py"], APP),
}
PORTS = {"ComfyUI": "8188/api/system_stats", "提示詞助手": "8191/", "聲畫台": "8190/api/idle"}
LOGS = {"ComfyUI": "/content/comfyui.log", "提示詞助手": "/content/writer.log", "聲畫台": "/content/studio.log"}
procs = {}

def start(name):  # 獨立的程序群組：停止這格時，出片不會被打斷
    cmd, cwd = COMMANDS[name]
    procs[name] = subprocess.Popen(cmd, cwd=str(cwd), env=env, stdout=open(LOGS[name], "a"), stderr=subprocess.STDOUT, start_new_session=True)

def ask(path):
    return json.load(urllib.request.urlopen("http://127.0.0.1:" + path, timeout=10))

def tail(name, size=2500):
    return open(LOGS[name], errors="ignore").read()[-size:]

for name in COMMANDS:
    start(name)
for name, path in PORTS.items():
    for _ in range(150):
        try:
            ask(path)
            print(name, "已啟動")
            break
        except Exception:
            if procs[name].poll() is not None:
                print(tail(name))
                raise SystemExit(f"{name} 沒有啟動成功，紀錄在上面")
            time.sleep(2)
    else:
        print(tail(name))
        raise SystemExit(f"{name} 等太久沒有回應，紀錄在上面")
print("作品存放位置：", data)

from google.colab import output
output.serve_kernel_port_as_window(8190, anchor_text="打開聲畫台")
if BACKUP_URL:
    tool = Path("/content/cloudflared")
    if not tool.exists():
        urllib.request.urlretrieve("https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-linux-amd64", tool)
        tool.chmod(0o755)
    open("/content/cloudflared.log", "w").close()
    procs["備援網址"] = subprocess.Popen([str(tool), "tunnel", "--no-autoupdate", "--url", "http://127.0.0.1:8193"], stdout=open("/content/cloudflared.log", "a"), stderr=subprocess.STDOUT, start_new_session=True)
    for _ in range(60):
        time.sleep(1)
        found = re.search(r"https://[a-z0-9-]+\.trycloudflare\.com", open("/content/cloudflared.log").read())
        if found:
            print("備援網址（含密碼，不要轉傳）：", f"{found[0]}/?key={password}")
            break
    else:
        print("沒有拿到備援網址，紀錄在 /content/cloudflared.log")

print("讓這一格繼續執行，Colab 才不會提早斷線。停止它不會中斷出片。")
saved = "/drive/" in str(data)
while True:
    time.sleep(20)
    for name in COMMANDS:
        if procs[name].poll() is not None:
            print(f"{name} 停掉了，正在重開。最後的紀錄：\n{tail(name, 800)}")
            start(name)
    try:
        idle = ask("8190/api/idle")["idle"] / 60
    except Exception:
        continue
    if AUTO_OFF_MINUTES and saved and idle > AUTO_OFF_MINUTES:
        print(f"閒置 {idle:.0f} 分鐘，作品都在雲端硬碟，自動關機。")
        drive.flush_and_unmount()
        from google.colab import runtime
        runtime.unassign()
        break
