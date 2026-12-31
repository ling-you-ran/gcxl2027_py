# -*- coding: utf-8 -*-
"""
形状几何判别（棱柱 / 棱锥 / 圆 类）

核心思路 —— 两个摄像头各擅长一件事
    顶视(竖直向下)  没有透视畸变，轮廓顶点数 == 底面多边形边数，数边最准
    侧视(倾斜)      能看到侧面是否向上收窄，"锥度"判棱锥/棱柱最准

所以最终判别 = 顶视给"几边形" + 侧视给"锥还是柱"

单独一个摄像头也能出结果，只是置信度降低。

【为什么之前判不对】
物料是植绒材质，颜色掩膜边缘全是毛刺，轮廓被噪声主导。
必须先对大核高斯平滑掩膜再取轮廓（clean_mask），这一步是全部形状判据可行的前提。
"""

import math
from collections import Counter

import cv2
import numpy as np

# ---- 可调参数（现场按物料微调）----
MASK_BLUR = 25          # 掩膜平滑核，越大越平滑，毛刺多就加大
POLY_EPS = 3.0          # 多边形近似精度，占周长百分比
MIN_AREA = 1200
MAX_AREA_FRAC = 0.12

CIRC_CIRCLE = 0.70      # 圆度阈值
CIRC_STRONG = 0.82      # 强圆（球）
N_CIRCLE = 7            # 圆弧的最小顶点数

# 顶视区分"尖顶棱锥"与"平顶棱柱"（现场实测）
#   五棱柱 circ≈0.73 凸包边 5 / 四棱锥 circ≈0.46 凸包边 4 / 球 circ≈0.53 凸包边 7
# 圆度低于 CIRC_POINTED 且底边数 3~5 才判棱锥；
# 底边数是曲线时（球）会给出 7 个以上顶点，不会被误判成棱锥。
CIRC_POINTED = 0.55
HULL_EPS = 0.015        # 凸包多边形近似精度（占周长比例），越细越能保住五边形的角
HULL_AREA_TOL = 0.02    # 用 n 边形拟合凸包允许的面积误差
HULL_MAX_SIDES = 9      # 拟合上限；圆会逼到 >=7，从而归入圆类

# 锥度 = 下半部(40%~80%高度)宽度 / 最下带宽度
TAPER_PYRAMID = 0.72    # 低于此值判棱锥（棱锥实测约 0.55~0.65）
TAPER_MARGIN = 0.10     # 落在阈值 ±margin 内视为不确定

STRAIGHT_CYL = 0.32     # 直边占比高于此值更像圆柱（侧壁竖直）


# --------------------------------------------------------------------------
# 掩膜清理
# --------------------------------------------------------------------------
def clean_mask(mask, k=MASK_BLUR):
    """大核高斯平滑后重新二值化：抹掉植绒纹理产生的边缘毛刺"""
    if mask is None:
        return None
    m = mask
    if m.dtype != np.uint8:
        m = m.astype(np.uint8)
    b = cv2.GaussianBlur(m, (k, k), 0)
    return (b > 127).astype(np.uint8) * 255


def main_contour(mask, k=MASK_BLUR):
    mc = clean_mask(mask, k)
    if mc is None:
        return None
    cs = cv2.findContours(mc, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)[0]
    if not cs:
        return None
    return max(cs, key=cv2.contourArea)


