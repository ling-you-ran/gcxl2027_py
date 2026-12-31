# -*- coding: utf-8 -*-
"""
双摄像头识别（板子上运行）

侧视 /dev/video0  斜视 45°，管颜色和锥度
顶视 /dev/video2  俯视，管数边（尖顶=棱锥 / 平顶=棱柱）

两个摄像头各自独立识别，再按颜色配对，取置信度高的那一路。

用法
    python3 recognize.py                 # 识别一次，打印结果
    python3 recognize.py --save out.jpg  # 同时保存标注图
    python3 recognize.py --side-only     # 只用一个摄像头
"""

import argparse
import os
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import cv2
import numpy as np

import color_rules
import shape_geom
import spec
import tray_frame

try:
    import dual_cam
    SIDE_DEFAULT = dual_cam.DEFAULT_SIDE_PATH
    TOP_DEFAULT = dual_cam.DEFAULT_TOP_PATH
except Exception:
    SIDE_DEFAULT = "/dev/video0"
    TOP_DEFAULT = "/dev/video2"

# 现场实测（补光灯已调亮）：侧视 1000 均值 67、过曝 0.1%；顶视 2600 均值 67
SIDE_EXP = 500     # 白纸底板 + WB3600 实测，零误检
TOP_EXP = 500

# 侧视只负责颜色。
# 2026-12-29 相机移位后重标：四个标定块外沿的并集是 (40,70)-(555,474)，
# 这就是物块能到达的最远范围；画面其余（线缆/机架/别的物件）全部切掉。
# 往外留 12px 的边（并夹在画面内），否则方块自己贴着 ROI 边会被「贴边剔除」误杀。
# 切割后 side_colors 只在 ROI 里跑，既挡掉误检，也快一点。
SIDE_ROI = (28, 58, 567, 480)
TOP_ROI = (40, 40, 620, 470)

MIN_AREA = 2500

# 和托盘颜色的差异小于这两个值，就当作托盘/影子丢掉（很小）
TRAY_DH = 12      # 色相差
TRAY_DS = 40      # 饱和度差          # 40mm 物料在本机位最小也有 ~7000px，2500 足够挡掉阴影小块
MAX_AREA_FRAC = 0.18   # 白纸底板占了大半画面，物料最大也就 6%
                        # （40mm 方块在这个机位约 7700px，6% = 18400px）
# 托盘实测 V 中位数 22、p90=30；物料暗面也 ≥60。取 40 做前景阈值。
BG_V = 40
# 分水岭拆粘连：只在长宽比>1.45 时触发。实测在当前画面仍会把大块切碎，
# 碎片又被大核平滑抹掉，制造"掩膜为空"的假件，所以默认关闭。
SPLIT_TOUCHING = False


def set_exposure(dev, exp):
    if not dev or exp is None:
        return
    try:
        subprocess.run(["v4l2-ctl", "-d", dev,
                        "-c", "auto_exposure=1",
                        "-c", "exposure_time_absolute=%d" % exp],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                       timeout=5)
    except Exception:
        pass


def grab(dev, exp, warmup=10, size=(640, 480), rotate=False):
    if not dev or not os.path.exists(dev):
        return None
    # 曝光和白平衡统一走 camset（现场 WB 3600 / 曝光 500 实测零误检）
    try:
        import camset
        camset.set_cam(dev, exp)
    except Exception:
        set_exposure(dev, exp)
    cap = cv2.VideoCapture(dev, cv2.CAP_V4L2)
    if not cap.isOpened():
        return None
    cap.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*"MJPG"))
    cap.set(cv2.CAP_PROP_FRAME_WIDTH, size[0])
    cap.set(cv2.CAP_PROP_FRAME_HEIGHT, size[1])
    cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
    fr = None
    for _ in range(warmup):
        ok, f = cap.read()
        if ok and f is not None:
            fr = f
    cap.release()
    # 摄像头1 是倒装的，转 180° 后画面方向才和托盘一致
    if rotate and fr is not None:
        fr = cv2.rotate(fr, cv2.ROTATE_180)
    return fr


def split_mask(mask, min_area):
    """
    分水岭拆粘连

    三件黄色物料靠得近时，颜色掩膜会连成一整块（实测谐波 k2=0.44，
    形状被拉长）。用距离变换找每件的"核"，再让分水岭分开。

    只在确实拉长时才拆（外框长宽比 > 1.45）：单独摆放的物件
    本身也可能有多个距离峰，无脑拆会把一件切成两半。
    """
    if not SPLIT_TOUCHING or mask is None:
        return [mask]
    cnts = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)[0]
    if not cnts:
        return [mask]
    big = max(cnts, key=cv2.contourArea)
    x, y, bw, bh = cv2.boundingRect(big)
    ar = max(bw, bh) / max(1.0, min(bw, bh))
    if ar < 1.45:
        return [mask]

    dist = cv2.distanceTransform(mask, cv2.DIST_L2, 5)
    mx = float(dist.max())
    if mx < 6:
        return [mask]

    peaks = (dist >= 0.55 * mx).astype(np.uint8)
    n, markers = cv2.connectedComponents(peaks)
    if n <= 2:
        return [mask]

    markers = markers.astype(np.int32) + 1
    markers[mask == 0] = 0
    try:
        cv2.watershed(cv2.cvtColor(mask, cv2.COLOR_GRAY2BGR), markers)
    except Exception:
        return [mask]

    parts = []
    for lab in range(2, int(markers.max()) + 1):
        m = ((markers == lab).astype(np.uint8)) * 255
        m = cv2.bitwise_and(m, mask)
        m = cv2.morphologyEx(m, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8), 1)
        if cv2.countNonZero(m) >= min_area:
            parts.append(m)
    if len(parts) < 2:
        return [mask]
    # 丢掉太小的碎片（不足最大块的 45%），避免把一件切碎
    biggest = max(cv2.countNonZero(p) for p in parts)
    parts = [p for p in parts if cv2.countNonZero(p) >= 0.45 * biggest]
    return parts if len(parts) >= 2 else [mask]


