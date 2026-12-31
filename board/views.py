# -*- coding: utf-8 -*-
"""
两路识别（侧视 + 俯视）

现场约定
    侧视  video2   从左下角开始排
    俯视  video0   从右下角开始排

坐标归一化（便于两路互相换算）
    u  水平，0 在起点那一侧
    v  竖直，0 在最下面，1 在最上面（y 向上为正）

    侧视  u=0 在左   u=1 在右
    俯视  u=0 在右   u=1 在左     ← 从右下开始，反着数

排序
    v 小的先（靠下优先），同高时 u 小的先

分工
    侧视判颜色（斜看成像更准，且只取颜色不判形状）
    俯视判形状（正对托盘，谐波判边可靠）
"""

import json
import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

import cv2
import numpy as np

sys.stdout.reconfigure(encoding="utf-8")

import recognize
import shape_geom
import spec

CFG = os.path.join(os.path.dirname(os.path.abspath(__file__)), "cameras.json")

MIN_AREA_SIDE = 1500
MIN_AREA_TOP = 2000


def load_cfg():
    d = dict(side="/dev/video2", top="/dev/video0",
             side_exp=800, top_exp=800, wb=3600)
    if os.path.exists(CFG):
        try:
            with open(CFG, encoding="utf-8") as f:
                d.update(json.load(f))
        except Exception:
            pass
    return d


# ------------------------------------------------------------------ 坐标
def norm_pos(cx, cy, w, h, origin="bl"):
    """
    像素 -> 归一化坐标

    origin="bl"  左下为 (0,0)，u 向右增
    origin="br"  右下为 (0,0)，u 向左增
    """
    u = cx / float(w)
    if origin == "br":
        u = 1.0 - u
    v = (h - cy) / float(h)          # y 向上为正
    return u, v


def order_objects(objs):
    """靠下的先，同高按 u 小的先"""
    return sorted(objs, key=lambda o: (round(o["v"], 3), o["u"]))


# ------------------------------------------------------------------ 侧视
def scan_side(frame, min_area=MIN_AREA_SIDE, with_shape=False):
    """侧视：只判颜色，从左下角开始排

    with_shape=False 时不跑侧视形状识别。
    形状现在由俯视统一给（同一件物料侧视斜看判不准），
    侧视那套 classify_view 要对每个轮廓做 FFT，白跑一遍很费时；
    白平衡也只做一次，直接复用给 side_colors。
    """
    if frame is None:
        return []
    h, w = frame.shape[:2]
    work = recognize.white_patch(frame)
    side_shapes = []
    if with_shape:
        side_shapes = recognize.classify_view(work, recognize.SIDE_ROI, "side")

    out = []
    import mapper as _mp
    # 深色物料兜底：WB 后 V<=110 的暗物体（阈值缝隙漏掉的那些）
    _cands = list(recognize.side_colors(work, roi=recognize.SIDE_ROI,
                                         min_area=min_area, do_wb=False))
    for _d in recognize.dark_objects(work, roi=recognize.SIDE_ROI):
        if any(abs(_d["cx"] - _c["cx"]) <= 25 and abs(_d["cy"] - _c["cy"]) <= 25
               for _c in _cands):
            continue
        _cands.append(_d)

    for it in _cands:
        u, v = norm_pos(it["cx"], it["cy"], w, h, "bl")
        # 就近取一个侧视形状结果（用来解开球/圆柱的歧义）
        shp, shp_conf, _d = None, 0.0, 999
        for cand in side_shapes:
            dd = abs(cand["cx"] - it["cx"]) + abs(cand["cy"] - it["cy"])
            if dd < _d:
                _d, shp, shp_conf = dd, cand["shape"], cand["conf"]
        if _d > 120:
            shp, shp_conf = None, 0.0
        # 托盘外的机械结构一律丢掉。
        # 实测空托盘时画面左上角的暗边框会被判成"深蓝"，
        # 映射出 (46.9, 171.7)，明显在标定托盘之外。
        _o = _mp.obj_from_pixel((it["cx"], it["cy"]), (0.0, 0.0), "side")
        if _o is None or not _mp.in_tray(_o[0], _o[1]):
            continue
        out.append(dict(color=it["color"], shape=shp, conf=shp_conf,
                        area=it["area"], cx=it["cx"], cy=it["cy"],
                        box=it["box"], u=u, v=v, view="side",
                        mask=it.get("mask")))
    try:
        import assist_scope
        out = assist_scope.apply_colors(out)
    except Exception:
        pass
    return order_objects(out)


