# AGENTS.md — 接手须知（img3d / img2acd-3d）

> 给任何新会话 / 新 agent 的第一份、也是唯一必读的文件。
> 目标：**5 分钟内能改第一行代码**。早期两份长文档已移到 `docs/archive/`，改代码不需要读它们。

`img3d` 把 **CAD 导出的矢量 PDF 零件图** 还原成 **AutoCAD 3D 实体（DWG）+ STL**：
`PDF → DXF（按颜色分图层）→ 三视图识别 → 走 plate / housing / revolve 三条路线之一 → 生成 LISP 脚本 → accoreconsole 执行`。

---

## 0. 现在到什么程度（2026-12-02 修复后实测）

`samples/hard/` 里两张故意做难的 1:1 图，**8 项检查全过**（`check_hard.py` 退出码 0），**零参数那条路也全过**：

| 件 | 路线 | 外形（STL） | 面数 | 孔 |
|---|---|---|---|---|
| 异形支架 260×160×20 | plate | 260.0×160.0×20.0 ✓ | 1192 | 通孔 8/8、沉孔 2/2 |
| 盲板法兰 Φ160×24 | revolve | 24.0×160.0×159.6 ✓ | 912 | 通孔 6/6（Φ11 / 分布圆 Φ136） |

- 比例：两件都不给 `--scale` 也读得出 `k=0.25000`（3 样本、离散 0.00%，可信）。原「静默回退 1.0 → 放大 4 倍」已不存在。
- 板类唯一剩下的收敛项：44×16 腰形槽不建模（备注里写了，判定为合格行为）。
- 回转体剩下的都是**命令行建不准、本来就要人工补**的：倒角/圆角、螺纹牙型（备注会点名）。
- 清单里若真出现「比例未定」，`清单.md` 表头会带 `⚠`、k 列带 `⚠`、逐件说明写「这件的外形尺寸不可信」——状态值仍是 `ok`（单测 `test_calibration_failure_falls_back_to_1` 锁着这个口径）。

> 复跑（2026-12-02 12:31，锁比例 → `out/hard`；12:32，零参数 → `out/verify-auto`）两次都是 8/8、退出码 0。
> 修复前状态：外形 2/2、孔特征 3/16、零参数 6 项不达标（证据见 `..\难图测试\难图测试报告.html` + 本文件 §5）。

---

## 1. 读什么、别读什么

| 想知道 | 读 |
|---|---|
| 现在能不能用、坏在哪、下一步 | **本文件** |
| 具体某个函数的实现 | 直接开下面「代码锚点」里的文件，按行号跳 |
| AutoCAD 命令实测表、历史坑清单 | `docs/archive/交接文档.md` §5、§6（**按需查，别通读**，18 KB） |
| 交付物清单、验收记录、系统设计、已知边界 | `docs/archive/交付文档.md` §2/§4/§5/§8（17 KB） |
| 安装步骤、使用者上手 | `README.md`（25 KB，只在装环境时读） |

`docs/archive/README.md` 是一张"想找什么 → 翻哪一节"的索引；两份旧文档里的"现状"停在 11-30，**数字别当现状**。
别做的事：不要为了"了解背景"把 `docs/archive/` 和 `README.md` 全读一遍；它们的价值在细节，不在接手。

---

## 2. 数据流与代码锚点（行号已核对，2026-12-02）

```
PDF ──pdfcad.convert──▶ DXF ──views.recognize──▶ Sheet{front,top,left}
     ──dims.calibrate──▶ k（比例）        ──toplan.*──▶ Plan3D
     ──script.build_scr──▶ .scr ──execute.run_core──▶ accoreconsole ──▶ DWG/STL
```

