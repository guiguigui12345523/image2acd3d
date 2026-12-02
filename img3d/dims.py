# -*- coding: utf-8 -*-
"""尺寸读数 → 比例校准：让本地 VLM 只读数字，几何负责量长度。

链路（TODO 3 / 方案 C）：

1. 在**标注层**里找长标注线（水平/竖直线段），每条线段的中间就是它的尺寸数字；
2. 以线段中点为锚，沿垂直方向找**最近的左右两根延长线**——两根延长线的间距
   **等于标注值**（标注线本身常被文字打断，直接量线段会得到 232 而不是 240，实测踩过）；
3. 把「锚点上方」那一小块裁出来，交给 VLM，**只问数字**；带 Φ/R/M/°/: 的一律丢弃
   （那些不是线性尺寸，不能拿来算比例）；
4. `k = 量得间距 / 标注数字`（单位：真实 mm / DXF 单位），多样本取中位数，
   样本之间离散度 >3% 就当不可信，直接报出来而不是硬取平均。

注意：`k` 与还原时用的 `pdfcad --scale` 无关——它只取决于「图纸出图比例」，
所以 `calibrate` 要两个输入：还原时用的 scale（只用于把 DXF 坐标映射回 PDF 像素）+ DXF 本身。
"""
from __future__ import annotations

import math
import os
import re
import statistics
from dataclasses import dataclass, field
from typing import Callable, List, Optional, Sequence, Tuple

Seg = Tuple[float, float, float, float, int]      # x0, y0, x1, y1, 图元序号
Pt = Tuple[float, float]

LAYER_DIM = "标注"
# 延长线判据：长度下限（占图幅短边的比例）
EXT_MIN_RATIO = 0.02
# 标注线长度下限（题注）——太短的线段不是尺寸线
DIM_MIN_RATIO = 0.03
# 样本离散度超过这个就认为校准不可信
SPREAD_TOL = 0.03


@dataclass
class DimSpot:
    """一处待读数的尺寸：锚点 + 量得的间距 + 若干候选裁图（含是否旋转）。"""
    kind: str                    # "h"：水平标注线；"v"：竖直
    anchor: Pt
    span: float
    boxes: List[Tuple[Tuple[float, float, float, float], int]] = field(default_factory=list)
    left: Pt = (0.0, 0.0)
    right: Pt = (0.0, 0.0)

    def to_dict(self) -> dict:
        return {"kind": self.kind, "anchor": [round(v, 2) for v in self.anchor],
                "span": round(self.span, 2),
                "boxes": [[list(round(x, 2) for x in b), rot] for b, rot in self.boxes]}


@dataclass
class Sample:
    value: float
    span: float
    k: float
    spot: DimSpot

    def to_dict(self) -> dict:
        return {"value": self.value, "span": round(self.span, 2), "k": round(self.k, 5),
                "spot": self.spot.to_dict()}


@dataclass
class Calibration:
    k: Optional[float] = None
    samples: List[Sample] = field(default_factory=list)
    rejected: List[str] = field(default_factory=list)
    notes: List[str] = field(default_factory=list)

    @property
    def spread(self) -> float:
        ks = [s.k for s in self.samples]
        if len(ks) < 2:
            return 0.0
        return (max(ks) - min(ks)) / statistics.median(ks)

    @property
    def trusted(self) -> bool:
        return self.k is not None and len(self.samples) >= 2 and self.spread <= SPREAD_TOL

    def to_dict(self) -> dict:
        return {"k": None if self.k is None else round(self.k, 5),
                "n_samples": len(self.samples), "spread": round(self.spread, 4),
                "trusted": self.trusted,
                "samples": [s.to_dict() for s in self.samples],
                "rejected": self.rejected, "notes": self.notes}


# ---------------------------------------------------------------- 几何
def read_layer(dxf_path: str, layer: str = LAYER_DIM) -> List[Seg]:
    from .views import read_dxf
    per_layer, _box = read_dxf(dxf_path, layer=layer)
    return per_layer[layer]


def _bbox(segs: Sequence[Seg]) -> Tuple[float, float, float, float]:
    xs = [c for s in segs for c in (s[0], s[2])]
    ys = [c for s in segs for c in (s[1], s[3])]
    return (min(xs), min(ys), max(xs), max(ys))


def _is_h(s: Seg, tol: float = 0.5) -> bool:
    return abs(s[3] - s[1]) <= tol and abs(s[2] - s[0]) > tol


def _is_v(s: Seg, tol: float = 0.5) -> bool:
    return abs(s[2] - s[0]) <= tol and abs(s[3] - s[1]) > tol


