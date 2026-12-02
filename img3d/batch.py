# -*- coding: utf-8 -*-
"""批量：一个目录的零件图 PDF → 每件 DWG/STL + 一份 Markdown 清单。

一条命令走完整条链（对应 docs/archive/交接文档.md「还没做的」第 1 项；接手先看 AGENTS.md）：

    python -m img3d.cli3d batch "C:\\Users\\Lenovo\\Downloads\\零件图"

每件都按同一套规则走：PDF → 还原 DXF → 三视图 → 环 → 建模步骤 → DWG/STL → 包围盒自检。
**一件失败不影响其他件**，失败/跳过都写进清单（`清单.md` + `batch.json`）。

守则（和项目里其他模块一致）：
- 依赖全部可注入（`Deps`）：测试里可以不装 AutoCAD、不起视觉模型就跑；
- **不猜**：路线判不出、板厚定不了、箱体总高有歧义 —— 一律记为「跳过」并写明原因，
  并把图上候选值、下一步该给什么参数一起写出来，等人重跑；
- 比例校准失败不硬算：退回 1.0 并在清单里标「未校准」；
- 模型读出来的东西（比例 k、图上文字）按**源 PDF 指纹**缓存，同目录重跑不必再问一遍。

混排目录（回转体 + 板类 + 箱体同在一个目录）不用一刀切：写一份参数表，逐件给：
    {"零件图-支座": {"kind": "housing", "height": 140},
     "零件图-底盖": {"thickness": 8},
     "零件图-旧件": {"skip": "图纸缺俯视图，待补"}}
然后 `batch 目录\\ --parts 参数表.json`。
"""
from __future__ import annotations

import glob
import json
import os
import struct
import time
from dataclasses import dataclass, field, replace
from typing import Callable, Dict, List, Optional, Sequence, Tuple

from .plan3d import check, normalize

STATUS_OK = "ok"
STATUS_SKIP = "skip"
STATUS_FAIL = "fail"

KIND_AUTO = "auto"
KIND_PLATE = "plate"
KIND_HOUSING = "housing"
KINDS = (KIND_PLATE, KIND_HOUSING)

# 参数表里每件允许写的键（写错就报错，不静默忽略）
SPEC_KEYS = {"kind", "height", "thickness", "cbore_depth", "tap_depth", "scale", "skip", "note"}


# ---------------------------------------------------------------- 选项与依赖
@dataclass
class BatchOptions:
    """一份批量任务的参数（对应命令行）。"""
    out_dir: str = os.path.join("out", "batch")
    pattern: str = "*.pdf"
    recurse: bool = False
    scale: Optional[float] = None          # None = 自动校准（要视觉模型）
    layer: str = "轮廓线"
    kind: str = KIND_AUTO                  # auto = 看图自己判板类/箱体；也可强制 plate / housing
    height: Optional[float] = None         # 箱体总高：不给就按图上候选自动定（取最大）
    thickness: Optional[float] = None      # 板厚：不给就从左视图等宽横带推
    cbore_depth: Optional[float] = None    # 沉孔深度：不给就读图上的「Φnn ↧ d」
    tap_depth: Optional[float] = None      # 螺孔钻孔深：不给就读「n×M8 ↧d / ↧dEQS」
    limit: int = 12                        # 校准最多试几处尺寸
    build: bool = True                     # False = 只出步骤 JSON，不跑 AutoCAD
    stl: bool = True
    read_text: bool = True                 # 是否让视觉模型读图上文字
    cache: bool = True                     # 复用上次的校准结果与文字读数
    parts: str = ""                        # 每件参数表（JSON）
    restore_scale: float = 1.4110555555555556


@dataclass
class Deps:
    """外部依赖，全部可换（测试注入假的）。

    convert(pdf, dxf) -> dict；recognize(dxf, layer=, scale=) -> Sheet；
    calibrate(pdf, dxf) -> Calibration|None；read_texts(pdf, dxf) -> [TextItem]；
    execute(plan, dwg, stl=) -> RunResult。
    """
    convert: Optional[Callable[..., object]] = None
    recognize: Optional[Callable[..., object]] = None
    calibrate: Optional[Callable[..., object]] = None
    read_texts: Optional[Callable[..., object]] = None
    execute: Optional[Callable[..., object]] = None


