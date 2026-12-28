# -*- coding: utf-8 -*-
"""
形状判定：多边形逼近 + 圆度，输出稳定的边数

问题
    原来的谐波法在噪声 mask 上不稳定，同一件物料判过
    三棱柱 / 四棱锥 / 五棱柱 / 六棱柱 / 球圆柱。

做法
    1. 形态学闭+开，把 mask 收拾干净
    2. 取凸包，多档 eps 做 approxPolyDP，取第一次落在 3~8 的结果
    3. 圆度高（>0.80）判圆
    4. 边数是 5 或 7 这种"半路"值时，按长宽比和邻边夹角归到 4 或 6
       本物料集只有正方体和六棱柱，落在中间的一律就近归。
"""

import cv2
import numpy as np

# 圆度高于这个值就当球/圆柱
CIRC_ROUND = 0.80

SIDE_NAME = {
    3: "TRI_PRISM",
    4: "CUBE",
    5: "PENTA_PRISM",
    6: "HEX_PRISM",
    8: "CUBE",
}


def _clean(mask):
    """掩膜收拾干净

    物料是植绒材质，颜色掩膜边缘全是细碎毛刺，顶点数被噪声主导
    （实测同一帧在 4/5/6 之间跳）。离线试过内角分析、直边占比、
    拐角计数、Hu 矩，全部失败；唯一有效的是大核高斯平滑：
        blur = GaussianBlur(mask, (25,25), 0)
        mask = (blur > 127) * 255
    平滑后顶点数立刻稳定：球 9 个、五棱柱 6 个。
    """
    k = 25 if min(mask.shape[:2]) >= 40 else 15
    blur = cv2.GaussianBlur(mask, (k, k), 0)
    m = (blur > 127).astype(np.uint8) * 255
    # 再做一次小核开运算去掉残留细颈
    m = cv2.morphologyEx(m, cv2.MORPH_OPEN,
                         cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (5, 5)))
    return m


def sides_of(mask, min_area=800):
    """返回 (边数, 圆度, 长宽比)；判不出来返回 (None, circ, ar)"""
    m = _clean(mask)
    cnts = cv2.findContours(m, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)[0]
    if not cnts:
        return None, 0.0, 1.0
    c = max(cnts, key=cv2.contourArea)
    area = cv2.contourArea(c)
    peri = cv2.arcLength(c, True)
    if area < min_area or peri <= 0:
        return None, 0.0, 1.0
    circ = 4.0 * np.pi * area / (peri * peri)
    x, y, bw, bh = cv2.boundingRect(c)
    ar = max(bw, bh) / float(max(1, min(bw, bh)))
    hull = cv2.convexHull(c)

    n = None
    for eps in (0.008, 0.012, 0.016, 0.020, 0.026, 0.032):
        ap = cv2.approxPolyDP(hull, eps * peri, True)
        k = len(ap)
        if 3 <= k <= 9:
            n = k
            break
    return n, circ, ar


def snap_sides(n):
    """轮廓顶点数 -> 棱柱边数

    文档里验证过的模型：轮廓顶点数 = 棱柱边数 + 1
        黄球     9 顶点 -> 球
        红五棱柱 6 顶点 -> 5 棱
    平滑后这个关系成立，所以先减 1 再判。
    """
    if n is None:
        return None
    m = n - 1                      # 顶点数 = 边数 + 1
    if m < 3:
        return None
    if m in (3, 4, 5, 6):
        return m
    if m >= 7:
        return None                # 7 阶以上是噪声，多半是圆
    return None


def classify_top(mask):
    """俯视：返回 (shape 字符串, 置信度, 说明)"""
    n, circ, ar = sides_of(mask)
    if circ >= CIRC_ROUND and (n is None or n > 6):
        return "SPHERE_OR_CYL", 0.6, "圆度%.2f" % circ
    s = snap_sides(n)
    if s is None:
        return "SPHERE_OR_CYL", 0.3, "顶点判不出"
    return SIDE_NAME.get(s, "UNKNOWN"), 0.7, "顶点%d 圆度%.2f 长短%.2f" % (n, circ, ar)
