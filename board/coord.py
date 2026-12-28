# -*- coding: utf-8 -*-
"""
托盘坐标转换

一套代码管三件事：
    图像像素  <->  托盘毫米（0~180，原点在左下角）
    托盘毫米  <->  电控轴坐标（可配偏移/缩放/镜像）

为什么两个白点就够
    托盘是 180x180 的正方形，两个白点标的是同一条边的两个角：
    两点连线给出这条边的方向和比例尺，另一条边取垂线、长度相同。
    所以不需要标四个角。

坐标约定
    原点 = 托盘左下角
    x 向右，y 向上，范围 0~180 mm
    图像坐标是 y 向下的，转换时会翻转

用法
    cal = TrayCalib.from_image(frame)          # 自动找白点标定
    x, y = cal.px_to_mm((cx, cy))              # 像素 -> 毫米
    px, py = cal.mm_to_px((x, y))              # 毫米 -> 像素
    a1, a2 = cal.to_axis(x, y)                 # 毫米 -> 电控轴
    cal.save("calib.json")                     # 存盘，下次直接 load

命令行
    python3 coord.py --selftest                # 自检（合成数据）
    python3 coord.py --image shot.jpg          # 从照片标定并打印
    python3 coord.py --image shot.jpg --save calib.json
"""

import json
import math
import os
import sys

import cv2
import numpy as np

TRAY_MM = 180.0

# 白点判据
MARK_S_MAX = 110
MARK_V_MIN = 190
MARK_MIN_AREA = 60
MARK_MAX_AREA = 900
MARK_MIN_SEP_FRAC = 0.30


# ---------------------------------------------------------------- 白点检测
def find_white_blobs(frame):
    """返回左半区的小白块 [(cx, cy, area)]"""
    hsv = cv2.cvtColor(frame, cv2.COLOR_BGR2HSV)
    S, V = hsv[..., 1], hsv[..., 2]
    m = (((S <= MARK_S_MAX) & (V >= MARK_V_MIN)).astype(np.uint8)) * 255
    m = cv2.morphologyEx(m, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8), 1)
    m = cv2.morphologyEx(m, cv2.MORPH_CLOSE,
                         cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (5, 5)))
    out = []
    for c in cv2.findContours(m, cv2.RETR_EXTERNAL,
                              cv2.CHAIN_APPROX_SIMPLE)[0]:
        a = cv2.contourArea(c)
        if a < MARK_MIN_AREA or a > MARK_MAX_AREA:
            continue
        x, y, bw, bh = cv2.boundingRect(c)
        out.append((x + bw / 2.0, y + bh / 2.0, a))
    return out


def find_markers(frame):
    """
    找一对白色角点，返回 (p1, p2) 或 None

    两点必须在同一条水平线或同一条竖直线上（|dy|<18 或 |dx|<18），
    且间距足够大。满足条件的配对里取间距最大的。
    """
    h, w = frame.shape[:2]
    blobs = find_white_blobs(frame)
    if len(blobs) < 2:
        return None
    min_sep = MARK_MIN_SEP_FRAC * min(w, h)
    best, best_sep, kind = None, 0.0, None
    for i in range(len(blobs)):
        for j in range(i + 1, len(blobs)):
            x1, y1, _ = blobs[i]
            x2, y2, _ = blobs[j]
            dx, dy = abs(x2 - x1), abs(y2 - y1)
            if dy <= 18 and dx >= min_sep and dx > best_sep:
                best, best_sep, kind = ((x1, y1), (x2, y2)), dx, "h"
            elif dx <= 18 and dy >= min_sep and dy > best_sep:
                best, best_sep, kind = ((x1, y1), (x2, y2)), dy, "v"
    if best is None:
        return None
    p1, p2 = best
    if kind == "h":
        return (p1, p2) if p1[0] < p2[0] else (p2, p1)
    return (p1, p2) if p1[1] < p2[1] else (p2, p1)


