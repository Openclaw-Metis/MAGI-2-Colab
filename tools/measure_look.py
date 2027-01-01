"""逐格量銳利度（拉普拉斯變異數）、反差（標準差）和相鄰兩格的差，用來比較首尾圖和純文字成片。用法：python measure_look.py 影片..."""
import sys

import cv2
import numpy as np

PICK = (0, 1, 2, 4, 8, 16, 24, 32, 40, 48, 56, 58, 60, 62, 63, 64)
for path in sys.argv[1:]:
    clip, frames = cv2.VideoCapture(path), []
    while (read := clip.read())[0]:
        frames.append(cv2.cvtColor(read[1], cv2.COLOR_BGR2GRAY).astype(np.float32))
    jump = [float(np.abs(a - b).mean()) for a, b in zip(frames, frames[1:])]
    at = [i for i in PICK if i < len(frames)]
    print(path.split("/")[-1], len(frames), "格")
    print("  銳利度", [int(cv2.Laplacian(frames[i], cv2.CV_32F).var()) for i in at])
    print("  反差　", [int(frames[i].std()) for i in at])
    print("  跳動　", [round(jump[i], 1) for i in at if i < len(jump)], "中位數", round(float(np.median(jump)), 1))
