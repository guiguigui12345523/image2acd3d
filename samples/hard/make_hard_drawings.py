# -*- coding: utf-8 -*-
"""生成两张「难图」的矢量 PDF（CAD 打印口径），供 img2acd-3d 做压力测试。

为什么自己画：
  img3d 这条链只吃「CAD 导出的矢量 PDF」（pdfcad 从路径里取真值，不认扫描件）；
  网上能找到的零件图多为位图，喂进去第一步就挂。自画的图能给出**精确标准答案**，
  才谈得上验收。

图层靠颜色区分（与 img3d/pdfcad.LAYER_OF_COLOR 一致）：
  黑 (0,0,0)      → 轮廓线
  蓝 (0,0,1)      → 标注
  绿 (0,.8667,.4314) → 中心线
  灰 (.55,.55,.55)  → 其他

两张图：
  1) 盲板法兰.pdf  A3 1:1  两个视图（主+左），回转体路线；左视图 6×Φ11 分布圆
  2) 异形支架.pdf  A2 1:1  三视图，板类路线；不规则外形（R80 圆弧 + 2×R20 圆角）、
                            6 个通孔（Φ14/Φ12/Φ10 三种）、2 个 Φ30↧6 沉孔、1 个腰形槽

跑法： python make_hard_drawings.py
"""
from __future__ import annotations

import math
import os

import pymupdf

PT = 72.0 / 25.4                 # 1 mm = 2.8346 pt
BLACK = (0.0, 0.0, 0.0)
BLUE = (0.0, 0.0, 1.0)
GREEN = (0.0, 0.8666700124740601, 0.43136999011039734)
GRAY = (0.55, 0.55, 0.55)

OUT_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "零件图")
PREVIEW_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "图纸预览")

