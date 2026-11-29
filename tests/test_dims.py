# -*- coding: utf-8 -*-
"""尺寸读数与比例校准（img3d.dims）的测试。

不加载模型：模型那一段用假 reader 替掉，只验几何定位与 k 的算术。
真实读数（VLM）的端到端效果见 README 的「C 方案」段落。
"""
import math
import os
import tempfile
import unittest

import ezdxf

from img3d import dims as D
from img3d.vlmread import parse_number

DIM = D.LAYER_DIM


def box(msp, x0, y0, x1, y1, layer=DIM):
    msp.add_line((x0, y0), (x1, y0), dxfattribs={"layer": layer})
    msp.add_line((x1, y0), (x1, y1), dxfattribs={"layer": layer})
    msp.add_line((x1, y1), (x0, y1), dxfattribs={"layer": layer})


def dim_pair(path: str, span: float = 100.0, y: float = 50.0,
             pad: float = 0.0) -> None:
    """一段标注：两条延长线（间距 span）+ 被文字打断成两段的标注线。"""
    doc = ezdxf.new("R2018")
    if DIM not in doc.layers:
        doc.layers.add(DIM)
    msp = doc.modelspace()
    x0, x1 = 0.0, span
    # 延长线
    msp.add_line((x0, y - 20), (x0, y + 40), dxfattribs={"layer": DIM})
    msp.add_line((x1, y - 20), (x1, y + 40), dxfattribs={"layer": DIM})
    # 标注线：中间留 12 的断口（放文字）
    gap0, gap1 = x0 + (span - 12) / 2, x0 + (span + 12) / 2
    msp.add_line((x0, y), (gap0, y), dxfattribs={"layer": DIM})
    msp.add_line((gap1, y), (x1, y), dxfattribs={"layer": DIM})
    doc.saveas(path)


def glyph(msp, cx: float, cy: float, h: float = 16.0, w: float = 10.0) -> None:
    """用一个「数字块」占位：多根互不超过整块的短笔画（真实数字是若干笔画）。"""
    for dx in (-0.35 * w, 0.0, 0.35 * w):
        msp.add_line((cx + dx, cy - h / 2), (cx + dx, cy + h / 2),
                     dxfattribs={"layer": DIM})
    msp.add_line((cx - w / 2, cy + h / 2), (cx + w / 2, cy + h / 2),
                 dxfattribs={"layer": DIM})
    msp.add_line((cx - w / 2, cy - h / 2), (cx + w / 2, cy - h / 2),
                 dxfattribs={"layer": DIM})
    msp.add_line((cx - w / 2, cy), (cx + w / 2, cy),
                 dxfattribs={"layer": DIM})


class TestGeometry(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def _path(self, name="d.dxf"):
        return os.path.join(self.tmp.name, name)

    def test_span_uses_extension_lines_not_the_broken_line(self):
        """标注线被文字打断成两段（88 和 41），间距要靠延长线量，必须是 100。"""
        p = self._path()
        dim_pair(p, span=100.0)
        spots = D.find_spots(p, limit=4)
        self.assertTrue(spots)
        self.assertAlmostEqual(spots[0].span, 100.0, places=6)

    def test_text_gap_found(self):
        p = self._path()
        dim_pair(p, span=100.0)
        segs = D.read_layer(p)
        gap = D._text_gap(segs, "h", 50.0, 0.0, 100.0)
        self.assertIsNotNone(gap)
        self.assertAlmostEqual(gap[0], 44.0, places=6)
        self.assertAlmostEqual(gap[1], 56.0, places=6)

    def test_text_blob_found_and_line_corner_rejected(self):
        p = self._path()
        doc = ezdxf.new("R2018")
        doc.layers.add(DIM)
        msp = doc.modelspace()
        glyph(msp, 50.0, 60.0)                      # 一个数字块
        msp.add_line((0, 0), (0, 30), dxfattribs={"layer": DIM})   # 折角：两根线
        msp.add_line((0, 0), (30, 0), dxfattribs={"layer": DIM})
        doc.saveas(p)
        segs = D.read_layer(p)
        blobs = D.text_blobs(segs, text_h=16.0)
        self.assertEqual(len(blobs), 1)
        b = blobs[0]
        self.assertAlmostEqual((b[0] + b[2]) / 2, 50.0, delta=1.0)
        self.assertAlmostEqual((b[1] + b[3]) / 2, 60.0, delta=1.0)


class TestParse(unittest.TestCase):
    def test_accepts_plain_numbers(self):
        for raw, want in (("240", 240.0), ("12.5", 12.5), (" 81 ", 81.0), ("155。", 155.0)):
            self.assertEqual(parse_number(raw), want, raw)

    def test_rejects_non_linear(self):
        for raw in ("Φ22", "φ0.03", "R12", "1:4", "M8", "unknown", "", "45°", "2xΦ11"):
            self.assertIsNone(parse_number(raw), raw)


class TestCalibrate(unittest.TestCase):
    """用假 reader 跑通整条链路（不加载模型）：验证 k 的算术与离群剔除。"""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dxf = os.path.join(self.tmp.name, "d.dxf")
        self.pdf = os.path.join(self.tmp.name, "d.pdf")
        dim_pair(self.dxf, span=100.0)
        self._make_pdf()

    def _make_pdf(self):
        import pymupdf
        doc = pymupdf.open()
        page = doc.new_page(width=842, height=595)
        page.draw_rect(pymupdf.Rect(20, 20, 800, 560), color=(0, 0, 0), width=1)
        doc.save(self.pdf)
        doc.close()

    def test_k_is_value_over_span(self):
        cal = D.calibrate(self.pdf, self.dxf, restore_scale=1.4111,
                          reader=lambda p: "50", limit=3)
        self.assertIsNotNone(cal.k)
        self.assertAlmostEqual(cal.k, 0.5, places=6)     # 50 / 100

    def test_unreadable_gives_no_k(self):
        cal = D.calibrate(self.pdf, self.dxf, restore_scale=1.4111,
                          reader=lambda p: "unknown", limit=3)
        self.assertIsNone(cal.k)
        self.assertFalse(cal.trusted)
        self.assertTrue(cal.rejected)

    def test_single_sample_is_not_trusted(self):
        cal = D.calibrate(self.pdf, self.dxf, restore_scale=1.4111,
                          reader=lambda p: "50", limit=1)
        self.assertIsNotNone(cal.k)
        self.assertFalse(cal.trusted)                    # 一个样本不够

    def test_json_safe(self):
        import json
        cal = D.calibrate(self.pdf, self.dxf, restore_scale=1.4111,
                          reader=lambda p: "50", limit=2)
        json.dumps(cal.to_dict(), ensure_ascii=False)


if __name__ == "__main__":
    unittest.main()
