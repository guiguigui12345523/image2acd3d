# AGENTS.md — 接手须知（img3d / img2acd-3d）

> 给任何新会话 / 新 agent 的第一份、也是唯一必读的文件。
> 目标：**5 分钟内能改第一行代码**。早期两份长文档已移到 `docs/archive/`，改代码不需要读它们。

`img3d` 把 **CAD 导出的矢量 PDF 零件图** 还原成 **AutoCAD 3D 实体（DWG）+ STL**：
`PDF → DXF（按颜色分图层）→ 三视图识别 → 走 plate / housing / revolve 三条路线之一 → 生成 LISP 脚本 → accoreconsole 执行`。

---

## 0. 现在到什么程度（2026-12-02 实测）

用 `samples/hard/` 里两张故意做难的 1:1 图跑批，**外形 2/2 正确，孔特征 3/16**：

| 件 | 路线 | 外形（STL） | 面数 | 孔 |
|---|---|---|---|---|
| 异形支架 260×160×20 | plate | 260.0×160.0×20.0 ✓ | 500 | 3 通孔（应 8+2 沉孔） |
| 盲板法兰 Φ160×24 | revolve | 24.0×160.0×159.6 ✓ | 312 | 0（应 6×Φ11，且无提示） |

**默认参数下更要命**：自动比例校准读不出数时会静默回退 `k=1.0`，1:1 图直接放大 4 倍，清单状态仍写 `ok`。
完整证据（日志、截图、机制分析）见 `..\难图测试\难图测试报告.html`，本文件只留结论和锚点。

> 干净环境复跑（2026-12-02 12:07，输出在 `out/verify-zero`、`out/verify-locked`）：
> 零参数 6 项不达标、锁比例 4 项不达标，包围盒/面数与上表逐字一致——这张表可复现，不是一次性的。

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
| 视图分簇与角色判定 | `img3d/views.py` — `TOL_RATIO=0.03:35`、`cluster:115`、`class View:191`、`class Sheet:233`、`recognize:354`（自适应 pct 在 `:367`）、`_judge:498`、`_checks:508` |
| 闭合环 / 圆识别 | `img3d/loops.py` — `class Loop:104`（`circularity:135`、`radius:141`）、`outline:312`、`build:531`、`profiles:558` |
| 尺寸读数与比例 | `img3d/dims.py` — `SPREAD_TOL=0.03:35`、`extension_span:113`、`text_blobs:199`、`find_spots:273`、`read_all_text:462`、`depth_specs:507`、`thread_specs:572`、`calibrate:630`（离群剔除 `:685`） |
| 三视图 → 3D 计划 | `img3d/toplan.py` — `half_profile:84`、`keyway_specs:240`、`revolve_plan:284`、`plate_thickness:341`、`plate_plan:385`、`plate_features:493`、`housing_plan:799` |
| 批量与清单 | `img3d/batch.py` — `restore_scale` 默认值 `:69`、`classify:170`、`build_part:312`、`_make_plan:481`、`run_batch:647`、`real_deps:680` |
| CLI | `img3d/cli3d.py` — `_auto_scale:150`、`cmd_batch:407`、`build_parser:442` |

---

## 3. 环境（都已在位，不用装）

```
Python      C:\Users\Lenovo\AppData\Local\Programs\Python\Python314\python.exe   （ezdxf / pymupdf / matplotlib）
AutoCAD     C:\Program Files\Autodesk\AutoCAD 2027\accoreconsole.exe
本地 VLM    llama-server + Qwen3VL-8B-Instruct-Q4_K_M.gguf ，http://127.0.0.1:8123
            （img3d/vlmread.py:26 ensure_server 会复用已跑的实例，别重复拉模型）
```

`python -m img3d.cli doctor` 可自检这三样。

---

## 4. 跑法（复制即用，cwd = 仓库根）

```bat
:: 0) 环境自检：模型 / 推理后端 / AutoCAD 三样
python -m img3d.cli doctor

:: 1) 单张图走完整链（batch 也接单个 PDF；不给 --scale 就是自动校准那条路，也就是会失败的那条）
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
单测：`python -m unittest discover -s tests -q`（**127 个用例，3.4 s，纯几何，不依赖 AutoCAD 和 VLM**；本机没装 pytest，用 unittest 别多装东西）。改 views / loops / toplan 前后各跑一次，数字要一模一样。

---

## 5. 三个已知缺陷（改哪里、怎么验）

### 缺陷 1 · 自动比例校准会静默失败 → 模型放大 4 倍
- 现象：`清单.md` 里 `k=1.00000`，备注一行小字，状态仍 `ok`；STL 包围盒正好是真值的 4 倍。
- 机制：`dims.extension_span:113` 在堆叠标注（共用延长线）时配错间距（260 读成 560）；`dims.Page.crop:421` 用尺寸线断口裁数字，`24` 被切成 `2`（k=0.0208）。两个样本互相离群 → `calibrate:685` 按 `2×SPREAD_TOL` 全剔 → `k=None` → 回退默认值。
- 验证：`python -m img3d.cli3d calibrate "samples\hard\异形支架.pdf" "out\hard\异形支架\异形支架.dxf"`，实跑输出（2026-12-02 12:08）：

```
异形支架  #1 标注 260 ↔ 量得 560.00 → k=0.46429     ← 应量到 1040（k=0.25）
          #2 标注 120 ↔ 量得 160.00 → k=0.75000
          #3~#6 读不出数字：unknown
          · 剔除 2 个离群样本（偏离中位数 >6%）     ← 仅有的 2 个样本被全剔，k=None