def grow_neutral(mask, hsv, pad=0.18, s_max=90, v_min=45):
    """
    把中性色种子生长成完整物件

    灰件不同受光面的 V 从 60 跨度到 255，固定亮度区间必然把一件切成几块
    （灰棱锥只剩一个三角面，谐波数出 k=3）。这里用已有的干净种子，
    只在它的外扩框内、且与种子连通的低饱和像素上生长，
    既补全明暗面，又不会把远处机架吞进来。
    """
    S = hsv[..., 1]
    V = hsv[..., 2]
    cnts = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)[0]
    if not cnts:
        return mask
    x, y, w, h = cv2.boundingRect(max(cnts, key=cv2.contourArea))
    H, W = mask.shape[:2]
    px, py = int(w * pad), int(h * pad)
    x0, y0 = max(0, x - px), max(0, y - py)
    x1, y1 = min(W, x + w + px), min(H, y + h + py)
    if x1 - x0 < 4 or y1 - y0 < 4:
        return mask

    roi = np.zeros_like(mask)
    roi[y0:y1, x0:x1] = 255
    cand = (((S <= s_max) & (V >= v_min)).astype(np.uint8) * 255)
    cand = cv2.bitwise_and(cand, roi)

    n, lab = cv2.connectedComponents(cand)
    keep = np.unique(lab[mask > 0])
    keep = keep[keep > 0]
    if keep.size == 0:
        return mask
    grown = np.isin(lab, keep).astype(np.uint8) * 255
    if cv2.countNonZero(grown) < cv2.countNonZero(mask):
        return mask
    return grown


def detect(frame, roi):
    """
    颜色分割 -> 去重 -> 返回候选物料

    ROI 和面积阈值都按 640x480 标定，换分辨率时按比例缩放。

    中性色（灰/白）靠"饱和度低"识别，并且亮度覆盖整段 V 45~255，
    这样同一件物料的明暗面不会被拆成几块（灰棱锥曾经只剩一个三角面）。
    """
    if frame is None:
        return []
    h, w = frame.shape[:2]
    sx, sy = w / 640.0, h / 480.0
    min_area = MIN_AREA * sx * sy
    max_area = MAX_AREA_FRAC * w * h
    x0, y0 = int(roi[0] * sx), int(roi[1] * sy)
    x1, y1 = int(roi[2] * sx), int(roi[3] * sy)
    out = []

    for cname, m in color_rules.build_masks(frame):
        # BLACK 不跳过：场上有黑色物料，俯视也要能拍到
        for part in split_mask(m, min_area):
            for c in cv2.findContours(part, cv2.RETR_EXTERNAL,
                                      cv2.CHAIN_APPROX_SIMPLE)[0]:
                a = cv2.contourArea(c)
                if a < min_area or a > max_area:
                    continue
                x, y, bw, bh = cv2.boundingRect(c)
                if max(bw, bh) / max(1.0, min(bw, bh)) > 3.5:
                    continue
                # 贴着画面顶边的多半是机架/灯带，不是物料
                if y <= 2:
                    continue
                cx, cy = x + bw // 2, y + bh // 2
                if not (x0 <= cx <= x1 and y0 <= cy <= y1):
                    continue
                om = np.zeros(m.shape, np.uint8)
                cv2.drawContours(om, [c], -1, 255, -1)
                out.append(dict(color=cname, mask=om, contour=c,
                                box=(x, y, bw, bh), cx=cx, cy=cy, area=a))

    # 同一件物料可能命中多条颜色规则，按中心去重
    out.sort(key=lambda o: -o["area"])
    keep = []
    for o in out:
        if all(abs(o["cx"] - k["cx"]) > 60 or abs(o["cy"] - k["cy"]) > 60
               for k in keep):
            keep.append(o)
    return keep


def classify_view(frame, roi, view):
    items = []
    gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY) if frame is not None else None
    for o in detect(frame, roi):
        if view == "top":
            res = shape_geom.classify(top_mask=o["mask"], top_gray=gray)
        else:
            res = shape_geom.classify(side_mask=o["mask"], side_gray=gray)
        # 掩膜经大核平滑后消失的（阴影、反光条），置信度为 0，直接丢弃
        if res.get("conf", 0.0) <= 0.01:
            continue
        # 中性色块按亮度定名：亮的是白件，中间调是灰件
        color = o["color"]
        if color == "GRAY" and gray is not None:
            sel = o["mask"] > 0
            if sel.any() and float(np.median(gray[sel])) >= 200:
                color = "WHITE"
        items.append(dict(color=color,
                          shape=res["shape"],
                          conf=float(res.get("conf", 0.0)),
                          why=res.get("why", ""),
                          area=o["area"], box=o["box"],
                          cx=o["cx"], cy=o["cy"], view=view))
    return items


def white_patch(frame, iters=2, v_pct=60, s_pct=30, strength=1.0):
    """
    软件白平衡（白片法）

    取"亮 且 不偏色"的像素当白参考 —— 也就是托盘上的白纸。
    只用最亮的会踩坑：绿块也很亮，拿它当白参考会越校越偏。
    """
    if frame is None:
        return None
    out = frame
    for _ in range(max(1, iters)):
        hsv = cv2.cvtColor(out, cv2.COLOR_BGR2HSV)
        v, sat = hsv[..., 2], hsv[..., 1]
        sel = ((v >= np.percentile(v, v_pct)) &
               (sat <= np.percentile(sat, s_pct)))
        if sel.sum() < 200:
            break
        f = out.astype(np.float32)
        ref = np.array([f[..., c][sel].mean() for c in range(3)], np.float32)
        if ref.min() < 1e-3:
            break
        target = float(ref.mean())
        gain = 1.0 + (target / ref - 1.0) * strength
        out = np.clip(f * gain.reshape(1, 1, 3), 0, 255).astype(np.uint8)
    return out


def _dedup_overlap(blobs):
    """小色块中心落在更大色块外框内就丢弃（暗面常被另一条规则再抓一次）"""
    blobs = sorted(blobs, key=lambda b: -b["area"])
    keep = []
    for b in blobs:
        if any(k["box"][0] <= b["cx"] <= k["box"][0] + k["box"][2]
               and k["box"][1] <= b["cy"] <= k["box"][1] + k["box"][3]
               and k["area"] > b["area"] * 1.3 for k in keep):
            continue
        keep.append(b)
    return keep


