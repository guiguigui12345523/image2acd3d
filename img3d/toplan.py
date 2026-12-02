# -*- coding: utf-8 -*-
"""视图 → 建模步骤：把 `loops.outline()` 抽出来的环变成 `plan3d` 的步骤。

目前实现**回转体**分支（TODO 2 前半）：

1. **定轴线**：取主视图里的中心线（`views` 已把中心线几何挂在 `Sheet.centers` 上），
   方向取「长度和更大」的那一档，位置取加权均值；
2. **换成 (u, 半径)**：主视图里轴线常是**竖直**的（轴竖着画），
   直接喂 `REVOLVE` 会选错轴，所以先旋成 u = 长度方向、v = 半径方向；
3. **取一半**：外形环关于轴线对称，筛 v ≥ 0 的点、按 (u, v) 升序排，
   ——注意**不能按 u 去重**，台阶两侧在同一个 u 上各有一个点，去了就把台阶面的竖线拉成斜线；
4. **补两端**：(u_min, 0) 和 (u_max, 0) 连线沿轴线，轮廓就闭合在轴上了；
5. **出步骤**：`profile` + `revolve(axis=[[0,0],[L,0]])`，交给 `plan3d` / `script.py`。

板类分支（外形 extrude + 孔 subtract）等沉孔深度能读出来再做（见 kb/12）。
"""
from __future__ import annotations

import math
import statistics
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Tuple

from .plan3d import Plan3D, Step3D
from .views import Sheet, View


class ToPlanError(Exception):
    pass


@dataclass
class Axis:
    kind: str          # "v"：图上轴线竖直；"h"：图上轴线水平
    coord: float       # 竖直轴线 → x 值；水平轴线 → y 值
    length: float      # 参与统计的中心线总长
    evidence: str = ""


def axis_of(sheet: Sheet, view: View) -> Optional[Axis]:
    """在视图范围内找轴线：按中心线的方向与位置定。"""
    x0, y0, x1, y1 = view.bbox
    m = 0.02 * max(x1 - x0, y1 - y0)
    h_len = v_len = 0.0
    h_wsum = v_wsum = 0.0
    for s in sheet.centers:
        mx, my = (s[0] + s[2]) / 2, (s[1] + s[3]) / 2
        if not (x0 - m <= mx <= x1 + m and y0 - m <= my <= y1 + m):
            continue
        dx, dy = abs(s[2] - s[0]), abs(s[3] - s[1])
        L = (dx * dx + dy * dy) ** 0.5
        if dx > dy:                                  # 水平中心线 → 轴线可能是水平的
            h_len += L
            h_wsum += L * my
        else:
            v_len += L
            v_wsum += L * mx
    if v_len + h_len <= 1e-9:
        return None
    if v_len >= h_len:
        if v_len <= 1e-9:
            return None
        return Axis("v", v_wsum / v_len, v_len,
                    f"视图内 {v_len:.0f} 长竖直中心线（轴线 x≈{v_wsum / v_len:.1f}）")
    return Axis("h", h_wsum / h_len, h_len,
                f"视图内 {h_len:.0f} 长水平中心线（轴线 y≈{h_wsum / h_len:.1f}）")


def end_pad(segments: Sequence[Sequence[float]], ring: Sequence[Tuple[float, float]],
            axis: Axis) -> Tuple[float, float]:
    """环两端相对「视图全部轮廓线」还差多少：多半是两端倒角/端面线没并进环。

    返回 (左端补量, 右端补量)，都 ≥ 0。视图总长 = 环长 + 两端补量。
    """
    def u_of(x: float, y: float) -> float:
        return y if axis.kind == "v" else x

    us_all = [u_of(s[0], s[1]) for s in segments] + [u_of(s[2], s[3]) for s in segments]
    us_ring = [u_of(x, y) for x, y in ring]
    if not us_all or not us_ring:
        return (0.0, 0.0)
    return (max(0.0, min(us_ring) - min(us_all)), max(0.0, max(us_all) - max(us_ring)))


def half_profile(points: Sequence[Tuple[float, float]], axis: Axis,
                 scale: float = 1.0, pad: Tuple[float, float] = (0.0, 0.0)) -> List[List[float]]:
    """外形环 → 轴线上方的半剖母线（单位=输入单位 × scale）。

    返回点列，首尾都在轴线上（v=0），闭合后 y ≥ 0，可直接喂 REVOLVE。
    `pad` 把两端各延长一点（倒角/端面线单独画、没并进环时，用它把总长补到视图总长）。
    """
    if not points:
        raise ToPlanError("外形环是空的")
    uvs: List[Tuple[float, float]] = []
    for x, y in points:
        if axis.kind == "v":            # 图上轴线竖直：长度沿 y，半径沿 x
            uvs.append((y, x - axis.coord))
        else:                            # 图上轴线水平
            uvs.append((x, y - axis.coord))

    # 沿环的顺序取「轴线上方」的那一段（连续弧）。
    # 不能按 u 排序：台阶两侧在同一个 u 上各有一个点，排序顺序由浮点噪声决定，
    # 排反了台阶面就被拉成斜线。
    n = len(uvs)
    run: List[Tuple[float, float]] = []
    for i in range(n):
        if uvs[i][1] >= -1e-9 and uvs[i - 1][1] < -1e-9:      # 从「下方→上方」的过轴点起步
            cur: List[Tuple[float, float]] = []
            j = i
            while uvs[j][1] >= -1e-9 and len(cur) < n:
                cur.append(uvs[j])
                j = (j + 1) % n
            if len(cur) > len(run):
                run = cur
    if not run:
        raise ToPlanError(
            "外形环整个落在轴线的一侧（没有过轴点）：轴线多半定错了，或这张不是回转体")

    if run[0][0] > run[-1][0]:                                 # 统一成 u 递增方向
        run = run[::-1]
    us = [u for u, _v in run]
    if any(us[i + 1] < us[i] - 1e-9 for i in range(len(us) - 1)):
        # u 不单调（倒扣/缺口）：仍按顺序给出，但要让人知道
        run = sorted(run, key=lambda p: p[0])

    uniq: List[Tuple[float, float]] = []
    for p in run:
        if not uniq or abs(p[0] - uniq[-1][0]) > 1e-9 or abs(p[1] - uniq[-1][1]) > 1e-9:
            uniq.append(p)

    u0 = uniq[0][0] - max(0.0, pad[0])
    u1 = uniq[-1][0] + max(0.0, pad[1])
    # 两端要留**竖直端面**：先沿轴线到端面、再竖直上去，然后才是补齐出来的一段圆柱。
    # 直接 (0,0)→(补齐后的第一点) 会得到斜口（两端变成尖的）。
    prof: List[Tuple[float, float]] = [(0.0, 0.0)]
    if pad[0] > 1e-9:
        prof.append((0.0, uniq[0][1]))
    prof += [(u - u0, v) for u, v in uniq]
    if pad[1] > 1e-9:
        prof.append((u1 - u0, uniq[-1][1]))
    prof.append((u1 - u0, 0.0))
    return [[round(u * scale, 4), round(v * scale, 4)] for u, v in prof]


