# -*- coding: utf-8 -*-
"""端到端回归：还原 DXF → 视图 → 环 → 建模步骤。

**不需要 AutoCAD、不需要视觉模型**——比例用 README/kb12 里已经定下来的系数
（支座 1.0006、输出轴 0.9356），所以整条链是可重复、可以放进 CI 的。
真实出图（DWG/STL）仍要 AutoCAD，不在单元测试里跑。
"""
import os
import unittest

from img3d import loops as L
from img3d import toplan as T
from img3d import views as V
from img3d.plan3d import check

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RESTORED = os.path.join(ROOT, "out", "pdf还原")

# 比例校准结果（kb/topics/12-尺寸与比例校准.md 里有推导与实测依据）
SUPPORT_K = 1.0006      # 支座：1:4，DXF 单位≈真实 mm
SHAFT_K = 0.9356        # 输出轴：缩放适配纸张，DXF 单位偏大 6.9%


@unittest.skipUnless(os.path.isdir(RESTORED), "还没跑过 pdfcad 还原（out/pdf还原 不存在）")
class TestPipeline(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.support_path = os.path.join(RESTORED, "支座-还原.dxf")
        cls.shaft_path = os.path.join(RESTORED, "输出轴-还原.dxf")

    def _need(self, path):
        if not os.path.exists(path):
            self.skipTest(f"缺 {os.path.basename(path)}")
        return path

    # ---------------------------------------------------------------- 输出轴
    def test_shaft_from_view_to_plan(self):
        sheet = V.recognize(self._need(self.shaft_path), scale=SHAFT_K)
        front = sheet.view("front")
        self.assertIsNotNone(front)
        self.assertTrue(sheet.part_hint.startswith("只有主视图"))

        ol = L.outline(sheet.geometry(front))
        axis = T.axis_of(sheet, front)
        self.assertEqual(axis.kind, "v")                       # 图上轴线竖直
        pad = T.end_pad(sheet.geometry(front), ol.outer.points, axis)
        prof = T.half_profile(ol.outer.points, axis, pad=pad)
        m = T.measure(prof)
        self.assertAlmostEqual(m["length"], 155.0, delta=1.0)   # 验收判据
        self.assertAlmostEqual(m["max_diameter"], 32.0, delta=1.0)
        self.assertGreaterEqual(m["min_radius"], 0.0)

        plan = T.revolve_plan(prof, "输出轴")
        self.assertEqual([s.op for s in plan.steps], ["profile", "revolve"])
        self.assertEqual(check(plan), [])
        self.assertAlmostEqual(plan.steps[1].axis[1][0], m["length"], places=3)

    # ---------------------------------------------------------------- 支座
    def test_support_plate_features(self):
        sheet = V.recognize(self._need(self.support_path), scale=SUPPORT_K)
        pf = T.plate_features(sheet)
        self.assertEqual((round(pf.outer_size[0], 1), round(pf.outer_size[1], 1)), (214.0, 225.0))
        self.assertAlmostEqual(pf.thickness, 22.0, delta=0.2)   # 左视图等宽横带
        self.assertEqual(len(pf.through), 4)
        self.assertEqual(len(pf.cbore_rings), 4)
        for t in pf.through:
            self.assertAlmostEqual(2 * t[2], 11.0, delta=0.6)
        for c in pf.cbore_rings:
            self.assertAlmostEqual(2 * c[2], 21.8, delta=0.6)
        # 孔心距 124 × 178（图上标注）
        xs = sorted(round(t[0]) for t in pf.through)
        ys = sorted(round(t[1]) for t in pf.through)
        self.assertAlmostEqual(xs[3] - xs[0], 124.0, delta=1.0)
        self.assertAlmostEqual(ys[3] - ys[0], 178.0, delta=1.0)

    def test_support_plate_plan(self):
        sheet = V.recognize(self._need(self.support_path), scale=SUPPORT_K)
        pf = T.plate_features(sheet)
        plan = T.plate_plan(pf.outer_points, pf.thickness, pf.through, "支座",
                            counterbores=[(c[0], c[1], c[2], 2.0) for c in pf.cbore_rings])
        ops = [s.op for s in plan.steps]
        self.assertEqual(ops[:2], ["profile", "extrude"])
        self.assertEqual(ops.count("cylinder"), 8)              # 4 通孔 + 4 沉孔
        self.assertEqual(ops.count("boolean"), 8)
        self.assertEqual(check(plan), [])
        m = T.plate_measure(pf.outer_points, pf.thickness)
        self.assertAlmostEqual(m["length"], 214.0, delta=0.5)
        self.assertAlmostEqual(m["thickness"], 22.0, delta=0.2)

    def test_support_housing_dims(self):
        """三视图推出来的箱体参数（不依赖视觉模型读文字的那几项）。"""
        sheet = V.recognize(self._need(self.support_path), scale=SUPPORT_K)
        hd = T.derive_housing(sheet, texts=[], height_hint=140.0)
        self.assertAlmostEqual(hd.boss_dia, 137.9, delta=1.0)   # 左视图最大圆
        self.assertAlmostEqual(hd.bore_dia, 89.8, delta=1.0)    # 大圆里的岛
        self.assertAlmostEqual(hd.boss_len, 239.9, delta=1.0)   # 主视图外形宽
        self.assertAlmostEqual(hd.cavity_len, 178.0, delta=1.0)  # 主视图横向孔环
        self.assertAlmostEqual(hd.height, 140.0, places=6)
        self.assertAlmostEqual(hd.axis_z, 140.0 - 137.9 / 2, delta=0.6)
        self.assertTrue(any("凸台" in e for e in hd.evidence))

    def test_support_housing_plan_axes(self):
        from img3d.dims import TextItem
        sheet = V.recognize(self._need(self.support_path), scale=SUPPORT_K)
        pf = T.plate_features(sheet)
        # 内腔直径要靠图上文字（Φ116 标在主视图内；Φ118 是左视图那边的螺栓分布圆）
        fx0, fy0, fx1, fy1 = sheet.view("front").bbox
        mx = (fx0 + fx1) / 2
        my = (fy0 + fy1) / 2
        texts = [TextItem(box=(mx, my, mx + 30, my + 15), text="Φ116"),
                 TextItem(box=(fx1 + 300, my, fx1 + 330, my + 15), text="Φ118")]
        hd = T.derive_housing(sheet, texts=texts, height_hint=140.0)
        self.assertAlmostEqual(hd.cavity_dia, 116.0, delta=0.5)

        plan = T.housing_plan(pf.outer_points, pf.thickness, pf.through, hd, "支座")
        axes = {s.body: s.axis for s in plan.steps if s.op == "cylinder" and s.body in
                ("boss", "cav", "bore")}
        self.assertEqual(axes, {"boss": "x", "cav": "x", "bore": "x"})
        self.assertEqual(check(plan), [])
        # 凸台沿 X 伸出底板两端
        boss = next(s for s in plan.steps if s.body == "boss")
        self.assertLess(boss.corner[0], 0.0)

    def test_support_height_is_auto_without_hint(self):
        """总高不给也要能定：图上候选 132/140 → 自动取最大 140（= 验收尺寸）。"""
        from img3d.dims import TextItem

        sheet = V.recognize(self._need(self.support_path), scale=SUPPORT_K)
        fx0, fy0, fx1, fy1 = sheet.view("front").bbox
        texts = [TextItem(box=(fx0 + 10, fy0 + 10, fx0 + 40, fy0 + 25), text="132"),
                 TextItem(box=(fx0 + 10, fy0 + 40, fx0 + 40, fy0 + 55), text="140")]
        hd = T.derive_housing(sheet, texts=texts, height_hint=None)
        self.assertAlmostEqual(hd.height, 140.0, delta=0.5)
        self.assertEqual(hd.height_candidates, [132.0, 140.0])
        self.assertTrue(any("取最大" in e for e in hd.evidence))
        self.assertAlmostEqual(hd.axis_z, 140.0 - hd.boss_dia / 2, delta=0.6)


    # ------------------------------------------- 「更少人工」特征（2026-11-29 实测）
    def test_shaft_keyways_and_chamfer(self):
        """键槽：主视图 2 个内环 → 宽 5.9/5.0，槽深从断面图量 ≈3.3/3.0；两端 C1。"""
        sheet = V.recognize(self._need(self.shaft_path), scale=SHAFT_K)
        front = sheet.view("front")
        ol = L.outline(sheet.geometry(front))
        axis = T.axis_of(sheet, front)
        pad = T.end_pad(sheet.geometry(front), ol.outer.points, axis)
        self.assertAlmostEqual(pad[0], 1.0, delta=0.15)     # 两端 C1（坑 12）
        self.assertAlmostEqual(pad[1], 1.0, delta=0.15)
        prof = T.chamfer_ends(T.half_profile(ol.outer.points, axis, pad=pad), pad[0], pad[1])
        self.assertLess(prof[1][1], prof[2][1])             # 左端已是 45° 斜口
        kws, notes = T.keyway_specs(sheet, front, axis, ol, prof, pad)
        self.assertEqual(len(kws), 2)
        self.assertAlmostEqual(kws[0].width, 5.9, delta=0.2)
        self.assertAlmostEqual(kws[1].width, 5.0, delta=0.2)
        self.assertAlmostEqual(kws[0].depth, 3.4, delta=0.3)  # 键 6×6 t1=3.5 量级
        self.assertAlmostEqual(kws[1].depth, 3.0, delta=0.3)  # 键 5×5 t1=3.0 量级
        plan = T.revolve_plan(prof, "输出轴", keyways=kws)
        self.assertEqual(check(plan), [])
        self.assertEqual([s.op for s in plan.steps].count("box"), 2)

    def test_support_tapped_holes_and_bore_chamfer(self):
        """左视图 4×Φ6.9 在 Φ118 分布圆上；8×M8 ↧20/↧22EQS → 2 端面 × 4；孔口 C2。"""
        from img3d.dims import TextItem
        sheet = V.recognize(self._need(self.support_path), scale=SUPPORT_K)
        hd = T.derive_housing(sheet, texts=[], height_hint=140.0)
        self.assertAlmostEqual(hd.bore_mouth_dia, 93.9, delta=0.6)
        c = (hd.bore_mouth_dia - hd.bore_dia) / 2
        self.assertAlmostEqual(c, 2.0, delta=0.3)           # 图上标 C2
        texts = [TextItem(box=(0.0, 100.0, 40.0, 115.0), text="8XM8"),
                 TextItem(box=(50.0, 100.0, 58.0, 115.0), text="20"),
                 TextItem(box=(10.0, 70.0, 50.0, 85.0), text="22EQS")]
        tapped, notes = T.tapped_holes(sheet, hd, texts, text_h=15.0)
        self.assertIsNotNone(tapped)
        self.assertEqual(len(tapped.offsets), 4)
        self.assertAlmostEqual(tapped.bolt_dia, 118.0, delta=1.0)
        self.assertEqual(tapped.faces, 2)
        self.assertAlmostEqual(tapped.depth, 22.0)
        for dy, dz, r in tapped.offsets:
            self.assertAlmostEqual((dy * dy + dz * dz) ** 0.5, 59.0, delta=0.6)
            self.assertAlmostEqual(2 * r, 6.9, delta=0.2)
        pf = T.plate_features(sheet)
        plan = T.housing_plan(pf.outer_points, pf.thickness, pf.through, hd, "支座",
                              tapped=tapped, bore_chamfer=c)
        self.assertEqual(check(plan), [])
        ms = [s for s in plan.steps if s.op == "cylinder" and s.body.startswith("m")]
        self.assertEqual(len(ms), 8)
        self.assertTrue(any(s.body == "cl" for s in plan.steps))
        self.assertTrue(any(s.body == "cr" for s in plan.steps))

    def test_support_tapped_depth_missing_is_not_built(self):
        """不猜：左视图有小圆但读不到深度 → 不建，notes 写清楚。"""
        sheet = V.recognize(self._need(self.support_path), scale=SUPPORT_K)
        hd = T.derive_housing(sheet, texts=[], height_hint=140.0)
        tapped, notes = T.tapped_holes(sheet, hd, texts=[], text_h=0.0)
        self.assertIsNone(tapped)
        self.assertTrue(any("tap_depth" in n for n in notes))


if __name__ == "__main__":
    unittest.main()
