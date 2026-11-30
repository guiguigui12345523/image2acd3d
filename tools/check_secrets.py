# -*- coding: utf-8 -*-
"""提交前密钥扫描（pre-commit 用，也可以手动跑）。

    python tools/check_secrets.py            # 只扫暂存区（pre-commit 钩子就是这个）
    python tools/check_secrets.py --all      # 扫全部已跟踪 + 未跟踪（不含 .gitignore 的）
    python tools/check_secrets.py --path x   # 扫指定文件（调试用）

命中就打印 `文件:行号  类型  掩码预览` 并以 1 退出，钩子会拦住这次提交。
**只打印掩码**（前 8 位 + 长度），不把密钥值写进终端/日志。

误报放过：行尾写 `check-secrets: ignore`；占位符（your-xxx / xxxxxx / <...> /
REDACTED / example / dummy）不算；工具自身与钩子脚本不扫。
"""
from __future__ import annotations

import argparse
import re
import subprocess
import sys
from typing import Iterable, Iterator, List, Tuple

# 规则按高置信度排列：宁可漏一点，也别把正常代码拦死
# 模式用字符串拼接写，避免本文件自己被自己的规则扫中
PATTERNS: List[Tuple[str, "re.Pattern[str]"]] = [
    ("GitHub Token", re.compile(r"gh" r"[pousr]_[A-Za-z0-9]{36,}")),
    ("GitHub Fine-grained", re.compile(r"github_pat" r"_[A-Za-z0-9_]{50,}")),
    ("OpenAI/DeepSeek Key", re.compile(r"sk" r"-[A-Za-z0-9]{32,}")),
    ("AWS Access Key", re.compile(r"AK" r"IA[0-9A-Z]{16}")),
    ("Google API Key", re.compile(r"AI" r"za[0-9A-Za-z_\-]{35}")),
    ("Slack Token", re.compile(r"xox" r"[baprs]-[A-Za-z0-9\-]{10,}")),
    ("PEM private key", re.compile(r"-----BEGIN" r" (?:RSA |OPENSSH |EC |DSA |PGP )?PRIVATE KEY-----")),
    ("hardcoded credential", re.compile(
        r"(?i)(api[_-]?key|secret|passwd|password|access[_-]?token)"
        r"\s*[:=]\s*[\"'][^\"'\s]{12,}[\"']")),
]

# 这些文件本身就是"拿规则去匹配"的实现，不参与扫描
SKIP_PATHS = {"tools/check_secrets.py", ".githooks/pre-commit"}

# 占位符不算泄露
PLACEHOLDERS = ("your-", "your_", "xxxx", "<", "redacted", "example", "dummy",
                "placeholder", "changeme", "****", "s3cret", "0.0.0.0")

MAX_BYTES = 2 * 1024 * 1024      # 超过 2MB 的文件不扫（二进制/数据）
BINARY_SNIFF = 8000


def _git(*args: str) -> bytes:
    r = subprocess.run(["git", *args], capture_output=True)
    return r.stdout


def staged_files() -> List[str]:
    out = _git("diff", "--cached", "--name-only", "--diff-filter=ACM", "-z")
    return [p for p in out.decode("utf-8", "replace").split("\0") if p]


def all_files() -> List[str]:
    names = _git("ls-files", "-z").decode("utf-8", "replace").split("\0")
    extra = _git("ls-files", "-o", "--exclude-standard", "-z").decode("utf-8", "replace").split("\0")
    return sorted({p for p in names + extra if p})


def blob(path: str) -> bytes:
    """取暂存区内容（还没 add 的改动不算，免得扫到半成品）。"""
    return _git("show", f":{path}")


def read_file(path: str) -> bytes:
    with open(path, "rb") as f:
        return f.read()


def _iter_lines(data: bytes) -> Iterator[Tuple[int, str]]:
    for i, line in enumerate(data.decode("utf-8", "replace").splitlines(), 1):
        yield i, line


def _mask(s: str) -> str:
    head = s[:8]
    return f"{head}...({len(s)} chars)"


def scan_bytes(data: bytes) -> List[Tuple[int, str, str]]:
    """返回 [(行号, 类型, 掩码预览)]。"""
    if len(data) > MAX_BYTES or b"\0" in data[:BINARY_SNIFF]:
        return []
    hits: List[Tuple[int, str, str]] = []
    for no, line in _iter_lines(data):
        if "check-secrets: ignore" in line:
            continue
        low = line.lower()
        for name, rx in PATTERNS:
            m = rx.search(line)
            if not m:
                continue
            val = m.group(0)
            if any(p in low for p in PLACEHOLDERS):
                continue
            hits.append((no, name, _mask(val)))
            break
    return hits


def scan_paths(paths: Iterable[str], use_index: bool) -> Tuple[int, int]:
    """扫一批文件；返回 (文件数, 命中数)。"""
    n_files = n_hits = 0
    for p in paths:
        if p in SKIP_PATHS or p.startswith(".githooks/"):
            continue
        data = blob(p) if use_index else read_file(p)
        if not data:
            continue
        n_files += 1
        for no, name, preview in scan_bytes(data):
            n_hits += 1
            print(f"{p}:{no}  [{name}]  {preview}")
    return n_files, n_hits


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="提交前密钥扫描")
    ap.add_argument("--staged", action="store_true",
                    help="只扫暂存区（默认行为，显式写出来给钩子用）")
    ap.add_argument("--all", action="store_true", help="扫全部跟踪 + 未跟踪文件")
    ap.add_argument("--path", action="append", default=[], help="只扫这些文件（可重复）")
    args = ap.parse_args(argv)

    if args.path:
        files, use_index = args.path, False
    elif args.all:
        files, use_index = all_files(), False
    else:
        files, use_index = staged_files(), True

    n_files, n_hits = scan_paths(files, use_index)
    if n_hits:
        print(f"\n{n_hits} possible secret(s) found in {n_files} file(s)."
              f"\nIf it is a placeholder, add the comment  check-secrets: ignore  on that line;"
              f" otherwise remove it from the commit and rotate the key.")
        return 1
    print(f"check-secrets: scanned {n_files} file(s), no secret-like string found.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