# --------------------------------------------------------------------------
# 特征
# --------------------------------------------------------------------------
def width_profile(contour, bands=5):
    """
    把物体按 bbox 高度切成若干横带，返回每带内掩膜的中位宽度。
    棱柱各带宽度接近；棱锥顶部窄、底部宽。
    """
    x, y, w, h = cv2.boundingRect(contour)
    filled = np.zeros((h, w), np.uint8)
    cv2.drawContours(filled, [contour - [x, y]], -1, 255, -1)
    widths = []
    step = max(1, h // bands)
    for i in range(bands):
        y0 = i * step
        y1 = min(h, y0 + step) if i < bands - 1 else h
        if y1 <= y0:
            widths.append(0.0)
            continue
        seg = filled[y0:y1]
        row_w = (seg > 0).sum(axis=1)
        widths.append(float(np.median(row_w)) if len(row_w) else 0.0)
    return widths


def features(mask, view="side", k=MASK_BLUR):
    """
    返回特征字典；掩膜无效时返回 None

    字段
        n        多边形顶点数（平滑后）
        circ     圆度 4πA/P²
        fill     面积/外接框面积
        conv     面积/凸包面积（实心度）
        ar       外接框高宽比
        straight 直边占比
        taper    上带宽度/下带宽度（侧视才有意义）
        area     像素面积
    """
    c = main_contour(mask, k)
    if c is None:
        return None
    a = cv2.contourArea(c)
    if a < MIN_AREA:
        return None

    peri = cv2.arcLength(c, True)
    if peri <= 0:
        return None
    circ = 4 * math.pi * a / (peri * peri)

    ap = cv2.approxPolyDP(c, POLY_EPS / 100.0 * peri, True).reshape(-1, 2)
    n = len(ap)

    x, y, w, h = cv2.boundingRect(c)
    bbox_area = float(max(1, w * h))
    fill = a / bbox_area

    hull = cv2.convexHull(c)
    ha = cv2.contourArea(hull)
    conv = a / ha if ha > 0 else 0.0

    ar = float(h) / float(max(1, w))

    # 直边占比
    st = 0.0
    if n >= 2:
        for i in range(n):
            seg = float(np.hypot(*(ap[(i + 1) % n] - ap[i])))
            if seg > 0.12 * peri:
                st += seg
        st /= peri

    widths = width_profile(c)
    taper = 1.0
    if view == "side" and len(widths) >= 5:
        # 只用下半部的宽度比。
        # 侧视相机是斜上方拍的，棱柱的顶面会出现在轮廓最上面几带，
        # 顶面本身在透视下比底面窄，若拿"最上带/最下带"当锥度，
        # 棱柱会被误判成棱锥。改用 40%~80% 高度处的宽度和最下带比：
        #   棱柱下半部是竖直侧壁，比值≈1
        #   棱锥侧壁一路收窄，比值≈0.55~0.65
        bot = widths[4]
        if bot <= 1e-6:
            bot = widths[3]
        if bot > 1e-6:
            taper = min(widths[2], widths[3]) / bot

    return dict(n=n, circ=float(circ), fill=float(fill), conv=float(conv),
                ar=ar, straight=float(st), taper=float(taper),
                area=float(a), box=(int(x), int(y), int(w), int(h)),
                widths=[round(v, 1) for v in widths], view=view)


# --------------------------------------------------------------------------
# 单视图判别
# --------------------------------------------------------------------------
CIRCLE_FAMILY_TOP = ("SPHERE_OR_CYL", 0.62)


def _sides_from(n, view):
    """
    轮廓顶点数 -> 底面多边形边数

    侧视：斜视时轮廓 = 顶面 n 个顶点 + 底部可见 1 个 => 边数 = n - 1
    顶视：正对顶面，轮廓顶点数就是边数 => 边数 = n
    """
    return n - 1 if view == "side" else n


def _resample(cnt, n=160):
    """按弧长把轮廓重采样成固定点数，便于逐点算转角"""
    pts = cnt.reshape(-1, 2).astype(np.float32)
    if len(pts) < 8:
        return None
    d = np.sqrt(((np.roll(pts, -1, axis=0) - pts) ** 2).sum(1))
    cum = np.concatenate([[0], np.cumsum(d)])
    total = cum[-1]
    if total <= 0:
        return None
    out = np.zeros((n, 2), np.float32)
    j = 0
    for i, t in enumerate(np.linspace(0, total, n, endpoint=False)):
        while j < len(cum) - 2 and cum[j + 1] < t:
            j += 1
        seg = cum[j + 1] - cum[j]
        r = 0.0 if seg <= 0 else (t - cum[j]) / seg
        out[i] = pts[j] * (1 - r) + pts[(j + 1) % len(pts)] * r
    return out


def count_corners(cnt, k=10, thresh=42.0, min_sep_frac=0.08):
    """
    数轮廓上的"尖角"

    比 approxPolyDP 稳：圆角处 epsilon 稍变就会多一个或少一个顶点，
    而转角法看的是"这里到底有多尖"。圆一路都是接近 180°，
    根本数不出角，天然和棱柱分开（实测圆柱外轮廓角数=0）。
    """
    pts = _resample(cnt)
    if pts is None:
        return 0
    n = len(pts)
    cand = []
    for i in range(n):
        a = pts[(i - k) % n] - pts[i]
        b = pts[(i + k) % n] - pts[i]
        na, nb = np.linalg.norm(a), np.linalg.norm(b)
        if na < 1e-6 or nb < 1e-6:
            continue
        cosv = float(np.clip(np.dot(a, b) / (na * nb), -1, 1))
        ang = 180.0 - float(np.degrees(np.arccos(cosv)))
        if ang >= thresh:
            cand.append((ang, i))
    if not cand:
        return 0
    cand.sort(reverse=True)
    min_sep = int(min_sep_frac * n)
    picked = []
    for _, i in cand:
        if all(min(abs(i - j), n - abs(i - j)) >= min_sep for j in picked):
            picked.append(i)
    return len(picked)


def _internal_edge_density(mask, gray):
    """掩膜内部的 Canny 边缘密度：棱锥的 4 条棱线会让它明显偏高"""
    if mask is None or gray is None:
        return 0.0
    er = cv2.erode(mask, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (11, 11)))
    if er.sum() < 5000:
        er = mask
    sel = er > 0
    if not sel.any():
        return 0.0
    edges = cv2.Canny(gray, 20, 60)
    return float(((edges > 0) & sel).sum()) / max(1, sel.sum()) * 100.0


