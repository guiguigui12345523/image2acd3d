# -*- coding: utf-8 -*-
"""3D 版命令行入口。

    python -m img3d.cli3d check plan.3d.json      # 校验步骤（引用/顺序/几何）
    python -m img3d.cli3d build plan.3d.json      # 出 DWG（--stl 同时出 STL）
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
