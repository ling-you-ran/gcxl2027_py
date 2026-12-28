# -*- coding: utf-8 -*-
"""
与电控的指令定义（发出去的 mode 字段含义）

现场约定
    1 ~ 6   储物盒编号（分类结果）
    -1      错误（比如出现了第 7 类，没有盒子可放）
    0       分类完成
    11      仅移动（侧视识别后先过去，不做分类）

为什么用 mode 传指令
    协议帧只有 mode / x / y 三个字段：AA 55 | mode int32 | x float32 | y float32 | xor
    mode 本来就是个 int32，装指令码正好，x/y 装坐标。
"""

MOVE_ONLY = 11
DONE = 0
ERROR = -1
BIN_MIN = 1
BIN_MAX = 6


def is_bin(mode):
    return BIN_MIN <= int(mode) <= BIN_MAX


def name(mode):
    m = int(mode)
    if m == MOVE_ONLY:
        return "仅移动"
    if m == DONE:
        return "分类完成"
    if m == ERROR:
        return "错误"
    if is_bin(m):
        return "储物盒%d" % m
    return "未知指令(%d)" % m


def describe(mode, x=0.0, y=0.0):
    return "%-10s (%.2f, %.2f)" % (name(mode), x, y)