def radial_harmonics(mask, nb=360, kmax=10):
    """
    径向签名谐波：数多边形边数的核心判据

    把轮廓按极角采样成半径序列 r(θ)，归一化后做 FFT。
    正 N 边形的 r(θ) 有 N 次对称性，第 N 次谐波出现尖峰：
        红五棱柱实测 k5=0.066，而 k4=0.007、k6=0.006（9 倍）
    圆则谱线平滑衰减，没有任何局部尖峰：
        蓝圆柱实测 0.080 → 0.047 → 0.016 → 0.004

    这个判据对毛边稳健：噪声摊到整个频谱，不会在某一阶堆出尖峰；
    旋转只改相位不改幅度，所以天然旋转不变。
    """
    # 必须用 CHAIN_APPROX_NONE：SIMPLE 会把直边压成两个点，
    # 正方形轮廓只剩 24 个点，360 个角度桶空掉 336 个，插值后谱线全废。
    mc = clean_mask(mask)
    if mc is None:
        return None
    cnts = cv2.findContours(mc, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)[0]
    if not cnts:
        return None
    cnt = max(cnts, key=cv2.contourArea)

    pts = cnt.reshape(-1, 2).astype(np.float32)
    M = cv2.moments(cnt)
    if M["m00"] <= 0:
        return None
    cx, cy = M["m10"] / M["m00"], M["m01"] / M["m00"]

    # 白化归一化：去掉透视拉伸和旋转
    #
    # 镜头不是正对着每件物料，偏轴的物件会被拉长，实测二阶谐波能到 0.44，
    # 把所有高阶谐波都盖住。用边界点的协方差矩阵做白化，
    # 拉伸和旋转一起消掉，多边形恢复成正多边形，谐波峰才显现。
    d = pts - np.array([cx, cy], np.float32)
    cov = np.cov(d.T)
    try:
        w, v = np.linalg.eigh(cov)
        w = np.maximum(w, 1e-6)
        white = v @ np.diag(1.0 / np.sqrt(w)) @ v.T
        d = d @ white.T
    except Exception:
        pass

    r = np.sqrt((d * d).sum(1))
    th = (np.arctan2(d[:, 1], d[:, 0]) + 2 * np.pi) % (2 * np.pi)
    bins = (th / (2 * np.pi) * nb).astype(np.int32) % nb

    sig = np.zeros(nb, np.float32)
    for i in range(nb):
        sel = bins == i
        if sel.any():
            sig[i] = r[sel].max()
    if (sig == 0).any():
        idx = np.where(sig > 0)[0]
        if len(idx) < 3:
            return None
        sig = np.interp(np.arange(nb), idx, sig[idx], period=nb)

    m = float(sig.mean())
    if m <= 0:
        return None
    sig = sig / m - 1.0
    f = np.abs(np.fft.rfft(sig)) / len(sig) * 2.0
    return f[:kmax + 1]


