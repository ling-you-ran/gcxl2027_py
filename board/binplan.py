# -*- coding: utf-8 -*-
"""
分拣流水线的两个核心策略：分类盒动态分配 + 数量上限

分类盒
    不是按形状写死的映射。第一类遇到的物料分到盒1，第二类分到盒2……
    同一类始终放同一个盒。从托盘左下角开始扫描，所以"谁先被扫到谁占盒1"。

数量上限
    协议一帧最多带 12 件，另外物理托盘也放不下太多，
    所以整条链路统一按 MAX_OBJECTS 截断，超出的丢弃并明确报告。
"""

import math

MAX_OBJECTS = 12        # 协议 MAX_ITEMS
MAX_BINS = 6            # 分拣盒数量


def shape_class(obj):
    """只按形状分类（备用）"""
    return str(obj.get("shape", "UNKNOWN")).upper()


def color_shape_class(obj):
    """
    默认分类键：颜色 + 形状都相同才算同一类

    例如"红五棱柱"和"蓝五棱柱"是两类，各占一个盒；
    而两件"黄正方体"归为同一类，共用一个盒。
    """
    return "%s/%s" % (str(obj.get("color", "UNKNOWN")).upper(),
                      str(obj.get("shape", "UNKNOWN")).upper())


MAP_FILE = "bins.json"


def load_map(path=None):
    """读回上次的分盒表，让分类跨多次运行保持一致"""
    import json
    import os
    p = path or os.path.join(os.path.dirname(os.path.abspath(__file__)),
                             MAP_FILE)
    if not os.path.exists(p):
        return {}
    try:
        with open(p, encoding="utf-8") as f:
            d = json.load(f)
        return {str(k): int(v) for k, v in d.items()}
    except Exception:
        return {}


def save_map(mapping, path=None):
    import json
    import os
    p = path or os.path.join(os.path.dirname(os.path.abspath(__file__)),
                             MAP_FILE)
    try:
        with open(p, "w", encoding="utf-8") as f:
            json.dump(mapping, f, ensure_ascii=False, indent=2)
    except Exception:
        pass


class BinAllocator:
    """
    动态分配分类盒

    用法
        a = BinAllocator()
        a.assign(obj1)   # -> 1
        a.assign(obj2)   # 同类 -> 1
        a.assign(obj3)   # 新类 -> 2
    """

    def __init__(self, max_bins=MAX_BINS, key_fn=color_shape_class,
                 from_high=False):
        self.max_bins = int(max_bins)
        # True: 从最高号盒子开始分配（第1类->盒6，第2类->盒5 ...）
        self.from_high = bool(from_high)
        self.key_fn = key_fn
        # 从文件读回，保证多次运行之间同一类还是同一个盒
        self.map = load_map()
        self.order = []        # 按分配顺序记录类键，便于展示

    def assign(self, obj):
        """返回盒号；盒用完了返回 None"""
        key = self.key_fn(obj)
        if key in self.map:
            return self.map[key]
        if len(self.map) >= self.max_bins:
            return None
        n = len(self.map)
        b = (self.max_bins - n) if self.from_high else (n + 1)
        self.map[key] = b
        self.order.append(key)
        save_map(self.map)
        return b

    def used(self):
        return len(self.map)

    def summary(self):
        return [(k, self.map[k]) for k in self.order]


def order_from_bottom_left(objs):
    """
    先近后远：按离托盘左下角的距离排序

    距离用 x^2 + y^2 比较（不用开方，省事且单调）。
    第二个键用 y 再 x，保证距离相同时顺序稳定。
    """
    def key(o):
        x = float(o.get("x", 0.0))
        y = float(o.get("y", 0.0))
        return (x * x + y * y, y, x)
    return sorted(objs, key=key)


def limit_objects(objs, max_n=MAX_OBJECTS):
    """
    截断到上限，返回 (保留列表, 丢弃数量)

    保留顺序按传入顺序（调用方应当先排好序再截断，
    否则丢的是后面那些，不是最远的）。
    """
    n = int(max_n)
    if n <= 0:
        return list(objs), 0
    if len(objs) <= n:
        return list(objs), 0
    return list(objs[:n]), len(objs) - n