def extension_span(segs: Sequence[Seg], anchor_x: float, anchor_y: float,
                   kind: str, extent: float,
                   slack: float = 0.0) -> Optional[Tuple[float, Pt, Pt]]:
    """锚点两侧最近的延长线间距。kind="h" 找竖直延长线，反之找水平延长线。

    `slack`：延长线常按制图规范**离标注线留一点空**（不顶到线上），
    判定「经过锚点」时允许差这么多，否则整条尺寸都会被判成不存在。
    """
    best_l: Optional[Tuple[float, Pt]] = None
    best_r: Optional[Tuple[float, Pt]] = None
    ext_min = EXT_MIN_RATIO * extent
    for s in segs:
        if kind == "h":
            if not _is_v(s):
                continue
            x = (s[0] + s[2]) / 2
            lo, hi = min(s[1], s[3]), max(s[1], s[3])
            if hi < anchor_y - slack or lo > anchor_y + slack:     # 不经过锚点的 y
                continue
            if hi - lo < ext_min:
                continue
            if x < anchor_x - 1e-9:
                if best_l is None or x > best_l[0]:
                    best_l = (x, (x, anchor_y))
            elif x > anchor_x + 1e-9:
                if best_r is None or x < best_r[0]:
                    best_r = (x, (x, anchor_y))
        else:
            if not _is_h(s):
                continue
            y = (s[1] + s[3]) / 2
            lo, hi = min(s[0], s[2]), max(s[0], s[2])
            if hi < anchor_x - slack or lo > anchor_x + slack:
                continue
            if hi - lo < ext_min:
                continue
            if y < anchor_y - 1e-9:
                if best_l is None or y > best_l[0]:
                    best_l = (y, (anchor_x, y))
            elif y > anchor_y + 1e-9:
                if best_r is None or y < best_r[0]:
                    best_r = (y, (anchor_x, y))
    if best_l is None or best_r is None:
        return None
    span = best_r[0] - best_l[0]
    if span <= 0:
        return None
    return (span, best_l[1], best_r[1])