# ---------------------------------------------------------------- 单件结果
@dataclass
class PartResult:
    name: str
    pdf: str = ""
    route: str = ""
    status: str = STATUS_FAIL
    reason: str = ""
    hint: str = ""
    k: Optional[float] = None
    k_why: str = ""
    scale_trusted: bool = True          # False = 比例没定下来（回退 1.0 或样本不足）
    size: Optional[Tuple[float, float, float]] = None
    faces: int = 0
    dwg: str = ""
    stl: str = ""
    plan_json: str = ""
    summary: str = ""
    notes: List[str] = field(default_factory=list)
    elapsed: float = 0.0

    @property
    def ok(self) -> bool:
        return self.status == STATUS_OK

    def size_text(self) -> str:
        if self.size is None:
            return "—"
        return "×".join(f"{v:.1f}" for v in self.size)

    def to_dict(self) -> dict:
        return {"name": self.name, "pdf": self.pdf, "route": self.route,
                "status": self.status, "reason": self.reason, "hint": self.hint,
                "k": None if self.k is None else round(self.k, 5), "k_why": self.k_why,
                "scale_trusted": self.scale_trusted,
                "size": None if self.size is None else [round(v, 2) for v in self.size],
                "faces": self.faces, "dwg": self.dwg, "stl": self.stl,
                "plan_json": self.plan_json, "summary": self.summary,
                "notes": self.notes, "elapsed": round(self.elapsed, 1)}


@dataclass
class _Cal:
    """缓存下来的校准结果（和 dims.Calibration 同名字段，够用即可）。"""
    k: Optional[float]
    n: int = 0
    spread: float = 0.0
    trusted: bool = True


# ---------------------------------------------------------------- 小工具
def find_pdfs(root: str, pattern: str = "*.pdf", recurse: bool = False) -> List[str]:
    """目录里的零件图 PDF（按文件名排好，保证每次跑的顺序一样）。"""
    if os.path.isfile(root):
        return [root]
    if not os.path.isdir(root):
        return []
    if recurse:
        hits = [p for p in glob.glob(os.path.join(root, "**", pattern), recursive=True)
                if os.path.isfile(p)]
    else:
        hits = [p for p in glob.glob(os.path.join(root, pattern)) if os.path.isfile(p)]
    return sorted(hits, key=lambda p: os.path.basename(p).lower())


def stl_bbox(path: str) -> Tuple[int, Tuple[float, float, float]]:
    """二进制 STL 的（面数, 包围盒）：84 + 50×面数，别用「>1KB」判成功。"""
    with open(path, "rb") as f:
        d = f.read()
    n = (len(d) - 84) // 50
    if n <= 0:
        return (0, (0.0, 0.0, 0.0))
    xs: List[float] = []
    ys: List[float] = []
    zs: List[float] = []
    for i in range(n):
        base = 84 + i * 50 + 12
        for k in range(3):
            x, y, z = struct.unpack_from("<fff", d, base + k * 12)
            xs.append(x)
            ys.append(y)
            zs.append(z)
    return (n, (max(xs) - min(xs), max(ys) - min(ys), max(zs) - min(zs)))


def classify(sheet, kind: str = KIND_AUTO) -> Tuple[Optional[str], str]:
    """这条图该走哪条分支：('revolve'|'plate'|'housing'|None, 理由)。

    `kind="auto"`（默认）时自己判：左视图有大圆（凸台）+ 主视图有横向孔环（内腔）
    + 大圆够大 → 箱体件；否则按板类。判据见 `housing_signal()`。
    """
    if sheet is None:
        return (None, "没读出视图")
    if getattr(sheet, "complete", False):
        if kind == KIND_HOUSING:
            return (KIND_HOUSING, "三视图齐全 + 指定按箱体做 → 底板+凸台+内腔+主孔")
        if kind == KIND_AUTO:
            looks, why = housing_signal(sheet)
            if looks:
                return (KIND_HOUSING, f"自动判为箱体件（{why}）→ 底板+凸台+内腔+主孔")
            return (KIND_PLATE, "三视图齐全、没有凸台特征 → 板类（外形 extrude + 孔 subtract）")
        return (KIND_PLATE, "三视图齐全 → 板类（外形 extrude + 孔 subtract）")
    front = sheet.view("front")
    if front is None:
        return (None, "一张视图都没认出来（检查 --layer 是否对）")
    if front.centerline_axis:
        return ("revolve", "只有主视图 + 中心线 → 回转体（半剖轮廓 revolve）")
    return (None, "视图不全且主视图没有中心线，判不出路线（需人工指定）")


