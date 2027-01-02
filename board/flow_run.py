# -*- coding: utf-8 -*-
"""
分拣流程（按现场确认的时序）

单件时序
    1. 侧视拍一张 -> 识别 -> 取最靠左下角的那一件，得到坐标
    2. 发 11（仅移动）+ 坐标
    3. 等电控回 ok
    4. 俯视拍一张 -> 识别 -> 从右下角开始排序，得到该件的坐标和形状
    5. 分盒（同类同盒，从盒1开始），发 <1~6>（储物盒）+ 坐标
    6. 侧视颜色 + 俯视形状 合成这件的结果，刷屏显示
    7. 等电控回 ok
    8. 循环处理下一件

指令码
    11    仅移动
    1~6   储物盒
    -1    错误（没有空盒 / 识别不出）
    0     分类完成（全部做完）

用法
    python3 flow_run.py --once            单次：只处理一件
    python3 flow_run.py --loop            全流程：一直处理到没有物料
    python3 flow_run.py --once --send     真发（不加只打印）
    python3 flow_run.py --once --send --hmi   真发 + 刷屏
"""

import argparse
import json
import os
import sys
import time

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

sys.stdout.reconfigure(encoding="utf-8")

import binplan
import mapper
import proto
import spec
import views

CFG = os.path.join(os.path.dirname(os.path.abspath(__file__)), "cameras.json")
# 分盒键：颜色和形状都相同才算同一类
def _bin_key(obj):
    # 分类 = 颜色 + 形状，两者都相同才算同一类（赛题规则）
    # 注意：曾有一轮现场要求「只看颜色」，那是当次的临时简化，不是默认规则
    return "%s/%s" % (spec.norm_color(obj.get("color", "UNKNOWN")),
                      str(obj.get("shape", "UNKNOWN")).upper())


OK_TIMEOUT = 20.0
# 机器行程合理范围（毫米）：俯视标定不可靠时算出的坐标会远超它
SANE_LO, SANE_HI = -30.0, 300.0

# 四角标定第一张作参考：相机(26.0,3.5) 看到物块(77.0,42.8)
# 所以物块总在相机的 (51.0, 39.3) 方向上 —— 相机要站到物块的左下方
# 相机停在物块正上方，让物块落在俯视画面正中。
# 俯视标定给出：画面中心 (320,240) 对应相对偏移 (+29.38, +68.06)，
# 所以相机 = 物块 - 这个偏移。之前用 (51.0, 39.3) 是从一张旧照片来的，
# 物块落在画面偏上，看到的就成了斜的侧面，形状也就判不准。
CAM_OFFSET = (40.17, 38.20)

# 侧视标定的整体修正量。四角坐标与单点真值有约 40mm 的系统差，
# 目前用一个固定修正把已知点(像素309,108 -> 真值149.5,120.8)拉正。
# 现场试跑后按实测误差调整这两个数。
SIDE_FIX = (0.0, 0.0)

# 俯视相对位置的修正（暂不动）
TOP_FIX = (5.0, 0.0)

# True: 抓取坐标用侧视物块坐标；False: 用俯视相对位置（当前）
GRAB_FROM_SIDE = False

# 抓取时 y 的下限，低于它一律按这个值发
GRAB_Y_MIN = 49.0

# 发 1~6 盒号时 x 的下限：x < 74 一律按 74 发（只影响 1~6，不影响 11/0/-1）
GRAB_X_MIN = 74.0

# 俯视与侧视算出的位置差超过这个值(mm)，就改用侧视
FUSE_MAX_MM = 12.0

# 俯视形状多帧投票的帧数
TOP_VOTE_FRAMES = 1

# 相机坐标的修正。现场反馈：第一次侧视算出相机位后，
# x 和 y 都该再小一点。数值按实测误差调。
CAM_FIX = (0.0, 0.0)

# 限位器改位后，机器坐标系的 y 整体平移。
# 这个量加在「绝对坐标」上，相对位置（俯视偏移）不加。
Y_OFFSET = 0.0


def camera_from_object(obj):
    """物块坐标 -> 相机该走的坐标"""
    return (obj[0] - CAM_OFFSET[0], obj[1] - CAM_OFFSET[1])
