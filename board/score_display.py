#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""板端 HDMI 计分板：读 state.json，全屏显示「颜色 + 形状 + 盒号」

flow_run 每处理成功一件会写 state.json（在主目录里，和本文件同目录）。
这个程序用 GTK3 把它显示在板子的 HDMI 屏幕上（GNOME/Plasma 桌面会话里）。

用法
    DISPLAY=:0 XAUTHORITY=/run/user/1000/gdm/Xauthority \
        python3 /home/radxa/sorting/score_display.py

    python3 score_display.py --windowed   # 不占全屏（调试）
    python3 score_display.py --state FILE # 换一个状态文件

说明
    - 没有系统托盘、不抢键盘焦点；有 state.json 变化才重画。
    - 关掉：pkill -f score_display
"""

import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
STATE = os.path.join(HERE, "state.json")
POLL_MS = 250

CSS = b"""
window { background-color: #0b1b2b; }
label { color: #e8eef5; font-family: "Noto Sans CJK SC"; }
.title { font-size: 26px; color: #7fa8c9; }
.seq   { font-size: 40px; color: #b8c7d6; }
.cap   { font-size: 24px; color: #7fa8c9; }
.color { font-size: 100px; font-weight: bold; }
.shape { font-size: 76px; font-weight: bold; color: #58b9f5; }
.bin   { font-size: 48px; font-weight: bold; color: #f5821f; }
.foot  { font-size: 22px; color: #b8c7d6; }
.bins  { font-size: 20px; color: #7fa8c9; }
"""


def load_state(path):
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return None


class ScoreWindow:
    def __init__(self, state_path, windowed=False):
        import gi
        gi.require_version("Gtk", "3.0")
        from gi.repository import Gtk, Gdk, GLib

        self.Gtk = Gtk
        self.GLib = GLib
        self.path = state_path
        self.last_ts = None

        self.win = Gtk.Window(title="智能分拣 · 识别结果")
        self.win.set_default_size(1920, 1080)

        prov = Gtk.CssProvider()
        prov.load_from_data(CSS)
        Gtk.StyleContext.add_provider_for_screen(
            Gdk.Screen.get_default(), prov,
            Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        box.set_valign(Gtk.Align.CENTER)
        box.set_halign(Gtk.Align.CENTER)
        box.set_margin_top(10)
        box.set_margin_bottom(10)
        self.win.add(box)

        self.l_title = Gtk.Label(label="智能分拣 · 识别结果")
        self.l_title.get_style_context().add_class("title")
        box.pack_start(self.l_title, False, False, 6)

        self.l_seq = Gtk.Label(label="等待识别…")
        self.l_seq.get_style_context().add_class("seq")
        box.pack_start(self.l_seq, False, False, 2)

        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=70)
        row.set_halign(Gtk.Align.CENTER)
        box.pack_start(row, False, False, 2)

        left = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        l_c1 = Gtk.Label(label="颜色"); l_c1.get_style_context().add_class("cap")
        self.l_color = Gtk.Label(label="—")
        self.l_color.get_style_context().add_class("color")
        left.pack_start(l_c1, False, False, 0)
        left.pack_start(self.l_color, False, False, 0)
        row.pack_start(left, False, False, 0)

        right = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        l_c2 = Gtk.Label(label="形状"); l_c2.get_style_context().add_class("cap")
        self.l_shape = Gtk.Label(label="—")
        self.l_shape.get_style_context().add_class("shape")
        right.pack_start(l_c2, False, False, 0)
        right.pack_start(self.l_shape, False, False, 0)
        row.pack_start(right, False, False, 0)

        self.l_bin = Gtk.Label(label="")
        self.l_bin.get_style_context().add_class("bin")
        box.pack_start(self.l_bin, False, False, 4)

        self.l_foot = Gtk.Label(label="")
        self.l_foot.get_style_context().add_class("foot")
        box.pack_start(self.l_foot, False, False, 2)

        self.l_bins = Gtk.Label(label="")
        self.l_bins.get_style_context().add_class("bins")
        self.l_bins.set_line_wrap(True)
        box.pack_start(self.l_bins, False, False, 4)

        # 这一件的两张图：左侧视、右俯视（state.json 的 images）
        self.img_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=24)
        self.img_row.set_halign(Gtk.Align.CENTER)
        box.pack_start(self.img_row, False, False, 2)

        self.img_side = Gtk.Image()
        self.img_top = Gtk.Image()
        for cap, im in (("侧视 SIDE", self.img_side), ("俯视 TOP", self.img_top)):
            col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
            lab = Gtk.Label(label=cap)
            lab.get_style_context().add_class("cap")
            col.pack_start(lab, False, False, 0)
            col.pack_start(im, False, False, 0)
            self.img_row.pack_start(col, False, False, 0)
        self.img_side.set_size_request(820, 540)
        self.img_top.set_size_request(820, 540)

        self.win.connect("destroy", Gtk.main_quit)
        if windowed:
            self.win.resize(1100, 760)
        else:
            self.win.fullscreen()
            self.win.set_keep_above(True)
        self.win.show_all()

        self.GLib.timeout_add(POLL_MS, self.poll)

    def poll(self):
        st = load_state(self.path)
        if st is not None:
            ts = st.get("ts")
            if ts != self.last_ts:
                self.last_ts = ts
                self.render(st)
        return True

    def render(self, st):
        cur = st.get("current") or {}
        done = st.get("done", 0)
        fail = st.get("fail", 0)

        if not cur:
            # 空闲（还没识别到 / 被 reset）：不显示上一条的残留
            self.l_seq.set_text("等待识别…")
            self.l_color.set_text("")
            self.l_shape.set_text("")
            self.l_bin.set_text("")
            self.l_foot.set_text("")
            self.l_bins.set_text("")
            self._show_images({})
            return

        color = cur.get("color_cn") or "—"
        shape = cur.get("shape_cn") or "—"
        bn = cur.get("bin")
        self.l_seq.set_text("第 %s 件" % (done or "—"))

        self.l_color.set_text(color)
        self.l_shape.set_text(shape)
        self.l_bin.set_text(("→ 储物盒 %s" % bn) if bn else "")

        cnt = None
        for b in st.get("bins") or []:
            if b.get("bin") == bn:
                cnt = b.get("count")
                break
        bits = []
        if cnt is not None:
            bits.append("此类第 %d 件" % cnt)
        bits.append("已完成 %d 件" % done)
        if fail:
            bits.append("失败 %d 件" % fail)
        x, y = cur.get("x"), cur.get("y")
        if x is not None and y is not None:
            bits.append("抓取 (%.1f, %.1f)" % (x, y))
        self.l_foot.set_text("   ·   ".join(bits))

        bs = []
        for b in st.get("bins") or []:
            c = b.get("color_cn") or ""
            if c and c != "未知":
                bs.append("%s→%d" % (c, b.get("bin")))
        self.l_bins.set_text("分盒：" + "    ".join(bs) if bs else "")
        self._show_images(st)

    def _show_images(self, st):
        """把 state.json 里的 images.side / images.top 立刻显示出来"""
        from gi.repository import GdkPixbuf
        imgs = st.get("images") or {}
        for key, widget in (("side", self.img_side), ("top", self.img_top)):
            fn = imgs.get(key)
            if not fn:
                widget.set_from_pixbuf(None)
                continue
            path = fn if os.path.isabs(fn) else os.path.join(
                os.path.dirname(self.path), fn)
            try:
                pix = GdkPixbuf.Pixbuf.new_from_file_at_scale(path, 820, 540, True)
                widget.set_from_pixbuf(pix)
            except Exception:
                widget.set_from_pixbuf(None)


def main():
    state = STATE
    windowed = "--windowed" in sys.argv
    if "--state" in sys.argv:
        state = sys.argv[sys.argv.index("--state") + 1]

    import gi
    gi.require_version("Gtk", "3.0")
    from gi.repository import Gtk

    w = ScoreWindow(state, windowed=windowed)
    Gtk.main()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