def housing_signal(sheet) -> Tuple[bool, str]:
    """看图判断「这是箱体件」：返回 (是否, 依据)。

    判据：左视图里有大圆（凸台）+ 主视图里有横向孔环（内腔）+ 凸台直径够大
    （≥ 俯视图短边的 40%，否则那只是板上的通孔）。三样都中才算，宁可不判。
    """
    from . import toplan as T

    if sheet is None or not getattr(sheet, "complete", False):
        return (False, "")
    top = sheet.view("top")
    if top is None:
        return (False, "")
    try:
        hd = T.derive_housing(sheet, texts=[], text_h=0.0, height_hint=None)
    except Exception:
        return (False, "")
    if hd.boss_dia <= 0 or hd.cavity_len <= 0:
        return (False, "")
    ref = min(top.width, top.height)
    if ref <= 0 or hd.boss_dia < 0.4 * ref:
        return (False, "")
    return (True, f"左视图大圆 Φ{hd.boss_dia:.0f}、主视图内腔长 {hd.cavity_len:.0f}")


def housing_hint(sheet) -> str:
    """被强制按板类做、但看着像箱体时的提示（只提示，不偷偷改路线）。"""
    looks, why = housing_signal(sheet)
    if not looks:
        return ""
    return (f"疑似箱体（{why}）：要出箱体件，去掉 --kind plate 即可自动判箱体"
            f"（或用参数表指定 \"kind\": \"housing\"）")


def load_parts(path: str) -> Dict[str, dict]:
    """读每件参数表：{"零件名": {"kind": "housing", "height": 140}}。

    键写错直接报错（静默忽略最坑：以为改了其实没生效）。
    """
    if not path:
        return {}
    # utf-8-sig：记事本/VS Code 存出来的 JSON 常带 BOM，别让用户为这个报错
    with open(path, encoding="utf-8-sig") as f:
        raw = json.load(f)
    if not isinstance(raw, dict):
        raise ValueError(f"{path} 应该是一个对象：{{\"零件名\": {{...}}}}")
    out: Dict[str, dict] = {}
    for name, spec in raw.items():
        if not isinstance(spec, dict):
            raise ValueError(f"{path} 里「{name}」应该是对象，不是 {type(spec).__name__}")
        bad = sorted(set(spec) - SPEC_KEYS)
        if bad:
            raise ValueError(f"{path} 里「{name}」有不认识的参数 {bad}，可用：{sorted(SPEC_KEYS)}")
        if "kind" in spec and spec["kind"] not in KINDS:
            raise ValueError(f"{path} 里「{name}」的 kind={spec['kind']!r} 不认识，"
                             f"只能是 {KINDS}")
        out[name] = dict(spec)
    return out


def apply_spec(opt: BatchOptions, spec: Optional[dict]) -> BatchOptions:
    """把某件的参数叠到全局选项上（skip / note 由调用方处理）。"""
    if not spec:
        return opt
    changes = {k: v for k, v in spec.items() if k in SPEC_KEYS - {"skip", "note"}}
    return replace(opt, **changes) if changes else opt


def _plan_problems(plan) -> List[str]:
    normalize(plan)
    return list(check(plan))


def _text_height(dxf: str, layer: str) -> float:
    """图上文字高度：标注层包围盒短边的 2%（和 `dims.read_all_text` 同一口径）。"""
    from . import dims as DM

    segs = DM.read_layer(dxf, layer)
    if not segs:
        return 0.0
    x0, y0, x1, y1 = DM._bbox(segs)
    return 0.02 * min(x1 - x0, y1 - y0)


# ---------------------------------------------------------------- 缓存
def _stamp(path: str) -> List[float]:
    """源文件指纹：大小 + 修改时间（纳秒，避免同秒内改动看不出变化）。"""
    st = os.stat(path)
    return [st.st_size, st.st_mtime_ns]


def _cache_load(work: str, what: str, stamp: List[float], params: dict):
    p = os.path.join(work, "cache", f"{what}.json")
    if not os.path.exists(p):
        return None
    try:
        with open(p, encoding="utf-8") as f:
            d = json.load(f)
    except (OSError, ValueError):
        return None
    if d.get("stamp") != stamp or d.get("params") != params:
        return None                       # 源 PDF 变了或参数变了 → 作废
    return d.get("value")