def _fill_holes(mask):
    """
    填掉掩膜里的洞

    白纸掩膜在物料位置是洞（物料不是白的），
    不填的话"物料中心是否在托盘内"这个判断会把物料自己排除掉。
    """
    h, w = mask.shape[:2]
    ff = mask.copy()
    m2 = np.zeros((h + 2, w + 2), np.uint8)
    cv2.floodFill(ff, m2, (0, 0), 255)
    holes = cv2.bitwise_not(ff)
    return cv2.bitwise_or(mask, holes)


def tray_color(frame, v_min=70, s_max=200):
    """学出当前托盘的颜色（HSV 中位数）

    现场光照一变，托盘的绝对颜色就变，所以不写死阈值，
    每帧现学一次。阴影是托盘的暗版本，色相基本不变，
    所以只拿 H/S 做比较，忽略 V 的差异。
    """
    if frame is None:
        return None
    hsv = cv2.cvtColor(frame, cv2.COLOR_BGR2HSV)
    h, w = frame.shape[:2]
    # 取中间一块当样本，避开四周的机械结构
    roi = hsv[int(h * 0.15):int(h * 0.85), int(w * 0.15):int(w * 0.85)]
    v = roi[:, :, 2]
    s = roi[:, :, 1]
    sel = (v >= v_min) & (s <= s_max)
    if sel.sum() < 500:
        return None
    hh = int(np.median(roi[:, :, 0][sel]))
    ss = int(np.median(roi[:, :, 1][sel]))
    vv = int(np.median(roi[:, :, 2][sel]))
    return dict(h=hh, s=ss, v=vv, n=int(sel.sum()))


def tray_region(frame, v_min=90, s_max=150, min_frac=0.05):
    """找托盘（白纸底板），返回 (掩膜, 外框)。必须在白平衡之后调用"""
    hsv = cv2.cvtColor(frame, cv2.COLOR_BGR2HSV)
    m = cv2.inRange(hsv, np.array((0, 0, v_min), np.uint8),
                    np.array((180, s_max, 255), np.uint8))
    m = cv2.morphologyEx(m, cv2.MORPH_CLOSE,
                         cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (25, 25)))
    m = cv2.morphologyEx(m, cv2.MORPH_OPEN, np.ones((11, 11), np.uint8))
    cnts = cv2.findContours(m, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)[0]
    if not cnts:
        return None, None
    h, w = frame.shape[:2]
    c = max(cnts, key=cv2.contourArea)
    if cv2.contourArea(c) < min_frac * w * h:
        return None, None
    out = np.zeros((h, w), np.uint8)
    # 用凸包填充，而不是填洞：
    # 托盘上边缘贴着画面边界时，物料位置的洞和画面外连通，
    # floodFill 会把洞当成外部，结果物料被排除掉。
    # 凸包直接把整个托盘范围盖住，物料自然算在内。
    hull = cv2.convexHull(c)
    cv2.drawContours(out, [hull], -1, 255, -1)
    return out, cv2.boundingRect(c)


# 同色系：一个物体的亮面和暗面会落到同系的不同桶里
COLOR_FAMILY = {
    "RED": "RED", "ORANGE": "ORANGE", "YELLOW": "YELLOW",
    "GREEN": "GREEN",
    "CYAN": "BLUE", "LIGHTBLUE": "BLUE", "BLUE": "BLUE",
    "PURPLE": "PURPLE", "PINK": "PINK",
    "BLACK": "BLACK", "GRAY": "GRAY", "WHITE": "WHITE",
    "BROWN": "BROWN",
}


def _merge_family(blobs):
    """
    同一色系 + 位置重叠的块合成一件，取面积最大的颜色

    蓝色圆柱会同时出现 青(亮面) 浅蓝(中间) 蓝(暗面)，
    合成一件后按面积取，得到"蓝"。
    """
    out = []
    for b in sorted(blobs, key=lambda x: -x["area"]):
        fam = COLOR_FAMILY.get(b["color"], b["color"])
        dup = None
        for k in out:
            if COLOR_FAMILY.get(k["color"], k["color"]) != fam:
                continue
            if k["box"][0] <= b["cx"] <= k["box"][0] + k["box"][2] \
                    and k["box"][1] <= b["cy"] <= k["box"][1] + k["box"][3]:
                dup = k
                break
        if dup is None:
            out.append(dict(b))
        else:
            dup["area"] += b["area"]
    return out


def _merge_fragments(blobs, overlap=0.30, max_area=40000):
    """把同一个物块被拆成的多块合并回去

    立体物料的不同面在蓝光下颜色会跑偏：
        六棱柱顶面判成浅蓝，正面判成绿
    轮廓法就把一个物块当成两个物体。合并判据是外框重叠：
    两个色块的外框重叠超过较小者的 30%，就是同一件。
    颜色取面积大的那块。
    """
    if len(blobs) < 2:
        return blobs
    blobs = sorted(blobs, key=lambda b: -b["area"])
    keep = []
    for b in blobs:
        bx, by, bw, bh = b["box"]
        merged = False
        for k in keep:
            kx, ky, kw, kh = k["box"]
            ox = min(bx + bw, kx + kw) - max(bx, kx)
            oy = min(by + bh, ky + kh) - max(by, ky)
            if ox <= 0 or oy <= 0:
                continue
            inter = ox * oy
            small = min(bw * bh, kw * kh)
            box_ov = inter / float(small) if small > 0 else 0.0
            # 外框重叠够多，或者两个中心离得很近，都算同一件。
            # 小三角片的两个色块外框可能不怎么重叠，但中心只差几十像素。
            cd = ((b["cx"] - k["cx"]) ** 2 + (b["cy"] - k["cy"]) ** 2) ** 0.5
            diag = max((bw * bw + bh * bh) ** 0.5, (kw * kw + kh * kh) ** 0.5)
            # 合并后不能超过单件面积上限：两件真物料挨在一起时
            # 外框会重叠，但不是同一件，合了就会变成一整块、颜色也判错
            if k["area"] + b["area"] > max_area:
                continue
            # 判据：两块必须紧贴才算同一件。
            # 同一个物块的不同面是连着的（缝隙 0~2 像素）；
            # 两个独立方块之间隔着托盘背景，缝隙有几像素以上。
            # 之前按外框重叠/中心距合并，把相邻两块的质心合到中间，
            # 夹爪就夹在了两块之间。
            gx = max(0, max(bx - (kx + kw), kx - (bx + bw)))
            gy = max(0, max(by - (ky + kh), ky - (by + bh)))
            touching = gx <= 3 and gy <= 3
            contained = inter / float(min(bw * bh, kw * kh) + 1e-6)
            if touching and contained >= 0.45 and cd <= 0.30 * diag:
                # 合成一个：外框取并集，面积相加，中心按面积加权
                nx, ny = min(bx, kx), min(by, ky)
                nw, nh = max(bx + bw, kx + kw) - nx, max(by + bh, ky + kh) - ny
                tot = k["area"] + b["area"]
                k["cx"] = (k["cx"] * k["area"] + b["cx"] * b["area"]) / tot
                k["cy"] = (k["cy"] * k["area"] + b["cy"] * b["area"]) / tot
                k["area"] = tot
                k["box"] = (nx, ny, nw, nh)
                merged = True
                break
        if not merged:
            keep.append(dict(b))
    return keep


