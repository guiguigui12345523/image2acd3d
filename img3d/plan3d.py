# -*- coding: utf-8 -*-
"""3D 步骤模型：profile（轮廓）→ extrude/revolve/box/cylinder（造体）→ boolean/move（组合）。

与 2D 版 plan.py 的关键差别：
- 2D 是「画线」，3D 是「造体 + 布尔」，所以每步要带 **body id**，布尔要引用 target/tool；
- 坐标仍是 mm，y/z 由各 op 自己定义（profile 用 XY 平面，axis 用 XY 平面上的两点）。
"""
from __future__ import annotations

import json
import math
import os
from dataclasses import asdict, dataclass, field
from typing import Any, Dict, List, Optional

OPS = ("profile", "extrude", "revolve", "box", "cylinder", "boolean", "move", "text")
BOOLEAN_HOW = ("union", "subtract")


class Plan3DError(Exception):
    pass


def _pt(v) -> Optional[List[float]]:
    if isinstance(v, (list, tuple)) and len(v) >= 2:
        out = []
        for x in v[:3]:
            try:
                out.append(float(x))
            except (TypeError, ValueError):
                return None
        return out
    return None


def _pts(v) -> List[List[float]]:
    out = []
    for p in (v or []):
        q = _pt(p)
        if q:
            out.append(q)
    return out


@dataclass
class Step3D:
    op: str
    layer: str = "OUTLINE"
    desc: str = ""
    body: str = ""                 # 本步产出的实体 id
    ref: str = ""                  # 引用的轮廓 id
    points: List[List[float]] = field(default_factory=list)   # profile 轮廓（XY）
    closed: bool = True
    height: float = 0.0            # extrude / cylinder 高度
    axis: List[List[float]] = field(default_factory=list)     # revolve 轴：两点
    angle: float = 360.0           # revolve 角度
    corner: Optional[List[float]] = None                      # box 基点 / cylinder 底面圆心
    size: List[float] = field(default_factory=list)           # box 的 lx,ly,lz
    radius: float = 0.0            # cylinder 半径
    axis: str = "z"                # cylinder 轴向：z（默认，命令行直接造）/ x / y（要先转 UCS）
    target: str = ""               # boolean 目标体
    tool: str = ""                 # boolean 工具体
    how: str = "subtract"          # boolean: union | subtract
    delta: List[float] = field(default_factory=list)          # move 位移
    text: str = ""                 # text
    at: Optional[List[float]] = None
    id: int = 0

    def to_dict(self) -> Dict[str, Any]:
        d = {}
        for k, v in asdict(self).items():
            if v in ("", None, [], 0.0, 0) and k not in ("op", "height", "angle"):
                continue
            d[k] = v
        d["op"] = self.op
        return d

    @staticmethod
    def from_dict(d: Dict[str, Any]) -> "Step3D":
        s = Step3D(op=str(d.get("op", "")).strip().lower())
        s.layer = str(d.get("layer") or "OUTLINE").strip() or "OUTLINE"
        s.desc = str(d.get("desc") or "").strip()
        s.body = str(d.get("body") or "").strip()
        s.ref = str(d.get("ref") or d.get("profile") or "").strip()
        s.points = _pts(d.get("points"))
        s.closed = bool(d.get("closed", True))
        s.height = float(d.get("height") or 0.0)
        ax = d.get("axis") or []
        s.axis = _pts(ax)
        s.angle = float(d.get("angle") or 360.0)
        s.corner = _pt(d.get("corner"))
        sz = d.get("size") or []
        s.size = [float(x) for x in sz[:3]] if isinstance(sz, (list, tuple)) else []
        s.radius = float(d.get("radius") or 0.0)
        s.axis = str(d.get("axis") or "z").strip().lower() or "z"
        s.target = str(d.get("target") or "").strip()
        s.tool = str(d.get("tool") or "").strip()
        s.how = str(d.get("how") or "subtract").strip().lower()
        s.delta = [float(x) for x in (d.get("delta") or [])[:3]]
        s.text = str(d.get("text") or "").strip()
        s.at = _pt(d.get("at"))
        return s

    def label(self) -> str:
        if self.op == "profile":
            return f"轮廓 {self.body}（{len(self.points)} 点）"
        if self.op == "extrude":
            return f"拉伸 {self.body} h={self.height:g}"
        if self.op == "revolve":
            return f"回转 {self.body} {self.angle:g}°"
        if self.op == "box":
            return f"长方体 {self.body} {self.size}"
        if self.op == "cylinder":
            return f"圆柱 {self.body} R{self.radius:g} h={self.height:g}"
        if self.op == "boolean":
            return f"布尔 {self.how} {self.target} - {self.tool}"
        if self.op == "move":
            return f"移动 {self.body} {self.delta}"
        return f"{self.op}"