def _cache_save(work: str, what: str, stamp: List[float], params: dict, value) -> None:
    p = os.path.join(work, "cache", f"{what}.json")
    try:
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w", encoding="utf-8") as f:
            json.dump({"stamp": stamp, "params": params, "value": value},
                      f, ensure_ascii=False)
    except OSError:
        pass                              # 缓存写不进去不影响出图


# ---------------------------------------------------------------- 单件主流程
def build_part(pdf: str, deps: Deps, opt: BatchOptions,
               log: Optional[Callable[[str], None]] = None,
               spec: Optional[dict] = None) -> PartResult:
    """一个 PDF 走完整条链。任何一步出问题都变成 status，不抛给上层。"""
    say = log or (lambda s: None)
    t0 = time.time()
    name = os.path.splitext(os.path.basename(pdf))[0]
    r = PartResult(name=name, pdf=os.path.abspath(pdf))
    opt = apply_spec(opt, spec)
    work = os.path.join(opt.out_dir, name)
    dxf = os.path.join(work, f"{name}.dxf")

    def done(status: str, reason: str = "", hint: str = "") -> PartResult:
        r.status = status
        if reason:
            r.reason = reason
        if hint:
            r.hint = hint
        r.elapsed = time.time() - t0
        say(f"  [{status}] {name}" + (f"：{reason}" if reason else ""))
        return r

    note = (spec or {}).get("note")
    if note:
        r.notes.append(str(note))
    if (spec or {}).get("skip"):
        return done(STATUS_SKIP, str(spec["skip"]), hint="按参数表跳过；改好图纸/参数后删掉这条")

    try:
        os.makedirs(work, exist_ok=True)
        if deps.convert is None:
            return done(STATUS_FAIL, "没有 PDF 还原能力（deps.convert 未接）")
        info = deps.convert(pdf, dxf)
        n_ent = int((info or {}).get("entities") or 0)
        say(f"  还原：{os.path.basename(dxf)}（{n_ent} 实体）")
    except Exception as e:                                   # 扫描件、坏 PDF 都走这儿
        return done(STATUS_FAIL, f"PDF 还原失败：{e}",
                    hint="扫描件没有矢量路径，这条链只吃 CAD 导出的 PDF")

    stamp = _stamp(pdf)

    # ---- 比例 k：命令行 > 自动校准（可缓存）> 退回 1.0（并标出来）
    if opt.scale is not None:
        k, k_why = float(opt.scale), "命令行指定"
    elif deps.calibrate is None:
        k, k_why = 1.0, "未校准（没有视觉模型）→ DXF 原单位"
    else:
        params = {"limit": opt.limit, "restore_scale": round(opt.restore_scale, 9)}
        cached = _cache_load(work, "calibration", stamp, params) if opt.cache else None
        err = ""
        if cached is not None:
            cal = _Cal(cached.get("k"), cached.get("n", 0),
                       cached.get("spread", 0.0), cached.get("trusted", True))
            say("  校准：用上次的结果（源 PDF 没变）")
        else:
            cal = None
            try:
                cal = deps.calibrate(pdf, dxf)
            except Exception as e:
                err = str(e)
            if cal is not None:
                # dims.Calibration 的样本在 .samples 里；缓存里存的是个数
                cal = _Cal(getattr(cal, "k", None),
                           len(getattr(cal, "samples", []) or []),
                           float(getattr(cal, "spread", 0.0) or 0.0),
                           bool(getattr(cal, "trusted", True)))
                if opt.cache:
                    _cache_save(work, "calibration", stamp, params,
                                {"k": cal.k, "n": cal.n, "spread": cal.spread,
                                 "trusted": cal.trusted})
        if cal is None or getattr(cal, "k", None) is None:
            k = 1.0
            k_why = (f"比例未定（校准出错：{err}）→ 先按 DXF 原单位出图，尺寸别信" if err
                     else "比例未定（校准失败：一处尺寸都没读准）→ 先按 DXF 原单位出图，尺寸别信")
            r.scale_trusted = False
        else:
            k = float(cal.k)
            trusted = bool(getattr(cal, "trusted", True))
            k_why = (f"自动校准（{cal.n} 样本，离散 {cal.spread:.2%}"
                     f"{'' if trusted else '，样本不足'}）")
            r.scale_trusted = trusted
    r.k, r.k_why = k, k_why
    say(f"  比例：k={k:.5f}（{k_why}）")

    # ---- 视图 → 路线
    try:
        sheet = deps.recognize(dxf, layer=opt.layer, scale=k)
    except Exception as e:
        return done(STATUS_FAIL, f"视图识别失败：{e}")
    route, why = classify(sheet, kind=opt.kind)
    if route is None:
        return done(STATUS_SKIP, why,
                    hint="人工确认：--layer 是否对；图纸是否缺视图；再定用 --kind 还是参数表")
    r.route = route
    say(f"  路线：{why}")

    # ---- 图上文字（沉孔深度 / 箱体参数）：需要才读，读不到不影响主流程
    texts: List = []
    text_h = 0.0
    if opt.read_text and deps.read_texts is not None and route in (KIND_PLATE, KIND_HOUSING):
        params = {"layer": "标注"}
        cached = _cache_load(work, "texts", stamp, params) if opt.cache else None
        try:
            if cached is not None:
                from . import dims as DM

                texts = [DM.TextItem(box=tuple(t["box"]), text=t["text"]) for t in cached]
                say(f"  图上文字：{len(texts)} 条（用上次的读数）")
            else:
                texts = list(deps.read_texts(pdf, dxf) or [])
                if opt.cache:
                    _cache_save(work, "texts", stamp, params,
                                [{"box": [float(v) for v in t.box], "text": t.text}
                                 for t in texts])
                say(f"  图上文字：{len(texts)} 条")
            text_h = _text_height(dxf, "标注")
        except Exception as e:
            r.notes.append(f"读图上文字失败（沉孔深度/箱体参数可能缺）：{e}")
            texts, text_h = [], 0.0

    # ---- 造计划
    try:
        plan = _make_plan(route, sheet, opt, texts, text_h, r)
    except Exception as e:
        return done(STATUS_FAIL, f"建模步骤没造出来：{e}")
    if plan is None:                                         # _make_plan 已写好跳过原因与建议
        return done(STATUS_SKIP, r.reason, hint=r.hint)

    r.summary = getattr(plan, "summary", "")
    for p in _plan_problems(plan):
        r.notes.append(f"几何告警：{p}")
    for n in getattr(plan, "notes", []):       # 特征出处/推定说明要进清单，别只留在 JSON
        if n not in r.notes:
            r.notes.append(n)
    if not plan.steps:
        return done(STATUS_SKIP, "生成的计划没有可用步骤")

    r.plan_json = os.path.join(work, f"{name}.3d.json")
    plan.save(r.plan_json)

    if not opt.build:
        say(f"  步骤：{r.plan_json}")
        return done(STATUS_OK, "只出步骤（--no-build）")

    # ---- 出图
    if deps.execute is None:
        return done(STATUS_FAIL, "没有出图能力（deps.execute 未接）")
    dwg = os.path.join(work, f"{name}.dwg")
    stl = os.path.join(work, f"{name}.stl") if opt.stl else None
    try:
        res = deps.execute(plan, dwg, stl=stl)
    except Exception as e:
        return done(STATUS_FAIL, f"出图出错：{e}",
                    hint="先跑 `python tools/probe3d.py` 确认 AutoCAD 内核可用")
    if res is None or not getattr(res, "ok", False):
        err = getattr(res, "error", "未知原因")
        return done(STATUS_FAIL, f"出图失败：{err}",
                    hint="先跑 `python tools/probe3d.py` 确认 AutoCAD 内核可用")
    r.dwg = getattr(res, "path", "") or dwg
    if not (os.path.exists(r.dwg) and os.path.getsize(r.dwg) > 1024):
        return done(STATUS_FAIL, "DWG 没写出来或小于 1KB（accoreconsole 会「成功退出但什么都不写」）")

    # ---- 自检：STL 面数 + 包围盒（真 3D 尺寸，比计划里的数字硬）
    if stl and os.path.exists(stl):
        faces, bb = stl_bbox(stl)
        r.faces, r.size = faces, bb
        r.stl = stl
        if faces <= 50:
            return done(STATUS_FAIL, f"STL 只有 {faces} 个面（多半没造出实体）")
    return done(STATUS_OK)


