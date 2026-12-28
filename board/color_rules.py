# -*- coding: utf-8 -*-
"""
颜色识别规则（HSV）

设计要点
  1. 每个颜色可有 1~2 段色相区间（红色跨 0 度要拆两段）
  2. 灰/黑/白由饱和度与亮度决定，不靠色相
  3. 光照变化大，所以 S/V 区间留得宽，靠 HSV 均值再复核一次

标定方法（现场用）
    from color_rules import calibrate
    calibrate(bgr_image, boxes)   # 打印每块物料的 HSV 均值，据此微调

注意：OpenCV 的 H 是 0~180，不是 0~360。
"""

import numpy as np

# 颜色 -> 列表，每项 (h_lo, h_hi, s_lo, s_hi, v_lo, v_hi)，H 取值 0..179
RULES = {
    "RED": [
        (0, 8, 120, 255, 60, 255),
        (172, 179, 120, 255, 60, 255),
    ],
    "ORANGE": [
        (5, 11, 130, 255, 90, 255),
    ],
    "YELLOW": [
        (12, 42, 60, 255, 150, 255),
    ],
    "GREEN": [
        (35, 92, 90, 255, 45, 255),
    ],
    "CYAN": [
        (93, 95, 150, 255, 110, 255),
    ],
    "LIGHTBLUE": [
        (96, 112, 150, 255, 90, 255),
    ],
    "BLUE": [
        (108, 140, 150, 255, 85, 255),
    ],
    # 深蓝：和暗背景同色相，靠 V 区分。必须配合托盘区域限定使用，
    # 否则整片暗背景都会被当成深蓝物料。
    # 场上的蓝色物料就是"深蓝"这一类，亮面被灯照得发浅也算深蓝，
    # 所以覆盖整个蓝色域，不再按 V 拆。
    "DARKBLUE": [
        (90, 148, 110, 255, 20, 255),
    ],
    "PURPLE": [
        (131, 155, 90, 255, 50, 255),
    ],
    "PINK": [
        (156, 171, 70, 255, 120, 255),
    ],
    "BROWN": [
        (5, 18, 120, 255, 45, 115),
    ],
}

# 低饱和类：由 S/V 判别，不看色相
# 实测：灰件 S≈58~70、V 从 60 跨越到 255；托盘底 S≈106、V≤30
#（被照亮的那部分 V 到 80，但 S 仍在 100 以上）。
# 所以判中性色靠"S 低"而不是"V 高"，且亮度要覆盖整段，
# 否则同一件物料的明暗面会被拆到不同规则里，棱锥只剩一个三角面。
ACHROMATIC = {
    "BLACK": dict(s_max=95, v_max=55),
    "GRAY": dict(s_min=45, s_max=95, v_min=105, v_max=199),
    "WHITE": dict(s_max=45, v_min=225),
}

# 场上只有这 7 种颜色（用户确认）。
# 其余规则保留定义但不参与识别，避免相近色互相抢块。
ACTIVE = ["WHITE", "YELLOW", "GREEN", "DARKBLUE", "RED", "GRAY", "BLACK"]

MIN_AREA = 1200
MAX_AREA_FRAC = 0.18