@dataclass
class Plan3D:
    title: str = ""
    category: str = ""
    summary: str = ""
    layers: List[Dict[str, Any]] = field(default_factory=list)
    steps: List[Step3D] = field(default_factory=list)
    notes: List[str] = field(default_factory=list)
    meta: Dict[str, Any] = field(default_factory=dict)

    # ---- 序列化
    def to_dict(self) -> Dict[str, Any]:
        return {
            "title": self.title, "category": self.category, "summary": self.summary,
            "layers": self.layers or [{"name": "OUTLINE", "color": 7}],
            "steps": [s.to_dict() for s in self.steps],
            "notes": self.notes, "meta": self.meta,
        }

    def save(self, path: str) -> None:
        os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(self.to_dict(), f, ensure_ascii=False, indent=1)

    @staticmethod
    def load(path: str) -> "Plan3D":
        with open(path, "r", encoding="utf-8") as f:
            return Plan3D.from_dict(json.load(f))

    @staticmethod
    def from_dict(d: Dict[str, Any]) -> "Plan3D":
        p = Plan3D(
            title=str(d.get("title") or "").strip(),
            category=str(d.get("category") or "").strip(),
            summary=str(d.get("summary") or "").strip(),
            layers=list(d.get("layers") or []),
            notes=[str(x) for x in (d.get("notes") or [])],
            meta=dict(d.get("meta") or {}),
        )
        p.steps = [Step3D.from_dict(x) for x in (d.get("steps") or []) if isinstance(x, dict)]
        return p


# ---------------------------------------------------------------- 校验
def normalize(plan: Plan3D) -> Plan3D:
    """丢掉不合法步骤，并做 3D 特有的引用/顺序校验。"""
    kept: List[Step3D] = []
    bodies: Dict[str, Step3D] = {}
    profiles: Dict[str, Step3D] = {}
    last_body = ""

    for i, s in enumerate(plan.steps, 1):
        s.op = (s.op or "").lower()
        if s.op not in OPS:
            plan.notes.append(f"第 {i} 步：不支持的 op「{s.op}」已丢弃")
            continue

        if s.op == "profile":
            if len(s.points) < 3:
                plan.notes.append(f"第 {i} 步：轮廓点数不足 3，已丢弃")
                continue
            s.body = s.body or f"p{len(profiles) + 1}"
            profiles[s.body] = s
            kept.append(s)
            continue

        if s.op in ("extrude", "revolve"):
            if not s.ref or s.ref not in profiles:
                plan.notes.append(f"第 {i} 步：{s.op} 引用了不存在的轮廓「{s.ref}」，已丢弃")
                continue
            if s.op == "extrude" and s.height <= 0:
                plan.notes.append(f"第 {i} 步：拉伸高度必须 > 0，已丢弃")
                continue
            if s.op == "revolve":
                if len(s.axis) < 2 or s.angle <= 0:
                    plan.notes.append(f"第 {i} 步：回转需要两点轴线且角度 > 0，已丢弃")
                    continue
            s.body = s.body or f"b{len(bodies) + 1}"
            bodies[s.body] = s
            last_body = s.body
            kept.append(s)
            continue

        if s.op == "box":
            if not s.corner or len(s.size) < 2 or min(s.size) <= 0:
                plan.notes.append(f"第 {i} 步：长方体缺基点或尺寸，已丢弃")
                continue
            s.body = s.body or f"b{len(bodies) + 1}"
            bodies[s.body] = s
            last_body = s.body
            kept.append(s)
            continue

        if s.op == "cylinder":
            if not s.corner or s.radius <= 0 or s.height <= 0:
                plan.notes.append(f"第 {i} 步：圆柱缺圆心/半径/高度，已丢弃")
                continue
            s.body = s.body or f"b{len(bodies) + 1}"
            bodies[s.body] = s
            last_body = s.body
            kept.append(s)
            continue

        if s.op == "boolean":
            if s.how not in BOOLEAN_HOW:
                plan.notes.append(f"第 {i} 步：布尔方式「{s.how}」不支持，已丢弃")
                continue
            if s.target not in bodies:
                plan.notes.append(f"第 {i} 步：布尔目标「{s.target}」不存在，已丢弃")
                continue
            # 脚本层用「全选 → 移除最后 → 选最后」实现，因此工具体必须是**刚创建的那个**
            if s.tool != last_body:
                plan.notes.append(
                    f"第 {i} 步：布尔工具「{s.tool}」不是刚创建的实体（{last_body}）。"
                    "命令行只能可靠选中最后创建的对象，已丢弃——把布尔紧跟在造体之后")
                continue
            kept.append(s)
            continue

        if s.op == "move":
            if not s.body or not s.delta:
                plan.notes.append(f"第 {i} 步：移动缺实体或位移，已丢弃")
                continue
            kept.append(s)
            continue

        if s.op == "text":
            if not s.text or not s.at:
                plan.notes.append(f"第 {i} 步：文字缺内容或位置，已丢弃")
                continue
            kept.append(s)
            continue

    plan.steps = kept
    for i, s in enumerate(plan.steps, 1):
        s.id = i
    return plan


