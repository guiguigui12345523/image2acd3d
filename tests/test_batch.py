# -*- coding: utf-8 -*-
"""批量出图（`img3d/batch.py`）的单元测试。

**不需要 AutoCAD、不需要视觉模型、不需要真图纸**：PDF 还原 / 视图识别 / 校准 /
出图全部用假依赖注入（`batch.Deps`），所以这条批量链在 CI 里也能跑。

覆盖的是批量的骨架性质：一件失败不影响整批、判不出就跳过并写原因与建议、
每件参数表、模型读数缓存、STL 包围盒自检、清单内容。
真实图纸的数值回归在 `test_pipeline.py` 里。
"""
import json
import os
import struct
import tempfile
import unittest
from unittest import mock

from img3d import batch as B
from img3d import toplan as T


# ---------------------------------------------------------------- 假依赖
def make_sheet(complete=True, centerline="", rect=(0.0, 0.0, 100.0, 60.0)):
    """一张最小可用的假 Sheet：一个矩形外轮廓，可选带中心线。"""
    x0, y0, x1, y1 = rect

    class FakeView:
        role = "top" if complete else "front"
        name = "俯视图" if complete else "主视图"
        bbox = rect
        segments = [0, 1, 2, 3]
        centerline_axis = centerline

        @property
        def width(self):
            return x1 - x0

        @property
        def height(self):
            return y1 - y0

    segs = [(x0, y0, x1, y0, 0), (x1, y0, x1, y1, 1),
            (x1, y1, x0, y1, 2), (x0, y1, x0, y0, 3)]
    view = FakeView()
    views = [view]
    if complete:                      # 板类路线要 sheet.complete；用同一块冒充另外两个视图
        for role in ("front", "left"):
            v = FakeView()
            v.role = role
            views.append(v)

    view_list = views
    is_complete = complete

    class FakeSheet:
        segments = segs
        views = view_list
        complete = is_complete

        def view(self, role):
            for v in self.views:
                if v.role == role:
                    return v
            return None

        def geometry(self, v):
            return [self.segments[i] for i in v.segments]

    return FakeSheet()


def make_stl(path, size=(100.0, 60.0, 10.0), faces=60):
    """写一个合法的二进制 STL（面数、包围盒都按 size 摆）。"""
    w, h, d = size
    tri = [(0, 0, 0), (w, 0, 0), (0, h, d)]
    body = b""
    for _ in range(faces):
        body += struct.pack("<3f", 0.0, 0.0, 0.0)
        for x, y, z in tri:
            body += struct.pack("<3f", x, y, z)
        body += struct.pack("<H", 0)
    with open(path, "wb") as f:
        f.write(b"\0" * 80 + struct.pack("<I", faces) + body)
    return path


class FakeResult:
    def __init__(self, ok=True, path="", error=""):
        self.ok, self.path, self.error = ok, path, error


class FakeCal:
    def __init__(self, k=2.0, n=3, spread=0.01, trusted=True):
        self.k = k
        self.samples = [0] * n
        self.spread = spread
        self.trusted = trusted


def fake_deps(sheet=None, *, convert_error=None, execute=None, calibrate=None,
              read_texts=None):
    """一套假依赖：写一个假 DXF、识别成给定 sheet、出图写假 DWG+STL。"""
    def _convert(pdf, dxf, **_kw):
        if convert_error:
            raise RuntimeError(convert_error)
        with open(dxf, "w", encoding="utf-8") as f:
            f.write("0\nSECTION\n")            # 内容无所谓，后面识别是假的
        return {"entities": 42}

    def _execute(plan, dwg, stl=None, **_kw):
        with open(dwg, "wb") as f:
            f.write(b"AC1032" + b"\0" * 4096)
        if stl:
            make_stl(stl)
        return FakeResult(ok=True, path=dwg)

    return B.Deps(convert=_convert, recognize=lambda *a, **k: sheet,
                  calibrate=calibrate, read_texts=read_texts,
                  execute=execute or _execute)


