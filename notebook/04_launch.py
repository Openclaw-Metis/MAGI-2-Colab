#@title ④ 啟動聲畫台
#@markdown 作品和素材存到「我的雲端硬碟/MAGI-2聲畫台」，關機後還在。第一次會請你授權。
SAVE_TO_DRIVE = True  #@param {type:"boolean"}
#@markdown 打不開網頁時再勾（例如瀏覽器登入的 Google 帳號和 Colab 不同）。會多給一個有密碼的 cloudflare 網址。
BACKUP_URL = False  #@param {type:"boolean"}
#@markdown 閒置幾分鐘後自動關機，省運算單元。0 是不自動關。只在作品存到雲端硬碟時生效，關機前 10 分鐘網頁會倒數提醒。
AUTO_OFF_MINUTES = 45  #@param {type:"integer"}
import re, secrets, sys, time, urllib.request
from pathlib import Path
if str(APP) not in sys.path:
    sys.path.insert(0, str(APP))
import launch

data = Path("/content/MAGI-2聲畫台")
if SAVE_TO_DRIVE:
    try:
        from google.colab import drive
        drive.mount("/content/drive")
        data = Path("/content/drive/MyDrive/MAGI-2聲畫台")
    except Exception as e:
        print("沒有掛上雲端硬碟，這次的作品只存在暫存空間，關機就會消失：", e)
data.mkdir(parents=True, exist_ok=True)

password = secrets.token_urlsafe(9) if BACKUP_URL else ""
saved = "/drive/" in str(data)
launch.env.update(STUDIO_DATA=str(data), STUDIO_AUTO_OFF=str(AUTO_OFF_MINUTES if saved else 0), STUDIO_PASSWORD=password, MAGI2_MODEL=FOLDER)
launch.start("ComfyUI", reuse=True)  # ③ 讀進記憶體的模型在這個程序裡，不能重開
launch.start("提示詞助手")
launch.start("聲畫台")
for name in launch.CORE:
    launch.wait(name)
print("作品存放位置：", data)

from google.colab import output
output.serve_kernel_port_as_window(8190, anchor_text="打開聲畫台")
if BACKUP_URL:
    tool, log = Path("/content/cloudflared"), Path("/content/cloudflared.log")
    if not tool.exists():
        urllib.request.urlretrieve("https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-linux-amd64", tool)
        tool.chmod(0o755)
    log.write_text("")
    launch.COMMANDS["備援網址"] = ([str(tool), "tunnel", "--no-autoupdate", "--url", "http://127.0.0.1:8193"], Path("/content"))
    launch.LOGS["備援網址"] = str(log)
    launch.start("備援網址")
    for _ in range(60):
        time.sleep(1)
        found = re.search(r"https://[a-z0-9-]+\.trycloudflare\.com", log.read_text())
        if found:
            print("備援網址（含密碼，不要轉傳）：", f"{found[0]}/?key={password}")
            break
    else:
        print("沒有拿到備援網址，紀錄在", log)

print("讓這一格繼續執行，Colab 才不會提早斷線。停止它不會中斷出片。")
while True:
    time.sleep(20)
    launch.revive()
    try:
        idle = launch.ask("8190/api/idle")["idle"] / 60
    except (OSError, ValueError):
        continue
    if AUTO_OFF_MINUTES and saved and idle > AUTO_OFF_MINUTES:
        print(f"閒置 {idle:.0f} 分鐘，作品都在雲端硬碟，自動關機。")
        drive.flush_and_unmount()
        from google.colab import runtime
        runtime.unassign()
        break
