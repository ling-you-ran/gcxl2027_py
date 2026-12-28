# -*- coding: utf-8 -*-
"""
像素 <-> 机械坐标（两路）

侧视 side_map.json   四点透视，质量好，用来算坐标
俯视 top_map.json    三点仿射，三点近共线导致系数不可信，只作参考

模型
    偏移 = f(像素)          f 由标定得出（侧视透视、俯视仿射）
    物块坐标 = 相机位置 + 偏移

相机跟着夹爪走，标定得到的"偏移"是相对相机轴的量，
所以当前相机位置加上它，就是物块在机器坐标系里的位置。

排序（现场指定）
    侧视  先左后右，先下后上
    俯视  先下后上，先右后左
"""

import json
import os
import sys

import cv2
import numpy as np

sys.stdout.reconfigure(encoding="utf-8")

HERE = os.path.dirname(os.path.abspath(__file__))
SIDE = os.path.join(HERE, "side_map.json")
TOP = os.path.join(HERE, "top_map.json")
CENTER = (320.0, 240.0)


def _load(path):
    if not os.path.exists(path):
        return None
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return None


def in_tray(x, y, margin=15.0, tray=None):
    """判断机械坐标是否落在标定过的托盘范围内

    侧视相机在龙门架上，画面四周全是机械结构。
    实测空托盘时仍会冒出一件"深蓝"（画面左上角暗边框），
    映射出来是 (48.5, 172.2)，明显在托盘外。
    这里按标定的四角矩形（外扩 margin）卡一道。
    """
    if x is None or y is None:
        return False
    if tray is None:
        tray = (77.0, 42.8, 197.0, 162.8)
    x0, y0, x1, y1 = tray
    return (x0 - margin) <= x <= (x1 + margin) and (y0 - margin) <= y <= (y1 + margin)


class Map:
    def __init__(self, path, name):
        self.name = name
        d = _load(path) or {}
        self.model = d.get("model", "none")
        self.H = np.array(d["H"], float) if "H" in d else None
        self.M = np.array(d["M"], float) if "M" in d else None
        self.yc = d.get("y_corr")
        self.ok = self.H is not None or self.M is not None

    def offset(self, px):
        """像素 -> 相对相机轴的偏移（毫米）"""
        r = self._raw(px)
        if r is None:
            return None
        # y 残差平面修正（现场实测反推，消除随位置变化的偏差）
        if self.yc:
            u, v = float(px[0]), float(px[1])
            dy = self.yc[0] * u + self.yc[1] * v + self.yc[2]
            r = (r[0], r[1] - dy)
        return r

    def _raw(self, px):
        if self.H is not None:
            q = cv2.perspectiveTransform(
                np.array([[[float(px[0]), float(px[1])]]], np.float32),
                self.H)[0][0]
            return float(q[0]), float(q[1])
        if self.M is not None:
            q = self.M @ np.array([float(px[0]), float(px[1]), 1.0])
            return float(q[0]), float(q[1])
        return None

    def describe(self):
        if not self.ok:
            return "%s: 未标定" % self.name
        return "%s: %s 已标定" % (self.name, self.model)


_SIDE = None
_TOP = None


def side():
    global _SIDE
    if _SIDE is None:
        _SIDE = Map(SIDE, "侧视")
    return _SIDE


def top():
    global _TOP
    if _TOP is None:
        _TOP = Map(TOP, "俯视")
    return _TOP


def obj_from_pixel(px, cam_pos, which="side"):
    """像素 + 当前相机位置 -> 物块机械坐标"""
    m = side() if which == "side" else top()
    off = m.offset(px)
    if off is None:
        return None
    return (cam_pos[0] + off[0], cam_pos[1] + off[1])


def cam_to_center(px, which="side"):
    """要把该物块挪到画面正中，相机需要走的位移"""
    m = side() if which == "side" else top()
    o1 = m.offset(px)
    o2 = m.offset(CENTER)
    if o1 is None or o2 is None:
        return None
    return (o1[0] - o2[0], o1[1] - o2[1])


def order_side(objs):
    """侧视：先左后右，先下后上"""
    return sorted(objs, key=lambda o: (round(o["u"], 3), round(o["v"], 3)))


def order_top(objs):
    """俯视：从右下角开始 —— 先下后上（v 升序），同高先右后左（u 降序）"""
    return sorted(objs, key=lambda o: (round(o["v"], 3), -round(o["u"], 3)))


def status():
    return "%s / %s" % (side().describe(), top().describe())


if __name__ == "__main__":
    print("=" * 62)
    print("  映射状态")
    print("=" * 62)
    print("  " + status())
    print()
    print("  侧视 (0,0) 时四角 -> 偏移:")
    for q, px in (("左下", (123, 281)), ("左上", (161, 42)),
                  ("右上", (451, 40)), ("右下", (494, 263))):
        o = side().offset(px)
        if o:
            print("    %s 像素(%3d,%3d) -> (%7.2f, %7.2f)"
                  % (q, px[0], px[1], o[0], o[1]))
    print()
    print("  把物块挪到画面正中需要的相机位移:")
    for px in ((123, 281), (451, 40), (320, 240)):
        mv = cam_to_center(px)
        if mv:
            print("    像素(%3d,%3d) -> 移动(%+7.2f, %+7.2f) mm"
                  % (px[0], px[1], mv[0], mv[1]))