def chamfer_ends(prof: Sequence[Sequence[float]], c0: float, c1: float) -> List[List[float]]:
    """把补齐后母线的两端「竖直端面」改成 45° 倒角（C=c）。

    输入必须是 `half_profile(pad=...)` 的产物：prof[1]=(0, r0)、prof[2]=(c0, r0)。
    c 超过端部半径一半、或端面形状对不上（不是补齐出来的竖直段）就保留原样——
    倒角量来自「环两端相对视图总长的补量」（坑 12：差的 2mm 就是两端 C1）。
    """
    pts = [[float(a), float(b)] for a, b in prof]
    if len(pts) < 4:
        return pts
    L = pts[-1][0]
    r0, r1 = pts[1][1], pts[-2][1]
    if (0 < c0 <= 0.5 * r0 and abs(pts[1][0]) < 1e-9
            and abs(pts[2][0] - c0) <= 0.05 * c0 + 1e-6):
        pts[1][1] = round(r0 - c0, 4)
    if (0 < c1 <= 0.5 * r1 and abs(pts[-2][0] - L) < 1e-9
            and abs(L - pts[-3][0] - c1) <= 0.05 * c1 + 1e-6):
        pts[-2][1] = round(r1 - c1, 4)
    return pts


def radius_at(prof: Sequence[Sequence[float]], u: float) -> Optional[float]:
    """母线在 u 处的半径（找覆盖 u 的水平段；台阶轴是分段常数）。"""
    for a, b in zip(prof, prof[1:]):
        if abs(a[1] - b[1]) < 1e-6 and a[0] - 1e-6 <= u <= b[0] + 1e-6:
            return float(a[1])
    return None


@dataclass
class Keyway:
    """轴上键槽：u 区间 + 宽 + 深（槽深从断面图量，量不到不建）。"""
    u0: float
    u1: float
    width: float
    depth: float
    radius: float                 # 所在轴段的半径
    evidence: str = ""

    def to_dict(self) -> dict:
        return {"u0": round(self.u0, 2), "u1": round(self.u1, 2),
                "width": round(self.width, 2), "depth": round(self.depth, 2),
                "radius": round(self.radius, 2), "evidence": self.evidence}


def _keyway_depth(sheet: Sheet, dia: float, width: float) -> Optional[float]:
    """在断面图（other 视图）里量键槽深度：圆直径对上轴段直径的那个断面。

    做法：断面外环的**水平环边**里，找「横跨圆心、靠近某一端」的槽底线；
    圆心用完好一端反推（顶面完好 → 圆心 y = 顶 − r），槽深 = 槽底到圆边的距离。
    只认 0.3mm ≤ 深 ≤ 0.45×直径 的槽（普通平键 t1 的量级），量不到回 None。
    """
    from . import loops as LP

    best: Optional[float] = None
    for v in sheet.views:
        if v.role != "other":
            continue
        geo = sheet.geometry(v)
        if len(geo) < 8:
            continue
        o = LP.outline(geo).outer
        if o is None or o.circularity < 0.7 or o.width < 4.0:
            continue
        if abs(o.width - o.height) > 0.2 * o.width or abs(o.width - dia) > 0.06 * dia:
            continue
        b = o.bbox
        cx = (b[0] + b[2]) / 2
        tol = 0.01 * o.width
        # 同一高度的水平环边按 y 合并（槽底常被剖面线 T 接点打断成几段）
        levels: Dict[float, List[float]] = {}
        pts = o.points
        for j in range(len(pts)):
            a, c = pts[j], pts[(j + 1) % len(pts)]
            if abs(a[1] - c[1]) <= tol and abs(a[0] - c[0]) >= 0.3:
                key = round((a[1] + c[1]) / 2 / tol)
                lo, hi = levels.get(key, [min(a[0], c[0]), max(a[0], c[0])])
                levels[key] = [min(lo, a[0], c[0]), max(hi, a[0], c[0])]
        r = o.width / 2

        def floor(lo: float, hi: float, pick) -> Optional[float]:
            cands = [y * tol for y, (xa, xb) in levels.items()
                     if lo <= y * tol <= hi and xa < cx < xb and xb - xa >= 0.5 * width]
            return pick(cands) if cands else None

        fb = floor(b[1], b[1] + 0.6 * r, max)          # 缺口在下：槽底取最高的水平边
        ft = floor(b[3] - 0.6 * r, b[3], min)          # 缺口在上：取最低
        db = fb - (b[3] - o.width) if fb is not None else -1.0
        dt = (b[1] + o.width) - ft if ft is not None else -1.0
        d = max(db, dt)
        if 0.3 <= d <= 0.45 * o.width:
            if best is None or abs(o.width - dia) < 1e-9:
                best = d
    return best


def keyway_specs(sheet: Sheet, view: View, axis: Optional[Axis], ol,
                 prof: Sequence[Sequence[float]], pad: Tuple[float, float] = (0.0, 0.0)
                 ) -> Tuple[List[Keyway], List[str]]:
    """主视图里的非圆内环 → 键槽（居中于轴线、长条形、槽深从断面量）。

    返回 (键槽列表, 未建原因)。u 坐标与 `half_profile(pad=pad)` 的母线一致。
    """
    notes: List[str] = []
    out: List[Keyway] = []
    if axis is None or ol.outer is None:
        return out, notes

    def u_of(x: float, y: float) -> float:
        return y if axis.kind == "v" else x

    u0 = min(u_of(x, y) for x, y in ol.outer.points) - max(0.0, pad[0])
    for i, h in enumerate(ol.holes, 1):
        if h.radius is not None:                     # 圆孔不是键槽
            continue
        b = h.bbox
        c = h.centroid()
        if axis.kind == "v":
            ua, ub, w = b[1] - u0, b[3] - u0, b[2] - b[0]
            off = abs(c[0] - axis.coord)
        else:
            ua, ub, w = b[0] - u0, b[2] - u0, b[3] - b[1]
            off = abs(c[1] - axis.coord)
        if off > 0.25 * w or ub - ua < 1.2 * w:
            notes.append(f"内部环 #{i}（{w:.1f}×{ub - ua:.1f}）不像键槽（不居中/不长条），未建")
            continue
        r = radius_at(prof, (ua + ub) / 2)
        if r is None or w >= 0.8 * r:
            notes.append(f"内部环 #{i} 定不了所在轴段半径，未建")
            continue
        depth = _keyway_depth(sheet, 2 * r, w)
        if depth is None:
            notes.append(f"键槽 #{i}（宽 {w:.1f} 长 {ub - ua:.1f}）断面里量不到槽深，未建 → 人工补")
            continue
        out.append(Keyway(u0=round(ua, 4), u1=round(ub, 4), width=round(w, 4),
                          depth=round(depth, 4), radius=r,
                          evidence=f"宽 {w:.2f} 来自主视图内环，深 {depth:.2f} 来自断面图槽底"))
    return out, notes


