# -*- coding: utf-8 -*-
"""
串口屏显示（淘晶驰 TJC / Nextion，480x272，/dev/ttyS7 @ 9600）

屏幕工程里没有中文字库，所以汉字用"矩形扫描"画出来：
    glyphs.json 里每个字是一堆 (x, y, w, h) 矩形，
    逐条 fill 即可拼出该字。字模由 pc 端 tools/make_glyphs.py 生成。

显示内容按需求
    当前物品：颜色 + 形状
    此类已分拣：该类别（颜色+形状）累计数量
    结束汇总：所有类别及数量 + 合计

每件刷新只重画数值区，标签常驻，实测单件约 0.6 秒。
"""

import json
import os
import time

try:
    import serial
except ImportError:
    serial = None

END = b"\xff\xff\xff"

# RGB565
C_BG = 0x0000
C_BAR = 0x0400
C_HEAD = 0xFFFF
C_LABEL = 0x8C71
C_VALUE = 0xFFFF
C_FRAME = 0x4A49
C_PANEL = 0x2104
C_ACCENT = 0xFFE0
C_SEP = 0x4208

# 颜色对应的显示色（让屏幕上的色块和实物一致）
COLOR_RGB = {
    "RED": 0xF800, "ORANGE": 0xFC00, "YELLOW": 0xFFE0, "GREEN": 0x0668,
    "CYAN": 0x07FF, "LIGHTBLUE": 0x5D1F, "BLUE": 0x033F, "PURPLE": 0xA01F,
    "PINK": 0xFC9F, "BLACK": 0x1082, "WHITE": 0xFFFF, "GRAY": 0x8410,
    "BROWN": 0x8240, "UNKNOWN": 0x4208,
}

TITLE = "智能分拣"

# 物料颜色对应的 RGB888，用于给图标染色（图标是亮度图，乘上这个颜色）
COLOR_RGB888 = {
    "RED": (220, 40, 40), "ORANGE": (240, 130, 30), "YELLOW": (240, 210, 60),
    "GREEN": (50, 180, 70), "CYAN": (60, 210, 220), "LIGHTBLUE": (110, 180, 240),
    "BLUE": (45, 70, 200), "PURPLE": (150, 60, 190), "PINK": (240, 130, 180),
    "BLACK": (60, 60, 60), "WHITE": (235, 235, 235), "GRAY": (170, 170, 170),
    "BROWN": (140, 95, 55), "UNKNOWN": (120, 120, 120),
}

# 工程里现有的可触摸控件（枚举出来的）。
# 关触摸时要逐个 tsw <名字>,0；有新控件要加到这个表里。
TOUCH_CONTROLS = ["b0", "b1", "b2", "b3", "b4", "b8", "b9",
                  "p1", "p2", "p3", "bt1"]

DEFAULT_GLYPHS = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                              "glyphs.json")


def _merge_rects(rects):
    """把同一行(y,h 相同)且相连的矩形合成一条"""
    rows = {}
    for r in rects:
        x, y, w, h = r[0], r[1], r[2], r[3]
        if w <= 0 or h <= 0:
            continue
        rows.setdefault((y, h), []).append([x, w])
    out = []
    for (y, h), spans in rows.items():
        spans.sort()
        cur = spans[0]
        for s in spans[1:]:
            if s[0] <= cur[0] + cur[1]:
                cur[1] = max(cur[1], s[0] + s[1] - cur[0])
            else:
                out.append((cur[0], y, cur[1], h))
                cur = s
        out.append((cur[0], y, cur[1], h))
    out.sort(key=lambda r: (r[1], r[0]))
    return out


def _query_baud(ser):
    """问屏幕当前波特率，读不到返回 None"""
    try:
        ser.reset_input_buffer()
        ser.write(b"get baud" + END)
        ser.flush()
    except Exception:
        return None
    time.sleep(0.25)
    d = ser.read(64)
    if d and d[0] == 0x71 and len(d) >= 5:
        return int.from_bytes(d[1:5], "little", signed=True)
    return None


