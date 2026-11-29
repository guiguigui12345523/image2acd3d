# -*- coding: utf-8 -*-
"""3D 骨架自检：两个典型零件各走一遍「造计划 → 出 DWG/STL」。

这个脚本**不读 PDF、不调模型、不需要还原 DXF**——它演示的是
`toplan` 造出来的计划交给 `execute` 出图这一段，尺寸直接取图纸上的实数。

真正的全自动链路（PDF → 还原 → 视图 → 环 → 计划）见 README：
    python -m img3d.cli3d revolve ... --pdf 零件图.pdf --auto-scale --build --stl
    python -m img3d.cli3d plate   ... --pdf 零件图.pdf --housing --height 140 --build --stl

跑法：python demo3d.py
成功判据：DWG 存在且 >1KB；STL 面数与包围盒合理。
"""
from __future__ import annotations

import os
import sys

from img3d import execute as X
from img3d import toplan as T
from img3d.batch import stl_bbox          # 面数 + 包围盒，和批量清单同一个口径
from img3d.plan3d import Plan3D, check, normalize, summary_line, to_markdown

OUT = "out"


# 图纸实测出来的半剖母线（26 点，`cli3d revolve` 自动生成的那一份）。
# 取它的意义：demo 造出来的件和自动链造出来的件**必须一致**，否则自检就是自欺。
SHAFT_PROFILE = [
    [0, 0], [0, 7.4941], [0.9738, 7.4941], [9.9921, 7.4941],
    [9.9922, 6.986], [11.9821, 6.986], [11.9821, 8.5103], [42.9748, 8.5103],
    [42.9748, 9.9922], [58.9792, 9.9922], [58.9792, 11.0083], [90.988, 11.0083],
    [90.988, 9.9922], [92.978, 9.9922], [92.978, 16.0044], [97.974, 16.0044],
    [97.974, 9.9922], [103.013, 9.9922], [103.013, 7.4941], [105.002, 7.4941],
    [105.002, 8.5103], [127.993, 8.5103], [127.993, 7.4941], [153.989, 7.4941],
    [155.006, 7.4941], [155.006, 0],
]


def shaft_plan() -> Plan3D:
    """输出轴：半剖轮廓绕轴转一圈 + 两端 C1 倒角 + 两个圆头键槽。

    母线来自图纸实测（kb/12 校准后）：总长 155、最大 Φ32（90~98 那不高的凸环）。
    两端 C1 = 环两端相对视图总长的补量（0.974/1.016，坑 12）；
    键槽宽/长来自主视图内环，槽深来自断面图槽底（3.39 / 3.01）。
    """
    prof = T.chamfer_ends(SHAFT_PROFILE, 0.974, 1.016)
    keyways = [
        T.Keyway(u0=61.01, u1=87.94, width=5.93, depth=3.39, radius=11.0083,
                 evidence="宽/长主视图内环、深断面图槽底（Φ22 轴段，键 6×6）"),
        T.Keyway(u0=132.48, u1=150.98, width=5.00, depth=3.01, radius=7.4942,
                 evidence="宽/长主视图内环、深断面图槽底（Φ15 轴段，键 5×5）"),
    ]
    return T.revolve_plan(prof, "输出轴-3D",
                          notes=["同自动链产物；两端 C1 按补量做 45° 倒角（推定）"],
                          keyways=keyways)


def bracket_plan() -> Plan3D:
    """支座：底板（R12 圆角）+ 卧式凸台 + 内腔 + 主孔 + 8×M8 底孔 + 孔口 C2。

    尺寸全部来自图纸实测：底板 214×225×22、4 个 Φ11 通孔（孔心距 124×178）、
    每个孔带 Φ22×2 沉孔、凸台 Φ138×240、内腔 Φ116×178、主孔 Φ90（沿 X）；
    左视图 4×Φ6.9 底孔在 Φ118 分布圆上（0°/90°/180°/270°），两端面各一组
    （8×M8 ↧20 / ↧22EQS）；孔口 Φ94 − 主孔 Φ90 → C2 锥环倒角。
    """
    outer = T.rounded_rect(214, 225, 12)                     # R12 圆角已建
    holes = [(44.8, 23.5, 5.5), (168.9, 23.5, 5.5),
             (44.8, 201.6, 5.5), (168.9, 201.6, 5.5)]
    cbores = [(x, y, 10.9, 2.0) for x, y, _r in holes]     # Φ22 ↧ 2
    dims = T.HousingDims(boss_dia=138.0, boss_len=240.0, cavity_dia=116.0,
                         cavity_len=178.0, cavity_start=29.5, bore_dia=90.0,
                         bore_mouth_dia=94.0, height=140.0, axis_y=112.5)
    tapped = T.TappedHoles(offsets=[(59.0, 0.0, 3.45), (-59.0, 0.0, 3.45),
                                    (0.0, 59.0, 3.45), (0.0, -59.0, 3.45)],
                           bolt_dia=118.0, faces=2, depth=22.0, thread_size=8.0,
                           evidence=["左视图 4×Φ6.9 在 Φ118 分布圆上（实测）"])
    plan = T.housing_plan(outer, 22.0, holes, dims, "支座-3D", counterbores=cbores,
                          tapped=tapped, bore_chamfer=2.0,
                          notes=["同自动链产物；R12 圆角、8×M8 底孔、孔口 C2 已建"])
    return plan


def build(plan: Plan3D, name: str, expect: tuple, stl: bool = False) -> bool:
    normalize(plan)
    issues = check(plan)
    print(f"\n=== {summary_line(plan)} ===")
    for n in plan.notes:
        print(f"  备注：{n}")
    for i in issues:
        print(f"  ⚠ {i}")
    if not plan.steps:
        print("  ✗ 没有可用步骤")
        return False

    os.makedirs(OUT, exist_ok=True)
    plan.save(os.path.join(OUT, f"{name}.3d.json"))
    with open(os.path.join(OUT, f"{name}.3d.md"), "w", encoding="utf-8") as f:
        f.write(to_markdown(plan))

    dwg = os.path.join(OUT, f"{name}.dwg")
    stl_path = os.path.join(OUT, f"{name}.stl") if stl else None
    res = X.execute(plan, dwg, fmt="dwg", engine="core", log=print, stl=stl_path)
    if not res.ok:
        print(f"  ✗ 失败：{res.error}")
        return False
    ok = os.path.getsize(res.path) > 1024
    print(f"  {'✓' if ok else '✗'} {res.path}  {os.path.getsize(res.path)//1024}KB")

    if stl and stl_path and os.path.exists(stl_path):
        faces, bb = stl_bbox(stl_path)
        good = faces > 50 and all(abs(a - b) <= 2.0 for a, b in zip(bb, expect))
        print(f"  {'✓' if good else '✗'} {stl_path}  {faces} 面  "
              f"包围盒 {bb[0]:.1f}×{bb[1]:.1f}×{bb[2]:.1f}"
              f"（应 ≈ {'×'.join(f'{v:.0f}' for v in expect)}）")
        ok = ok and good
    return ok


def main() -> int:
    a = build(shaft_plan(), "输出轴", expect=(155.0, 32.0, 32.0), stl=True)
    b = build(bracket_plan(), "支座", expect=(240.0, 225.0, 140.0), stl=True)
    print(f"\n结果：输出轴 {'OK' if a else 'FAIL'} / 支座 {'OK' if b else 'FAIL'}")
    return 0 if (a and b) else 1


if __name__ == "__main__":
    sys.exit(main())
