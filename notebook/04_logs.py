#@title 出問題時執行這格（先停止 ③，不會中斷出片）
import subprocess
print(subprocess.run("nvidia-smi --query-gpu=name,memory.used,memory.total,utilization.gpu --format=csv; free -g; df -h /content", shell=True, capture_output=True, text=True).stdout)
for name, path in {"ComfyUI": "/content/comfyui.log", "提示詞助手": "/content/writer.log", "聲畫台": "/content/studio.log"}.items():
    try:
        print(f"===== {name}\n{open(path, errors='ignore').read()[-3000:]}")
    except FileNotFoundError:
        print(f"===== {name}：還沒有紀錄")