BAUD_LADDER = [9600, 115200, 230400]


def _try_open(port, baud, timeout=0.3):
    try:
        return serial.Serial(port, baud, timeout=timeout, write_timeout=40.0)
    except Exception:
        return None


def _open_negotiated(port, target):
    """
    打开串口并保证屏幕跑在 target 波特率上

    不能一步跳到 921600：实测从 9600 直接设 921600 屏幕会不理人，
    必须逐级 9600 -> 115200 -> 460800 -> 921600。
    另外 baud= 的值不会长期保留（插着 TF 卡时上电会复位），
    所以每次连接都得重新协商一遍。
    """
    # 1) 已经是目标速率？
    for _ in range(2):
        s = _try_open(port, target)
        if s is not None:
            if _query_baud(s) == target:
                s.timeout = 0.15
                return s
            s.close()
        time.sleep(0.25)

    # 2) 找屏幕当前在哪个速率上（高到低试）
    cur, sd = None, None
    for b in [target] + BAUD_LADDER[::-1]:
        s = _try_open(port, b)
        if s is None:
            continue
        v = _query_baud(s)
        if v is not None:
            cur, sd = v, s
            break
        s.close()
    if cur is None:
        return None
    if cur == target:
        sd.timeout = 0.15
        return sd
    sd.close()

    # 3) 逐级升速
    while cur < target:
        nxt = target
        for x in BAUD_LADDER:
            if cur < x <= target:
                nxt = x
                break
        s = _try_open(port, cur)
        if s is None:
            break
        try:
            s.write(b"baud=%d" % nxt + END)
            s.flush()
        except Exception:
            pass
        s.close()
        time.sleep(0.7)
        s2 = _try_open(port, nxt)
        ok = s2 is not None and _query_baud(s2) == nxt
        if ok:
            s2.timeout = 0.15
            if nxt == target:
                return s2
            s2.close()
            cur = nxt
        else:
            if s2 is not None:
                s2.close()
            break

    # 4) 没到目标就先用当前能用的速率
    s = _try_open(port, cur)
    if s is not None and _query_baud(s) is not None:
        s.timeout = 0.15
        return s
    return None


