# -*- coding: utf-8 -*-
"""
物料的形状与颜色定义（唯一真源）

形状命名与比赛分类对应
    SPHERE         圆 / 球
    CYLINDER       圆柱
    PENTA_PRISM    五棱柱
    HEX_PRISM      六棱柱
    TRI_PYRAMID    三棱锥
    SQUARE_PYRAMID 四棱锥
    CUBE           正方体
    --- 以下为兼容保留 ---
    TRI_PRISM      三棱柱
    BOX            长方体

颜色命名与显示用中文一致；颜色范围在 color_rules.py 中定义，
换批次物料只需改那里，不用动识别逻辑。
"""

# ---------------- 形状 ----------------
SHAPES = [
    "SPHERE",
    "CYLINDER",
    "CONE",
    "PENTA_PRISM",
    "HEX_PRISM",
    "TRI_PYRAMID",
    "SQUARE_PYRAMID",
    "CUBE",
    "TRI_PRISM",
    "BOX",
    "UNKNOWN",
]

SHAPE_CN = {
    "SPHERE": "圆",
    "CYLINDER": "圆柱",
    "CONE": "圆锥",
    "PENTA_PRISM": "五棱柱",
    "HEX_PRISM": "六棱柱",
    "TRI_PYRAMID": "三棱锥",
    "SQUARE_PYRAMID": "四棱锥",
    "CUBE": "正方体",
    "TRI_PRISM": "三棱柱",
    "BOX": "长方体",
    "PYRAMID": "棱锥",          # 中间态：只知道是棱锥、底边数待顶视确认
    "SPHERE_OR_CYL": "球/圆柱",  # 中间态：顶视只看出是圆，球还是圆柱待侧视
    "AMBIG_RECT": "矩形侧影",    # 中间态：侧视是矩形，具体哪种柱体待顶视
    "UNKNOWN": "未知",
}

# 形状编号（二进制协议用，改动必须同步 v2c_packet.h）
SHAPE_ID = {
    "UNKNOWN": 0,
    "SPHERE": 1,
    "CYLINDER": 2,
    "PENTA_PRISM": 3,
    "HEX_PRISM": 4,
    "TRI_PYRAMID": 5,
    "SQUARE_PYRAMID": 6,
    "CUBE": 7,
    "TRI_PRISM": 8,
    "BOX": 9,
    "CONE": 10,
}
SHAPE_FROM_ID = {v: k for k, v in SHAPE_ID.items()}

# 别名：容错，允许识别层给出各种写法
SHAPE_ALIAS = {
    "圆": "SPHERE", "球": "SPHERE", "球体": "SPHERE", "CIRCLE": "SPHERE",
    "圆柱": "CYLINDER", "圆柱体": "CYLINDER",
    "圆锥": "CONE", "圆锥体": "CONE", "CONE": "CONE",
    "五棱柱": "PENTA_PRISM", "PENTAGON": "PENTA_PRISM",
    "六棱柱": "HEX_PRISM", "HEXAGON": "HEX_PRISM", "HEX": "HEX_PRISM",
    "三棱锥": "TRI_PYRAMID", "三角锥": "TRI_PYRAMID", "TETRA": "TRI_PYRAMID",
    "四棱锥": "SQUARE_PYRAMID",
    "五棱锥": "PYRAMID", "六棱锥": "PYRAMID",
    "金字塔": "PYRAMID", "PYRAMID": "PYRAMID", "棱锥": "PYRAMID",
    "正方体": "CUBE", "立方体": "CUBE", "SQUARE": "CUBE",
    "三棱柱": "TRI_PRISM", "TRIANGLE": "TRI_PRISM",
    "长方体": "BOX", "RECT": "BOX",
}


def norm_shape(s):
    """把各种写法归一到标准键"""
    if not s:
        return "UNKNOWN"
    k = str(s).strip().upper()
    if k in SHAPE_ID:
        return k
    return SHAPE_ALIAS.get(str(s).strip(), SHAPE_ALIAS.get(k, "UNKNOWN"))


