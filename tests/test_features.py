# -*- coding: utf-8 -*-
"""「更少人工」新特征的单元测试：螺纹标注解析 / 倒角母线 / 键槽 / 螺孔底孔 / 孔口锥环。

**不需要 AutoCAD、不需要视觉模型、不需要真图纸**（真实图纸数值回归在 test_pipeline）。
守住项目守则：深度/数量只认读到的数字与量到的几何，读不到就不建、写 notes。
"""
import unittest

from img3d import dims as DM
from img3d import toplan as T
from img3d.plan3d import check, normalize


def _texts_8xm8():
    """支座实测版式：第一行 8×M8 ↧20，第二行 ↧22EQS（↧ 被读丢/读成 Φ）。"""
    return [DM.TextItem(box=(105.0, 649.0, 141.0, 664.0), text="8XM8"),
            DM.TextItem(box=(165.0, 649.0, 173.0, 664.0), text="Φ20"),
            DM.TextItem(box=(174.5, 649.5, 180.5, 664.0), text="20"),
            DM.TextItem(box=(137.0, 616.0, 181.0, 631.0), text="22EQS")]


class TestThreadSpecs(unittest.TestCase):
    def test_parse_count_size_and_both_depths(self):
        specs = DM.thread_specs(_texts_8xm8(), text_h=15.0)
        self.assertEqual(len(specs), 1)
        ts = specs[0]
        self.assertEqual((ts.count, ts.size), (8, 8.0))
        self.assertAlmostEqual(ts.drill_dia, 6.8)
        self.assertAlmostEqual(ts.thread_depth, 20.0)
        self.assertAlmostEqual(ts.drill_depth, 22.0)

    def test_no_depth_reads_zero_not_guess(self):
        texts = [DM.TextItem(box=(0.0, 0.0, 40.0, 15.0), text="8XM8")]
        ts = DM.thread_specs(texts, text_h=15.0)[0]
        self.assertEqual(ts.drill_depth, 0.0)
        self.assertIn("没读到深度", ts.note)

    def test_unknown_size_has_no_drill_dia(self):
        texts = [DM.TextItem(box=(0.0, 0.0, 40.0, 15.0), text="4XM7")]
        ts = DM.thread_specs(texts, text_h=15.0)[0]
        self.assertEqual(ts.drill_dia, 0.0)
        self.assertIn("底径表", ts.note)

    def test_tap_drill_table_common_sizes(self):
        self.assertAlmostEqual(DM.TAP_DRILL[6], 5.0)
        self.assertAlmostEqual(DM.TAP_DRILL[8], 6.8)
        self.assertAlmostEqual(DM.TAP_DRILL[10], 8.5)


class TestChamferEnds(unittest.TestCase):
    PADDED = [[0.0, 0.0], [0.0, 7.5], [1.0, 7.5], [154.0, 7.5],
              [155.0, 7.5], [155.0, 0.0]]

    def test_45deg_chamfer_both_ends(self):
        prof = T.chamfer_ends(self.PADDED, 1.0, 1.0)
        self.assertAlmostEqual(prof[1][1], 6.5)          # 端面高度降 C
        self.assertAlmostEqual(prof[2][1], 7.5)          # 斜边终点仍是原半径
        self.assertAlmostEqual(prof[-2][1], 6.5)
        self.assertAlmostEqual(prof[0][0], 0.0)
        self.assertAlmostEqual(prof[-1][0], 155.0)       # 总长不变

    def test_oversized_chamfer_refused(self):
        prof = T.chamfer_ends(self.PADDED, 9.0, 1.0)     # c0 > r0/2 → 左端保留
        self.assertAlmostEqual(prof[1][1], 7.5)
        self.assertAlmostEqual(prof[-2][1], 6.5)

    def test_no_pad_profile_unchanged(self):
        bare = [[0.0, 0.0], [0.0, 7.5], [155.0, 7.5], [155.0, 0.0]]
        self.assertEqual(T.chamfer_ends(bare, 1.0, 1.0), bare)

    def test_radius_at_finds_step_segment(self):
        prof = [[0, 0], [0, 7.5], [60, 7.5], [60, 11.0], [90, 11.0], [90, 0]]
        self.assertAlmostEqual(T.radius_at(prof, 75.0), 11.0)
        self.assertAlmostEqual(T.radius_at(prof, 30.0), 7.5)
        self.assertIsNone(T.radius_at(prof, 200.0))


