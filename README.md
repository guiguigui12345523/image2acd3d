# img3d —— 零件图 → AutoCAD 3D 实体（DWG / STL）

从同作者 2D 项目（`img2acd`：图片/PDF → 2D 操作步骤 → DWG）分出来的一条新线：
**目标是把三视图零件图变成真正的 3D 实体**，软件仍是 AutoCAD。

## 现在到什么程度（2026-11-28）

**骨架可跑，两个典型零件已出图**：

| 零件 | 路线 | 结果 |
| --- | --- | --- |
| 输出轴（回转体） | 半剖轮廓 `REVOLVE` 360° | `out/输出轴.dwg` + `out/输出轴.stl`（380 面） |
| 支座（板类） | `BOX` 底板 + 5 次 `SUBTRACT` 打孔 | `out/支座.dwg`（38KB） |

**还没有**：视图识别、PDF 自动接入、VLM 契约、GUI。这些是下一步（见文末 TODO）。

## 快速开始

```bat
:: 环境要求：AutoCAD 2027（accoreconsole）+ Python 3.14
:: PATH 上的 python 是商店占位符，请用完整路径
set PY=C:\Users\Lenovo\AppData\Local\Programs\Python\Python314\python.exe

%PY% demo3d.py                                   :: 跑内置两个零件的全链路（约 10 秒）
%PY% -m img3d.cli3d kb "回转体"                    :: 查 3D 制图知识
%PY% -m img3d.cli3d check out\输出轴.3d.json       :: 校验步骤（引用/顺序/几何）
%PY% -m img3d.cli3d build out\输出轴.3d.json --stl :: 出 DWG + STL
%PY% tools\probe3d.py                            :: 单独验证内核 3D 命令（4 个用例）
```

单元测试（不需要 AutoCAD）：

```bat
%PY% -m unittest discover -s tests
```

## 目录

| 路径 | 说明 |
| --- | --- |
| `img3d/plan3d.py` | **3D 步骤模型**：profile/extrude/revolve/box/cylinder/boolean/move + 校验 |
| `img3d/script.py` | **3D 脚本生成**：步骤 → `.scr`（提示顺序全部经实测） |
| `img3d/execute.py` | 出图通道（core 内核），已加 STL 支持 |
| `img3d/cli3d.py` | 命令行入口 |
| `img3d/pdfcad.py` | CAD 导出 PDF → 精确 2D 几何（3D 的精度来源） |
| `img3d/dxf2dwg.py` | DXF → DWG |
| `img3d/knowledge.py` + `kb/` | 制图规范知识库（01~07 是 2D 规范，08~11 是本项目新加的 3D 专题） |
| `demo3d.py` | 两个零件的可运行样例（也是最小用法示例） |
| `tools/probe3d.py` | 内核 3D 能力探针（改脚本前先跑它） |
| `samples/` | 示例图（含支座/输出轴 PDF 还原出的 PNG） |

> `img3d/` 里的 `plan.py` / `prompt.py` / `gui.py` / `cli.py` / `vlm.py` / `vector.py` 是**从 2D 版整包复制来的遗留**，
> 3D 主线不用它们。下一步要么改造成 3D，要么删掉，别在里面加新逻辑。

## 设计约定（踩过坑才写下来的，改代码前务必看）

1. **每个体要有 id**：`body` 字段，布尔运算靠 `target` / `tool` 引用。
2. **布尔必须紧跟造体**：命令行只能可靠选中"最后创建的对象"，所以 `normalize()` 会丢弃
   "工具体不是刚创建的那个"的布尔步骤，并写进 notes。
3. **命令给完参数就结束，后面不能有空行**：空行 = 重复上一条命令。
   实测踩过：`REVOLVE` 后多一个空行 → 又转一次 → 把 `VPOINT` 吃掉 → 出图失败。
4. **轮廓用完即删**：`DELOBJ=1`，否则 `STLOUT _ALL` 会选到多段线并报错。
5. **REVOLVE 只支持水平轴**（两点 y 相同），轮廓 y 必须 ≥ 0（不能跨轴线）。
6. **产物必须校验**：DWG >1KB；二进制 STL 用 `(大小-84)%50` 反推面数（长方体 12 面=684B）。

## 下一步 TODO（按优先级）

1. **视图识别**：把 PDF 还原出的 DXF 按版面切成 主/俯/左 三块（`pdfcad` 已经能给出各图元的图层与颜色，
   轮廓线图层里按坐标聚类即可；先做规则，别上模型）。
2. **视图 → 体**：
   - 回转体：主视图半剖轮廓 → `revolve`（识别"是否有中心线"可判断回转体）；
   - 板类：俯视图外轮廓 + 孔（圆）→ `extrude` + 逐个 `subtract`。
3. **尺寸校准**：用标题栏/尺寸线反推比例（`pdfcad.measure_dim_lines()` 已有），
   把像素几何换算成真实 mm。
4. **VLM 只做判断**：让本地 Qwen3-VL 回答"这是回转体还是板类、哪块是主视图"，
   **不要**让它输出坐标（2D 版已证明它报坐标不可靠）。
5. **GUI**：把 2D 的 tkinter 界面改成 3D（预览用 `VPOINT` + 截图，或 `VIEWBASE` 出图）。
6. **批量**：一次处理一个目录的零件图，输出 DWG + STL + 一份 Markdown 清单。

## 相关文档

- 交接背景与蒸馏：`交接文档.md`（从 2D 项目带过来，含实测表与五条硬经验）
- 2D 版仓库：https://github.com/guiguigui12345523/img2acd