| 阶段 | 位置 |
|---|---|
| 颜色→图层、矢量采集、转 DXF | `img3d/pdfcad.py` — `LAYER_OF_COLOR:23`、`collect:56`、`convert:96`、`measure_dim_lines:149` |
| 视图分簇与角色判定 | `img3d/views.py` — `TOL_RATIO=0.03:35`、`cluster:115`、`class View:191`、`class Sheet:233`、`recognize:354`（自适应 pct 在 `:367`，「自成一簇的孔组并回宿主视图」在 `:456`）、`_judge:529`、`_checks:539` |
| 闭合环 / 圆识别 | `img3d/loops.py` — `class Loop:104`（`circularity:135`、`radius:141`）、`outline:312`、`build:531`、`profiles:558` |
| 尺寸读数与比例 | `img3d/dims.py` — `SPREAD_TOL=0.03:35`、`extension_span:113`（带 `slack`）、`text_blobs:204`、`_merge_gap_ok:278`、`_runs:287`（打断的标注线并回整条）、`_hits_blob:325`、`find_spots:335`、`Page.crop:493`、`_text_runs:534`（单字并回整串）、`read_all_text:564`、`depth_specs:617`、`thread_specs:682`、`calibrate:740`（离群剔除在尾部） |
| 三视图 → 3D 计划 | `img3d/toplan.py` — `axis_of:40`、`half_profile:85`、`keyway_specs:241`、`axial_holes:285`（端面均布小圆 → 轴向孔）、`revolve_plan:349`（`holes=()`）、`plate_thickness:421`、`plate_plan:465`、`plate_features:573`、`housing_plan:879` |
| 批量与清单 | `img3d/batch.py` — `restore_scale` 默认值 `:69`、`classify:172`、`build_part:314`、`_make_plan:486`（revolve 分支接 `axial_holes`）、`write_markdown:596`（`⚠` 标号）、`run_batch:673`、`real_deps` |
| CLI | `img3d/cli3d.py` — `_auto_scale:150`、`cmd_batch:407`、`build_parser:442` |

---

## 3. 环境（都已在位，不用装）

```
Python      C:\Users\Lenovo\AppData\Local\Programs\Python\Python314\python.exe   （ezdxf / pymupdf / matplotlib）
AutoCAD     C:\Program Files\Autodesk\AutoCAD 2027\accoreconsole.exe
本地 VLM    llama-server + Qwen3VL-8B-Instruct-Q4_K_M.gguf ，http://127.0.0.1:8123
            （img3d/vlmread.py:26 ensure_server 会复用已跑的实例，别重复拉模型）
            拉起前有显存闸门：vlm.Server.check_vram —— 剩余显存 < 需要量 85% 拦下（抛 VramError）并点名占用者，
            85%~100% 只提示。压过闸门设 IMG2CAD_VLM_FORCE=1（旧的 IMG3D_VLM_FORCE 继续认；
            阈值 IMG2CAD_VLM_MIN_FREE_MB，旧名 IMG3D_VLM_MIN_FREE_MB 也认）——与 2D 版同一套行为
```

`python -m img3d.cli doctor` 可自检这三样。

---

## 4. 跑法（复制即用，cwd = 仓库根）

```bat
:: 0) 环境自检：模型 / 推理后端 / AutoCAD 三样
python -m img3d.cli doctor

:: 1) 单张图走完整链（batch 也接单个 PDF；不给 --scale 就是自动校准那条路，难图夹具现在也读得对）
python -m img3d.cli3d batch "samples\hard\盲板法兰.pdf" -o "out\one"

:: 2) 批量 + 锁死比例（回归用这条，2 件 7.6 s）
python -m img3d.cli3d batch "samples\hard" -o "out\hard" --scale 0.25 --no-cache

:: 3) 对账：拿产物和标准答案逐项比，退出码 0 = 全过
python tools\check_hard.py "out\hard"

:: 4) 单独看中间态（batch 会把 DXF 留在产物目录里，不用自己还原）
python -m img3d.cli3d views "out\hard\异形支架\异形支架.dxf" --json "out\views.json"
python -m img3d.cli3d loops "out\hard\异形支架\异形支架.dxf" --json "out\loops.json"
python -m img3d.cli3d calibrate "samples\hard\异形支架.pdf" "out\hard\异形支架\异形支架.dxf"   :: 要 VLM，首跑会等模型
```

想从 PDF 重新还原 DXF（改了 `pdfcad` 才需要）：`python -m img3d.pdfcad "samples\hard\异形支架.pdf" "out\异形支架.dxf"`。

注意 `img3d.cli3d build` 吃的是**计划 JSON**、不是 PDF——它是链路末端，不是入口。入口只有 `batch`（以及 `plate` / `revolve` 这两个手动档）。
常用开关：`--scale` `--no-cache` `--no-vlm` `--no-text` `--kind {auto,plate,housing}` `--thickness` `--cbore-depth` `--limit` `--no-build` `--no-stl`。
单测：`python -m unittest discover -s tests -q`（**143 个用例，4.0 s，纯几何 + 闸门打桩，不依赖 AutoCAD / GPU / VLM**；本机没装 pytest，用 unittest 别多装东西）。其中 `tests/test_regress_3d.py` 的 7 个用例专钉 §5 那三条缺陷，改径向/分簇/尺寸读数前后各跑一次，数字要一模一样。`tests/test_vlm_vram_gate.py` 的 9 个用例用打桩锁住显存闸门的三档行为与两个环境变量名。

