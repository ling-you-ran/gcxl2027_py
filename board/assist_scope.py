# -*- coding: utf-8 -*-
"""辅助识别的「封闭集」约束。

用户说「开始」并临时给出这次只会出现的形状/颜色时，把名单写进同目录的
assist_scope.json：

    {"colors": ["YELLOW", "GREEN"], "shapes": ["CONE", "CYLINDER"]}

views.scan_side / views.scan_top 在返回结果前会调用 apply_colors / apply_shapes，
不在名单里的候选直接丢掉（"这次只会有这几种"）。文件不存在 = 不限制。
"""
import json
import os

PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "assist_scope.json")


def load():
    try:
        with open(PATH, encoding="utf-8") as f:
            d = json.load(f)
    except Exception:
        return {}
    return d if isinstance(d, dict) else {}


def save(scope):
    with open(PATH, "w", encoding="utf-8") as f:
        json.dump(scope, f, ensure_ascii=False, indent=1)


def clear():
    try:
        os.remove(PATH)
    except FileNotFoundError:
        pass


def colors():
    return [str(x).upper() for x in load().get("colors", [])]


def shapes():
    return [str(x).upper() for x in load().get("shapes", [])]


def apply_colors(items):
    allowed = colors()
    if not allowed:
        return items
    return [it for it in items if str(it.get("color", "")).upper() in allowed]


def apply_shapes(items):
    allowed = shapes()
    if not allowed:
        return items
    return [it for it in items if str(it.get("shape", "")).upper() in allowed]