class TestRoundedRect(unittest.TestCase):
    def test_bbox_and_ccw(self):
        pts = T.rounded_rect(214, 225, 12)
        xs = [p[0] for p in pts]
        ys = [p[1] for p in pts]
        self.assertAlmostEqual(max(xs) - min(xs), 214.0, places=3)
        self.assertAlmostEqual(max(ys) - min(ys), 225.0, places=3)
        area = sum(pts[i][0] * pts[(i + 1) % len(pts)][1]
                   - pts[(i + 1) % len(pts)][0] * pts[i][1]
                   for i in range(len(pts))) / 2
        self.assertGreater(area, 0)                      # 逆时针
        # 圆角：面积比矩形小约 (4-π)r²（内接折线近似再小一点，6 段/角 ≈ +5）
        self.assertAlmostEqual(214 * 225 - area, (4 - 3.14159265) * 144, delta=6.0)

    def test_zero_radius_is_plain_rect(self):
        self.assertEqual(T.rounded_rect(10, 20, 0), [[0, 0], [10, 0], [10, 20], [0, 20]])


class TestKeywayPlan(unittest.TestCase):
    PROF = [[0, 0], [0, 7.5], [1.0, 7.5], [154.0, 7.5], [155.0, 7.5], [155.0, 0]]

    def test_rounded_end_keyway_steps(self):
        kw = T.Keyway(u0=60.0, u1=88.0, width=6.0, depth=3.5, radius=7.5)
        plan = T.revolve_plan(self.PROF, "轴", keyways=[kw])
        normalize(plan)
        ops = [s.op for s in plan.steps]
        self.assertEqual(ops[:2], ["profile", "revolve"])
        self.assertEqual(ops.count("box"), 1)
        self.assertEqual(ops.count("cylinder"), 2)       # 两端圆头
        self.assertEqual(ops.count("boolean"), 3)
        self.assertEqual(check(plan), [])
        box = next(s for s in plan.steps if s.op == "box")
        self.assertAlmostEqual(box.corner[2], 7.5 - 3.5)  # 槽底 = 半径 − 深
        self.assertAlmostEqual(box.size[0], 28.0 - 6.0)   # 中段长 = 全长 − 宽
        self.assertTrue(any("键槽" in n for n in plan.notes))
        self.assertFalse(any("键槽" in n and "未建" in n for n in plan.notes))

    def test_no_keyway_keeps_legacy_note(self):
        plan = T.revolve_plan(self.PROF, "轴")
        self.assertTrue(any("未建" in n for n in plan.notes))

    def test_chamfered_profile_drops_chamfer_from_missing_note(self):
        prof = T.chamfer_ends(self.PROF, 1.0, 1.0)
        plan = T.revolve_plan(prof, "轴")
        missing = [n for n in plan.notes if "未建" in n]
        self.assertEqual(len(missing), 1)
        self.assertNotIn("倒角", missing[0])


class TestHousingExtras(unittest.TestCase):
    DIMS = T.HousingDims(boss_dia=138.0, boss_len=240.0, cavity_dia=116.0,
                         cavity_len=178.0, cavity_start=29.5, bore_dia=90.0,
                         bore_mouth_dia=94.0, height=140.0, axis_y=112.5)
    OUTER = [[0, 0], [214, 0], [214, 225], [0, 225]]

    def _tapped(self):
        return T.TappedHoles(offsets=[(59.0, 0.0, 3.45), (-59.0, 0.0, 3.45),
                                      (0.0, 59.0, 3.45), (0.0, -59.0, 3.45)],
                             bolt_dia=118.0, faces=2, depth=22.0, thread_size=8.0)

    def test_tapped_holes_eight_cylinders_along_x(self):
        plan = T.housing_plan(self.OUTER, 22.0, [], self.DIMS, "支座",
                              tapped=self._tapped())
        normalize(plan)
        ms = [s for s in plan.steps if s.body.startswith("m") and s.op == "cylinder"]
        self.assertEqual(len(ms), 8)
        self.assertTrue(all(s.axis == "x" for s in ms))
        self.assertTrue(all(abs(s.height - 23.0) < 1e-6 for s in ms))
        self.assertEqual(check(plan), [])
        self.assertTrue(any("8×M8 底孔" in n for n in plan.notes))
        self.assertTrue(any("螺纹牙型" in n for n in plan.notes))

    def test_bore_chamfer_two_cone_rings(self):
        plan = T.housing_plan(self.OUTER, 22.0, [], self.DIMS, "支座", bore_chamfer=2.0)
        normalize(plan)
        rings = [s for s in plan.steps if s.body in ("cl", "cr")]
        self.assertEqual([s.op for s in rings], ["revolve", "revolve"])
        for s in rings:
            self.assertEqual(check(plan), [])
            self.assertTrue(all(p[1] > 0 for p in
                                next(p for p in plan.steps if p.body == s.ref).points))
        self.assertTrue(any("孔口倒角 C2.0" in n for n in plan.notes))

    def test_no_extras_no_new_steps(self):
        base = T.housing_plan(self.OUTER, 22.0, [], self.DIMS, "支座")
        self.assertFalse(any(s.body.startswith("m") for s in base.steps))
        self.assertFalse(any(s.body in ("cl", "cr") for s in base.steps))


if __name__ == "__main__":
    unittest.main()