def plan(objects, max_n=MAX_OBJECTS, max_bins=MAX_BINS,
         key_fn=color_shape_class):
    """
    完整规划：排序 -> 截断 -> 分配盒

    返回 dict:
        items     每件带 seq(序号) / bin(盒号) 的列表
        dropped   因超上限被丢弃的件数
        overflow  因盒用尽而没能分配盒的件数
        bins      盒子分配汇总
    """
    ordered = order_from_bottom_left(objects)
    kept, dropped = limit_objects(ordered, max_n)

    alloc = BinAllocator(max_bins, key_fn)
    items, overflow = [], 0
    for i, o in enumerate(kept, 1):
        b = alloc.assign(o)
        if b is None:
            overflow += 1
            continue
        it = dict(o)
        it["seq"] = i
        it["bin"] = b
        items.append(it)

    return dict(items=items, dropped=dropped, overflow=overflow,
                bins=alloc.summary())


def _selftest():
    import sys
    sys.stdout.reconfigure(encoding="utf-8")
    print("=" * 56)
    print("  分盒 / 排序 / 上限 自检")
    print("=" * 56)

    objs = [
        dict(color="YELLOW", shape="CUBE", x=100, y=20),
        dict(color="WHITE", shape="SPHERE", x=10, y=10),   # 最近左下 -> 第一
        dict(color="YELLOW", shape="CUBE", x=150, y=60),
        dict(color="WHITE", shape="SPHERE", x=20, y=120),
        dict(color="RED", shape="CUBE", x=170, y=170),     # 同形状不同色 -> 另一类
    ]
    r = plan(objs)
    print()
    print("  顺序（离左下角由近到远）:")
    for it in r["items"]:
        print("    #%d  %-6s %-10s (%3d,%3d) -> 盒 %d"
              % (it["seq"], it["color"], it["shape"],
                 it["x"], it["y"], it["bin"]))
    print()
    print("  盒子: %s" % ", ".join("%s->%d" % kv for kv in r["bins"]))

    ok = True
    # 第一件应当是左下角最近的那个
    if r["items"][0]["shape"] != "SPHERE" or r["items"][0]["bin"] != 1:
        print("  [FAIL] 首件/盒1 分配不对")
        ok = False
    else:
        print("  [OK  ] 最近左下角的球分到盒1")

    # 同类同盒（颜色+形状）
    spheres = [it["bin"] for it in r["items"]
               if it["color"] == "WHITE" and it["shape"] == "SPHERE"]
    ycube = [it["bin"] for it in r["items"]
             if it["color"] == "YELLOW" and it["shape"] == "CUBE"]
    rcube = [it["bin"] for it in r["items"]
             if it["color"] == "RED" and it["shape"] == "CUBE"]
    if (len(set(spheres)) == 1 and len(set(ycube)) == 1 and len(set(rcube)) == 1
            and len({spheres[0], ycube[0], rcube[0]}) == 3):
        print("  [OK  ] 同类同盒；同形状不同色分到不同盒")
    else:
        print("  [FAIL] 分配不一致: 白球%s 黄方%s 红方%s"
              % (spheres, ycube, rcube))
        ok = False

    # 上限
    many = [dict(color="YELLOW", shape="CUBE", x=i, y=i) for i in range(20)]
    r2 = plan(many, max_n=12)
    print("  [%s] 20 件截断到 %d 件（丢弃 %d）"
          % ("OK  " if len(r2["items"]) == 12 and r2["dropped"] == 8
             else "FAIL", len(r2["items"]), r2["dropped"]))

    # 盒用尽
    seven = [dict(color="C%d" % i, shape="S", x=i, y=i) for i in range(7)]
    r3 = plan(seven, max_bins=6)
    print("  [%s] 7 类只用 6 个盒，溢出 %d 件"
          % ("OK  " if r3["overflow"] == 1 else "FAIL", r3["overflow"]))

    print()
    print("  结果: %s" % ("全部通过" if ok else "有失败项"))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(_selftest())
