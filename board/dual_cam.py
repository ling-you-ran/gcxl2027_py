# -*- coding: utf-8 -*-
"""
双摄像头采集与联动

两个摄像头角色不同
    侧视 side  看到整个托盘，负责：发现物料、颜色、托盘坐标
    顶视 top   装在夹爪正上方约 40mm，视野只有几十毫米，
               只能在"夹爪对准某件物料"时看到它，负责：精确数边

联动时序（与机构配合）
    1. 侧视拍一张，列出托盘上所有物料（位置 + 颜色 + 粗形状）
    2. 上层应用选一件，把夹爪移过去
    3. 顶视拍一张，得到这件物料的精确形状
    4. 融合：颜色取侧视（顶视只有局部，颜色可能受阴影影响）
             形状取顶视边数 + 侧视锥度
    5. 定盒、出す坐标、显示、抓取

设备路径
    两个摄像头序列号相同，不能用 /dev/v4l/by-id（会冲突），
    必须用 /dev/v4l/by-path（按物理端口区分）。
"""

import os
import time

import numpy as np

try:
    import cv2
except ImportError:
    cv2 = None

import color_rules
import shape_geom


# 物理端口路径（现场用 ls /dev/v4l/by-path/ 确认后填这里）
DEFAULT_SIDE_PATH = "/dev/v4l/by-path/platform-xhci-hcd.1.auto-usb-0:1.1:1.0-video-index0"
# 顶视摄像头直插在 OTG 口（Bus 001 / xhci-hcd.0），不在 Hub 上
DEFAULT_TOP_PATH = "/dev/v4l/by-path/platform-xhci-hcd.0.auto-usb-0:1:1.0-video-index0"

DEFAULT_W, DEFAULT_H = 1280, 720


class Cam:
    """单个 USB 摄像头"""

    def __init__(self, path, width=DEFAULT_W, height=DEFAULT_H,
                 fourcc="MJPG", exposure=None, index=None, name=""):
        self.path = path
        self.index = index
        self.width = width
        self.height = height
        self.fourcc = fourcc
        self.exposure = exposure
        self.name = name or os.path.basename(str(path))
        self.cap = None

    def open(self):
        src = self.index if self.index is not None else self.path
        if self.exposure is not None and self.path:
            os.system("v4l2-ctl -d %s -c auto_exposure=1 "
                      "-c exposure_time_absolute=%d >/dev/null 2>&1"
                      % (self.path, self.exposure))
        cap = cv2.VideoCapture(src, cv2.CAP_V4L2)
        cap.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*self.fourcc))
        cap.set(cv2.CAP_PROP_FRAME_WIDTH, self.width)
        cap.set(cv2.CAP_PROP_FRAME_HEIGHT, self.height)
        cap.set(cv2.CAP_PROP_FPS, 30)
        if not cap.isOpened():
            return False
        self.cap = cap
        return True

    def grab(self, warmup=6):
        """抓一帧（丢掉前几帧，等自动曝光稳定）"""
        if self.cap is None:
            return None
        fr = None
        for _ in range(max(1, warmup)):
            ok, f = self.cap.read()
            if ok and f is not None:
                fr = f
        return fr

    def close(self):
        if self.cap is not None:
            try:
                self.cap.release()
            except Exception:
                pass
            self.cap = None


class DualCamera:
    """两个摄像头一起管理；任何一个缺失也能降级运行"""

    def __init__(self, side_path=DEFAULT_SIDE_PATH, top_path=DEFAULT_TOP_PATH,
                 side_exposure=600, top_exposure=300,
                 top_size=(800, 600)):
        self.side = Cam(side_path, name="side", exposure=side_exposure)
        self.top = Cam(top_path, width=top_size[0], height=top_size[1],
                       name="top", exposure=top_exposure)
        self.status = {}

    def open(self):
        self.status["side"] = self.side.open()
        self.status["top"] = self.top.open()
        return self.status

    def close(self):
        self.side.close()
        self.top.close()

    def capture_pair(self):
        return self.side.grab(), self.top.grab()

    def has(self, which):
        return bool(self.status.get(which))