# ---------------------------------------------------------------- 工具与判定
class TestHelpers(unittest.TestCase):
    def test_find_pdfs_sorted_and_recursive(self):
        with tempfile.TemporaryDirectory() as d:
            os.makedirs(os.path.join(d, "sub"))
            for n in ("b.pdf", "a.pdf", "note.txt"):
                open(os.path.join(d, n), "wb").close()
            open(os.path.join(d, "sub", "c.pdf"), "wb").close()

            top = B.find_pdfs(d)
            self.assertEqual([os.path.basename(p) for p in top], ["a.pdf", "b.pdf"])

            deep = B.find_pdfs(d, recurse=True)
            self.assertEqual([os.path.basename(p) for p in deep],
                             ["a.pdf", "b.pdf", "c.pdf"])

    def test_find_pdfs_accepts_a_single_file(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "x.pdf")
            open(p, "wb").close()
            self.assertEqual(B.find_pdfs(p), [p])

    def test_find_pdfs_missing_dir_is_empty(self):
        self.assertEqual(B.find_pdfs(os.path.join("Z:", "不存在")), [])

    def test_stl_bbox_counts_faces_and_size(self):
        with tempfile.TemporaryDirectory() as d:
            p = make_stl(os.path.join(d, "x.stl"), size=(10.0, 20.0, 30.0), faces=12)
            faces, bb = B.stl_bbox(p)
            self.assertEqual(faces, 12)
            for got, want in zip(bb, (10.0, 20.0, 30.0)):
                self.assertAlmostEqual(got, want, places=4)

    def test_classify_routes(self):
        route, why = B.classify(make_sheet(complete=True))
        self.assertEqual(route, "plate")
        self.assertIn("三视图", why)

        route, why = B.classify(make_sheet(complete=True), kind=B.KIND_HOUSING)
        self.assertEqual(route, "housing")
        self.assertIn("箱体", why)

        route, why = B.classify(make_sheet(complete=False, centerline="v"))
        self.assertEqual(route, "revolve")
        self.assertIn("中心线", why)

        route, why = B.classify(make_sheet(complete=False, centerline=""))
        self.assertIsNone(route)
        self.assertIn("判不出路线", why)

    def test_classify_without_views(self):
        sheet = make_sheet(complete=False, centerline="v")
        sheet.views = []
        sheet.complete = False
        route, why = B.classify(sheet)
        self.assertIsNone(route)
        self.assertIn("一张视图都没认出来", why)

    def test_housing_hint_is_silent_for_a_plain_plate(self):
        """矩形俯视图/左视图（没有凸台大圆）不该被说成箱体。"""
        self.assertEqual(B.housing_hint(make_sheet()), "")

    def test_housing_hint_reports_boss_and_cavity(self):
        dims = T.HousingDims(boss_dia=138.0, cavity_len=178.0, height_candidates=[132.0, 140.0])
        with mock.patch.object(T, "derive_housing", return_value=dims):
            hint = B.housing_hint(make_sheet())
        self.assertIn("疑似箱体", hint)
        self.assertIn("Φ138", hint)
        self.assertIn("--kind plate", hint)

    def test_classify_auto_routes_to_housing(self):
        """auto 档：看着像箱体就自己走箱体，不用再让人指定 --kind。"""
        dims = T.HousingDims(boss_dia=138.0, cavity_len=178.0)
        with mock.patch.object(T, "derive_housing", return_value=dims):
            route, why = B.classify(make_sheet(), kind=B.KIND_AUTO)
        self.assertEqual(route, B.KIND_HOUSING)
        self.assertIn("自动判为箱体", why)

    def test_housing_hint_ignores_small_circles(self):
        """左视图只有 Φ22 小孔（凸台直径 < 短边 40%）时不该报箱体。"""
        dims = T.HousingDims(boss_dia=22.0, cavity_len=178.0)
        with mock.patch.object(T, "derive_housing", return_value=dims):
            self.assertEqual(B.housing_hint(make_sheet()), "")