# ---------------------------------------------------------------- 标定
def sort_to_corners(pts):
    """
    把 4 个点排成 左下 / 右下 / 左上 / 右上

    图像坐标 y 向下，所以：
        左下 = x-y 最小      右下 = x-y 最大
        左上 = x+y 最小      右上 = x+y 最大
    """
    pts = [tuple(map(float, p)) for p in pts]
    if len(pts) != 4:
        return None
    by_diff = sorted(pts, key=lambda p: p[0] - p[1])   # 左下 .. 右上
    by_sum = sorted(pts, key=lambda p: p[0] + p[1])    # 左上 .. 右下
    bl, tr = by_diff[0], by_diff[-1]
    tl, br = by_sum[0], by_sum[-1]
    # 两个排序各自给出的角必须不同，否则退化成一条对角线
    if len({bl, tr, tl, br}) != 4:
        return None
    return dict(bl=bl, br=br, tl=tl, tr=tr)


class TrayCalib:
    """
    托盘坐标变换

    内部只存三个量：原点(像素)、两个单位向量、像素/毫米比例。
    有了它们，两个方向的换算都是点积，不需要矩阵。
    """

    def __init__(self, origin, u_right, u_up, px_per_mm,
                 tray_mm=TRAY_MM, kind="h", markers=None,
                 H=None, corners=None, quad=None):
        self.origin = np.asarray(origin, np.float64)
        self.u_right = np.asarray(u_right, np.float64)
        self.u_up = np.asarray(u_up, np.float64)
        self.px_per_mm = float(px_per_mm)
        self.tray_mm = float(tray_mm)
        self.kind = kind
        self.markers = markers
        # 四角单应：有它的时候优先用透视变换，能顺便把镜头畸变/倾斜纠掉
        self.H = np.asarray(H, np.float64) if H is not None else None
        self.Hinv = (np.linalg.inv(self.H) if self.H is not None else None)
        self.corners_px = corners
        # 四角双线性：优先于单应，按下标等距分割
        self.quad = (np.asarray(quad, np.float64)
                     if quad is not None else None)
        # 电控轴变换（默认恒等）
        self.ax_off = (0.0, 0.0)
        self.ax_sign = (1.0, 1.0)
        self.ax_scale = (1.0, 1.0)

    # ---------- 构造 ----------
    @classmethod
    def from_markers(cls, p1, p2, shape, tray_mm=TRAY_MM):
        """由一条边的两个角点建立标定"""
        h, w = shape[:2]
        p1 = np.asarray(p1, np.float64)
        p2 = np.asarray(p2, np.float64)

        if abs(p2[0] - p1[0]) >= abs(p2[1] - p1[1]):
            # 水平的一条边：p1 左、p2 右，托盘朝画面中心方向铺开
            left, right = p1, p2
            L = float(right[0] - left[0])
            if L < 10:
                return None
            edge_y = (left[1] + right[1]) / 2.0
            down = 1.0 if edge_y < h / 2.0 else -1.0
            origin = np.array([left[0], left[1] + down * L])
            u_right = np.array([1.0, 0.0])
            u_up = np.array([0.0, -down])
            kind = "h"
        else:
            top, bot = p1, p2
            L = float(bot[1] - top[1])
            if L < 10:
                return None
            edge_x = (top[0] + bot[0]) / 2.0
            right = 1.0 if edge_x < w / 2.0 else -1.0
            # 这两个点是托盘的【左边缘】，所以左下角就是 (边缘x, 下角y)。
            # 之前写成 top[0] + right*L 是把原点推到了对边，托盘整个跑到画外。
            origin = np.array([top[0], bot[1]])
            u_right = np.array([right, 0.0])
            u_up = np.array([0.0, -1.0])
            kind = "v"

        return cls(origin, u_right, u_up, L / float(tray_mm),
                   tray_mm, kind, markers=(p1.tolist(), p2.tolist()))

    @classmethod
    def from_image(cls, frame, tray_mm=TRAY_MM):
        """自动找白点并标定，找不到返回 None"""
        mk = find_markers(frame)
        if not mk:
            return None
        return cls.from_markers(mk[0], mk[1], frame.shape[:2], tray_mm)

    @classmethod
    def from_corners(cls, pts, tray_mm=TRAY_MM):
        """
        用托盘四个角的物料做透视标定

        四个点分别对应 (0,0) (180,0) (0,180) (180,180)，
        也就是 左下 -> 右下 -> 左上 -> 右上。

        比两点法强的地方：两点法只能做"平移+等比缩放"，
        镜头一歪、托盘一斜就整体偏。四点单应能把倾斜和透视一起纠掉。
        """
        c = sort_to_corners(pts)
        if c is None:
            return None
        t = float(tray_mm)
        src = np.array([c["bl"], c["br"], c["tl"], c["tr"]], np.float32)
        dst = np.array([[0.0, 0.0], [t, 0.0], [0.0, t], [t, t]], np.float32)
        H = cv2.getPerspectiveTransform(src, dst)
        if H is None or not np.isfinite(H).all():
            return None

        # 用左下角到右下角的距离给出等效比例，只用于显示
        k = math.hypot(c["br"][0] - c["bl"][0], c["br"][1] - c["bl"][1]) / t
        if k < 1e-6:
            return None
        cal = cls(origin=c["bl"], u_right=(1.0, 0.0), u_up=(0.0, -1.0),
                  px_per_mm=k, tray_mm=t, kind="corners",
                  corners=dict(c, tray_mm=t), H=H)
        return cal

    @classmethod
    def from_quad(cls, pts, tray_mm=TRAY_MM):
        """
        用四个方块的中心做"等距分割"标定

        四个方块只在标定时用，本身不是待分拣物料。
        把它们围成的四边形按双线性均匀切成 180x180 的网格：

            左下(0,0)      右下(180,0)
            左上(0,180)    右上(180,180)

        和单应变换的区别
            单应假设"这是个平面棋盘、镜头有透视"，四个点必须真的是托盘角。
            双线性只做等距分割，对四个点位置没那么苛刻，
            点稍微不在正角上也不会把整个网格拉歪。
        """
        c = sort_to_corners(pts)
        if c is None:
            return None
        q = np.array([c["bl"], c["br"], c["tl"], c["tr"]], np.float64)
        # 退化检查：面积太小说明四点几乎共线
        area = abs(np.cross(q[1] - q[0], q[2] - q[0]))
        if area < 400:
            return None
        k = math.hypot(c["br"][0] - c["bl"][0],
                       c["br"][1] - c["bl"][1]) / float(tray_mm)
        if k < 1e-6:
            return None
        return cls(origin=c["bl"], u_right=(1.0, 0.0), u_up=(0.0, -1.0),
                   px_per_mm=k, tray_mm=float(tray_mm), kind="quad",
                   corners=dict(c, tray_mm=tray_mm), quad=q)

    def _bilinear_px(self, u, v):
        """(u,v) in [0,1]^2 -> 像素"""
        q = self.quad
        return ((1 - u) * (1 - v) * q[0] + u * (1 - v) * q[1]
                + (1 - u) * v * q[2] + u * v * q[3])

    def _bilinear_uv(self, pt, iters=12):
        """
        像素 -> (u,v)，牛顿迭代

        P = A + uB + vC + uvD
        从中心点出发迭代，凸四边形下一般 4~5 次就收敛到 1e-12。
        """
        q = self.quad
        A = q[0]
        B = q[1] - q[0]
        C = q[2] - q[0]
        D = q[0] - q[1] - q[2] + q[3]
        P = np.asarray(pt, np.float64)
        u, v = 0.5, 0.5
        for _ in range(iters):
            f = A + u * B + v * C + u * v * D - P
            if abs(f[0]) < 1e-9 and abs(f[1]) < 1e-9:
                break
            j11, j12 = B[0] + v * D[0], C[0] + u * D[0]
            j21, j22 = B[1] + v * D[1], C[1] + u * D[1]
            det = j11 * j22 - j12 * j21
            if abs(det) < 1e-12:
                break
            du = (f[0] * j22 - f[1] * j12) / det
            dv = (f[1] * j11 - f[0] * j21) / det
            u -= du
            v -= dv
        return u, v

    # ---------- 像素 <-> 毫米 ----------
    def px_to_mm(self, pt):
        if self.quad is not None:
            u, v = self._bilinear_uv(pt)
            return (float(u * self.tray_mm), float(v * self.tray_mm))
        if self.H is not None:
            p = np.array([[[float(pt[0]), float(pt[1])]]], np.float32)
            q = cv2.perspectiveTransform(p, self.H)[0][0]
            return (float(q[0]), float(q[1]))
        d = np.asarray(pt, np.float64) - self.origin
        k = self.px_per_mm
        return (float(d.dot(self.u_right) / k),
                float(d.dot(self.u_up) / k))

    def mm_to_px(self, mm):
        if self.quad is not None:
            u = float(mm[0]) / self.tray_mm
            v = float(mm[1]) / self.tray_mm
            p = self._bilinear_px(u, v)
            return (float(p[0]), float(p[1]))
        if self.Hinv is not None:
            p = np.array([[[float(mm[0]), float(mm[1])]]], np.float32)
            q = cv2.perspectiveTransform(p, self.Hinv)[0][0]
            return (float(q[0]), float(q[1]))
        x, y = float(mm[0]), float(mm[1])
        p = (self.origin + self.u_right * x * self.px_per_mm
             + self.u_up * y * self.px_per_mm)
        return (float(p[0]), float(p[1]))

    # ---------- 毫米 <-> 电控轴 ----------
    def set_axis(self, off=(0.0, 0.0), sign=(1.0, 1.0), scale=(1.0, 1.0)):
        """
        电控轴和托盘坐标不一致时用这个对齐

        off    轴系原点在托盘坐标下的位置
        sign   是否镜像（-1 取反）
        scale  单位倍率（比如电控要 0.1mm 就填 10）
        """
        self.ax_off = tuple(float(v) for v in off)
        self.ax_sign = tuple(float(v) for v in sign)
        self.ax_scale = tuple(float(v) for v in scale)

    def to_axis(self, x, y):
        a1 = (x - self.ax_off[0]) * self.ax_sign[0] * self.ax_scale[0]
        a2 = (y - self.ax_off[1]) * self.ax_sign[1] * self.ax_scale[1]
        return (float(a1), float(a2))

    def from_axis(self, a1, a2):
        x = a1 / (self.ax_sign[0] * self.ax_scale[0]) + self.ax_off[0]
        y = a2 / (self.ax_sign[1] * self.ax_scale[1]) + self.ax_off[1]
        return (float(x), float(y))

    # ---------- 工具 ----------
    def inside(self, x, y, tol=0.0):
        return (-tol <= x <= self.tray_mm + tol
                and -tol <= y <= self.tray_mm + tol)

    def corners(self):
        """四个角在像素里的位置：左下、右下、左上、右上"""
        t = self.tray_mm
        return {
            "左下": self.mm_to_px((0, 0)),
            "右下": self.mm_to_px((t, 0)),
            "左上": self.mm_to_px((0, t)),
            "右上": self.mm_to_px((t, t)),
        }

    def roundtrip_error(self, n=5):
        """在托盘内均匀取点，来回换算一次，返回最大误差（像素）"""
        worst = 0.0
        for i in range(n):
            for j in range(n):
                mm = (self.tray_mm * i / (n - 1), self.tray_mm * j / (n - 1))
                px = self.mm_to_px(mm)
                back = self.px_to_mm(px)
                e = math.hypot(back[0] - mm[0], back[1] - mm[1]) * self.px_per_mm
                worst = max(worst, e)
        return worst

    def describe(self):
        mode = ("四角等距分割（双线性）" if self.quad is not None else
                ("四角透视（单应）" if self.H is not None else
                 ("水平两角" if self.kind == "h" else "竖直两角")))
        lines = [
            "标定方式    %s" % mode,
            "托盘尺寸    %.0f x %.0f mm" % (self.tray_mm, self.tray_mm),
            "像素比例    %.3f px/mm （%.3f mm/px）"
            % (self.px_per_mm, 1.0 / self.px_per_mm),
        ]
        if self.corners_px:
            for k, key in (("左下", "bl"), ("右下", "br"),
                           ("左上", "tl"), ("右上", "tr")):
                p = self.corners_px[key]
                lines.append("  %s       (%.1f, %.1f)" % (k, p[0], p[1]))
        else:
            lines.append("原点(像素)  (%.1f, %.1f)"
                         % (self.origin[0], self.origin[1]))
            lines.append("x 轴方向    (%.2f, %.2f)"
                         % (self.u_right[0], self.u_right[1]))
            lines.append("y 轴方向    (%.2f, %.2f)"
                         % (self.u_up[0], self.u_up[1]))
        if self.markers:
            (a, b) = self.markers
            lines.append("白点        (%.0f,%.0f) / (%.0f,%.0f)"
                         % (a[0], a[1], b[0], b[1]))
        return "\n".join(lines)

    # ---------- 存盘 ----------
    def to_dict(self):
        return dict(
            version=2,
            tray_mm=self.tray_mm,
            kind=self.kind,
            origin=self.origin.tolist(),
            u_right=self.u_right.tolist(),
            u_up=self.u_up.tolist(),
            px_per_mm=self.px_per_mm,
            markers=self.markers,
            H=(self.H.tolist() if self.H is not None else None),
            quad=(self.quad.tolist() if self.quad is not None else None),
            corners=self.corners_px,
            axis=dict(off=list(self.ax_off), sign=list(self.ax_sign),
                      scale=list(self.ax_scale)),
        )

    def save(self, path):
        with open(path, "w", encoding="utf-8") as f:
            json.dump(self.to_dict(), f, ensure_ascii=False, indent=2)
        return path

    @classmethod
    def load(cls, path):
        with open(path, encoding="utf-8") as f:
            d = json.load(f)
        cal = cls(d["origin"], d["u_right"], d["u_up"], d["px_per_mm"],
                  d.get("tray_mm", TRAY_MM), d.get("kind", "h"),
                  d.get("markers"), H=d.get("H"),
                  corners=d.get("corners"), quad=d.get("quad"))
        ax = d.get("axis") or {}
        cal.set_axis(ax.get("off", (0, 0)), ax.get("sign", (1, 1)),
                     ax.get("scale", (1, 1)))
        return cal