def peak_sides(mag, kmin=3, kmax=6, ratio=2.0, floor=0.03):
    """
    从谐波谱里找"几边形"

    判据（三条同时满足）
        1. 局部极大：比左右两阶都大
           圆形谱线单调衰减，没有局部峰，这条直接挡掉
        2. 幅值 >= ratio × 中位数（1~10 阶）
           用中位数而不是相邻两阶，是为了容忍泄漏 ——
           实测方块 k=4 幅 0.283，但 k=3 泄漏到 0.150，
           要求"4 倍相邻"就永远判不出来
        3. 幅值 >= floor

    返回 (k, 幅值, 比值)，找不到返回 (None, 最大幅值, 最大比值)
    """
    if mag is None or len(mag) < 8:
        return None, 0.0, 0.0

    seg = mag[1:11]
    med = float(np.median(seg))
    base = max(med, 1e-6)

    best_k, best_v, best_r = None, 0.0, 0.0
    for k in range(kmin, kmax + 1):
        v = float(mag[k])
        if v < floor:
            continue
        # 必须比左右两阶都大
        if v <= float(mag[k - 1]) or v <= float(mag[k + 1]):
            continue
        r = v / base
        if r > best_r:
            best_k, best_v, best_r = k, v, r

    if best_k is None or best_r < ratio:
        return None, best_v, best_r
    return best_k, best_v, best_r


def _hull_sides(mask, eps=0.01):
    """外轮廓凸包的边数（保留做参考，主判据已改为 count_corners）"""
    if mask is None:
        return 0
    cnts = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)[0]
    if not cnts:
        return 0
    c = max(cnts, key=cv2.contourArea)
    hull = cv2.convexHull(c)
    hp = cv2.arcLength(hull, True)
    if hp <= 0:
        return 0
    return len(cv2.approxPolyDP(hull, eps * hp, True))


def topface_sides(mask, gray, q=70):
    """
    只数"顶面"的边数

    俯视有倾斜时，棱柱的外轮廓 = 顶面 + 侧面，会多出角：
    五棱柱外轮廓到 6~7 边，直接数轮廓必然错。
    但顶面是同一个平面，亮度最均匀也最亮，按亮度的 q 分位切出来再数边，
    五棱柱就能稳定得到 5。
    """
    if mask is None or gray is None:
        return 0
    # 顶面提取前先平滑掩膜，去掉毛刺，否则顶面边界是锯齿
    mc = clean_mask(mask)
    if mc is None:
        return 0
    vals = gray[mc > 0]
    if vals.size < 200:
        return 0
    thr = np.percentile(vals, q)
    tf = ((gray >= thr) & (mc > 0)).astype(np.uint8) * 255
    tf = cv2.morphologyEx(tf, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8), 1)
    tf = cv2.morphologyEx(tf, cv2.MORPH_CLOSE,
                          cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (7, 7)))
    cnts = cv2.findContours(tf, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)[0]
    if not cnts:
        return 0
    c = max(cnts, key=cv2.contourArea)
    if cv2.contourArea(c) < 300:
        return 0
    hull = cv2.convexHull(c)
    hp = cv2.arcLength(hull, True)
    if hp <= 0:
        return 0
    counts = []
    for e in (0.012, 0.015, 0.020, 0.025, 0.030):
        n = len(cv2.approxPolyDP(hull, e * hp, True))
        if 3 <= n <= 8:
            counts.append(n)
    if not counts:
        return len(cv2.approxPolyDP(hull, 0.03 * hp, True))
    # 投票：五边形的圆角在某一档会被吃掉一个角，多数票能压住
    cnt = Counter(counts)
    return cnt.most_common(1)[0][0]