def _drop_shadows(blobs):
    """
    去掉物料下方的投影

    物料在托板上会投出一片暗影，被灰/白规则抓成"第二件物料"。
    判据：某块是中性色（灰/白），正上方紧挨着一块彩色物料、
    水平方向重叠明显 —— 那就是投影。
    """
    # 投影的主人：任何非中性色都算；黑色也算，
    # 否则黑块被夹走后它的阴影会被当成新物料反复去夹。
    chromatic = [b for b in blobs
                 if b["color"] not in ("GRAY", "WHITE")]
    if not chromatic:
        return blobs
    keep = []
    for b in blobs:
        if b["color"] in ("GRAY", "WHITE", "BLACK"):
            bx, by, bw, bh = b["box"]
            is_shadow = False
            for c in chromatic:
                cx, cy, cw, ch = c["box"]
                ov = min(bx + bw, cx + cw) - max(bx, cx)
                if ov <= 0:
                    continue
                frac = ov / float(max(1, min(bw, cw)))
                gap = by - (cy + ch)
                # 候选必须整体位于主人下方（by 比主人底边低），
                # 这样黑块本体不会被它自己的阴影判成影子。
                if frac > 0.5 and -10 <= gap <= max(45, ch * 0.5):
                    is_shadow = True
                    break
            if is_shadow:
                continue
        keep.append(b)
    return keep


