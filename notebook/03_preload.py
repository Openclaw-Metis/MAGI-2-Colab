#@title ③ 把模型讀進記憶體（可以跳過）
#@markdown 先讀好，第一支片就不必從頭載入。跳過也能用，只是第一支會慢幾分鐘。讀到一半想停，按停止就好。
import os, sys
if str(APP) not in sys.path:
    sys.path.insert(0, str(APP))
import launch
launch.preload(FOLDER)
