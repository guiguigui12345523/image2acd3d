# -*- coding: utf-8 -*-
"""3D 版命令行入口。

    python -m img3d.cli3d check plan.3d.json      # 校验步骤（引用/顺序/几何）
    python -m img3d.cli3d build plan.3d.json      # 出 DWG（--stl 同时出 STL）
    python -m img3d.cli3d views 还原.dxf           # 切成 主/俯/左 三视图（纯规则）
    python -m img3d.cli3d loops 还原.dxf           # 视图形状 → 闭合环（外轮廓 + 孔）
    python -m img3d.cli3d revolve 还原.dxf         # 主视图外形 → REVOLVE 计划（回转体）
    python -m img3d.cli3d plate 还原.dxf           # 俯视图外形 + 孔 → 板类计划（extrude+subtract）
    python -m img3d.cli3d calibrate 图.pdf 还原.dxf  # 读尺寸数字 → 比例 k
    python -m img3d.cli3d batch 目录/             # 一个目录的零件图一次跑完（DWG+STL+清单）
    python -m img3d.cli3d demo                    # 内置两个零件跑一遍全链路
    python -m img3d.cli3d kb "回转体"              # 查 3D 制图知识
"""
from __future__ import annotations

import argparse
import os
import sys
import time

from . import execute as X
from .plan3d import Plan3D, check, normalize, summary_line, to_markdown


def _say(msg: str) -> None:
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


def cmd_check(args) -> int:
    plan = Plan3D.load(args.plan)
    normalize(plan)
    print(summary_line(plan))
    for s in plan.steps:
        print(f"  {s.id:>2}. {s.label()}")
    issues = check(plan)
    if plan.notes:
        print("\n被丢弃/需人工补：")
        for n in plan.notes:
            print(f"  · {n}")
    if issues:
        print("\n几何问题：")
        for i in issues:
            print(f"  ⚠ {i}")
    return 0 if not issues else 2


def cmd_build(args) -> int:
    plan = Plan3D.load(args.plan)
    normalize(plan)
    issues = check(plan)
    for i in issues:
        print(f"⚠ {i}")
    if not plan.steps:
        print("没有可用步骤", file=sys.stderr)
        return 2
    out = args.out or os.path.splitext(args.plan)[0] + ".dwg"
    stl = args.stl or (os.path.splitext(out)[0] + ".stl" if args.stl is True else None)
    res = X.execute(plan, out, fmt=args.fmt, engine=args.engine, log=_say, stl=stl)
    if not res.ok:
        print(f"失败：{res.error}", file=sys.stderr)
        return 1
    kb = os.path.getsize(res.path) // 1024
    print(f"完成：{res.path}（{kb} KB）")
    return 0


def cmd_demo(args) -> int:
    import demo3d
    return demo3d.main()


def cmd_kb(args) -> int:
    from . import kbsearch
    hits = kbsearch.search(args.query, k=args.k)
    if not hits:
        print(f"没命中：{args.query}")
        return 1
    for h in hits:
        print(f"[{h['score']:>6}] {h['title']}  {', '.join(h['hits']) or '正文匹配'}")
        print(f"        {h['snippet'][:160]}")
    return 0


def cmd_views(args) -> int:
    """切分 DXF 的 主/俯/左 视图（纯规则）。"""
    import json

    from . import views as V

    sheet = V.recognize(args.dxf, layer=args.layer, tol=args.tol,
                        scale=args.scale, sweep=args.sweep)
    print(V.report(sheet))
    if args.svg:
        print(f"\n版面预览：{V.write_svg(sheet, args.svg)}")
    if args.json:
        with open(args.json, "w", encoding="utf-8") as f:
            json.dump(sheet.to_dict(), f, ensure_ascii=False, indent=1)
        print(f"识别结果：{args.json}")
    if sheet.complete:
        return 0
    return 1 if sheet.view("front") else 2