盲板法兰  #1 标注 160 ↔ 量得 640.00 → k=0.25000     ← 这条是对的
          #3 标注 2 ↔ 量得 96.00 → k=0.02083        ← 图上写的是 24，"4" 被裁掉
```

- 改的时候注意：① 两个样本时中位数取在两者之间，必然双双超阈值——"剔除离群"在样本数 <3 时必须跳过，否则等于把唯一的信息删光；② `--scale` 显式给值时这条路径不参与，别把显式值也当成"读出来的样本"。

### 缺陷 2 · 离得远的孔被切成独立视图 → 板类漏孔
- 现象：支架 10 个圆只建 3 个通孔；`plan` 备注只有腰形槽那一条。
- 机制：`views.recognize:354` 的分簇容差是图幅对角线的 3%（`TOL_RATIO:35`，本例 ≈21 mm 纸上距离），孔离轮廓远就自成一簇 → `_judge:498` 记成 `other`（conf 0.3）；而 `toplan.plate_features:493` 只读 `role="top"` 的 `ol.holes`。
- 验证：`python -m img3d.cli3d views "out\hard\异形支架\异形支架.dxf" --json "out\views.json"`（看每个 view 的 role 和 holes），或 `--sweep` 试多档阈值看分块是否稳。
- 改的时候注意：分簇策略一动，`_checks:508` 的长对正/高平齐对齐断言会跟着变，必须跑一遍 `python -m unittest discover -s tests -q`。

### 缺陷 3 · 回转体只看主视图 → 左视图的孔静默丢失
- 现象：法兰 6×Φ11 一个没建，`plan` 备注里连"孔没建"都没有。日志还会打一句「只有主视图 + 中心线 → 回转体」，**这句是假象**——见下。
- 机制：`views` 其实认出了主视图和左视图两个（左视图 conf 0.90、512 图元，6 个 Φ11 都在里面）；但 `classify:170` 只判 `sheet.complete`（要三视图齐全），缺俯视图就直接落到 `:191` 的回转体分支，文案却写成"只有主视图"。随后 `revolve` 只用主视图 `half_profile:84` 转一圈（`revolve_plan:284`），左视图压根没进建模。同一函数 `:318-325` 还会在"没找到键槽/倒角"时无条件追加一句「键槽、倒角未建」——对一张没有键槽的盲板，这句是纯噪声，偏偏把"孔没建"这个真问题盖住了。
- 验证：`python -m img3d.cli3d views "out\hard\盲板法兰\盲板法兰.dxf"`，能看到「左视图 640×640 512 图元 conf 0.90」——即左视图在，只是没被用。
- 验证：`check_hard.py` 会专门把"缺孔且备注不提"标成静默降级。
- 改的时候注意：这是**最容易修但要小心**的一处——补孔前先确认轴线（`toplan.axis_of:39`），分布圆直径要从左视图的绿色中心线圆取，不要从主视图猜。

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
2. **不要让 `calibrate` 在样本不足时静默回退 1.0**。要么标"比例未定"并把清单状态降级，要么保留候选区间；现在这个兜底是最危险的静默错误。
3. 动 `views` 分簇 / `loops` 闭环判据之前，先跑一次 `python -m unittest discover -s tests -q` 存基线（127 用例，应全绿）。
4. 任何"补不出来的特征"必须写进 `plan` 备注——板类做到了（"非圆孔环没处理"），回转体没做到，这是两种产品体验。
5. 镜像/坐标：DXF 是 CAD 的 Y 轴向上，STL 导出后再对 bbox；对不上先查 `views._mirror_*:319/329`。

---

## 8. 可直接粘贴的开场白（给新会话）

```
仓库 D:\写个桂\img2acd-3d，先读根目录 AGENTS.md。docs\archive\ 和 README 是历史/上手材料，别通读。
任务：修 AGENTS.md 第 5 节的缺陷 <1|2|3>。
验收：python -m img3d.cli3d batch "samples\hard" -o "out\hard" --scale 0.25 --no-cache
      python tools\check_hard.py "out\hard"   ← 退出码 0 才算修好
      python -m unittest discover -s tests -q  ← 127 个用例必须仍全绿
改前先只读相关函数，改后贴出 check_hard 的前后对比。
```

---

_本文件由 2026-12-02 的一次压力测试产出；测试过程、证据与截图在 `D:\写个桂\难图测试\`。_