MAX_ROUNDS = 20


# ------------------------------------------------------------------ 配置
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


# ------------------------------------------------------------------ 通信
class Link:
    """串口 + ok 等待"""

    def __init__(self, port="/dev/ttyACM0", baud=115200, dry=False,
                 ok_timeout=OK_TIMEOUT):
        self.dry = dry
        self.ok_timeout = ok_timeout
        self.ser = None
        self.sent = []
        if dry:
            return
        import serial
        self.ser = serial.Serial(port, baud, bytesize=8, parity="N",
                                 stopbits=1, timeout=0.1, write_timeout=3.0)
        self.ser.reset_input_buffer()

    def send(self, mode, x, y):
        import cdc_pos
        frame = cdc_pos.build_frame(int(mode), float(x), float(y))
        self.sent.append((int(mode), float(x), float(y)))
        if self.dry:
            print("      [干跑] %s  帧 %s"
                  % (proto.describe(mode, x, y), frame.hex(" ")))
            return True
        n = self.ser.write(frame)
        self.ser.flush()
        print("      -> %s  帧 %s" % (proto.describe(mode, x, y),
                                      frame.hex(" ")))
        return n == len(frame)

    def wait_ok(self, timeout=None, quiet=False):
        """等电控回 ok（大小写都认）"""
        if self.dry:
            if not quiet:
                print("      [干跑] 假定收到 ok")
            return True
        t_end = time.time() + (timeout or self.ok_timeout)
        buf = bytearray()
        while time.time() < t_end:
            try:
                chunk = self.ser.read(64)
            except Exception:
                chunk = b""
            if chunk:
                buf += chunk
                low = bytes(buf).lower()
                if b"ok" in low:
                    if not quiet:
                        print("      <- 收到 ok  (%s)" % buf.hex(" "))
                    return True
            else:
                time.sleep(0.02)
        if not quiet:
            print("      <- 等 ok 超时 %.0f 秒，收到 %r" % (timeout or self.ok_timeout, bytes(buf)))
        return False

    def drain(self):
        if self.ser is not None:
            try:
                self.ser.reset_input_buffer()
            except Exception:
                pass

    def close(self):
        if self.ser is not None:
            try:
                self.ser.close()
            except Exception:
                pass


# ------------------------------------------------------------------ 屏幕
class Screen:
    def __init__(self, enable=False):
        self.hmi = None
        if not enable:
            return
        try:
            import hmi
            # strict=False：TJC 屏默认不回包，协商必然失败但照样能显示
            self.hmi = hmi.HMI(strict=False)   # 默认 /dev/ttyS7 @ 9600
            print("  屏幕已连接")
        except Exception as e:
            print("  屏幕打不开: %s" % e)

    def show(self, item, idx, total):
        if self.hmi is None:
            print("      [屏] %d/%d  %s %s  ->  %s"
                  % (idx, total, spec.color_cn(item.get("color")),
                     spec.shape_cn(item.get("shape")),
                     proto.name(item.get("bin", 0))))
            return
        try:
            self.hmi.show_results(
                [dict(color=item.get("color"), shape=item.get("shape"),
                      x=item.get("x", 0), y=item.get("y", 0),
                      conf=item.get("conf", 0), bin=item.get("bin"))],
                header="第%d/%d件" % (idx, total))
        except Exception as e:
            print("      刷屏失败: %s" % e)

    def close(self):
        if self.hmi is not None:
            try:
                self.hmi.close()
            except Exception:
                pass


# ------------------------------------------------------------------ 流程
def _now():
    import time
    return time.time()


