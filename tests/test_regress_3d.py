# -*- coding: utf-8 -*-
"""三条难图缺陷的定点回归：各自钉住「修好后不能再退回去」的那一条几何事实。

- 缺陷 1：尺寸线被文字打断 + 旁边还有别的尺寸 → 量到的必须是整条（不是半段配错延长线）；
  只有 2 个样本时不能把两个都当离群剔光（会静默回退 k=None → 1.0）。
- 缺陷 2：孔离轮廓远、自成一簇时，必须并回它所在的那个视图，而不是被判成 other 丢掉。
- 缺陷 3：回转体的端面视图里均布的小圆 → 轴向通孔，不能被 revolve 分支无视。

全部不需要 AutoCAD，也不需要模型服务。
"""
import math
import os
import tempfile
import unittest
from unittest import mock

import ezdxf

from img3d import dims as D
from img3d import toplan as T
from img3d import views as V
from img3d.views import ROLE_FRONT, ROLE_LEFT, ROLE_OTHER, ROLE_TOP, Sheet, View

DIM = D.LAYER_DIM


# ---------------------------------------------------------------- 缺陷 1
def _h_dim(msp, x0: float, x1: float, y: float, gap: float = 12.0) -> None:
    """一条被文字打断成两段的水平标注线。"""
    mid = (x0 + x1) / 2
    msp.add_line((x0, y), (mid - gap / 2, y), dxfattribs={"layer": DIM})
    msp.add_line((mid + gap / 2, y), (x1, y), dxfattribs={"layer": DIM})


def _v_ext(msp, x: float, y0: float, y1: float) -> None:
    """一条竖直延长线。"""
    msp.add_line((x, y0), (x, y1), dxfattribs={"layer": DIM})


class TestStackedDims(unittest.TestCase):
    """尺寸线被打断后，取中点会撞上相邻那条尺寸的延长线 → 量出半截。"""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dxf = os.path.join(self.tmp.name, "stack.dxf")
        self.pdf = os.path.join(self.tmp.name, "stack.pdf")

        doc = ezdxf.new("R2018")
        if DIM not in doc.layers:
            doc.layers.add(DIM)
        msp = doc.modelspace()
        # 三条延长线：x=0 / x=100（外面的 100 尺寸）、x=200（下面的 200 尺寸）
        _v_ext(msp, 0.0, 5.0, 80.0)
        _v_ext(msp, 100.0, 30.0, 80.0)
        _v_ext(msp, 200.0, 5.0, 45.0)
        _h_dim(msp, 0.0, 100.0, 60.0)      # 100：中点 50，最近的竖直延长线却是 x=0 与 x=100 → 100
        _h_dim(msp, 0.0, 200.0, 30.0)      # 200：中点 100 正好压着上面那条的延长线
        doc.saveas(self.dxf)

        import pymupdf
        pdf = pymupdf.open()
        page = pdf.new_page(width=842, height=595)
        page.draw_rect(pymupdf.Rect(20, 20, 800, 560), color=(0, 0, 0), width=1)
        pdf.save(self.pdf)
        pdf.close()

    def test_span_is_the_whole_line_not_half(self):
        spans = sorted(round(s.span, 3) for s in D.find_spots(self.dxf, limit=10))
        self.assertIn(100.0, spans, spans)
        self.assertIn(200.0, spans, spans)
        self.assertNotIn(60.0, spans, f"把半段配到了别的尺寸的延长线：{spans}")

    def test_two_disagreeing_samples_are_kept_not_wiped(self):
        """两个样本互相不一致时，保留两者的中位数并标不可信，而不是全剔光回退 1.0。"""
        spots = [
            D.DimSpot(kind="h", anchor=(50.0, 60.0), span=100.0,
                      boxes=[((10.0, 10.0, 60.0, 24.0), 0)],
                      left=(0.0, 60.0), right=(100.0, 60.0)),
            D.DimSpot(kind="h", anchor=(100.0, 30.0), span=200.0,
                      boxes=[((10.0, 40.0, 60.0, 54.0), 0)],
                      left=(0.0, 30.0), right=(200.0, 30.0)),
        ]
        with mock.patch.object(D, "find_spots", lambda *a, **k: spots):
            cal = D.calibrate(self.pdf, self.dxf, restore_scale=1.4111,
                              reader=lambda p: "50", limit=4)
        self.assertEqual(len(cal.samples), 2)
        self.assertIsNotNone(cal.k)               # 不能静默变成 None（→ 1.0）
        self.assertAlmostEqual(cal.k, 0.375, places=6)   # median(0.5, 0.25)
        self.assertFalse(cal.trusted)             # 但必须标成「不可信」