class HMI:
    def __init__(self, port="/dev/ttyS7", baud=9600,
                 glyph_path=DEFAULT_GLYPHS, dry=False, strict=True):
        # 实测：屏幕接在 PIN_8/PIN_10（UART0），出厂 9600。
        # 但 baud= 设的值不会一直保留——插着 TF 卡时屏幕每次上电都会
        # 尝试从卡里刷固件然后复位，波特率被打回 9600。
        # 所以这里做自动协商：能连着目标速度就用，连不上就回 9600 设一遍。
        self.dry = dry
        self.buf = bytearray()
        self.total_cmds = 0
        self.atlas = {}
        self.ser = None
        self.glyph_path = glyph_path
        self._load_glyphs()
        if not dry:
            if serial is None:
                raise RuntimeError("缺 pyserial：sudo apt install python3-serial")
            if strict:
                # 严格模式：协商到目标速率
                self.ser = _open_negotiated(port, baud)
                if self.ser is None:
                    raise RuntimeError("串口屏无响应: %s" % port)
            else:
                # 强制模式：不协商，直接按配置的速率打开。
                # 以前的写法会先跑一遍协商，协商失败时句柄没释放，
                # 导致随后第一档 9600 打不开、循环一路落到 230400，
                # 屏幕按错的波特率收到一堆乱码。
                self.ser = _try_open(port, baud)
                if self.ser is None:
                    raise RuntimeError("串口打不开: %s" % port)
                self.baud = baud
                print("  屏按 %d 波特率强制打开（不协商）" % baud)
            time.sleep(0.15)
            self.cmd("bkcmd=0")
            # 关掉触摸：屏是纯显示，误触会往串口推事件，干扰指令流
            self.touch_off()

    def _load_glyphs(self):
        if not os.path.exists(self.glyph_path):
            return
        with open(self.glyph_path, encoding="utf-8") as f:
            self.atlas = json.load(f)
        # 合并同一行里相邻的矩形
        #
        # 字形是逐行扫描出来的小矩形，一个汉字五十来块。
        # 同一行相连的块合成一条能把指令量砍掉四成左右，
        # 115200 下刷一屏能快两秒。
        for ch, g in self.atlas.items():
            g["rects"] = _merge_rects(g.get("rects", []))

    # ---------------- 底层 ----------------
    def cmd(self, s):
        # 前置一个字节的原因
        #   这块屏收到 FF FF FF 终止符后，会吞掉下一条指令的第一个字节。
        #   实测：不加上前导时 6 条连发全部「指令失败」；
        #   每条前置 x 后 6/6 成功。所以每条都补一个 x，让被吞的正好是它。
        self.buf += b"x" + s.encode("ascii") + END

    def flush(self, chunk=8192):
        if not self.buf:
            return
        data = bytes(self.buf)
        self.buf = bytearray()
        self.total_cmds += data.count(END)
        if self.dry or self.ser is None:
            return
        # 整块写、最后 flush 一次。
        # 之前每 1024 字节就 flush 一次，系统调用把吞吐从 20KB/s 拖到 6KB/s。
        for i in range(0, len(data), chunk):
            self.ser.write(data[i:i + chunk])
        self.ser.flush()

    def rect(self, x, y, w, h, c):
        if w > 0 and h > 0:
            self.cmd("fill %d,%d,%d,%d,%d" % (int(x), int(y), int(w), int(h), c))

    def cir(self, x, y, r, c):
        if r > 0:
            self.cmd("cir %d,%d,%d,%d" % (int(x), int(y), int(r), c))

    def line(self, x1, y1, x2, y2, c):
        self.cmd("line %d,%d,%d,%d,%d" % (x1, y1, x2, y2, c))

    def cls(self, c=C_BG):
        self.cmd("cls %d" % c)

    # ---------------- 图片 ----------------
    # 串口屏不能"传"图片过来显示。图片必须先编进工程的图片库
    # （生成 .tft 时一起烧进屏的 flash），运行时只能按图片 ID 调出来。
    # 所以下面两个方法都是"按 ID 显示"，不涉及传输。
    def picq(self, x, y, w, h, pid):
        """
        直接在指定位置画一张图片库里的图

        picq x,y,w,h,picid
        需要固件支持该指令；不支持时改用 set_pic + 图片控件。
        """
        self.cmd("picq %d,%d,%d,%d,%d" % (x, y, w, h, pid))

    def set_pic(self, obj, pid):
        """
        切换图片控件的图片：obj 是控件名（如 p0）

        HMI 工程里要先放一个"图片"控件并命名，运行时改它的 pic 属性。
        """
        self.cmd("%s.pic=%d" % (obj, pid))

    def page(self, name):
        """切页"""
        self.cmd("page %s" % name)

    # ---------------- 触摸 ----------------
    # 实测 TJC 固件支持 thsp / thup / tsw 三种关触摸的写法，
    # 其中 <控件>.tsw=0 这种属性写法不被支持（无回应）。
    # 注意：这些都是运行期设置，掉电或重新加载页面会恢复默认，
    # 所以每次连上屏都要重新下发一遍。想永久关掉要在工程里改。
    def touch_off(self, controls=None):
        self.cmd("thsp=0")          # 触摸灵敏度置 0
        self.cmd("thup=0")          # 上抬事件总开关
        for c in (controls if controls is not None else TOUCH_CONTROLS):
            self.cmd("tsw %s,0" % c)

    def touch_on(self, controls=None):
        self.cmd("thsp=255")
        self.cmd("thup=1")
        for c in (controls if controls is not None else TOUCH_CONTROLS):
            self.cmd("tsw %s,1" % c)

    # ---------------- 矢量图标 ----------------
    # 屏幕的图片库是原厂 demo 的，内容不可控；重做 .tft 需要 TJC 编辑器。
    # 所以形状图标直接用 line / cir 画出来：不依赖图片库，也不用重烧固件。
    # 每个图标 10~20 条指令，32px 下已经能认出来。
    def _poly(self, pts, x, y, size, color, close=True):
        n = len(pts)
        for i in range(n if close else n - 1):
            j = (i + 1) % n
            self.line(int(x + pts[i][0] * size), int(y + pts[i][1] * size),
                      int(x + pts[j][0] * size), int(y + pts[j][1] * size),
                      color)

    def _ring(self, cx, cy, rx, ry, x, y, size, color, segs=12,
              a0=0.0, a1=360.0):
        import math
        pts = []
        for k in range(segs + 1):
            a = math.radians(a0 + (a1 - a0) * k / segs)
            pts.append((cx + rx * math.cos(a), cy + ry * math.sin(a)))
        for i in range(len(pts) - 1):
            self.line(int(x + pts[i][0] * size), int(y + pts[i][1] * size),
                      int(x + pts[i + 1][0] * size), int(y + pts[i + 1][1] * size),
                      color)

    def _ngon(self, n, cx, cy, r, squash, phase=-90.0):
        import math
        return [(cx + r * math.cos(math.radians(phase + 360.0 * k / n)),
                 cy + r * math.sin(math.radians(phase + 360.0 * k / n)) * squash)
                for k in range(n)]

    def image(self, shape, x, y, size, color_key="WHITE", levels=7):
        """
        画带光影的彩色图标

        图标是预生成的亮度图，按物料颜色染色后光栅化成 fill 矩形。
        比矢量线框好看得多，而且不依赖屏里的图片库（那个要重烧固件才能改）。
        """
        try:
            import screen_art
        except Exception:
            return self.icon(shape, x, y, size, self.c_color(color_key))
        rgb = COLOR_RGB888.get(str(color_key).upper(), (200, 200, 200))
        hexcol = (rgb[0] << 16) | (rgb[1] << 8) | rgb[2]
        rects = screen_art.icon_rects(shape, size, hexcol, levels)
        if not rects:
            return self.icon(shape, x, y, size, self.c_color(color_key))
        for (rx, ry, rw, rh, c) in rects:
            self.rect(x + rx, y + ry, rw, rh, c)
        return size

    def icon(self, shape, x, y, size, color=C_VALUE):
        """在 (x,y) 画 size 大小的形状图标，返回占用宽度"""
        s = str(shape).upper()
        if s == "SPHERE":
            self.cir(int(x + size * 0.5), int(y + size * 0.5),
                     int(size * 0.42), color)
        elif s == "CYLINDER":
            self._ring(0.5, 0.26, 0.26, 0.10, x, y, size, color, 12)
            self.line(int(x + 0.24 * size), int(y + 0.26 * size),
                      int(x + 0.24 * size), int(y + 0.74 * size), color)
            self.line(int(x + 0.76 * size), int(y + 0.26 * size),
                      int(x + 0.76 * size), int(y + 0.74 * size), color)
            self._ring(0.5, 0.74, 0.26, 0.10, x, y, size, color, 10, 0, 180)
        elif s in ("PENTA_PRISM", "HEX_PRISM", "TRI_PRISM"):
            n = {"PENTA_PRISM": 5, "HEX_PRISM": 6, "TRI_PRISM": 3}[s]
            top = self._ngon(n, 0.5, 0.34, 0.30, 0.55)
            bot = [(px, py + 0.34) for px, py in top]
            self._poly(top, x, y, size, color)
            self._poly(bot, x, y, size, color)
            for (px, py), (bx, by) in zip(top, bot):
                self.line(int(x + px * size), int(y + py * size),
                          int(x + bx * size), int(y + by * size), color)
        elif s in ("SQUARE_PYRAMID", "TRI_PYRAMID", "PYRAMID"):
            n = 4 if s == "SQUARE_PYRAMID" else 3
            base = self._ngon(n, 0.5, 0.74, 0.34, 0.45, -90 if n == 3 else -45)
            apex = (0.5, 0.14)
            self._poly(base, x, y, size, color)
            for px, py in base:
                self.line(int(x + apex[0] * size), int(y + apex[1] * size),
                          int(x + px * size), int(y + py * size), color)
        elif s in ("CUBE", "BOX"):
            hexa = self._ngon(6, 0.5, 0.5, 0.36, 0.85, -90)
            self._poly(hexa, x, y, size, color)
            for k in (0, 2, 4):
                px, py = hexa[k]
                self.line(int(x + 0.5 * size), int(y + 0.5 * size),
                          int(x + px * size), int(y + py * size), color)
        else:
            # 未知：画个问号框
            self.rect(int(x + size * 0.2), int(y + size * 0.2),
                      int(size * 0.6), int(size * 0.6), color)
        return size

    # ---------------- 七段数字 ----------------
    # 数字改用七段码画，比字形省一个数量级：
    # 一个字形要 40 来个矩形（约 900 字节），七段码只要 8 个（约 180 字节）。
    # 一屏坐标有几十位数字，这一项能省下十几 KB，直接决定刷新速度。
    _SEG = {
        "0": "abcdef", "1": "bc", "2": "abged", "3": "abgcd",
        "4": "fgbc", "5": "afgcd", "6": "afgecd", "7": "abc",
        "8": "abcdefg", "9": "abcdfg", "-": "g",
    }

    def digit(self, x, y, ch, color, w=9, h=16, t=2):
        segs = self._SEG.get(ch, "")
        hh = h // 2
        if "a" in segs:
            self.rect(x + t, y, w - 2 * t, t, color)
        if "g" in segs:
            self.rect(x + t, y + hh - t // 2, w - 2 * t, t, color)
        if "d" in segs:
            self.rect(x + t, y + h - t, w - 2 * t, t, color)
        if "f" in segs:
            self.rect(x, y + t, t, hh - t, color)
        if "b" in segs:
            self.rect(x + w - t, y + t, t, hh - t, color)
        if "e" in segs:
            self.rect(x, y + hh, t, hh - t, color)
        if "c" in segs:
            self.rect(x + w - t, y + hh, t, hh - t, color)
        return w + 2

    def num(self, x, y, value, color=C_VALUE, w=9, h=16, t=2):
        """画一串数字（支持负号），返回结束时的 x"""
        cx = x
        for ch in str(int(value)):
            cx += self.digit(cx, y, ch, color, w, h, t)
        return cx

    def text_width(self, s, scale=1.0, gap=4):
        w = 0
        for ch in str(s):
            if ch == " ":
                w += int(12 * scale) + gap
                continue
            g = self.atlas.get(ch)
            w += int((g["w"] if g else 24) * scale) + gap
        return max(0, w - gap)

    def text(self, x, y, s, color=C_VALUE, scale=1.0, gap=4):
        """把字符串用矩形拼出来；空格前进不画，缺字画一个小方框占位"""
        cx = x
        for ch in str(s):
            if ch == " ":
                cx += int(12 * scale) + gap
                continue
            g = self.atlas.get(ch)
            if not g:
                self.rect(cx, y, int(18 * scale), int(18 * scale), color)
                cx += int(24 * scale) + gap
                continue
            for (rx, ry, rw, rh) in g["rects"]:
                if scale == 1.0:
                    self.rect(cx + rx, y + ry, rw, rh, color)
                else:
                    self.rect(cx + int(rx * scale), y + int(ry * scale),
                              max(1, int(rw * scale)), max(1, int(rh * scale)),
                              color)
            cx += int(g["w"] * scale) + gap
        return cx

    # ---------------- 画面：识别结果列表 ----------------
    def show_results(self, items, header=None, status=None,
                     row_h=38, icon=34, levels=5):
        """
        整页重绘：图标 + 盒号 + 坐标

        每行：形状图标 | 序号 | 盒号徽章 | x(黄) | y(青) | 置信度
        盒号是分拣的执行结果，比置信度重要，所以做成实心徽章。

        汉字必须 scale=1.0：字形是 34px 点阵，缩小取整会抹掉行，糊成条纹。
        图标光栅化成 fill 矩形，levels 越小指令越少（5 档比 7 档省 18%）。
        """
        W = 480
        HEAD_H = 36
        self.cls(C_BG)

        # 标题栏
        self.rect(0, 0, W, HEAD_H, C_BAR)
        self.text(6, 0, header or TITLE, C_HEAD, 1.0)
        xc = W - 118
        xc = self.text(xc, 0, "共", C_HEAD, 1.0) + 4
        xc = self.num(xc, 3, len(items), C_HEAD, 11, 22, 3) + 4
        self.text(xc, 0, "件", C_HEAD, 1.0)
        self.line(0, HEAD_H, W - 1, HEAD_H, C_SEP)

        top = HEAD_H + 2
        for i, it in enumerate(items):
            y = top + i * row_h
            if y + row_h > 272:
                break
            if i % 2 == 1:
                self.rect(0, y, W, row_h - 1, C_PANEL)

            # 形状图标（按物料颜色染色）
            self.image(it.get("shape"), 4, y + 2, icon, it.get("color"),
                       levels=levels)
            # 序号
            self.num(44, y + 11, i + 1, C_LABEL)

            # 盒号徽章：深底 + 黄字
            bn = it.get("bin")
            if bn:
                self.rect(72, y + 7, 26, 22, 0x39E7)
                self.num(81, y + 11, int(bn), 0xFFE0, 8, 14, 2)

            # 坐标：x 黄、y 青
            self.num(112, y + 10, round(it.get("x", 0)), 0xFFE0)
            self.num(190, y + 10, round(it.get("y", 0)), 0x07FF)

            # 置信度弱化放右边
            if it.get("conf") is not None:
                self.num(300, y + 11, int(round(it["conf"] * 100)),
                         C_LABEL, 7, 13, 2)

            self.line(0, y + row_h - 1, W - 1, y + row_h - 1, C_SEP)

        self.flush()

    def c_color(self, key):
        """颜色键 -> RGB565"""
        return COLOR_RGB.get(str(key).upper(), C_VALUE)

    # ---------------- 画面：当前物品 ----------------
    def init_current(self):
        """画静态框架（启动时一次）"""
        self.cls()
        self.rect(0, 0, 480, 46, C_BAR)
        self.text(10, 0, TITLE, C_HEAD)
        self.line(0, 46, 479, 46, C_SEP)

        # 三行标签
        self.text(8, 58, "颜色", C_LABEL)
        self.text(8, 116, "形状", C_LABEL)
        self.text(8, 176, "此类已分拣", C_LABEL)
        # 色块底衬（放颜色值的位置）
        self.rect(112, 56, 56, 46, C_PANEL)
        self.flush()

    def show_current(self, color_cn, shape_cn, class_count, seq=0,
                     color_key=None):
        """
        只重画数值区
            color_cn     颜色中文
            shape_cn     形状中文
            class_count  该类已分拣数量
            seq          当前是第几件
        """
        # 清数值区
        self.rect(112, 56, 360, 50, C_BG)
        self.rect(112, 114, 360, 50, C_BG)
        self.rect(240, 174, 232, 50, C_BG)
        self.rect(400, 0, 80, 44, C_BAR)      # 右上角序号区

        # 色块 + 颜色名
        rgb = COLOR_RGB.get(color_key or "", C_PANEL)
        self.rect(112, 58, 52, 42, rgb)
        self.text(172, 58, color_cn, C_VALUE)

        # 形状
        self.text(112, 116, shape_cn, C_VALUE)

        # 该类已分拣
        self.text(240, 176, "%d" % int(class_count), C_ACCENT)
        self.text(self.text_width("%d" % int(class_count)) + 244, 176, "件",
                  C_LABEL)

        # 序号
        if seq:
            self.text(408, 2, "%02d" % (seq % 100), C_HEAD, scale=0.75)

        self.flush()

    # ---------------- 画面：结束汇总 ----------------
    def show_summary(self, rows, total=None, per_page=5, hold=0.0):
        """
        rows: [(颜色中文, 形状中文, 数量), ...] 已按数量降序
        每页 5 行（6 行会和底部“合计”重叠，且会超出 272 高度），
        超过自动翻页；hold>0 时每页停留 hold 秒再翻下一页。
        """
        pages = [rows[i:i + per_page] for i in range(0, len(rows), per_page)] or [[]]
        for pi, page in enumerate(pages):
            self.cls()
            self.rect(0, 0, 480, 44, C_BAR)
            title = "分拣汇总"
            if len(pages) > 1:
                title = "分拣汇总 %d/%d" % (pi + 1, len(pages))
            self.text(10, 0, title, C_HEAD, scale=0.9)

            y = 52
            for (ccn, scn, n) in page:
                self.text(8, y, ccn, C_VALUE, scale=0.72)
                self.text(88, y, scn, C_VALUE, scale=0.72)
                self.text(330, y, "%d" % int(n), C_ACCENT, scale=0.72)
                self.line(0, y + 34, 479, y + 34, C_SEP)
                y += 36

            if total is not None and pi == len(pages) - 1:
                self.text(8, 236, "合计", C_LABEL, scale=0.72)
                self.text(330, 236, "%d" % int(total), C_HEAD, scale=0.72)
                self.text(380, 236, "件", C_LABEL, scale=0.72)
            self.flush()
            if hold > 0 and pi < len(pages) - 1:
                time.sleep(hold)
        return len(pages)

    def show_message(self, msg, sub=None):
        """简单提示（如等待中、异常）"""
        self.cls()
        self.text(20, 100, msg, C_VALUE)
        if sub:
            self.text(20, 160, sub, C_LABEL, scale=0.75)
        self.flush()

    def show_fast(self, color, bin_no, seq=0, count=0):
        """极简显示：色块 + 盒号 + 序号

        整屏重绘要 6~8KB，9600 波特率下 6~8 秒，会超时。
        比赛要求"每件显示后才能下一件"，所以只画最少的内容：
            一个大色块表示颜色，两个数字表示盒号和序号。
        实测指令数 ~40 条、约 900 字节，9600 下 1 秒内完成。
        """
        key = self.c_color(color)
        self.cls(C_BG)
        # 左：一个占满半屏的色块，一眼看出颜色
        self.rect(8, 8, 210, 256, key)
        # 右：盒号（大号）+ 序号（中号）+ 总数（小号）
        # 不画汉字——汉字是字形点阵，几百条 fill 在 9600 下要好几秒
        self.num(240, 40, int(bin_no), C_VALUE, 30, 60, 8)
        self.num(240, 130, int(seq), C_VALUE, 18, 36, 5)
        if count:
            self.num(240, 200, int(count), C_VALUE, 12, 24, 4)
        self.flush()

    def close(self):
        if self.ser is not None:
            try:
                self.ser.close()
            except Exception:
                pass
            self.ser = None


def _dry_test():
    h = HMI(dry=True)
    print("字模字符数:", len(h.atlas))
    h.init_current()
    h.show_current("红", "六棱柱", 3, seq=12, color_key="RED")
    h.show_summary([("红", "六棱柱", 3), ("黄", "圆", 2), ("灰", "三棱锥", 1)],
                   total=6)
    print("dry 模式累计指令数:", h.total_cmds)
    return 0


if __name__ == "__main__":
    raise SystemExit(_dry_test())