# ---------------------------------------------------------------- 自检
def selftest():
    sys.stdout.reconfigure(encoding="utf-8")
    print("=" * 56)
    print("  坐标转换自检")
    print("=" * 56)

    # 合成一张图：两个白点在 (60,80) 和 (60,400)，间距 320px = 180mm
    img = np.zeros((480, 640, 3), np.uint8)
    cv2.rectangle(img, (50, 70), (70, 90), (255, 255, 255), -1)
    cv2.rectangle(img, (50, 390), (70, 410), (255, 255, 255), -1)

    cal = TrayCalib.from_image(img)
    if cal is None:
        print("  [FAIL] 白点没找到")
        return 1
    print()
    print(cal.describe())
    print()

    ok = True
    # 1. 比例
    want = 320.0 / 180.0
    if abs(cal.px_per_mm - want) < 1e-6:
        print("  [OK  ] 像素比例 %.4f（期望 %.4f）" % (cal.px_per_mm, want))
    else:
        print("  [FAIL] 像素比例 %.4f != %.4f" % (cal.px_per_mm, want))
        ok = False

    # 2. 关键点
    for name, mm, tol in (("左下(0,0)", (0, 0), 1.0),
                          ("右上(180,180)", (180, 180), 1.0),
                          ("中心(90,90)", (90, 90), 1.0)):
        px = cal.mm_to_px(mm)
        back = cal.px_to_mm(px)
        e = math.hypot(back[0] - mm[0], back[1] - mm[1])
        flag = "OK  " if e < tol else "FAIL"
        print("  [%s] %-14s -> 像素(%6.1f,%6.1f) -> (%6.1f,%6.1f) 误差 %.2fmm"
              % (flag, name, px[0], px[1], back[0], back[1], e))
        ok = ok and e < tol

    # 3. 角点
    print()
    print("  四角（像素）:")
    for k, v in cal.corners().items():
        print("    %s -> (%6.1f, %6.1f)" % (k, v[0], v[1]))

    # 4. 往返误差
    e = cal.roundtrip_error()
    print()
    print("  [%s] 全盘往返最大误差 %.3f px"
          % ("OK  " if e < 0.01 else "FAIL", e))
    ok = ok and e < 0.01

    # 5. 电控轴变换
    cal.set_axis(off=(10, 20), sign=(1, -1), scale=(10, 10))
    a = cal.to_axis(30, 50)
    back = cal.from_axis(*a)
    print("  [%s] 轴变换 (30,50)mm -> 轴(%.1f,%.1f) -> 回读(%.1f,%.1f)"
          % ("OK  " if abs(back[0] - 30) < 1e-6 and abs(back[1] - 50) < 1e-6
             else "FAIL", a[0], a[1], back[0], back[1]))

    # 6. 四角单应标定
    print()
    print("  === 四角标定（四个角的物料） ===")
    # 故意做成梯形：左边窄右边宽，模拟镜头偏轴
    pts = [(120, 420), (520, 450), (150, 80), (560, 60)]
    cal4 = TrayCalib.from_corners(pts)
    if cal4 is None:
        print("  [FAIL] 四角标定失败")
        ok = False
    else:
        print(cal4.describe())
        print()
        exp = {0: (0, 0), 1: (180, 0), 2: (0, 180), 3: (180, 180)}
        for i, p in enumerate(pts):
            mx, my = cal4.px_to_mm(p)
            ex, ey = exp[i]
            e = math.hypot(mx - ex, my - ey)
            print("  [%s] 角点%d 像素%s -> (%.1f,%.1f) 期望(%.0f,%.0f) 误差%.2fmm"
                  % ("OK  " if e < 0.5 else "FAIL", i,
                     tuple(round(v) for v in p), mx, my, ex, ey, e))
            ok = ok and e < 0.5

        # 梯形畸变下，中心点应当仍在 90,90
        cx, cy = cal4.px_to_mm((340, 260))
        print("  [%s] 梯形中心 -> (%.1f, %.1f)（期望约 90,90）"
              % ("OK  " if abs(cx - 90) < 8 and abs(cy - 90) < 8 else "FAIL",
                 cx, cy))

        e4 = cal4.roundtrip_error()
        print("  [%s] 四角往返最大误差 %.3f px"
              % ("OK  " if e4 < 0.01 else "FAIL", e4))
        ok = ok and e4 < 0.01

    print()
    print("=" * 56)
    print("  结果：%s" % ("全部通过" if ok else "有失败项"))
    print("=" * 56)
    return 0 if ok else 1


def main():
    import argparse
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("--selftest", action="store_true")
    ap.add_argument("--image", default="")
    ap.add_argument("--save", default="")
    ap.add_argument("--load", default="")
    a = ap.parse_args()

    if a.selftest:
        return selftest()

    if a.load:
        cal = TrayCalib.load(a.load)
        print(cal.describe())
        return 0

    if not a.image:
        ap.print_help()
        return 1

    data = np.fromfile(a.image, dtype=np.uint8)
    img = cv2.imdecode(data, cv2.IMREAD_COLOR)
    if img is None:
        print("读不到图片:", a.image)
        return 3

    cal = TrayCalib.from_image(img)
    if cal is None:
        print("没找到两个白点，无法标定")
        return 4

    print(cal.describe())
    print()
    print("四角（像素）:")
    for k, v in cal.corners().items():
        print("  %s -> (%6.1f, %6.1f)" % (k, v[0], v[1]))
    e = cal.roundtrip_error()
    print()
    print("全盘往返最大误差 %.3f px" % e)

    if a.save:
        cal.save(a.save)
        print("已保存: %s" % a.save)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
