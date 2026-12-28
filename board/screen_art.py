# -*- coding: utf-8 -*-
"""
把图片变成串口屏能画的矩形序列

串口屏没有多边形填充、也没有图片以外的位图显示方式（图片库要重烧固件）。
但任何图片都能按行切成一串横条，用 fill 指令画出来：

    每行找连续同色段 -> 再把上下相邻、位置相同的段合并成更高的矩形

平涂的面上大片区域会合并成一个大矩形，所以指令数远小于像素数。
一张 36x36 的图标一般 60~120 条指令，比逐像素省两个数量级。

染色
    图标存的是亮度图（灰度），运行时乘上物料颜色，
    所以一张图能染成红球/蓝球/黄球，不用每种颜色存一张。
"""

import os
import sys

import cv2
import numpy as np

ICON_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "art")

_cache = {}


def load_lumi(shape, size):
    """读亮度图并缩放到 size x size；没有这个形状返回 None"""
    key = (shape, size)
    if key in _cache:
        return _cache[key]
    path = os.path.join(ICON_DIR, "lumi_%s.png" % str(shape).upper())
    if not os.path.exists(path):
        _cache[key] = None
        return None
    g = cv2.imdecode(np.fromfile(path, dtype=np.uint8), cv2.IMREAD_GRAYSCALE)
    if g is None:
        _cache[key] = None
        return None
    if g.shape[0] != size or g.shape[1] != size:
        g = cv2.resize(g, (size, size), interpolation=cv2.INTER_AREA)
    _cache[key] = g
    return g


def rgb565(r, g, b):
    r = max(0, min(31, int(r) >> 3))
    g = max(0, min(63, int(g) >> 2))
    b = max(0, min(31, int(b) >> 3))
    return (r << 11) | (g << 5) | b


def hex_to_bgr(h):
    """0xRRGGBB -> (b,g,r)"""
    return ((h & 0xFF), (h >> 8) & 0xFF, (h >> 16) & 0xFF)


def rects_from_lumi(lum, levels=7, alpha_min=0.10):
    """
    亮度图 -> [(x, y, w, h, level01)]

    levels     把亮度量化成几档，档越少指令越少
    alpha_min  低于这个亮度的像素当作透明（背景）
    """
    a = lum.astype(np.float32) / 255.0
    q = np.rint(a * (levels - 1)).astype(np.int16)
    q[a < alpha_min] = -1                    # 透明
    H, W = q.shape

    # 逐行找同色段
    rows = []
    for y in range(H):
        runs = []
        x = 0
        while x < W:
            v = q[y, x]
            x2 = x
            while x2 + 1 < W and q[y, x2 + 1] == v:
                x2 += 1
            if v >= 0:
                runs.append((x, x2 - x + 1, int(v)))
            x = x2 + 1
        rows.append(runs)

    # 上下合并同位置段
    open_rects = {}
    out = []
    for y, runs in enumerate(rows):
        cur = set()
        for (x, w, v) in runs:
            k = (x, w, v)
            if k in open_rects:
                open_rects[k][1] += 1
            else:
                open_rects[k] = [y, 1]
            cur.add(k)
        for k in list(open_rects):
            if k not in cur:
                y0, h = open_rects.pop(k)
                out.append((k[0], y0, k[1], h, k[2]))
    for k, (y0, h) in open_rects.items():
        out.append((k[0], y0, k[1], h, k[2]))
    return out


def icon_rects(shape, size, color_hex, levels=7):
    """
    直接给出可下发的矩形：[(x, y, w, h, rgb565)]

    color_hex  0xRRGGBB，物料颜色
    """
    lum = load_lumi(shape, size)
    if lum is None:
        return None
    b, g, r = hex_to_bgr(color_hex)
    out = []
    for (x, y, w, h, lv) in rects_from_lumi(lum, levels):
        f = lv / max(1, levels - 1)
        # 暗部不能压太暗：屏背景是黑的，太暗的面会糊进背景看不见。
        # 留 0.55 的底，保证最暗的侧面也清晰可辨。
        f = 0.55 + 0.45 * f
        out.append((x, y, w, h, rgb565(r * f, g * f, b * f)))
    return out


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    PALETTE = {
        "SPHERE": 0xFFD23C, "CUBE": 0x3C5AFF, "SQUARE_PYRAMID": 0xC8C8C8,
        "PENTA_PRISM": 0x3C3CDC, "CYLINDER": 0xE6C85A, "TRI_PYRAMID": 0x46D2E6,
        "HEX_PRISM": 0x3CD23C, "TRI_PRISM": 0xD23C3C, "BOX": 0x8C6A3C,
        "UNKNOWN": 0x808080,
    }
    print("%-16s %-8s %s" % ("形状", "尺寸", "矩形数"))
    print("-" * 34)
    for shape in PALETTE:
        for size in (32, 36, 40):
            rr = icon_rects(shape, size, PALETTE[shape])
            if rr is None:
                print("%-16s %-8s 缺图" % (shape, size))
                continue
            print("%-16s %-8d %d" % (shape, size, len(rr)))