def side_colors(frame, roi=None, min_area=1500, max_area=40000, max_aspect=3.0,
                min_fill=0.40,
                do_wb=True, on_tray_only=False, dilate=22):
    """
    侧视专用：只取颜色

    四步
        1. 软件白平衡（侧视的光偏蓝，相机自带白平衡压不住）
        2. 找托盘（白纸底板，补洞）
        3. 只保留落在托盘上的色块，机械结构全排除
        4. 同色系合并，一个物体只出一种颜色

    为什么跳过形状
        侧视斜看形状判不准（同一批料不同曝光判出五棱/六棱/棱锥/正方）。
        形状归俯视，这里只要颜色。实测旧方式 0 件，新方式拿得到颜色。
    """
    if frame is None:
        return []
    work = white_patch(frame) if do_wb else frame

    tm = None
    if on_tray_only:
        tm, _ = tray_region(work)
        if tm is not None:
            k = cv2.getStructuringElement(cv2.MORPH_ELLIPSE,
                                          (dilate * 2 + 1,) * 2)
            tm = cv2.dilate(tm, k)

    # 学托盘颜色，用来把「托盘本身 + 它后面的影子」一起忽略
    _tc = tray_color(work)
    if _tc is not None:
        pass

    x0, y0, x1, y1 = roi or (0, 0, work.shape[1], work.shape[0])
    sub = work[y0:y1, x0:x1]
    hsv = cv2.cvtColor(sub, cv2.COLOR_BGR2HSV)   # 和 sub 同尺寸（ROI 时是裁剪后的）
    out = []
    # 同色物料挨在一起会连成一整块（实测两个六棱柱连成 129x331 一块），
    # 先按距离变换的峰顶拆开再逐块判。
    import top_split as _ts
    for cname, m in color_rules.build_masks(sub):
        # BLACK 不再跳过：场上有黑色物料。
        # 但黑块和它自己的阴影都是暗色，靠更严的填充度区分。
        _parts = [pp for pp, _aa in _ts.split_mask(
            m, peak_frac=0.50, min_area=max(min_area, 900))]

        # 仍然超限的，说明暗背景和物料连在一起。在块内按亮度再切一刀：
        # 物料亮面 V 高，暗背景 V 低（实测 214 对 41~54）。
        V_SPLIT = 140
        _hsv_all = cv2.cvtColor(sub, cv2.COLOR_BGR2HSV)
        _fixed = []
        for _pp in _parts:
            _cs = cv2.findContours(_pp, cv2.RETR_EXTERNAL,
                                   cv2.CHAIN_APPROX_SIMPLE)[0]
            _a = max([cv2.contourArea(c) for c in _cs], default=0)
            if max_area > 0 and _a > max_area:
                _bright = ((_pp > 0) & (_hsv_all[:, :, 2] >= V_SPLIT))
                _bm = _bright.astype(np.uint8) * 255
                _bm = cv2.morphologyEx(
                    _bm, cv2.MORPH_OPEN,
                    cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (5, 5)))
                _sub2 = [qq for qq, _aa in _ts.split_mask(
                    _bm, peak_frac=0.45, min_area=max(min_area, 900))]
                if _sub2:
                    _fixed.extend(_sub2)
                else:
                    _fixed.append(_pp)
            else:
                _fixed.append(_pp)
        _parts = _fixed
        # 拆一次还超面积上限的，说明几件同色物料仍然粘在一起
        # （实测三件蓝色连成 43448 一块，被整块丢掉）。降低阈值反复拆。
        for _frac in (0.40, 0.32, 0.25, 0.18):
            _big = []
            _rest = []
            for _pp in _parts:
                _cs = cv2.findContours(_pp, cv2.RETR_EXTERNAL,
                                       cv2.CHAIN_APPROX_SIMPLE)[0]
                _a = max([cv2.contourArea(c) for c in _cs], default=0)
                if max_area > 0 and _a > max_area:
                    _big.append(_pp)
                else:
                    _rest.append(_pp)
            if not _big:
                break
            _new = []
            for _pp in _big:
                _sub = [qq for qq, _aa in _ts.split_mask(
                    _pp, peak_frac=_frac, min_area=max(min_area, 700))]
                _new.extend(_sub if _sub else [_pp])
            _parts = _rest + _new
        for _part in _parts:
          for c in cv2.findContours(_part, cv2.RETR_EXTERNAL,
                                    cv2.CHAIN_APPROX_SIMPLE)[0]:
            a = cv2.contourArea(c)
            if a < min_area:
                continue
            # 面积上限：整片背景/托盘底会连成一大块，
            # 实测漏进来一个 101152 像素的"物体"，把整盘当成一件
            if max_area > 0 and a > max_area:
                continue
            x, y, bw, bh = cv2.boundingRect(c)
            if max(bw, bh) / max(1.0, min(bw, bh)) > max_aspect:
                continue
            # 贴着画面边框的是机械结构（左侧的蓝色机架实测会被当成物料）
            # 顶边不剔：托盘上沿超出画面，上排物料本来就被切断
            if (x <= 2
                    or x + bw >= sub.shape[1] - 2
                    or y + bh >= sub.shape[0] - 2):
                continue
            # 填充度：真实物块的投影紧实（实测 0.8），
            # 托盘白纸的阴影是散开的（0.3~0.5），靠这个把阴影滤掉。
            # 实测：单件场景 3 件 -> 1 件；四角场景四件全保留。
            # 填充度按颜色分开定：
            #   彩色物料 0.50（蓝块实测只有 0.51，卡 0.60 会漏）
            #   灰/白 是托盘纸和阴影的主要来源，要严
            #   黑块 0.72，它的阴影发散
            fill = a / float(bw * bh)
            if cname == "BLACK":
                if fill < 0.72:
                    continue
                if a < max(min_area, 3000):
                    continue
            elif cname == "WHITE":
                if fill < 0.75:
                    continue
            elif cname == "GRAY":
                if fill < 0.65:
                    continue
            elif fill < min_fill:  # 彩色块
                continue
            M = cv2.moments(c)
            if M["m00"] <= 0:
                continue
            cx, cy = x0 + M["m10"] / M["m00"], y0 + M["m01"] / M["m00"]
            # 和托盘颜色太像的，就是托盘本身或它的影子 —— 忽略
            # WHITE 不受托盘色判据约束：白纸托盘和白色物料本来就很像，
            # 靠这条会把白色物料一起杀掉。托盘本身面积巨大，会被
            # max_area 挡住，不需要这条兜底。
            if _tc is not None and cname != "WHITE":
                _sel = np.zeros(m.shape, np.uint8)
                cv2.drawContours(_sel, [c], -1, 255, -1)
                _hh = float(np.median(hsv[:, :, 0][_sel > 0]))
                _ss = float(np.median(hsv[:, :, 1][_sel > 0]))
                _dh = abs(_hh - _tc["h"])
                _dh = min(_dh, 180 - _dh)          # 色相是环形
                _ds = abs(_ss - _tc["s"])
                if _dh <= TRAY_DH and _ds <= TRAY_DS:
                    continue
            if tm is not None:
                ix, iy = int(round(cx)), int(round(cy))
                if not (0 <= iy < tm.shape[0] and 0 <= ix < tm.shape[1]):
                    continue
                if tm[iy, ix] == 0:
                    continue
            # 很暗的块判成黑色。实测黑色物料 V 中位 37，
            # 深蓝物料 V 中位 72，用 55 分开。
            # 暗块归属：蓝色系压暗了是「深蓝」，不是黑。
            # 实测黑色物料 V≈37，深蓝物料 V≈72。
            if cname in ("BLUE", "LIGHTBLUE", "DARKBLUE", "GRAY"):
                sel = np.zeros(m.shape, np.uint8)
                cv2.drawContours(sel, [c], -1, 255, -1)
                _v = float(np.median(hsv[:, :, 2][sel > 0]))
                if cname == "GRAY":
                    if _v < 55.0:
                        cname = "BLACK"
                elif _v < 85.0:
                    cname = "DARKBLUE"
            # 带上该件的掩膜：交给侧视形状识别判锥/柱
            _m = np.zeros(sub.shape[:2], np.uint8)
            cv2.drawContours(_m, [c], -1, 255, -1)
            out.append(dict(color=cname, area=a, cx=cx, cy=cy,
                            box=(x0 + x, y0 + y, bw, bh), mask=_m,
                            view="side"))
    out = _merge_fragments(out, max_area=max_area)
    out = _dedup_overlap(out)
    out = _merge_family(out)
    out = _drop_shadows(out)
    out.sort(key=lambda d: -d["area"])
    return out