def _make_plan(route: str, sheet, opt: BatchOptions, texts: Sequence,
               text_h: float, r: PartResult):
    """按路线造计划；判不了的返回 None 并把原因/建议写进 r。"""
    from . import loops as LP
    from . import toplan as T

    if route == "revolve":
        view = sheet.view("front")
        ol = LP.outline(sheet.geometry(view))
        if ol.outer is None:
            r.reason = "外形环没抽出来（视图可能是断线/虚线）"
            return None
        axis = T.axis_of(sheet, view)
        if axis is None:
            r.reason = "主视图里没有中心线，定不了回转轴"
            return None
        pad = T.end_pad(sheet.geometry(view), ol.outer.points, axis)
        prof = T.half_profile(ol.outer.points, axis, scale=1.0, pad=pad)
        notes = [f"外形环来自{view.name}（{len(ol.outer.points)} 点）"]
        if max(pad) > 1e-6:
            ch = T.chamfer_ends(prof, pad[0], pad[1])
            if ch[1][1] < ch[2][1] - 1e-6 or ch[-2][1] < ch[-3][1] - 1e-6:
                prof = ch
                notes.append(f"两端按补量做 45° 倒角 C{pad[0]:.1f}/C{pad[1]:.1f}"
                             "（推定：倒角线没并进环，补量即 C 值）")
            else:
                notes.append(f"两端各补 {pad[0]:.2f}/{pad[1]:.2f}（倒角线没并进环，按视图总长补齐）")
        keyways, kw_notes = T.keyway_specs(sheet, view, axis, ol, prof, pad)
        notes += kw_notes
        # 端面视图上的均布孔（法兰/盘类）：主视图那条母线里没有孔的信息，只能从端面取
        face = sheet.view("left") or sheet.view("top")
        holes, hole_notes = T.axial_holes(sheet, face)
        length = max(p[0] for p in prof)
        max_dia = 2 * max(p[1] for p in prof)
        if holes and length > 0.5 * max_dia:
            notes.append(f"端面上的 {len(holes)} 个小圆没当螺栓孔建——这件长 {length:.1f}、"
                         f"最大直径 {max_dia:.1f}，像轴类，端面小圆更可能是倒角或中心孔")
            holes = []
        notes += hole_notes
        # 只有主视图里真的出现非圆内环（键槽候选）时才提「键槽未建」，别拿废话盖住真问题
        has_internal = any(getattr(h, "radius", None) is None for h in ol.holes)
        return T.revolve_plan(prof, r.name, notes=notes, keyways=keyways,
                              holes=holes, mention_keyway=has_internal)

    # 板类 / 箱体
    pf = T.plate_features(sheet, role="top", thickness=opt.thickness)
    if not pf.outer_points:
        r.reason = "；".join(pf.notes) or "俯视图外形没抽出来"
        return None
    if pf.thickness is None:
        r.reason = f"板厚定不了：{pf.thickness_why}"
        r.hint = "给 --thickness，或在参数表里写 \"thickness\": <板厚>"
        return None
    notes = list(pf.notes)
    depths = _counterbores(pf, opt, texts, text_h, notes)
    if route == KIND_HOUSING:
        hd = T.derive_housing(sheet, texts, text_h, height_hint=opt.height)
        if hd.height <= 0:
            cands = " / ".join(f"{v:g}" for v in hd.height_candidates) or "无"
            r.reason = (f"箱体总高一个数字都没读到（候选：{cands}）")
            r.hint = ("纯几何（--no-vlm）时读不到尺寸文字；开模型重跑，或给 --height")
            return None
        if hd.cavity_dia <= 0:
            r.reason = "内腔直径只能从图上文字读到（这次没有读数）"
            r.hint = ("--no-vlm 下拿不到内腔 Φ；开模型重跑（默认就是开的），"
                      "或在参数表里给 kind=housing 与已读尺寸")
            return None
        for e in hd.evidence:
            r.notes.append(e)
        tapped, tp_notes = T.tapped_holes(sheet, hd, texts, text_h, depth_hint=opt.tap_depth)
        notes += tp_notes
        c = ((hd.bore_mouth_dia - hd.bore_dia) / 2
             if hd.bore_mouth_dia > hd.bore_dia > 0 else 0.0)
        if not (0.3 <= c <= 5.0):
            c = 0.0
        return T.housing_plan(pf.outer_points, pf.thickness, pf.through, hd, r.name,
                              counterbores=depths, notes=notes,
                              tapped=tapped, bore_chamfer=c)

    hint = housing_hint(sheet)
    if hint:
        r.hint = hint
    return T.plate_plan(pf.outer_points, pf.thickness, pf.through, r.name,
                        counterbores=depths, notes=notes)


