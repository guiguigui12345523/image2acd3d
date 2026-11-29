# -*- coding: utf-8 -*-
"""视图 → 体（img3d.toplan）的回归测试：回转体分支。

不需要 AutoCAD：只验「外形环 → 轴线 → 半剖母线 → plan3d 步骤」。
真实图纸那两条要用到比例校准结果（见 kb/topics/12-尺寸与比例校准.md）。
"""
import os
import unittest

from img3d import loops as L
from img3d import toplan as T
from img3d import views as V
from img3d.plan3d import check, normalize
from img3d.views import Sheet

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RESTORED = os.path.join(ROOT, "out", "pdf还原")
# 输出轴那张图的比例校准系数：A4 1:1 → 1pt=0.3528mm，而还原时用的是 0.3771
SHAFT_SCALE = 0.9355


def box_silhouette(x0: float, x1: float, y0: float, y1: float):
    """顺时针无关紧要，给四角即可（半剖母线取「沿环的那一段」）。"""
    return [(x0, y0), (x0, y1), (x1, y1), (x1, y0)]


class TestAxis(unittest.TestCase):
    def test_vertical_and_horizontal_axis(self):
        sheet = Sheet(bbox=(0, 0, 400, 300))
        # 竖直中心线（长）在 x=200，另有一小段水平线，应判竖直
        sheet.centers = [(200, 50, 200, 250, 1), (150, 150, 250, 150, 2)]
        view = V.View(role="front", bbox=(100, 50, 300, 250))
        ax = T.axis_of(sheet, view)
        self.assertEqual(ax.kind, "v")
        self.assertAlmostEqual(ax.coord, 200, places=6)

    def test_no_centerline(self):
        sheet = Sheet(bbox=(0, 0, 100, 100))
        view = V.View(role="front", bbox=(0, 0, 100, 100))
        self.assertIsNone(T.axis_of(sheet, view))


class TestHalfProfile(unittest.TestCase):
    def test_plain_cylinder(self):
        """40 宽（Φ40）、120 长的轴：轴线竖直在 x=20。"""
        prof = T.half_profile(box_silhouette(0, 40, 0, 120), T.Axis("v", 20.0, 100))
        self.assertEqual(prof[0], [0.0, 0.0])
        self.assertEqual(prof[-1], [120.0, 0.0])
        m = T.measure(prof)
        self.assertAlmostEqual(m["length"], 120, places=3)
        self.assertAlmostEqual(m["max_diameter"], 40, places=3)
        self.assertGreaterEqual(m["min_radius"], 0.0)
        self.assertAlmostEqual(m["length"], 120, places=3)

    def test_step_order_is_preserved(self):
        """台阶两侧在同一个 u 上各有两点：必须按环的顺序走，不能排序。

        排序会得到 (40,10) 在 (40,20) 之前，把台阶面拉成斜线。
        """
        poly = [(0, 0), (0, 40), (10, 40), (10, 100), (30, 100), (30, 40), (40, 40), (40, 0)]
        prof = T.half_profile(poly, T.Axis("v", 20.0, 100))
        self.assertEqual(prof, [[0.0, 0.0], [0.0, 20.0], [40.0, 20.0],
                                [40.0, 10.0], [100.0, 10.0], [100.0, 0.0]])

    def test_horizontal_axis(self):
        """图上轴线是水平的：u=x、v=y−轴y。"""
        prof = T.half_profile(box_silhouette(0, 120, 10, 50), T.Axis("h", 30.0, 100))
        m = T.measure(prof)
        self.assertAlmostEqual(m["length"], 120, places=3)
        self.assertAlmostEqual(m["max_diameter"], 40, places=3)
        self.assertTrue(all(p[1] >= 0 for p in prof))

    def test_ring_entirely_on_one_side_raises(self):
        """外形整块落在轴线一侧 = 没有过轴点 → 轴线定错了，直接报错而不是瞎切。"""
        with self.assertRaises(T.ToPlanError):
            T.half_profile(box_silhouette(0, 40, 0, 120), T.Axis("v", 60.0, 100))

    def test_end_pad(self):
        segs = [(0, -1, 0, 121, 1), (0, -1, 40, -1, 2), (40, -1, 40, 121, 3),
                (0, 121, 40, 121, 4)]
        ring = box_silhouette(0, 40, 0, 120)
        pad = T.end_pad(segs, ring, T.Axis("v", 20.0, 100))
        self.assertAlmostEqual(pad[0], 1.0, places=6)
        self.assertAlmostEqual(pad[1], 1.0, places=6)
        prof = T.half_profile(ring, T.Axis("v", 20.0, 100), pad=pad)
        self.assertAlmostEqual(T.measure(prof)["length"], 122, places=3)