# ---------------------------------------------------------------- 参数表
class TestPartsFile(unittest.TestCase):
    def test_load_parts(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "parts.json")
            with open(p, "w", encoding="utf-8") as f:
                json.dump({"支座": {"kind": "housing", "height": 140},
                           "旧件": {"skip": "图纸缺俯视图"}}, f, ensure_ascii=False)
            specs = B.load_parts(p)
        self.assertEqual(specs["支座"], {"kind": "housing", "height": 140})
        self.assertEqual(specs["旧件"]["skip"], "图纸缺俯视图")

    def test_load_parts_rejects_unknown_key(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "parts.json")
            with open(p, "w", encoding="utf-8") as f:
                json.dump({"支座": {"heigth": 140}}, f)       # 故意拼错
            with self.assertRaises(ValueError) as ctx:
                B.load_parts(p)
        self.assertIn("heigth", str(ctx.exception))

    def test_load_parts_rejects_bad_kind(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "parts.json")
            with open(p, "w", encoding="utf-8") as f:
                json.dump({"支座": {"kind": "platee"}}, f)
            with self.assertRaises(ValueError) as ctx:
                B.load_parts(p)
        self.assertIn("kind", str(ctx.exception))

    def test_load_parts_accepts_bom(self):
        """记事本/VS Code 存的中文 JSON 常带 BOM，别让用户为这个报错。"""
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "parts.json")
            with open(p, "w", encoding="utf-8-sig") as f:
                json.dump({"支座": {"height": 140}}, f, ensure_ascii=False)
            self.assertEqual(B.load_parts(p)["支座"]["height"], 140)

    def test_apply_spec_only_touches_known_fields(self):
        opt = B.BatchOptions(thickness=10.0)
        new = B.apply_spec(opt, {"kind": "housing", "height": 140,
                                 "skip": "x", "note": "y"})
        self.assertEqual(new.kind, "housing")
        self.assertEqual(new.height, 140)
        self.assertEqual(new.thickness, 10.0)      # 没写的沿用全局
        self.assertEqual(opt.kind, "auto")         # 原对象不动（默认 auto）