# ---------------------------------------------------------------- 缺陷 2
def _three_views_with_far_hole(path: str) -> None:
    """三视图版面 + 一个「离轮廓远、自成一簇」的孔（旧实现会判成 other 丢掉）。"""
    doc = ezdxf.new("R2018")
    for lay in (V.LAYER_OUTLINE, V.LAYER_CENTER):
        if lay not in doc.layers:
            doc.layers.add(lay)
    msp = doc.modelspace()

    def box(x0, y0, x1, y1):
        msp.add_lwpolyline([(x0, y0), (x1, y0), (x1, y1), (x0, y1)],
                           close=True, dxfattribs={"layer": V.LAYER_OUTLINE})

    box(0, 0, 1000, 700)                 # 图框
    box(200, 400, 400, 560)              # 主视图
    box(200, 150, 400, 310)              # 俯视图
    box(620, 400, 780, 560)              # 左视图
    # 俯视图正中的孔：距四条边都 68，远超分簇容差（0.03×对角线 ≈ 36.6）
    cx, cy, r = 300.0, 230.0, 12.0
    msp.add_lwpolyline([(cx + r * math.cos(a * math.pi / 12),
                         cy + r * math.sin(a * math.pi / 12)) for a in range(24)],
                       close=True, dxfattribs={"layer": V.LAYER_OUTLINE})
    doc.saveas(path)


class TestContainedHole(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dxf = os.path.join(self.tmp.name, "far.dxf")
        _three_views_with_far_hole(self.dxf)

    def test_far_hole_goes_back_to_its_view(self):
        s = V.recognize(self.dxf)
        self.assertIsNone(s.view(ROLE_OTHER),
                          V.report(s))       # 不许留在 other
        top = s.view(ROLE_TOP)
        self.assertGreater(top.n_entities, 1)        # 孔真的进了俯视图
        self.assertTrue(any("并回了所在视图" in n for n in s.notes), s.notes)


# ---------------------------------------------------------------- 缺陷 3
def _circle_segs(cx, cy, r, ent, n=32):
    pts = [(cx + r * math.cos(2 * math.pi * i / n),
            cy + r * math.sin(2 * math.pi * i / n)) for i in range(n)]
    return [(pts[i][0], pts[i][1], pts[(i + 1) % n][0], pts[(i + 1) % n][1], ent)
            for i in range(n)]


def _face_sheet(rb: float = 68.0, n_holes: int = 6, hole_r: float = 5.5,
                boss_r: float = 60.0) -> tuple:
    """端面视图：外圆 Φ160 + 一圈 n 个 Φ11 孔（分布圆 2*rb），可选同心止口。"""
    segs = []
    segs += _circle_segs(0.0, 0.0, 80.0, 0)
    if boss_r:
        segs += _circle_segs(0.0, 0.0, boss_r, 1)
    for i in range(n_holes):
        a = 2 * math.pi * i / n_holes
        segs += _circle_segs(rb * math.cos(a), rb * math.sin(a), hole_r, 2 + i)
    sheet = Sheet(bbox=(-80, -80, 80, 80), segments=segs)
    view = View(role=ROLE_LEFT, bbox=(-80, -80, 80, 80),
                segments=list(range(len(segs))))
    return sheet, view


class TestAxialHoles(unittest.TestCase):
    def test_bolt_circle_becomes_axial_holes(self):
        sheet, view = _face_sheet()
        holes, notes = T.axial_holes(sheet, view)
        self.assertEqual(len(holes), 6, notes)
        for r, _ang, dia in holes:
            self.assertAlmostEqual(r, 68.0, delta=0.5)
            self.assertAlmostEqual(dia, 11.0, delta=0.2)
        # 角度落在 0/60/120/180/240/300 上
        angs = sorted(round(a / 60.0) * 60 for _r, a, _d in holes)
        self.assertEqual(angs, [0, 60, 120, 180, 240, 300])
        self.assertTrue(any("6 个均布小圆" in n for n in notes), notes)

    def test_concentric_boss_is_not_a_hole(self):
        """Φ120 的止口和 Φ160 外圆同心：半径 > 0.25R 且同心 → 不能当螺栓孔。"""
        sheet, view = _face_sheet(boss_r=60.0)
        holes, _notes = T.axial_holes(sheet, view)
        self.assertTrue(all(abs(r - 68.0) < 0.5 for r, _a, _d in holes))

    def test_single_hole_is_not_guessed(self):
        sheet, view = _face_sheet(n_holes=1)
        holes, notes = T.axial_holes(sheet, view)
        self.assertEqual(holes, [])
        self.assertTrue(notes)                     # 至少要说话

    def test_holes_reach_the_plan(self):
        sheet, view = _face_sheet()
        holes, _notes = T.axial_holes(sheet, view)
        plan = T.revolve_plan([[0, 0], [24, 0], [24, 80], [0, 80]], "法兰", holes=holes)
        cyl = [s for s in plan.steps if s.op == "cylinder"]
        self.assertEqual(len(cyl), 6)
        self.assertTrue(all(c.axis == "x" for c in cyl), [c.axis for c in cyl])
        subs = [s for s in plan.steps if s.op == "boolean" and s.how == "subtract"]
        self.assertEqual(len(subs), 6)
        self.assertIn("6 个通孔", plan.summary)


if __name__ == "__main__":
    unittest.main()