# ---------------------------------------------------------------- 单笔画字体
# 数字/符号按「短笔画」画（CAD 的 SHX 字体打印出来就是这种矢量笔画），
# img3d/dims.py 才认得出「数字块」；用系统字体写文字则只是一段文本对象，
# get_drawings() 取不到，读数环节会直接失效。
G = {
    "0": [[(0.14, 0), (0.48, 0)], [(0.48, 0), (0.62, 0.16)],
          [(0.62, 0.16), (0.62, 0.84)], [(0.62, 0.84), (0.48, 1)],
          [(0.48, 1), (0.14, 1)], [(0.14, 1), (0, 0.84)],
          [(0, 0.84), (0, 0.16)], [(0, 0.16), (0.14, 0)]],
    "1": [[(0.12, 0.78), (0.32, 1)], [(0.32, 1), (0.32, 0)],
          [(0.08, 0), (0.52, 0)]],
    "2": [[(0.04, 0.84), (0.18, 1)], [(0.18, 1), (0.46, 1)],
          [(0.46, 1), (0.6, 0.86)], [(0.6, 0.86), (0.6, 0.68)],
          [(0.6, 0.68), (0.04, 0.1)], [(0.04, 0.1), (0.04, 0)],
          [(0.04, 0), (0.62, 0)]],
    "3": [[(0.04, 1), (0.58, 1)], [(0.58, 1), (0.58, 0.58)],
          [(0.58, 0.58), (0.2, 0.58)], [(0.56, 0.54), (0.56, 0)],
          [(0.56, 0), (0.04, 0)], [(0.24, 0.56), (0.56, 0.54)]],
    "4": [[(0.44, 0), (0.44, 1)], [(0.44, 1), (0.04, 0.28)],
          [(0.04, 0.28), (0.66, 0.28)], [(0.44, 0.5), (0.44, 0.05)]],
    "5": [[(0.58, 1), (0.06, 1)], [(0.06, 1), (0.06, 0.56)],
          [(0.06, 0.56), (0.44, 0.56)], [(0.44, 0.56), (0.58, 0.42)],
          [(0.58, 0.42), (0.58, 0.16)], [(0.58, 0.16), (0.42, 0)],
          [(0.42, 0), (0.04, 0)]],
    "6": [[(0.52, 1), (0.18, 1)], [(0.18, 1), (0.06, 0.62)],
          [(0.06, 0.62), (0.06, 0.14)], [(0.06, 0.14), (0.2, 0)],
          [(0.2, 0), (0.44, 0)], [(0.44, 0), (0.56, 0.14)],
          [(0.56, 0.14), (0.56, 0.4)], [(0.56, 0.4), (0.44, 0.54)],
          [(0.44, 0.54), (0.06, 0.54)]],
    "7": [[(0.04, 1), (0.58, 1)], [(0.58, 1), (0.2, 0)],
          [(0.34, 0.5), (0.06, 0.5)]],
    "8": [[(0.06, 0.54), (0.06, 0.86)], [(0.06, 0.86), (0.18, 1)],
          [(0.18, 1), (0.44, 1)], [(0.44, 1), (0.56, 0.86)],
          [(0.56, 0.86), (0.56, 0.54)], [(0.56, 0.54), (0.06, 0.54)],
          [(0.06, 0.54), (0.06, 0.14)], [(0.06, 0.14), (0.18, 0)],
          [(0.18, 0), (0.44, 0)], [(0.44, 0), (0.56, 0.14)],
          [(0.56, 0.14), (0.56, 0.54)]],
    "9": [[(0.56, 0.46), (0.56, 0.86)], [(0.56, 0.86), (0.44, 1)],
          [(0.44, 1), (0.16, 1)], [(0.16, 1), (0.06, 0.88)],
          [(0.06, 0.88), (0.06, 0.62)], [(0.06, 0.62), (0.16, 0.5)],
          [(0.16, 0.5), (0.56, 0.5)], [(0.56, 0.5), (0.5, 0)],
          [(0.5, 0), (0.1, 0)]],
    "R": [[(0.06, 0), (0.06, 1)], [(0.06, 1), (0.44, 1)],
          [(0.44, 1), (0.58, 0.86)], [(0.58, 0.86), (0.58, 0.66)],
          [(0.58, 0.66), (0.44, 0.52)], [(0.44, 0.52), (0.06, 0.52)],
          [(0.34, 0.52), (0.58, 0)]],
    "M": [[(0.04, 0), (0.04, 1)], [(0.04, 1), (0.32, 0.42)],
          [(0.32, 0.42), (0.6, 1)], [(0.6, 1), (0.6, 0)]],
    "-": [[(0.08, 0.5), (0.54, 0.5)]],
    ":": [[(0.26, 0.2), (0.34, 0.2)], [(0.26, 0.72), (0.34, 0.72)]],
    ".": [[(0.22, 0), (0.32, 0)]],
}
ADV = 0.78


