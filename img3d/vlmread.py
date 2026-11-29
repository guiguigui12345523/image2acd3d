# -*- coding: utf-8 -*-
"""本地视觉模型的「只读数字」通道。

和 2D 版 `vlm.py`（让它输出坐标/步骤）刻意分开：这里**只让它读数字**，
输入是一小块尺寸标注的裁图，输出必须是纯数字，读不出来就回 unknown。
坐标一律来自几何（标注层），不经模型——2D 版已证明它报坐标不可靠。
"""
from __future__ import annotations

import base64
import os
import re
import time
from typing import Callable, Optional

PROMPT = (
    "这是机械零件图上的一处尺寸标注的局部截图。"
    "请只回答框中间那个数字本身，不要单位、不要解释、不要写别的字。"
    "如果数字带 Φ、φ、R、M、°、: 等前缀或后缀，就把它们一起原样写出来。"
    "看不清就只回答 unknown。"
)

_Log = Callable[[str], None]


def ensure_server(wait: float = 420.0, log: Optional[_Log] = None) -> str:
    """确保本地模型服务在跑，返回 base url。

    注意：`config.load_config()` **不会**填 `backend`（2D 版是在 cli/gui 里接的），
    这里补上，否则 `vlm.Server.start()` 会报「没找到 llama-server.exe」。
    """
    from . import config as C
    from . import vlm as V

    cfg = C.load_config()
    if cfg.backend is None:
        cfg.backend = C.find_backend()
    srv = V.Server(cfg, log=log or (lambda s: None))
    srv.start(wait=wait)
    return cfg.server_url


def _to_uri(png_path: str) -> str:
    with open(png_path, "rb") as f:
        return "data:image/png;base64," + base64.b64encode(f.read()).decode("ascii")


def ask_number(url: str, png_path: str, prompt: str = PROMPT,
               max_tokens: int = 24, timeout: float = 180.0) -> str:
    """把一张裁图丢给模型，返回它的原话（未解析）。"""
    from . import vlm as V

    msgs = [{"role": "user", "content": [
        {"type": "text", "text": prompt},
        {"type": "image_url", "image_url": {"url": _to_uri(png_path)}},
    ]}]
    raw, _finish = V.chat(url, msgs, max_tokens=max_tokens, temperature=0.0, timeout=timeout)
    return (raw or "").strip()


_NUM = re.compile(r"^\d+(?:\.\d+)?$")


def parse_number(raw: str) -> Optional[float]:
    """只接受「纯数字」：带 Φ/R/M/°/: 的都返回 None（它不是线性尺寸）。"""
    if not raw:
        return None
    s = raw.strip().strip("。.,，").replace(" ", "")
    if s.lower() in ("unknown", "不确定", "看不清", "none", ""):
        return None
    if not _NUM.match(s):
        return None
    try:
        v = float(s)
    except ValueError:
        return None
    return v if v > 0 else None