# --------------------------------------------------------------------------
# 侧视：整托盘检测
# --------------------------------------------------------------------------
class TrayDetector:
    """
    侧视检测：找出托盘上所有物料

    roi        托盘内底范围 (x0,y0,x1,y1)，用来排除托盘外的机器本体/线缆
    min_area   最小像素面积
    """

    def __init__(self, roi=None, min_area=1200, max_area_frac=0.12,
                 black_min_area=6000, merge_dist=40):
        self.roi = roi
        self.min_area = min_area
        self.max_area_frac = max_area_frac
        self.black_min_area = black_min_area
        self.merge_dist = merge_dist

    def detect(self, bgr):
        if bgr is None:
            return []
        h, w = bgr.shape[:2]
        max_area = self.max_area_frac * w * h
        masks = color_rules.build_masks(bgr)
        out = []

        for cname, m in masks:
            amin = self.black_min_area if cname == "BLACK" else self.min_area
            for c in cv2.findContours(m, cv2.RETR_EXTERNAL,
                                      cv2.CHAIN_APPROX_SIMPLE)[0]:
                a = cv2.contourArea(c)
                if a < amin or a > max_area:
                    continue
                x, y, bw, bh = cv2.boundingRect(c)
                if max(bw, bh) / max(1.0, min(bw, bh)) > 3.0:
                    continue
                cx, cy = x + bw // 2, y + bh // 2
                if self.roi:
                    x0, y0, x1, y1 = self.roi
                    if not (x0 <= cx <= x1 and y0 <= cy <= y1):
                        continue
                # 用轮廓精确生成该物体的掩膜，供形状判别
                om = np.zeros(m.shape, np.uint8)
                cv2.drawContours(om, [c], -1, 255, -1)
                out.append(dict(color=cname, mask=om, contour=c,
                                box=(x, y, bw, bh), cx=cx, cy=cy, area=a,
                                source="side"))

        # 同位置去重（一个物体可能同时命中多条颜色规则）
        out.sort(key=lambda o: -o["area"])
        keep = []
        for o in out:
            if all(abs(o["cx"] - k["cx"]) > self.merge_dist or
                   abs(o["cy"] - k["cy"]) > self.merge_dist for k in keep):
                keep.append(o)
        return keep


# --------------------------------------------------------------------------
# 顶视：单件精判
# --------------------------------------------------------------------------
class GripperDetector:
    """
    顶视检测：视野里通常只有一件物料，取最大的色块
    """

    def __init__(self, min_area=800, max_area_frac=0.85):
        self.min_area = min_area
        self.max_area_frac = max_area_frac

    def detect(self, bgr):
        if bgr is None:
            return []
        h, w = bgr.shape[:2]
        max_area = self.max_area_frac * w * h
        out = []
        for cname, m in color_rules.build_masks(bgr):
            for c in cv2.findContours(m, cv2.RETR_EXTERNAL,
                                      cv2.CHAIN_APPROX_SIMPLE)[0]:
                a = cv2.contourArea(c)
                if a < self.min_area or a > max_area:
                    continue
                om = np.zeros(m.shape, np.uint8)
                cv2.drawContours(om, [c], -1, 255, -1)
                x, y, bw, bh = cv2.boundingRect(c)
                out.append(dict(color=cname, mask=om, contour=c,
                                box=(x, y, bw, bh), cx=x + bw // 2,
                                cy=y + bh // 2, area=a, source="top"))
        out.sort(key=lambda o: -o["area"])
        # 顶视只要最像样的一个
        return out[:1]


# --------------------------------------------------------------------------
# 联动：融合一件物料
# --------------------------------------------------------------------------
def analyze_object(side_obj=None, top_obj=None):
    """
    给定同一件物料在两个视图里的检测结果，输出最终判定

    返回 dict
        color    颜色键
        shape    形状键
        conf     置信度
        sides    推得边数
        why      判别依据
        box      侧视外框（供坐标换算用）
    """
    side_mask = side_obj["mask"] if side_obj else None
    top_mask = top_obj["mask"] if top_obj else None

    s_res = shape_geom.classify_one(side_mask, "side") if side_mask is not None else None
    t_res = shape_geom.classify_one(top_mask, "top") if top_mask is not None else None
    fused = shape_geom.fuse(s_res, t_res)

    # 颜色：主用侧视（视野内有完整光照），顶视只作补充
    color = "UNKNOWN"
    if side_obj:
        color = side_obj["color"]
    elif top_obj:
        color = top_obj["color"]

    return dict(color=color,
                shape=fused["shape"],
                conf=fused.get("conf", 0.0),
                sides=fused.get("sides"),
                is_pyramid=fused.get("is_pyramid"),
                why=fused.get("why", ""),
                area=(side_obj.get("area", 0.0) if side_obj else
                      (top_obj.get("area", 0.0) if top_obj else 0.0)),
                box=side_obj["box"] if side_obj else (
                    top_obj["box"] if top_obj else None),
                cx=side_obj["cx"] if side_obj else None,
                cy=side_obj["cy"] if side_obj else None)


def list_video_paths():
    """列出可用的 by-path 设备，方便现场配对"""
    base = "/dev/v4l/by-path"
    if not os.path.isdir(base):
        return []
    return sorted(n for n in os.listdir(base) if n.endswith("video-index0"))


if __name__ == "__main__":
    print("可用视频设备（by-path）：")
    for p in list_video_paths():
        print("  " + p)
    if not list_video_paths():
        print("  （本机没有 /dev/v4l/by-path，需在板子上运行）")
