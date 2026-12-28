# -*- coding: utf-8 -*-
"""
相机参数设置 + 自动选相机

为什么需要"自动选"
    两个 USB 口（OTG 口 / Hub 口）对应的 /dev/videoN 会随插拔变化。
    现场只有一台相机时，它插在哪个口上，设备号就不一样。
    所以不写死路径，而是逐个试拍一帧，取画面最亮的那个。
    （对着托盘的相机画面是亮的；空接的口要么打不开，要么全黑。）

颜色参数
    现场底板换成白纸，暖光下纸会被读成"棕色"，撞上棕/灰规则。
    实测把白平衡调到 3600、曝光 500，纸变成 H125 S15 V185，
    落进物料规则的空档，任何颜色都不命中。
"""

import os
import subprocess

import cv2

# 现场实测值（换灯或换底板要重标）
DEFAULT_WB = 3600
DEFAULT_EXP = 500
# 侧视比俯视暗很多（画面大部分是机械结构），实测 2200 左右最合适
SIDE_EXP = 1400

_CACHE = {}


def set_cam(dev, exp=DEFAULT_EXP, wb=DEFAULT_WB, auto_wb=False):
    """设置曝光和白平衡"""
    args = ["v4l2-ctl", "-d", dev,
            "-c", "auto_exposure=1",
            "-c", "exposure_time_absolute=%d" % int(exp)]
    if auto_wb:
        args += ["-c", "white_balance_automatic=1"]
    else:
        args += ["-c", "white_balance_automatic=0",
                 "-c", "white_balance_temperature=%d" % int(wb)]
    try:
        subprocess.run(args, stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL, timeout=6)
    except Exception:
        pass


def open_cam(dev, size=(640, 480)):
    cap = cv2.VideoCapture(dev, cv2.CAP_V4L2)
    if not cap.isOpened():
        return None
    cap.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*"MJPG"))
    cap.set(cv2.CAP_PROP_FRAME_WIDTH, size[0])
    cap.set(cv2.CAP_PROP_FRAME_HEIGHT, size[1])
    cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
    return cap


# 常驻相机 + 上次设过的参数。
# 每帧都 open/close USB 相机要 1~2 秒（MJPG 协商），一件抓两次图
# 光这一项就烧掉 3~4 秒；而比赛限时 15 秒/件。
_CAPS = {}
_LAST = {}


def _get_cap(dev, size):
    key = (dev, size)
    cap = _CAPS.get(key)
    if cap is not None and cap.isOpened():
        return cap
    cap = open_cam(dev, size)
    if cap is None:
        return None
    _CAPS[key] = cap
    return cap


def grab(dev, exp=DEFAULT_EXP, wb=DEFAULT_WB, warmup=8,
         size=(640, 480), rotate=False):
    """按给定参数抓一帧（相机常驻，参数没变就不重设）"""
    # 曝光/白平衡只在变化时设一次，省掉子进程开销
    key = (dev, int(exp), int(wb))
    if _LAST.get(dev) != key:
        set_cam(dev, exp, wb)
        _LAST[dev] = key

    cap = _get_cap(dev, size)
    if cap is None:
        return None
    fr = None
    miss = 0
    for _ in range(max(1, warmup)):
        ok, f = cap.read()
        if ok and f is not None:
            fr = f
            miss = 0
        else:
            miss += 1
            if miss >= 3:
                # 相机可能掉线，重开一次
                try:
                    cap.release()
                except Exception:
                    pass
                _CAPS.pop((dev, size), None)
                cap = _get_cap(dev, size)
                if cap is None:
                    return None
    if rotate and fr is not None:
        fr = cv2.rotate(fr, cv2.ROTATE_180)
    return fr


def release_all():
    """关掉所有常驻相机"""
    for k, c in list(_CAPS.items()):
        try:
            c.release()
        except Exception:
            pass
        _CAPS.pop(k, None)
    _LAST.clear()


def probe(dev, exp=DEFAULT_EXP, wb=DEFAULT_WB, warmup=6):
    """试拍一帧，返回 (dev, frame, 亮度)"""
    fr = grab(dev, exp, wb, warmup)
    if fr is None:
        return None
    g = cv2.cvtColor(fr, cv2.COLOR_BGR2GRAY)
    return (dev, fr, float(g.mean()))


def pick_camera(exclude=(), exp=DEFAULT_EXP, wb=DEFAULT_WB, min_mean=20.0):
    """
    扫 /dev/video0..7，返回画面最亮的可用相机路径

    min_mean 以下认为是对着黑片/没接信号的口。
    结果会缓存，避免每次抓拍都扫一遍。
    """
    key = (tuple(sorted(exclude)), exp, wb)
    if key in _CACHE:
        return _CACHE[key]

    best = None
    for i in range(8):
        dev = "/dev/video%d" % i
        if dev in exclude or not os.path.exists(dev):
            continue
        r = probe(dev, exp, wb)
        if r is None:
            continue
        _, _, mean = r
        if mean < min_mean:
            continue
        if best is None or mean > best[2]:
            best = r
    _CACHE[key] = best[0] if best else None
    return _CACHE[key]


def clear_cache():
    _CACHE.clear()


if __name__ == "__main__":
    import sys
    sys.stdout.reconfigure(encoding="utf-8")
    print("扫描相机（曝光 %d 白平衡 %d）" % (DEFAULT_EXP, DEFAULT_WB))
    print("%-14s %-10s %s" % ("设备", "亮度", "判定"))
    print("-" * 40)
    for i in range(8):
        dev = "/dev/video%d" % i
        if not os.path.exists(dev):
            continue
        r = probe(dev)
        if r is None:
            print("%-14s %-10s 打不开" % (dev, "-"))
            continue
        _, _, mean = r
        print("%-14s %-10.1f %s" % (dev, mean,
                                    "可用" if mean >= 20 else "太暗，跳过"))
    pick = pick_camera()
    print()
    print("选中: %s" % (pick or "没有可用相机"))


def grab_auto(dev, target=100.0, exp=None, wb=None, warmup=8,
              tries=4, tol=12.0):
    """自动曝光抓帧：反复调曝光，直到画面灰度均值接近 target。

    现场光照变化很大（同一曝光下均值 32~150 都出现过），
    固定曝光会让颜色阈值失效。这里按亮度闭环把曝光调到位。
    """
    import cv2

    if exp is None:
        exp = DEFAULT_EXP
    if wb is None:
        wb = DEFAULT_WB
    best = None
    for _ in range(tries):
        fr = grab(dev, exp, wb, warmup=warmup)
        if fr is None:
            return None
        g = cv2.cvtColor(fr, cv2.COLOR_BGR2GRAY).mean()
        err = target - g
        if best is None or abs(err) < abs(best[0]):
            best = (err, exp, fr, g)
        if abs(err) <= tol:
            break
        # 按比例调整，限制单次倍数避免震荡
        ratio = max(0.4, min(2.5, target / max(g, 1.0)))
        exp = int(max(20, min(6000, round(exp * ratio))))
    return best[2]