class TestPlan(unittest.TestCase):
    def test_revolve_plan_shape(self):
        prof = T.half_profile(box_silhouette(0, 40, 0, 120), T.Axis("v", 20.0, 100))
        plan = T.revolve_plan(prof, "测试轴")
        self.assertEqual([s.op for s in plan.steps], ["profile", "revolve"])
        rv = plan.steps[1]
        self.assertEqual(rv.ref, "p1")
        self.assertEqual(rv.axis, [[0, 0], [120, 0]])
        self.assertEqual(rv.angle, 360)
        self.assertEqual(check(plan), [])           # 不跨轴线、轴水平
        self.assertIn("最大直径 40.0", plan.summary)

    def test_bad_profile_raises(self):
        with self.assertRaises(T.ToPlanError):
            T.revolve_plan([[0, 0], [1, 0]], "x")
        with self.assertRaises(T.ToPlanError):
            T.half_profile([], T.Axis("v", 0.0, 1))


class TestPlate(unittest.TestCase):
    """板类分支：外形 extrude + 通孔/沉孔 subtract。"""

    def _square(self, s=100.0):
        return [[0.0, 0.0], [s, 0.0], [s, s], [0.0, s]]

    def test_plate_plan_steps_and_geometry(self):
        plan = T.plate_plan(self._square(100), 20.0,
                            holes=[(30.0, 30.0, 5.0)],
                            counterbores=[(30.0, 30.0, 10.0, 2.0)],
                            title="板")
        ops = [s.op for s in plan.steps]
        self.assertEqual(ops, ["profile", "extrude", "cylinder", "boolean",
                               "cylinder", "boolean"])
        self.assertEqual(plan.steps[1].height, 20.0)                 # 板厚
        through = plan.steps[2]
        self.assertEqual(through.radius, 5.0)
        self.assertLess(through.corner[2], 0.0)                      # 下探保证穿透
        self.assertGreaterEqual(through.corner[2] + through.height, 20.0)
        cb = plan.steps[4]
        self.assertAlmostEqual(cb.corner[2], 20.0 - 2.0 - 0.5, places=6)
        self.assertGreaterEqual(cb.corner[2] + cb.height, 20.0)      # 从顶面挖
        self.assertEqual(check(normalize(plan).steps and plan), [])
        self.assertTrue(all(s.tool == f"h1" or s.tool == f"c1"
                            for s in plan.steps if s.op == "boolean"))

    def test_boolean_follows_its_cylinder(self):
        """布尔必须紧跟造体，否则 normalize 会把步骤丢掉。"""
        plan = T.plate_plan(self._square(), 20.0,
                            holes=[(10, 10, 3), (50, 50, 3)], title="板")
        kept = normalize(plan)
        self.assertEqual(len(kept.steps), len(plan.steps))
        for i, s in enumerate(kept.steps):
            if s.op == "boolean":
                self.assertEqual(kept.steps[i - 1].body, s.tool)

    def test_depth_too_deep_is_skipped(self):
        plan = T.plate_plan(self._square(), 20.0, holes=[], title="板",
                            counterbores=[(50, 50, 10, 25)])
        self.assertEqual([s.op for s in plan.steps], ["profile", "extrude"])
        self.assertTrue(any("深度" in n for n in plan.notes))

    def test_bad_inputs(self):
        with self.assertRaises(T.ToPlanError):
            T.plate_plan([[0, 0], [1, 1]], 10.0, holes=[], title="x")
        with self.assertRaises(T.ToPlanError):
            T.plate_plan(self._square(), 0.0, holes=[], title="x")

    def test_coords_shifted_to_origin(self):
        poly = [[100.0, 200.0], [300.0, 200.0], [300.0, 500.0], [100.0, 500.0]]
        plan = T.plate_plan(poly, 22.0, holes=[(200.0, 350.0, 5.5)], title="板")
        prof = plan.steps[0].points
        self.assertAlmostEqual(min(p[0] for p in prof), 0.0, places=6)
        self.assertAlmostEqual(min(p[1] for p in prof), 0.0, places=6)
        self.assertAlmostEqual(plan.steps[2].corner[0], 100.0, places=6)   # 孔跟着平移
        self.assertAlmostEqual(plan.steps[2].corner[1], 150.0, places=6)
        m = T.plate_measure(poly, 22.0)
        self.assertAlmostEqual(m["length"], 200.0, places=6)
        self.assertAlmostEqual(m["width"], 300.0, places=6)

    def test_thickness_from_left_view_band(self):
        """板厚规则：左视图里与俯视图等宽的那条横带，其高度就是板厚。"""
        segs: list = []

        def rect(x0, y0, x1, y1):
            i = len(segs)
            for a, b in (((x0, y0), (x1, y0)), ((x1, y0), (x1, y1)),
                         ((x1, y1), (x0, y1)), ((x0, y1), (x0, y0))):
                segs.append((a[0], a[1], b[0], b[1], i))
                i += 1
            return list(range(len(segs) - 4, len(segs)))

        top_idx = rect(0, 0, 200, 300)             # 俯视图 200×300
        left_circle = []                            # 左视图：一个圆 + 一条独立横带
        cx, cy, r = 500.0, 220.0, 69.0
        import math
        for k in range(36):
            a0 = 2 * math.pi * k / 36
            a1 = 2 * math.pi * (k + 1) / 36
            left_circle.append((cx + r * math.cos(a0), cy + r * math.sin(a0),
                                cx + r * math.cos(a1), cy + r * math.sin(a1), 900 + k))
        band_start = len(segs)
        segs.extend(left_circle)
        base = len(segs)
        for k, (a, b) in enumerate((((388.0, 100.0), (588.0, 100.0)),
                                    ((588.0, 100.0), (588.0, 125.0)),
                                    ((588.0, 125.0), (388.0, 125.0)),
                                    ((388.0, 125.0), (388.0, 100.0)))):
            segs.append((a[0], a[1], b[0], b[1], base + k))

        sheet = Sheet(bbox=(0, 0, 600, 400), segments=segs)
        sheet.views = [
            V.View(role="top", bbox=(0, 0, 200, 300), segments=top_idx),
            V.View(role="left", bbox=(388, 100, 588, 300),
                   segments=list(range(band_start, len(segs)))),
        ]
        th, why = T.plate_thickness(sheet)
        self.assertIsNotNone(th, why)
        self.assertAlmostEqual(th, 25.0, places=3)
        self.assertIn("宽相等", why)


