---
name: latex-compile-fixer
description: 诊断并修复 LaTeX 工程的编译失败：自行完成多轮编译（xelatex/pdflatex/lualatex 加 bibtex/biber），从日志中逐条提取错误与警告并定位到文件与行号，自动应用可判定的修复（缺宏包、命令拼错、文本裸下划线、UTF-8 BOM、引用 key 近邻），把改语义的改动列为需人工确认项，最后交付可编译的源码、PDF、复现命令与逐项修复记录。适用于 .tex 编译失败、报错级联、模板迁移后不兼容、引用未解析的场景；不适用于无 TeX 发行版、无法安装依赖或需要改动论文结论的场合。
---

# latex-compile-fixer

把「编译不过」变成「编译通过 + 可复核的修复记录」。

它只做一件事：**读懂日志、定位到行、只修能确定的，其余如实上报**。不做全文改写，不做学术润色，不用缩放或裁切掩盖版面问题。

## 何时使用

触发条件（满足其一即用）：

- `.tex` 工程编译失败，`pdflatex` / `xelatex` 返回非零，或只输出残缺 PDF。
- 报错级联：第一条错误之后还有大量错误，人工逐个追很慢。
- 模板迁移后不兼容：换期刊/会议/学位论文模板后出现成片 `Undefined control sequence` 或 `File '.cls' not found`。
- 编译能过但交付物错：引用全 `??`、参考文献为空、表格溢出裁切。

不适用：

- 机器上没有 TeX 发行版（`pdflatex` 不存在）：本技能会明确失败并给出安装建议，不会用文本推测结果。
- 需要改动论文结论、公式含义或实验数值的"修复"：超出技能边界，只上报。
- 纯写作/翻译/改写任务：用别的技能。

## 调用方式

```bash
python scripts/texfix.py \
  --project /input/project \
  --out /app/output \
  --case-id case-01 \
  --keep-original
```

| 参数 | 必需 | 说明 |
|---|---|---|
| `--project` | 是 | 含 `.tex` 的工程目录；会自动找带 `\documentclass` 的主文件 |
| `--out` | 是 | 输出目录，写 `result.json`、`report.md`、`build.log`、`fixed/`、`paper.pdf` |
| `--case-id` | 否 | 写进结果，与平台案例标识对齐 |
| `--engine` | 否 | 强制 `xelatex` / `pdflatex` / `lualatex`；缺省按源码特征自动判定 |
| `--keep-original` | 否 | 在副本上修，原工程不动（评测与对照场景建议开启） |
| `--max-iterations` | 否 | 诊断-修复-重编的轮数上限，默认 3 |
| `--max-passes` | 否 | 单次构建的编译轮次上限，默认 4 |

依赖：Python 3.10+，TeX 发行版（MiKTeX 或 TeX Live）。**不依赖 `latexmk`**，因此没有 Perl 的环境也能跑。

作为 Agent 使用：先读 `/input/case.json` 与 `task.md` 确认输入工程与输出契约，再调用脚本，最后把 `result.json` 的字段映射进平台的 `result.json`，`case_id` 用平台给的原值。

## 输入

- 一个 LaTeX 工程目录，至少含一个带 `\documentclass` 的 `.tex`。
- 可选：`.bib`、模板 `.cls`/`.sty`、图片、子文件（`\input`/`\include` 自动跟随编译，无需额外声明）。
- 编码：UTF-8（有 BOM 也能处理，会被归一化并记录为一条修复）。

## 输出

一次调用产出：

| 文件 | 内容 |
|---|---|
| `fixed/` | 修改后的工程副本（去掉 BOM、补宏包、修引用后的源码） |
| `paper.pdf` | 编译成功的 PDF（失败时不存在） |
| `build.log` | 最终一轮的完整 LaTeX 日志，作为证据 |
| `result.json` | 结构化结果，字段见下 |
| `report.md` | 人类可读报告：命令、修复清单、残留诊断、待确认项 |

`result.json` 关键字段：

| 字段 | 含义 |
|---|---|
| `case_id` | 传入的案例标识 |
| `status` | `success` / `partial` / `failed` |
| `build.engine` | 实际使用的引擎 |
| `build.commands` | 按顺序执行的命令（含 bibtex/biber 与每一轮编译） |
| `build.passes[]` | 每轮退出码、耗时、是否要求重跑 |
| `build.pdf` / `build.pdf_pages` | 产物路径与页数 |
| `build.converged` | 是否在轮次上限内收敛 |
| `fixes[]` | 逐项修复记录 |
| `remaining_diagnostics[]` | 修完仍存在的错误/警告（不隐藏） |
| `needs_confirmation[]` | 必须人工确认的项 |
| `uncertainty[]` | 方法边界声明 |