def axial_holes(sheet: Sheet, view: Optional[View]
                ) -> Tuple[List[Tuple[float, float, float]], List[str]]:
    """端面视图里「绕中心均布的小圆」→ 轴向孔：[(分布圆半径, 角度°, 孔径)]。

    回转体只靠主视图 revolve 时，端面（左视图）里的螺栓孔会被整组丢掉
    （缺陷 3：法兰 6×Φ11 一个没建，备注里也不提）。这里只认**一眼能认的**：
    端面视图里 ≥2 个同半径、不在圆心、半径远小于外圆的小圆；凑不齐就当没有，不猜。
    """
    from . import loops as LP

    notes: List[str] = []
    if view is None:
        return [], ["没有端面视图，轴向孔定位不了 → 未建"]
    ol = LP.outline(sheet.geometry(view))
    if ol.outer is None:
        return [], ["端面视图外形没抽出来，轴向孔未建"]
    cx = (ol.outer.bbox[0] + ol.outer.bbox[2]) / 2
    cy = (ol.outer.bbox[1] + ol.outer.bbox[3]) / 2
    R = 0.5 * max(ol.outer.width, ol.outer.height)

    rings: List[Tuple[float, float, float]] = []        # (距中心, 角度, 孔径)
    for lp in ol.holes:
        c = _circle_of(lp)
        if c is None:
            continue
        if c[2] <= 0 or c[2] > 0.25 * R:      # 大的同心圆是止口/台阶，不是螺栓孔
            continue
        d = math.hypot(c[0] - cx, c[1] - cy)
        if d <= c[2]:                          # 圆心就在轴线上：中心孔，不是分布圆
            continue
        rings.append((d, math.degrees(math.atan2(c[1] - cy, c[0] - cx)), 2 * c[2]))
    if len(rings) < 2:
        if rings:
            notes.append(f"端面视图只找到 {len(rings)} 个小圆孔，凑不出一圈，轴向孔未建")
        return [], notes

    rings.sort()
    groups: List[List[Tuple[float, float, float]]] = []
    for r in rings:
        if groups and abs(r[0] - groups[-1][-1][0]) <= 0.04 * max(groups[-1][-1][0], 1e-9):
            groups[-1].append(r)
        else:
            groups.append([r])
    group = max(groups, key=len)
    if len(group) < 2:
        return [], notes
    rb = statistics.median([r[0] for r in group])
    dia = statistics.median([r[2] for r in group])
    if dia <= 0 or rb <= dia:
        return [], notes

    out: List[Tuple[float, float, float]] = []
    for _d, ang, _dia in sorted(group, key=lambda t: t[1] % 360):
        a360 = ang % 360.0
        if a360 > 360.0 - 1e-6:                  # atan2(−0.0, r) → 359.9999999，归一成 0
            a360 = 0.0
        if any(abs(((a360 - a + 180.0) % 360.0) - 180.0) < 3.0 for _, a, _ in out):
            continue                            # 同一个孔读到两次（内外圈）
        out.append((rb, a360, dia))
    notes.append(f"端面视图 {len(out)} 个均布小圆 → 轴向通孔 Φ{dia:.1f}，"
                 f"分布圆 Φ{2 * rb:.1f}（{view.name}）")
    return out, notes


def revolve_plan(prof: Sequence[Sequence[float]], title: str, *,
                 notes: Optional[Sequence[str]] = None, body: str = "b1",
                 keyways: Sequence[Keyway] = (),
                 holes: Sequence[Tuple[float, float, float]] = (),
                 mention_keyway: bool = True) -> Plan3D:
    """半剖母线 → profile + revolve；键槽 → box + 两端圆柱（圆头）逐个 subtract。

    holes：轴向孔 [(分布圆半径, 角度°, 孔径)] —— 端面视图上的螺栓孔，沿轴线打通。
    """
    if len(prof) < 3:
        raise ToPlanError("母线点数不足 3")
    length = max(p[0] for p in prof)
    notes = list(notes or [])
    steps = [
        Step3D(op="profile", body="p1", points=[list(p) for p in prof], closed=True),
        Step3D(op="revolve", body=body, ref="p1", axis=[[0, 0], [length, 0]], angle=360),
    ]
    for i, kw in enumerate(keyways, 1):
        z0 = round(kw.radius - kw.depth, 4)
        hh = round(kw.depth + 1.0, 4)                # 高出表面 1，切干净
        w2 = kw.width / 2
        if kw.u1 - kw.u0 > kw.width + 0.2:           # 圆头键槽：中段 box + 两端圆柱
            steps.append(Step3D(op="box", body=f"k{i}",
                                corner=[round(kw.u0 + w2, 4), round(-w2, 4), z0],
                                size=[round(kw.u1 - kw.u0 - kw.width, 4),
                                      round(kw.width, 4), hh]))
            steps.append(Step3D(op="boolean", how="subtract", target=body, tool=f"k{i}"))
            for j, uc in enumerate((kw.u0 + w2, kw.u1 - w2), 1):
                steps.append(Step3D(op="cylinder", body=f"k{i}e{j}",
                                    corner=[round(uc, 4), 0.0, z0],
                                    radius=round(w2, 4), height=hh))
                steps.append(Step3D(op="boolean", how="subtract", target=body, tool=f"k{i}e{j}"))
        else:                                        # 短槽：整段 box 近似
            steps.append(Step3D(op="box", body=f"k{i}",
                                corner=[round(kw.u0, 4), round(-w2, 4), z0],
                                size=[round(kw.u1 - kw.u0, 4), round(kw.width, 4), hh]))
            steps.append(Step3D(op="boolean", how="subtract", target=body, tool=f"k{i}"))
        notes.append(f"键槽 #{i}：宽 {kw.width:.1f}×长 {kw.u1 - kw.u0:.1f}×深 {kw.depth:.1f}"
                     f"（{kw.evidence}；开在 +Z 顶面）")
    # 轴向孔：沿回转轴打通（圆柱先转 UCS 到世界 X，命令行 CYLINDER 只认当前 Z 轴）
    for i, (rb, ang, dia) in enumerate(holes, 1):
        a = math.radians(ang)
        steps.append(Step3D(op="cylinder", body=f"ah{i}",
                            corner=[-1.0, round(rb * math.cos(a), 4),
                                    round(rb * math.sin(a), 4)],
                            radius=round(dia / 2, 4),
                            height=round(length + 2, 4), axis="x"))
        steps.append(Step3D(op="boolean", how="subtract", target=body, tool=f"ah{i}"))
    # 还缺什么就写什么，不再一刀切「键槽、倒角、螺纹未建」
    missing: List[str] = []
    if mention_keyway and not keyways:
        missing.append("键槽")
    chamfered = (len(prof) >= 4 and abs(prof[1][0]) < 1e-9
                 and prof[1][1] < prof[2][1] - 1e-6)
    if not chamfered:
        missing.append("倒角")
    if missing:
        notes.append("、".join(missing) + "未建（命令行不可靠 → 人工补）")
    plan = Plan3D(
        title=title,
        category="回转体",
        summary=f"半剖轮廓 REVOLVE 360°，总长 {length:.1f}、最大直径 "
                f"{2 * max(p[1] for p in prof):.1f}"
                + (f" + {len(keyways)} 个键槽" if keyways else "")
                + (f" + {len(holes)} 个通孔" if holes else ""),
        layers=[{"name": "OUTLINE", "color": 7}],
        steps=steps,
        notes=notes,
    )
    return plan