def _fat_sheet(with_left_band: bool = True):
    """合成一张「俯视图 200×200 + 左视图」的 Sheet，用来测 plate_features。

    俯视图里放两个孔：左边一个单圆（通孔），右边一对同心圆（Φ40 沉孔口 + Φ20 通孔）。
    """
    import math

    segs: list = []

    def rect(x0, y0, x1, y1):
        i0 = len(segs)
        for a, b in (((x0, y0), (x1, y0)), ((x1, y0), (x1, y1)),
                     ((x1, y1), (x0, y1)), ((x0, y1), (x0, y0))):
            segs.append((a[0], a[1], b[0], b[1], len(segs)))
        return list(range(i0, len(segs)))

    def circle(cx, cy, r, n=36):
        i0 = len(segs)
        for k in range(n):
            a0 = 2 * math.pi * k / n
            a1 = 2 * math.pi * (k + 1) / n
            segs.append((cx + r * math.cos(a0), cy + r * math.sin(a0),
                         cx + r * math.cos(a1), cy + r * math.sin(a1), len(segs)))
        return list(range(i0, len(segs)))

    top_outer = rect(0, 0, 200, 200)
    top_hole = circle(50, 50, 10)                    # 单圆 → 通孔
    top_cb_outer = circle(150, 150, 20)              # 沉孔口
    top_cb_inner = circle(150, 150, 10)              # 沉孔里的通孔
    top_idx = top_outer + top_hole + top_cb_outer + top_cb_inner

    left_idx = circle(500, 220, 69)                  # 左视图：一个圆
    band_i0 = len(segs)
    left_idx += rect(388, 100, 588, 125)             # 加一条独立横带 200×25
    left_idx += list(range(band_i0, len(segs)))

    sheet = Sheet(bbox=(0, 0, 600, 400), segments=segs)
    sheet.views = [
        V.View(role="top", bbox=(0, 0, 200, 200), segments=top_idx),
        V.View(role="left", bbox=(388, 100, 588, 300), segments=left_idx),
    ]
    return sheet