class Runner:
    def __init__(self, link, screen, cfg, pos=(0.0, 0.0), verbose=True,
                 preview_bin=False):
        self.link = link
        self.screen = screen
        self.cfg = cfg
        self.pos = pos
        self.verbose = verbose
        self.preview_bin = preview_bin
        # 计数校验：上一件如果是同类且数量没减少，说明没夹走
        self.prev_key = None
        self.prev_pos = None          # 上一件发出去的坐标
        self.bad_spots = []           # 夹失败的位子，下一轮跳过
        self.prev_counts = {}
        self.prev_class_n = 0
        self.alloc = binplan.BinAllocator(proto.BIN_MAX, key_fn=_bin_key,
                                        from_high=True)
        self.done = 0
        self.counts = {}          # 每类的件数，供电脑端汇总显示
        self.t0 = time.time()
        self.fail = 0

    def log(self, m):
        if self.verbose:
            print(m)

    # ---------- 抓图 ----------
    def grab_side(self):
        import camset
        # 闭环自动曝光：现场光照从灰度 32 到 150 都出现过，
        # 固定曝光会把颜色阈值全部打乱（过曝时饱和度掉到个位数）。
        return camset.grab_auto(self.cfg["side"], target=95,
                                exp=self.cfg["side_exp"],
                                wb=self.cfg["wb"], warmup=8, tries=4)

    def _record_top(self, t, base):
        """把俯视检出的像素和当时的相机位置记下来，用于重解标定"""
        try:
            import json as _j
            import os as _o
            path = _o.path.join(_o.path.dirname(_o.path.abspath(__file__)),
                                "top_samples.json")
            data = []
            if _o.path.exists(path):
                with open(path, encoding="utf-8") as f:
                    data = _j.load(f)
            data.append(dict(cam=[round(float(base[0]), 2),
                                  round(float(base[1]), 2)],
                             px=[round(float(t["cx"]), 1),
                                 round(float(t["cy"]), 1)]))
            with open(path, "w", encoding="utf-8") as f:
                _j.dump(data, f, ensure_ascii=False, indent=2)
            self.log("      已记录俯视样本 #%d 像素(%3.0f,%3.0f)"
                     % (len(data), t["cx"], t["cy"]))
        except Exception as e:
            self.log("      样本记录失败: %s" % e)

    def _top_vote(self, frames=3, tol=45.0):
        """俯视连拍多帧，按最近中心归并后对形状取多数票

        单帧的形状谐波峰会抖：同一个绿色方块判过正方体、也判过三棱柱，
        用「颜色+形状」分盒时同一类就被拆进两个盒。多帧投票能压住。
        """
        import collections
        import views as _v
        tracks = []
        for _ in range(max(1, frames)):
            fr = self.grab_top()
            if fr is None:
                continue
            self.cfg_h, self.cfg_w = fr.shape[:2]
            self._save_shot(fr, "top")
            for it in _v.scan_top(fr):
                placed = False
                for tr in tracks:
                    if (abs(tr["cx"] - it["cx"]) <= tol
                            and abs(tr["cy"] - it["cy"]) <= tol):
                        tr["votes"][it["shape"]] += 1
                        tr["n"] += 1
                        tr["cx"] = (tr["cx"] * (tr["n"] - 1) + it["cx"]) / tr["n"]
                        tr["cy"] = (tr["cy"] * (tr["n"] - 1) + it["cy"]) / tr["n"]
                        tr["area"] = max(tr["area"], it["area"])
                        placed = True
                        break
                if not placed:
                    tracks.append(dict(cx=it["cx"], cy=it["cy"],
                                       area=it["area"], color=it["color"],
                                       box=it["box"], n=1,
                                       votes=collections.Counter([it["shape"]])))
        out = []
        for tr in tracks:
            best, cnt = tr["votes"].most_common(1)[0]
            u, v = _v.norm_pos(tr["cx"], tr["cy"], self.cfg_w, self.cfg_h, "br")
            out.append(dict(color=tr["color"], shape=best,
                            conf=cnt / float(max(1, tr["n"])),
                            area=tr["area"], cx=tr["cx"], cy=tr["cy"],
                            box=tr["box"], u=u, v=v, view="top"))
        return out

    def _save_shot(self, frame, tag):
        """把识别用的图片存下来，便于事后核对"""
        try:
            import cv2
            import os as _o
            import time as _t
            d = _o.path.join(_o.path.dirname(_o.path.abspath(__file__)), "shots")
            _o.makedirs(d, exist_ok=True)
            name = "%s_%s_%s.jpg" % (_t.strftime("%H%M%S"),
                                      str(getattr(self, "_seq", 0)),
                                      tag)
            cv2.imwrite(_o.path.join(d, name), frame)
            if not hasattr(self, "_last_shots"):
                self._last_shots = {}
            self._last_shots[tag] = name
            self.log("      存图 shots/%s" % name)
        except Exception as e:
            self.log("      存图失败: %s" % e)

    def grab_top(self):
        import camset
        return camset.grab(self.cfg["top"], self.cfg["top_exp"],
                           self.cfg["wb"], warmup=8)

    # ---------- 单件 ----------
    def _dump_state(self, item=None, bin_=None, tag=""):
        """把当前状态写到 state.json，电脑端轮询这个文件做汇总显示"""
        import json as _json
        import time as _time
        try:
            bins = []
            for key, b in sorted(self.alloc.map.items(), key=lambda kv: kv[1]):
                c, _, sh = key.partition("/")
                bins.append(dict(key=key, bin=b,
                                 color_cn=spec.color_cn(c),
                                 shape_cn=spec.shape_cn(sh or "UNKNOWN"),
                                 count=self.counts.get(key, 0)))
            cur = None
            if item is not None:
                key = self.alloc.key_fn(item) if hasattr(self.alloc, "key_fn") else ""
                cur = dict(color_cn=spec.color_cn(item.get("color")),
                           shape_cn=spec.shape_cn(item.get("shape")),
                           color=str(item.get("color", "")),
                           shape=str(item.get("shape", "")),
                           bin=bin_, x=item.get("x"), y=item.get("y"))
            imgs = {}
            for k, v in (getattr(self, "_last_shots", None) or {}).items():
                imgs[k] = "shots/" + v
            data = dict(ts=_time.time(), tag=tag, running=True,
                        current=cur, bins=bins, images=imgs,
                        done=self.done, fail=self.fail,
                        used=self.alloc.used(),
                        elapsed=round(_time.time() - self.t0, 1)
                        if getattr(self, "t0", None) else 0)
            with open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                               "state.json"), "w",
                      encoding="utf-8") as f:
                _json.dump(data, f, ensure_ascii=False)
        except Exception as e:
            self.log("      写状态失败: %s" % e)

    def step(self, idx):
        print()
        print("  ==== 第 %d 件 ====" % idx)
        self._last_shots = {}   # 这一件的图（side / top），写进 state.json 给 HDMI 计分板

        # 1. 侧视识别，取最靠左下角的一件
        # 每件开始前先回到观察位。夹完一件后机器会开到储物盒那边，
        # 那时侧视相机看到的是储物盒，不是托盘 —— 不回来就会把盒子当物料。
        if (abs(self.pos[0]) > 0.5 or abs(self.pos[1]) > 0.5):
            self.log("  [0] 回观察位 (0, 0)")
            if not self.link.send(proto.MOVE_ONLY, 0.0, 0.0):
                self.fail += 1
                return False
            if not self.link.wait_ok():
                self.fail += 1
                return False
            self.pos = (0.0, 0.0)

        _t0 = _now()
        self.log("  [1] 侧视识别 ...")
        sfr = self.grab_side()
        _t_cap = _now()
        if sfr is not None:
            self._save_shot(sfr, "side")
        if sfr is None:
            self.log("      抓帧失败")
            return False
        side = mapper.order_side(views.scan_side(sfr))
        if not side:
            self.log("      侧视没识别到物料")
            return None
        # 数一遍各类还有几件，和上一轮比。
        # 上一件同类且数量没减少 → 那件其实没夹走，不算成功。
        counts = {}
        for it in side:
            k = _bin_key(it)
            counts[k] = counts.get(k, 0) + 1
        if self.prev_key is not None and self.prev_class_n > 0:
            before = self.prev_class_n
            after = counts.get(self.prev_key, 0)
            if after >= before:
                self.log("      注意：%s 数量没减少（%d -> %d），上一件没夹走"
                         % (self.prev_key, before, after))
                if self.done > 0:
                    self.done -= 1
                self.retry_n = getattr(self, "retry_n", 0) + 1
                if self.prev_pos is not None:
                    self.bad_spots.append(self.prev_pos)
                    self.log("      记下夹失败的位子 (%.1f, %.1f)，下一轮跳过"
                             % self.prev_pos)

        # 最左边一列先不抓（用户要求）：先抓别的
        def _xy(c):
            o = mapper.obj_from_pixel((c["cx"], c["cy"]),
                                      (self.pos[0], self.pos[1]), "side")
            return o if o is not None else (1e9, 1e9)

        cands = side
        if len(cands) > 1:
            xs = [_xy(c)[0] for c in cands]
            xmin = min(xs)
            keep = [c for c, x in zip(cands, xs) if x > xmin + 15.0]
            if keep:
                if len(keep) < len(cands):
                    self.log("      跳过最左边一列 %d 件"
                             % (len(cands) - len(keep)))
                cands = keep

        # 再把上一轮夹失败的那个位子跳过去
        side = cands
        if self.bad_spots:
            def _far(c):
                o = mapper.obj_from_pixel((c["cx"], c["cy"]),
                                          (self.pos[0], self.pos[1]), "side")
                if o is None:
                    return True
                for bx, by in self.bad_spots:
                    if (o[0] - bx) ** 2 + (o[1] - by) ** 2 <= 25.0 ** 2:
                        return False
                return True

            keep = [c for c in side if _far(c)]
            if keep:
                if len(keep) < len(side):
                    self.log("      跳过 %d 个夹失败的位子，先抓别的"
                             % (len(side) - len(keep)))
                cands = keep

        obj = cands[0]          # 先左后右、先下后上
        self.log("      选中：%s  侧视坐标 (u=%.3f v=%.3f)  面积%.0f"
                 % (spec.color_cn(obj["color"]), obj["u"], obj["v"],
                    obj["area"]))

        # 把选中物块的识别框裁出来（带点边），给 HDMI 计分板显示这一小块
        try:
            import cv2
            bx, by, bw, bh = [int(round(v)) for v in obj["box"]]
            pad = 16
            hh, ww = sfr.shape[:2]
            x0 = max(0, bx - pad); y0 = max(0, by - pad)
            x1 = min(ww, bx + bw + pad); y1 = min(hh, by + bh + pad)
            crop = sfr[y0:y1, x0:x1]
            if crop.size:
                d = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                 "shots")
                os.makedirs(d, exist_ok=True)
                fn = "crop_%s.jpg" % time.strftime("%H%M%S")
                cv2.imwrite(os.path.join(d, fn), crop)
                if not hasattr(self, "_last_shots"):
                    self._last_shots = {}
                self._last_shots["crop"] = fn
                self.log("      存图 shots/%s  (识别框 %dx%d)"
                         % (fn, x1 - x0, y1 - y0))
        except Exception as e:
            self.log("      裁剪识别框失败: %s" % e)

        self.log("      计时 抓侧视 %.2fs" % (_t_cap - _t0))
        # ① 侧视算出物块真实坐标
        got = mapper.obj_from_pixel((obj["cx"], obj["cy"]),
                                    (self.pos[0], self.pos[1]), "side")
        if got is None:
            self.log("      侧视没标定，用相机当前位置")
            obj_pos = (self.pos[0], self.pos[1])
        else:
            obj_pos = (got[0] + SIDE_FIX[0], got[1] + SIDE_FIX[1])
            self.log("      侧视算出物块真实坐标 (%.2f, %.2f)  [标定值%+.2f%+.2f]"
                     % (obj_pos[0], obj_pos[1], SIDE_FIX[0], SIDE_FIX[1]))

        # ② 相机坐标 = 物块坐标 - 参考偏移 + 修正
        cx0, cy0 = camera_from_object(obj_pos)
        sx = cx0 + CAM_FIX[0]
        sy = cy0 + CAM_FIX[1]                 # 相机位移不加平移
        if sy < 0.0:
            self.log("      相机 y=%.2f 为负，钳到 0" % sy)
            sy = 0.0
        # 机器 y 不能走负数，否则会撞限位
        if sy < 0.0:
            self.log("      相机 y=%.2f 为负，钳到 0" % sy)
            sy = 0.0
        if sx < 0.0:
            self.log("      相机 x=%.2f 为负，钳到 0" % sx)
            sx = 0.0
        self.log("      相机坐标修正 (%+.1f, %+.1f)" % CAM_FIX)
        self.log("      参考偏移 (%.1f, %.1f) -> 相机坐标 (%.2f, %.2f)"
                 % (CAM_OFFSET[0], CAM_OFFSET[1], sx, sy))
        self.cam_pos = (sx, sy)

        self.log("      计时 侧视识别 %.2fs" % (_now() - _t_cap))
        self.log("  [2] 发 11 仅移动 (%.2f, %.2f)" % (sx, sy))
        _t_move = _now()
        if not self.link.send(proto.MOVE_ONLY, sx, sy):
            self.fail += 1
            return False
        # 相机跟着夹爪走，机器走到哪，侧视的基准就在哪。
        # 不更新的话第二件起侧视坐标全是错的（机器已经不在原点了）。
        self.pos = (sx, sy)

        # 3. 等 ok
        self.log("  [3] 等 ok ...")
        if not self.link.wait_ok():
            self.fail += 1
            return False

        # 4. 俯视拍照
        self.log("      计时 移动+等ok %.2fs" % (_now() - _t_move))
        self.log("  [4] 俯视拍照 ...")
        _t_top = _now()
        tfr = self.grab_top()
        if tfr is None:
            self.log("      抓帧失败")
            self.fail += 1
            return False
        top = mapper.order_top(self._top_vote(frames=TOP_VOTE_FRAMES))
        if not top:
            self.log("      俯视没识别到物料，发 -1")
            self.link.send(proto.ERROR, sx, sy)
            self.fail += 1
            return False

        # 相机已经特意移到这件物料上方了，所以物料应在画面中心附近。
        # 取离中心最近的那件，比按象限排序稳 —— 画面里常有阴影、托盘边缘等误检。
        t = min(top, key=lambda o: (o["cx"] - 320.0) ** 2 + (o["cy"] - 240.0) ** 2)
        self.log("      俯视取离中心最近：像素(%3.0f,%3.0f) 距中心%.0f"
                 % (t["cx"], t["cy"],
                    ((t["cx"] - 320.0) ** 2 + (t["cy"] - 240.0) ** 2) ** 0.5))
        # 俯视出相对位置：偏移 + 相机位置 = 发给电控的坐标
        off = mapper.top().offset((t["cx"], t["cy"]))
        tx = ty = None
        base = getattr(self, "cam_pos", (self.pos[0], self.pos[1]))
        self._record_top(t, base)
        if off is not None:
            off = (off[0] + TOP_FIX[0], off[1] + TOP_FIX[1])
            self.log("      俯视微调 (%+.2f, %+.2f) -> (%+.2f, %+.2f)"
                     % (TOP_FIX[0], TOP_FIX[1], off[0], off[1]))
            cand = (base[0] + off[0], base[1] + off[1])
            # 合理性检查：俯视标定若不可靠（三点近共线时系数会飞到 5mm/px），
            # 算出的坐标会远超机器行程。超范围就不用它。
            if (SANE_LO <= cand[0] <= SANE_HI and SANE_LO <= cand[1] <= SANE_HI):
                tx, ty = cand
                self.log("      俯视相对位置 (%+.2f, %+.2f) + 相机 (%.2f, %.2f)"
                         % (off[0], off[1], self.pos[0], self.pos[1]))
                self.log("      => 坐标 (%.2f, %.2f)" % (tx, ty))
            else:
                self.log("      俯视算出 (%.1f, %.1f)，超出合理范围，判为标定不可用"
                         % cand)
        # 抓取坐标直接用侧视算出的物块真实坐标。
        # 实测侧视精度 4.7mm，俯视那套在这片区域 x 会拉小 12mm，
        # 两害相权，取侧视。俯视只负责判形状。
        if GRAB_FROM_SIDE:
            tx, ty = obj_pos
            self.log("      抓取坐标取侧视 (%.2f, %.2f)" % (tx, ty))
        elif tx is None:
            tx, ty = obj_pos
            self.log("      俯视不可用，用侧视 (%.2f, %.2f)" % (tx, ty))
        else:
            # 俯视和侧视各自独立算了位置，差太多说明俯视偏了。
            # 小三角片那次俯视偏 14mm、侧视偏 8mm，取侧视。
            dd = ((tx - obj_pos[0]) ** 2 + (ty - obj_pos[1]) ** 2) ** 0.5
            if dd > FUSE_MAX_MM:
                self.log("      俯视与侧视差 %.1fmm 超过 %.0f，改用侧视 (%.2f, %.2f)"
                         % (dd, FUSE_MAX_MM, obj_pos[0], obj_pos[1]))
                tx, ty = obj_pos
            else:
                self.log("      俯视与侧视差 %.1fmm，采信俯视" % dd)
        self.log("      俯视选中：%s %s  坐标 (%.2f, %.2f)"
                 % (spec.color_cn(t["color"]), spec.shape_cn(t["shape"]),
                    tx, ty))

        # 6. 侧视颜色 + 俯视形状 合成这一件
        # 限位器平移只加在最终抓取坐标上
        ty = ty + Y_OFFSET
        self.log("      抓取 y 加平移 %+.1f -> %.2f" % (Y_OFFSET, ty))

        # 抓取时 y 下限，低于它一律按下限发
        if ty < GRAB_Y_MIN:
            self.log("      抓取 y=%.2f 低于下限，钳到 %.0f" % (ty, GRAB_Y_MIN))
            ty = GRAB_Y_MIN

        # 记下这一件的类，下一轮侧视时比对数量
        self.prev_key = _bin_key({"color": obj["color"],
                                  "shape": t["shape"]})
        self.prev_counts = counts
        self.prev_class_n = counts.get(self.prev_key, 0)

        # 侧视形状：只判选中的这一件（比整幅全判快得多）
        side_shape = None
        try:
            import cv2 as _cv2
            import shape_geom as _sg
            _m = obj.get("mask")
            if _m is not None:
                _g = _cv2.cvtColor(sfr, _cv2.COLOR_BGR2GRAY)
                _r = _sg.classify(side_mask=_m, side_gray=_g)
                side_shape = _r.get("shape")
                self.log("      侧视形状 %s (%.2f) %s"
                         % (spec.shape_cn(side_shape), _r.get("conf", 0),
                            _r.get("why", "")))
        except Exception as e:
            self.log("      侧视形状判失败: %s" % e)

        # 两视融合：边数取俯视，锥/柱取侧视
        fused_shape = t["shape"]
        if side_shape:
            try:
                import shape_geom as _sg
                fr = _sg.fuse(dict(shape=side_shape, conf=0.7),
                              dict(shape=t["shape"], conf=t.get("conf", 0.7)))
                fused_shape = fr["shape"]
                self.log("      融合 -> %s  (%s)"
                         % (spec.shape_cn(fused_shape), fr.get("why", "")))
            except Exception as e:
                self.log("      融合失败: %s" % e)

        item = dict(t)
        item["color"] = obj["color"]          # 颜色取侧视
        item["x"], item["y"] = tx, ty
        item["shape"] = fused_shape           # 形状：两视融合

        # 5. 分盒 + 发
        b = self.alloc.assign(item)
        if b is None:
            self.log("  [5] 盒子用尽，发 -1")
            self.link.send(proto.ERROR, tx, ty)
            self.fail += 1
            return False
        item["bin"] = b
        # 发 1~6 盒号时 x 下限 74（x < 74 一律按 74 发；不影响 11 移动）
        if tx < GRAB_X_MIN:
            self.log("      抓取 x=%.2f 低于下限，钳到 %.0f" % (tx, GRAB_X_MIN))
            tx = GRAB_X_MIN
            item["x"] = tx
        self.prev_pos = (float(tx), float(ty))   # 记下这次发的坐标
        self.log("      计时 俯视抓图+识别 %.2fs" % (_now() - _t_top))
        self.log("  [5] 归到 %s（%s / %s）"
                 % (proto.name(b), spec.color_cn(item["color"]),
                    spec.shape_cn(item["shape"])))
        if self.preview_bin:
            import cdc_pos
            frame = cdc_pos.build_frame(int(b), float(tx), float(ty))
            print()
            print("  " + "=" * 56)
            print("  预览：这一步本应发给电控，现在停住不发")
            print("  " + "=" * 56)
            print("    指令  %d（%s）" % (b, proto.name(b)))
            print("    坐标  (%.2f, %.2f)" % (tx, ty))
            print("    帧    %s" % frame.hex(" "))
            print()
            print("    颜色  %s" % spec.color_cn(item["color"]))
            print("    形状  %s" % spec.shape_cn(item["shape"]))
            print("    相机位 (%.2f, %.2f)" % base)
            print("    俯视相对位置 (%+.2f, %+.2f)" % off)
            print("  " + "=" * 56)
            return "stop"
        if not self.link.send(b, tx, ty):
            self.fail += 1
            return False
        self.pos = (tx, ty)

        # 6. 刷屏
        self.log("  [6] 显示")
        self.screen.show(item, idx, len(self.link.sent))

        # 7. 等 ok
        self.log("  [7] 等 ok ...")
        if not self.link.wait_ok():
            self.fail += 1
            return False

        self.done += 1
        _k = self.alloc.key_fn(item)
        self.counts[_k] = self.counts.get(_k, 0) + 1
        self._dump_state(item, b, tag="item")
        return True

    def run(self, once=True):
        print("=" * 62)
        print("  %s" % ("单次" if once else "全流程"))
        print("=" * 62)
        t0 = time.time()
        idx = 0
        rounds = 1 if once else MAX_ROUNDS
        try:
            for i in range(rounds):
                idx += 1
                r = self.step(idx)
                if r is False:
                    self.log("  这一件没走通，停止")
                    break
                if r is None:
                    self.log("  没有物料了，结束")
                    break
                if r == "stop":
                    self.log("  已在发盒号前停下（预览模式）")
                    break
            if not once:
                print()
                self.log("  全部做完，发 0 分类完成")
                self.link.send(proto.DONE, 0.0, 0.0)
                self.link.wait_ok(quiet=True)

            # 结束后一律回原点：发 11 0 0
            print()
            self.log("  结束，回原点 11 0 0")
            self.link.send(proto.MOVE_ONLY, 0.0, 0.0)
            self.link.wait_ok(quiet=True)
        finally:
            print()
            print("=" * 62)
            print("  成功 %d 件，失败 %d 件，用盒 %d 个，用时 %.1f 秒"
                  % (self.done, self.fail, self.alloc.used(),
                     time.time() - t0))
            if self.alloc.used():
                print("  分盒: " + ", ".join("%s->%d" % kv
                                             for kv in self.alloc.summary()))
            print("=" * 62)
        return 0 if self.fail == 0 else 4