def check(plan: Plan3D) -> List[str]:
    """几何一致性体检，返回问题清单（不修改 plan）。"""
    issues: List[str] = []
    bodies: Dict[str, Step3D] = {}
    profiles: Dict[str, Step3D] = {}
    for s in plan.steps:
        if s.op == "profile" and s.body:
            profiles[s.body] = s
        if s.op in ("extrude", "revolve", "box", "cylinder") and s.body:
            bodies[s.body] = s
    for s in plan.steps:
        if s.op == "revolve":
            prof = profiles.get(s.ref)
            ys = [p[1] for p in (prof.points if prof else [])]
            if ys and min(ys) < 0:
                issues.append(f"{s.body}: 回转轮廓跨过轴线（y 出现负值），REVOLVE 会失败")
            if len(s.axis) >= 2 and abs(s.axis[0][1] - s.axis[1][1]) > 1e-6:
                issues.append(f"{s.body}: 轴两点 y 不同，暂时只支持水平轴")
        if s.op == "boolean" and s.how == "subtract":
            if s.target not in bodies or s.tool not in bodies:
                issues.append(f"布尔引用了不存在的实体：{s.target}/{s.tool}")
    return issues


def summary_line(plan: Plan3D) -> str:
    kinds = {}
    for s in plan.steps:
        kinds[s.op] = kinds.get(s.op, 0) + 1
    body = "，".join(f"{k}×{v}" for k, v in kinds.items())
    return f"{plan.title or '未命名'}：{len(plan.steps)} 步（{body}）"


def to_markdown(plan: Plan3D, units: str = "mm") -> str:
    lines = [f"# {plan.title or '未命名'}", ""]
    if plan.category:
        lines.append(f"类型：{plan.category}")
    if plan.summary:
        lines.append(f"说明：{plan.summary}")
    lines += ["", f"共 {len(plan.steps)} 步，单位 {units}。", ""]
    lines += ["| # | 操作 | 实体 | 关键参数 |", "| --- | --- | --- | --- |"]
    for s in plan.steps:
        if s.op == "profile":
            arg = f"{len(s.points)} 点，闭合={s.closed}"
        elif s.op == "extrude":
            arg = f"ref={s.ref} h={s.height:g}"
        elif s.op == "revolve":
            arg = f"ref={s.ref} {s.angle:g}° 轴={s.axis}"
        elif s.op == "box":
            arg = f"基点={s.corner} 尺寸={s.size}"
        elif s.op == "cylinder":
            arg = f"圆心={s.corner} R{s.radius:g} h={s.height:g}"
        elif s.op == "boolean":
            arg = f"{s.how}: {s.target} ← {s.tool}"
        elif s.op == "move":
            arg = f"{s.delta}"
        else:
            arg = s.text
        lines.append(f"| {s.id} | {s.op} | {s.body or '-'} | {arg} |")
    if plan.notes:
        lines += ["", "## 备注", ""] + [f"- {n}" for n in plan.notes]
    return "\n".join(lines) + "\n"
