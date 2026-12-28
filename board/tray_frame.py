# -*- coding: utf-8 -*-
"""
托盘坐标系：用两个白色角点建立毫米坐标

现场约定
    托盘上贴了两个白色小标记，是托盘同一条边的两个角。
    两点间距 = 托盘边长 180mm，据此得到像素/毫米比例。
    坐标系原点 = 托盘左下角，x 向右、y 向上，范围 0..180。

为什么两个点就够
    两个点给出这条边的方向和比例尺；因为托盘是正方形（180x180），
    另一条边就取它的垂线，长度相同。所以不需要标第四个角。
    托盘往哪一侧延伸，由"画面中心在哪边"决定——托盘总归朝画面中间铺开。

实测（识别_20261218_200711.jpg）
    标记在 (153.5,100) 和 (542.5,99.5)，水平间距 389px
    -> 2.161 px/mm，托盘横跨 x 153.5~542.5，正好落在暗色托盘区
"""

import sys

import cv2
import numpy as np

sys.stdout.reconfigure(encoding="utf-8")

TRAY_MM = 180.0

# 白色标记的判据：低饱和 + 高亮度 + 小块
MARK_S_MAX = 110
MARK_V_MIN = 190
MARK_MIN_AREA = 60
MARK_MAX_AREA = 900
# 两个标记至少相隔画面的这个比例
MARK_MIN_SEP_FRAC = 0.30


def find_white_blobs(frame):
    """返回 [(cx, cy, area)]，只要小块的白色标记候选"""
    h, w = frame.shape[:2]
    hsv = cv2.cvtColor(frame, cv2.COLOR_BGR2HSV)
    S, V = hsv[..., 1], hsv[..., 2]
    m = (((S <= MARK_S_MAX) & (V >= MARK_V_MIN)).astype(np.uint8)) * 255
    m = cv2.morphologyEx(m, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8), 1)
    m = cv2.morphologyEx(m, cv2.MORPH_CLOSE,
                         cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (5, 5)))

    out = []
    for c in cv2.findContours(m, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)[0]:
        a = cv2.contourArea(c)
        if a < MARK_MIN_AREA or a > MARK_MAX_AREA:
            continue
        x, y, bw, bh = cv2.boundingRect(c)
        out.append((x + bw / 2.0, y + bh / 2.0, a))
    return out


def find_markers(frame):
    """
    找一对白色角点，返回 (p_left, p_right) 或 None

    两个标记是托盘同一条边的两个角，所以要求它们近似共线：
      近似水平（|dy| 小，dx 大）  或  近似竖直（|dx| 小，dy 大）
    在满足条件的所有配对里取间距最大的那对。
    """
    h, w = frame.shape[:2]
    blobs = find_white_blobs(frame)
    if len(blobs) < 2:
        return None

    min_sep = MARK_MIN_SEP_FRAC * min(w, h)
    best, best_sep = None, 0.0
    for i in range(len(blobs)):
        for j in range(i + 1, len(blobs)):
            x1, y1, _ = blobs[i]
            x2, y2, _ = blobs[j]
            dx, dy = abs(x2 - x1), abs(y2 - y1)
            # 水平配对：同一行、左右分开
            if dy <= 18 and dx >= min_sep and dx > best_sep:
                best, best_sep = ((x1, y1), (x2, y2)), dx
            # 竖直配对：同一列、上下分开
            elif dx <= 18 and dy >= min_sep and dy > best_sep:
                best, best_sep = ((x1, y1), (x2, y2)), dy
    if best is None:
        return None

    p1, p2 = best
    # 统一成"先左后右 / 先上后下"
    if abs(p2[0] - p1[0]) >= abs(p2[1] - p1[1]):
        return (p1, p2) if p1[0] < p2[0] else (p2, p1)
    return (p1, p2) if p1[1] < p2[1] else (p2, p1)