def cmd_loops(args) -> int:
    """把视图的线段拼成闭合环（外轮廓 + 孔）。"""
    import json

    from . import loops as LP
    from . import views as V

    sheet = V.recognize(args.dxf, layer=args.layer)
    roles = ["front", "top", "left"] if args.role == "all" else [args.role]
    picked = []
    for role in roles:
        v = sheet.view(role)
        if v is not None:
            picked.append(v)
    if not picked:
        print(f"没识别到要求的视图（{args.role}）", file=sys.stderr)
        return 2

    payload = {"dxf": args.dxf, "views": []}
    for v in picked:
        geo = sheet.geometry(v)
        faces = LP.profiles(LP.build(geo))
        ol = LP.outline(geo)
        print(LP.report(args.dxf, v.name, ol, geo, faces))
        if args.faces:
            for i, f in enumerate(faces, 1):
                print(f"     面#{i} {f.outer.width:.1f}×{f.outer.height:.1f} "
                      f"面积 {f.outer.abs_area:.0f} 孔 {len(f.holes)}")
        payload["views"].append({"role": v.role, "name": v.name,
                                 "n_segments": len(geo),
                                 "n_faces": len(faces),
                                 "outline": ol.to_dict()})
        if args.svg:
            out = args.svg
            if len(picked) > 1:                 # 多视图别互相覆盖
                stem, dot, ext = args.svg.rpartition(".")
                out = f"{stem}-{v.role}.{ext}" if dot else f"{args.svg}-{v.role}"
            print(f"  图：{LP.to_svg(ol, out, geo, faces)}")
    if args.json:
        with open(args.json, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False, indent=1)
        print(f"\n环数据：{args.json}")
    return 0 if payload["views"] and all(x["outline"]["outer"] for x in payload["views"]) else 1


def _auto_scale(pdf: str, dxf: str, restore_scale: float, limit: int) -> float:
    """跑一遍尺寸读数，拿回比例系数；不信任就退回 1.0 并告警。"""
    from . import dims as DM
    from . import vlmread as R

    _say("自动校准：启动本地视觉模型读尺寸数字…")
    url = R.ensure_server(log=_say)
    cal = DM.calibrate(pdf, dxf, restore_scale, lambda p: R.ask_number(url, p),
                       limit=limit, log=lambda s: print(f"  {s}", flush=True))
    if cal.k is None:
        print("  ⚠ 一个尺寸都没读准，按 --scale 1.0 继续（结果可能不是真实尺寸）",
              file=sys.stderr)
        return 1.0
    print(f"  k = {cal.k:.5f}（{len(cal.samples)} 个样本，离散 {cal.spread:.2%}"
          f"{'，可信' if cal.trusted else '，样本不足'}）")
    return cal.k


