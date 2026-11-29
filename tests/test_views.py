# -*- coding: utf-8 -*-
"""视图识别（img3d.views）的回归测试：不需要 AutoCAD，全部用 DXF 跑规则。

两条线：
- 合成图：把「三视图版面」「回转体版面」按已知坐标摆出来，规则必须切对；
- 真实图：仓库里 `out/pdf还原/*.dxf` 在的时候，校验支座的三视图尺寸与输出轴的断面识别。
"""
import json
import math
import os
import tempfile
import unittest

import ezdxf

from img3d import views as V
from img3d.views import ROLE_FRONT, ROLE_LEFT, ROLE_OTHER, ROLE_TOP

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RESTORED = os.path.join(ROOT, "out", "pdf还原")


def box(msp, x0, y0, x1, y1, layer=V.LAYER_OUTLINE, closed=True):
    return msp.add_lwpolyline([(x0, y0), (x1, y0), (x1, y1), (x0, y1)],
                              close=closed, dxfattribs={"layer": layer})


def sheet_three_views(path: str) -> None:
    """GB 第一角三视图版面：主（左上）+ 俯（左下）+ 左（右上）+ 图框 + 标注。"""
    doc = ezdxf.new("R2018")
    for lay in (V.LAYER_OUTLINE, V.LAYER_CENTER, V.LAYER_DIM):
        if lay not in doc.layers:
            doc.layers.add(lay)
    msp = doc.modelspace()
    box(msp, 0, 0, 1000, 700)                       # 图框
    box(msp, 200, 400, 400, 560)                    # 主视图 200×160
    box(msp, 200, 150, 400, 310)                    # 俯视图 200×160（长对正）
    box(msp, 620, 400, 780, 560)                    # 左视图 160×160（高平齐、宽相等）
    # 俯视图里靠近角上的孔（与轮廓间隙小于阈值 → 应并进俯视图）
    msp.add_lwpolyline([(215 + 12 * math.cos(a * math.pi / 12),
                         165 + 12 * math.sin(a * math.pi / 12)) for a in range(24)],
                       close=True, dxfattribs={"layer": V.LAYER_OUTLINE})
    # 主视图里的竖直中心线
    msp.add_line((300, 405), (300, 555), dxfattribs={"layer": V.LAYER_CENTER})
    # 标注层：不该影响切分
    msp.add_line((205, 380), (395, 380), dxfattribs={"layer": V.LAYER_DIM})
    msp.add_lwpolyline([(150, 600), (500, 600), (500, 660)], dxfattribs={"layer": V.LAYER_DIM})
    doc.saveas(path)


def sheet_shaft(path: str) -> None:
    """回转体版面：只有一个主视图 + 两个移出断面 + 文字块。

    这是回归用例：断面圆在主视图左边、且与主视图同一 y 带，
    早期实现会把它当主视图（它「高平齐」到轴身上），必须靠尺寸一致拦住。
    """
    doc = ezdxf.new("R2018")
    for lay in (V.LAYER_OUTLINE, V.LAYER_CENTER):
        if lay not in doc.layers:
            doc.layers.add(lay)
    msp = doc.modelspace()
    box(msp, 0, 0, 300, 400)                        # 图框
    box(msp, 150, 100, 190, 300)                    # 主视图（轴）40×200
    box(msp, 60, 150, 100, 190)                     # 断面圆 40×40，在轴左侧、y 带重合
    box(msp, 100, 40, 110, 60)                      # 文字碎片 10×20
    msp.add_line((170, 105), (170, 295), dxfattribs={"layer": V.LAYER_CENTER})
    doc.saveas(path)