---

## 5. 三个曾经的缺陷 · 已修（2026-12-02）· 别再退回去

三条都有定点回归在 `tests/test_regress_3d.py`（7 个用例，纯几何、不碰 AutoCAD/VLM）。改这几处前先看它，改完跑一遍。

### 缺陷 1 · 自动比例校准静默失败 → 模型放大 4 倍 ✅
- **原来**：`清单.md` 写 `k=1.00000`，状态仍 `ok`，STL 包围盒正好真值的 4 倍。
- **根因（不是"延长线配错"）**：`find_spots` 把**被文字打断的标注线当成两条独立标注线**，拿半段中点当锚 → 最近的竖线是隔壁那条尺寸的延长线。异形支架 y=188 的 260 尺寸断成两段，锚落在 (900,188)，量到 x=620↔1180 = 560，`k=0.464`。第二层：裁数字时 `24` 被裁成 `2`（自绘单笔画「4」只有 3 笔，凑不出 blob），`k=0.0208`。两个样本互为离群被全剔 → `k=None` → 回退 1.0。
- **改法**：`dims._runs:287` 把同一 y、间隙"像文字槽"（`0.4*text_h ≤ gap ≤ max(8*text_h, 0.2*total)`）的共线线段并回整条，长度即尺寸距离；首尾相接（间隙≈0）的链式标注不并。`extension_span` 只当「这是个真尺寸」的闸门，并加 `slack`（延长线常离标注线留空）。`Page.crop:493` 优先按断口裁数字，blob 框降为第二候选；`_hits_blob:325` 丢掉压在数字块上的假线。`calibrate` 尾部：样本 <3 不做离群剔除，正好 2 个时打备注说明。
- **证据**：`calibrate` 现输出 `#1 260↔1040 k=0.25 / #2 120↔480 k=0.25 / #5 40↔160 k=0.25`，离散 0.00%。
- **别再退回去**：`test_span_is_the_whole_line_not_half`（100 / 200 两条堆叠尺寸必须各量自己）、`test_two_disagreeing_samples_are_kept_not_wiped`（2 个样本不许剔光 → 不许回退 1.0）。

### 缺陷 2 · 离得远的孔被切成独立视图 → 板类漏孔 ✅
- **原来**：支架 10 个圆只建 3 个通孔。
- **根因**：分簇容差是图幅对角线的 3%（`TOL_RATIO:35`，本例 ≈83.7 DXF 单位），孔离轮廓远就自成一簇 → `_judge` 记成 `other`（conf 0.3）；而 `plate_features` 只读 `role="top"` 的 `ol.holes`。
- **改法**：`views.recognize:456` 新增「2')」段——bbox 完全落在某个 front/top/left 视图框内、面积 ≤ 宿主 25% 的 `other` 块并回宿主 `segments`，备注写「N 个自成一簇的孔组并回了所在视图」。**刻意不动分簇阈值**，避免牵动 `_checks` 的长对正/高平齐。
- **证据**：俯视图 outline 现得 9 孔环 + 2 个同心岛 → 8 通孔（Φ14/Φ12/Φ10）+ 2 个 `cbore_rings`（Φ30）。
- **别再退回去**：`test_far_hole_goes_back_to_its_view`（俯视图正中的孔不许留在 `other`）。

### 缺陷 3 · 回转体只看主视图 → 左视图的孔静默丢失 ✅
- **原来**：法兰 6×Φ11 一个没建，备注连"孔没建"都不提；日志还打「只有主视图 + 中心线」，**这句是假象**（`views` 明明认出了 left，conf 0.90 / 512 图元）。
- **根因**：`classify:172` 只判 `sheet.complete`（要三视图齐全），缺俯视图就落 revolve 分支，而 revolve 只用主视图 `half_profile` 转一圈，左视图没进建模；`revolve_plan` 还会无条件追加「键槽、倒角未建」，把真问题盖掉。
- **改法**：新增 `toplan.axial_holes:285`——端面视图 outline 里取「半径 ≤0.25R、不同心、圆心不在轴线上」的小圆，按分布圆半径 4% 聚类取最大簇，角度差 <3° 去重；<2 个就返回空并写 note，不猜。`revolve_plan:349` 加 `holes=`：沿世界 X 造 `cylinder(axis="x")` 再 `subtract`；`mention_keyway` 只在主视图真有非圆内环时为真。`batch._make_plan:486` 的 revolve 分支取 `sheet.view("left") or sheet.view("top")` 当端面视图，并加盘类守卫（`length > 0.5*max_dia` 时判为倒角/中心孔，不建孔）。
- **证据**：summary 变「… + 6 个通孔」，备注写「端面视图 6 个均布小圆 → 轴向通孔 Φ11.0，分布圆 Φ136.0（左视图）」；STL 912 面、包围盒 24.0×160.0×159.6。
- **别再退回去**：`test_bolt_circle_becomes_axial_holes`、`test_concentric_boss_is_not_a_hole`（止口不许当孔）、`test_single_hole_is_not_guessed`、`test_holes_reach_the_plan`（6 个 `cylinder(axis="x")` + 6 个 subtract + summary 写通孔数）。