class TestPlateFeatures(unittest.TestCase):
    def test_holes_split_into_through_and_counterbore(self):
        pf = T.plate_features(_fat_sheet())
        self.assertEqual(pf.outer_size, (200.0, 200.0))
        self.assertEqual(len(pf.through), 2, pf.to_dict())
        self.assertEqual(len(pf.cbore_rings), 1)
        r = sorted(t[2] for t in pf.through)
        self.assertAlmostEqual(r[0], 10.0, delta=0.2)
        self.assertAlmostEqual(r[1], 10.0, delta=0.2)
        self.assertAlmostEqual(pf.cbore_rings[0][2], 20.0, delta=0.3)
        # 坐标已经平移到外形左下角为原点；孔的顺序按面积排，不假定次序
        self.assertAlmostEqual(min(p[0] for p in pf.outer_points), 0.0, places=6)
        self.assertAlmostEqual(min(p[1] for p in pf.outer_points), 0.0, places=6)
        xs = sorted(round(t[0]) for t in pf.through)
        self.assertEqual(xs, [50, 150])

    def test_thickness_comes_from_left_band(self):
        pf = T.plate_features(_fat_sheet())
        self.assertIsNotNone(pf.thickness)
        self.assertAlmostEqual(pf.thickness, 25.0, delta=0.2)
        self.assertIn("宽相等", pf.thickness_why)

    def test_thickness_override(self):
        pf = T.plate_features(_fat_sheet(), thickness=18.0)
        self.assertAlmostEqual(pf.thickness, 18.0)
        self.assertIn("命令行", pf.thickness_why)

    def test_missing_view(self):
        sheet = _fat_sheet()
        sheet.views = [v for v in sheet.views if v.role != "top"]
        pf = T.plate_features(sheet)
        self.assertEqual(pf.outer_points, [])
        self.assertTrue(pf.notes)


