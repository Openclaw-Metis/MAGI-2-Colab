#@title ② 下載模型（約 167 GB）
#@markdown 左側「🔑 密鑰」新增唯讀的 `HF_TOKEN` 並開啟筆記本存取權，下載比較不會被限速。沒有也能下載。
import os, shutil, subprocess, sys, threading, time
try:
    from google.colab import userdata
    os.environ["HF_TOKEN"] = userdata.get("HF_TOKEN")
    print("已讀到 HF_TOKEN")
except Exception:
    print("沒有 HF_TOKEN，改用匿名下載")
began, used0 = time.time(), shutil.disk_usage("/content").used
log = open("/content/download.log", "w")
# 節點作者的下載程式會檢查並接續下載到一半的檔案，所以中斷後重跑這格就好
# 分塊快取關掉，權重才不會在硬碟上多佔十幾 GB
env = dict(os.environ, HF_XET_CHUNK_CACHE_SIZE_BYTES="0", HF_XET_HIGH_PERFORMANCE="1")
job = subprocess.Popen([sys.executable, "download_models.py", "--quant", MODEL], cwd=str(NODES), env=env, stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
last = 0
while job.poll() is None:
    time.sleep(5)
    got = (shutil.disk_usage("/content").used - used0) / 1e9
    print(f"\r已下載 {got:6.1f} GB｜{max(0, got - last) / 5:4.2f} GB/秒｜{(time.time() - began) / 60:4.1f} 分鐘   ", end="")
    last = got
print()
if job.returncode:
    print(open("/content/download.log", errors="ignore").read()[-2500:])
    raise SystemExit("下載沒有完成，重跑這格會從中斷的地方接續。")
print(f"下載完成，共 {(time.time() - began) / 60:.1f} 分鐘，硬碟還剩 {shutil.disk_usage('/content').free / 1e9:.0f} GB")
