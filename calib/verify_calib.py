"""验证：新标定 + 7 色识别（曝光从 cameras.json 读）"""

import json
import os
import sys

sys.path.insert(0, os.path.abspath(os.path.join(
    os.path.dirname(__file__), "..", "board")))

import cv2
import numpy as np

import camset
import mapper
import recognize
import spec

cfgp = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                    "..", "board", "cameras.json")
cfg = json.load(open(cfgp, encoding="utf-8"))
print("配置: side=%s exp=%s" % (cfg["side"], cfg["side_exp"]))

m = mapper.side()
print()
print("=== 四角映射 ===")
for name, px, want in [
    ("左下", (123, 281), (77.0, 42.8)),
    ("左上", (161, 42), (77.0, 162.8)),
    ("右上", (451, 40), (197.0, 162.8)),
    ("右下", (494, 263), (197.0, 42.8)),
]:
    o = m.offset(px)
    print("  %-4s (%3d,%3d) -> (%7.2f,%7.2f)  期望(%6.1f,%6.1f)"
          % (name, px[0], px[1], o[0], o[1], want[0], want[1]))

fr = camset.grab(cfg["side"], cfg["side_exp"], cfg["wb"], warmup=8)
if fr is None:
    print("抓帧失败")
    sys.exit(1)

print()
print("=== 实时帧 ===")
print("灰度均值 %.0f" % cv2.cvtColor(fr, cv2.COLOR_BGR2GRAY).mean())

for flag in (False, True):
    items = recognize.side_colors(fr, min_area=1200, on_tray_only=flag)
    print()
    print("on_tray_only=%s -> %d 件" % (flag, len(items)))
    for it in items:
        o = m.offset((it["cx"], it["cy"]))
        print("   %-6s (%3.0f,%3.0f) 面积%6.0f -> (%6.1f,%6.1f)"
              % (spec.color_cn(it["color"]), it["cx"], it["cy"], it["area"],
                 o[0] if o else -1, o[1] if o else -1))
