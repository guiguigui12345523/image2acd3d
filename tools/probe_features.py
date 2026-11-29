# -*- coding: utf-8 -*-
"""特征证据探针：螺孔分布 / 键槽环与断面深度 / 倒角量。只读几何，不出图。

跑法：python tools\probe_features.py
"""
from __future__ import annotations

import math
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from img3d import loops as LP
from img3d import toplan as T
from img3d import views as V


def circles(ol):
    out = []
    for kind, lps in (("outer", [ol.outer] if ol.outer else []),
                      ("hole", ol.holes), ("island", ol.islands)):
        for lp in lps:
            r = lp.radius
            if r is not None:
                c = lp.centroid()
                out.append((kind, round(c[0], 2), round(c[1], 2), round(2 * r, 2)))
    return out


def probe_housing():
    dxf = r"out\batch\零件图-支座\零件图-支座.dxf"
    sheet = V.recognize(dxf, layer="轮廓线", scale=1.00056)
    left = sheet.view("left")
    ol = LP.outline(sheet.geometry(left))
    cs = circles(ol)
    print("== 支座左视图 圆 ==")
    boss = max(cs, key=lambda t: t[3])
    print("  最大圆(凸台):", boss)
    bx, by = boss[1], boss[2]
    for kind, x, y, d in cs:
        rho = math.hypot(x - bx, y - by)
        ang = math.degrees(math.atan2(y - by, x - bx))
        print(f"  {kind} Φ{d} @({x},{y})  距凸台心 {rho:.2f}  角 {ang:.1f}°")
    front = sheet.view("front")
    olf = LP.outline(sheet.geometry(front))
    print("== 支座主视图 外轮廓 bbox ==", [round(v, 2) for v in olf.outer.bbox])
    hd = T.derive_housing(sheet, texts=[], height_hint=140.0)
    print("  axis_y=", hd.axis_y, " axis_z=", hd.axis_z, " boss_len=", hd.boss_len)


def probe_shaft():
    dxf = r"out\batch\零件图-输出轴\零件图-输出轴.dxf"
    sheet = V.recognize(dxf, layer="轮廓线", scale=0.25004)
    print("== 输出轴 视图 ==")
    for v in sheet.views:
        print(f"  {v.role} bbox={[round(x, 2) for x in v.bbox]} "
              f"hatch={v.hatch_lines} section={v.is_section} cl={v.centerline_axis}")
    front = sheet.view("front")
    axis = T.axis_of(sheet, front)
    print("  轴线:", axis)
    ol = LP.outline(sheet.geometry(front))
    pad = T.end_pad(sheet.geometry(front), ol.outer.points, axis)
    print("  两端补量 pad:", [round(p, 3) for p in pad])
    print("== 键槽环（主视图非圆孔） ==")
    for h in ol.holes:
        b = h.bbox
        c = h.centroid()
        print(f"  bbox={[round(v, 2) for v in b]}  中心=({c[0]:.2f},{c[1]:.2f})  "
              f"宽×高={h.width:.2f}×{h.height:.2f}")
        if axis.kind == "v":
            u0, u1 = b[1], b[3]
            print(f"    沿轴 u∈[{u0:.2f},{u1:.2f}]  横向偏轴 {c[0] - axis.coord:+.2f}")
    prof = T.half_profile(ol.outer.points, axis, scale=1.0, pad=pad)
    print("  母线首尾:", prof[:4], "...", prof[-4:])
    print("== 断面图（other 视图） ==")
    for v in sheet.views:
        if v.role != "other":
            continue
        geo = sheet.geometry(v)
        if len(geo) < 8:
            continue
        ols = LP.outline(geo)
        if ols.outer is None:
            continue
        print(f"  other bbox={[round(x, 2) for x in v.bbox]}")
        for kind, x, y, d in circles(ols):
            print(f"    {kind} Φ{d} @({x},{y})")
        o = ols.outer
        print(f"    外环 {o.width:.2f}×{o.height:.2f} 点数{len(o.points)} 圆度{o.circularity:.3f}")
        for h in ols.holes:
            b = h.bbox
            print(f"    孔环 {h.width:.2f}×{h.height:.2f} bbox={[round(x, 2) for x in b]}")
        # 外环顶点逐点打印（找键槽缺口）
        pts = sorted(o.points, key=lambda p: (round(p[1], 1), p[0]))
        print("    外环点(按y排):", [(round(x, 2), round(y, 2)) for x, y in pts])


if __name__ == "__main__":
    probe_housing()
    print()
    probe_shaft()