# -*- coding: utf-8 -*-
"""环抽取：把视图里的一堆线段拼成「外轮廓环 + 内孔环」。

`views.py` 只回答「哪块是主/俯/左」，这一步回答「这块轮廓到底是什么形状」——
`EXTRUDE` / `REVOLVE` 要的是**闭合环**，不是包围盒。

做法（平面图 + 半包边遍历，纯几何，不上模型）：

1. 端点按 `join_tol` 吸附成图顶点（网格量化 + 邻格查找）；
2. 求线段两两交点、以及「端点落在另一条线上」的 T 接点，在该处把线段打断；
3. 建半包边：每条边两个方向，按顶点处极角排序，沿「左转下一条」遍历；
4. 遍历出来的每个面用鞋带公式求有向面积；
5. 按包含关系排成森林（深度奇偶：偶＝可造体的外形，奇＝它的孔，孔里的岛又是下一级外形）；
6. `outline()` 再把这些面**并**成一个整体外形——图纸里的内部线条（肋、台阶、剖切轮廓）
   会把一个视图切成好几块面，建模要的是一整块（共享边抵消，剩下的边链成环）。

剖面线（45° 短线）会织出一堆碎面，所以**默认先滤掉**（规则与 `views.py` 数剖面线条数用的
是同一套 `hatch_mask`）。轮廓环的坐标单位与输入 DXF 一致，不猜比例。

CLI:
    python -m img3d.cli3d loops out\\pdf还原\\支座-还原.dxf --role top --svg 环.svg
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Tuple

Seg = Tuple[float, float, float, float, int]      # x0, y0, x1, y1, 图元序号
Pt = Tuple[float, float]

# 剖面线规则（views.py 数条数、loops.py 做过滤，共用这一份）
HATCH_MAX_RATIO = 0.25      # 长度上限：占视图短边的比例
HATCH_ANGLE = 45.0          # 基准角
HATCH_ANGLE_TOL = 6.0       # 允许偏差（度）
# 面积过滤：小于「最大环面积」的这个比例就丢（文字/箭头/剖面碎面）
MIN_AREA_RATIO = 0.002
# 端点吸附：占线段包对角线的比例
JOIN_TOL_RATIO = 0.001


def hatch_mask(segments: Sequence[Seg], short: Optional[float] = None) -> List[bool]:
    """剖面线掩码：单段图元 + 长度 ≤ 短边 25% + 与 45° 相差 ≤6° + **不是圆/折线的延续**。

    「不是延续」这一条是必需的：如果一个圆是拆成一堆独立线段画的，它的每根弦都
    又短又斜、又是单段图元，只按前三条会被当剖面线切碎，圆就再也闭合不了。
    判别法：端点处如果只有两根线、且两根几乎共线（夹角 <20°），那就是沿着原方向的
    平滑延续（圆/多段线的中间点），不是剖面线的端点。
    """
    n = len(segments)
    if not n:
        return []
    per_entity: Dict[int, int] = {}
    for s in segments:
        per_entity[s[4]] = per_entity.get(s[4], 0) + 1
    if short is None:
        xs = [c for s in segments for c in (s[0], s[2])]
        ys = [c for s in segments for c in (s[1], s[3])]
        short = HATCH_MAX_RATIO * min(max(xs) - min(xs), max(ys) - min(ys))

    # 顶点 → 入射线段的方向角
    xs = [c for s in segments for c in (s[0], s[2])]
    ys = [c for s in segments for c in (s[1], s[3])]
    extent = max(max(xs) - min(xs), max(ys) - min(ys), 1.0)
    snap = _Snapper(1e-6 * extent)
    at: Dict[int, List[float]] = {}
    ends: List[Tuple[int, int]] = []
    for s in segments:
        u = snap.add(s[0], s[1])
        v = snap.add(s[2], s[3])
        ends.append((u, v))
        ang = math.atan2(s[3] - s[1], s[2] - s[0])
        at.setdefault(u, []).append(ang)
        at.setdefault(v, []).append(ang)

    def smooth_pass(vi: int) -> bool:
        """该顶点是不是「沿原方向穿过去」的中间点（度数 2 且近共线）。"""
        angs = at.get(vi, [])
        if len(angs) != 2:
            return False
        d = abs(angs[0] - angs[1]) % math.pi
        return min(d, math.pi - d) < math.radians(20.0)

    out = []
    for i, s in enumerate(segments):
        if per_entity.get(s[4], 0) != 1:
            out.append(False)
            continue
        L = math.hypot(s[2] - s[0], s[3] - s[1])
        if L < 1e-9 or L > short:
            out.append(False)
            continue
        ang = abs(math.degrees(math.atan2(s[3] - s[1], s[2] - s[0]))) % 180.0
        if not (abs(ang - HATCH_ANGLE) <= HATCH_ANGLE_TOL
                or abs(ang - (180.0 - HATCH_ANGLE)) <= HATCH_ANGLE_TOL):
            out.append(False)
            continue
        u, v = ends[i]
        out.append(not (smooth_pass(u) or smooth_pass(v)))
    return out


@dataclass
class Loop:
    """一个闭合环（首尾不重复）。area 为有向面积，正 = 逆时针。"""
    points: List[Pt]
    area: float

    @property
    def abs_area(self) -> float:
        return abs(self.area)

    @property
    def bbox(self) -> Tuple[float, float, float, float]:
        xs = [p[0] for p in self.points]
        ys = [p[1] for p in self.points]
        return (min(xs), min(ys), max(xs), max(ys))

    @property
    def width(self) -> float:
        b = self.bbox
        return b[2] - b[0]

    @property
    def height(self) -> float:
        b = self.bbox
        return b[3] - b[1]

    @property
    def perimeter(self) -> float:
        n = len(self.points)
        return sum(math.dist(self.points[i], self.points[(i + 1) % n]) for i in range(n))

    @property
    def circularity(self) -> float:
        """4πA/P²：正圆 = 1，方形 ≈ 0.79。"""
        p = self.perimeter
        return 4 * math.pi * self.abs_area / (p * p) if p > 1e-12 else 0.0

    @property
    def radius(self) -> Optional[float]:
        """按面积反推的等效半径（只对近圆的环有意义）。"""
        if self.circularity < 0.9:
            return None
        return math.sqrt(self.abs_area / math.pi)

    def centroid(self) -> Pt:
        a = self.area
        if abs(a) < 1e-12:
            xs = [p[0] for p in self.points]
            ys = [p[1] for p in self.points]
            return (sum(xs) / len(xs), sum(ys) / len(ys))
        cx = cy = 0.0
        n = len(self.points)
        for i in range(n):
            x0, y0 = self.points[i]
            x1, y1 = self.points[(i + 1) % n]
            cross = x0 * y1 - x1 * y0
            cx += (x0 + x1) * cross
            cy += (y0 + y1) * cross
        return (cx / (6 * a), cy / (6 * a))

    def interior_point(self) -> Pt:
        """环内部的一点（扫描线中点法，对凹多边形也稳）。"""
        y0, y1 = self.bbox[1], self.bbox[3]
        for frac in (0.5, 0.37, 0.63, 0.21, 0.79):
            y = y0 + (y1 - y0) * frac
            xs = _scanline(self.points, y)
            if len(xs) >= 2:
                return ((xs[0] + xs[1]) / 2.0, y)
        return self.centroid()

    def to_dict(self) -> Dict[str, object]:
        b = self.bbox
        d: Dict[str, object] = {
            "n_points": len(self.points),
            "area": round(self.abs_area, 2),
            "bbox": [round(v, 2) for v in b],
            "width": round(self.width, 2), "height": round(self.height, 2),
            "circularity": round(self.circularity, 3),
        }
        r = self.radius
        if r is not None:
            d["radius"] = round(r, 2)
            c = self.centroid()
            d["center"] = [round(c[0], 2), round(c[1], 2)]
        return d


@dataclass
class Profile:
    """一个可建模的轮廓面：外环 + 直接内孔。"""
    outer: Loop
    holes: List[Loop] = field(default_factory=list)

    @property
    def bbox(self):
        return self.outer.bbox

    def to_dict(self) -> Dict[str, object]:
        return {"outer": self.outer.to_dict(),
                "holes": [h.to_dict() for h in self.holes]}


@dataclass
class Outline:
    """合并后的整体轮廓：一个外环 + 它的孔 + 互不相连的其它块。"""
    outer: Optional[Loop]
    holes: List[Loop] = field(default_factory=list)
    islands: List[Loop] = field(default_factory=list)

    def to_dict(self) -> Dict[str, object]:
        d: Dict[str, object] = {"holes": [h.to_dict() for h in self.holes],
                                "n_islands": len(self.islands)}
        d["outer"] = self.outer.to_dict() if self.outer else None
        if self.islands:
            d["islands"] = [i.to_dict() for i in self.islands]
        return d


def merge(profiles_: Sequence[Profile]) -> List[Loop]:
    """把「轮廓面」并成一整体：共享边互相抵消，剩下的边链成环。

    图纸里的内部线条（肋、台阶、剖切轮廓）会把一个视图切成好几块面；
    建模要的是「一整块外形」，所以先并。并入规则：外环按逆时针、孔按顺时针，
    两者抵消后剩下的就是材料边界（逆时针＝外轮廓，顺时针＝孔）。
    """
    def key(p: Pt) -> Tuple[float, float]:
        return (round(p[0], 6), round(p[1], 6))

    live: Dict[Tuple[Tuple[float, float], Tuple[float, float]], None] = {}

    def add_cycle(points: Sequence[Pt], forward: bool = True) -> None:
        pts = list(points)
        n = len(pts)
        if not forward:
            pts = pts[::-1]
        for i in range(n):
            a, b = key(pts[i]), key(pts[(i + 1) % n])
            if a == b:
                continue
            if (b, a) in live:
                del live[(b, a)]
            else:
                live[(a, b)] = None

    for pr in profiles_:
        add_cycle(pr.outer.points, True)
        for h in pr.holes:
            add_cycle(h.points, False)

    nxt: Dict[Tuple[float, float], List[Tuple[float, float]]] = {}
    for a, b in live:
        nxt.setdefault(a, []).append(b)

    out: List[Loop] = []
    remaining = dict(live)
    while remaining:
        start = next(iter(remaining))
        cycle = [start[0]]
        cur = start
        guard = 0
        while True:
            a, b = cur
            remaining.pop(cur, None)
            cycle.append(b)
            cands = [c for c in nxt.get(b, []) if (b, c) in remaining]
            if not cands:
                break
            # 有多个去向时选「最靠左」的那条，避免在自接触点走错
            def turn(c: Tuple[float, float]) -> float:
                ux, uy = a[0] - b[0], a[1] - b[1]
                vx, vy = c[0] - b[0], c[1] - b[1]
                return math.degrees(math.atan2(ux * vy - uy * vx, ux * vx + uy * vy))
            cur = (b, max(cands, key=turn))
            guard += 1
            if guard > len(live) + 5:
                break
        if len(cycle) >= 4:
            pts = cycle[:-1] if cycle[0] == cycle[-1] else cycle
            out.append(Loop(points=pts, area=_shoelace(pts)))
    return out


def _simplify(points: Sequence[Pt], eps: float = 1e-6) -> List[Pt]:
    """去掉共线的多余顶点。合并时被打断的边会留下 180° 折点，不清掉
    生成的轮廓点数会虚高（CAD 里也不该建这种顶点）。"""
    pts = list(points)
    for _ in range(4):
        n = len(pts)
        if n <= 3:
            return pts
        keep: List[Pt] = []
        for i in range(n):
            a, b, c = pts[i - 1], pts[i], pts[(i + 1) % n]
            abx, aby = b[0] - a[0], b[1] - a[1]
            bcx, bcy = c[0] - b[0], c[1] - b[1]
            lab, lbc = math.hypot(abx, aby), math.hypot(bcx, bcy)
            if lab < 1e-12 or lbc < 1e-12:
                continue
            cross = (abx * bcy - aby * bcx) / (lab * lbc)
            dot = abx * bcx + aby * bcy
            if abs(cross) <= eps and dot > 0:          # 同向共线 → 中间点多余
                continue
            keep.append(b)
        if len(keep) == len(pts):
            return keep
        pts = keep
    return pts


def outline(segments: Sequence[Seg], tol: Optional[float] = None,
            drop_hatch: bool = True) -> Outline:
    """一步到位：线段 → 整体外轮廓（外环 + 孔）。"""
    profs = profiles(build(segments, tol=tol, drop_hatch=drop_hatch))
    loops = merge(profs)
    for l in loops:
        l.points = _simplify(l.points)
        l.area = _shoelace(l.points)
    outers = [l for l in loops if l.area > 0]
    holes = [l for l in loops if l.area < 0]
    out = Outline(outer=None)
    if not outers:
        return out
    outers.sort(key=lambda l: -l.abs_area)
    out.outer = outers[0]
    for h in holes:
        probe = h.interior_point()
        if _point_in_polygon(probe, out.outer.points):
            out.holes.append(h)
        else:
            out.islands.append(h)
    for l in outers[1:]:
        out.islands.append(l)
    out.holes.sort(key=lambda l: -l.abs_area)
    out.islands.sort(key=lambda l: -l.abs_area)
    return out


# ---------------------------------------------------------------- 顶点与打断
def _bbox_of(segments: Sequence[Seg]) -> Tuple[float, float, float, float]:
    xs = [c for s in segments for c in (s[0], s[2])]
    ys = [c for s in segments for c in (s[1], s[3])]
    return (min(xs), min(ys), max(xs), max(ys))


class _Snapper:
    """坐标 → 顶点号，`tol` 内视为同一个点。"""

    def __init__(self, tol: float):
        self.tol = max(tol, 1e-9)
        self.pts: List[Pt] = []
        self._grid: Dict[Tuple[int, int], List[int]] = {}

    def add(self, x: float, y: float) -> int:
        tol = self.tol
        gx, gy = int(math.floor(x / tol)), int(math.floor(y / tol))
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                for vi in self._grid.get((gx + dx, gy + dy), ()):
                    vx, vy = self.pts[vi]
                    if (vx - x) ** 2 + (vy - y) ** 2 <= tol * tol:
                        return vi
        vi = len(self.pts)
        self.pts.append((x, y))
        self._grid.setdefault((gx, gy), []).append(vi)
        return vi


def _cross(ax: float, ay: float, bx: float, by: float) -> float:
    return ax * by - ay * bx


def _cut_points(a: Seg, b: Seg, tol: float) -> Tuple[Optional[float], Optional[float]]:
    """两条线段的交点参数 (ta, tb)。相交才返回，端点相交/端点落线上也算。"""
    ax, ay, bx, by = a[0], a[1], a[2], a[3]
    cx, cy, dx, dy = b[0], b[1], b[2], b[3]
    rx, ry = bx - ax, by - ay
    sx, sy = dx - cx, dy - cy
    la, lb = math.hypot(rx, ry), math.hypot(sx, sy)
    if la < 1e-12 or lb < 1e-12:
        return (None, None)
    den = _cross(rx, ry, sx, sy)
    if abs(den) <= 1e-12 * la * lb:                 # 平行（含共线）：不算交点
        return (None, None)
    qx, qy = cx - ax, cy - ay
    ta = _cross(qx, qy, sx, sy) / den
    tb = _cross(qx, qy, rx, ry) / den
    ea, eb = tol / la, tol / lb
    if ta < -ea or ta > 1 + ea or tb < -eb or tb > 1 + eb:
        return (None, None)
    return (min(1.0, max(0.0, ta)), min(1.0, max(0.0, tb)))


def _graph(segments: Sequence[Seg], tol: float):
    """线段 → (顶点表, 去重后的边表)。边在交点/T 接点处被打断。"""
    snap = _Snapper(tol)
    n = len(segments)
    # 每条线段记 (参数 t, 坐标) 的断点，先放两端
    cuts: List[List[Tuple[float, Pt]]] = [[(0.0, (segments[i][0], segments[i][1])),
                                           (1.0, (segments[i][2], segments[i][3]))]
                                          for i in range(n)]

    # 空间网格：只跟邻近线段求交
    bx0, by0, bx1, by1 = _bbox_of(segments)
    cell = max(tol * 8, max(bx1 - bx0, by1 - by0) / 48.0, 1e-6)
    buckets: Dict[Tuple[int, int], List[int]] = {}
    for i, s in enumerate(segments):
        for gx in range(int(math.floor(min(s[0], s[2]) / cell)),
                        int(math.floor(max(s[0], s[2]) / cell)) + 1):
            for gy in range(int(math.floor(min(s[1], s[3]) / cell)),
                            int(math.floor(max(s[1], s[3]) / cell)) + 1):
                buckets.setdefault((gx, gy), []).append(i)

    seen: set = set()
    for idxs in buckets.values():
        for m in range(len(idxs)):
            for k in range(m + 1, len(idxs)):
                i, j = idxs[m], idxs[k]
                if i > j:
                    i, j = j, i
                if (i, j) in seen:
                    continue
                seen.add((i, j))
                ta, tb = _cut_points(segments[i], segments[j], tol)
                if ta is None or tb is None:
                    continue
                px = segments[i][0] + (segments[i][2] - segments[i][0]) * ta
                py = segments[i][1] + (segments[i][3] - segments[i][1]) * ta
                cuts[i].append((ta, (px, py)))
                cuts[j].append((tb, (px, py)))

    edges: set = set()
    for i, s in enumerate(segments):
        pts = sorted(cuts[i], key=lambda c: c[0])
        ids = [snap.add(x, y) for _t, (x, y) in pts]
        for k in range(len(ids) - 1):
            u, v = ids[k], ids[k + 1]
            if u != v:
                edges.add((u, v) if u < v else (v, u))
    return snap.pts, sorted(edges)


# ---------------------------------------------------------------- 面遍历
def _scanline(points: Sequence[Pt], y: float) -> List[float]:
    """水平线 y 与多边形的交点 x（升序）。"""
    xs: List[float] = []
    n = len(points)
    for i in range(n):
        x0, y0 = points[i]
        x1, y1 = points[(i + 1) % n]
        if (y0 <= y < y1) or (y1 <= y < y0):
            t = (y - y0) / (y1 - y0)
            xs.append(x0 + (x1 - x0) * t)
    xs.sort()
    return xs


def _point_in_polygon(pt: Pt, points: Sequence[Pt]) -> bool:
    x, y = pt
    inside = False
    n = len(points)
    for i in range(n):
        x0, y0 = points[i]
        x1, y1 = points[(i + 1) % n]
        if (y0 > y) != (y1 > y):
            t = (y - y0) / (y1 - y0)
            if x < x0 + (x1 - x0) * t:
                inside = not inside
    return inside


def _faces(verts: Sequence[Pt], edges: Sequence[Tuple[int, int]]) -> List[List[int]]:
    """平面图的面：每条边两个半包边，沿「左转的下一条」走到环。"""
    half: List[Tuple[int, int]] = []          # 半包边 (from, to)；twin = h^1
    for a, b in edges:
        half.append((a, b))
        half.append((b, a))

    around: Dict[int, List[Tuple[float, int]]] = {}
    for h, (u, v) in enumerate(half):
        ang = math.atan2(verts[v][1] - verts[u][1], verts[v][0] - verts[u][0])
        around.setdefault(u, []).append((ang, h))
    for v in around:
        around[v].sort()

    pos: Dict[int, int] = {}
    for v, lst in around.items():
        for i, (_ang, h) in enumerate(lst):
            pos[h] = i

    def nxt(h: int) -> int:
        # h: u→v；在 v 处找 twin（v→u）逆时针的前一条 = 顺时针的后一条
        twin = h ^ 1
        v = half[h][1]
        lst = around[v]
        i = pos[twin]
        return lst[(i - 1) % len(lst)][1]

    out: List[List[int]] = []
    seen: set = set()
    for h0 in range(len(half)):
        if h0 in seen:
            continue
        cycle: List[int] = []
        h = h0
        guard = 0
        while h not in seen:
            seen.add(h)
            cycle.append(h)
            h = nxt(h)
            guard += 1
            if guard > len(half) + 5:
                break
        if len(cycle) >= 3:
            out.append([half[x][0] for x in cycle])
    return out


def _shoelace(points: Sequence[Pt]) -> float:
    n = len(points)
    s = 0.0
    for i in range(n):
        x0, y0 = points[i]
        x1, y1 = points[(i + 1) % n]
        s += x0 * y1 - x1 * y0
    return s / 2.0


# ---------------------------------------------------------------- 对外接口
def build(segments: Sequence[Seg], tol: Optional[float] = None,
          drop_hatch: bool = True) -> List[Loop]:
    """把线段拼成环。坏环（面积≈0）自动丢弃。"""
    if not segments:
        return []
    bx0, by0, bx1, by1 = _bbox_of(segments)
    diag = math.hypot(bx1 - bx0, by1 - by0)
    tol = max(1e-9, JOIN_TOL_RATIO * diag) if tol is None else float(tol)

    keep = [i for i, is_h in enumerate(hatch_mask(segments)) if not (drop_hatch and is_h)]
    segs = [segments[i] for i in keep]
    if len(segs) < 3:
        return []

    verts, edges = _graph(segs, tol)
    loops: List[Loop] = []
    for cyc in _faces(verts, edges):
        pts = [verts[v] for v in cyc]
        a = _shoelace(pts)
        # 只留逆时针（正面积）的面：遍历规则把「面」留在半包边左侧，
        # 所以有界面一定是逆时针，直角的那份是外部（无界面），不要。
        if a <= 1e-9:
            continue
        loops.append(Loop(points=pts, area=a))
    return loops


def profiles(loops: Sequence[Loop], min_area: Optional[float] = None) -> List[Profile]:
    """把环排成「外轮廓 + 内孔」。孔里的岛会单独成为一个 Profile。"""
    if not loops:
        return []
    biggest = max(l.abs_area for l in loops)
    floor = max(1e-9, MIN_AREA_RATIO * biggest) if min_area is None else float(min_area)
    cand = [l for l in loops if l.abs_area >= floor]

    # 同一个环会被经过两次（两个方向各一次），按几何去重，保留逆时针那份
    cand.sort(key=lambda l: (-l.abs_area, -l.area))
    uniq: List[Loop] = []
    for l in cand:
        c = l.centroid()
        dup = False
        for u in uniq:
            if abs(u.abs_area - l.abs_area) <= 0.01 * u.abs_area:
                uc = u.centroid()
                if math.dist(c, uc) <= 0.02 * math.sqrt(max(u.abs_area, 1.0)):
                    dup = True
                    break
        if not dup:
            uniq.append(l)

    # 包含关系：每个环找到「包住它且最小」的环当父
    parent: Dict[int, Optional[int]] = {}
    for i, l in enumerate(uniq):
        probe = l.interior_point()
        best: Optional[int] = None
        for j, o in enumerate(uniq):
            if i == j or o.abs_area <= l.abs_area * 1.000001:
                continue
            if _point_in_polygon(probe, o.points):
                if best is None or o.abs_area < uniq[best].abs_area:
                    best = j
        parent[i] = best

    depth: Dict[int, int] = {}
    for i in parent:
        d, j = 0, parent[i]
        while j is not None:
            d += 1
            j = parent[j]
        depth[i] = d

    children: Dict[int, List[int]] = {}
    for i, p in parent.items():
        if p is not None:
            children.setdefault(p, []).append(i)

    # 嵌套深度：0 外轮廓 / 1 孔 / 2 孔里的岛（单独成体）/ 3 岛的孔 …
    # 偶数深度的环才是「可造体的实体」，奇数深度是它的孔。
    out: List[Profile] = []
    for i in parent:
        if depth[i] % 2 == 0:
            out.append(Profile(outer=uniq[i],
                               holes=[uniq[c] for c in sorted(children.get(i, []),
                                                              key=lambda c: -uniq[c].abs_area)]))
    out.sort(key=lambda pr: -pr.outer.abs_area)
    return out


def to_svg(ol: Outline, path: str, segments: Sequence[Seg] = (),
           faces: Sequence[Profile] = (), width: int = 1200) -> str:
    """画图核对：外轮廓蓝、孔红、孔里的岛橙，被丢掉的线段灰。"""
    import os

    pts: List[Pt] = []
    for l in ([ol.outer] if ol.outer else []) + ol.holes + ol.islands:
        pts.extend(l.points)
    if not pts:
        raise ValueError("没有环可画")
    bx0 = min(p[0] for p in pts)
    by0 = min(p[1] for p in pts)
    bx1 = max(p[0] for p in pts)
    by1 = max(p[1] for p in pts)
    pad = 0.04 * max(bx1 - bx0, by1 - by0)
    W, H = bx1 - bx0 + 2 * pad, by1 - by0 + 2 * pad
    k = width / W

    def pt(p: Pt) -> Tuple[float, float]:
        return ((p[0] - bx0 + pad) * k, (by1 - p[1] + pad) * k)

    def path_of(l: Optional[Loop]) -> str:
        if not l:
            return ""
        return " ".join(f"{'M' if i == 0 else 'L'}{pt(p)[0]:.1f},{pt(p)[1]:.1f}"
                        for i, p in enumerate(l.points)) + " Z"

    out = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{H * k:.0f}" '
           f'viewBox="0 0 {width} {H * k:.0f}">',
           f'<rect width="100%" height="100%" fill="#fff"/>']
    if segments:
        out.append('<g stroke="#e0e0e0" stroke-width="0.5" fill="none">')
        for s in segments:
            a, b = pt((s[0], s[1])), pt((s[2], s[3]))
            out.append(f'<line x1="{a[0]:.1f}" y1="{a[1]:.1f}" x2="{b[0]:.1f}" y2="{b[1]:.1f}"/>')
        out.append("</g>")
    for f in faces:                                   # 合并前的每个面（细线）
        out.append(f'<path d="{path_of(f.outer)}" fill="none" stroke="#b0bec5" '
                   f'stroke-width="0.7" stroke-dasharray="4 3"/>')
    for h in ol.holes:
        out.append(f'<path d="{path_of(h)}" fill="#ffcdd2" fill-opacity="0.55" '
                   f'stroke="#c62828" stroke-width="1.4"/>')
    for i in ol.islands:
        out.append(f'<path d="{path_of(i)}" fill="#ffe0b2" fill-opacity="0.55" '
                   f'stroke="#ef6c00" stroke-width="1.2"/>')
    if ol.outer:
        out.append(f'<path d="{path_of(ol.outer)}" fill="none" stroke="#1565c0" stroke-width="2"/>')
    out.append("</svg>")
    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(out))
    return path


def _loop_brief(l: Loop) -> str:
    r = l.radius
    return f"Φ{2 * r:.1f}" if r else f"{l.width:.1f}×{l.height:.1f}"


def report(path: str, view_name: str, ol: Outline, segments: Sequence[Seg],
           faces: Sequence[Profile] = ()) -> str:
    lines = [f"{path} · {view_name}：{len(segments)} 条线段 → {len(faces)} 个轮廓面"]
    o = ol.outer
    if o is None:
        lines.append("  ✗ 没有闭合轮廓（多半是虚线/开口线，或全部被当剖面线滤掉了）")
        return "\n".join(lines)
    b = o.bbox
    lines.append(f"  外轮廓 {o.width:.1f} × {o.height:.1f}  @({b[0]:.1f}, {b[1]:.1f})  "
                 f"面积 {o.abs_area:.0f}  点数 {len(o.points)}")
    if ol.holes:
        lines.append(f"  孔 {len(ol.holes)} 个：" +
                     "、".join(_loop_brief(h) for h in ol.holes))
    else:
        lines.append("  孔 无")
    if ol.islands:
        lines.append(f"  其它块 {len(ol.islands)} 个（孔里的岛＝下一个实体）：" +
                     "、".join(_loop_brief(i) for i in ol.islands[:8]) +
                     ("…" if len(ol.islands) > 8 else ""))
    return "\n".join(lines)