def center_contrast(mask, gray):
    """顶视圆轮廓的「中心 vs 环带」亮度比。

    圆锥从顶上看是个圆，但中心有锥尖（暗点/亮斑），比值明显偏离 1；
    球/圆柱的顶面基本均匀（实测 1.05 左右）。实测圆锥 0.89。
    仅用于「顶视无谐波峰的圆」这一类里的圆锥/球区分。
    """
    if mask is None or gray is None:
        return 1.0
    ys, xs = np.where(mask > 0)
    if len(xs) < 50:
        return 1.0
    cy, cx = ys.mean(), xs.mean()
    rr = np.hypot(xs - cx, ys - cy)
    R = float(rr.max())
    if R <= 1e-6:
        return 1.0
    v = gray[ys, xs].astype(np.float32)
    c = float(v[rr < 0.2 * R].mean())
    ring = float(v[(rr > 0.35 * R) & (rr < 0.7 * R)].mean())
    return c / (ring + 1e-6)


def classify_one(mask, view="side", k=MASK_BLUR, gray=None):
    """
    单视图判别，返回 dict
        shape       形状键（可能是 SPHERE_OR_CYL 这类待融合的中间态）
        conf        置信度 0..1
        sides       推得的边数（int 或 None）
        is_pyramid  True/False/None（仅侧视可判）
        why         说明
        feats       特征
    """
    f = features(mask, view, k)
    if f is None:
        return dict(shape="UNKNOWN", conf=0.0, sides=None, is_pyramid=None,
                    why="掩膜太小或为空", feats=None)

    n, circ, ar = f["n"], f["circ"], f["ar"]
    taper, straight = f["taper"], f["straight"]

    # ---------- 顶视：谐波判边数（必须放最前面）----------
    # 侧视区分不了球和圆柱、也数不准底面边数；顶视没有透视畸变。
    # 注意必须在"圆类"之前：毛边会让 approxPolyDP 顶点数虚高、
    # 圆度也偏高，红色五棱柱会先被那个分支当成圆返回，永远走不到这里。
    if view == "top":
        mag = radial_harmonics(mask)
        k, kv, kr = peak_sides(mag)
        edge = _internal_edge_density(mask, gray)

        # 1) 没有尖峰 = 圆（实测圆柱谱线平滑衰减，无局部峰）
        if k is None:
            if gray is not None and center_contrast(mask, gray) < 0.95:
                return dict(shape="CONE", conf=0.70, sides=0,
                            is_pyramid=False,
                            why="顶视 圆 + 中心锥尖暗斑 (%.2f) -> 圆锥"
                                % center_contrast(mask, gray), feats=f)
            return dict(shape="SPHERE_OR_CYL", conf=0.66, sides=0,
                        is_pyramid=False,
                        why="顶视 无谐波峰(圆) circ=%.2f 峰比=%.1f"
                            % (circ, kr), feats=f)

        # 2) 有尖峰且有内部棱线 = 尖顶棱锥（底边数就是谐波阶数）
        if (circ < CIRC_POINTED and edge >= 0.45) or (circ < 0.70 and edge >= 2.5):
            key = {3: "TRI_PYRAMID", 4: "SQUARE_PYRAMID"}.get(k, "PYRAMID")
            return dict(shape=key, conf=0.76, sides=k, is_pyramid=True,
                        why="顶视 尖顶 k=%d 幅%.3f 棱%.2f 比%.1f"
                            % (k, kv, edge, kr), feats=f)

        # 2.5) k=3 但轮廓直边占比低 = 圆锥（侧面是弧线，不是三棱柱的直边）
        if k == 3 and f["straight"] < 0.88:
            return dict(shape="CONE", conf=0.62, sides=3, is_pyramid=False,
                        why="顶视 k=3 直边占比%.2f → 圆锥" % f["straight"],
                        feats=f)

        # 3) 平顶棱柱：谐波阶数就是边数
        key = {3: "TRI_PRISM", 4: "CUBE", 5: "PENTA_PRISM",
               6: "HEX_PRISM"}.get(k, "UNKNOWN")
        return dict(shape=key, conf=0.76, sides=k, is_pyramid=False,
                    why="顶视 平顶 k=%d 幅%.3f 棱%.2f 比%.1f"
                        % (k, kv, edge, kr), feats=f)

    # ---------- 圆类 ----------
    if circ >= CIRC_CIRCLE and n >= N_CIRCLE:
        # 侧视区分球和圆柱：
        #   球的外接框填充率约 π/4=0.785，高宽比≈1
        #   圆柱侧影是接近填满的矩形，填充率≈1 且明显高于宽
        # 不用"直边占比"——圆被多边形近似成八边形后每段正好 12.5%，
        # 会被误判成直边。
        fill = f["fill"]
        if fill >= 0.92 and ar >= 1.08:
            return dict(shape="CYLINDER", conf=0.78, sides=0,
                        is_pyramid=False,
                        why="侧视 矩形填满 fill=%.2f ar=%.2f" % (fill, ar),
                        feats=f)
        if circ >= CIRC_STRONG and fill < 0.90:
            return dict(shape="SPHERE", conf=0.82, sides=0,
                        is_pyramid=False,
                        why="侧视 强圆 fill=%.2f circ=%.2f" % (fill, circ),
                        feats=f)
        return dict(shape="SPHERE" if fill < 0.92 else "CYLINDER",
                    conf=0.60, sides=0, is_pyramid=False,
                    why="侧视 圆类 fill=%.2f ar=%.2f" % (fill, ar), feats=f)

    # ---------- 侧视矩形侧影：圆柱/方柱/棱柱侧面，必须靠顶视区分 ----------
    # 不再限制高宽比：矮胖的圆柱、扁平的方柱侧影同样是矩形，
    # 之前要求 ar>=1.05 会把矮圆柱误判成三棱柱。
    if view == "side" and f["fill"] >= 0.93 and n <= 4:
        return dict(shape="AMBIG_RECT", conf=0.55, sides=None,
                    is_pyramid=False,
                    why="侧视 矩形侧影 fill=%.2f ar=%.2f，需顶视" % (f["fill"], ar),
                    feats=f)

    sides = _sides_from(n, view)

    # ---------- 侧视判锥/柱 ----------
    is_pyr = None
    if view == "side" and len(f["widths"]) >= 3:
        if taper < TAPER_PYRAMID - TAPER_MARGIN:
            is_pyr = True
        elif taper > TAPER_PYRAMID + TAPER_MARGIN:
            is_pyr = False

    if view == "side" and is_pyr is True:
        # 侧视的轮廓（三角形/梯形）只能说明"是棱锥"，不能确定底边数：
        # 三棱锥和四棱锥的侧影都是收窄的三角形。
        # 底边数必须由顶视给，所以这里返回中间态 PYRAMID 并置 sides=None。
        return dict(shape="PYRAMID", conf=0.66, sides=None,
                    is_pyramid=True,
                    why="侧视 收窄 taper=%.2f n=%d，底边数需顶视" % (taper, n),
                    feats=f)

    # ---------- 棱柱 / 正方体 ----------
    conf = 0.70 if view == "top" else 0.62
    if sides == 3:
        key = "TRI_PRISM"
    elif sides == 4:
        key = "CUBE" if ar < 1.35 else "BOX"
    elif sides == 5:
        key = "PENTA_PRISM"
    elif sides >= 6:
        key = "HEX_PRISM"
    else:
        return dict(shape="UNKNOWN", conf=0.2, sides=sides, is_pyramid=is_pyr,
                    why="边数异常 n=%d" % n, feats=f)

    return dict(shape=key, conf=conf, sides=sides, is_pyramid=is_pyr,
                why="%s 边=%d n=%d taper=%.2f" % (view, sides, n, taper), feats=f)


