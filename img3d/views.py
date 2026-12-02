# -*- coding: utf-8 -*-
"""视图识别：把 CAD 还原出的 DXF 按版面切成 主视图 / 俯视图 / 左视图。

**纯规则，不上模型**（TODO 第 1 项）。做法：

1. 只取「轮廓线」图层，把每种图元展开成线段；
2. 线段按「间隙 < tol」做并查集聚类（网格哈希加速），得到若干互不相连的图块；
3. 覆盖整幅图幅的图块＝图框（标题栏常与图框相连，一起剔除）；
4. 按三视图投影规则分配角色：
   - **长对正**：位于主视图下方且 x 向重合 → 俯视图；
   - **高平齐**：位于主视图右侧且 y 向重合 → 左视图；
   - 符合 GB 第一角（俯在下、左在右）优先；不符合时退回另一侧并显式记 notes；
5. 用「长对正 / 高平齐 / 宽相等」三个投影关系量化可信度，写进报告。

坐标单位与输入 DXF 一致（`pdfcad` 还原时用什么 scale，这里就是什么单位）；
比例校准是 TODO 第 3 项，本模块只做版面切分，不猜比例。

CLI:
    python -m img3d.cli3d views out\\pdf还原\\支座-还原.dxf [--svg 视图.svg] [--sweep]
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Tuple

LAYER_OUTLINE = "轮廓线"
LAYER_CENTER = "中心线"
LAYER_DIM = "标注"

ROLE_FRONT, ROLE_TOP, ROLE_LEFT, ROLE_OTHER = "front", "top", "left", "other"
ROLE_CN = {ROLE_FRONT: "主视图", ROLE_TOP: "俯视图", ROLE_LEFT: "左视图", ROLE_OTHER: "其他"}

# 聚类间隙（占图幅对角线的比例）与下限
TOL_RATIO = 0.03
TOL_MIN = 2.0
# 判定「图框」：图块包围盒覆盖整幅图的两向比例（还要求它套着别的图块）
FRAME_COVER = 0.92
# 投影关系容差（相对误差）
ALIGN_TOL = 0.15        # 最终校验：长对正/高平齐/宽相等差多少算不合格
DIM_MATCH_TOL = 0.30    # 配对时：两视图对应边差多少算「同一个投影尺寸」
# 剖面线判定：短线段长度上限（占视图短边的比例）与条数下限
HATCH_MAX_RATIO = 0.25
HATCH_MIN_COUNT = 10

Seg = Tuple[float, float, float, float, int]     # x0, y0, x1, y1, 图元序号
Box = Tuple[float, float, float, float]          # x0, y0, x1, y1


class ViewError(Exception):
    pass


# ---------------------------------------------------------------- 几何读取
def _segments_of(e, idx: int) -> List[Seg]:
    """一个 DXF 图元 → 若干线段（曲线按弦近似）。

    坐标一律 float()：ezdxf 的 get_points() 在装了 numpy 时会返回 numpy.float64，
    带进来的话 JSON 序列化会炸（numpy.bool_ 也一样）。
    """
    t = e.dxftype()
    if t == "LINE":
        s, d = e.dxf.start, e.dxf.end
        return [(float(s.x), float(s.y), float(d.x), float(d.y), idx)]
    if t == "LWPOLYLINE":
        pts = [(float(p[0]), float(p[1])) for p in e.get_points()]
        out = [(pts[i][0], pts[i][1], pts[i + 1][0], pts[i + 1][1], idx)
               for i in range(len(pts) - 1)]
        if getattr(e, "closed", False) and len(pts) > 2:
            out.append((pts[-1][0], pts[-1][1], pts[0][0], pts[0][1], idx))
        return out
    if t == "POLYLINE":
        pts = [(float(v.dxf.location.x), float(v.dxf.location.y)) for v in e.vertices]
        return [(pts[i][0], pts[i][1], pts[i + 1][0], pts[i + 1][1], idx)
                for i in range(len(pts) - 1)]
    if t in ("CIRCLE", "ARC"):
        c, r = e.dxf.center, abs(e.dxf.radius)
        cx, cy, r = float(c.x), float(c.y), float(r)
        a0, a1 = 0.0, 2 * math.pi
        if t == "ARC":
            a0, a1 = math.radians(e.dxf.start_angle), math.radians(e.dxf.end_angle)
            if a1 <= a0:
                a1 += 2 * math.pi
        n = 36
        pts = [(cx + r * math.cos(a0 + (a1 - a0) * i / n),
                cy + r * math.sin(a0 + (a1 - a0) * i / n)) for i in range(n + 1)]
        return [(pts[i][0], pts[i][1], pts[i + 1][0], pts[i + 1][1], idx)
                for i in range(len(pts) - 1)]
    return []


def read_dxf(path: str, layer: str = LAYER_OUTLINE) -> Tuple[Dict[str, List[Seg]], Box]:
    """读 DXF，按图层归拢线段。返回 ({图层: 线段}, 全图包围盒)。"""
    import ezdxf

    doc = ezdxf.readfile(path)
    per_layer: Dict[str, List[Seg]] = {}
    idx = 0
    for e in doc.modelspace():
        lay = e.dxf.layer
        segs = _segments_of(e, idx)
        if segs:
            per_layer.setdefault(lay, []).extend(segs)
            idx += 1
    if layer not in per_layer:
        have = "、".join(sorted(per_layer)) or "无"
        raise ViewError(f"{path} 里没有图层「{layer}」（现有：{have}）")
    segs = per_layer[layer]
    xs = [c for s in segs for c in (s[0], s[2])]
    ys = [c for s in segs for c in (s[1], s[3])]
    return per_layer, (min(xs), min(ys), max(xs), max(ys))


# ---------------------------------------------------------------- 聚类
def cluster(segs: Sequence[Seg], tol: float) -> List[List[int]]:
    """间隙小于 tol 的线段连成一簇（并查集 + 网格哈希）。"""
    n = len(segs)
    parent = list(range(n))

    def find(a: int) -> int:
        while parent[a] != a:
            parent[a] = parent[parent[a]]
            a = parent[a]
        return a

    def union(a: int, b: int) -> None:
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[rb] = ra

    cell = max(tol, 1e-6)
    grid: Dict[Tuple[int, int], List[int]] = {}
    for i, (x0, y0, x1, y1, _e) in enumerate(segs):
        gx0, gx1 = int(math.floor(min(x0, x1) / cell)), int(math.floor(max(x0, x1) / cell))
        gy0, gy1 = int(math.floor(min(y0, y1) / cell)), int(math.floor(max(y0, y1) / cell))
        for gx in range(gx0, gx1 + 1):
            for gy in range(gy0, gy1 + 1):
                grid.setdefault((gx, gy), []).append(i)

    def near(a: int, b: int) -> bool:
        ax0, ay0, ax1, ay1, _ = segs[a]
        bx0, by0, bx1, by1, _ = segs[b]
        if max(ax0, ax1) + tol < min(bx0, bx1) or max(bx0, bx1) + tol < min(ax0, ax1):
            return False
        if max(ay0, ay1) + tol < min(by0, by1) or max(by0, by1) + tol < min(ay0, ay1):
            return False
        return True

    for idxs in grid.values():
        for i in range(len(idxs)):
            for j in range(i + 1, len(idxs)):
                a, b = idxs[i], idxs[j]
                if find(a) != find(b) and near(a, b):
                    union(a, b)

    groups: Dict[int, List[int]] = {}
    for i in range(n):
        groups.setdefault(find(i), []).append(i)
    return list(groups.values())


def _bbox(segs: Sequence[Seg], idxs: Sequence[int]) -> Box:
    xs0 = [segs[i][0] for i in idxs] + [segs[i][2] for i in idxs]
    ys0 = [segs[i][1] for i in idxs] + [segs[i][3] for i in idxs]
    return (min(xs0), min(ys0), max(xs0), max(ys0))


def _area(b: Box) -> float:
    return max(0.0, b[2] - b[0]) * max(0.0, b[3] - b[1])


def _total_area(blobs: Sequence[Tuple[Box, List[int]]]) -> float:
    return sum(_area(b) for b, _ in blobs)


def _overlap(a0: float, a1: float, b0: float, b1: float) -> float:
    """两区间重合长度 ÷ 较短区间长度（0~1）。"""
    lo, hi = max(a0, b0), min(a1, b1)
    inter = max(0.0, hi - lo)
    short = min(a1 - a0, b1 - b0)
    return inter / short if short > 1e-9 else 0.0


def _ratio(a: float, b: float) -> float:
    m = max(abs(a), abs(b))
    return abs(a - b) / m if m > 1e-9 else 0.0


# ---------------------------------------------------------------- 视图模型
@dataclass
class View:
    role: str
    bbox: Box
    n_entities: int = 0
    n_segments: int = 0
    centerlines: int = 0
    centerline_axis: str = ""      # "h" 水平 / "v" 竖直 / "" 无
    hatch_lines: int = 0
    align_overlap: float = 0.0     # 与主视图的对齐重合度（俯/左视图才有）
    confidence: float = 0.0
    evidence: List[str] = field(default_factory=list)
    segments: List[int] = field(default_factory=list, repr=False)

    @property
    def name(self) -> str:
        return ROLE_CN.get(self.role, self.role)

    @property
    def width(self) -> float:
        return self.bbox[2] - self.bbox[0]

    @property
    def height(self) -> float:
        return self.bbox[3] - self.bbox[1]

    @property
    def is_section(self) -> bool:
        return self.hatch_lines >= HATCH_MIN_COUNT

    def to_dict(self) -> Dict[str, object]:
        return {
            "role": self.role, "name": self.name,
            "bbox": [round(v, 2) for v in self.bbox],
            "width": round(self.width, 2), "height": round(self.height, 2),
            "n_entities": self.n_entities, "n_segments": self.n_segments,
            "centerlines": self.centerlines, "centerline_axis": self.centerline_axis,
            "hatch_lines": self.hatch_lines, "is_section": self.is_section,
            "confidence": round(self.confidence, 2), "evidence": self.evidence,
        }


@dataclass
class Sheet:
    path: str = ""
    layer: str = LAYER_OUTLINE
    tol: float = 0.0
    bbox: Box = (0.0, 0.0, 0.0, 0.0)
    frame_bbox: Optional[Box] = None
    views: List[View] = field(default_factory=list)
    checks: List[Dict[str, object]] = field(default_factory=list)
    notes: List[str] = field(default_factory=list)
    stability: Dict[str, int] = field(default_factory=dict)
    segments: List[Seg] = field(default_factory=list, repr=False)
    centers: List[Seg] = field(default_factory=list, repr=False)   # 中心线图层（已按 scale 换算）

    def view(self, role: str) -> Optional[View]:
        for v in self.views:
            if v.role == role:
                return v
        return None

    def geometry(self, view: View) -> List[Seg]:
        """某个视图的线段本体（View.segments 存的是索引）。给 loops 用。"""
        return [self.segments[i] for i in view.segments]

    @property
    def complete(self) -> bool:
        """三视图是否齐全（主 + 俯 + 左）。"""
        return all(self.view(r) is not None for r in (ROLE_FRONT, ROLE_TOP, ROLE_LEFT))

    @property
    def part_hint(self) -> str:
        if self.complete:
            return "三视图齐全 → 按「板类/箱体」路线（外轮廓 extrude + 孔 subtract）"
        if self.view(ROLE_FRONT) and self.view(ROLE_FRONT).centerline_axis:
            return "只有主视图且有中心线 → 疑似「回转体」路线（半剖轮廓 revolve）"
        return "视图不全，需人工确认"

    def to_dict(self) -> Dict[str, object]:
        return {
            "path": self.path, "layer": self.layer, "tol": round(self.tol, 2),
            "bbox": [round(v, 2) for v in self.bbox],
            "frame_bbox": [round(v, 2) for v in self.frame_bbox] if self.frame_bbox else None,
            "complete": self.complete, "part_hint": self.part_hint,
            "views": [v.to_dict() for v in self.views],
            "checks": self.checks, "notes": self.notes, "stability": self.stability,
        }


# ---------------------------------------------------------------- 角色分配
def _pick_below(anchor: Box, cands: List[Tuple[Box, List[int]]], gap: float):
    """主视图下方的俯视图：x 向重合（长对正）+ **宽度一致**。

    宽度一致性不是多余的严格：输出轴那张图里，左侧的断面圆与轴身同一 y 带，
    只按位置会把它当成「主视图」、把轴身当成它的「左视图」，整张图错到底。
    """
    best, best_key = None, 0.0
    for box, idxs in cands:
        if box[3] > anchor[1] + gap:            # 不是整体位于下方
            continue
        ov = _overlap(anchor[0], anchor[2], box[0], box[2])
        if ov < 0.5:
            continue
        if _ratio(anchor[2] - anchor[0], box[2] - box[0]) > DIM_MATCH_TOL:
            continue                            # 长对正：两视图宽应相等
        key = ov + 0.001 * _area(box)
        if key > best_key:
            best, best_key = (box, idxs, ov, "below"), key
    return best


def _pick_right(anchor: Box, cands: List[Tuple[Box, List[int]]], gap: float):
    """主视图右侧的左视图：y 向重合（高平齐）+ **高度一致**。"""
    best, best_key = None, 0.0
    for box, idxs in cands:
        if box[0] < anchor[2] - gap:            # 不是整体位于右侧
            continue
        ov = _overlap(anchor[1], anchor[3], box[1], box[3])
        if ov < 0.5:
            continue
        if _ratio(anchor[3] - anchor[1], box[3] - box[1]) > DIM_MATCH_TOL:
            continue                            # 高平齐：两视图高应相等
        key = ov + 0.001 * _area(box)
        if key > best_key:
            best, best_key = (box, idxs, ov, "right"), key
    return best


def _mirror_below(anchor: Box, cands, gap):
    """主视图**上方**的候选：把 y 轴翻过来复用下方判定。"""
    flip = [((b[0], -b[3], b[2], -b[1]), i) for b, i in cands]
    m = _pick_below((anchor[0], -anchor[3], anchor[2], -anchor[1]), flip, gap)
    if not m:
        return None
    box, idxs, ov, _ = m
    return ((box[0], -box[3], box[2], -box[1]), idxs, ov, "above")


def _mirror_right(anchor: Box, cands, gap):
    """主视图**左侧**的候选：把 x 轴翻过来复用右侧判定。"""
    flip = [((-b[2], b[1], -b[0], b[3]), i) for b, i in cands]
    m = _pick_right((-anchor[2], anchor[1], -anchor[0], anchor[3]), flip, gap)
    if not m:
        return None
    box, idxs, ov, _ = m
    return ((-box[2], box[1], -box[0], box[3]), idxs, ov, "left")


def _score_anchor(anchor: Box, others: List[Tuple[Box, List[int]]], gap: float) -> float:
    """主视图候选得分：GB 第一角（俯在下、左在右）算满，第三角算一半。"""
    score = 0.0
    if _pick_below(anchor, others, gap):
        score += 2.0
    elif _mirror_below(anchor, others, gap):
        score += 1.0
    if _pick_right(anchor, others, gap):
        score += 2.0
    elif _mirror_right(anchor, others, gap):
        score += 1.0
    return score


# ---------------------------------------------------------------- 主流程
def recognize(path: str, layer: str = LAYER_OUTLINE, tol: Optional[float] = None,
              scale: float = 1.0, sweep: bool = False) -> Sheet:
    """识别一张还原图的三视图。scale 只用于把坐标换算成别的单位（默认原样）。"""
    per_layer, bbox = read_dxf(path, layer)
    segs = [(x0 * scale, y0 * scale, x1 * scale, y1 * scale, e)
            for x0, y0, x1, y1, e in per_layer[layer]]
    sheet = Sheet(path=path, layer=layer, bbox=tuple(v * scale for v in bbox), segments=segs)
    sheet.centers = [(x0 * scale, y0 * scale, x1 * scale, y1 * scale, e)
                     for x0, y0, x1, y1, e in per_layer.get(LAYER_CENTER, [])]
    diag = math.hypot(sheet.bbox[2] - sheet.bbox[0], sheet.bbox[3] - sheet.bbox[1])
    sheet.tol = max(TOL_MIN * scale, TOL_RATIO * diag) if tol is None else float(tol)

    if sweep:
        for pct in (0.01, 0.02, 0.03, 0.05):
            sheet.stability[f"{pct:.0%}"] = len(cluster(segs, max(TOL_MIN * scale, pct * diag)))

    groups = cluster(segs, sheet.tol)
    raw = [(_bbox(segs, g), g) for g in groups]

    # 1) 剔除图框：包围盒几乎覆盖整幅图，**且里面套着别的图块**。
    #    「套着别的图块」是必要条件：一张裁到图面、没有外框的单视图，它自己也覆盖
    #    100% 图幅，只有「没套住任何东西」才能把它和真图框区分开。
    content: List[Tuple[Box, List[int]]] = []
    span_x = max(1e-9, sheet.bbox[2] - sheet.bbox[0])
    span_y = max(1e-9, sheet.bbox[3] - sheet.bbox[1])
    for i, (box, g) in enumerate(raw):
        cover_x = (box[2] - box[0]) / span_x
        cover_y = (box[3] - box[1]) / span_y
        if cover_x >= FRAME_COVER and cover_y >= FRAME_COVER:
            encloses = any(
                b[0] >= box[0] - sheet.tol and b[1] >= box[1] - sheet.tol
                and b[2] <= box[2] + sheet.tol and b[3] <= box[3] + sheet.tol
                for j, (b, _) in enumerate(raw) if j != i)
            if encloses:
                sheet.frame_bbox = box
                sheet.notes.append(
                    f"剔除图框/标题栏图块（覆盖图幅 {cover_x:.0%}×{cover_y:.0%}，"
                    f"{len({segs[k][4] for k in g})} 个图元）")
                continue
        content.append((box, g))

    if not content:
        raise ViewError(f"{path}: 除了图框没有别的轮廓线，无法切分视图")

    # 去掉明显是文字/箭头碎片的小图块（面积 < 最大块的 0.2%）
    biggest = max(_area(b) for b, _ in content)
    tiny = [(b, g) for b, g in content if _area(b) < biggest * 0.002]
    content = [(b, g) for b, g in content if _area(b) >= biggest * 0.002]
    if tiny:
        sheet.notes.append(f"另有 {len(tiny)} 个面积过小的碎片图块（文字/箭头），已忽略")

    gap = sheet.tol

    # 2) 选主视图：能同时「下方有块 + 右侧有块」的那块优先，其次取最大块
    best, best_score = None, -1.0
    for i, (box, idxs) in enumerate(content):
        others = [c for j, c in enumerate(content) if j != i]
        score = _score_anchor(box, others, gap) + (0.5 if _area(box) >= biggest - 1e-9 else 0.0)
        if score > best_score:
            best, best_score = i, score
    front_box, front_idxs = content[best]
    others = [c for j, c in enumerate(content) if j != best]

    views: List[View] = []
    front = View(role=ROLE_FRONT, bbox=front_box, segments=front_idxs)
    used: set = set()

    top_hit = _pick_below(front_box, others, gap)
    if top_hit is None:
        top_hit = _mirror_below(front_box, others, gap)
        if top_hit is not None:
            sheet.notes.append("俯视图在主视图**上方**（GB 第一角俯视图应在下方，可能是第三角投影）")
    if top_hit is not None:
        views.append(View(role=ROLE_TOP, bbox=top_hit[0], segments=top_hit[1],
                          align_overlap=top_hit[2],
                          evidence=[f"位于主视图{'下方' if top_hit[3] == 'below' else '上方'}，"
                                    f"x 向重合 {top_hit[2]:.0%}（长对正）"]))
        used.add(id(top_hit[1]))
        top_view = views[-1]
    else:
        top_view = None

    left_hit = _pick_right(front_box, others, gap)
    if left_hit is None:
        left_hit = _mirror_right(front_box, others, gap)
        if left_hit is not None:
            sheet.notes.append("左视图在主视图**左侧**（GB 第一角在右侧，可能是右视图或第三角）")
    if left_hit is not None:
        views.append(View(role=ROLE_LEFT, bbox=left_hit[0], segments=left_hit[1],
                          align_overlap=left_hit[2],
                          evidence=[f"位于主视图{'右侧' if left_hit[3] == 'right' else '左侧'}，"
                                    f"y 向重合 {left_hit[2]:.0%}（高平齐）"]))
        used.add(id(left_hit[1]))
        left_view = views[-1]
    else:
        left_view = None

    rest = [c for c in others if id(c[1]) not in used]
    for box, idxs in sorted(rest, key=lambda c: -_area(c[0])):
        views.append(View(role=ROLE_OTHER, bbox=box, segments=idxs,
                          evidence=["不符合主/俯/左投影位置（断面图、局部详图或文字）"]))

    # 2') 落在某个视图方框里的「其他」块，其实是**被分簇切开的孔组**：
    #     孔离外轮廓远时（本例 ≈ 40 mm 纸上距离 > 3% 对角线的容差）会自成一簇，
    #     角色只好记成 other，俯视图就只剩外轮廓那几个孔（缺陷 2：10 个孔只建 3 个）。
    #     几何上「整块落在某个视图的方框内」就是它的内部特征，并回去即可——
    #     不动分簇阈值，长对正/高平齐的对齐断言也就不会被牵动。
    hosts = [v for v in views if v.role in (ROLE_FRONT, ROLE_TOP, ROLE_LEFT)]
    kept: List[View] = []
    absorbed = 0
    for v in views:
        if v.role != ROLE_OTHER or not hosts:
            kept.append(v)
            continue
        host = None
        for h in hosts:
            hb = h.bbox
            if (v.bbox[0] >= hb[0] - 1e-6 and v.bbox[1] >= hb[1] - 1e-6
                    and v.bbox[2] <= hb[2] + 1e-6 and v.bbox[3] <= hb[3] + 1e-6
                    and _area(v.bbox) <= 0.25 * max(_area(hb), 1e-9)):
                host = h
                break
        if host is None:
            kept.append(v)
            continue
        have = set(host.segments)
        host.segments = list(host.segments) + [i for i in v.segments if i not in have]
        absorbed += 1
    if absorbed:
        sheet.notes.append(f"{absorbed} 个自成一簇的孔组并回了所在视图"
                           "（孔离轮廓远，超出了视图分簇容差）")
    views = kept
    views.insert(0, front)

    # 3) 每个视图的背景信息：中心线、剖面线、图元数
    for v in views:
        _annotate(v, segs, sheet.centers)
        _judge(v)
    found = sum(1 for r in (ROLE_TOP, ROLE_LEFT) if any(v.role == r for v in views))
    front.confidence = 0.9 if found == 2 else 0.75 if found == 1 else 0.6
    front.evidence = [
        f"内容图块里面积最大（{_area(front_box) / max(1e-9, _total_area(content)):.0%}，"
        f"共 {len(content)} 块）" if _area(front_box) >= biggest - 1e-9 else "按投影配对得分最高",
        f"配对到 {found} 个投影视图（俯/左）",
    ]
    if found < 2:
        sheet.notes.append(f"主视图只配对到 {found} 个投影视图（应有俯+左两个）")

    sheet.views = views
    _checks(sheet, front, top_view, left_view)
    return sheet


def _annotate(v: View, segs: Sequence[Seg], centers: Sequence[Seg]) -> None:
    v.n_segments = len(v.segments)
    v.n_entities = len({segs[i][4] for i in v.segments})
    x0, y0, x1, y1 = v.bbox
    m = 0.02 * max(x1 - x0, y1 - y0)

    dirs: List[str] = []
    for s in centers:
        mx, my = (s[0] + s[2]) / 2, (s[1] + s[3]) / 2
        if x0 - m <= mx <= x1 + m and y0 - m <= my <= y1 + m:
            dx, dy = abs(s[2] - s[0]), abs(s[3] - s[1])
            dirs.append("h" if dx > dy else "v")
    v.centerlines = len(dirs)
    if dirs:
        v.centerline_axis = "h" if dirs.count("h") > dirs.count("v") else "v"

    # 剖面线：规则在 loops.hatch_mask 里，这里只数条数（一处规则两处用）
    from .loops import hatch_mask
    v.hatch_lines = sum(hatch_mask([segs[i] for i in v.segments],
                                   short=0.25 * min(v.width, v.height)))


def _judge(v: View) -> None:
    if v.role == ROLE_FRONT:
        v.confidence = 0.55          # 主视图是锚点，由子视图数量在 recognize 里再抬
    elif v.role in (ROLE_TOP, ROLE_LEFT):
        ov = v.align_overlap
        v.confidence = 0.9 if ov >= 0.95 else 0.8 if ov >= 0.8 else 0.65
    else:
        v.confidence = 0.3


def _checks(sheet: Sheet, front: View, top: Optional[View], left: Optional[View]) -> None:
    """长对正 / 高平齐 / 宽相等。"""
    def add(name: str, a: Optional[float], b: Optional[float], why: str) -> None:
        if a is None or b is None:
            sheet.checks.append({"name": name, "ok": None, "detail": "缺视图，无法校验"})
            return
        r = _ratio(a, b)
        sheet.checks.append({
            "name": name, "ok": r <= ALIGN_TOL,
            "a": round(a, 2), "b": round(b, 2), "ratio": round(r, 4),
            "detail": f"{why}：{a:.1f} vs {b:.1f}（差 {r:.1%}）",
        })

    add("长对正", front.width, top.width if top else None, "主视图宽 vs 俯视图宽")
    add("高平齐", front.height, left.height if left else None, "主视图高 vs 左视图高")
    add("宽相等", top.height if top else None, left.width if left else None, "俯视图高 vs 左视图宽")

    if front.is_section:
        sheet.notes.append(f"主视图含 {front.hatch_lines} 条剖面线 → 剖视表达："
                           "回转体按半剖轮廓 revolve，板类要按剖切位置取壁厚")
    if front.centerline_axis:
        ax = "水平" if front.centerline_axis == "h" else "竖直"
        if left is None and top is None:
            sheet.notes.append(f"主视图有{ax}向中心线（{front.centerlines} 段）且没有配对视图 "
                               "→ 疑似回转体轴线，按「半剖轮廓 + 轴线」走 revolve")
        else:
            sheet.notes.append(f"主视图有{ax}向中心线（{front.centerlines} 段）："
                               "主视图里的回转要素（孔/轴颈）轴线")


# ---------------------------------------------------------------- 输出
def _disp_w(s: str) -> int:
    """显示宽度：中文/全角算 2 列（否则报告里的表格在等宽终端上是歪的）。"""
    import unicodedata
    return sum(2 if unicodedata.east_asian_width(c) in "WF" else 1 for c in s)


def _ljust(s: str, width: int) -> str:
    return s + " " * max(0, width - _disp_w(s))


def _rjust(s: str, width: int) -> str:
    return " " * max(0, width - _disp_w(s)) + s


def report(sheet: Sheet) -> str:
    lines = [f"图纸：{sheet.path}",
             f"图层「{sheet.layer}」 {len(sheet.segments)} 条线段，间隙阈值 {sheet.tol:.1f}",
             f"图幅 {sheet.bbox[2] - sheet.bbox[0]:.1f} × {sheet.bbox[3] - sheet.bbox[1]:.1f}"]
    if sheet.stability:
        lines.append("不同阈值的分块数：" +
                     "  ".join(f"{k}→{v}" for k, v in sheet.stability.items()))
    lines.append("")
    lines.append(_ljust("角色", 12) + _rjust("x0,y0 → x1,y1", 37) + "  " + _rjust("宽×高", 18)
                 + "  " + _rjust("图元", 6) + _rjust("置信", 7) + "  备注")
    for v in sheet.views:
        b = v.bbox
        note = []
        if v.centerline_axis:
            note.append(f"中心线{v.centerlines}({v.centerline_axis})")
        if v.is_section:
            note.append(f"剖视{v.hatch_lines}")
        lines.append(
            _ljust(v.name, 12)
            + _rjust(f"{b[0]:.1f}, {b[1]:.1f}", 17) + " →" + _rjust(f"{b[2]:.1f}, {b[3]:.1f}", 18)
            + "  " + _rjust(f"{v.width:.1f}×{v.height:.1f}", 18)
            + "  " + _rjust(str(v.n_entities), 6) + _rjust(f"{v.confidence:.2f}", 7)
            + "  " + " ".join(note))
    lines.append("")
    lines.append("投影关系校验：")
    for c in sheet.checks:
        mark = {True: "✓", False: "✗", None: "－"}[c["ok"]]
        lines.append(f"  {mark} {c['name']}: {c['detail']}")
    if sheet.notes:
        lines.append("")
        lines.append("备注：")
        lines += [f"  · {n}" for n in sheet.notes]
    lines.append("")
    lines.append(f"结论：{sheet.part_hint}")
    return "\n".join(lines)


def write_svg(sheet: Sheet, path: str, width: int = 1400) -> str:
    """把切分结果画成 SVG，便于人眼核对（不依赖 matplotlib）。"""
    import os

    x0, y0, x1, y1 = sheet.bbox
    pad = 0.03 * max(x1 - x0, y1 - y0)
    W, H = x1 - x0 + 2 * pad, y1 - y0 + 2 * pad
    k = width / W
    height = H * k

    def pt(x: float, y: float) -> Tuple[float, float]:
        return ((x - x0 + pad) * k, (y1 - y + pad) * k)

    COLORS = {ROLE_FRONT: "#c62828", ROLE_TOP: "#2e7d32", ROLE_LEFT: "#1565c0", ROLE_OTHER: "#9e9e9e"}
    out = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height:.0f}" '
           f'viewBox="0 0 {width} {height:.0f}">',
           f'<rect width="100%" height="100%" fill="#fff"/>']

    def group(idxs: Sequence[int], color: str, w: float = 1.0) -> None:
        out.append(f'<g stroke="{color}" stroke-width="{w}" fill="none">')
        for i in idxs:
            sx0, sy0, sx1, sy1, _ = sheet.segments[i]
            a, b = pt(sx0, sy0), pt(sx1, sy1)
            out.append(f'<line x1="{a[0]:.1f}" y1="{a[1]:.1f}" x2="{b[0]:.1f}" y2="{b[1]:.1f}"/>')
        out.append("</g>")

    covered = {i for v in sheet.views for i in v.segments}
    rest = [i for i in range(len(sheet.segments)) if i not in covered]
    if rest:
        group(rest, "#dddddd", 0.6)
    for v in sheet.views:
        group(v.segments, COLORS.get(v.role, "#888"))
        bx = pt(*v.bbox[:2])
        bw, bh = (v.bbox[2] - v.bbox[0]) * k, (v.bbox[3] - v.bbox[1]) * k
        out.append(f'<rect x="{bx[0]:.1f}" y="{bx[1] - bh:.1f}" width="{bw:.1f}" height="{bh:.1f}" '
                   f'fill="none" stroke="{COLORS.get(v.role, "#888")}" stroke-dasharray="6 4"/>')
        out.append(f'<text x="{bx[0] + 4:.1f}" y="{bx[1] - bh + 16:.1f}" font-size="16" '
                   f'fill="{COLORS.get(v.role, "#888")}" font-family="sans-serif">'
                   f'{v.name} {v.width:.0f}×{v.height:.0f}</text>')
    out.append("</svg>")

    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(out))
    return path
