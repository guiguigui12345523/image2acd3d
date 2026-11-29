# -*- coding: utf-8 -*-
"""环抽取（img3d.loops）的回归测试：全部不需要 AutoCAD。

覆盖三件事：
1. 线段拼环：方框、独立圆、T 接点分割、交叉线、孔里的岛；
2. 剖面线过滤：剖面线不能把轮廓切碎，也不能被误当轮廓；
3. 真实图纸：支座俯视图（1 外轮廓 + 4 个 Φ22 孔 + 4 个 Φ11 岛）、输出轴主视图（轮廓 + 2 键槽）。
"""
import json
import math
import os
import unittest

from img3d import loops as L
from img3d import views as V

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RESTORED = os.path.join(ROOT, "out", "pdf还原")


def seg(x0, y0, x1, y1, e):
    return (x0, y0, x1, y1, e)


def rect(x0, y0, x1, y1, e=0):
    return [seg(x0, y0, x1, y0, e), seg(x1, y0, x1, y1, e + 1),
            seg(x1, y1, x0, y1, e + 2), seg(x0, y1, x0, y0, e + 3)]


def circle(cx, cy, r, e=10, n=36, one_entity=True):
    pts = [(cx + r * math.cos(2 * math.pi * i / n), cy + r * math.sin(2 * math.pi * i / n))
           for i in range(n + 1)]
    return [seg(pts[i][0], pts[i][1], pts[i + 1][0], pts[i + 1][1],
                e if one_entity else e + i) for i in range(n)]


class TestLoops(unittest.TestCase):
    def test_box_with_circle_hole(self):
        pr = L.profiles(L.build(rect(0, 0, 100, 100) + circle(50, 50, 10)))
        self.assertEqual(len(pr), 1)
        self.assertAlmostEqual(pr[0].outer.abs_area, 10000, places=3)
        self.assertEqual(len(pr[0].holes), 1)
        self.assertAlmostEqual(pr[0].holes[0].radius, 10, delta=0.2)

    def test_circle_as_separate_line_entities(self):
        """一个圆若拆成 36 根独立线段，也不能被剖面线规则切碎。"""
        pr = L.profiles(L.build(rect(0, 0, 100, 100) + circle(50, 50, 10, one_entity=False)))
        self.assertEqual(len(pr), 1)
        self.assertEqual(len(pr[0].holes), 1)
        self.assertAlmostEqual(pr[0].holes[0].radius, 10, delta=0.3)
        self.assertGreater(pr[0].holes[0].circularity, 0.98)

    def test_t_junction_splits_into_two_faces(self):
        faces = L.profiles(L.build(rect(0, 0, 100, 100) + [seg(50, 0, 50, 100, 20)]))
        self.assertEqual(len(faces), 2)
        for f in faces:
            self.assertAlmostEqual(f.outer.abs_area, 5000, places=3)

    def test_crossing_lines_make_no_loop(self):
        self.assertEqual(L.build([seg(0, 0, 100, 100, 0), seg(0, 100, 100, 0, 1)]), [])

    def test_island_inside_hole(self):
        faces = L.profiles(L.build(rect(0, 0, 100, 100) + rect(20, 20, 60, 60, 10)
                                   + rect(30, 30, 40, 40, 20)))
        self.assertEqual(len(faces), 2)
        outer = max(faces, key=lambda f: f.outer.abs_area)
        self.assertAlmostEqual(outer.outer.abs_area, 10000, places=3)
        self.assertEqual(len(outer.holes), 1)
        self.assertAlmostEqual(outer.holes[0].abs_area, 1600, places=3)
        island = min(faces, key=lambda f: f.outer.abs_area)
        self.assertAlmostEqual(island.outer.abs_area, 100, places=3)

    def test_outline_merges_faces_into_one(self):
        """被一条内部线切成两块面的方框，合并后仍是一个外轮廓、没有孔。"""
        ol = L.outline(rect(0, 0, 100, 100) + [seg(50, 0, 50, 100, 20)])
        self.assertIsNotNone(ol.outer)
        self.assertAlmostEqual(ol.outer.abs_area, 10000, places=3)
        self.assertEqual(len(ol.outer.points), 4)
        self.assertEqual(ol.holes, [])
        self.assertEqual(ol.islands, [])

    def test_outline_of_box_with_hole_and_island(self):
        ol = L.outline(rect(0, 0, 100, 100) + rect(20, 20, 60, 60, 10)
                       + rect(30, 30, 40, 40, 20))
        self.assertAlmostEqual(ol.outer.abs_area, 10000, places=3)
        self.assertEqual(len(ol.holes), 1)
        self.assertAlmostEqual(ol.holes[0].abs_area, 1600, places=3)
        self.assertEqual(len(ol.islands), 1)
        self.assertAlmostEqual(ol.islands[0].abs_area, 100, places=3)

    def test_hatch_does_not_shred_the_outline(self):
        """方框里一条带剖面线的横带：剖面线要滤掉，否则带子被切成一堆小面。

        剖面线的两端落在横带的两条边线上（真实剖面线就是这样），
        只要没滤干净，横带就会被切成若干平行四边形面。
        """
        box = rect(0, 0, 100, 100)
        band = [seg(0, 45, 100, 45, 50), seg(0, 55, 100, 55, 51)]   # 横带的两条边
        hatch = [seg(x, 45, x + 10, 55, 60 + x) for x in range(0, 90, 10)]
        segs = box + band + hatch

        mask = L.hatch_mask(segs)
        self.assertEqual(sum(mask), len(hatch))          # 剖面线全被认出
        self.assertFalse(any(mask[:6]))                  # 方框边、横带边不被误判

        ol = L.outline(segs)
        self.assertAlmostEqual(ol.outer.abs_area, 10000, places=3)
        self.assertEqual(len(ol.outer.points), 4)        # 共线点已清掉
        self.assertEqual(ol.holes, [])

        # 不滤剖面线的话，横带会被切碎；滤干净后只剩「横带的两条边」把方框分成 3 块面，
        # 合并后仍是一整个 100×100 的外轮廓（就是上面那个断言）。
        raw_faces = L.profiles(L.build(segs, drop_hatch=False))
        self.assertGreater(len(raw_faces), 3)
        self.assertEqual(len(L.profiles(L.build(segs))), 3)

    def test_dangling_45_line_is_not_a_loop(self):
        ol = L.outline(rect(0, 0, 100, 100) + [seg(40, 40, 50, 50, 30)])
        self.assertAlmostEqual(ol.outer.abs_area, 10000, places=3)
        self.assertEqual(ol.holes, [])

    def test_empty_input(self):
        self.assertEqual(L.build([]), [])
        self.assertEqual(L.profiles([]), [])
        self.assertIsNone(L.outline([]).outer)

    def test_json_safe(self):
        ol = L.outline(rect(0, 0, 100, 100) + circle(50, 50, 10))
        json.dumps(ol.to_dict(), ensure_ascii=False)


