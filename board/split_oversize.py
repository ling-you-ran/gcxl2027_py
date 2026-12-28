# -*- coding: utf-8 -*-
"""
按尺寸上限拆框

现场约定
    画面最右侧中间那个绿方块（180x158）就是单件物料的参考尺寸。
    任何识别框长边超过它（留 8% 容差 -> 195px），就说明里面并了两件，
    要按"最明显的分割线"拆成两份。

分割线怎么找
    两件物料贴在一起时，交界处一定有一条暗缝（阴影/边缘）。
    所以在候选范围内逐列、逐行算灰度均值，取最暗的那条线切。

为什么不用距离变换
    距离变换找的是"两个中心峰之间的鞍点"，
    但两个大小相同的方块并排时，鞍点位置对噪声很敏感，
    而暗缝是真实的物理边界，更稳。
"""

import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

import cv2
import numpy as np

sys.stdout.reconfigure(encoding="utf-8")

# 参考件：最右侧中间的绿方块 180x158 -> 长边 180
REFERENCE_SIDE = 180
MAX_SIDE_TOL = 1.08
MAX_SIDE = int(REFERENCE_SIDE * MAX_SIDE_TOL)      # 194


def darkest_line(part, gray, band=0.18):
    """
    在块内部找最暗的一条直线（竖线或横线）

    band  只在中段搜索，避免切到块的边缘
    返回 ("v", x) 或 ("h", y) 或 None
    """
    ys, xs = np.nonzero(part)
    if len(xs) == 0:
        return None
    x0, x1 = int(xs.min()), int(xs.max())
    y0, y1 = int(ys.min()), int(ys.max())
    bw, bh = x1 - x0 + 1, y1 - y0 + 1
    if bw < 8 or bh < 8:
        return None

    m = part > 0

    best = None
    # 竖线
    if bw > 20:
        lo = int(x0 + bw * (0.5 - band))
        hi = int(x0 + bw * (0.5 + band))
        for x in range(max(x0 + 3, lo), min(x1 - 2, hi) + 1):
            col = m[:, x]
            if col.sum() < bh * 0.25:
                continue
            v = float(gray[col, x].mean())
            if best is None or v < best[0]:
                best = (v, "v", x)
    # 横线
    if bh > 20:
        lo = int(y0 + bh * (0.5 - band))
        hi = int(y0 + bh * (0.5 + band))
        for y in range(max(y0 + 3, lo), min(y1 - 2, hi) + 1):
            row = m[y, :]
            if row.sum() < bw * 0.25:
                continue
            v = float(gray[y, row].mean())
            if best is None or v < best[0]:
                best = (v, "h", y)

    if best is None:
        return None
    return (best[1], best[2])


def split_at_line(part, line, gap=2):
    """沿给定直线把掩膜切两半"""
    kind, pos = line
    h, w = part.shape[:2]
    a = np.zeros_like(part)
    b = np.zeros_like(part)
    if kind == "v":
        a[:, :pos - gap] = part[:, :pos - gap]
        b[:, pos + gap + 1:] = part[:, pos + gap + 1:]
    else:
        a[:pos - gap, :] = part[:pos - gap, :]
        b[pos + gap + 1:, :] = part[pos + gap + 1:, :]
    return a, b


def split_oversize(part, gray, max_side=MAX_SIDE, min_area=1200, depth=0):
    """
    超过上限的块拆成两份（递归，最多拆两层，避免把一件反复切碎）
    """
    cnts = cv2.findContours(part, cv2.RETR_EXTERNAL,
                            cv2.CHAIN_APPROX_NONE)[0]
    if not cnts:
        return []
    c = max(cnts, key=cv2.contourArea)
    x, y, bw, bh = cv2.boundingRect(c)
    if max(bw, bh) <= max_side or depth >= 2:
        a = float(cv2.countNonZero(part))
        return [(part, a)] if a >= min_area else []

    line = darkest_line(part, gray)
    if line is None:
        a = float(cv2.countNonZero(part))
        return [(part, a)] if a >= min_area else []

    pa, pb = split_at_line(part, line)
    out = []
    for sub in (pa, pb):
        sub = cv2.morphologyEx(sub, cv2.MORPH_CLOSE,
                               cv2.getStructuringElement(cv2.MORPH_ELLIPSE,
                                                         (7, 7)))
        if cv2.countNonZero(sub) < min_area:
            continue
        out.extend(split_oversize(sub, gray, max_side, min_area, depth + 1))
    if not out:
        a = float(cv2.countNonZero(part))
        return [(part, a)] if a >= min_area else []
    return out
