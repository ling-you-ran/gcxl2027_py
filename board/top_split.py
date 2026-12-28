# -*- coding: utf-8 -*-
"""
俯视识别优化：按距离变换拆开粘连的同类物料

问题
    托盘里十几个方块挤在一起，同色的连成一大片。
    轮廓法只看外轮廓 -> 一个大块 -> 面积超上限被丢弃，
    或者硬判成一个形状（实测全判成"球/圆柱"）。

做法
    距离变换后，每个物料的中心都会形成一个"峰"。
    找这些峰当种子，再把掩膜按最近种子划分，就得到一件一块。

为什么用峰而不是固定尺寸
    物料大小差不多，但透视会让远处的小一点。
    按峰分是自适应的，不用写死面积。
"""

import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

import cv2
import numpy as np

sys.stdout.reconfigure(encoding="utf-8")

import color_rules
import shape_geom


def find_peaks(mask, peak_frac=0.45, min_peak=8.0):
    """
    距离变换找每个物料的中心峰

    peak_frac  峰高阈值（相对该连通块的最大距离）
    min_peak   绝对下限，挡掉细长毛刺
    """
    dist = cv2.distanceTransform(mask, cv2.DIST_L2, 5)
    if dist.max() <= 0:
        return None, None
    t = max(dist.max() * peak_frac, min_peak)
    core = (dist >= t).astype(np.uint8)
    core = cv2.morphologyEx(core, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
    n, labels = cv2.connectedComponents(core)
    return labels, n - 1


def assign_by_nearest(mask, cores):
    """
    把掩膜像素分给最近的种子（向量化）

    老写法用 Python 循环逐块写像素，复杂度是 种子数 × 像素数，
    实测一次拆分要 3.5 秒。改成查表后是线性扫描，几十毫秒。
    """
    inv = (cores == 0).astype(np.uint8)
    _, lbl = cv2.distanceTransformWithLabels(
        inv, cv2.DIST_L2, 5, labelType=cv2.DIST_LABEL_PIXEL)

    # 种子像素处，查表把像素编号映射成种子编号
    lut = np.zeros(int(lbl.max()) + 1, np.uint8)
    sel = cores > 0
    lut[lbl[sel]] = cores[sel]

    mapped = lut[lbl]
    return np.where(mask > 0, mapped, 0).astype(np.uint8)


def split_mask(mask, peak_frac=0.45, min_area=1200):
    """把一个掩膜拆成若干件，返回 [(子掩膜, 面积), ...]"""
    if mask is None or mask.sum() == 0:
        return []
    cores, n = find_peaks(mask, peak_frac)
    if cores is None or n <= 1:
        return [(mask, float(cv2.countNonZero(mask)))]

    lab = assign_by_nearest(mask, cores)
    parts = []
    for cid in np.unique(lab):
        if cid == 0:
            continue
        sub = (lab == cid).astype(np.uint8) * 255
        sub = cv2.morphologyEx(sub, cv2.MORPH_CLOSE,
                              cv2.getStructuringElement(cv2.MORPH_ELLIPSE,
                                                        (9, 9)))
        a = float(cv2.countNonZero(sub))
        if a < min_area:
            continue
        parts.append((sub, a))
    if not parts:
        return [(mask, float(cv2.countNonZero(mask)))]
    return parts


def scan_top_split(frame, min_area=1500, peak_frac=0.45, max_area=60000):
    """
    俯视识别（拆粘连版）

    返回每件物料的 形状 / 位置 / 掩膜面积
    """
    if frame is None:
        return []
    gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
    out = []
    for cname, m in color_rules.build_masks(frame):
        # BLACK 不跳过：场上有黑色物料
        for part, area in split_mask(m, peak_frac, min_area):
            if area < min_area or area > max_area:
                continue
            # 长宽比过大的细长条不是物料（托盘边缘、反光条），直接丢
            cnts = cv2.findContours(part, cv2.RETR_EXTERNAL,
                                    cv2.CHAIN_APPROX_NONE)[0]
            if not cnts:
                continue
            c0 = max(cnts, key=cv2.contourArea)
            bx, by, bwd, bhd = cv2.boundingRect(c0)
            if max(bwd, bhd) / max(1.0, min(bwd, bhd)) > 3.5:
                continue
            # 超过单件尺寸上限的，说明框里并了两件，按最暗的分割线拆开
            import split_oversize as so
            for part, area in so.split_oversize(part, gray, min_area=min_area):
                cnts = cv2.findContours(part, cv2.RETR_EXTERNAL,
                                        cv2.CHAIN_APPROX_NONE)[0]
                if not cnts:
                    continue
                c = max(cnts, key=cv2.contourArea)
                x, y, bw, bh = cv2.boundingRect(c)
                if max(bw, bh) / max(1.0, min(bw, bh)) > 3.5:
                    continue
            M = cv2.moments(c)
            if M["m00"] <= 0:
                continue
            res = shape_geom.classify(top_mask=part, top_gray=gray)
            if res.get("conf", 0.0) <= 0.01:
                continue
            out.append(dict(color=cname, shape=res["shape"],
                            conf=float(res.get("conf", 0)),
                            area=area,
                            cx=M["m10"] / M["m00"], cy=M["m01"] / M["m00"],
                            box=(x, y, bw, bh), view="top"))
    out.sort(key=lambda d: -d["area"])
    return out