def cmd_revolve(args) -> int:
    """主视图外形 → 半剖母线 → profile + revolve（回转体分支）。"""
    from . import loops as LP
    from . import toplan as T
    from . import views as V

    if args.auto_scale:
        if not args.pdf:
            print("--auto-scale 需要同时给 --pdf（要靠它读尺寸数字）", file=sys.stderr)
            return 2
        args.scale = _auto_scale(args.pdf, args.dxf, args.restore_scale, args.limit)

    sheet = V.recognize(args.dxf, layer=args.layer, scale=args.scale)
    print(f"比例：--scale {args.scale:.4f}（{'自动校准' if args.auto_scale else '手动指定'}）")
    view = sheet.view(args.role)
    if view is None:
        print(f"没识别到「{args.role}」视图", file=sys.stderr)
        return 2

    ol = LP.outline(sheet.geometry(view))
    if ol.outer is None:
        print("外形环没抽出来（视图可能是断线/虚线）", file=sys.stderr)
        return 2
    print(f"主视图：{view.width * 1:.1f} × {view.height:.1f}，外形环 "
          f"{ol.outer.width:.1f} × {ol.outer.height:.1f}（{len(ol.outer.points)} 点）")

    axis = T.axis_of(sheet, view)
    if axis is None:
        print("视图里没有中心线，定不了轴线（回转体应该有一条）", file=sys.stderr)
        return 2
    print(f"轴线：{axis.evidence}")
    if ol.holes:
        print(f"  视图内另有 {len(ol.holes)} 个内部闭合环（键槽/中心孔等），未并入外形")

    prof = T.half_profile(ol.outer.points, axis, scale=1.0)
    pad = (0.0, 0.0)
    if not args.strict_ring:
        pad = T.end_pad(sheet.geometry(view), ol.outer.points, axis)
        if max(pad) > 1e-6:
            prof = T.half_profile(ol.outer.points, axis, scale=1.0, pad=pad)
            print(f"  两端各补 {pad[0]:.2f} / {pad[1]:.2f}：视图里有轮廓线伸出环外，"
                  "多半是两端倒角/端面线（未并进环），按视图总长补齐")
    m = T.measure(prof)
    print(f"母线：{m['n_points']} 点、{m['n_steps']} 个台阶，总长 {m['length']:.1f}、"
          f"最大直径 Φ{m['max_diameter']:.1f}（单位：DXF；给了 --scale 才是真实 mm）")

    notes = [f"外形环来自 {view.name}（合并后 {len(ol.outer.points)} 点）"]
    if max(pad) > 1e-6:
        ch = T.chamfer_ends(prof, pad[0], pad[1])
        if ch[1][1] < ch[2][1] - 1e-6 or ch[-2][1] < ch[-3][1] - 1e-6:
            prof = ch
            notes.append(f"两端按补量做 45° 倒角 C{pad[0]:.1f}/C{pad[1]:.1f}"
                         "（推定：倒角线没并进环，补量即 C 值）")
        else:
            notes.append(f"两端各延长 {pad[0]:.2f}/{pad[1]:.2f}（倒角线单独画，未并进外形环）")
    keyways, kw_notes = T.keyway_specs(sheet, view, axis, ol, prof, pad)
    notes += kw_notes
    for kw in keyways:
        print(f"  键槽：宽 {kw.width:.1f}×长 {kw.u1 - kw.u0:.1f}×深 {kw.depth:.1f}（{kw.evidence}）")
    plan = T.revolve_plan(prof, f"{os.path.splitext(os.path.basename(args.dxf))[0]}-回转体",
                          notes=notes, keyways=keyways)
    normalize(plan)
    for n in plan.notes:
        print(f"  · {n}")
    for i in check(plan):
        print(f"  ⚠ {i}")

    if args.json:
        plan.save(args.json)
        print(f"步骤：{args.json}")
    if not args.build:
        return 0

    out = args.out or (os.path.splitext(args.json or args.dxf)[0] + ".dwg")
    stl = os.path.splitext(out)[0] + ".stl" if args.stl else None
    res = X.execute(plan, out, fmt="dwg", engine="core", log=_say, stl=stl)
    if not res.ok:
        print(f"失败：{res.error}", file=sys.stderr)
        return 1
    print(f"完成：{res.path}（{os.path.getsize(res.path) // 1024} KB）")
    if stl and os.path.exists(stl):
        faces = (os.path.getsize(stl) - 84) // 50
        print(f"STL：{stl}（{faces} 个三角面）")
        return 0 if faces > 50 else 1
    return 0


def cmd_calibrate(args) -> int:
    """读图上几处尺寸数字，反推比例系数 k（真实 mm / DXF 单位）。"""
    import json

    from . import dims as DM
    from . import vlmread as R

    url = R.ensure_server(wait=args.wait, log=_say)
    _say(f"模型服务 {url}")
    cal = DM.calibrate(args.pdf, args.dxf, args.restore_scale,
                       lambda p: R.ask_number(url, p), limit=args.limit,
                       log=lambda s: print(s, flush=True))
    print()
    if cal.k is None:
        print("没能定出比例：一个样本都没读准")
    else:
        print(f"k = {cal.k:.5f}（真实 mm / DXF 单位），样本 {len(cal.samples)} 个，"
              f"离散 {cal.spread:.2%}，{'可信' if cal.trusted else '样本不足，仅供参考'}")
        print(f"→ 建模时用：--scale {cal.k:.4f}")
    for n in cal.notes:
        print(f"  · {n}")
    if args.json:
        with open(args.json, "w", encoding="utf-8") as f:
            json.dump(cal.to_dict(), f, ensure_ascii=False, indent=1)
        print(f"校准结果：{args.json}")
    return 0 if cal.trusted else 1