# ---------------------------------------------------------------- 单件
class TestBuildPart(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = self.tmp.name
        self.pdf = os.path.join(self.root, "支座.pdf")
        open(self.pdf, "wb").close()
        self.opt = B.BatchOptions(out_dir=os.path.join(self.root, "out"), scale=1.0,
                                  thickness=10.0, stl=True)

    def test_plate_route_end_to_end(self):
        r = B.build_part(self.pdf, fake_deps(make_sheet()), self.opt)
        self.assertEqual(r.status, B.STATUS_OK, r.reason)
        self.assertEqual(r.route, "plate")
        self.assertEqual(r.k, 1.0)
        self.assertTrue(os.path.exists(r.dwg))
        self.assertTrue(os.path.exists(r.plan_json))
        self.assertEqual(r.faces, 60)
        self.assertAlmostEqual(r.size[0], 100.0, places=1)
        self.assertAlmostEqual(r.size[1], 60.0, places=1)
        self.assertAlmostEqual(r.size[2], 10.0, places=1)

    def test_convert_failure_is_recorded_not_raised(self):
        r = B.build_part(self.pdf, fake_deps(None, convert_error="扫描件没有矢量路径"),
                         self.opt)
        self.assertEqual(r.status, B.STATUS_FAIL)
        self.assertIn("PDF 还原失败", r.reason)
        self.assertIn("扫描件", r.reason)
        self.assertIn("扫描件", r.hint)

    def test_unknown_route_is_skipped_with_hint(self):
        sheet = make_sheet(complete=False, centerline="")
        r = B.build_part(self.pdf, fake_deps(sheet), self.opt)
        self.assertEqual(r.status, B.STATUS_SKIP)
        self.assertIn("判不出路线", r.reason)
        self.assertIn("人工确认", r.hint)

    def test_thickness_missing_is_skipped_with_reason(self):
        opt = B.BatchOptions(out_dir=self.opt.out_dir, scale=1.0)   # 不给板厚
        sheet = make_sheet()
        sheet.views = [v for v in sheet.views if v.role != "left"]  # 没有左视图 → 板厚推不出
        r = B.build_part(self.pdf, fake_deps(sheet), opt)
        self.assertEqual(r.status, B.STATUS_SKIP)
        self.assertIn("板厚定不了", r.reason)
        self.assertIn("thickness", r.hint)

    def test_housing_without_height_is_skipped(self):
        opt = B.BatchOptions(out_dir=self.opt.out_dir, scale=1.0, thickness=10.0,
                             kind=B.KIND_HOUSING)
        r = B.build_part(self.pdf, fake_deps(make_sheet()), opt)
        self.assertEqual(r.status, B.STATUS_SKIP)
        self.assertIn("一个数字都没读到", r.reason)
        self.assertIn("height", r.hint)

    def test_calibration_failure_falls_back_to_1(self):
        class Cal:
            k = None
            samples = []
            spread = 0.0
            trusted = False

        deps = fake_deps(make_sheet(), calibrate=lambda pdf, dxf: Cal())
        opt = B.BatchOptions(out_dir=self.opt.out_dir, thickness=10.0)  # scale=None → 校准
        r = B.build_part(self.pdf, deps, opt)
        self.assertEqual(r.status, B.STATUS_OK, r.reason)
        self.assertEqual(r.k, 1.0)
        self.assertIn("校准失败", r.k_why)

    def test_build_false_keeps_plan_only(self):
        opt = B.BatchOptions(out_dir=self.opt.out_dir, scale=1.0, thickness=10.0,
                             build=False)
        r = B.build_part(self.pdf, fake_deps(make_sheet()), opt)
        self.assertEqual(r.status, B.STATUS_OK)
        self.assertTrue(os.path.exists(r.plan_json))
        self.assertEqual(r.dwg, "")
        self.assertFalse(os.path.exists(os.path.join(self.opt.out_dir, "支座", "支座.dwg")))

    def test_execute_failure_is_recorded(self):
        def boom(plan, dwg, stl=None, **_kw):
            return FakeResult(ok=False, error="accoreconsole 退出码 1")

        r = B.build_part(self.pdf, fake_deps(make_sheet(), execute=boom), self.opt)
        self.assertEqual(r.status, B.STATUS_FAIL)
        self.assertIn("accoreconsole", r.reason)
        self.assertIn("probe3d", r.hint)

    def test_spec_skip_and_note(self):
        r = B.build_part(self.pdf, fake_deps(make_sheet()), self.opt,
                         spec={"skip": "图纸缺俯视图", "note": "客户说这版作废"})
        self.assertEqual(r.status, B.STATUS_SKIP)
        self.assertIn("图纸缺俯视图", r.reason)
        self.assertIn("客户说这版作废", r.notes)
        self.assertEqual(r.route, "")

    def test_spec_kind_housing_applies(self):
        dims = T.HousingDims(boss_dia=100.0, boss_len=100.0, cavity_dia=80.0,
                             cavity_len=60.0, bore_dia=50.0, height=140.0)
        with mock.patch.object(T, "derive_housing", return_value=dims):
            r = B.build_part(self.pdf, fake_deps(make_sheet()), self.opt,
                             spec={"kind": "housing", "height": 140.0})
        self.assertEqual(r.route, "housing")
        self.assertEqual(r.status, B.STATUS_OK, r.reason)

    def test_housing_without_texts_is_skipped_not_guessed(self):
        """--no-vlm 拿不到内腔 Φ 时宁可跳过，也不要造一个没有内腔的箱体。"""
        opt = B.BatchOptions(out_dir=self.opt.out_dir, scale=1.0, thickness=10.0,
                             kind=B.KIND_HOUSING, read_text=False)
        dims = T.HousingDims(boss_dia=100.0, boss_len=100.0, cavity_dia=0.0,
                             cavity_len=60.0, bore_dia=50.0, height=140.0)
        with mock.patch.object(T, "derive_housing", return_value=dims):
            r = B.build_part(self.pdf, fake_deps(make_sheet()), opt)
        self.assertEqual(r.status, B.STATUS_SKIP)
        self.assertIn("内腔", r.reason)


# ---------------------------------------------------------------- 缓存
class TestCache(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = self.tmp.name
        self.pdf = os.path.join(self.root, "支座.pdf")
        open(self.pdf, "wb").close()
        self.opt = B.BatchOptions(out_dir=os.path.join(self.root, "out"), thickness=10.0)

    def test_calibration_is_cached_between_runs(self):
        calls = []

        def cal(pdf, dxf):
            calls.append(1)
            return FakeCal(k=2.0)

        deps = fake_deps(make_sheet(), calibrate=cal)
        r1 = B.build_part(self.pdf, deps, self.opt)
        r2 = B.build_part(self.pdf, deps, self.opt)
        self.assertEqual(r1.status, B.STATUS_OK)
        self.assertEqual(r2.status, B.STATUS_OK)
        self.assertEqual(len(calls), 1)                 # 第二次用缓存
        self.assertAlmostEqual(r2.k, 2.0)
        self.assertIn("校准", r2.k_why)

    def test_no_cache_forces_a_second_read(self):
        calls = []

        def cal(pdf, dxf):
            calls.append(1)
            return FakeCal(k=2.0)

        opt = B.BatchOptions(out_dir=self.opt.out_dir, thickness=10.0, cache=False)
        deps = fake_deps(make_sheet(), calibrate=cal)
        B.build_part(self.pdf, deps, opt)
        B.build_part(self.pdf, deps, opt)
        self.assertEqual(len(calls), 2)

    def test_calibration_result_reused_after_texts_change(self):
        """文字读数变了不该连带把校准作废（两个缓存各自独立）。"""
        calls = []

        def cal(pdf, dxf):
            calls.append(1)
            return FakeCal(k=2.0)

        deps = fake_deps(make_sheet(), calibrate=cal)
        B.build_part(self.pdf, deps, self.opt)
        deps.read_texts = lambda pdf, dxf: []           # 换掉文字读取
        B.build_part(self.pdf, deps, self.opt)
        self.assertEqual(len(calls), 1)

    def test_cache_invalidated_when_pdf_changes(self):
        calls = []

        def cal(pdf, dxf):
            calls.append(1)
            return FakeCal(k=2.0)

        deps = fake_deps(make_sheet(), calibrate=cal)
        B.build_part(self.pdf, deps, self.opt)
        with open(self.pdf, "ab") as f:                 # 图纸换了
            f.write(b"%PDF-1.7 changed")
        B.build_part(self.pdf, deps, self.opt)
        self.assertEqual(len(calls), 2)


# ---------------------------------------------------------------- 整批
class TestRunBatch(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = self.tmp.name
        self.src = os.path.join(self.root, "图")
        os.makedirs(self.src)
        for n in ("支座.pdf", "输出轴.pdf"):
            open(os.path.join(self.src, n), "wb").close()
        self.opt = B.BatchOptions(out_dir=os.path.join(self.root, "out"), scale=1.0,
                                  thickness=10.0)

    def _read(self, *parts):
        with open(os.path.join(self.opt.out_dir, *parts), encoding="utf-8") as f:
            return f.read()

    def test_one_bad_part_does_not_stop_the_batch(self):
        good = make_sheet()
        bad = make_sheet(complete=False, centerline="")

        def recognize(path, **_kw):
            return bad if "输出轴" in path else good

        deps = fake_deps(good)
        deps.recognize = recognize
        results = B.run_batch(self.src, deps, self.opt, log=lambda s: None)

        self.assertEqual([r.status for r in results], [B.STATUS_OK, B.STATUS_SKIP])
        md = self._read("清单.md")
        self.assertIn("共 2 件：成功 1 / 跳过 1 / 失败 0", md)
        self.assertIn("| 支座 |", md)
        self.assertIn("判不出路线", md)
        self.assertIn("## 下一步", md)                  # 跳过件给出下一步
        self.assertIn("--parts", md)

        with open(os.path.join(self.opt.out_dir, "batch.json"), encoding="utf-8") as f:
            data = json.load(f)
        self.assertEqual(data["counts"], {"ok": 1, "skip": 1, "fail": 0})
        self.assertEqual(data["parts"][0]["hint"], "")

    def test_parts_file_drives_a_mixed_directory(self):
        parts = os.path.join(self.root, "parts.json")
        with open(parts, "w", encoding="utf-8") as f:
            json.dump({"输出轴": {"skip": "缺俯视图，待客户补图"}}, f, ensure_ascii=False)
        opt = B.BatchOptions(out_dir=self.opt.out_dir, scale=1.0, thickness=10.0,
                             parts=parts)
        results = B.run_batch(self.src, fake_deps(make_sheet()), opt, log=lambda s: None)
        status = {r.name: r.status for r in results}
        self.assertEqual(status, {"支座": B.STATUS_OK, "输出轴": B.STATUS_SKIP})
        self.assertIn("缺俯视图", self._read("清单.md"))

    def test_empty_dir_returns_nothing(self):
        empty = os.path.join(self.root, "空")
        os.makedirs(empty)
        self.assertEqual(
            B.run_batch(empty, fake_deps(make_sheet()), self.opt, log=lambda s: None), [])

    def test_manifest_lists_products_and_totals(self):
        B.run_batch(self.src, fake_deps(make_sheet()), self.opt, log=lambda s: None)
        md = self._read("清单.md")
        self.assertIn("用时", md)
        self.assertIn("产物：", md)
        self.assertIn("| 零件 | 路线 | 比例 k | 外形（STL 包围盒） | 面数 | 状态 | 建议 |", md)

    def test_tap_depth_spec_key_accepted_and_applied(self):
        """参数表新键 tap_depth：写错键仍报错，写对就叠到选项上。"""
        self.assertIn("tap_depth", B.SPEC_KEYS)
        opt = B.apply_spec(B.BatchOptions(), {"tap_depth": 22})
        self.assertEqual(opt.tap_depth, 22.0)
        parts = os.path.join(self.root, "bad.json")
        with open(parts, "w", encoding="utf-8") as f:
            json.dump({"支座": {"tap_depht": 22}}, f)
        with self.assertRaises(ValueError):
            B.load_parts(parts)


if __name__ == "__main__":
    unittest.main()