class Sheet:
    def __init__(self, w_mm: float, h_mm: float):
        self.W, self.H = w_mm, h_mm
        self.doc = pymupdf.open()
        self.page = self.doc.new_page(width=w_mm * PT, height=h_mm * PT)

    def _p(self, x, y):
        return pymupdf.Point(x * PT, (self.H - y) * PT)

    def line(self, x0, y0, x1, y1, c=BLACK, w=0.35):
        self.page.draw_line(self._p(x0, y0), self._p(x1, y1), color=c, width=w * PT)

    def poly(self, pts, c=BLACK, w=0.35, close=False):
        pts = list(pts)
        if close and (abs(pts[0][0] - pts[-1][0]) > 1e-9 or abs(pts[0][1] - pts[-1][1]) > 1e-9):
            pts.append(pts[0])
        # 去掉重合点：拼接圆弧时相邻两段会在接缝处各给一个同样的点，
        # 留着会产生零长线段，还原成 DXF 后进平面图会添乱
        clean = [pts[0]] if pts else []
        for p in pts[1:]:
            if abs(p[0] - clean[-1][0]) > 1e-6 or abs(p[1] - clean[-1][1]) > 1e-6:
                clean.append(p)
        pts = clean
        if len(pts) < 2:
            return
        self.page.draw_polyline([self._p(x, y) for x, y in pts], color=c, width=w * PT)

    def circle(self, cx, cy, r, c=BLACK, w=0.35, n=64):
        self.poly([(cx + r * math.cos(2 * math.pi * i / n),
                    cy + r * math.sin(2 * math.pi * i / n)) for i in range(n)], c, w, True)

    def arc(self, cx, cy, r, a0, a1, c=BLACK, w=0.35, n=20):
        self.poly([(cx + r * math.cos(math.radians(a0 + (a1 - a0) * i / n)),
                    cy + r * math.sin(math.radians(a0 + (a1 - a0) * i / n)))
                   for i in range(n + 1)], c, w)

    # --- 单笔画文字（左下角为基线起点）---
    def text(self, x, y, h, s: str, c=BLUE, w=0.3):
        cx = x
        for ch in s:
            if ch == " ":
                cx += ADV * h * 0.6
                continue
            if ch in ("\u03a6", "\u00d8", "\u0444"):       # Φ
                self.circle(cx + 0.31 * h, y + 0.5 * h, 0.3 * h, c, w, 16)
                self.line(cx + 0.31 * h, y, cx + 0.31 * h, y + h, c, w)
                cx += ADV * h
                continue
            if ch in ("\u00d7", "x", "X"):                  # ×
                self.line(cx + 0.06 * h, y + 0.16 * h, cx + 0.5 * h, y + 0.78 * h, c, w)
                self.line(cx + 0.5 * h, y + 0.16 * h, cx + 0.06 * h, y + 0.78 * h, c, w)
                cx += 0.62 * h
                continue
            strokes = G.get(ch)
            if strokes:
                for a, b in strokes:
                    self.line(cx + a[0] * h, y + a[1] * h, cx + b[0] * h, y + b[1] * h, c, w)
            cx += ADV * h

    @staticmethod
    def text_w(h, s):
        n = sum(1 if ch else 0 for ch in s)
        return n * ADV * h

    # --- 标注 ---
    def dim_h(self, x0, x1, y_obj, y_dim, s, h=5.0):
        """水平尺寸：两句延长线 + 断开的尺寸线 + 中间上方的数字。"""
        for x in (x0, x1):
            self.line(x, y_obj, x, y_dim - 2.0, BLUE, 0.18)
        xc = (x0 + x1) / 2
        half = self.text_w(h, s) / 2 + 1.5
        self.line(x0, y_dim, xc - half, y_dim, BLUE, 0.18)
        self.line(xc + half, y_dim, x1, y_dim, BLUE, 0.18)
        for x, sgn in ((x0, 1), (x1, -1)):
            self.line(x, y_dim, x + sgn * 3.0, y_dim + 0.9, BLUE, 0.18)
            self.line(x, y_dim, x + sgn * 3.0, y_dim - 0.9, BLUE, 0.18)
        self.text(xc - self.text_w(h, s) / 2, y_dim + 1.4, h, s, BLUE)

    def dim_v(self, y0, y1, x_obj, x_dim, s, h=5.0):
        for y in (y0, y1):
            self.line(x_obj, y, x_dim - 2.0, y, BLUE, 0.18)
        yc = (y0 + y1) / 2
        half = self.text_w(h, s) / 2 + 1.5
        self.line(x_dim, y0, x_dim, yc - half, BLUE, 0.18)
        self.line(x_dim, yc + half, x_dim, y1, BLUE, 0.18)
        for y, sgn in ((y0, 1), (y1, -1)):
            self.line(x_dim, y, x_dim + 0.9, y + sgn * 3.0, BLUE, 0.18)
            self.line(x_dim, y, x_dim - 0.9, y + sgn * 3.0, BLUE, 0.18)
        # 竖直尺寸的数字转 90°（图上从右往左读），保证裁剪旋转后是正的
        self._text_rot90(x_dim - 1.2, yc - self.text_w(h, s) / 2, h, s)

    def _text_rot90(self, x, y, h, s):
        """把单笔画文字逆时针转 90°（基线沿 +y 向上）。"""
        cx = x
        for ch in s:
            strokes = G.get(ch) or []
            for a, b in strokes:
                # 局部 (u,v) → (-v, u)
                p0 = (cx - a[1] * h, y + a[0] * h)
                p1 = (cx - b[1] * h, y + b[0] * h)
                self.line(p0[0], p0[1], p1[0], p1[1], BLUE, 0.3)
            cx += ADV * h

    def frame(self, w_mm, h_mm, title_lines=()):
        self.poly([(25, 5), (w_mm - 5, 5), (w_mm - 5, h_mm - 5), (25, h_mm - 5)],
                  BLACK, 0.6, True)
        # 标题栏 180×56（右下角贴内框）
        x0, y0 = w_mm - 5 - 180, 5
        self.poly([(x0, y0), (w_mm - 5, y0), (w_mm - 5, y0 + 56), (x0, y0 + 56)], BLACK, 0.5, True)
        self.line(x0, y0 + 38, w_mm - 5, y0 + 38, BLACK, 0.3)
        self.line(x0, y0 + 19, w_mm - 5, y0 + 19, BLACK, 0.3)
        self.line(x0 + 45, y0, x0 + 45, y0 + 19, BLACK, 0.3)
        for i, s in enumerate(title_lines):
            self.text(x0 + 6, y0 + 44 - i * 17, 4.2, s, BLACK, 0.28)

    def hatch_rect(self, x0, y0, x1, y1, step=3.0, angle=45.0):
        """矩形内 45° 剖面线（灰，进「其他」层，不参与轮廓聚类）。"""
        a = math.radians(angle)
        dx, dy = math.cos(a), math.sin(a)
        # 沿法线偏移一串平行线，裁到矩形内
        nx, ny = -dy, dx
        cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
        L = math.hypot(x1 - x0, y1 - y0)
        k = -L
        while k <= L:
            px, py = cx + nx * k, cy + ny * k
            # 与矩形求交
            lo, hi = -L, L
            ok = True
            for axis, p, d, a0, a1 in ((0, px, dx, x0, x1), (1, py, dy, y0, y1)):
                if abs(d) < 1e-9:
                    if p < a0 or p > a1:
                        ok = False
                        break
                else:
                    t0, t1 = (a0 - p) / d, (a1 - p) / d
                    lo, hi = max(lo, min(t0, t1)), min(hi, max(t0, t1))
            if ok and hi > lo:
                self.line(px + dx * lo, py + dy * lo, px + dx * hi, py + dy * hi, GRAY, 0.15)
            k += step

    def save(self, path):
        self.doc.save(path)
        self.doc.close()