def cmd_plate(args) -> int:
    """俯视图外形 + 孔/沉孔 → 板类建模步骤（extrude + subtract）。"""
    from . import dims as DM
    from . import loops as LP
    from . import toplan as T
    from . import views as V

    if args.auto_scale:
        if not args.pdf:
            print("--auto-scale 需要同时给 --pdf", file=sys.stderr)
            return 2
        args.scale = _auto_scale(args.pdf, args.dxf, args.restore_scale, args.limit)

    sheet = V.recognize(args.dxf, layer=args.layer, scale=args.scale)
    print(f"比例：--scale {args.scale:.4f}（{'自动校准' if args.auto_scale else '手动指定'}）")
    if sheet.view(args.role) is None:
        print(f"没识别到「{args.role}」视图", file=sys.stderr)
        return 2

    pf = T.plate_features(sheet, role=args.role, thickness=args.thickness)
    if not pf.outer_points:
        print("；".join(pf.notes) or "俯视图外形没抽出来", file=sys.stderr)
        return 2
    print(f"外形：{pf.outer_size[0]:.1f} × {pf.outer_size[1]:.1f}"
          f"（{len(pf.outer_points)} 点）")
    if pf.thickness is None:
        print(f"板厚定不了：{pf.thickness_why}；用 --thickness 指定", file=sys.stderr)
        return 2
    print(f"板厚：{pf.thickness:.1f}（{pf.thickness_why}）")
    notes: List[str] = list(pf.notes)
    thickness = pf.thickness
    through = pf.through

    # 沉孔深度：命令行优先，其次读图上的「Φnn ↧ 深度」
    depths: List[Tuple[float, float, float, float]] = []
    if pf.cbore_rings:
        dmap: List[Tuple[float, float]] = []
        if args.cbore_depth:
            dmap = [(2 * c[2], args.cbore_depth) for c in pf.cbore_rings]
            print(f"沉孔深度：{args.cbore_depth:g}（命令行给定）")
        elif args.pdf:
            from . import vlmread as R
            _say("读图上文字，配「Φnn ↧ 深度」…")
            url = R.ensure_server(log=_say)
            texts = DM.read_all_text(args.pdf, args.dxf,
                                     lambda p: R.ask_number(url, p, prompt=DM.PROMPT_TEXT),
                                     log=None)
            segs = DM.read_layer(args.dxf)
            x0, y0, x1, y1 = DM._bbox(segs)
            specs = DM.depth_specs(texts, 0.02 * min(x1 - x0, y1 - y0))
            for d in specs:
                print(f"  图上：Φ{d.diameter:g} ↧ {d.depth:g}（{d.note}）")
            dmap = [(d.diameter, d.depth) for d in specs]
        for c in pf.cbore_rings:
            dia = 2 * c[2]
            hit = [dep for d, dep in dmap if abs(d - dia) / max(dia, 1e-9) <= 0.06]
            if hit:
                depths.append((c[0], c[1], c[2], hit[0]))
            else:
                notes.append(f"Φ{dia:.1f} 沉孔没读到深度，只挖通孔（要挖请用 --cbore-depth）")

    print(f"通孔 {len(through)} 个，沉孔 {len(depths)} 个")
    for cx, cy, r in through:
        print(f"  通孔 Φ{2 * r:.1f} @({cx:.1f},{cy:.1f})")
    for cx, cy, r, dep in depths:
        print(f"  沉孔 Φ{2 * r:.1f} ↧{dep:g} @({cx:.1f},{cy:.1f})")

    title = (f"{os.path.splitext(os.path.basename(args.dxf))[0]}"
             + ("-箱体" if args.housing else "-板类"))
    if args.housing:
        from . import vlmread as R
        _say("推箱体参数（凸台/内腔/主孔）…")
        url = R.ensure_server(log=_say)
        texts = DM.read_all_text(args.pdf, args.dxf,
                                 lambda p: R.ask_number(url, p, prompt=DM.PROMPT_TEXT),
                                 log=None) if args.pdf else []
        segs = DM.read_layer(args.dxf)
        x0, y0, x1, y1 = DM._bbox(segs)
        text_h = 0.02 * min(x1 - x0, y1 - y0)
        hd = T.derive_housing(sheet, texts, text_h, height_hint=args.height)
        print("箱体参数（逐项出处）：")
        for e in hd.evidence:
            print(f"  · {e}")
        if hd.height <= 0:
            print("\n箱体总高一个数字都没读到（也没有可估的视图外形），只能给 --height 重跑",
                  file=sys.stderr)
            return 2
        print(f"  → 轴心 Y={hd.axis_y:.1f}、Z={hd.axis_z:.1f}")
        tapped, tp_notes = T.tapped_holes(sheet, hd, texts, text_h,
                                          depth_hint=args.tap_depth)
        notes += tp_notes
        c = ((hd.bore_mouth_dia - hd.bore_dia) / 2
             if hd.bore_mouth_dia > hd.bore_dia > 0 else 0.0)
        if not (0.3 <= c <= 5.0):
            c = 0.0
        plan = T.housing_plan(pf.outer_points, thickness, through, hd, title,
                              counterbores=depths, notes=notes,
                              tapped=tapped, bore_chamfer=c)
    else:
        plan = T.plate_plan(pf.outer_points, thickness, through, title,
                            counterbores=depths, notes=notes)
    normalize(plan)
    for n in plan.notes:
        print(f"  · {n}")
    for i in check(plan):
        print(f"  ⚠ {i}")
    if args.json:
        plan.save(args.json)
        print(f"步骤：{args.json}")
    if not args.build:
        return 0

    out = args.out or (os.path.splitext(args.json or args.dxf)[0] + ".dwg")
    stl = os.path.splitext(out)[0] + ".stl" if args.stl else None
    res = X.execute(plan, out, fmt="dwg", engine="core", log=_say, stl=stl)
    if not res.ok:
        print(f"失败：{res.error}", file=sys.stderr)
        return 1
    print(f"完成：{res.path}（{os.path.getsize(res.path) // 1024} KB）")
    if stl and os.path.exists(stl):
        print(f"STL：{stl}（{(os.path.getsize(stl) - 84) // 50} 个三角面）")
    return 0


