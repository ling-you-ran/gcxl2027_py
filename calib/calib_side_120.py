# -*- coding: utf-8 -*-
"""按用户给的四角尺寸重建侧视透视标定

用户指定
    左下 = 已给的物块中心点
    左上 = x 不变，y + 120
    右下 = 相对左下 x + 120
    右上 = 同理，x + 120、y + 120
    透视等距切割

像素底角沿用已验证的四点（实测点出来的），
只把对应的机械坐标换成新的 120x120 方格。
"""

import json
import os

import cv2
import numpy as np

BASE = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "board"))

# 左下角：用户说"已经给你了"，即旧标定里的这一点
BL_PX = (123.0, 281.0)
BL_MM = (77.0, 42.8)

# 像素四角（实测）
TL_PX = (161.0, 42.0)
TR_PX = (451.0, 40.0)
BR_PX = (494.0, 263.0)

SIZE = 120.0        # 用户给的边长

BL = (BL_MM[0], BL_MM[1])
TL = (BL_MM[0], BL_MM[1] + SIZE)
BR = (BL_MM[0] + SIZE, BL_MM[1])
TR = (BL_MM[0] + SIZE, BL_MM[1] + SIZE)

PTS = [
    (BL_PX, BL, "左下"),
    (TL_PX, TL, "左上"),
    (TR_PX, TR, "右上"),
    (BR_PX, BR, "右下"),
]

src = np.array([p[0] for p in PTS], np.float32)
dst = np.array([p[1] for p in PTS], np.float32)
H = cv2.getPerspectiveTransform(src, dst)

print("四角对应关系")
print("-" * 62)
for px, mm, name in PTS:
    q = cv2.perspectiveTransform(np.array([[px]], np.float32), H)[0][0]
    e = max(abs(q[0] - mm[0]), abs(q[1] - mm[1]))
    print("%-4s 像素(%5.1f,%5.1f) -> (%6.2f,%6.2f)  真值(%6.2f,%6.2f)  误差%.2f"
          % (name, px[0], px[1], q[0], q[1], mm[0], mm[1], e))

print()
print("H =")
for r in H:
    print("   [%11.6f %11.6f %11.4f]" % tuple(r))

print()
print("中心点校验：画面中心 (320,240) ->", end=" ")
c = cv2.perspectiveTransform(np.array([[[320.0, 240.0]]], np.float32), H)[0][0]
print("(%.2f, %.2f)" % (c[0], c[1]))

Hinv = np.linalg.inv(H.astype(np.float64))
data = {
    "model": "homography",
    "H": [[float(x) for x in r] for r in H],
    "Hinv": [[float(x) for x in r] for r in Hinv],
    "camera_pos": [0.0, 0.0],
    "points": [dict(name=n, px=[float(a) for a in px],
                    phys=[float(b) for b in mm]) for px, mm, n in PTS],
    "tray_mm": SIZE,
    "note": ("侧视四点透视：物块中心间距 120mm。"
             "左下沿用既有标定点，左上 y+120，右下 x+120，右上 x/y 各 +120。"),
}

path = os.path.join(BASE, "side_map.json")
with open(path, "w", encoding="utf-8") as f:
    json.dump(data, f, ensure_ascii=False, indent=2)
print()
print("已写入", path)

# 复算一遍读回来的结果，确认文件可用
d2 = json.load(open(path, encoding="utf-8"))
H2 = np.array(d2["H"], float)
q = cv2.perspectiveTransform(np.array([[BL_PX]], np.float32), H2)[0][0]
print("回读校验：左下 ->", np.round(q, 2))