def build_transform(p1, p2, tray_mm=TRAY_MM, shape=None):
    """
    由一条边的两个角点建立像素->毫米变换

    返回 dict(origin, u_right, u_up, px_per_mm, length, kind)
      kind = "horizontal"：两点标的是托盘横向的一条边（左右两角）
      kind = "vertical"  ：两点标的是托盘纵向的一条边（上下两角）

    托盘朝画面中心方向铺开，据此确定原点在哪个角。
    """
    if shape is None:
        raise ValueError("需要 shape=(h,w) 判断托盘朝哪边延伸")
    h, w = shape[:2]
    p1 = np.array(p1, np.float64)
    p2 = np.array(p2, np.float64)

    if abs(p2[0] - p1[0]) >= abs(p2[1] - p1[1]):
        # 水平的一条边：p1 是左角，p2 是右角
        left, right = p1, p2
        L = float(right[0] - left[0])
        if L < 10:
            return None
        k = L / float(tray_mm)
        # 这条边在画面上半边 -> 托盘向下铺；在下半边 -> 向上铺
        edge_y = (left[1] + right[1]) / 2.0
        down = 1.0 if edge_y < h / 2.0 else -1.0
        origin = np.array([left[0], left[1] + down * L], np.float64)
        u_right = np.array([1.0, 0.0], np.float64)
        u_up = np.array([0.0, -down], np.float64)
        kind = "horizontal"
    else:
        # 竖直的一条边：p1 是上角，p2 是下角
        top, bot = p1, p2
        L = float(bot[1] - top[1])
        if L < 10:
            return None
        k = L / float(tray_mm)
        # 这条边在画面左半边 -> 托盘向右铺；在右半边 -> 向左铺
        edge_x = (top[0] + bot[0]) / 2.0
        right = 1.0 if edge_x < w / 2.0 else -1.0
        # 这两个点是托盘的左边缘，左下角就是 (边缘x, 下角y)
        origin = np.array([top[0], bot[1]], np.float64)
        u_right = np.array([right, 0.0], np.float64)
        u_up = np.array([0.0, -1.0], np.float64)
        kind = "vertical"

    return dict(origin=origin, u_right=u_right, u_up=u_up,
                px_per_mm=k, length=L, kind=kind,
                p1=p1, p2=p2)


def to_mm(tf, pt):
    """像素点 -> 托盘毫米坐标（左下角为原点，x 右 y 上）"""
    if tf is None:
        return None
    d = np.array(pt, np.float64) - tf["origin"]
    k = tf["px_per_mm"]
    return float(d.dot(tf["u_right"]) / k), float(d.dot(tf["u_up"]) / k)


if __name__ == "__main__":
    import os
    src = sys.argv[1] if len(sys.argv) > 1 else None
    if not src or not os.path.exists(src):
        print("用法: python3 tray_frame.py <侧视图片>")
        raise SystemExit(1)

    img = cv2.imdecode(np.fromfile(src, dtype=np.uint8), cv2.IMREAD_COLOR)
    h, w = img.shape[:2]
    blobs = find_white_blobs(img)
    print("小白块候选 %d 个：" % len(blobs))
    for cx, cy, a in blobs[:12]:
        print("  (%.1f, %.1f) 面积%.0f" % (cx, cy, a))

    mk = find_markers(img)
    if not mk:
        print("没找到一对角点")
        raise SystemExit(2)

    p1, p2 = mk
    tf = build_transform(p1, p2, shape=(h, w))
    print("\n角点 %s / %s  （%s）" % (p1, p2, tf["kind"]))
    print("像素距 %.1f  ->  %.3f px/mm" % (tf["length"], tf["px_per_mm"]))
    print("原点(托盘左下角) 像素 = (%.1f, %.1f)"
          % (tf["origin"][0], tf["origin"][1]))
    print()
    print("四角验证：")
    corners = [("左下", (0, 0)), ("右下", (180, 0)),
               ("左上", (0, 180)), ("右上", (180, 180))]
    for name, (mx, my) in corners:
        # 反算回像素
        px = tf["origin"] + tf["u_right"] * mx * tf["px_per_mm"] \
            + tf["u_up"] * my * tf["px_per_mm"]
        print("  %s (%3d,%3d)mm -> 像素 (%.1f, %.1f)"
              % (name, mx, my, px[0], px[1]))