def plate_thickness(sheet: Sheet, tol: float = 0.03) -> Tuple[Optional[float], str]:
    """板厚从**左视图里与俯视图等宽的那条横带**取（宽相等）。

    支座实测：俯视图外形高 224.9，左视图里有个 225×22 的块 → 225 对上，
    22 就是板厚（图上那个「22」标注也是这么标的）。找不到就回 None。
    """
    from . import loops as LP

    top = sheet.view("top")
    left = sheet.view("left")
    if top is None or left is None:
        return (None, "缺俯视图或左视图，板厚定不了")
    ol_top = LP.outline(sheet.geometry(top))
    if ol_top.outer is None:
        return (None, "俯视图没抽出外轮廓，板厚定不了")
    ol_left = LP.outline(sheet.geometry(left))
    refs = [ol_top.outer.height, ol_top.outer.width]

    best: Optional[Tuple[float, float, str]] = None
    cands = [("外轮廓", ol_left.outer)] if ol_left.outer else []
    cands += [("孔", h) for h in ol_left.holes] + [("块", i) for i in ol_left.islands]
    for kind, lp in cands:
        w, h = lp.width, lp.height
        if w <= h:                       # 只找「横带」：宽明显大于高
            continue
        for ref in refs:
            if ref > 1e-9 and abs(w - ref) / max(w, ref) <= tol:
                if best is None or h < best[0]:
                    best = (h, w, f"左视图{kind} {w:.1f}×{h:.1f}，宽对上俯视图的 {ref:.1f}"
                                   f"（宽相等）→ 板厚 {h:.1f}")
    if best is None:
        return (None, "左视图里没找到与俯视图等宽的横带，板厚定不了")
    return (best[0], best[2])


def _circle_of(loop) -> Optional[Tuple[float, float, float]]:
    """环如果是近圆，返回 (圆心x, 圆心y, 半径)。"""
    r = loop.radius
    if r is None:
        return None
    c = loop.centroid()
    return (c[0], c[1], r)


def plate_plan(outer_points: Sequence[Sequence[float]], thickness: float,
               holes: Sequence[Tuple[float, float, float]], title: str, *,
               counterbores: Sequence[Tuple[float, float, float, float]] = (),
               notes: Optional[Sequence[str]] = None) -> Plan3D:
    """板类：外形 extrude + 通孔 subtract + 沉孔浅挖。

    holes: [(圆心x, 圆心y, 半径)] 通孔（圆柱上下各多探 1，保证穿透）；
    counterbores: [(圆心x, 圆心y, 半径, 深度)] 沉孔（从顶面往下挖 depth）。
    坐标会平移成以 (0,0) 为左下角，Z 从 0 到 thickness。
    """
    if len(outer_points) < 3:
        raise ToPlanError("外轮廓点数不足 3")
    if thickness <= 0:
        raise ToPlanError("板厚必须 > 0")

    xs = [p[0] for p in outer_points]
    ys = [p[1] for p in outer_points]
    ox, oy = min(xs), min(ys)
    prof = [[round(p[0] - ox, 4), round(p[1] - oy, 4)] for p in outer_points]

    steps: List[Step3D] = [
        Step3D(op="profile", body="p1", points=prof, closed=True),
        Step3D(op="extrude", body="b1", ref="p1", height=round(thickness, 4)),
    ]
    notes = list(notes or [])
    for i, (cx, cy, r) in enumerate(holes, 1):
        steps.append(Step3D(op="cylinder", body=f"h{i}",
                            corner=[round(cx - ox, 4), round(cy - oy, 4), -1.0],
                            radius=round(r, 4), height=round(thickness + 2, 4)))
        steps.append(Step3D(op="boolean", how="subtract", target="b1", tool=f"h{i}"))
    for i, (cx, cy, r, depth) in enumerate(counterbores, 1):
        if depth <= 0 or depth >= thickness:
            notes.append(f"沉孔 #{i} 深度 {depth} 不合理（板厚 {thickness}），已跳过")
            continue
        z0 = round(thickness - depth - 0.5, 4)
        steps.append(Step3D(op="cylinder", body=f"c{i}",
                            corner=[round(cx - ox, 4), round(cy - oy, 4), z0],
                            radius=round(r, 4), height=round(depth + 1.0, 4)))
        steps.append(Step3D(op="boolean", how="subtract", target="b1", tool=f"c{i}"))

    return Plan3D(
        title=title,
        category="板类",
        summary=f"外形拉伸 {thickness:g} 厚 + {len(holes)} 个通孔"
                + (f" + {len(counterbores)} 个沉孔" if counterbores else ""),
        layers=[{"name": "OUTLINE", "color": 7}],
        steps=steps,
        notes=notes,
    )


def plate_measure(outer_points: Sequence[Sequence[float]], thickness: float) -> dict:
    xs = [p[0] for p in outer_points]
    ys = [p[1] for p in outer_points]
    return {"length": round(max(xs) - min(xs), 3),
            "width": round(max(ys) - min(ys), 3),
            "thickness": round(thickness, 3)}