def dark_objects(frame, roi=None, v_max=110, min_area=300, max_area=40000,
                 max_aspect=3.0, min_fill=0.30):
    """白平衡之后深色物料的兜底检测（按亮度阈值切）。

    2026-12-31 试拍发现：深色物料 WB 后 S 多在 45~145、V 85~110，
    卡在 GRAY(s<=95,v>=105) 和 DARKBLUE(s>=110) 的边界缝里，掩膜碎成几块
    → 面积不够，side_colors 全丢。
    托盘 WB 后 V 约 175~210，所以直接 V<=110 就能把暗物体切出来。
    """
    import cv2
    import numpy as np
    if frame is None:
        return []
    h, w = frame.shape[:2]
    x0, y0, x1, y1 = roi or (0, 0, w, h)
    sub = frame[y0:y1, x0:x1]
    hsv = cv2.cvtColor(sub, cv2.COLOR_BGR2HSV)
    m = (hsv[..., 2] <= v_max).astype(np.uint8) * 255
    m = cv2.morphologyEx(m, cv2.MORPH_OPEN, np.ones((5, 5), np.uint8))
    m = cv2.morphologyEx(m, cv2.MORPH_CLOSE, np.ones((7, 7), np.uint8))
    cnts, _ = cv2.findContours(m, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    out = []
    for c in cnts:
        a = cv2.contourArea(c)
        if a < min_area or a > max_area:
            continue
        x, y, bw, bh = cv2.boundingRect(c)
        if max(bw, bh) / max(1.0, min(bw, bh)) > max_aspect:
            continue
        if a / float(bw * bh + 1e-6) < min_fill:
            continue
        M = cv2.moments(c)
        if M["m00"] <= 0:
            continue
        cx, cy = x0 + M["m10"] / M["m00"], y0 + M["m01"] / M["m00"]
        _m = np.zeros(sub.shape[:2], np.uint8)
        cv2.drawContours(_m, [c], -1, 255, -1)
        ss = float(np.median(hsv[..., 1][_m > 0]))
        vv = float(np.median(hsv[..., 2][_m > 0]))
        if ss >= 100:
            cname = "DARKBLUE"
        elif vv < 55:
            cname = "BLACK"
        else:
            cname = "GRAY"
        out.append(dict(color=cname, area=a, cx=cx, cy=cy,
                        box=(x0 + x, y0 + y, bw, bh), mask=_m, view="side"))
    out.sort(key=lambda d: -d["area"])
    return out


def scan_view(dev, exp, roi, view, frames=5, max_dist=45, rotate=False):
    """
    多帧投票（按最近邻跟踪，不分桶）

    单帧的谐波峰幅度会抖动，红色五棱柱某一帧 k5 掉到阈值以下就判成圆。
    静止场景里同一件物料位置基本不动，所以按"同色 + 最近中心"把多帧的
    同一个物件归到一起，形状取多数票。用最近邻而不是网格分桶，
    是为了避免一件物料被分到相邻两个桶里。
    """
    tracks = []
    for _ in range(max(1, frames)):
        frame = grab(dev, exp, rotate=rotate)
        if frame is None:
            continue
        for it in classify_view(frame, roi, view):
            best, bd = None, 1e9
            for tr in tracks:
                if tr["color"] != it["color"]:
                    continue
                d = ((it["cx"] - tr["cx"]) ** 2 +
                     (it["cy"] - tr["cy"]) ** 2) ** 0.5
                if d < bd:
                    bd, best = d, tr
            if best is not None and bd <= max_dist:
                best["votes"][it["shape"]] = best["votes"].get(it["shape"], 0) + 1
                best["cx"] = 0.7 * best["cx"] + 0.3 * it["cx"]
                best["cy"] = 0.7 * best["cy"] + 0.3 * it["cy"]
                if it["area"] > best["rep"]["area"]:
                    best["rep"] = it
            else:
                tracks.append(dict(color=it["color"], cx=it["cx"], cy=it["cy"],
                                   votes={it["shape"]: 1}, rep=it))

    out = []
    for tr in tracks:
        shape, n = max(tr["votes"].items(), key=lambda kv: kv[1])
        rep = dict(tr["rep"])
        rep["shape"] = shape
        rep["votes"] = "%s %d/%d" % (shape, n, sum(tr["votes"].values()))
        out.append(rep)
    out.sort(key=lambda i: -i["area"])
    return out


def merge(side_items, top_items):
    """
    颜色取侧视、形状取顶视

    为什么这样分
        侧视光照好、没有大面积阴影，颜色最准；
        但它斜着看，透视会把形状压歪，数边和锥度都不靠谱。
        顶视正对着托盘，形状（顶面边数、尖顶/平顶）最准，
        但它离得远、被机身挡光，颜色偏暗容易串色。

    配对方式
        先按颜色分组，组内按 x 坐标排序后一一对应
        （三件黄色就是这么分开的），配不上的保留单视图结果。
    """
    groups = {}
    for it in side_items:
        groups.setdefault(it["color"], {"side": [], "top": []})["side"].append(it)
    for it in top_items:
        groups.setdefault(it["color"], {"side": [], "top": []})["top"].append(it)

    merged = []
    for color, g in groups.items():
        s_list = sorted(g["side"], key=lambda i: i["cx"])
        t_list = sorted(g["top"], key=lambda i: i["cx"])
        n = max(len(s_list), len(t_list))
        for k in range(n):
            s = s_list[k] if k < len(s_list) else None
            t = t_list[k] if k < len(t_list) else None
            merged.append(_fuse_pair(color, s, t))
    merged.sort(key=lambda m: -m["conf"])
    return merged


def _fuse_pair(color, s, t):
    """单件融合：颜色用侧视，形状用顶视"""
    top_shape = t["shape"] if t else None
    side_shape = s["shape"] if s else None

    if top_shape and top_shape != "SPHERE_OR_CYL":
        # 顶视给出了确定形状（棱柱/棱锥），直接用
        shape, conf = top_shape, t["conf"]
        src = "顶视"
    elif top_shape == "SPHERE_OR_CYL":
        # 顶视只能说"是圆的"（没数出谐波峰），此时分三种情况
        if side_shape in ("SPHERE", "CYLINDER"):
            shape, conf = side_shape, s["conf"]
            src = "侧视"
        elif side_shape == "AMBIG_RECT":
            shape, conf = "CYLINDER", 0.80
            src = "融合"
        elif side_shape in ("PENTA_PRISM", "HEX_PRISM", "TRI_PRISM",
                            "CUBE", "BOX"):
            # 顶视没数出边，但侧视明确看到多边形：信侧视，置信度打折
            shape, conf = side_shape, max(0.45, s["conf"] - 0.15)
            src = "侧视"
        elif side_shape in ("PYRAMID", "TRI_PYRAMID", "SQUARE_PYRAMID"):
            shape, conf = side_shape, max(0.45, s["conf"] - 0.15)
            src = "侧视"
        else:
            shape, conf = "SPHERE", 0.55
            src = "顶视"
    else:
        # 没有顶视结果，退回侧视
        shape, conf = (side_shape or "UNKNOWN"), (s["conf"] if s else 0.0)
        src = "侧视"

    return dict(color=color, shape=shape, conf=conf, source=src,
                why="颜色侧视 + 形状%s(%s)" % (src, (t or s or {}).get("why", "")[:26]),
                area=(t or s)["area"], box=(t or s)["box"],
                cx=(s or t)["cx"], cy=(s or t)["cy"],
                side_shape=side_shape, top_shape=top_shape)


def annotate(frame, items, roi):
    vis = frame.copy()
    x0, y0, x1, y1 = roi
    cv2.rectangle(vis, (x0, y0), (x1, y1), (255, 128, 0), 1)
    for i, it in enumerate(items, 1):
        x, y, w, h = it["box"]
        cv2.rectangle(vis, (x, y), (x + w, y + h), (0, 255, 0), 2)
        label = "%d %s %s %.2f" % (i, it["color"], it["shape"], it["conf"])
        cv2.putText(vis, label, (x, max(14, y - 6)),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.42, (0, 255, 0), 1, cv2.LINE_AA)
    return vis


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--side", default=SIDE_DEFAULT,
                    help="侧视设备；auto=自动挑画面最亮的那台")
    ap.add_argument("--auto-cam", dest="auto_cam", action="store_true",
                    default=True, help="自动选相机（默认开）")
    ap.add_argument("--no-auto-cam", dest="auto_cam", action="store_false")
    ap.add_argument("--top", default=TOP_DEFAULT)
    ap.add_argument("--side-exp", type=int, default=SIDE_EXP)
    ap.add_argument("--top-exp", type=int, default=TOP_EXP)
    ap.add_argument("--save", default="")
    ap.add_argument("--side-only", action="store_true")
    ap.add_argument("--frames", type=int, default=1,
                    help="每个摄像头抓几帧投票（默认 1；多帧只提高稳定性，不解决透视问题）")
    ap.add_argument("--mode", type=int, default=1,
                    help="CDC 帧里的模式字段（默认 1）")
    ap.add_argument("--no-rotate", action="store_true",
                    help="摄像头1 默认旋转 180°（倒装），加这个参数则不转")
    ap.add_argument("--send-port", default="",
                    help="坐标发送串口，如 /dev/ttyACM0；不填只打印不发")
    ap.add_argument("--send-baud", type=int, default=115200,
                    help="CDC 波特率（USB CDC 实际不敏感，保持 115200）")
    ap.add_argument("--send-cmd", default="",
                    help="逐件调用外部发送脚本的模板，可用占位符 "
                         "{x} {y} {id} {color} {shape} {bin}；"
                         "例: python3 USB_CDC_Transmit_Pos.py {x} {y}")
    ap.add_argument("--hmi-port", default="",
                    help="串口屏设备，如 /dev/ttyS0；给了才刷屏")
    ap.add_argument("--hmi-baud", type=int, default=921600)
    ap.add_argument("--px-per-mm", type=float, default=0.0,
                    help="像素到毫米的比例；0 表示未标定，按像素坐标发送")
    args = ap.parse_args()

    # 自动选相机：相机可能插在 OTG 口或 Hub 口，设备号会变。
    # 逐个试拍，取画面最亮的那个（对着托盘的是亮的，空口是全黑）。
    if getattr(args, "auto_cam", True) and args.side in (SIDE_DEFAULT, "auto"):
        try:
            import camset
            picked = camset.pick_camera()
            if picked:
                print("自动选相机: %s（配置值 %s）" % (picked, args.side))
                args.side = picked
        except Exception as e:
            print("自动选相机失败(%s)，用配置值" % e)

    rotate_side = not args.no_rotate
    t0 = time.time()

    side_frame = grab(args.side, args.side_exp, size=(640, 480),
                      rotate=rotate_side)
    top_frame = None if args.side_only else grab(args.top, args.top_exp,
                                                 size=(640, 480))

    print("=" * 58)
    print("  双摄像头识别")
    print("=" * 58)
    print("  侧视: %-45s %s" % (args.side,
                                "OK" if side_frame is not None else "打不开"))
    if not args.side_only:
        print("  顶视: %-45s %s" % (args.top,
                                    "OK" if top_frame is not None else "打不开"))
    print()

    if side_frame is None and top_frame is None:
        print("两个摄像头都打不开")
        return 2

    # ---------- 先用两个白色角点标定托盘 ----------
    # 左下角为原点、x右 y上、0..180mm。
    # 拿到它有两个用处：把像素换成毫米，以及把托盘外面的东西滤掉。
    tf = None
    if side_frame is not None:
        mk = tray_frame.find_markers(side_frame)
        if mk:
            p1, p2 = mk
            tf = tray_frame.build_transform(p1, p2,
                                            shape=side_frame.shape[:2])
            if tf:
                print("角点标定: (%.0f,%.0f)/(%.0f,%.0f) %s  "
                      "像素距 %.1f -> %.3f px/mm  原点(左下)=(%.0f,%.0f)"
                      % (p1[0], p1[1], p2[0], p2[1], tf["kind"],
                         tf["length"], tf["px_per_mm"],
                         tf["origin"][0], tf["origin"][1]))
        if tf is None:
            print("没找到两个白色角点，本次按像素坐标输出")
    print()

    side_items = scan_view(args.side, args.side_exp, SIDE_ROI, "side",
                           args.frames, rotate=rotate_side) \
        if side_frame is not None else []
    top_items = scan_view(args.top, args.top_exp, TOP_ROI, "top",
                          args.frames) if top_frame is not None else []

    # 托盘外面的东西（机架、线缆、灯带）不算物料：
    # 标定成功后按毫米范围 0..180 一刀切掉，比调 ROI 稳。
    if tf is not None:
        kept = []
        for it in side_items:
            mx, my = tray_frame.to_mm(tf, (it["cx"], it["cy"]))
            if -8 <= mx <= 188 and -8 <= my <= 188:
                it["mx"], it["my"] = mx, my
                kept.append(it)
        if side_items:
            print("托盘范围过滤: %d 件 -> %d 件" % (len(side_items), len(kept)))
            print()
        side_items = kept

    for title, items in (("侧视", side_items), ("顶视", top_items)):
        if not items:
            continue
        print("--- %s 识别到 %d 件 ---" % (title, len(items)))
        for i, it in enumerate(items, 1):
            print("  #%-2d %-6s %-12s conf=%.2f  %s"
                  % (i, spec.color_cn(it["color"]),
                     spec.shape_cn(it["shape"]), it["conf"], it["why"][:38]))
        print()

    merged = merge(side_items, top_items)

    print("=" * 58)
    print("  最终结果（颜色取侧视 / 形状取顶视）")
    print("=" * 58)
    print("  %-3s %-6s %-12s %-6s %-6s %s"
          % ("#", "颜色", "形状", "来源", "置信", "两路对比"))
    print("  " + "-" * 70)
    for i, it in enumerate(merged, 1):
        ss = spec.shape_cn(it["side_shape"]) if it["side_shape"] else "-"
        ts = spec.shape_cn(it["top_shape"]) if it["top_shape"] else "-"
        print("  %-3d %-6s %-12s %-6s %.2f   侧:%s  顶:%s"
              % (i, spec.color_cn(it["color"]), spec.shape_cn(it["shape"]),
                 it["source"], it["conf"], ss, ts))
    print()
    print("  共 %d 件，耗时 %.2f 秒" % (len(merged), time.time() - t0))

    # ---------- 坐标：用前面标定好的托盘变换 ----------
    sx0, sy0, sx1, sy1 = SIDE_ROI
    if tf is not None:
        unit = "mm"
    elif args.px_per_mm > 0:
        unit = "mm"
    else:
        unit = "px"

    if tf is None and args.px_per_mm <= 0:
        print("  注意：未标定，坐标单位是像素（协议里仍按 0.1mm 字段装）")

    print()
    print("=" * 58)
    print("  坐标（原点=托盘左下角，x向右 y向上，单位 %s）" % unit)
    print("=" * 58)
    print("  %-3s %-6s %-12s %-4s %8s %8s" % ("#", "颜色", "形状", "盒", "x", "y"))
    print("  " + "-" * 52)

    coords = []
    for i, it in enumerate(merged, 1):
        if tf is not None:
            x, y = tray_frame.to_mm(tf, (it["cx"], it["cy"]))
        else:
            x = it["cx"] - sx0
            y = sy1 - it["cy"]          # 图像 y 向下，翻转成向上
            if args.px_per_mm > 0:
                x = x / args.px_per_mm
                y = y / args.px_per_mm
        try:
            b = spec.bin_for(it["shape"], it["color"])
        except Exception:
            b = 1
        coords.append(dict(id=i, bin=b, color=it["color"], shape=it["shape"],
                           x_mm=float(x), y_mm=float(y), theta=0.0,
                           conf=float(it["conf"])))
        print("  %-3d %-6s %-12s %-4d %8.1f %8.1f"
              % (i, spec.color_cn(it["color"]), spec.shape_cn(it["shape"]),
                 b, x, y))
    print()

    # ---------- 发送（对方一次只收一件，所以逐件单独发） ----------
    if args.send_cmd:
        import subprocess as _sp
        print("  逐件调用外部脚本：%s" % args.send_cmd)
        ok = 0
        for c in coords:
            try:
                line = args.send_cmd.format(
                    x=c["x_mm"], y=c["y_mm"], id=c["id"],
                    color=c["color"], shape=c["shape"], bin=c["bin"])
            except Exception as e:
                print("    模板占位符错误: %s" % e)
                break
            try:
                r = _sp.run(line, shell=True, capture_output=True, timeout=10)
                if r.returncode == 0:
                    ok += 1
                    print("    #%d -> %s" % (c["id"], line))
                else:
                    print("    #%d 失败(%d): %s"
                          % (c["id"], r.returncode,
                             r.stderr.decode("utf-8", "replace")[:80]))
            except Exception as e:
                print("    #%d 调用异常: %s" % (c["id"], e))
            time.sleep(0.06)
        print("  已发送 %d/%d 件" % (ok, len(coords)))
        print()

    if args.send_port:
        try:
            import cdc_pos
            sender = cdc_pos.CdcSender(args.send_port, args.send_baud)
        except Exception as e:
            print("  发送失败：打不开 %s (%s)" % (args.send_port, e))
        else:
            print("  逐件发送到 %s（AA55 帧, mode=%d, 共 %d 件）..."
                  % (args.send_port, args.mode, len(coords)))
            ok = 0
            for c in coords:
                try:
                    f = sender.send(args.mode, c["x_mm"], c["y_mm"])
                    ok += 1
                    print("    #%d %-6s %-10s (%.1f, %.1f)  %s"
                          % (c["id"], spec.color_cn(c["color"]),
                             spec.shape_cn(c["shape"]),
                             c["x_mm"], c["y_mm"], f.hex(" ")))
                except Exception as e:
                    print("    #%d 发送失败: %s" % (c["id"], e))
                time.sleep(0.05)
            sender.close()
            print("  已发送 %d/%d 件" % (ok, len(coords)))
            print()

    # ---------- 刷屏 ----------
    # 屏幕只做显示：图标是矢量画的，颜色/形状/坐标都是中文自绘字形，
    # 不依赖屏里原有的图片库，也不用重烧 .tft。
    if args.hmi_port:
        try:
            import hmi as _hmi
            h = _hmi.HMI(port=args.hmi_port, baud=args.hmi_baud)
        except Exception as e:
            print("  刷屏失败：%s" % e)
        else:
            rows = []
            for c in coords:
                rows.append(dict(color=c["color"],
                                 color_cn=spec.color_cn(c["color"]),
                                 shape=c["shape"],
                                 shape_cn=spec.shape_cn(c["shape"]),
                                 x=c["x_mm"], y=c["y_mm"],
                                 conf=c["conf"]))
            t = time.time()
            h.show_results(rows, header="智能分拣",
                           status="状态:识别完成 共%d件" % len(rows))
            h.close()
            print("  已刷屏：%d 件，%.2f 秒" % (len(rows), time.time() - t))
            print()

    if args.save:
        base = side_frame if side_frame is not None else top_frame
        roi = SIDE_ROI if side_frame is not None else TOP_ROI
        vis = annotate(base, merged, roi)
        cv2.imwrite(args.save, vis)
        print("  标注图: %s (%d 字节)" % (args.save, os.path.getsize(args.save)))

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