# ---------------------------------------------------------------- 图 1：盲板法兰
def blind_flange(path):
    """回转体路线：主视图（全剖外形）+ 左视图（Φ160/Φ120/Φ136 分布圆 + 6×Φ11）。"""
    W, H = 420.0, 297.0                     # A3
    s = Sheet(W, H)
    s.frame(W, H, [])
    s.text(400, 22, 5.0, "1:1", BLACK)

    y_ax = 170.0
    x0, x1 = 60.0, 76.0                     # 法兰 16 厚
    x2 = 84.0                               # 止口再加 8
    r_out, r_spig = 80.0, 60.0

    # 主视图外形（关于轴线对称的单一闭合环 → revolve 取上半）
    s.poly([(x0, y_ax - r_out), (x0, y_ax + r_out), (x1, y_ax + r_out),
            (x1, y_ax + r_spig), (x2, y_ax + r_spig), (x2, y_ax - r_spig),
            (x1, y_ax - r_spig), (x1, y_ax - r_out)], BLACK, 0.5, True)
    # 轴线
    s.line(x0 - 12, y_ax, x2 + 12, y_ax, GREEN, 0.2)
    # 端面刻线（真实图纸上法兰面有一圈密封水线，这里略）

    # 左视图
    cx, cy = 240.0, y_ax
    s.circle(cx, cy, r_out, BLACK, 0.5)
    s.circle(cx, cy, r_spig, BLACK, 0.5)
    s.circle(cx, cy, 68.0, GREEN, 0.2)      # Φ136 螺栓孔分布圆
    s.line(cx - r_out - 8, cy, cx + r_out + 8, cy, GREEN, 0.2)
    s.line(cx, cy - r_out - 8, cx, cy + r_out + 8, GREEN, 0.2)
    for i in range(6):
        a = math.radians(30 + 60 * i)
        hx, hy = cx + 68.0 * math.cos(a), cy + 68.0 * math.sin(a)
        s.circle(hx, hy, 5.5, BLACK, 0.4)                 # 6×Φ11
        s.line(hx - 8, hy, hx + 8, hy, GREEN, 0.15)       # 孔中心线
        s.line(hx, hy - 8, hx, hy + 8, GREEN, 0.15)

    # 尺寸
    s.dim_h(x0, x2, y_ax - r_out, 72.0, "24")
    s.dim_h(cx - r_out, cx + r_out, cy - r_out, 72.0, "160")
    s.dim_h(cx - 68, cx + 68, cy + r_out, 268.0, "136")

    # 文字
    s.text(cx + 12, cy + 26, 5.0, "6-\u03a611")
    s.text(cx + 12, cy + 16, 4.4, "\u03a6136")
    s.text(x0 - 2, y_ax + r_out + 6, 5.0, "\u03a6160")
    s.text(x1 + 2, y_ax + r_spig + 4, 4.4, "\u03a6120")

    s.save(path)
    return dict(name="盲板法兰", sheet=(W, H),
                expect=dict(size=(24.0, 160.0, 160.0), solid="盘+止口",
                            holes_expected=6, holes_modeled=0))


