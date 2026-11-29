# -*- coding: utf-8 -*-
"""控制台输出别把链路打断。

Windows 上把 stdout 重定向到文件/管道时用的是本地代码页（GBK），
而 `demo3d.py` / `cli3d.py` 里打的 ✓ ✗ ⚠ 这些字符编不出来，
`print()` 会抛 UnicodeEncodeError，整条出图链路明明成功了却被判失败。

`harden_stdio()` **只换错误处理**（errors="replace"），不动编码：
- 交互式控制台（走 UTF-16 控制台 API）照旧显示原字符；
- 重定向到 GBK 文件时降级成 "?"，不抛异常。

从 `img3d/__init__.py` 导入时自动调用，所有入口（`demo3d.py`、
`python -m img3d.cli3d`）都覆盖到，不用各改各的。
"""
from __future__ import annotations

import sys


def harden_stdio() -> None:
    """把 stdout/stderr 的编码错误从「抛异常」改成「替换成 ?」。"""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(errors="replace")
        except (AttributeError, ValueError, OSError):
            # 流被换成了别的对象（IDE / 测试框架捕获），那就别动
            pass
