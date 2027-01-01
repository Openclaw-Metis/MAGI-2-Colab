"""成片存檔前的收尾。模型有兩個習慣：每秒 25 格時，每 25 格會畫出一對幾乎一樣的格子，實際只有 24 格的動作；片尾最後幾格停住不動。"""
import numpy as np


def frames_to_keep(small: np.ndarray, fps: float, keep_end: bool) -> tuple[list[int], float]:
    """small 是縮小的影格 [格, 高, 寬]，0 到 255。回傳要留的格子和新的每秒格數。keep_end：片尾是使用者指定的尾圖，不剪。"""
    n = len(small)
    change = np.abs(np.diff(small.astype(np.float32), axis=0)).mean((1, 2))
    usual = float(np.median(change)) if n > 16 else 0.0
    if usual < 0.5:  # 幾乎不動的畫面分不出重複和靜止
        return list(range(n)), fps
    end = n
    while not keep_end and n - end < 4 and change[end - 2] < 0.12 * usual:
        end -= 1
    doubled: set[int] = set()
    if fps == 25:
        near = [float(np.median(change[max(0, i - 4):i + 5])) for i in range(len(change))]
        for phase in range(25):
            pairs = range(phase, end - 1, 25)
            telling = [i for i in pairs if near[i] > 0.3 * usual]  # 停在尾圖的那幾格本來就不動，看不出重複
            if len(telling) >= 3 and all(change[i] < 0.35 * near[i] for i in telling):
                doubled, fps = {i + 1 for i in pairs}, 24.0
                break
    return [i for i in range(end) if i not in doubled], fps