def cmd_batch(args) -> int:
    """一个目录的零件图 PDF → 逐件 DWG/STL + Markdown 清单。"""
    from . import batch as B

    scale = args.scale
    read_text = not args.no_text
    if args.no_vlm:                       # 纯几何跑：不拉模型、不校准
        scale, read_text = 1.0, False
    opt = B.BatchOptions(out_dir=args.out, pattern=args.pattern, recurse=args.recurse,
                         scale=scale, layer=args.layer,
                         kind=B.KIND_HOUSING if args.housing else args.kind,
                         height=args.height, thickness=args.thickness,
                         cbore_depth=args.cbore_depth, tap_depth=args.tap_depth,
                         limit=args.limit,
                         build=not args.no_build, stl=not args.no_stl,
                         read_text=read_text, cache=not args.no_cache,
                         parts=args.parts or "")
    try:
        results = B.batch_cmd(args.dir, opt, log=_say)
    except (OSError, ValueError) as e:    # 参数表写错、文件读不了：直接说清楚
        print(f"参数表有问题：{e}", file=sys.stderr)
        return 2
    if not results:
        return 2
    counts = {s: sum(1 for r in results if r.status == s)
              for s in (B.STATUS_OK, B.STATUS_SKIP, B.STATUS_FAIL)}
    print(f"\n共 {len(results)} 件：成功 {counts[B.STATUS_OK]} / "
          f"跳过 {counts[B.STATUS_SKIP]} / 失败 {counts[B.STATUS_FAIL]}")
    for r in results:
        if r.status != B.STATUS_OK:
            print(f"  · {r.name}［{r.status}］{r.reason}"
                  + (f"\n      → {r.hint}" if r.hint else ""))
    return 0 if counts[B.STATUS_OK] == len(results) else 1


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="img3d", description="零件图 → AutoCAD 3D 实体（DWG/STL）")
    sub = ap.add_subparsers(dest="cmd")

    p = sub.add_parser("check", help="校验步骤 JSON")
    p.add_argument("plan")
    p.set_defaults(func=cmd_check)

    p = sub.add_parser("build", help="步骤 JSON → DWG")
    p.add_argument("plan")
    p.add_argument("-o", "--out", help="输出 DWG 路径")
    p.add_argument("-f", "--fmt", default="dwg", choices=["dwg", "dwt"])
    p.add_argument("--engine", default="core", choices=["core"])
    p.add_argument("--stl", nargs="?", const=True, default=None,
                   help="同时导出 STL（可给路径，不给就用同名 .stl）")
    p.set_defaults(func=cmd_build)

    p = sub.add_parser("demo", help="跑内置两个零件的全链路自检")
    p.set_defaults(func=cmd_demo)

    p = sub.add_parser("kb", help="查 3D 制图知识")
    p.add_argument("query")
    p.add_argument("-k", type=int, default=3)
    p.set_defaults(func=cmd_kb)

    p = sub.add_parser("views", help="把还原 DXF 切成 主/俯/左 三视图（纯规则）")
    p.add_argument("dxf")
    p.add_argument("--layer", default="轮廓线", help="轮廓线图层名")
    p.add_argument("--tol", type=float, default=None, help="聚类间隙阈值（默认取图幅对角线的 3%%）")
    p.add_argument("--scale", type=float, default=1.0, help="坐标换算系数（默认原样）")
    p.add_argument("--svg", help="输出版面预览 SVG")
    p.add_argument("--json", help="输出识别结果 JSON")
    p.add_argument("--sweep", action="store_true", help="试多档阈值，报告分块稳定性")
    p.set_defaults(func=cmd_views)

    p = sub.add_parser("loops", help="把视图线段拼成闭合环（外轮廓 + 孔）")
    p.add_argument("dxf")
    p.add_argument("--layer", default="轮廓线", help="轮廓线图层名")
    p.add_argument("--role", default="top", choices=["front", "top", "left", "all"],
                   help="取哪个视图的轮廓（默认俯视图，板类打孔用它）")
    p.add_argument("--svg", help="轮廓预览 SVG（多视图时自动加 -front/-top 后缀）")
    p.add_argument("--json", help="环数据 JSON")
    p.add_argument("--faces", action="store_true", help="同时列出合并前的每个面")
    p.set_defaults(func=cmd_loops)

    p = sub.add_parser("revolve", help="主视图外形 → 半剖母线 → REVOLVE 计划（回转体）")
    p.add_argument("dxf")
    p.add_argument("--layer", default="轮廓线", help="轮廓线图层名")
    p.add_argument("--role", default="front", choices=["front", "top", "left"])
    p.add_argument("--scale", type=float, default=1.0,
                   help="坐标换算系数（比例校准结果；默认 1.0 即 DXF 原单位）")
    p.add_argument("--pdf", help="原始 PDF（配合 --auto-scale：自动读尺寸反推比例）")
    p.add_argument("--auto-scale", action="store_true",
                   help="先跑 calibrate 自动定比例，再建模")
    p.add_argument("--restore-scale", type=float, default=1.4110555555555556,
                   help="还原 DXF 时的 --scale（自动校准时只在退回公式映射时用到）")
    p.add_argument("--limit", type=int, default=12, help="自动校准时最多试几处尺寸")
    p.add_argument("--json", help="步骤 JSON 输出路径")
    p.add_argument("--out", help="DWG 输出路径（--build 时用）")
    p.add_argument("--build", action="store_true", help="直接出 DWG")
    p.add_argument("--stl", action="store_true", help="同时出 STL")
    p.add_argument("--strict-ring", action="store_true",
                   help="不按视图总长补齐两端（默认补，倒角线常单独画、没并进环）")
    p.set_defaults(func=cmd_revolve)

    p = sub.add_parser("calibrate", help="让本地视觉模型只读尺寸数字，反推比例 k")
    p.add_argument("pdf")
    p.add_argument("dxf")
    p.add_argument("--restore-scale", type=float, default=1.4110555555555556,
                   help="还原 DXF 时 pdfcad 用的 --scale（只用于把坐标映射回 PDF 像素）")
    p.add_argument("--limit", type=int, default=12, help="最多试几处尺寸")
    p.add_argument("--wait", type=float, default=420.0, help="等模型加载的秒数")
    p.add_argument("--json", help="校准结果 JSON")
    p.set_defaults(func=cmd_calibrate)

    p = sub.add_parser("plate", help="俯视图外形 + 孔/沉孔 → 板类建模步骤（extrude+subtract）")
    p.add_argument("dxf")
    p.add_argument("--layer", default="轮廓线", help="轮廓线图层名")
    p.add_argument("--role", default="top", choices=["front", "top", "left"])
    p.add_argument("--scale", type=float, default=1.0, help="坐标换算系数")
    p.add_argument("--pdf", help="原始 PDF（用于自动定比例、读沉孔深度）")
    p.add_argument("--auto-scale", action="store_true", help="自动定比例")
    p.add_argument("--restore-scale", type=float, default=1.4110555555555556)
    p.add_argument("--limit", type=int, default=12)
    p.add_argument("--thickness", type=float, help="板厚（不给就从左视图等宽横带推）")
    p.add_argument("--cbore-depth", type=float, help="沉孔深度（不给就读图上的 Φnn ↧ d）")
    p.add_argument("--tap-depth", type=float, help="螺孔钻孔深（不给就读 n×M8 ↧d / ↧dEQS）")
    p.add_argument("--housing", action="store_true",
                   help="底板之上还有卧式凸台/内腔/主孔（箱体件），参数从三视图推")
    p.add_argument("--height", type=float, help="总高（不给就按图上候选自动取最大）")
    p.add_argument("--json", help="步骤 JSON 输出路径")
    p.add_argument("--out", help="DWG 输出路径")
    p.add_argument("--build", action="store_true", help="直接出 DWG")
    p.add_argument("--stl", action="store_true", help="同时出 STL")
    p.set_defaults(func=cmd_plate)

    p = sub.add_parser("batch", help="一个目录的零件图 PDF → 逐件 DWG/STL + Markdown 清单")
    p.add_argument("dir", help="零件图目录（也可以直接给一个 PDF）")
    p.add_argument("-o", "--out", default=os.path.join("out", "batch"), help="输出目录")
    p.add_argument("--pattern", default="*.pdf", help="文件名匹配（默认 *.pdf）")
    p.add_argument("--recurse", action="store_true", help="连子目录一起找")
    p.add_argument("--layer", default="轮廓线", help="轮廓线图层名")
    p.add_argument("--scale", type=float, default=None,
                   help="比例系数；不给就自动校准（要视觉模型），给了就不校准")
    p.add_argument("--no-text", action="store_true", help="不让视觉模型读图上文字（沉孔深度/箱体参数会缺）")
    p.add_argument("--no-vlm", action="store_true", help="纯几何跑：不拉模型、不校准（k=1.0）")
    p.add_argument("--no-cache", action="store_true", help="不用上次的校准结果与文字读数")
    p.add_argument("--kind", default="auto", choices=["auto", "plate", "housing"],
                   help="三视图件走哪条分支：auto = 看图自己判（默认）")
    p.add_argument("--housing", action="store_true", help="等于 --kind housing")
    p.add_argument("--parts", help="每件参数表 JSON：{\"零件名\": {\"kind\": \"housing\", \"height\": 140}}")
    p.add_argument("--height", type=float, help="箱体总高（不给就按图上候选自动取最大）")
    p.add_argument("--thickness", type=float, help="板厚（不给就从左视图等宽横带推）")
    p.add_argument("--cbore-depth", type=float, help="沉孔深度（不给就读图上的 Φnn ↧ d）")
    p.add_argument("--tap-depth", type=float, help="螺孔钻孔深（不给就读 n×M8 ↧d / ↧dEQS）")
    p.add_argument("--limit", type=int, default=12, help="校准最多试几处尺寸")
    p.add_argument("--no-build", action="store_true", help="只出步骤 JSON，不跑 AutoCAD")
    p.add_argument("--no-stl", action="store_true", help="不出 STL")
    p.set_defaults(func=cmd_batch)
    return ap


def main(argv=None) -> int:
    ap = build_parser()
    args = ap.parse_args(argv)
    if not getattr(args, "func", None):
        ap.print_help()
        return 0
    try:
        return int(args.func(args) or 0)
    except KeyboardInterrupt:
        return 130
    except Exception as e:
        print(f"出错：{e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