`fixes[]` 每条包含：`id`、`category`、`file`、`line`、`cause`、`action`、`before`、`after`、`auto_applied`、`needs_confirmation`、`evidence`。

**证据定位方式**：所有诊断都带 `file:line`（来自 `-file-line-error` 日志，不靠猜），`evidence` 保留触发它的原始日志文本；`before`/`after` 保存改动前后的源码片段，便于逐字复核。

## 修复分级

**自动应用（可判定、不改变语义）**

| 类别 | 动作 |
|---|---|
| `encoding` | 去掉 UTF-8 BOM，保证导言区锚点可匹配 |
| `undefined-command` | 命令在「命令→宏包」映射表内时，在导言区补 `\usepackage{pkg}` |
| `missing-math` | 该行 `$` 数量为偶数且有裸 `_` 时，转义为 `\_` |
| `undefined-citation` | 与 `.bib` 的 key 仅大小写或一位差异、且近邻唯一时，替换为正确 key |

**只上报、必须人工确认（会改变语义或依赖外部资源）**

- 缺宏包 / 缺文档类 / 缺字体：需要装包、装字体或换字体，不在受控范围。
- 宽表溢出：改 `p{}`、`tabularx`、`longtable` 属于版面重排，必须人来决定。
- 花括号不配对、`Runaway argument`、`Emergency stop`：前一条错误会截断日志，需先修再重编。
- 引用 key 无近邻、或存在多个候选：不猜，交人确认。
- 公式、单位、数值相关的报错：一律人工确认。

## 复现命令

脚本把实际执行的命令按序写进 `build.commands`，典型形态：

```
xelatex -interaction=nonstopmode -file-line-error main.tex
bibtex main
xelatex -interaction=nonstopmode -file-line-error main.tex
xelatex -interaction=nonstopmode -file-line-error main.tex
```

biblatex 工程把 `bibtex main` 换成 `biber main`。轮次由日志中的 `Rerun` / `undefined references` / `Label(s) may have changed` 驱动，最多 4 轮；未收敛会在 `build.converged` 标记为 `false`。

## 异常处理

| 情况 | 行为 |
|---|---|
| 缺宏包（`File '.sty' not found`） | 不尝试联网安装；记录缺失文件名并给出 `tlmgr install` / `mpm --install=` 命令，状态转 `partial`/`failed` |
| 缺文档类（`File '.cls' not found`） | 同上，提示把模板类文件放入工程 |
| 缺字体（fontspec） | 记录字体名，建议安装或改用随 TeX 分发的字体；不静默替换字体 |
| 权限不足，无法写工程 | 捕获 `OSError`，写出 `category=permission` 的待确认项，建议加 `--keep-original` 修副本后重跑 |
| 找不到主文件 | 直接返回退出码 3，不产出半截结果 |
| 引擎不存在 | 记录 `127`，报告缺少的可执行文件 |
| 编译超时（默认 300 s/轮） | 记录 `124` 与该轮日志尾部，状态 `failed` |
| 日志被首条错误截断 | 明确写「后续错误未知，先修前一条」，不虚构剩余错误 |

降级原则：**能编译就交付 PDF；不能编译就交付证据**（日志 + 精确到行的待修项），绝不编造"应该能过"的结论。

## 局限

- 只读日志与源码，不理解论文的科学内容，因此无法判断"修完后结论是否还成立"。
- 依赖映射表覆盖的命令；表外命令只给建议，不自动加包（避免加错包引发新错误）。
- 宽表重排、公式结构、模板必填项不做自动修改。
- 多文件工程按主文件递归编译，但不解析 `\includeonly` 的取舍逻辑。
- 不处理 XeLaTeX 字体形状回退（如缺粗体时自动合成），只报告。
- 不保证与作者本地 TeX 版本完全一致；发行版与宏包版本记录在 `build.commands` 与日志中，供对照。

## 自查清单

1. `result.json` 的 `status` 与 `build.exit_code` 是否一致；`success` 必须同时有 PDF。
2. `build.commands` 的轮次是否与日志中的 `Rerun` 提示吻合。
3. 每条 `fixes[]` 是否都有 `file:line` 与 `evidence`。
4. `needs_confirmation[]` 是否覆盖了所有"改语义"的动作。
5. `remaining_diagnostics[]` 是否为空；不为空时是否已在报告中说明影响。
6. 用 `fixed/` 的源码与 `build.commands` 重跑一次，产物是否一致（可重复性）。