def rounded_rect(w: float, h: float, r: float, seg: int = 6) -> List[List[float]]:
    """R 圆角矩形轮廓（逆时针，左下角 (0,0)；seg = 每个圆角的折线段数）。

    自动链的圆角来自 loops 抽出的真实环；这个函数给 demo/手造计划用，
    让「R12 未建」这种遗留不再出现。
    """
    import math

    if r <= 0:
        return [[0.0, 0.0], [w, 0.0], [w, h], [0.0, h]]
    r = min(r, w / 2, h / 2)
    pts: List[List[float]] = []
    for cx, cy, a0, a1 in ((w - r, r, -90.0, 0.0), (w - r, h - r, 0.0, 90.0),
                           (r, h - r, 90.0, 180.0), (r, r, 180.0, 270.0)):
        for k in range(seg + 1):
            a = math.radians(a0 + (a1 - a0) * k / seg)
            pts.append([round(cx + r * math.cos(a), 4), round(cy + r * math.sin(a), 4)])
    return pts


@dataclass
class PlateFeatures:
    """从俯视图（+左视图）读出来的板特征。**不含深度值**——深度要靠读图，不在这里猜。"""
    outer_points: List[List[float]] = field(default_factory=list)
    outer_size: Tuple[float, float] = (0.0, 0.0)
    thickness: Optional[float] = None
    thickness_why: str = ""
    through: List[Tuple[float, float, float]] = field(default_factory=list)
    cbore_rings: List[Tuple[float, float, float]] = field(default_factory=list)
    notes: List[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {"outer_size": [round(v, 2) for v in self.outer_size],
                "thickness": None if self.thickness is None else round(self.thickness, 2),
                "thickness_why": self.thickness_why,
                "through": [[round(v, 2) for v in t] for t in self.through],
                "cbore_rings": [[round(v, 2) for v in t] for t in self.cbore_rings],
                "notes": self.notes}


def _concentric(inner, outer) -> bool:
    """小环的圆心是否落在外环圆内（同心判断）。"""
    o = _circle_of(outer)
    i = _circle_of(inner)
    if o is None or i is None:
        return False
    return abs(i[0] - o[0]) <= o[2] and abs(i[1] - o[1]) <= o[2]


def plate_features(sheet: Sheet, role: str = "top",
                   thickness: Optional[float] = None) -> PlateFeatures:
    """俯视图外形 + 孔（Φ22 沉孔套 Φ11 通孔 → 拆成两个）+ 板厚。"""
    from . import loops as LP

    pf = PlateFeatures()
    view = sheet.view(role)
    if view is None:
        pf.notes.append(f"没有「{role}」视图")
        return pf
    ol = LP.outline(sheet.geometry(view))
    if ol.outer is None:
        pf.notes.append("外轮廓没抽出来（视图可能是断线/虚线）")
        return pf

    xs = [p[0] for p in ol.outer.points]
    ys = [p[1] for p in ol.outer.points]
    ox, oy = min(xs), min(ys)
    pf.outer_points = [[round(p[0] - ox, 4), round(p[1] - oy, 4)] for p in ol.outer.points]
    pf.outer_size = (round(ol.outer.width, 3), round(ol.outer.height, 3))

    def shift(t):
        return (round(t[0] - ox, 4), round(t[1] - oy, 4), t[2])

    islands = [i for i in ol.islands if _circle_of(i) is not None]
    for h in ol.holes:
        c = _circle_of(h)
        if c is None:
            pf.notes.append(f"一个非圆的孔环没有处理（{h.width:.1f}×{h.height:.1f}）")
            continue
        inner = [_circle_of(i) for i in islands if _concentric(i, h)]
        inner = [ic for ic in inner if ic is not None]
        if inner:
            pf.through.append(shift(min(inner, key=lambda t: t[2])))   # 小的是通孔
            pf.cbore_rings.append(shift(c))                            # 大的是沉孔口
        else:
            pf.through.append(shift(c))

    if thickness is not None:
        pf.thickness = thickness
        pf.thickness_why = "命令行给定"
    else:
        pf.thickness, pf.thickness_why = plate_thickness(sheet)
    return pf


@dataclass
class HousingDims:
    """箱体件（底板 + 卧式凸台 + 内腔 + 主孔）的尺寸，逐项带出处。"""
    boss_dia: float = 0.0
    boss_len: float = 0.0
    cavity_dia: float = 0.0
    cavity_len: float = 0.0
    cavity_start: float = 0.0
    bore_dia: float = 0.0
    bore_mouth_dia: float = 0.0    # 孔口外圈（倒角边）：与主孔之差 → 孔口倒角 C
    height: float = 0.0
    height_candidates: List[float] = field(default_factory=list)
    axis_y: float = 0.0
    evidence: List[str] = field(default_factory=list)

    @property
    def axis_z(self) -> float:
        """轴心高度：凸台顶面 = 总高 → 轴心 = 总高 − 半径。"""
        return self.height - self.boss_dia / 2

    def to_dict(self) -> dict:
        return {"boss_dia": round(self.boss_dia, 2), "boss_len": round(self.boss_len, 2),
                "cavity_dia": round(self.cavity_dia, 2), "cavity_len": round(self.cavity_len, 2),
                "cavity_start": round(self.cavity_start, 2), "bore_dia": round(self.bore_dia, 2),
                "bore_mouth_dia": round(self.bore_mouth_dia, 2),
                "height": round(self.height, 2),
                "height_candidates": [round(v, 2) for v in self.height_candidates],
                "axis_y": round(self.axis_y, 2),
                "axis_z": round(self.axis_z, 2), "evidence": self.evidence}


def derive_housing(sheet: Sheet, texts: Sequence = (), text_h: float = 0.0,
                   height_hint: Optional[float] = None) -> HousingDims:
    """从三视图 + 图上文字推出箱体参数。每项都写清出处，读不到就留 0。"""
    from . import loops as LP
    import re

    dims = HousingDims()
    top = sheet.view("top")
    left = sheet.view("left")
    front = sheet.view("front")
    if top is None or left is None or front is None:
        dims.evidence.append("三视图不全，推不出箱体参数")
        return dims

    # 底板外形 → 深度方向（Y）与长度方向（X）
    ol_top = LP.outline(sheet.geometry(top))
    if ol_top.outer is not None:
        dims.axis_y = ol_top.outer.height / 2
        dims.evidence.append(f"Y 向中线 {dims.axis_y:.1f}（俯视图外形高 {ol_top.outer.height:.1f} 的一半）")

    # 左视图：最大圆 = 凸台外径；**大圆里的岛** = 主孔（孔口那圈是倒角，不能当孔径）
    ol_left = LP.outline(sheet.geometry(left))
    circles = []
    for lp in ([ol_left.outer] if ol_left.outer else []) + ol_left.holes + ol_left.islands:
        c = _circle_of(lp)
        if c is not None:
            circles.append((2 * c[2], lp))
    if circles:
        circles.sort(key=lambda t: -t[0])
        dims.boss_dia = circles[0][0]
        dims.evidence.append(f"凸台 Φ{dims.boss_dia:.1f}（左视图最大圆）")
        for dia, lp in circles[1:]:
            # 主孔取「孔里的岛」：外圈那个是倒角边（实测 Φ93.9 vs 真实 Φ90）
            if any(lp is i for i in ol_left.islands):
                dims.bore_dia = dia
                dims.evidence.append(f"主孔 Φ{dia:.1f}（左视图大圆里的岛，孔口外圈是倒角不算）")
                break
        if not dims.bore_dia and len(circles) > 1:
            dims.bore_dia = circles[1][0]
            dims.evidence.append(f"主孔 Φ{dims.bore_dia:.1f}（左视图次大圆，未找到更小的岛）")
        # 孔口外圈（倒角边）：与主孔同心的最小更大孔环 → C = (口 − 孔)/2
        if dims.bore_dia:
            bore_c = None
            for dia, lp in circles:
                if any(lp is i for i in ol_left.islands) and abs(dia - dims.bore_dia) < 1e-6:
                    bore_c = lp.centroid()
                    break
            mouths = []
            for dia, lp in circles:
                if not any(lp is h for h in ol_left.holes):
                    continue
                if not (dims.bore_dia + 0.5 < dia < dims.boss_dia - 0.5):
                    continue
                if bore_c is not None:
                    mc = lp.centroid()
                    if math.dist(mc, bore_c) > 1.0:
                        continue
                mouths.append(dia)
            if mouths:
                dims.bore_mouth_dia = min(mouths)
                dims.evidence.append(
                    f"孔口 Φ{dims.bore_mouth_dia:.1f}（主孔外圈）→ 孔口倒角 "
                    f"C{(dims.bore_mouth_dia - dims.bore_dia) / 2:.1f}")

    # 主视图：外形宽 = 凸台长；外形里的横向孔环 = 内腔（长与起点）
    ol_front = LP.outline(sheet.geometry(front))
    if ol_front.outer is not None:
        dims.boss_len = ol_front.outer.width
        dims.evidence.append(f"凸台长 {dims.boss_len:.1f}（主视图外形宽）")
        best = None
        for h in ol_front.holes:
            if h.width > h.height * 2:
                if best is None or h.abs_area > best.abs_area:
                    best = h
        if best is not None:
            dims.cavity_len = best.width
            b0 = ol_front.outer.bbox
            hb = best.bbox
            dims.cavity_start = hb[0] - b0[0]
            dims.evidence.append(f"内腔长 {dims.cavity_len:.1f}、起点距端面 {dims.cavity_start:.1f}"
                                 "（主视图外形里的横向孔环）")

    # 图上的 Φ 文字：内腔直径 = 比主孔大、比凸台小，**且文字标在主视图里**的那个
    # （Φ116 写在主视图内腔里；Φ118 是左视图那边的螺栓分布圆，不能当内腔）
    specs = []
    fx0, fy0, fx1, fy1 = front.bbox
    for t in texts:
        txt = getattr(t, "text", "")
        for m in re.finditer(r"[Φφ]\s*(\d+(?:\.\d+)?)", txt):
            v = float(m.group(1))
            box = getattr(t, "box", None)
            inside = False
            if box:
                cx, cy = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
                inside = fx0 <= cx <= fx1 and fy0 <= cy <= fy1
            if v > 0:
                specs.append((v, inside))
    if dims.boss_dia and dims.bore_dia:
        mids_in = [v for v, ins in specs if ins and dims.bore_dia < v < dims.boss_dia]
        mids = mids_in or [v for v, _ins in specs if dims.bore_dia < v < dims.boss_dia]
        if mids:
            dims.cavity_dia = min(mids, key=lambda v: abs(v - dims.boss_dia))
            dims.evidence.append(f"内腔 Φ{dims.cavity_dia:.1f}"
                                 f"（图上文字里介于主孔与凸台之间的 Φ 值"
                                 f"{'，且标在主视图内' if mids_in else ''}）")

    # 总高：命令行 > 排除法（把已经用作长度/宽度/内腔/孔径的值排掉，剩下的最大合理值）
    if height_hint:
        dims.height = height_hint
        dims.evidence.append(f"总高 {dims.height:.1f}（命令行）")
    else:
        used = [dims.boss_dia, dims.bore_dia, dims.boss_len,
                dims.cavity_dia, dims.cavity_len]
        if ol_top.outer is not None:
            used += [ol_top.outer.width, ol_top.outer.height]
        if ol_left.outer is not None:
            used += [ol_left.outer.width, ol_left.outer.height]
        used = [u for u in used if u > 0]

        def is_used(v: float) -> bool:
            # 容差要小：140 与实测凸台直径 137.9 差 1.5%，用 2% 会把「总高 140」误判成已用
            return any(abs(v - u) / max(u, 1e-9) <= 0.005 for u in used)

        cand = []
        for t in texts:
            s = getattr(t, "text", "").strip()
            if not re.fullmatch(r"\d+(?:\.\d+)?", s):
                continue
            v = float(s)
            if dims.boss_dia and dims.boss_dia * 0.9 <= v <= 3 * dims.boss_dia and not is_used(v):
                cand.append(v)
        dims.height_candidates = sorted(set(cand))
        if len(dims.height_candidates) == 1:
            dims.height = dims.height_candidates[0]
            dims.evidence.append(f"总高 {dims.height:.1f}（图上数字里排掉长度/宽度/内腔后只剩这一个）")
        elif dims.height_candidates:
            # 不叫人给：总高是「零件最大的未用尺寸」，取候选里最大的那个
            # （支座实测：候选 132/140 → 取 140，与图纸标注、与验收尺寸一致）
            dims.height = max(dims.height_candidates)
            dims.evidence.append(
                f"总高 {dims.height:.1f}（图上候选 "
                + " / ".join(f"{v:g}" for v in dims.height_candidates)
                + f"，取最大；要覆盖用 --height）")
    return dims


@dataclass
class TappedHoles:
    """凸台端面上的螺孔底孔组：左视图小圆（位置/直径）+ 文字（数量/深度）。"""
    offsets: List[Tuple[float, float, float]]   # (Δy, Δz, 底孔半径)，相对凸台轴心
    bolt_dia: float                             # 分布圆直径
    faces: int                                  # 1 或 2 个端面
    depth: float                                # 钻孔深（↧ 大值）
    thread_size: float = 0.0                    # M8 → 8；没读到留 0
    evidence: List[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {"offsets": [[round(v, 2) for v in t] for t in self.offsets],
                "bolt_dia": round(self.bolt_dia, 2), "faces": self.faces,
                "depth": round(self.depth, 2), "thread_size": self.thread_size,
                "evidence": self.evidence}


def tapped_holes(sheet: Sheet, dims: HousingDims, texts: Sequence = (),
                 text_h: float = 0.0, depth_hint: Optional[float] = None
                 ) -> Tuple[Optional[TappedHoles], List[str]]:
    """左视图小圆 + 「8×M8 ↧20 / ↧22EQS」→ 端面孔组。深度读不到就不建（不猜）。

    位置/直径用**图上画出来的底孔圆**（支座实测 4×Φ6.94 在 Φ118 分布圆上，
    0°/90°/180°/270°）；数量与深度来自文字。n_文字 = 2×n_圆 → 两端面各一组。
    左视图横轴按 +Y 映射（对称分布不受镜像影响；不对称时以左视图为准）。
    """
    from . import loops as LP
    from . import dims as DM

    left = sheet.view("left")
    if left is None or dims.boss_dia <= 0:
        return None, []
    ol = LP.outline(sheet.geometry(left))
    cs = []
    for lp in ([ol.outer] if ol.outer else []) + ol.holes + ol.islands:
        c = _circle_of(lp)
        if c is not None:
            cs.append((2 * c[2], c, lp))
    if not cs:
        return None, []
    cs.sort(key=lambda t: -t[0])
    bc = cs[0][1]
    rb = dims.bore_dia / 2 if dims.bore_dia > 0 else 0.0
    small = []
    for d, c, lp in cs:
        if d > 0.2 * dims.boss_dia or not any(lp is h for h in ol.holes):
            continue
        rho = math.hypot(c[0] - bc[0], c[1] - bc[1])
        if rb + 1.0 < rho < dims.boss_dia / 2 - 1.0:
            small.append((d, c, rho))
    if len(small) < 2:
        return None, []
    rhos = [t[2] for t in small]
    bolt = 2 * sum(rhos) / len(rhos)
    if max(rhos) - min(rhos) > 1.0:
        return None, [f"左视图 {len(small)} 个小圆不在同一分布圆上（离散 "
                      f"{max(rhos) - min(rhos):.1f}），螺孔未建 → 人工确认"]
    d0 = small[0][0]
    specs = DM.thread_specs(texts, text_h) if texts and text_h > 0 else []
    ts = specs[0] if specs else None
    notes: List[str] = []
    faces = 1
    if ts and len(small) and ts.count % len(small) == 0 and ts.count // len(small) in (1, 2):
        faces = ts.count // len(small)
    elif ts and ts.count != len(small):
        notes.append(f"文字 {ts.count}×M{ts.size:g} 与左视图 {len(small)} 个小圆对不上，"
                     f"按单端面 {len(small)} 个建")
    depth = float(depth_hint) if depth_hint else (ts.drill_depth if ts else 0.0)
    if depth <= 0:
        return None, [f"左视图 {len(small)}×Φ{d0:.1f} 小圆在 Φ{bolt:.0f} 分布圆上"
                      f"（疑似螺孔底孔），深度没读到 → 未建；参数表给 \"tap_depth\""]
    ev = [f"{len(small)}×Φ{d0:.1f} 底孔（左视图实测）在 Φ{bolt:.1f} 分布圆上，"
          f"{faces} 个端面 × {len(small)}，钻深 {depth:g}"]
    if ts:
        ev.append(f"数量/深度来自「{ts.count}×M{ts.size:g}」标注（{ts.note}）")
        if ts.drill_dia > 0 and abs(d0 - ts.drill_dia) > 0.1 * ts.drill_dia:
            notes.append(f"图上底孔 Φ{d0:.1f} 与 M{ts.size:g} 底径表 {ts.drill_dia} 差较多，按图上画")
    return TappedHoles(offsets=[(round(c[0] - bc[0], 4), round(c[1] - bc[1], 4), round(d / 2, 4))
                                for d, c, _rho in small],
                       bolt_dia=round(bolt, 4), faces=faces, depth=depth,
                       thread_size=ts.size if ts else 0.0, evidence=ev), notes


def housing_plan(outer_points: Sequence[Sequence[float]], thickness: float,
                 holes: Sequence[Tuple[float, float, float]], dims: HousingDims, title: str, *,
                 counterbores: Sequence[Tuple[float, float, float, float]] = (),
                 notes: Optional[Sequence[str]] = None,
                 tapped: Optional[TappedHoles] = None,
                 bore_chamfer: float = 0.0) -> Plan3D:
    """底板 + 卧式凸台 + 内腔 + 主孔 + 端面螺孔底孔 + 孔口倒角。

    孔口倒角用「直角三角形轮廓 REVOLVE 成锥环再 SUBTRACT」——只用已实测的
    REVOLVE/SUBTRACT，不引入新命令。锥环 45° 斜边正好是 C 倒角面。
    """
    plan = plate_plan(outer_points, thickness, holes, title,
                      counterbores=counterbores, notes=notes)
    xs = [p[0] for p in outer_points]
    L = max(xs) - min(xs)
    x0 = -(dims.boss_len - L) / 2.0            # 凸台比底板长，两侧各出一段
    yc, zc = dims.axis_y, dims.axis_z

    steps = plan.steps
    # 先把孔处理完，再造凸台：布尔必须紧跟造体，且 union 之后孔已经在底板上
    steps.append(Step3D(op="cylinder", body="boss",
                        corner=[round(x0, 4), round(yc, 4), round(zc, 4)],
                        radius=round(dims.boss_dia / 2, 4),
                        height=round(dims.boss_len, 4), axis="x"))
    steps.append(Step3D(op="boolean", how="union", target="b1", tool="boss"))
    if dims.cavity_dia > 0 and dims.cavity_len > 0:
        steps.append(Step3D(op="cylinder", body="cav",
                            corner=[round(x0 + dims.cavity_start, 4), round(yc, 4), round(zc, 4)],
                            radius=round(dims.cavity_dia / 2, 4),
                            height=round(dims.cavity_len, 4), axis="x"))
        steps.append(Step3D(op="boolean", how="subtract", target="b1", tool="cav"))
    if dims.bore_dia > 0:
        steps.append(Step3D(op="cylinder", body="bore",
                            corner=[round(x0 - 1, 4), round(yc, 4), round(zc, 4)],
                            radius=round(dims.bore_dia / 2, 4),
                            height=round(dims.boss_len + 2, 4), axis="x"))
        steps.append(Step3D(op="boolean", how="subtract", target="b1", tool="bore"))
    # 端面螺孔底孔（只建底孔；螺纹牙型不建，按底孔表达）
    if tapped is not None and tapped.depth > 0:
        n = 0
        for face in range(tapped.faces):
            for dy, dz, r in tapped.offsets:
                n += 1
                cx0 = (x0 - 1.0) if face == 0 else (x0 + dims.boss_len - tapped.depth)
                steps.append(Step3D(op="cylinder", body=f"m{n}",
                                    corner=[round(cx0, 4), round(yc + dy, 4), round(zc + dz, 4)],
                                    radius=round(r, 4),
                                    height=round(tapped.depth + 1.0, 4), axis="x"))
                steps.append(Step3D(op="boolean", how="subtract", target="b1", tool=f"m{n}"))
        size = f"M{tapped.thread_size:g}" if tapped.thread_size else "螺孔"
        plan.notes.append(f"{n}×{size} 底孔 Φ{2 * tapped.offsets[0][2]:.1f}↧{tapped.depth:g}"
                          f"（{tapped.faces} 端面 × {len(tapped.offsets)}，分布圆 "
                          f"Φ{tapped.bolt_dia:.0f}；螺纹牙型按底孔表达，不建）")
        for e in tapped.evidence:
            plan.notes.append(f"螺孔：{e}")
    # 孔口倒角 C：两端各一个 45° 锥环（三角形回转） subtract
    if bore_chamfer > 0 and dims.bore_dia > 0:
        rb = dims.bore_dia / 2
        c = bore_chamfer
        xr = x0 + dims.boss_len
        for tag, tri, ax in (
                ("cl", [[x0 - 1, rb], [x0 - 1, rb + c + 1], [x0 + c, rb]],
                 [[x0 - 1, 0], [x0 + c, 0]]),
                ("cr", [[xr + 1, rb], [xr + 1, rb + c + 1], [xr - c, rb]],
                 [[xr - c, 0], [xr + 1, 0]])):
            steps.append(Step3D(op="profile", body=f"p_{tag}",
                                points=[[round(a, 4), round(b, 4)] for a, b in tri],
                                closed=True))
            steps.append(Step3D(op="revolve", body=tag, ref=f"p_{tag}",
                                axis=[[round(a, 4), round(b, 4)] for a, b in ax], angle=360))
            steps.append(Step3D(op="boolean", how="subtract", target="b1", tool=tag))
        plan.notes.append(f"孔口倒角 C{c:.1f}（两端，锥环回转切除；口 Φ{dims.bore_mouth_dia:.1f}"
                          f" − 孔 Φ{dims.bore_dia:.1f} 的一半）")
    plan.category = "箱体"
    ys = [p[1] for p in outer_points]
    plan.summary = (f"底板 {L:.0f}×{max(ys) - min(ys):.0f}×{thickness:g}"
                    f" + 凸台 Φ{dims.boss_dia:.0f}×{dims.boss_len:.0f}"
                    f" − 内腔 Φ{dims.cavity_dia:.0f}×{dims.cavity_len:.0f}"
                    f" − 主孔 Φ{dims.bore_dia:.0f}"
                    + (f" − {tapped.faces * len(tapped.offsets)}×底孔" if tapped else "")
                    + (f" − 孔口 C{bore_chamfer:.1f}" if bore_chamfer > 0 else ""))
    plan.title = title
    return plan


def measure(prof: Sequence[Sequence[float]]) -> dict:
    """母线体检：总长、最大直径、段数、y 最小值。"""
    us = [p[0] for p in prof]
    vs = [p[1] for p in prof]
    tol = max(1e-6, 1e-6 * (max(us) - min(us)))
    return {
        "length": round(max(us) - min(us), 3),
        "max_diameter": round(2 * max(vs), 3),
        "min_radius": round(min(vs), 3),
        "n_points": len(prof),
        "n_steps": sum(1 for i in range(1, len(prof))
                       if abs(prof[i][0] - prof[i - 1][0]) <= tol),
    }


def profile_svg(prof: Sequence[Sequence[float]], path: str,
                ring: Optional[Sequence[Tuple[float, float]]] = None,
                axis: Optional[Axis] = None, width: int = 900) -> str:
    """把母线画出来核对：母线镜像（实线）+ 原外形环（灰虚线）+ 轴线（绿）。"""
    import os

    pts = [(p[0], p[1]) for p in prof] + [(p[0], -p[1]) for p in prof]
    extra: List[Tuple[float, float]] = []
    if ring and axis:
        for x, y in ring:
            extra.append((y, x - axis.coord) if axis.kind == "v" else (x, y - axis.coord))
        if extra:
            # 母线是「环平移后的」坐标（起点在 0），环要跟着平移到同一个原点才叠得准
            shift = min(p[0] for p in extra) - prof[1][0] if len(prof) > 2 else 0.0
            extra = [(p[0] - shift, p[1]) for p in extra]
    allp = pts + extra
    u0 = min(p[0] for p in allp)
    u1 = max(p[0] for p in allp)
    vmax = max(abs(p[1]) for p in allp) or 1.0
    pad = 0.05 * max(u1 - u0, 2 * vmax)
    k = width / (u1 - u0 + 2 * pad)
    height = (2 * vmax + 2 * pad) * k + 30

    def pt(p: Tuple[float, float]) -> Tuple[float, float]:
        return ((p[0] - u0 + pad) * k, (vmax + pad - p[1]) * k + 15)

    def poly(points, color, wid, dash="") -> str:
        d = " ".join(f"{'M' if i == 0 else 'L'}{pt(p)[0]:.1f},{pt(p)[1]:.1f}"
                     for i, p in enumerate(points))
        dd = f' stroke-dasharray="{dash}"' if dash else ""
        return (f'<path d="{d}" fill="none" stroke="{color}" stroke-width="{wid}"'
                f'{dd} stroke-linejoin="round"/>')

    out = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height:.0f}" '
           f'viewBox="0 0 {width} {height:.0f}">',
           f'<rect width="100%" height="100%" fill="#fff"/>']
    y_axis = pt((0, 0))[1]
    out.append(f'<line x1="0" y1="{y_axis:.1f}" x2="{width}" y2="{y_axis:.1f}" '
               f'stroke="#2e7d32" stroke-width="1" stroke-dasharray="12 4 3 4"/>')
    if extra:
        out.append(poly(extra, "#b0b0b0", 1.0, "5 4"))
    out.append(poly([(p[0], p[1]) for p in prof], "#1565c0", 2.0))          # 轴上半个剖面
    out.append(poly([(p[0], -p[1]) for p in prof], "#90caf9", 1.2))         # 镜像（看得更直观）
    out.append(f'<text x="12" y="22" font-size="15" fill="#1565c0" '
               f'font-family="sans-serif">母线 {measure(prof)["n_points"]} 点 · '
               f'总长 {measure(prof)["length"]:.1f} · Φ{measure(prof)["max_diameter"]:.1f}</text>')
    out.append("</svg>")
    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(out))
    return path