def _clusters(segs: Sequence[Seg], gap: float) -> List[List[int]]:
    """按包围盒间隙把线段聚成簇（并查集 + 网格）。"""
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

    def box(s: Seg) -> Tuple[float, float, float, float]:
        return (min(s[0], s[2]), min(s[1], s[3]), max(s[0], s[2]), max(s[1], s[3]))

    cell = max(gap, 1e-6)
    grid: dict = {}
    boxes = [box(s) for s in segs]
    for i, b in enumerate(boxes):
        for gx in range(int(b[0] // cell), int(b[2] // cell) + 1):
            for gy in range(int(b[1] // cell), int(b[3] // cell) + 1):
                grid.setdefault((gx, gy), []).append(i)
    for idxs in grid.values():
        for i in range(len(idxs)):
            for j in range(i + 1, len(idxs)):
                a, b = idxs[i], idxs[j]
                ba, bb = boxes[a], boxes[b]
                if (ba[0] - gap <= bb[2] and bb[0] - gap <= ba[2]
                        and ba[1] - gap <= bb[3] and bb[1] - gap <= ba[3]):
                    if find(a) != find(b):
                        union(a, b)
    groups: dict = {}
    for i in range(n):
        groups.setdefault(find(i), []).append(i)
    return list(groups.values())


def text_blobs(segs: Sequence[Seg], text_h: float) -> List[Tuple[float, float, float, float]]:
    """标注层里的「数字块」：一堆短笔画聚在一起，尺寸和一个字高相当。

    标注数字在 PDF 里也是矢量轮廓，所以能纯几何地找出来——
    找到它，裁图就能贴着数字裁，不用猜「文字在标注线哪个位置」。
    """
    short = [s for s in segs
             if math.hypot(s[2] - s[0], s[3] - s[1]) <= 1.2 * text_h]
    out: List[Tuple[float, float, float, float]] = []
    for g in _clusters(short, 0.6 * text_h):
        if len(g) < 5:                      # 数字/文字是很多短笔画，线条只有几根
            continue
        x0 = min(min(short[i][0], short[i][2]) for i in g)
        x1 = max(max(short[i][0], short[i][2]) for i in g)
        y0 = min(min(short[i][1], short[i][3]) for i in g)
        y1 = max(max(short[i][1], short[i][3]) for i in g)
        w, h = x1 - x0, y1 - y0
        if not (0.45 * text_h <= h <= 1.6 * text_h):
            continue
        if not (0.1 * text_h <= w <= 7.0 * text_h):
            continue
        # 注意：**不能**要求「没有笔画贯穿整块」——数字的竖笔画本来就是整字高，
        # 那条规则会把所有真数字都排掉（踩过）。长线进不来是因为上面的 short 预筛，
        # 或者一条长线进来就会把 h 撑爆、被字高判据挡掉。
        out.append((x0, y0, x1, y1))
    return out


def _blob_near(blobs, box: Tuple[float, float, float, float],
               text_h: float) -> Optional[Tuple[float, float, float, float]]:
    """在给定区域附近找最合适的数字块（优先在区域内，再按距离）。"""
    bx0, by0, bx1, by1 = box
    best, best_d = None, 1e18
    for b in blobs:
        cx, cy = (b[0] + b[2]) / 2, (b[1] + b[3]) / 2
        if not (bx0 - 0.5 * text_h <= cx <= bx1 + 0.5 * text_h
                and by0 - 0.5 * text_h <= cy <= by1 + 0.5 * text_h):
            continue
        d = abs(cy - (by0 + by1) / 2) + abs(cx - (bx0 + bx1) / 2)
        if d < best_d:
            best, best_d = b, d
    return best


def _text_gap(segs: Sequence[Seg], kind: str, coord: float, lo: float, hi: float,
              tol: float = 1.0) -> Optional[Tuple[float, float]]:
    """标注线在 [lo, hi] 之间被文字打断的那一段（缺口的端点）。"""
    ivs: List[Tuple[float, float]] = []
    for s in segs:
        if kind == "h":
            if not _is_h(s) or abs((s[1] + s[3]) / 2 - coord) > tol:
                continue
            a, b = sorted((s[0], s[2]))
        else:
            if not _is_v(s) or abs((s[0] + s[2]) / 2 - coord) > tol:
                continue
            a, b = sorted((s[1], s[3]))
        a, b = max(a, lo), min(b, hi)
        if b > a:
            ivs.append((a, b))
    if not ivs:
        return None
    ivs.sort()
    best: Optional[Tuple[float, float]] = None
    cur_end = ivs[0][1]
    for a, b in ivs[1:]:
        if a > cur_end + 1e-9:
            gap = (cur_end, a)
            if best is None or (gap[1] - gap[0]) > (best[1] - best[0]):
                best = gap
        cur_end = max(cur_end, b)
    return best


def _merge_gap_ok(gap: float, total: float, text_h: float) -> bool:
    """这段空隙像不像「放数字的断口」：太窄是接缝/箭头，太宽就是两条独立标注。"""
    if gap <= 1e-6:
        return False
    if gap < 0.4 * text_h:
        return False
    return gap <= max(8.0 * text_h, 0.2 * total)


def _runs(segs: Sequence[Seg], kind: str,
          text_h: float) -> List[Tuple[float, float, float]]:
    """把同一条标注线被文字打断的几段并回整条：[(起, 止, 位置)]。

    为什么要并：堆叠标注共用延长线时，半条标注线的中点常常落在**别人**的两根
    延长线之间，按「锚点找最近延长线」会把 1040 量成 560（缺陷 1 的根）。
    并成整条后，标注线自己的长度就是这一处标注的距离，不必再猜配哪一对延长线。
    首尾相接（间隙≈0）的链式标注不并——那是两条独立的尺寸。
    """
    items: List[Tuple[float, float, float]] = []      # (位置, 起, 止)
    for s in segs:
        if kind == "h":
            if not _is_h(s):
                continue
            a, b = sorted((s[0], s[2]))
            items.append(((s[1] + s[3]) / 2, a, b))
        else:
            if not _is_v(s):
                continue
            a, b = sorted((s[1], s[3]))
            items.append(((s[0] + s[2]) / 2, a, b))
    items.sort()
    runs: List[Tuple[float, float, float]] = []
    cur_c: Optional[float] = None
    cur_lo = cur_hi = 0.0
    for c, a, b in items:
        if (cur_c is not None and abs(c - cur_c) <= 0.6
                and _merge_gap_ok(a - cur_hi, max(cur_hi, b) - cur_lo, text_h)):
            cur_hi = max(cur_hi, b)
            continue
        if cur_c is not None:
            runs.append((cur_lo, cur_hi, cur_c))
        cur_c, cur_lo, cur_hi = c, a, b
    if cur_c is not None:
        runs.append((cur_lo, cur_hi, cur_c))
    return runs


def _hits_blob(box: Tuple[float, float, float, float],
               blobs: Sequence[Tuple[float, float, float, float]]) -> bool:
    """这个框是不是压在某个数字块上。"""
    for b in blobs:
        if (box[0] <= b[2] and b[0] <= box[2]
                and box[1] <= b[3] and b[1] <= box[3]):
            return True
    return False


def find_spots(dxf_path: str, layer: str = LAYER_DIM,
               limit: int = 24) -> List[DimSpot]:
    """找出可读数的尺寸位置（按标注线长度由大到小）。"""
    segs = read_layer(dxf_path, layer)
    if not segs:
        return []
    x0, y0, x1, y1 = _bbox(segs)
    extent = min(x1 - x0, y1 - y0)
    dim_min = DIM_MIN_RATIO * extent
    text_h = 0.02 * extent            # 字号估计（占图幅 2%）
    blobs = text_blobs(segs, text_h)  # 标注层里的「数字块」（纯几何找出来的）

    # 先并断口再排序：一条被文字打断的标注线要当成**一整条**来量
    cands: List[Tuple[float, str, float, float, float]] = []   # (长, 向, 起, 止, 位置)
    for kind in ("h", "v"):
        for lo, hi, coord in _runs(segs, kind, text_h):
            L = hi - lo
            if L < dim_min:
                continue
            # 文字自己的笔画也会被并成一小段「线」（Φ160 那一行能并出 39 长），
            # 长度和图上的字一个量级、又压在数字块上 → 这是字，不是尺寸线
            box = ((lo, coord - 1.0, hi, coord + 1.0) if kind == "h"
                   else (coord - 1.0, lo, coord + 1.0, hi))
            if L <= 3.0 * text_h and _hits_blob(box, blobs):
                continue
            cands.append((L, kind, lo, hi, coord))
    cands.sort(key=lambda c: -c[0])

    slack = max(2.0, 0.01 * extent)   # 延长线离标注线的制图留空

    spots: List[DimSpot] = []
    seen: set = set()
    for L, kind, lo, hi, coord in cands:
        span = hi - lo
        lpt = (lo, coord) if kind == "h" else (coord, lo)
        rpt = (hi, coord) if kind == "h" else (coord, hi)
        mid = (lo + hi) / 2
        # 判据：两侧得有**垂直的延长线**可量。延长线自己也是一条长直线，
        # 没这条判据它会被当成标注线（间距 60、读数 50 → k 直接跑偏）。
        # 间距本身不用它，只用来确认「这是个真尺寸」；堆叠标注时它会配错，
        # 所以量长度仍以并好的整条标注线为准。
        if extension_span(segs, mid if kind == "h" else coord,
                          coord if kind == "h" else mid, kind, extent,
                          slack=slack) is None:
            continue
        gap = _text_gap(segs, kind, coord, lo, hi)
        pad = 0.45 * text_h
        boxes: List[Tuple[Tuple[float, float, float, float], int]] = []

        # ① 断口就是「放数字的槽」，按它裁最稳：
        #    自绘单笔画字体的「4」只有 3 笔，认不成文字块，只靠 blob 会把 24 裁成 2
        if gap is not None:
            if kind == "h":
                boxes.append(((gap[0] - pad, coord + 0.15 * text_h,
                               gap[1] + pad, coord + 3.0 * text_h), 0))
            else:
                boxes.append(((coord - 3.0 * text_h, gap[0] - pad,
                               coord - 0.15 * text_h, gap[1] + pad), 90))

        # ② 几何找出来的数字块贴着裁（横排不转，竖排转 90°）
        if kind == "h":
            zone = (lo, coord + 0.1 * text_h, hi, coord + 2.6 * text_h)
        else:
            zone = (coord - 2.6 * text_h, lo, coord - 0.1 * text_h, hi)
        blob = _blob_near(blobs, zone, text_h)
        if blob is not None:
            b = (blob[0] - pad, blob[1] - pad, blob[2] + pad, blob[3] + pad)
            rot = 0 if (blob[2] - blob[0]) >= (blob[3] - blob[1]) else 90
            boxes.append((b, rot))

        # ③ 退回整跨（数字常摆在中间偏上）④ 中点小窗 ⑤ 另一侧
        if kind == "h":
            boxes.append(((lo - pad, coord + 0.15 * text_h, hi + pad, coord + 3.0 * text_h), 0))
            boxes.append(((mid - 1.2 * text_h, coord + 0.15 * text_h,
                           mid + 1.2 * text_h, coord + 3.0 * text_h), 0))
            boxes.append(((mid - 1.2 * text_h, coord - 3.0 * text_h,
                           mid + 1.2 * text_h, coord - 0.15 * text_h), 0))
        else:
            boxes.append(((coord - 3.0 * text_h, lo - pad, coord - 0.15 * text_h, hi + pad), 90))
            boxes.append(((coord + 0.15 * text_h, mid - 1.2 * text_h,
                           coord + 3.0 * text_h, mid + 1.2 * text_h), 90))

        key = (kind, round(lo, 1), round(hi, 1), round(span, 1))
        if key in seen:
            continue
        seen.add(key)
        spots.append(DimSpot(kind=kind,
                             anchor=(mid, coord) if kind == "h" else (coord, mid),
                             span=span, boxes=boxes, left=lpt, right=rpt))
        if len(spots) >= limit:
            break
    return spots


# ---------------------------------------------------------------- PDF 裁图
class Page:
    """把 DXF 坐标映射回 PDF 像素，并按框裁图。

    映射不用「按 pdfcad 的变换反推」——那套公式在旋转页面上会有系统性偏移
    （实测差 ~7mm，宽框能容忍、密裁就框空）。这里改成**自校准**：
    渲染后在图上找黑点包围盒，跟 DXF 的包围盒一一对上，直接得到仿射映射。
    """

    def __init__(self, pdf_path: str, restore_scale: float, dpi: int = 400,
                 dxf_bbox: Optional[Tuple[float, float, float, float]] = None):
        import pymupdf
        self.doc = pymupdf.open(pdf_path)
        self.page = self.doc[0]
        self.scale = restore_scale
        self.dpi = dpi
        self.k = dpi / 72.0
        self.disp_h = self.page.rect.height
        self._img = None
        self._dxf_bbox = dxf_bbox
        self._map: Optional[Tuple[float, float, float, float]] = None

    def close(self) -> None:
        if self._img is not None:
            self._img.close()
            self._img = None
        self.doc.close()

    @property
    def img(self):
        if self._img is None:
            import io

            from PIL import Image
            pix = self.page.get_pixmap(dpi=self.dpi)
            self._img = Image.open(io.BytesIO(pix.tobytes("png"))).convert("RGB")
        return self._img

    def mapping(self) -> Tuple[float, float, float, float]:
        """(黑点框 x0, y1, 每 DXF 单位的 x 像素, 每 DXF 单位的 y 像素)。"""
        if self._map is not None:
            return self._map
        from PIL import ImageChops, ImageOps
        im = self.img
        gray = ImageOps.invert(im.convert("L"))
        box = gray.getbbox()                      # 有墨迹的范围（像素）
        if box is None:
            raise RuntimeError("渲染出来是空白页")
        ink_x0, ink_y0, ink_x1, ink_y1 = box
        if self._dxf_bbox is None:
            raise RuntimeError("没有 DXF 包围盒，无法自校准")
        dx0, dy0, dx1, dy1 = self._dxf_bbox
        sx = (ink_x1 - ink_x0) / max(1e-9, dx1 - dx0)
        sy = (ink_y1 - ink_y0) / max(1e-9, dy1 - dy0)
        self._map = (ink_x0, ink_y1, sx, sy)
        return self._map

    def to_px(self, x: float, y: float) -> Tuple[float, float]:
        if self._dxf_bbox is None:                # 没给包围盒时退回公式映射
            return (x / self.scale * self.k, (self.disp_h - y / self.scale) * self.k)
        mx0, my1, sx, sy = self.mapping()
        dx0, dy0, _dx1, _dy1 = self._dxf_bbox
        return (mx0 + (x - dx0) * sx, my1 - (y - dy0) * sy)

    def crop(self, box: Tuple[float, float, float, float], pad_px: int = 10):
        x0, y0, x1, y1 = box
        p0 = self.to_px(x0, y1)          # DXF 的 y 向上，像素 y 向下
        p1 = self.to_px(x1, y0)
        l = max(0, int(min(p0[0], p1[0])) - pad_px)
        t = max(0, int(min(p0[1], p1[1])) - pad_px)
        r = min(self.img.width, int(max(p0[0], p1[0])) + pad_px)
        b = min(self.img.height, int(max(p0[1], p1[1])) + pad_px)
        if r - l < 8 or b - t < 8:
            return None
        return self.img.crop((l, t, r, b))


# ---------------------------------------------------------------- 主流程
PROMPT_TEXT = (
    "这是一段机械图纸上的文字。请原样照抄你看到的字符"
    "（包括 Φ、x、M、Ra、R 等符号，数字照写），不要解释、不要补全、不要加单位。"
    "看不清就只回答 unknown。"
)


@dataclass
class TextItem:
    box: Tuple[float, float, float, float]
    text: str

    def to_dict(self) -> dict:
        return {"box": [round(v, 1) for v in self.box], "text": self.text}


@dataclass
class DepthSpec:
    """一处「Φnn ↧ 深度」标注。"""
    diameter: float
    depth: float
    note: str = ""

    def to_dict(self) -> dict:
        return {"diameter": self.diameter, "depth": self.depth, "note": self.note}


def _text_runs(blobs: Sequence[Tuple[float, float, float, float]],
               text_h: float) -> List[Tuple[float, float, float, float]]:
    """把被拆开的单字块并回一条文字：`Φ30` 常被切成 `Φ`/`3`/`0` 三块。

    分块是按包围盒聚类的，字距一大就断；但读图要的是**整条标注**，
    单独一块 `Φ3` 认不出直径，`0` 又会被当成一个数字。
    """
    groups = [[b[0], b[1], b[2], b[3]] for b in
              sorted(blobs, key=lambda b: ((b[1] + b[3]) / 2, b[0]))]
    changed = True
    while changed:
        changed = False
        i = 0
        while i < len(groups):
            j = i + 1
            while j < len(groups):
                a, b = groups[i], groups[j]
                same_line = abs((a[1] + a[3]) / 2 - (b[1] + b[3]) / 2) <= 0.6 * text_h
                near = (b[0] - a[2] <= 1.2 * text_h) and (a[0] - b[2] <= 1.2 * text_h)
                if same_line and near:
                    a[0], a[1] = min(a[0], b[0]), min(a[1], b[1])
                    a[2], a[3] = max(a[2], b[2]), max(a[3], b[3])
                    groups.pop(j)
                    changed = True
                else:
                    j += 1
            i += 1
    return [tuple(g) for g in groups]


def read_all_text(pdf_path: str, dxf_path: str,
                  reader: Callable[[str], str], limit: int = 200,
                  layer: str = LAYER_DIM, dpi: int = 400, pad_ratio: float = 0.35,
                  log: Optional[Callable[[str], None]] = None) -> List[TextItem]:
    """把标注层里的文字块逐个读出来（一次读全图，深度/公差等信息都从这儿取）。"""
    say = log or (lambda s: None)
    segs = read_layer(dxf_path, layer)
    if not segs:
        return []
    x0, y0, x1, y1 = _bbox(segs)
    text_h = 0.02 * min(x1 - x0, y1 - y0)
    blobs = _text_runs(text_blobs(segs, text_h), text_h)
    blobs.sort(key=lambda b: (-b[1], b[0]))          # 从上到下、从左到右
    page = Page(pdf_path, 1.4110555555555556, dpi=dpi, dxf_bbox=sheet_bbox(dxf_path))
    out: List[TextItem] = []
    tmp = os.path.join(os.environ.get("TEMP", "."), "img3d-text")
    os.makedirs(tmp, exist_ok=True)
    try:
        for i, b in enumerate(blobs[:limit], 1):
            pad = pad_ratio * text_h
            patch = page.crop((b[0] - pad, b[1] - pad, b[2] + pad, b[3] + pad))
            if patch is None:
                continue
            # 竖排文字才转 90°。单个字符天生窄高（「6」9×18），
            # 按高宽比去转会把正的「6」转倒，读成 60
            narrow = (b[2] - b[0]) <= 0.7 * text_h
            rot = 0 if ((b[2] - b[0]) >= (b[3] - b[1]) or narrow) else 90
            if rot:
                patch = patch.rotate(rot, expand=True)
            if min(patch.size) < 120:
                k2 = 120.0 / min(patch.size)
                patch = patch.resize((int(patch.width * k2), int(patch.height * k2)))
            # 单字（比如沉孔深度那个「6」）裁出来只有几十像素，
            # 放到 320 才够模型认；小图里 6 会被读成 60
            if min(patch.size) < 320:
                k3 = 320.0 / min(patch.size)
                patch = patch.resize((int(patch.width * k3), int(patch.height * k3)))
            p = os.path.join(tmp, f"t{i:03d}.png")
            patch.save(p)
            txt = (reader(p) or "").strip()
            if txt and txt.lower() != "unknown":
                out.append(TextItem(box=b, text=txt))
                say(f"  {txt!r} @({b[0]:.0f},{b[1]:.0f})")
    finally:
        page.close()
    return out


_DIA = re.compile(r"[Φφ∅⌀]\s*(\d+(?:\.\d+)?)")
_DIA_ONLY = re.compile(r"^[^\d]{0,2}[Φφ∅⌀]\s*(\d+(?:\.\d+)?)$")
_NUM = re.compile(r"^\d+(?:\.\d+)?$")


def depth_specs(texts: Sequence[TextItem], text_h: float,
                max_gap: float = 4.0, min_diameter: float = 2.0) -> List[DepthSpec]:
    """从文字清单里配出「Φnn + 右邻数字 = 深度」。

    依据实测版式：「Φ22 ↧ 2」里 Φ22 与 2 在同一基线上、2 在右边一点
    （中间那个深度符号 ↧ 太小，读不出来）。所以这是**推定**，带上 note，
    并允许用 --cbore-depth 覆盖。

    只接受整块就是「Φnn」的文字（`XΦ11`/`|φ22` 这种前面带一两个杂字符的也算），
    避免把「Φ0.0」这类公差数值当直径。
    """
    out: List[DepthSpec] = []
    for t in texts:
        m = _DIA_ONLY.match(t.text.strip())
        if not m:
            continue
        dia = float(m.group(1))
        if dia < min_diameter:
            continue
        bx0, by0, bx1, by1 = t.box
        cy = (by0 + by1) / 2
        best: Optional[Tuple[float, TextItem]] = None
        for u in texts:
            if u is t or not _NUM.match(u.text.strip()):
                continue
            ux0, uy0, ux1, uy1 = u.box
            if abs((uy0 + uy1) / 2 - cy) > 0.7 * text_h:      # 不在同一基线
                continue
            gap = ux0 - bx1
            if not (0.0 <= gap <= max_gap * text_h):          # 必须紧挨在右边
                continue
            if best is None or gap < best[0]:
                best = (gap, u)
        if best is not None and 0 < float(best[1].text.strip()) <= 200:
            out.append(DepthSpec(diameter=dia, depth=float(best[1].text.strip()),
                                 note="深度按「Φnn 右侧同基线的数字」推定"))
    return out


# ---------------------------------------------------------------- 螺纹标注
# 粗牙普通螺纹底孔直径（GB/T 196 公称尺寸 − 螺距，取钻头常用值）。
# 只查表、不猜：表里没有的规格不建底孔，写 notes 让人给。
TAP_DRILL = {3: 2.5, 4: 3.3, 5: 4.2, 6: 5.0, 8: 6.8, 10: 8.5,
             12: 10.2, 14: 12.0, 16: 14.0, 20: 17.5}

_THREAD = re.compile(r"(?:(\d+)\s*[×xX*]\s*)?M(\d+(?:\.\d+)?)\b")
_EQS_NUM = re.compile(r"^(\d+(?:\.\d+)?)\s*EQS\.?$", re.IGNORECASE)


@dataclass
class ThreadSpec:
    """一处「n×M8 ↧20 / ↧22EQS」螺纹标注。depth 只认读到的数字，读不到留 0。"""
    count: int
    size: float                  # M8 → 8
    drill_dia: float             # 底孔直径（查表）；表里没有 → 0
    thread_depth: float = 0.0    # 螺纹深（较小的那个 ↧ 值）
    drill_depth: float = 0.0     # 钻孔深（较大的那个 ↧ 值）
    note: str = ""

    def to_dict(self) -> dict:
        return {"count": self.count, "size": self.size, "drill_dia": self.drill_dia,
                "thread_depth": self.thread_depth, "drill_depth": self.drill_depth,
                "note": self.note}


def thread_specs(texts: Sequence[TextItem], text_h: float,
                 max_gap: float = 4.0) -> List[ThreadSpec]:
    """从文字清单里配出螺纹标注：「8XM8」+ 右邻同基线数字（↧20）+ 下方「22EQS」。

    依据支座实测版式（2026-11-29）：第一行 `8×M8 ↧ 20`，第二行 `↧ 22EQS`；
    ↧ 符号常被读成 Φ 或丢掉，所以深度按「右邻同基线数字」与「正下方 EQS 数字」
    两路收集，取大者为钻孔深、小者为螺纹深——与 depth_specs 同一套推定口径。
    """
    out: List[ThreadSpec] = []
    for t in texts:
        m = _THREAD.search(t.text.strip())
        if not m:
            continue
        size = float(m.group(2))
        count = int(m.group(1)) if m.group(1) else 1
        bx0, by0, bx1, by1 = t.box
        cy = (by0 + by1) / 2
        depths: List[float] = []
        for u in texts:
            if u is t:
                continue
            s = u.text.strip()
            ux0, uy0, ux1, uy1 = u.box
            ucy = (uy0 + uy1) / 2
            # 右邻同基线的纯数字（「↧20」的 20；Φ20 这种带符号的不算）
            if _NUM.match(s) and abs(ucy - cy) <= 0.7 * text_h:
                gap = ux0 - bx1
                if 0.0 <= gap <= max_gap * text_h:
                    v = float(s)
                    if 0 < v <= 200:
                        depths.append(v)
                    continue
            # 正下方一行的「22EQS」（均布孔的钻孔深常写在这行）
            me = _EQS_NUM.match(s)
            if me and 0 < (by0 - uy1) <= 2.5 * text_h:
                if ux0 <= bx1 and ux1 >= bx0:          # x 向有重叠才算同一组标注
                    v = float(me.group(1))
                    if 0 < v <= 200:
                        depths.append(v)
        drill = max(depths) if depths else 0.0
        thread = min(depths) if depths else 0.0
        dia = TAP_DRILL.get(int(size), 0.0) if size == int(size) else 0.0
        note = "深度按「右邻同基线数字 + 下方 EQS 数字」推定" if depths else "没读到深度"
        if dia <= 0:
            note += f"；M{size:g} 不在底径表里，不建底孔"
        out.append(ThreadSpec(count=count, size=size, drill_dia=dia,
                              thread_depth=thread, drill_depth=drill, note=note))
    return out


def sheet_bbox(dxf_path: str) -> Tuple[float, float, float, float]:
    """整张图（所有图层）的几何包围盒——用来跟渲染图的黑点范围对齐。"""
    from .views import read_dxf
    per_layer, _ = read_dxf(dxf_path, layer=LAYER_DIM)
    allsegs = [s for segs in per_layer.values() for s in segs]
    return _bbox(allsegs)


def calibrate(pdf_path: str, dxf_path: str, restore_scale: float,
              reader: Callable[[str], str], limit: int = 12,
              tmp_dir: Optional[str] = None, layer: str = LAYER_DIM,
              log: Optional[Callable[[str], None]] = None) -> Calibration:
    """尺寸读数 → 比例系数 k。

    `reader(png_path) -> str`：把裁图交给模型读数字的方式（测试里可换成假的）。
    """
    say = log or (lambda s: None)
    cal = Calibration()
    spots = find_spots(dxf_path, layer=layer, limit=limit)
    if not spots:
        cal.notes.append("标注层里找不到可读数的尺寸位置")
        return cal

    page = Page(pdf_path, restore_scale, dxf_bbox=sheet_bbox(dxf_path))
    tmp_dir = tmp_dir or os.path.join(os.environ.get("TEMP", "."), "img3d-dims")
    os.makedirs(tmp_dir, exist_ok=True)
    from .vlmread import parse_number
    try:
        for i, spot in enumerate(spots, 1):
            got: Optional[Tuple[float, str, str]] = None
            tried: List[str] = []
            for j, (box, rot) in enumerate(spot.boxes):
                patch = page.crop(box)
                if patch is None:
                    continue
                if rot:
                    patch = patch.rotate(rot, expand=True)
                if min(patch.size) < 120:            # 太小的图模型看不清，放大
                    k2 = 120.0 / min(patch.size)
                    patch = patch.resize((int(patch.width * k2), int(patch.height * k2)))
                p = os.path.join(tmp_dir, f"dim{i:02d}_{j}.png")
                patch.save(p)
                raw = reader(p)
                tried.append(raw)
                value = parse_number(raw)
                if value is not None:
                    got = (value, raw, p)
                    break
            if got is None:
                cal.rejected.append(f"#{i} 读数不可用：{tried}（间距 {spot.span:.1f}）")
                say(f"  #{i} 读不出数字：{tried}（间距 {spot.span:.1f}）")
                continue
            value = got[0]
            k = value / spot.span          # 真实 mm / DXF 单位
            cal.samples.append(Sample(value=value, span=spot.span, k=k, spot=spot))
            say(f"  #{i} 标注 {value:g} ↔ 量得 {spot.span:.2f} → k={k:.5f}")
    finally:
        page.close()

    if cal.samples:
        ks = [s.k for s in cal.samples]
        # 剔除离群样本要**先有足够的样本**：只有 2 个时中位数落在两者之间，
        # 必然双双超阈值，剔完等于把唯一的信息删光（缺陷 1 的静默失败就是这么来的）
        if len(ks) >= 3:
            med = statistics.median(ks)
            keep = [s for s in cal.samples if abs(s.k - med) / med <= 2 * SPREAD_TOL]
            if len(keep) < len(cal.samples):
                cal.notes.append(f"剔除 {len(cal.samples) - len(keep)} 个离群样本"
                                 f"（偏离中位数 >{2 * SPREAD_TOL:.0%}）")
                cal.samples = keep
        elif len(ks) == 2:
            cal.notes.append("只有 2 个样本：不做离群剔除（剔完就一个不剩）")
        cal.k = statistics.median([s.k for s in cal.samples]) if cal.samples else None
        if cal.k and abs(cal.k - 1.0) < 1e-6:
            cal.notes.append("k≈1：这张图按还原时的 scale 就是真实 mm")
    return cal
