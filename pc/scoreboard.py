# -*- coding: utf-8 -*-
"""电脑端计分板：颜色和形状并排大字显示

显示颜色和形状（分类键也是 颜色 + 形状）。

用法
    from scoreboard import Board
    b = Board()
    b.update(seq=1, color="绿", shape="六棱柱", bin_no=5, count=1)
    b.close()
"""

import threading


class Board:
    def __init__(self, title="智能分拣", width=520, height=300):
        self.ok = False
        self.root = None
        self._t = None
        self.title = title
        self.w, self.h = width, height
        self._start()

    # ---------------- 内部 ----------------
    def _start(self):
        try:
            import tkinter as tk
        except Exception as e:
            print("  [计分板] tkinter 不可用: %s" % e)
            return

        def run():
            try:
                self.root = tk.Tk()
                self.root.title(self.title)
                self.root.geometry("%dx%d+%d+%d" % (self.w, self.h, 60, 60))
                self.root.configure(bg="#0B1B2B")
                try:
                    self.root.attributes("-topmost", True)
                except Exception:
                    pass

                self.lbl_head = tk.Label(
                    self.root, text="准备就绪", font=("微软雅黑", 15),
                    fg="#B8C7D6", bg="#0B1B2B")
                self.lbl_head.pack(pady=(12, 2))

                row = tk.Frame(self.root, bg="#0B1B2B")
                row.pack(pady=(4, 6))

                # 左：颜色
                col1 = tk.Frame(row, bg="#0B1B2B")
                col1.pack(side="left", padx=(18, 30))
                tk.Label(col1, text="颜色", font=("微软雅黑", 13),
                         fg="#B8C7D6", bg="#0B1B2B").pack()
                self.lbl_color = tk.Label(
                    col1, text="—", font=("微软雅黑", 42, "bold"),
                    fg="#FFFFFF", bg="#0B1B2B")
                self.lbl_color.pack()

                # 右：形状
                col2 = tk.Frame(row, bg="#0B1B2B")
                col2.pack(side="left", padx=(0, 18))
                tk.Label(col2, text="形状", font=("微软雅黑", 13),
                         fg="#B8C7D6", bg="#0B1B2B").pack()
                self.lbl_shape = tk.Label(
                    col2, text="—", font=("微软雅黑", 34, "bold"),
                    fg="#2E86C1", bg="#0B1B2B")
                self.lbl_shape.pack()

                self.lbl_bin = tk.Label(
                    self.root, text="", font=("微软雅黑", 24, "bold"),
                    fg="#F5821F", bg="#0B1B2B")
                self.lbl_bin.pack(pady=(2, 2))

                self.lbl_foot = tk.Label(
                    self.root, text="", font=("微软雅黑", 12),
                    fg="#B8C7D6", bg="#0B1B2B")
                self.lbl_foot.pack(pady=(0, 10))

                self.ok = True
                self.root.mainloop()
            except Exception as e:
                print("  [计分板] 启动失败: %s" % e)
                self.ok = False

        self._t = threading.Thread(target=run, daemon=True)
        self._t.start()

    # ---------------- 对外 ----------------
    def update(self, seq=0, color="", shape="", bin_no=None,
               count=None, total=None, msg=None):
        if not self.ok or self.root is None:
            print("  [计分板] %s %s 盒%s" % (color, shape, bin_no))
            return
        try:
            def do():
                self.lbl_head.config(
                    text=msg if msg else
                    ("第 %d 件" % seq if seq else "分拣中"))
                self.lbl_color.config(text=color or "—")
                self.lbl_shape.config(text=shape or "—")
                self.lbl_bin.config(
                    text=("→ 储物盒 %d" % bin_no) if bin_no else "")
                bits = []
                if count:
                    bits.append("此类第 %d 件" % count)
                if total:
                    bits.append("共 %d 件" % total)
                self.lbl_foot.config(text="   ".join(bits))
            self.root.after(0, do)
        except Exception as e:
            print("  [计分板] 更新失败: %s" % e)

    def close(self):
        if self.root is not None:
            try:
                self.root.after(0, self.root.destroy)
            except Exception:
                pass