# ------------------------------------------------------------------ 俯视
def _otsu_local_mask(gray, cx, cy, half=70):
    """以候选中心为中心，用 Otsu 局部阈值重新切一张干净的俯视 mask。

    2026-12-31: 深色物体用全图 V<110 切出来的 mask 常偏小/碎，
    灰块 192130 的顶面亮(V≈188)根本进不了 V<110 的 mask。
    局部 Otsu 能把整块切出来（130 的圆度从 0.5 → 0.82，n=6 正六边形）。
    """
    h, w = gray.shape[:2]
    x0 = int(max(0, cx - half)); x1 = int(min(w, cx + half))
    y0 = int(max(0, cy - half)); y1 = int(min(h, cy + half))
    crop = gray[y0:y1, x0:x1]
    if crop.size < 400:
        return None
    thr, _ = cv2.threshold(crop, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    cxi = int(np.clip(round(cx - x0), 0, crop.shape[1] - 1))
    cyi = int(np.clip(round(cy - y0), 0, crop.shape[0] - 1))
    best = None
    for pol in (cv2.THRESH_BINARY, cv2.THRESH_BINARY_INV):
        _, m = cv2.threshold(crop, thr, 255, pol)
        m = cv2.morphologyEx(m, cv2.MORPH_OPEN, np.ones((5, 5), np.uint8))
        m = cv2.morphologyEx(m, cv2.MORPH_CLOSE, np.ones((7, 7), np.uint8))
        n, lab, st, ct = cv2.connectedComponentsWithStats(m, 8)
        i = int(lab[cyi, cxi])
        if i == 0:
            continue
        a = float(st[i, cv2.CC_STAT_AREA])
        if a < 300 or a > 40000:
            continue
        if best is None or a > best[0]:
            full = np.zeros((h, w), np.uint8)
            full[y0:y1, x0:x1] = ((lab == i) * 255).astype(np.uint8)
            best = (a, full)
    return None if best is None else best[1]


def scan_top(frame, min_area=MIN_AREA_TOP, split_over=30000):
    """俯视：判形状 + 位置，从右下角开始排

    分两步
        1. 先按整块识别（recognize.detect）。单件物料的最大面积约 26000 像素，
           整块识别能拿到准确的颜色质心。
        2. 只有面积超过 split_over 的才当成「两件粘在一起」去拆。
           之前无条件拆，一个蓝块被拆成四片，质心偏了 60mm。
    """
    if frame is None:
        return []
    h, w = frame.shape[:2]
    import recognize as _rec
    import top_split
    work = _rec.white_patch(frame)
    gray = cv2.cvtColor(work, cv2.COLOR_BGR2GRAY)

    out = []
    for it in _rec.detect(work, (0, 0, w, h)):
        if it["area"] <= split_over:
            import shape_poly
            sh, cf, _why = shape_poly.classify_top(it["mask"])
            res = dict(shape=sh, conf=cf)
            out.append(dict(color=it["color"], shape=res["shape"],
                            conf=float(res.get("conf", 0.0)),
                            area=it["area"], cx=it["cx"], cy=it["cy"],
                            box=it["box"], view="top"))
            continue
        # 过大，按拆粘连再试
        for p in top_split.scan_top_split(work, min_area=min_area):
            if p["area"] < min_area:
                continue
            out.append(dict(color=p["color"], shape=p["shape"],
                            conf=float(p.get("conf", 0.0)),
                            area=p["area"], cx=p["cx"], cy=p["cy"],
                            box=p["box"], view="top"))

    # 深色物料的俯视兜底（同侧视）：WB 后 V<=110 的暗块。
    # 这些照片里深色物体的颜色掩膜会碎掉，recognize.detect 完全给不出候选。
    import shape_poly
    for d in _rec.dark_objects(work, roi=None):
        if any(abs(d["cx"] - o["cx"]) <= 25 and abs(d["cy"] - o["cy"]) <= 25
               for o in out):
            continue
        sh, cf, _why = shape_poly.classify_top(d["mask"])
        out.append(dict(color=d["color"], shape=sh, conf=float(cf),
                        area=d["area"], cx=d["cx"], cy=d["cy"],
                        box=d["box"], view="top"))

    # 用局部 Otsu mask 重新判一遍形状（圆、六棱柱、圆锥都靠这一步才判得对）
    try:
        import shape_geom as _sg
        for it in out:
            mm = _otsu_local_mask(gray, it["cx"], it["cy"])
            if mm is None:
                continue
            _rr = _sg.classify_one(mm, "top", gray=gray)
            if _rr.get("shape") not in (None, "UNKNOWN"):
                it["shape"] = _rr["shape"]
                it["conf"] = float(_rr.get("conf", 0.0))
    except Exception:
        pass

    for it in out:
        u, v = norm_pos(it["cx"], it["cy"], w, h, "br")
        it["u"], it["v"] = u, v
    try:
        import assist_scope
        out = assist_scope.apply_shapes(out)
    except Exception:
        pass
    return order_objects(out)


# ------------------------------------------------------------------ 融合
def fuse(side_items, top_items, tol=0.12):
    """把侧视的颜色贴到俯视的物件上，配不上就用俯视自己的颜色"""
    out = []
    used = set()
    for t in top_items:
        best, bd = None, 1e9
        for j, s in enumerate(side_items):
            if j in used:
                continue
            d = ((t["u"] - s["u"]) ** 2 + (t["v"] - s["v"]) ** 2) ** 0.5
            if d < bd:
                bd, best = d, j
        o = dict(t)
        matched = side_items[best] if (best is not None and bd <= tol) else None
        # 俯视分不开球和圆柱，交给侧视定
        if (o.get("shape") in ("SPHERE_OR_CYL", "PYRAMID", None)
                and matched and matched.get("shape")):
            o["shape"] = matched["shape"]
            o["shape_src"] = "side"
        else:
            o["shape_src"] = "top"
        if best is not None and bd <= tol:
            o["color"] = side_items[best]["color"]
            o["color_src"] = "side"
            o["match_dist"] = round(bd, 3)
            used.add(best)
        else:
            o["color_src"] = "top"
            o["match_dist"] = None
        out.append(o)
    return out


# ------------------------------------------------------------------ 显示
def show(title, items, origin):
    print("  %s（%s起）%d 件:" % (title, "左下" if origin == "bl" else "右下",
                                  len(items)))
    if not items:
        print("      （空）")
        return
    print("      %-3s %-6s %-10s %6s %6s %8s %5s"
          % ("#", "颜色", "形状", "u", "v", "面积", "置信"))
    for i, it in enumerate(items, 1):
        print("      %-3d %-6s %-10s %6.3f %6.3f %8.0f %5.2f"
              % (i, spec.color_cn(it["color"]),
                 spec.shape_cn(it["shape"]) if it.get("shape") else "-",
                 it["u"], it["v"], it["area"], it.get("conf", 0)))


def main():
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--side-img", default="")
    ap.add_argument("--top-img", default="")
    ap.add_argument("--live", action="store_true", help="从相机实时抓")
    a = ap.parse_args()

    cfg = load_cfg()

    if a.side_img:
        sfr = cv2.imdecode(np.fromfile(a.side_img, dtype=np.uint8),
                           cv2.IMREAD_COLOR)
    elif a.live:
        import camset
        sfr = camset.grab(cfg["side"], cfg["side_exp"], cfg["wb"], warmup=12)
    else:
        sfr = None

    if a.top_img:
        tfr = cv2.imdecode(np.fromfile(a.top_img, dtype=np.uint8),
                           cv2.IMREAD_COLOR)
    elif a.live:
        import camset
        tfr = camset.grab(cfg["top"], cfg["top_exp"], cfg["wb"], warmup=12)
    else:
        tfr = None

    print("=" * 64)
    print("  两路识别")
    print("=" * 64)

    side = scan_side(sfr)
    top = scan_top(tfr)

    show("侧视", side, "bl")
    print()
    show("俯视", top, "br")
    print()

    fused = fuse(side, top)
    print("  融合后 %d 件:" % len(fused))
    print("      %-3s %-6s %-10s %6s %6s %8s"
          % ("#", "颜色", "形状", "u", "v", "颜色来源"))
    for i, it in enumerate(fused, 1):
        print("      %-3d %-6s %-10s %6.3f %6.3f %8s"
              % (i, spec.color_cn(it["color"]), spec.shape_cn(it["shape"]),
                 it["u"], it["v"], it["color_src"]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