def _counterbores(pf, opt: BatchOptions, texts: Sequence, text_h: float,
                  notes: List[str]):
    """沉孔 → [(x, y, r, 深度)]：深度只认命令行或读图上「Φnn ↧ d」，读不到就不挖。"""
    if not pf.cbore_rings:
        return []
    dmap: List[Tuple[float, float]] = []
    if opt.cbore_depth:
        dmap = [(2 * c[2], float(opt.cbore_depth)) for c in pf.cbore_rings]
    elif texts and text_h > 0:
        from . import dims as DM

        dmap = [(d.diameter, d.depth) for d in DM.depth_specs(texts, text_h)]
    out = []
    for c in pf.cbore_rings:
        dia = 2 * c[2]
        hit = [dep for d, dep in dmap if abs(d - dia) / max(dia, 1e-9) <= 0.06]
        if hit:
            out.append((c[0], c[1], c[2], hit[0]))
        else:
            notes.append(f"Φ{dia:.1f} 沉孔没读到深度，只挖通孔（要挖请用 --cbore-depth）")
    return out


# ---------------------------------------------------------------- 清单
def write_markdown(results: Sequence[PartResult], path: str, root: str = "",
                   elapsed: Optional[float] = None) -> str:
    """批量清单：一张总表 + 下一步 + 逐件备注。"""
    n_ok = sum(1 for r in results if r.status == STATUS_OK)
    n_skip = sum(1 for r in results if r.status == STATUS_SKIP)
    n_fail = sum(1 for r in results if r.status == STATUS_FAIL)
    n_warn = sum(1 for r in results if not r.scale_trusted)
    lines = [f"# 批量出图清单（{time.strftime('%Y-%m-%d %H:%M')}）", ""]
    if root:
        lines.append(f"目录：`{os.path.abspath(root)}`")
    head = f"共 {len(results)} 件：成功 {n_ok} / 跳过 {n_skip} / 失败 {n_fail}"
    if elapsed is not None:
        head += f"（用时 {elapsed:.1f}s）"
    if n_warn:
        head += f"；其中 {n_warn} 件比例未定 ⚠（外形尺寸不可信，见逐件说明）"
    lines.append(head)
    lines += ["", "| 零件 | 路线 | 比例 k | 外形（STL 包围盒） | 面数 | 状态 | 建议 |",
              "| --- | --- | --- | --- | --- | --- | --- |"]
    for r in results:
        k = "—" if r.k is None else f"{r.k:.5f}"
        if not r.scale_trusted:
            k += " ⚠"
        hint = (r.hint or "—").replace("|", "\\|")
        lines.append(f"| {r.name} | {r.route or '—'} | {k} | {r.size_text()} | "
                     f"{r.faces or '—'} | {r.status} | {hint} |")
    todo = [r for r in results if r.status != STATUS_OK and r.hint]
    if todo:
        lines += ["", "## 下一步（按参数表重跑）", ""]
        for r in todo:
            lines.append(f"- **{r.name}**：{r.hint}")
        lines += ["", "参数表格式（`parts.json`，键是文件名去掉 .pdf）：", "",
                  "```json", '{"零件名": {"kind": "housing", "height": 140}}', "```", "",
                  "```bat", "python -m img3d.cli3d batch 目录\\ --parts parts.json", "```"]
    if any(r.reason or r.notes or r.summary for r in results):
        lines += ["", "## 逐件说明", ""]
        for r in results:
            bits = []
            if r.k_why:
                bits.append(f"比例：{r.k_why}")
            if not r.scale_trusted:
                bits.append("⚠ 比例未定：这件的外形尺寸不可信——先给 --scale，"
                            "或等图上尺寸能读准了再出图")
            if r.summary:
                bits.append(f"计划：{r.summary}")
            if r.reason:
                bits.append(f"{'跳过' if r.status == STATUS_SKIP else '原因'}：{r.reason}")
            if r.hint:
                bits.append(f"建议：{r.hint}")
            if r.status == STATUS_OK:
                bits.append(f"产物：`{r.dwg}`"
                            + (f"、`{os.path.abspath(r.stl)}`" if r.stl else ""))
            bits += [f"备注：{n}" for n in r.notes]
            if not bits:
                continue
            lines.append(f"### {r.name}（{r.status}，{r.elapsed:.1f}s）")
            lines += [f"- {b}" for b in bits]
            lines.append("")
    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines).rstrip() + "\n")
    return path