class TestSynthetic(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def _path(self, name: str) -> str:
        return os.path.join(self.tmp.name, name)

    def test_three_views(self):
        p = self._path("three.dxf")
        sheet_three_views(p)
        s = V.recognize(p)

        self.assertTrue(s.complete, V.report(s))
        self.assertEqual([v.role for v in s.views],
                         [ROLE_FRONT, ROLE_TOP, ROLE_LEFT], V.report(s))
        front, top, left = s.view(ROLE_FRONT), s.view(ROLE_TOP), s.view(ROLE_LEFT)
        self.assertAlmostEqual(front.width, 200, places=3)
        self.assertAlmostEqual(front.height, 160, places=3)
        self.assertAlmostEqual(top.width, 200, places=3)
        self.assertAlmostEqual(left.width, 160, places=3)
        # 位置关系：俯在主下方，左在主右侧
        self.assertLess(top.bbox[3], front.bbox[1])
        self.assertGreater(left.bbox[0], front.bbox[2])
        # 投影关系全部通过
        for c in s.checks:
            self.assertTrue(c["ok"], c)
        # 图框被剔除，且标注层不影响
        self.assertIsNotNone(s.frame_bbox)
        self.assertEqual(s.view(ROLE_OTHER), None)
        self.assertIn("板类", s.part_hint)

    def test_hole_merged_into_top_view(self):
        p = self._path("hole.dxf")
        sheet_three_views(p)
        s = V.recognize(p)
        top = s.view(ROLE_TOP)
        # 孔是独立图元，但间隙小于阈值 → 应算在俯视图里（4 条边 + 1 个孔的圆）
        self.assertGreaterEqual(top.n_entities, 2)

    def test_shaft_anchor_is_the_long_one(self):
        p = self._path("shaft.dxf")
        sheet_shaft(p)
        s = V.recognize(p)
        front = s.view(ROLE_FRONT)
        self.assertAlmostEqual(front.width, 40, places=3)
        self.assertAlmostEqual(front.height, 200, places=3)     # 是轴，不是 40×40 的断面
        self.assertFalse(s.complete)
        self.assertIsNone(s.view(ROLE_TOP))
        self.assertIsNone(s.view(ROLE_LEFT))
        others = [v for v in s.views if v.role == ROLE_OTHER]
        self.assertEqual(len(others), 2)                         # 断面 + 文字块
        self.assertEqual(front.centerline_axis, "v")
        self.assertIn("回转体", s.part_hint)

    def test_numeric_types_are_json_safe(self):
        """ezdxf 在装了 numpy 时 get_points() 会给 numpy.float64，必须转成 float。"""
        p = self._path("three.dxf")
        sheet_three_views(p)
        s = V.recognize(p, sweep=True)
        for seg in s.segments:
            for v in seg[:4]:
                self.assertIs(type(v), float, seg)
        json.dumps(s.to_dict(), ensure_ascii=False)             # 不许抛 TypeError
        self.assertEqual(len(s.stability), 4)

    def test_missing_layer(self):
        p = self._path("empty.dxf")
        doc = ezdxf.new("R2018")
        box(doc.modelspace(), 0, 0, 10, 10, layer="其他")
        doc.saveas(p)
        with self.assertRaises(V.ViewError):
            V.recognize(p)

    def test_lone_rectangle_is_a_view_not_a_frame(self):
        """孤立的一个矩形没有「套住」任何东西，判不了是图框，按零件（主视图）处理。

        宁可切错也不静默删图：图框必须套着别的图块才算图框（见 views.recognize）。
        """
        p = self._path("rect.dxf")
        doc = ezdxf.new("R2018")
        box(doc.modelspace(), 0, 0, 100, 100)
        doc.saveas(p)
        s = V.recognize(p)
        self.assertIsNone(s.frame_bbox)
        self.assertEqual(len(s.views), 1)
        self.assertAlmostEqual(s.views[0].width, 100, places=3)

    def test_svg_written(self):
        p = self._path("three.dxf")
        sheet_three_views(p)
        s = V.recognize(p)
        out = V.write_svg(s, self._path("v.svg"))
        with open(out, encoding="utf-8") as f:
            txt = f.read()
        self.assertIn("<svg", txt)
        self.assertIn("主视图", txt)

    def test_cropped_single_view_is_not_a_frame(self):
        """裁到图面、没有外框的单视图图纸：最大的那块是零件，不是图框。"""
        p = self._path("cropped.dxf")
        doc = ezdxf.new("R2018")
        msp = doc.modelspace()
        box(msp, 0, 0, 300, 200)                     # 唯一的图块，占满整幅
        for x in range(20, 280, 20):                 # 假装是零件轮廓上的细节
            msp.add_line((x, 60), (x, 140))
        doc.saveas(p)
        s = V.recognize(p)
        self.assertIsNone(s.frame_bbox)
        self.assertEqual(len(s.views), 1)
        self.assertEqual(s.views[0].role, ROLE_FRONT)
        self.assertAlmostEqual(s.views[0].width, 300, places=3)


@unittest.skipUnless(os.path.isdir(RESTORED), "还没跑过 pdfcad 还原（out/pdf还原 不存在）")
class TestRealDrawings(unittest.TestCase):
    def _file(self, name: str) -> str:
        p = os.path.join(RESTORED, name)
        if not os.path.exists(p):
            self.skipTest(f"缺 {name}")
        return p

    def test_support_three_views(self):
        """支座：三视图齐全，高平齐/宽相等应在 1% 内（图纸真值来自手工量图）。"""
        s = V.recognize(self._file("支座-还原.dxf"))
        self.assertTrue(s.complete, V.report(s))
        front, top, left = s.view(ROLE_FRONT), s.view(ROLE_TOP), s.view(ROLE_LEFT)
        self.assertAlmostEqual(front.width, 246.9, delta=1.0)
        self.assertAlmostEqual(front.height, 209.0, delta=1.0)
        self.assertAlmostEqual(top.width, 213.9, delta=1.0)
        self.assertAlmostEqual(left.width, 225.0, delta=1.0)
        self.assertLess(s.checks[1]["ratio"], 0.01)     # 高平齐
        self.assertLess(s.checks[2]["ratio"], 0.01)     # 宽相等
        self.assertLess(s.checks[0]["ratio"], V.ALIGN_TOL)   # 长对正（主视图是剖视，略有出入）
        self.assertTrue(front.is_section)
        self.assertIsNotNone(s.frame_bbox)

    def test_shaft_is_revolved_part(self):
        """输出轴：只有一个主视图（竖直）+ 断面，不是三视图。"""
        s = V.recognize(self._file("输出轴-还原.dxf"))
        self.assertFalse(s.complete, V.report(s))
        front = s.view(ROLE_FRONT)
        self.assertAlmostEqual(front.width, 34.2, delta=1.0)
        self.assertAlmostEqual(front.height, 165.7, delta=1.0)
        self.assertEqual(front.centerline_axis, "v")
        self.assertIn("回转体", s.part_hint)
        others = [v for v in s.views if v.role == ROLE_OTHER]
        self.assertGreaterEqual(len(others), 2)          # 两个移出断面


if __name__ == "__main__":
    unittest.main()
