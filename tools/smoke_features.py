# -*- coding: utf-8 -*-
"""新特征冒烟：键槽/螺孔/倒角在真实图纸上的提取结果（不出图）。"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from img3d import dims as DM
from img3d import loops as LP
from img3d import toplan as T
from img3d import views as V
from img3d.plan3d import check, normalize
import json

# ---- 支座（batch DXF + 缓存文字）
sheet = V.recognize(r"out\batch\零件图-支座\零件图-支座.dxf", layer="轮廓线", scale=1.00056)
with open(r"out\batch\零件图-支座\cache\texts.json", encoding="utf-8") as f:
    texts = [DM.TextItem(box=tuple(t["box"]), text=t["text"])
             for t in json.load(f)["value"]]
segs = DM.read_layer(r"out\batch\零件图-支座\零件图-支座.dxf")
x0, y0, x1, y1 = DM._bbox(segs)
text_h = 0.02 * min(x1 - x0, y1 - y0)
print("thread_specs:", [ts.to_dict() for ts in DM.thread_specs(texts, text_h)])
hd = T.derive_housing(sheet, texts, text_h, height_hint=140.0)
print("bore_mouth_dia:", hd.bore_mouth_dia, " bore:", hd.bore_dia)
tapped, notes = T.tapped_holes(sheet, hd, texts, text_h)
print("tapped:", tapped.to_dict() if tapped else None)
print("notes:", notes)
pf = T.plate_features(sheet)
c = (hd.bore_mouth_dia - hd.bore_dia) / 2
plan = T.housing_plan(pf.outer_points, pf.thickness, pf.through, hd, "支座",
                      tapped=tapped, bore_chamfer=c)
normalize(plan)
print("housing steps:", len(plan.steps), " issues:", check(plan))
print("ops:", [s.op for s in plan.steps])

# ---- 输出轴
sheet2 = V.recognize(r"out\batch\零件图-输出轴\零件图-输出轴.dxf", layer="轮廓线", scale=0.25004)
front = sheet2.view("front")
ol = LP.outline(sheet2.geometry(front))
axis = T.axis_of(sheet2, front)
pad = T.end_pad(sheet2.geometry(front), ol.outer.points, axis)
prof = T.half_profile(ol.outer.points, axis, pad=pad)
prof = T.chamfer_ends(prof, pad[0], pad[1])
print("chamfered head:", prof[:3], " tail:", prof[-3:])
kws, knotes = T.keyway_specs(sheet2, front, axis, ol, prof, pad)
print("keyways:", [k.to_dict() for k in kws])
print("knotes:", knotes)
plan2 = T.revolve_plan(prof, "输出轴", keyways=kws)
normalize(plan2)
print("shaft steps:", len(plan2.steps), " issues:", check(plan2))
print("ops:", [s.op for s in plan2.steps])