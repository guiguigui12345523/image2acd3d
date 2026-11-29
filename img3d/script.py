# -*- coding: utf-8 -*-
"""3D 步骤 → AutoCAD 命令行脚本（.scr）。

写成什么样，全部来自 2026-11-28 在 AutoCAD 2027 + accoreconsole 上的实测（见 tools/probe3d.py）：

- EXTRUDE：轮廓（PLINE 闭合）→ `_.EXTRUDE` `_L` 空行 `高度`
- REVOLVE：轮廓 → `_.REVOLVE` `_L` 空行 `轴点1` `轴点2` `角度`
  （若某版本 REVOLVE 非要先有轴线对象：先 `_.LINE` 画轴、再画轮廓，`_L` 才会选中轮廓）
- SUBTRACT：`_.SUBTRACT` `_ALL` `_R` `_L` 空行 `_L` 空行
- STLOUT：`_.STLOUT` `选对象` 空行 `Y`（二进制）`文件名`
  —— 少一步就会静默产出 0KB，校验用 (大小-84)%50==0 反推面数

**脚本层只认「最后创建的对象」**：布尔/移动都靠 `_L`，所以 plan3d.normalize() 强制
「布尔必须紧跟造体」，否则直接丢弃该步并写进 notes。
"""
from __future__ import annotations

import os
from typing import List, Optional

from .plan3d import Plan3D, Step3D

LAYER_COLOR = {"OUTLINE": 7, "CENTER": 1, "DIM": 2, "TEXT": 3, "HATCH": 8, "HIDDEN": 4}


def _n(v: float) -> str:
    """数字转成脚本里的写法：去掉多余的 .0。"""
    s = f"{float(v):.4f}".rstrip("0").rstrip(".")
    return s if s not in ("", "-") else "0"


def _p(pt) -> str:
    return ",".join(_n(x) for x in pt)


def setup_lines(plan: Plan3D, units: str = "mm") -> List[str]:
    lines = [
        "_.FILEDIA", "0",
        "_.CMDECHO", "0",
        "_.OSMODE", "0",
        "_.ATTDIA", "0",
        "_.MEASUREMENT", "1",
        "_.LUNITS", "2",
        "_.INSUNITS", {"mm": "4", "cm": "5", "m": "6", "in": "1"}.get(units, "4"),
        "_.LTSCALE", "1",
        "_.DELOBJ", "1",
        "_.DIMASSOC", "1",
    ]
    # 中文版 AutoCAD 只认带下划线的英文关键字：_.-LAYER / _M / _C 缺一不可
    names = []
    for lay in (plan.layers or [{"name": "OUTLINE", "color": 7}]):
        names.append((str(lay.get("name") or "OUTLINE"), lay.get("color", 7)))
    if not any(n.upper() == "OUTLINE" for n, _ in names):
        names.insert(0, ("OUTLINE", 7))
    for name, color in names:
        lines += ["_.-LAYER", "_M", name, "_C", str(color), name, ""]
    return lines


def _profile_lines(s: Step3D) -> List[str]:
    out = ["_.CLAYER", s.layer]
    out.append("_.PLINE")
    for p in s.points:
        out.append(f"{_n(p[0])},{_n(p[1])}")
    out.append("_C")                # 闭合
    return out


