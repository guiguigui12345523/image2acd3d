# -*- coding: utf-8 -*-
"""3D 骨架的回归测试：不依赖 AutoCAD，只校验模型与脚本生成。"""
import os
import tempfile
import unittest

from img3d import script as S
from img3d.plan3d import Plan3D, Step3D, check, normalize


def shaft() -> Plan3D:
    half = [[0, 0], [0, 7.5], [40, 7.5], [40, 11], [70, 11], [70, 8.5],
            [95, 8.5], [95, 7.5], [155, 7.5], [155, 0]]
    return Plan3D(title="轴", steps=[
        Step3D(op="profile", body="p1", points=half),
        Step3D(op="revolve", body="b1", ref="p1", axis=[[0, 0], [155, 0]], angle=360),
    ])


class TestNormalize(unittest.TestCase):
    def test_revolve_needs_profile(self):
        p = Plan3D(steps=[Step3D(op="revolve", body="b1", ref="nope",
                                 axis=[[0, 0], [10, 0]])])
        normalize(p)
        self.assertEqual(len(p.steps), 0)
        self.assertTrue(any("不存在的轮廓" in n for n in p.notes))

    def test_boolean_tool_must_be_last(self):
        p = Plan3D(steps=[
            Step3D(op="box", body="b1", corner=[0, 0, 0], size=[10, 10, 10]),
            Step3D(op="cylinder", body="c1", corner=[1, 1, 0], radius=1, height=20),
            Step3D(op="cylinder", body="c2", corner=[5, 5, 0], radius=1, height=20),
            Step3D(op="boolean", how="subtract", target="b1", tool="c1"),   # c1 不是最后一个
        ])
        normalize(p)
        self.assertEqual([s.op for s in p.steps], ["box", "cylinder", "cylinder"])
        self.assertTrue(any("不是刚创建" in n for n in p.notes))

    def test_extrude_height_positive(self):
        p = Plan3D(steps=[
            Step3D(op="profile", body="p1", points=[[0, 0], [1, 0], [1, 1]]),
            Step3D(op="extrude", body="b1", ref="p1", height=0),
        ])
        normalize(p)
        self.assertEqual([s.op for s in p.steps], ["profile"])


class TestScript(unittest.TestCase):
    def test_revolve_sequence_and_no_trailing_blank(self):
        lines = S.plan_lines(shaft())
        i = lines.index("_.REVOLVE")
        self.assertEqual(lines[i + 1], "_L")
        self.assertEqual(lines[i + 2], "")          # 结束选择
        self.assertEqual(lines[i + 3], "0,0")
        self.assertEqual(lines[i + 4], "155,0")
        self.assertEqual(lines[i + 5], "360")
        # 角度之后不能再有空行（会被当成重复上一条命令）
        self.assertNotEqual(lines[i + 6], "")

    def test_profile_drawn_once(self):
        lines = S.plan_lines(shaft())
        self.assertEqual(lines.count("_.PLINE"), 1)

    def test_setup_uses_underscore_keywords(self):
        lines = S.plan_lines(shaft())
        self.assertIn("_.-LAYER", lines)
        self.assertIn("_.DELOBJ", lines)      # 轮廓用完即删，STLOUT 才不会选到多段线

    def test_scr_ends_with_quit(self):
        p = shaft()
        txt = S.build_scr(p, r"C:\tmp\out.dwg")
        self.assertTrue(txt.rstrip().endswith("Y"))
        self.assertIn("_.SAVEAS", txt)

    def test_write_scr_gbk(self):
        p = shaft()
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "a.scr")
            S.write_scr(p, path, os.path.join(d, "o.dwg"))
            with open(path, "rb") as f:
                raw = f.read()
            self.assertIn(b"_.REVOLVE", raw)


class TestCheck(unittest.TestCase):
    def test_negative_y_flagged(self):
        p = Plan3D(steps=[
            Step3D(op="profile", body="p1", points=[[0, -1], [10, -1], [10, 5]]),
            Step3D(op="revolve", body="b1", ref="p1", axis=[[0, 0], [10, 0]]),
        ])
        issues = check(p)
        self.assertTrue(any("跨过轴线" in i for i in issues))

    def test_slanted_axis_flagged(self):
        p = Plan3D(steps=[
            Step3D(op="profile", body="p1", points=[[0, 0], [0, 5], [10, 5]]),
            Step3D(op="revolve", body="b1", ref="p1", axis=[[0, 0], [10, 5]]),
        ])
        self.assertTrue(any("水平轴" in i for i in check(p)))


if __name__ == "__main__":
    unittest.main()
