"""img2acd：图片 → AutoCAD 操作步骤 → 自动出图（DWG/DWT）。"""

__version__ = "1.0.0"

from .console import harden_stdio
from .plan import Plan, PlanError, Step, parse_plan, to_drawing, to_markdown  # noqa: F401

# 重定向到 GBK 文件时 ✓ ✗ ⚠ 编不出来会崩，入口一进来就把输出硬化掉
harden_stdio()
