# LaTeX 报错对照表

按 `-file-line-error` 日志的**首个特征串**匹配，顺序即优先级：先命中先分类。`file:line` 来自日志本身，不做猜测。

## 一、错误（会中断或产生错误输出）

| 日志特征 | 分类 | 根因 | 处置 | 自动修复 | 验证方式 |
|---|---|---|---|---|---|
| `Undefined control sequence` + `l.NNN \cmd` | undefined-command | 命令未定义：宏包没加载，或命令拼错 | 命中内置映射表则补 `\usepackage`；未命中只给建议 | 是（仅映射表内的命令） | 重新编译后该行不再出现同名错误 |
| `LaTeX Error: File 'x.sty' not found` | missing-package | 宏包未安装 | TeX Live `tlmgr install x`；MiKTeX `mpm --install=x`；或删掉该依赖 | 否（装包不在受控范围） | `kpsewhich x.sty` 有输出 |
| `File 'x.cls' not found` | missing-class | 模板类文件缺失（期刊/学位论文模板常见） | 找到模板包放入工程或安装对应文档类 | 否 | 重新编译通过 |
| `Package fontspec Error: The font "X" cannot be found` | missing-font | 系统无此字体（xelatex/lualatex 最常见） | 安装字体，或换成随 TeX 分发的字体（如 `Latin Modern Roman`） | 否 | 编译日志无 fontspec 报错 |
| `Missing $ inserted` / `Extra }` | missing-math | 文本模式出现 `_`、`^`、`$` 不配对 | 该行 `$` 数量为偶数且存在裸 `_` 时转义为 `\_`；否则人工确认 | 是（仅偶数 `$` 的单行场景） | 该行不再报错，且 PDF 文本内容未变 |
| `Runaway argument?` | runaway-argument | 花括号不配对，或把 `\par`/空行塞进宏参数 | 定位宏起止，补齐括号或改用环境 | 否 | 报错行不再出现 |
| `Paragraph ended before \x was complete` | runaway-argument | 同上，宏参数跨段落 | 同上 | 否 | 同上 |
| `Emergency stop` | emergency-stop | TeX 已中止，后续错误**不在日志里** | 先修前一条错误再重编，才能看到剩余错误 | 否 | 重新编译后日志继续推进 |
| `Overfull \hbox (Npt too wide) in paragraph at lines a--b` | table-overflow | 内容超出栏宽：宽表、长公式、不可断长串 | 改 `p{}`/`tabularx`/`longtable`，或重写句子；**不要用 `\resizebox` 掩盖** | 否（改版面会动语义） | 该 overfull 警告消失或降到可接受范围 |
| `Package inputenc Error: Unicode character` | encoding | pdfLaTeX 遇到非 ASCII，或文件带了错误编码 | 换 `xelatex` + `ctex`/`xeCJK`，或声明正确编码 | 否 | 中文/符号正常出现在 PDF |
| `TeX capacity exceeded` | capacity | 宏递归或表格过大 | 拆表、降低嵌套、必要时调 `main_memory` | 否 | 编译通过 |
| `Option clash for package x` | package-error | 同一宏包被以不同选项加载两次 | 合并为一次 `\usepackage[..]{x}` | 否 | 无 option clash |
| `! I can't find file 'main.tex'` | file-not-found | 工作目录不对，或主文件名不符 | 在含主文件的目录编译，或修正 `--project` | 否 | 编译启动正常 |

## 二、警告（不中断，但交付物仍然错）

| 日志特征 | 分类 | 根因 | 处置 | 自动修复 | 验证方式 |
|---|---|---|---|---|---|
| `Citation 'k' on page N undefined` | undefined-citation | `.bib` 里没有该 key，或没跑 bibtex/biber | 与 `.bib` 建 key 对比：仅大小写或一位差异时替换为唯一近邻；否则人工确认 | 是（唯一近邻且相似度 ≥0.85） | 重编后 `undefined citations = 0` |
| `Reference 'r' undefined` | undefined-reference | 交叉引用需要多跑一轮 | 增加编译轮次 | 是（驱动自动加轮） | `Rerun` 提示消失 |
| `There were undefined references` | undefined-reference | 同上，聚合提示 | 同上 | 是 | 同上 |
| `Label(s) may have changed` | rerun | 上一轮 `\label` 位置变了 | 再编一轮 | 是 | 提示消失 |
| `Package rerunfilecheck Warning` | rerun | 需要更新 `.out` | 再编一轮 | 是 | 提示消失 |
| `Empty 'thebibliography' environment` | undefined-citation | `.bbl` 为空，通常因为 bib 键全对不上 | 检查 `.bib` 路径与 key | 否 | 参考文献出现在 PDF |
| `Multiple definition of 'x'` | duplicate-label | 同一 label 定义两次 | 改名 | 否 | 警告消失 |

## 三、命令 → 宏包映射（自动补包的依据）

仅收录**一个命令只对应一个宏包**的条目；有歧义的（如 `\multicolumn`）不自动修，避免加错包。

| 命令 | 宏包 |
|---|---|
| `\toprule` `\midrule` `\bottomrule` `\cmidrule` | booktabs |
| `\SI` `\si` `\num` `\qty` `\celsius` `\degree` | siunitx |
| `\textcelsius` `\textdegree` | textcomp |
| `\multirow` | multirow |
| `\includegraphics` `\rotatebox` `\resizebox` | graphicx |
| `\url` `\href` `\hypersetup` | hyperref |
| `\textcolor` `\colorbox` `\definecolor` | xcolor |
| `\mathbb` `\mathfrak` `\varnothing` `\checkmark` | amssymb |
| `\boxed` `\text` `\eqref` `\boldsymbol` | amsmath |
| `\bm` | bm |
| `\captionof` `\captionsetup` | caption |
| `\newcolumntype` | array |
| `\makecell` `\thead` | makecell |
| `\lstinline` `\lstinputlisting` | listings |
| `\citet` `\citep` `\citealt` `\citeauthor` | natbib |

## 四、引擎与轮次判定

| 信号 | 结论 |
|---|---|
| `% !TeX program = xelatex` 等魔法注释 | 用注释指定的引擎 |
| 源码含 `ctex` / `xeCJK` / `fontspec` / `unicode-math` / `polyglossia` | `xelatex` |
| 含 `luacode` / `luatex` | `lualatex` |
| 其余 | `pdflatex` |
| 含 `\addbibresource` | `biber` |
| 含 `\bibliography{...}` 且未指定 `backend=bibtex` | `bibtex` |
| 日志出现 `Rerun` / `undefined references` / `Label(s) may have changed` | 追加一轮 |

轮次上限默认 4 轮，超过即停止并在 `result.json` 的 `build.converged` 标记为 false。

## 五、判读纪律

1. **不猜**：日志里没有的错误不写进报告。
2. **不掩盖**：`\resizebox`、缩小字号、裁切不是修复；宽表要重排版面。
3. **不越权**：改引用 key、改表格结构、改公式属于语义修改，必须列入 `needs_confirmation`。
4. **可复核**：每条修复都要有 `file:line` 与原始日志片段，便于他人对照。