def write_json(results: Sequence[PartResult], path: str, root: str = "",
               elapsed: Optional[float] = None) -> str:
    payload = {"root": os.path.abspath(root) if root else "",
               "generated": time.strftime("%Y-%m-%d %H:%M:%S"),
               "elapsed": None if elapsed is None else round(elapsed, 1),
               "counts": {s: sum(1 for r in results if r.status == s)
                          for s in (STATUS_OK, STATUS_SKIP, STATUS_FAIL)},
               "parts": [r.to_dict() for r in results]}
    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=1)
    return path


def run_batch(root: str, deps: Deps, opt: Optional[BatchOptions] = None,
              log: Optional[Callable[[str], None]] = None) -> List[PartResult]:
    """目录 → 逐件结果列表；清单同时落盘到 opt.out_dir。"""
    say = log or print
    opt = opt or BatchOptions()
    t0 = time.time()
    pdfs = find_pdfs(root, opt.pattern, opt.recurse)
    if not pdfs:
        say(f"没找到零件图（{root}，pattern={opt.pattern}）")
        return []
    specs = load_parts(opt.parts)
    if specs:
        known = {os.path.splitext(os.path.basename(p))[0] for p in pdfs}
        for name in sorted(set(specs) - known):
            say(f"⚠ 参数表里的「{name}」对不上任何 PDF（现有：{sorted(known)}）")
    say(f"找到 {len(pdfs)} 件，输出到 {os.path.abspath(opt.out_dir)}")
    results: List[PartResult] = []
    for i, pdf in enumerate(pdfs, 1):
        name = os.path.splitext(os.path.basename(pdf))[0]
        say(f"[{i}/{len(pdfs)}] {os.path.basename(pdf)}")
        try:
            results.append(build_part(pdf, deps, opt, log=log, spec=specs.get(name)))
        except Exception as e:                               # 兜底：一件炸了不影响整批
            results.append(PartResult(name=name, pdf=os.path.abspath(pdf),
                                      status=STATUS_FAIL, reason=f"未预料的错误：{e}"))
    total = time.time() - t0
    md = write_markdown(results, os.path.join(opt.out_dir, "清单.md"), root, total)
    write_json(results, os.path.join(opt.out_dir, "batch.json"), root, total)
    say(f"清单：{os.path.abspath(md)}（{total:.1f}s）")
    return results