@unittest.skipUnless(os.path.isdir(RESTORED), "还没跑过 pdfcad 还原（out/pdf还原 不存在）")
class TestRealLoops(unittest.TestCase):
    def _sheet(self, name):
        p = os.path.join(RESTORED, name)
        if not os.path.exists(p):
            self.skipTest(f"缺 {name}")
        return V.recognize(p)

    def test_support_top_view_rings(self):
        """支座俯视图：底板外轮廓 + 4 个 Φ22 沉孔 + 4 个 Φ11 通孔（孔里的岛）。"""
        sheet = self._sheet("支座-还原.dxf")
        top = sheet.view("top")
        self.assertIsNotNone(top)
        ol = L.outline(sheet.geometry(top))
        self.assertIsNotNone(ol.outer)
        self.assertAlmostEqual(ol.outer.width, 213.9, delta=1.0)
        self.assertAlmostEqual(ol.outer.height, 224.9, delta=1.0)
        self.assertEqual(len(ol.holes), 4)
        for h in ol.holes:
            self.assertAlmostEqual(2 * h.radius, 21.8, delta=0.6)      # Φ22 沉孔
        self.assertEqual(len(ol.islands), 4)
        for i in ol.islands:
            self.assertAlmostEqual(2 * i.radius, 11.0, delta=0.6)      # Φ11 通孔

    def test_shaft_front_view_rings(self):
        """输出轴主视图：阶梯轴外形一个环 + 两个键槽（视图里表现为孔）。"""
        sheet = self._sheet("输出轴-还原.dxf")
        front = sheet.view("front")
        self.assertIsNotNone(front)
        ol = L.outline(sheet.geometry(front))
        self.assertIsNotNone(ol.outer)
        self.assertAlmostEqual(ol.outer.width, 34.2, delta=1.0)        # Φ32
        self.assertAlmostEqual(ol.outer.height, 163.5, delta=2.0)
        self.assertEqual(len(ol.holes), 2)                             # 两处键槽
        for h in ol.holes:
            self.assertLess(h.width, 8)                                # 都不是圆孔
            self.assertIsNone(h.radius)

    def test_faces_are_more_than_outline(self):
        """视图内部线条会把形状切成多个面——所以必须先合并，不能直接拿面当轮廓。"""
        sheet = self._sheet("支座-还原.dxf")
        top = sheet.view("top")
        faces = L.profiles(L.build(sheet.geometry(top)))
        self.assertGreater(len(faces), 1)


if __name__ == "__main__":
    unittest.main()