class TestHousing(unittest.TestCase):
    """箱体件：底板 + 卧式凸台（union）− 内腔 − 主孔。"""

    def _dims(self, height=140.0):
        return T.HousingDims(boss_dia=138.0, boss_len=240.0, cavity_dia=116.0,
                             cavity_len=178.0, cavity_start=49.0, bore_dia=90.0,
                             height=height, axis_y=112.5)

    def test_steps_and_axes(self):
        poly = [[0, 0], [214, 0], [214, 225], [0, 225]]
        plan = T.housing_plan(poly, 22.0, holes=[(50.0, 50.0, 5.5)], dims=self._dims(),
                              title="箱体")
        ops = [s.op for s in plan.steps]
        self.assertEqual(ops[:2], ["profile", "extrude"])
        # 凸台/内腔/主孔都必须沿 X，否则造出来是竖的
        by_body = {s.body: s for s in plan.steps if s.op == "cylinder"}
        for b in ("boss", "cav", "bore"):
            self.assertEqual(by_body[b].axis, "x", b)
        self.assertEqual(by_body["h1"].axis, "z")            # 底板上的通孔还是竖的
        # union 紧跟凸台；subtract 紧跟内腔/主孔
        idx = {s.body: i for i, s in enumerate(plan.steps) if s.body}
        self.assertEqual(plan.steps[idx["boss"] + 1].tool, "boss")
        self.assertEqual(plan.steps[idx["cav"] + 1].how, "subtract")
        self.assertEqual(plan.steps[idx["bore"] + 1].how, "subtract")
        self.assertEqual(check(plan), [])

    def test_axis_height_and_length(self):
        d = self._dims(140.0)
        self.assertAlmostEqual(d.axis_z, 140.0 - 69.0, places=6)   # 顶面 = 总高
        poly = [[0, 0], [214, 0], [214, 225], [0, 225]]
        plan = T.housing_plan(poly, 22.0, holes=[], dims=d, title="箱体")
        boss = next(s for s in plan.steps if s.body == "boss")
        self.assertAlmostEqual(boss.radius, 69.0, places=6)
        self.assertAlmostEqual(boss.height, 240.0, places=6)
        # 凸台比底板长 → 两端各探出 (240-214)/2
        self.assertAlmostEqual(boss.corner[0], -13.0, places=6)
        self.assertAlmostEqual(boss.corner[2], 71.0, places=6)

    def test_without_bore_or_cavity(self):
        d = T.HousingDims(boss_dia=138.0, boss_len=240.0, height=140.0, axis_y=112.5)
        poly = [[0, 0], [200, 0], [200, 200], [0, 200]]
        plan = T.housing_plan(poly, 20.0, holes=[], dims=d, title="箱体")
        bodies = [s.body for s in plan.steps if s.body]
        self.assertIn("boss", bodies)
        self.assertNotIn("cav", bodies)
        self.assertNotIn("bore", bodies)


@unittest.skipUnless(os.path.isdir(RESTORED), "还没跑过 pdfcad 还原（out/pdf还原 不存在）")
class TestRealShaft(unittest.TestCase):
    def _sheet(self):
        p = os.path.join(RESTORED, "输出轴-还原.dxf")
        if not os.path.exists(p):
            self.skipTest("缺输出轴-还原.dxf")
        return V.recognize(p, scale=SHAFT_SCALE)

    def test_shaft_profile_matches_drawing(self):
        """验收判据：总长 155±1、最大直径 Φ32±1（校准后真实 mm）。"""
        sheet = self._sheet()
        view = sheet.view("front")
        self.assertIsNotNone(view)
        ol = L.outline(sheet.geometry(view))
        ax = T.axis_of(sheet, view)
        self.assertEqual(ax.kind, "v")                       # 图上轴线竖直
        pad = T.end_pad(sheet.geometry(view), ol.outer.points, ax)
        prof = T.half_profile(ol.outer.points, ax, pad=pad)
        m = T.measure(prof)
        self.assertAlmostEqual(m["length"], 155.0, delta=1.0)
        self.assertAlmostEqual(m["max_diameter"], 32.0, delta=1.0)
        self.assertGreaterEqual(m["min_radius"], 0.0)        # REVOLVE 不能跨轴线
        plan = T.revolve_plan(prof, "输出轴")
        self.assertEqual(check(plan), [])

    def test_ring_is_shorter_than_view_by_chamfers(self):
        """外形环比视图总长短 2mm：两端各约 1mm 的倒角线没并进环。"""
        sheet = self._sheet()
        view = sheet.view("front")
        ol = L.outline(sheet.geometry(view))
        ax = T.axis_of(sheet, view)
        pad = T.end_pad(sheet.geometry(view), ol.outer.points, ax)
        self.assertAlmostEqual(pad[0], 1.0, delta=0.3)
        self.assertAlmostEqual(pad[1], 1.0, delta=0.3)


if __name__ == "__main__":
    unittest.main()