# ---------------------------------------------------------------- 真实依赖
def real_deps(opt: Optional[BatchOptions] = None,
              log: Optional[Callable[[str], None]] = None) -> Deps:
    """接上真家伙：pdfcad / views / vlmread / dims / execute（模型服务按需拉起一次）。"""
    from . import dims as DM
    from . import execute as X
    from . import pdfcad
    from . import views as V
    from . import vlmread as R

    opt = opt or BatchOptions()
    say = log or (lambda s: None)
    state = {"url": None}

    def _url() -> str:
        if state["url"] is None:
            state["url"] = R.ensure_server(log=say)
            say(f"  模型服务 {state['url']}")
        return state["url"]

    def calibrate(pdf: str, dxf: str):
        return DM.calibrate(pdf, dxf, opt.restore_scale,
                            lambda p: R.ask_number(_url(), p), limit=opt.limit, log=None)

    def read_texts(pdf: str, dxf: str):
        return DM.read_all_text(pdf, dxf, lambda p: R.ask_number(_url(), p, prompt=DM.PROMPT_TEXT),
                                log=None)

    return Deps(convert=pdfcad.convert, recognize=V.recognize,
                calibrate=calibrate, read_texts=read_texts, execute=X.execute)


def batch_cmd(root: str, opt: BatchOptions, deps: Optional[Deps] = None,
              log: Optional[Callable[[str], None]] = None) -> List[PartResult]:
    """给命令行用的入口：不传 deps 就接真家伙。"""
    return run_batch(root, deps or real_deps(opt, log=log), opt, log=log)