def main():
    ap = argparse.ArgumentParser()
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--once", action="store_true", help="单次：只处理一件")
    g.add_argument("--loop", action="store_true", help="全流程：一直处理")
    ap.add_argument("--send", action="store_true", help="真发电控")
    ap.add_argument("--hmi", action="store_true", help="刷屏")
    ap.add_argument("--pos-x", type=float, default=0.0)
    ap.add_argument("--pos-y", type=float, default=0.0)
    ap.add_argument("--port", default="/dev/ttyACM0")
    ap.add_argument("--ok-timeout", type=float, default=OK_TIMEOUT)
    ap.add_argument("--preview-bin", action="store_true",
                    help="跑到发盒号之前停下，只打印帧")
    a = ap.parse_args()

    cfg = load_cfg()
    print("侧视 %s  俯视 %s" % (cfg["side"], cfg["top"]))
    print("机位 (%.2f, %.2f)" % (a.pos_x, a.pos_y))

    link = Link(a.port, dry=not a.send, ok_timeout=a.ok_timeout)
    screen = Screen(a.hmi)
    runner = Runner(link, screen, cfg, pos=(a.pos_x, a.pos_y),
                    preview_bin=a.preview_bin)
    try:
        return runner.run(once=a.once)
    finally:
        link.close()
        screen.close()


if __name__ == "__main__":
    raise SystemExit(main())