# --------------------------------------------------------------------------
# 双视图融合
# --------------------------------------------------------------------------
def fuse(side_res, top_res):
    """
    融合两个视图的结果

    规则优先级
      1. 顶视给出边数 + 侧视给出锥/柱 => 直接合成（最可靠）
      2. 只有顶视：圆类 => 无法区分球/圆柱，退化为侧视结果或给球
      3. 只有侧视：直接用侧视结论，置信度打折
      4. 两视图冲突：以边数一致的那个为准，否则取置信度高者
    """
    s = side_res or {}
    t = top_res or {}
    s_shape, s_conf = s.get("shape", "UNKNOWN"), s.get("conf", 0.0)
    t_shape, t_conf = t.get("shape", "UNKNOWN"), t.get("conf", 0.0)

    # --- 圆锥：顶视已经认出来了（圆+中心锥尖 或 k3 低直边），优先采信 ---
    if t_shape == "CONE" or s_shape == "CONE":
        return dict(shape="CONE", conf=max(0.62, max(s_conf, t_conf)),
                    sides=3, is_pyramid=False,
                    why="圆锥（%s 说出 CONE）" % ("顶视" if t_shape == "CONE" else "侧视"))

    # --- 圆类 ---
    if t_shape == "SPHERE_OR_CYL":
        if s_shape in ("SPHERE", "CYLINDER"):
            # 侧视能区分球和圆柱，取侧视
            return dict(shape=s_shape, conf=min(0.92, 0.5 + s_conf * 0.5),
                        why="顶视圆 + 侧视%s" % s_shape,
                        sides=0, is_pyramid=False)
        if s_shape == "AMBIG_RECT":
            # 圆柱侧影是矩形、顶视是圆：只有这个组合才是圆柱
            return dict(shape="CYLINDER", conf=0.84, sides=0,
                        is_pyramid=False,
                        why="顶视圆 + 侧视矩形 -> 圆柱")
        # 顶视说圆、侧视却数出了多边形：顶视多是把棱柱的顶面看成圆
        # （作物料靠边、掩膜带毛刺时很常见），这时信侧视，置信度打折。
        _POLY = ("TRI_PRISM", "CUBE", "PENTA_PRISM", "HEX_PRISM",
                 "TRI_PYRAMID", "SQUARE_PYRAMID", "BOX")
        if s_shape in _POLY and s_conf >= 0.55:
            return dict(shape=s_shape, conf=max(0.50, s_conf - 0.15), sides=None,
                        is_pyramid=s_shape in ("TRI_PYRAMID", "SQUARE_PYRAMID"),
                        why="顶视圆 + 侧视%s -> 信侧视" % s_shape)
        return dict(shape="SPHERE", conf=0.55, sides=0, is_pyramid=False,
                    why="仅顶视圆，按球处理")
    if s_shape in ("SPHERE", "CYLINDER") and t_conf < 0.5:
        return dict(shape=s_shape, conf=s_conf * 0.9, sides=0,
                    is_pyramid=False, why="仅侧视判圆")

    # --- 侧视矩形侧影：靠顶视区分圆柱/方柱 ---
    if s_shape == "AMBIG_RECT":
        if t_shape in ("TRI_PYRAMID", "SQUARE_PYRAMID", "PYRAMID"):
            # 侧影接近矩形但顶视明确看出尖顶，以顶视为准
            return dict(shape=t_shape, conf=t_conf, sides=t.get("sides"),
                        is_pyramid=True, why="侧视矩形 + 顶视尖顶 -> %s" % t_shape)
        if t_shape == "SPHERE_OR_CYL":
            return dict(shape="CYLINDER", conf=0.84, sides=0,
                        is_pyramid=False, why="侧视矩形 + 顶视圆 -> 圆柱")
        sides_top = t.get("sides")
        if sides_top and sides_top > 0:
            # 棱柱的侧面看起来也是矩形，所以顶视的边数决定是哪种棱柱
            key = {3: "TRI_PRISM", 4: "CUBE", 5: "PENTA_PRISM",
                   6: "HEX_PRISM"}.get(sides_top, "HEX_PRISM")
            return dict(shape=key, conf=0.84, sides=sides_top,
                        is_pyramid=False,
                        why="侧视矩形 + 顶视 %d 边 -> %s" % (sides_top, key))
        return dict(shape="UNKNOWN", conf=0.40, sides=None,
                    is_pyramid=False,
                    why="仅侧视矩形，无法区分圆柱/方柱，需顶视")

    # --- 棱柱/棱锥：顶视给边数，侧视给锥柱 ---
    sides_top = t.get("sides")
    sides_side = s.get("sides")
    is_pyr = s.get("is_pyramid")
    # 侧视看不出锥/柱时，听顶视的（顶视能直接看到尖顶或平顶）
    if is_pyr is None and t.get("is_pyramid") is not None:
        is_pyr = t.get("is_pyramid")

    sides = None
    if sides_top and sides_top > 0 and sides_side and sides_side > 0:
        if sides_top == sides_side:
            sides = sides_top
            agree = True
        else:
            # 冲突：顶视无透视畸变，更可信
            sides = sides_top
            agree = False
    elif sides_top and sides_top > 0:
        sides = sides_top
        agree = None
    elif sides_side and sides_side > 0:
        sides = sides_side
        agree = None

    if sides is None:
        best = max([(s_conf, s_shape), (t_conf, t_shape)])
        return dict(shape=best[1], conf=best[0] * 0.8, sides=None,
                    is_pyramid=is_pyr, why="边数不明，取高置信度")

    prism_shape = {3: "TRI_PRISM", 4: "CUBE",
                   5: "PENTA_PRISM", 6: "HEX_PRISM"}.get(sides, "HEX_PRISM")
    if is_pyr is True:
        if sides == 3:
            shape = "TRI_PYRAMID"
        elif sides == 4:
            shape = "SQUARE_PYRAMID"
        else:
            shape = "PYRAMID"
    elif is_pyr is False:
        shape = prism_shape
    else:
        # 锥柱不明：按棱柱先给，置信度打折
        shape = prism_shape

    conf = 0.88 if agree is True else (0.78 if agree is None else 0.62)
    if is_pyr is None:
        conf *= 0.85
    why = "边=%s 锥=%s %s" % (sides, is_pyr,
                              "双视一致" if agree is True else
                              ("仅单视" if agree is None else "双视冲突取顶视"))
    return dict(shape=shape, conf=round(conf, 2), sides=sides,
                is_pyramid=is_pyr, why=why)


def classify(side_mask=None, top_mask=None, side_gray=None, top_gray=None):
    """对外主入口：给两个视图的掩膜，返回融合结果

    gray 传进来才能用"顶面数边"（俯视倾斜时外轮廓会把侧面也算进去）。
    """
    s = classify_one(side_mask, "side", gray=side_gray) if side_mask is not None else None
    t = classify_one(top_mask, "top", gray=top_gray) if top_mask is not None else None
    if s is None and t is None:
        return dict(shape="UNKNOWN", conf=0.0, sides=None, is_pyramid=None,
                    why="无掩膜")
    if s is None:
        # 只有顶视：保留 SPHERE_OR_CYL 这个中间态，不要提前坍缩成 SPHERE，
        # 否则融合时就看不到"顶视没数出边"这个信息，侧视的多边形结论会被丢掉。
        t["why"] = "仅顶视 " + t.get("why", "")
        return t
    if t is None:
        s["why"] = "仅侧视 " + s.get("why", "")
        return s
    return fuse(s, t)