def step_lines(s: Step3D, profile_of: dict) -> List[str]:
    if s.op == "profile":
        return _profile_lines(s)

    if s.op == "extrude":
        prof = profile_of.get(s.ref)
        if not prof:
            return []
        # 注意：高度给了命令就结束，后面不能再有空行——空行会「重复上一条命令」
        return _profile_lines(prof) + ["_.EXTRUDE", "_L", "", _n(s.height)]

    if s.op == "revolve":
        prof = profile_of.get(s.ref)
        if not prof or len(s.axis) < 2:
            return []
        return (_profile_lines(prof) +
                ["_.REVOLVE", "_L", "",
                 _p(s.axis[0]), _p(s.axis[1]), _n(s.angle)])

    if s.op == "box":
        x, y, z = (list(s.corner) + [0, 0, 0])[:3]
        lx = s.size[0]
        ly = s.size[1] if len(s.size) > 1 else s.size[0]
        lz = s.size[2] if len(s.size) > 2 else lx
        return ["_.BOX", f"{_n(x)},{_n(y)},{_n(z)}",
                f"{_n(x + lx)},{_n(y + ly)}", _n(lz)]

    if s.op == "cylinder":
        x, y, z = (list(s.corner) + [0, 0, 0])[:3]
        ax = (s.axis or "z").lower()
        if ax not in ("x", "y"):
            return ["_.CYLINDER", f"{_n(x)},{_n(y)},{_n(z)}", _n(s.radius), _n(s.height)]
        # 命令行的 CYLINDER 只能沿当前 UCS 的 Z 轴。要沿世界 X/Y 就先把 UCS 转过去：
        # UCS 的 X→世界 Y、Y→世界 Z 时，UCS 的 Z = 世界 X（叉乘），于是：
        #   世界 (x,y,z) → UCS (y, z, x)，高度沿 UCS Z = 世界 X。
        if ax == "x":
            ucs = ["_.UCS", "0,0,0", "0,1,0", "0,0,1"]
            base = f"{_n(y)},{_n(z)},{_n(x)}"
        else:                                       # 沿世界 Y：UCS 的 Z = 世界 Y
            ucs = ["_.UCS", "0,0,0", "0,0,1", "1,0,0"]
            base = f"{_n(z)},{_n(x)},{_n(y)}"
        return ucs + ["_.CYLINDER", base, _n(s.radius), _n(s.height), "_.UCS", "_W"]

    if s.op == "boolean":
        if s.how == "subtract":
            # 结束时那一个空行是「选择结束」的确认，不是多余空行
            return ["_.SUBTRACT", "_ALL", "_R", "_L", "", "_L", ""]
        return ["_.UNION", "_ALL", ""]

    if s.op == "move":
        d = (list(s.delta) + [0, 0, 0])[:3]
        return ["_.MOVE", "_L", "", "0,0,0", f"{_n(d[0])},{_n(d[1])},{_n(d[2])}"]

    if s.op == "text":
        at = (list(s.at) + [0, 0, 0])[:3]
        return ["_.CLAYER", "TEXT", "_.TEXT", f"{_n(at[0])},{_n(at[1])},{_n(at[2])}",
                _n(s.height or 5), "0", s.text]

    return []


def _solid_lines(s: Step3D, prof: Step3D, with_profile: bool) -> List[str]:
    """造体命令本体。with_profile=False 时不再重画轮廓（上前一步刚画过）。"""
    parts: List[str] = []
    if with_profile and prof is not None:
        parts += _profile_lines(prof)
    if s.op == "extrude":
        parts += ["_.EXTRUDE", "_L", "", _n(s.height)]
    else:
        if len(s.axis) < 2:
            return []
        parts += ["_.REVOLVE", "_L", "",
                  _p(s.axis[0]), _p(s.axis[1]), _n(s.angle)]
    return parts


def plan_lines(plan: Plan3D, units: str = "mm") -> List[str]:
    profile_of = {s.body: s for s in plan.steps if s.op == "profile"}
    lines = setup_lines(plan, units)
    last_drawn = ""          # 刚画好的轮廓 id：紧跟其后的拉伸/回转直接 _L，不重复画
    for s in plan.steps:
        if s.op == "profile":
            lines += _profile_lines(s)
            last_drawn = s.body
        elif s.op in ("extrude", "revolve"):
            prof = profile_of.get(s.ref)
            if prof is None:
                continue
            lines += _solid_lines(s, prof, with_profile=(last_drawn != s.ref))
            last_drawn = s.ref
        else:
            lines += step_lines(s, profile_of)
    lines += ["_.VPOINT", "1,-1,1", "_.ZOOM", "_E"]
    return lines


def save_lines(out_path: str, fmt: str = "dwg", stl: Optional[str] = None,
               note: str = "img3d") -> List[str]:
    lines: List[str] = []
    if stl:
        # 选全部实体 → 空行结束 → 二进制 STL 用 Y → 文件名
        lines += ["_.STLOUT", "_ALL", "", "Y", stl]
    lines += ["_.SAVEAS", "2018", out_path]
    if fmt.lower() == "dwt":
        lines += ["_.SAVEAS", "2018", out_path]
    lines += ["_.QUIT", "Y"]
    return lines


def build_scr(plan: Plan3D, out_path: str, fmt: str = "dwg", units: str = "mm",
              stl: Optional[str] = None) -> str:
    lines = plan_lines(plan, units) + save_lines(out_path, fmt, stl)
    return "\n".join([ln for ln in lines if ln is not None]) + "\n"


def write_scr(plan: Plan3D, path: str, out_path: str, fmt: str = "dwg",
              units: str = "mm", stl: Optional[str] = None) -> str:
    """与 2D 版签名兼容（execute.py 就调这个）。中文只可能出现在 text 里。"""
    text = build_scr(plan, out_path, fmt, units, stl)
    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    with open(path, "wb") as f:
        try:
            f.write(text.encode("gbk"))
        except UnicodeEncodeError:
            f.write(text.encode("gbk", "replace"))
    return path


def preview(plan: Plan3D, units: str = "mm", limit: int = 400) -> List[str]:
    return [f"{s.id}. {s.label()}" for s in plan.steps][:limit]
