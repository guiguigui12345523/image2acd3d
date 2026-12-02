# -*- coding: utf-8 -*-
"""难图回归对账：把一批出图结果和 samples/hard/expected.json 比一遍。

用法（在仓库根目录）：
    python -m img3d.cli3d batch "samples\\hard" -o "out\\hard" --scale 0.25 --no-cache
    python tools\\check_hard.py "out\\hard"

它只读产物（清单.md + 各件 STL），不重新出图，所以也能直接对历史输出目录跑。

退出码：0 = 全部达标；1 = 有差距（会打印差在哪一轴、差多少）。
"""

import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from img3d.batch import stl_bbox  # noqa: E402

EXPECTED_PATH = os.path.join(ROOT, "samples", "hard", "expected.json")


def read_text(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


def parse_table(md):
    """清单.md 顶部那张表：零件 → 行字典。"""
    rows = {}
    for line in md.splitlines():
        line = line.strip()
        if not line.startswith("|"):
            continue
        cells = [c.strip() for c in line.strip("|").split("|")]
        if len(cells) < 6 or cells[0] in ("零件", "") or set(cells[0]) <= set("- "):
            continue
        rows[cells[0]] = {
            "route": cells[1],
            "k": cells[2],
            "bbox": cells[3],
            "faces": cells[4],
            "status": cells[5],
        }
    return rows


def parse_sections(md):
    """逐件说明：零件 → 该段的所有行。标题形如 '### 异形支架（ok，5.5s）'。"""
    out, cur = {}, None
    for line in md.splitlines():
        m = re.match(r"^###\s+(.+?)\s*(?:（|\(|$)", line.strip())
        if m:
            cur = m.group(1).strip()
            out[cur] = []
        elif cur is not None:
            out[cur].append(line)
    return out


def count(pattern, text):
    m = re.search(pattern, text)
    return int(m.group(1)) if m else 0


def find_stl(outdir, part):
    direct = os.path.join(outdir, part, part + ".stl")
    if os.path.isfile(direct):
        return direct
    for base, _dirs, files in os.walk(outdir):
        for name in files:
            if name.lower().endswith(".stl") and os.path.splitext(name)[0] == part:
                return os.path.join(base, name)
    return None


def main(argv):
    if not argv:
        print(__doc__)
        return 2
    outdir = os.path.abspath(argv[0])
    expect_path = EXPECTED_PATH
    if "--expected" in argv:
        expect_path = os.path.abspath(argv[argv.index("--expected") + 1])

    md_path = os.path.join(outdir, "清单.md")
    if not os.path.isfile(md_path):
        print(f"[x] 找不到 {md_path}（先跑一次 batch）")
        return 2

    md = read_text(md_path)
    table = parse_table(md)
    sections = parse_sections(md)
    expected = json.loads(read_text(expect_path))["parts"]

    print(f"对账目录：{outdir}")
    print(f"标准答案：{expect_path}\n")

    fails = 0
    for part, exp in expected.items():
        row = table.get(part)
        body = "\n".join(sections.get(part, []))
        plan = ""
        notes = []
        for line in sections.get(part, []):
            s = line.strip()
            if s.startswith("- 计划："):
                plan = s[5:]
            elif s.startswith("- 备注："):
                notes.append(s[5:])

        print(f"── {part} " + "─" * max(0, 46 - len(part)))
        if row is None:
            print(f"  [x] 清单里没有这件")
            fails += 1
            continue

        stl = find_stl(outdir, part)
        if stl:
            faces, box = stl_bbox(stl)
            got = sorted(box, reverse=True)
            print(f"  实测 STL：{faces} 面  包围盒 "
                  f"{box[0]:.1f}×{box[1]:.1f}×{box[2]:.1f}")
        else:
            got, faces = None, 0
            print("  [x] 找不到 STL")

        # 1) 外形
        want = sorted(exp["bbox_mm"], reverse=True)
        if got:
            diff = [abs(a - b) for a, b in zip(got, want)]
            ok = max(diff) <= exp["bbox_tol"]
            print(f"  {'[✓]' if ok else '[x]'} 外形  "
                  f"想要 {want[0]:.1f}×{want[1]:.1f}×{want[2]:.1f}  "
                  f"差 {diff[0]:.1f}/{diff[1]:.1f}/{diff[2]:.1f} mm"
                  f"（容差 {exp['bbox_tol']}）")
            fails += 0 if ok else 1

        # 2) 路线
        ok = row["route"] == exp["route"]
        print(f"  {'[✓]' if ok else '[x]'} 路线  {row['route']}（应 {exp['route']}）")
        fails += 0 if ok else 1

        # 3) 孔
        holes = count(r"(\d+)\s*个通孔", plan)
        ok = holes == exp["holes"]
        print(f"  {'[✓]' if ok else '[x]'} 通孔  {holes} 个（应 {exp['holes']}）")
        fails += 0 if ok else 1

        cb = count(r"(\d+)\s*个沉孔", plan)
        ok = cb == exp["counterbores"]
        print(f"  {'[✓]' if ok else '[x]'} 沉孔  {cb} 个（应 {exp['counterbores']}）")
        fails += 0 if ok else 1

        # 4) 孔没建时有没有说清楚（这决定是"已知缺口"还是"静默降级"）
        disclosed = any("孔" in n and any(w in n for w in ("未", "没", "跳过", "缺"))
                        for n in notes)
        silent = holes < exp["holes"] and not disclosed
        print(f"  {'[x]' if silent else '[·]'} 备注  "
              f"{'缺孔，但备注里一个字都没提 ← 静默降级' if silent else ('；'.join(notes) or '（无）')}")
        fails += 1 if silent else 0

        if exp.get("known_gap"):
            print(f"  已知缺口：{exp['known_gap']}")
        print()

    print("=" * 56)
    if fails:
        print(f"结论：{fails} 项不达标。上面每个 [x] 都是一条可改的线索。")
        return 1
    print("结论：全部达标——如果这次改的是这三处缺陷，可以收工了。")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
