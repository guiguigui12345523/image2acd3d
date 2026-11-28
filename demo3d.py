# -*- coding: utf-8 -*-
"""3D 骨架自检：两个典型零件各走一遍「造体 → 出 DWG」全链路。

1) 输出轴 —— 回转体：半个剖面轮廓 REVOLVE 360°
2) 支座   —— 板类：长方体 + 布尔减掉 4×Φ11 通孔 + Φ118 主孔

跑法：python demo3d.py
成功判据：DWG 存在且 >1KB；轴的 STL 面数合理（>50 面）。
"""
from __future__ import annotations

import os
import sys

from img3d import execute as X
from img3d.plan3d import Plan3D, Step3D, check, normalize, summary_line, to_markdown

OUT = "out"


def shaft_plan() -> Plan3D:
    """输出轴：总长 155，最大 Φ22（r=11），两端 Φ15（r=7.5），中间 Φ17（r=8.5）。"""
    half = [[0, 0], [0, 7.5], [40, 7.5], [40, 11], [70, 11], [70, 8.5],
            [95, 8.5], [95, 7.5], [155, 7.5], [155, 0]]
    return Plan3D(
        title="输出轴-3D",
        category="回转体",
        summary="按半剖轮廓 REVOLVE 360°，总长 155、最大 Φ22",
        layers=[{"name": "OUTLINE", "color": 7}],
        steps=[
            Step3D(op="profile", body="p1", points=half, closed=True),
            Step3D(op="revolve", body="b1", ref="p1", axis=[[0, 0], [155, 0]], angle=360),
        ],
        notes=["键槽、倒角、螺纹未建（命令行不可靠 → 人工补）"],
    )


def bracket_plan() -> Plan3D:
    """支座：240×178×40 底板，4×Φ11 通孔，一端 Φ118 主孔（R=59）。"""
    steps = [Step3D(op="box", body="b1", corner=[0, 0, 0], size=[240, 178, 40])]
    holes = [(30, 25), (210, 25), (30, 153), (210, 153)]
    for i, (cx, cy) in enumerate(holes, 1):
        steps.append(Step3D(op="cylinder", body=f"h{i}", corner=[cx, cy, -5],
                            radius=5.5, height=50))
        steps.append(Step3D(op="boolean", body="", how="subtract", target="b1", tool=f"h{i}"))
    steps.append(Step3D(op="cylinder", body="bore", corner=[120, 89, -5], radius=59, height=50))
    steps.append(Step3D(op="boolean", body="", how="subtract", target="b1", tool="bore"))
    return Plan3D(
        title="支座-3D",
        category="板类",
        summary="底板 + 4×Φ11 通孔 + Φ118 主孔，靠 SUBTRACT 逐个挖",
        layers=[{"name": "OUTLINE", "color": 7}],
        steps=steps,
        notes=["肋板、圆角 R12、C2 倒角未建 → 人工补"],
    )


def build(plan: Plan3D, name: str, stl: bool = False) -> bool:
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
    if stl:
        if stl_path and os.path.exists(stl_path):
            faces = (os.path.getsize(stl_path) - 84) // 50
            print(f"  ✓ {stl_path}  {faces} 面")
            ok = ok and faces > 50
        else:
            print("  ✗ STL 没出来")
            ok = False
    return ok


def main() -> int:
    a = build(shaft_plan(), "输出轴", stl=True)
    b = build(bracket_plan(), "支座")
    print(f"\n结果：输出轴 {'OK' if a else 'FAIL'} / 支座 {'OK' if b else 'FAIL'}")
    return 0 if (a and b) else 1


if __name__ == "__main__":
    sys.exit(main())