def shape_cn(key):
    # 先直接查表：SPHERE_OR_CYL / AMBIG_RECT 这类中间态不在 SHAPE_ID 里，
    # 走 norm_shape 会被归成 UNKNOWN，界面上就显示"未知"了。
    if key in SHAPE_CN:
        return SHAPE_CN[key]
    return SHAPE_CN.get(norm_shape(key), "未知")


# ---------------- 颜色 ----------------
COLORS = [
    "RED", "ORANGE", "YELLOW", "GREEN", "CYAN",
    "LIGHTBLUE", "BLUE", "PURPLE", "PINK",
    "BLACK", "WHITE", "GRAY", "BROWN", "DARKBLUE",
    "UNKNOWN",
]

COLOR_CN = {
    "RED": "红",
    "ORANGE": "橙",
    "YELLOW": "黄",
    "GREEN": "绿",
    "CYAN": "青",
    "LIGHTBLUE": "浅蓝",
    "BLUE": "蓝",
    "PURPLE": "紫",
    "PINK": "粉",
    "BLACK": "黑",
    "WHITE": "白",
    "GRAY": "灰",
    "BROWN": "棕",
    "DARKBLUE": "深蓝",
    "UNKNOWN": "未知",
}

COLOR_ID = {c: i for i, c in enumerate(COLORS)}
COLOR_FROM_ID = {v: k for k, v in COLOR_ID.items()}

COLOR_ALIAS = {
    "红": "RED", "红色": "RED",
    "橙": "ORANGE", "橙色": "ORANGE",
    "黄": "YELLOW", "黄色": "YELLOW",
    "绿": "GREEN", "绿色": "GREEN",
    "青": "CYAN", "青色": "CYAN",
    "浅蓝": "LIGHTBLUE", "淡蓝": "LIGHTBLUE",
    "蓝": "BLUE", "蓝色": "BLUE", "深蓝": "DARKBLUE",
    "紫": "PURPLE", "紫色": "PURPLE",
    "粉": "PINK", "粉色": "PINK",
    "黑": "BLACK", "黑色": "BLACK",
    "白": "WHITE", "白色": "WHITE",
    "灰": "GRAY", "灰色": "GRAY", "银灰": "GRAY",
    "棕": "BROWN", "棕色": "BROWN", "咖啡": "BROWN",
}


# 现场只有 绿/青/蓝/黄/黑/灰/红 七类。识别时保留细规则以保证灵敏度，
# 归类时把细分颜色并到粗类：浅蓝并入蓝。
COLOR_MERGE = {
    "LIGHTBLUE": "BLUE",
}


def norm_color(c):
    if not c:
        return "UNKNOWN"
    k = str(c).strip().upper()
    if k not in COLOR_ID:
        k = COLOR_ALIAS.get(str(c).strip(), COLOR_ALIAS.get(k, "UNKNOWN"))
    return COLOR_MERGE.get(k, k)


def color_cn(key):
    return COLOR_CN.get(norm_color(key), "未知")


# ---------------- 储物盒 ----------------
BIN_COUNT = 6


def bin_for(shape, color, mapping=None):
    """
    决定物料进哪个盒子。

    mapping 形如 {"SPHERE": 1, "CUBE": 2, ...}（按形状分）
    或           {("SPHERE","RED"): 1, ...}（按形状+颜色分）
    未命中时按形状哈希到 1..6，保证同类总进同一盒（同盒同类有加分）。
    """
    if mapping:
        k2 = (norm_shape(shape), norm_color(color))
        if k2 in mapping:
            return int(mapping[k2])
        k1 = norm_shape(shape)
        if k1 in mapping:
            return int(mapping[k1])
    return (SHAPE_ID.get(norm_shape(shape), 0) % BIN_COUNT) + 1