# ---------------------------------------------------------------- 图 2：异形支架
def bracket_plate(path):
    """板类路线：三视图。不规则外形 + 3 种孔径 + 2 沉孔 + 1 腰形槽。"""
    W, H = 594.0, 420.0                     # A2
    s = Sheet(W, H)
    s.frame(W, H, [])
    s.text(560, 22, 5.0, "1:1", BLACK)

    ox, oy = 60.0, 70.0                     # 俯视图原点
    L, Wd, T = 260.0, 160.0, 20.0           # 长 / 宽 / 厚
    xa = ox + 180.0                         # 直边段终点（之后是 R80 半圆端）
    cy_top = oy + Wd / 2

    # ---- 俯视图外形：直边 + R80 半圆端 + 左端 2×R20 圆角
    pts = [(ox + 20, oy), (xa, oy)]
    pts += [(xa + 80 * math.cos(math.radians(-90 + 180 * i / 24)),
             cy_top + 80 * math.sin(math.radians(-90 + 180 * i / 24))) for i in range(25)]
    pts += [(ox + 20, oy + Wd)]
    pts += [(ox + 20 + 20 * math.cos(math.radians(90 + 90 * i / 12)),
             oy + Wd - 20 + 20 * math.sin(math.radians(90 + 90 * i / 12))) for i in range(0, 13)]
    pts += [(ox, oy + 20)]
    pts += [(ox + 20 + 20 * math.cos(math.radians(180 + 90 * i / 12)),
             oy + 20 + 20 * math.sin(math.radians(180 + 90 * i / 12))) for i in range(0, 13)]
    s.poly(pts, BLACK, 0.5, True)

    # ---- 孔
    through14 = [(100, 100), (100, 200)]
    through12 = [(200, 90)]
    through10 = [(100, 150)]
    through14_arc = [(270, 110), (270, 190)]
    cbore = [(140, 150), (200, 150)]         # Φ30 ↧6，内套 Φ14 通孔
    slot = (150, 95, 44.0, 16.0)             # 中心x, 中心y, 长, 宽

    for hx, hy in through14 + through14_arc:
        s.circle(hx, hy, 7.0, BLACK, 0.4)
    s.circle(through12[0][0], through12[0][1], 6.0, BLACK, 0.4)
    s.circle(through10[0][0], through10[0][1], 5.0, BLACK, 0.4)
    for hx, hy in cbore:
        s.circle(hx, hy, 15.0, BLACK, 0.4)
        s.circle(hx, hy, 7.0, BLACK, 0.4)
    # 腰形槽：两端半圆 + 两条直边（非圆 → 期望「明确跳过」）
    sx, sy, sl, sw = slot
    hl, hw = sl / 2 - sw / 2, sw / 2
    s.line(sx - hl, sy - hw, sx + hl, sy - hw, BLACK, 0.4)
    s.line(sx - hl, sy + hw, sx + hl, sy + hw, BLACK, 0.4)
    s.arc(sx - hl, sy, hw, 90, 270, BLACK, 0.4)
    s.arc(sx + hl, sy, hw, -90, 90, BLACK, 0.4)

    # 孔中心线（绿）
    for hx, hy in through14 + through14_arc + through12 + through10 + cbore:
        r = 10 if (hx, hy) in through14 + through14_arc else 8
        s.line(hx - r, hy, hx + r, hy, GREEN, 0.15)
        s.line(hx, hy - r, hx, hy + r, GREEN, 0.15)

    # ---- 主视图（X-Z）：260 × 20，位于俯视图上方
    fy0 = 250.0
    s.poly([(ox, fy0), (ox + L, fy0), (ox + L, fy0 + T), (ox, fy0 + T)], BLACK, 0.5, True)

    # ---- 左视图（Y-Z）：160 × 20，位于主视图右侧
    lx0 = 365.0
    s.poly([(lx0, fy0), (lx0 + Wd, fy0), (lx0 + Wd, fy0 + T), (lx0, fy0 + T)], BLACK, 0.5, True)

    # ---- 尺寸（水平，纯数字，供比例校准）
    s.dim_h(ox, ox + L, oy, 52.0, "260")
    s.dim_h(ox, ox + 120, oy, 37.0, "120")
    s.dim_h(100, 140, oy, 22.0, "40")
    s.dim_h(ox, ox + L, fy0 + T, 285.0, "260")

    # ---- 文字标注
    s.text(92, 212, 5.0, "4-\u03a614")
    s.text(106, 170, 4.6, "\u03a630")
    s.text(130, 170, 4.6, "6")
    s.text(196, 78, 4.4, "\u03a612")
    s.text(88, 158, 4.4, "\u03a610")
    s.text(132, 82, 4.4, "44")
    s.text(150, 108, 4.2, "16")
    s.text(88, 30, 4.2, "R80")
    s.text(190, 118, 4.0, "R20")

    s.save(path)
    return dict(name="异形支架", sheet=(W, H),
                expect=dict(size=(260.0, 160.0, 20.0), thickness=20.0,
                            through=7, cbore=2, slot=1))


def preview(pdf_path, png_path, dpi=170):
    doc = pymupdf.open(pdf_path)
    pix = doc[0].get_pixmap(dpi=dpi)
    pix.save(png_path)
    doc.close()


def main():
    os.makedirs(OUT_DIR, exist_ok=True)
    os.makedirs(PREVIEW_DIR, exist_ok=True)
    jobs = [(blind_flange, "盲板法兰"), (bracket_plate, "异形支架")]
    for fn, name in jobs:
        pdf = os.path.join(OUT_DIR, f"{name}.pdf")
        info = fn(pdf)
        png = os.path.join(PREVIEW_DIR, f"{name}.png")
        preview(pdf, png)
        print(f"{name}: {pdf}  ({os.path.getsize(pdf)//1024} KB)  预览 {png}")
        print(f"   标准答案：{info['expect']}")
    print("\n下一步：python -m img3d.cli3d batch 零件图目录 -o 出图目录")


if __name__ == "__main__":
    main()