> 附加修的一处（缺陷 2 的延伸）：`Φ30` 与深度 `6` 被网格聚类切碎，且单字「6」按高宽比被转 90° 读成 `60` → 沉孔深度读不出。`dims._text_runs:534` 把单字并回整串、`read_all_text` 加「短边 <320 放大到 320」、旋转判据改为「宽 ≥ 高 或 宽度 ≤0.7*text_h（单字）则不旋转」。现读 13 条文字，`depth_specs` 得 `{Φ30: 6}`，2 个沉孔建出。

---

## 6. 回归夹具（别自己再画图）

`samples/hard/` = 两张 1:1 矢量图 + 标准答案，`make_hard_drawings.py` 可重画：

| 文件 | 说明 |
|---|---|
| `异形支架.pdf` | A2，D 形外形（R80 端 + 2×R20 圆角）、10 圆孔、2×Φ30↧6 沉孔、44×16 腰形槽 |
| `盲板法兰.pdf` | A3，Φ160×16 + 止口 Φ120×8，6×Φ11 / Φ136 分布圆，只有主+左两视图 |
| `expected.json` | 标准答案：路线、包围盒（容差 1.5 mm）、通孔数、沉孔数、以及"已知缺口"说明 |
| `make_hard_drawings.py` | 生成脚本：pymupdf 矢量绘制，数字用自写单笔画字体（因为链只吃矢量、不吃文本对象） |

**为什么自画而不是找现成图**：网上零件图基本是位图，`pdfcad.collect` 靠 `page.get_drawings()` 取路径，位图进来第一步就空。

---

## 7. 改动守则

1. **`batch.py:69` 的 `restore_scale = 1.4111` 别动**。它把 PDF 的 1 pt 当 1.4111 mm 写进 DXF（1 pt=0.3528 mm，正好 4 倍），是整套"1:4 口径"的基准；改它等于把所有历史坐标作废。
2. **不要让 `calibrate` 在样本不足时静默回退 1.0**。现状：k 仍会回退 1.0（单测 `test_calibration_failure_falls_back_to_1` 锁着 status=ok），但**不再静默**——`k_why` 写「校准失败」，`清单.md` 表头加「其中 N 件比例未定 ⚠」、k 列加 ⚠、逐件说明写「这件的外形尺寸不可信」。想把状态值也降级得先改那条单测，属产品口径，没定之前别动。
3. 动 `views` 分簇 / `loops` 闭环判据 / `dims` 尺寸读数之前，先跑一次 `python -m unittest discover -s tests -q` 存基线（143 用例，应全绿）。
4. 任何"补不出来的特征"必须写进 `plan` 备注——板类和回转体现在都做到了（腰形槽、倒角、螺纹都会点名）。
5. 镜像/坐标：DXF 是 CAD 的 Y 轴向上，STL 导出后再对 bbox；对不上先查 `views._mirror_*:319/329`。

---

## 8. 可直接粘贴的开场白（给新会话）

```
仓库 D:\写个桂\img2acd-3d，先读根目录 AGENTS.md。docs\archive\ 和 README 是历史/上手材料，别通读。
现状：§5 那三条难图缺陷 2026-12-02 已修，两张夹具 check_hard 全过（零参数也过）。
任务：<要改的东西>。动 §5 相关代码前先看 tests\test_regress_3d.py，那是防退回的钉子。
验收：python -m img3d.cli3d batch "samples\hard" -o "out\hard" --scale 0.25 --no-cache
      python tools\check_hard.py "out\hard"   ← 退出码 0 才算没退回去
      python -m unittest discover -s tests -q  ← 143 个用例必须仍全绿
改后贴出 check_hard 的前后对比。
```

---

_本文件由 2026-12-02 的压力测试产出；同日修完 §5 三条缺陷后按实测重写。测试过程与截图在 `D:\写个桂\难图测试\`。_