def build_masks(bgr, rules=None, highlight_return=True):
    """
    返回 [(颜色键, 二值掩膜), ...]

    掩膜已做开闭运算去噪。

    highlight_return
        镜面高光（V>=245 且 S<=35）本身接近白色，会被 WHITE 规则吃掉，
        于是"黄球顶上的高光"把白棱锥和黄球粘成一块。
        开启后把高光像素归还给它紧邻的那个颜色掩膜，物体轮廓保持完整。
    """
    import cv2

    hsv = cv2.cvtColor(bgr, cv2.COLOR_BGR2HSV)
    H, S, V = cv2.split(hsv)
    rules = rules or RULES

    specular = None
    kernel_near = None
    if highlight_return:
        specular = (((V >= 245) & (S <= 35)).astype(np.uint8)) * 255
        kernel_near = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (31, 31))

    out = []

    for cname, segs in rules.items():
        if rules is RULES and cname not in ACTIVE:
            continue           # 只认场上有的 7 色
        m = np.zeros(H.shape, np.uint8)
        for (h0, h1, s0, s1, v0, v1) in segs:
            m |= ((H >= h0) & (H <= h1) & (S >= s0) & (S <= s1) &
                  (V >= v0) & (V <= v1)).astype(np.uint8) * 255
        m = cv2.morphologyEx(m, cv2.MORPH_OPEN, np.ones((5, 5), np.uint8), 2)
        m = cv2.morphologyEx(m, cv2.MORPH_CLOSE, np.ones((11, 11), np.uint8), 2)
        if specular is not None:
            near = cv2.dilate(m, kernel_near)
            m = cv2.bitwise_or(m, cv2.bitwise_and(near, specular))
            m = cv2.morphologyEx(m, cv2.MORPH_CLOSE,
                                 cv2.getStructuringElement(
                                     cv2.MORPH_ELLIPSE, (21, 21)))
        out.append((cname, m))

    for cname, lim in ACHROMATIC.items():
        # BLACK 只有 v_max、WHITE 只有 v_min，两边都要给默认值
        m = ((S >= lim.get("s_min", 0)) & (S <= lim["s_max"]) &
             (V >= lim.get("v_min", 0)) &
             (V <= lim.get("v_max", 255))).astype(np.uint8) * 255
        m = cv2.morphologyEx(m, cv2.MORPH_OPEN, np.ones((5, 5), np.uint8), 2)
        m = cv2.morphologyEx(m, cv2.MORPH_CLOSE, np.ones((11, 11), np.uint8), 2)
        if specular is not None and cname != "BLACK":
            near = cv2.dilate(m, kernel_near)
            m = cv2.bitwise_or(m, cv2.bitwise_and(near, specular))
            m = cv2.morphologyEx(m, cv2.MORPH_CLOSE,
                                 cv2.getStructuringElement(
                                     cv2.MORPH_ELLIPSE, (21, 21)))
        out.append((cname, m))

    return out


def mean_hsv(bgr, mask):
    """掩膜内的 HSV 均值（S/V 用中位数，抗高光）"""
    import cv2

    hsv = cv2.cvtColor(bgr, cv2.COLOR_BGR2HSV)
    sel = mask > 0
    if sel.sum() < 20:
        return None
    H = hsv[..., 0][sel].astype(np.float32)
    S = hsv[..., 1][sel].astype(np.float32)
    V = hsv[..., 2][sel].astype(np.float32)
    return dict(h=float(np.median(H)), s=float(np.median(S)),
                v=float(np.median(V)), n=int(sel.sum()))


def refine_color(hsv_mean):
    """
    用 HSV 中位数对已判颜色做二次确认，返回 (颜色键, 是否与初判一致)
    主要用于把 BLACK/GRAY/WHITE 与彩色分开
    """
    if not hsv_mean:
        return "UNKNOWN", False
    h, s, v = hsv_mean["h"], hsv_mean["s"], hsv_mean["v"]
    if s <= ACHROMATIC["BLACK"]["s_max"] and v <= ACHROMATIC["BLACK"]["v_max"]:
        return "BLACK", True
    if s <= ACHROMATIC["WHITE"]["s_max"] and v >= ACHROMATIC["WHITE"]["v_min"]:
        return "WHITE", True
    if s <= ACHROMATIC["GRAY"]["s_max"] and 70 <= v <= 195:
        return "GRAY", True
    for cname, segs in RULES.items():
        for (h0, h1, s0, s1, v0, v1) in segs:
            if h0 <= h <= h1 and s0 <= s <= s1 and v0 <= v <= v1:
                return cname, True
    return "UNKNOWN", False


def calibrate(bgr, boxes, show=True):
    """
    现场标定辅助：打印每块物料外框内的 HSV 中位数
    boxes: [(label, (x, y, w, h)), ...]
    """
    import cv2

    hsv = cv2.cvtColor(bgr, cv2.COLOR_BGR2HSV)
    rows = []
    for label, (x, y, w, h) in boxes:
        roi = hsv[y:y + h, x:x + w].reshape(-1, 3)
        if len(roi) < 20:
            continue
        med = np.median(roi, axis=0)
        rows.append((label, med[0], med[1], med[2]))
        print("  %-8s H=%3.0f S=%3.0f V=%3.0f" % (label, med[0], med[1], med[2]))
        if show:
            cv2.rectangle(bgr, (x, y), (x + w, y + h), (0, 255, 0), 2)
    return rows
