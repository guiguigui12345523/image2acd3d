# -*- coding: utf-8 -*-
"""A/B 体积验收：旧式计划（无键槽/底孔/倒角/圆角）vs 新计划，STL 体积差应≈解析切除量。

跑法：先 python demo3d.py（出新 STL），再 python tools\\verify_cuts.py
"""
from __future__ import annotations

import math
import os
import struct
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from img3d import execute as X
from img3d import toplan as T
from img3d.plan3d import normalize
from demo3d import SHAFT_PROFILE, bracket_plan, shaft_plan

OUT = os.path.join("out", "verify")


def stl_volume(path: str) -> float:
    with open(path, "rb") as f:
        d = f.read()
    n = (len(d) - 84) // 50
    v = 0.0
    for i in range(n):
        base = 84 + i * 50 + 12
        p = [struct.unpack_from("<fff", d, base + k * 12) for k in range(3)]
        (x0, y0, z0), (x1, y1, z1), (x2, y2, z2) = p
        v += (x0 * (y1 * z2 - y2 * z1)
              - y0 * (x1 * z2 - x2 * z1)
              + z0 * (x1 * y2 - x2 * y1)) / 6.0
    return abs(v)


def old_shaft():
    return T.revolve_plan(SHAFT_PROFILE, "输出轴-旧")


def old_bracket():
    outer = [[0, 0], [214, 0], [214, 225], [0, 225]]
    holes = [(44.8, 23.5, 5.5), (168.9, 23.5, 5.5),
             (44.8, 201.6, 5.5), (168.9, 201.6, 5.5)]
    cbores = [(x, y, 10.9, 2.0) for x, y, _r in holes]
    dims = T.HousingDims(boss_dia=138.0, boss_len=240.0, cavity_dia=116.0,
                         cavity_len=178.0, cavity_start=29.5, bore_dia=90.0,
                         height=140.0, axis_y=112.5)
    return T.housing_plan(outer, 22.0, holes, dims, "支座-旧", counterbores=cbores)


def build_old(plan, name):
    normalize(plan)
    os.makedirs(OUT, exist_ok=True)
    dwg = os.path.join(OUT, f"{name}.dwg")
    stl = os.path.join(OUT, f"{name}.stl")
    res = X.execute(plan, dwg, fmt="dwg", engine="core", log=lambda s: None, stl=stl)
    assert res.ok, res.error
    return stl_volume(stl)


def main():
    # ---- 输出轴：键槽 + 两端 C1
    v_old = build_old(old_shaft(), "输出轴-旧")
    v_new = stl_volume(os.path.join("out", "输出轴.stl"))
    # 解析估计：键槽（扣除曲面矢高）+ 两端 C1 锥环
    kw = 0.0
    for kw_spec in (T.Keyway(61.01, 87.94, 5.93, 3.39, 11.0083),
                    T.Keyway(132.48, 150.98, 5.0, 3.01, 7.4942)):
        area = (kw_spec.u1 - kw_spec.u0 - kw_spec.width) * kw_spec.width \
            + math.pi * (kw_spec.width / 2) ** 2
        sag = kw_spec.radius - math.sqrt(kw_spec.radius ** 2 - (kw_spec.width / 2) ** 2)
        kw += area * (kw_spec.depth - 0.67 * sag)
    r_end = 7.4941
    c1 = math.pi * 1.0 ** 2 * (r_end - 1.0 / 3) * 2
    exp_shaft = kw + c1
    # ---- 支座：R12 + 8×M8 + 孔口 C2
    v_old_b = build_old(old_bracket(), "支座-旧")
    v_new_b = stl_volume(os.path.join("out", "支座.stl"))
    fillet = (4 - math.pi) * 12 ** 2 * 22.0
    m8 = 8 * math.pi * 3.45 ** 2 * 22.0
    rb = 45.0
    c2 = 2 * math.pi * (2.0 ** 2 * rb + 2.0 ** 3 / 3)
    exp_bracket = fillet + m8 + c2
    print(f"输出轴  旧 {v_old:.0f} → 新 {v_new:.0f}  差 {v_old - v_new:.0f} mm³"
          f"（解析估计 ≈ {exp_shaft:.0f}）")
    print(f"支座    旧 {v_old_b:.0f} → 新 {v_new_b:.0f}  差 {v_old_b - v_new_b:.0f} mm³"
          f"（解析估计 ≈ {exp_bracket:.0f}）")
    ok1 = abs((v_old - v_new) - exp_shaft) <= 0.2 * exp_shaft
    ok2 = abs((v_old_b - v_new_b) - exp_bracket) <= 0.15 * exp_bracket
    print(f"输出轴 {'OK' if ok1 else 'FAIL'} / 支座 {'OK' if ok2 else 'FAIL'}")
    return 0 if (ok1 and ok2) else 1


if __name__ == "__main__":
    sys.exit(main())