# OCR 与 PDF 转换质量

本页说明如何判断转换质量、各引擎能做与不能做的事、代码支持的平台，以及本仓库如何测量质量。
对应的 README 为 [English](../README.md)、[繁體中文](../README.zh-TW.md) 与 [简体中文](../README.zh-CN.md)。

写出文件，并不表示内容一定正确。使用前请把输出和原始文档核对一遍。

## 如何判断转换质量

1. 运行 `document-converter list-engines`。结果会列出这个安装实际拥有的引擎。
2. 若是 PDF，运行 `document-converter inspect paper.pdf`。表格会列出页数、抽样字符数、是否找到文字层、整份文档的分类（`text_based`、`scanned`、`hybrid` 或 `unknown`），以及实际使用的分析器。`inspect_pdf()` 会分析每一页，因此混合文档后段的扫描页也会改变分类。
3. 转换后阅读 CLI 打印的每一条警告。网页与 macOS 应用也会附上 `model-free`、`ocr` 这类说明。
4. 若完全提取不到文字，转换器会拒绝写出空文件，并说明原因。常见情况是扫描件没有可用的 OCR 引擎。
5. 把输出和原文核对。确认标题、表格行、栏顺序、繁体或简体字形，以及页面是否齐全。即使转换成功，OCR 文字仍可能识别错误。
6. 若需要规则式质量报告，请调用下方 Python API。CLI 与浏览器工作台不会打印这份报告。

```python
from pathlib import Path

from document_converter.pdf import evaluate_quality, merge_page_results, route_pdf_pages

path = Path("paper.pdf")
merged = merge_page_results(route_pdf_pages(path))
report = evaluate_quality(merged)
print(report.status)
print(report.failed_pages)
print(report.warnings)
print(report.metrics)
```

`route_pdf_pages()` 是库路径。默认的 `convert_one()` 在整份文档转换成功时，仍走整份转换。转换路径上的逐页恢复，只在所选引擎全部失败之后才执行。见[默认转换与逐页恢复](#默认转换与逐页恢复)。

## 质量报告状态

`evaluate_quality()` 检查已经合并的逐页结果。它只用本地规则，不调用 AI 模型，也不计算 CER、WER 或准确率百分比。状态为 `good`，表示这些诊断规则没有发现它们能检测到的问题。它不是 OCR 准确率分数。

| 状态 | 何时返回 |
|---|---|
| `unknown` | 合并后的文档没有任何页面。 |
| `poor` | 有页面失败、页面覆盖率低于 1.0、页码无效、非空白页的空输出比例至少 25%，或合并文字中 Unicode 替换字符（`U+FFFD`）至少占 5%。 |
| `warning` | 尚未达到 `poor`，但有重复页码、被跳过的 `unknown` 页、非空白页输出为空、替换字符比例至少 0.5%、重复行比例至少 30%，或调用时提供了 layout blocks / tables 且版面检查发出警告。 |
| `good` | 上述 `poor` 与 `warning` 条件都没有触发。 |

阅读顺序、标题层级、表格结构与页面块对应，只有在调用时传入 `layout_blocks` 或 `tables` 才会检查。省略这些参数时，评估器不会自行猜测版面，也不会因此改状态。

阈值定义在 `document_converter/pdf/quality.py`：

- 替换字符警告：`0.005`
- 替换字符 poor：`0.05`
- 空输出 poor：`0.25`
- 重复行警告：`0.30`
- 去掉前后空白后至少 8 个字符的行，才算非琐碎行

空白页可以没有输出，不会被当成空输出风险。`unknown` 页会被跳过、不做 OCR，并发出警告。

## CER、WER 以及它们测量的是什么

本地基准测试把转换文字和合成标准答案相比。

- **CER**（字符错误率）是 Unicode 字符上的 Levenshtein 编辑距离，再除以标准答案长度。标准答案为空时，假设文字也为空则为 `0.0`，否则为 `1.0`。
- **WER**（词错误率）在以 Unicode 空白做 `str.split()` 之后，套用同一公式。没有中文分词器。

中文、日文、韩文通常没有空白词界，因此 WER 不适合作为 CJK 的词级指标。CJK 请用 CER。

即使每个来源字符都在，格式差异仍可能抬高两个指标。Docling 的 Markdown 表格会插入 `|` 边线。把标准答案的两行用空白接起来、而不是换行，也会增加编辑次数。表格 CER 偏高，本身不能证明 OCR 漏了单元格文字。

基准测试的内存是 `tracemalloc.get_traced_memory()` 记录的 Python 跟踪峰值。跟踪器以外的原生分配不会算进去。运行时间来自 `time.perf_counter()` 的墙钟时间。每个引擎的第一个案例含模型或库启动，之后的案例更能看出单文件时间。

## 引擎与限制

`auto` 按固定顺序尝试引擎。扫描 PDF 会依次试 `docling`、`mineru`、`marker`、`apple-vision`，最后才是 `docling-native`。有文字层的 PDF 会依次试 `docling`、`marker`、`mineru`，最后才是 `docling-native`。指定 `--engine` 时只使用该引擎。

| 引擎 | 读取范围 | 重建的结构 | 主要限制 |
|---|---|---|---|
| `text_direct` | UTF-8 的 `.md`、`.markdown`、`.txt` | Markdown 会转成 HTML 与纯文本 | 拒绝非 UTF-8 文本。不读 PDF 或 Office。 |
| `docling` | PDF、Office、HTML、EPUB、图片，以及其他 Docling 格式 | 版面与表格模型能加载时，可重建标题、表格与阅读顺序 | 需要 PyTorch。首次使用时会下载版面与 OCR 模型，除非缓存里已经有。缓存缺失且无法联网时，转换可能失败。 |
| `docling-native` | 仅 PDF | 引擎警告写明：它不靠模型重建标题层级、Markdown 表格或阅读顺序 | 不做 OCR。扫描件在这个引擎上提取不到文字。若数字 PDF 仍有文字层，适配器仍会套用本项目的版面修正。在 Windows 上不把页面渲染成图片，因此 Docling JSON 没有页面缩略图。 |
| `docling-office` | `.docx`、`.pptx`、`.xlsx` | 文件里声明的标题、列表与表格 | 不读文档里图片中的文字。不转换旧版 `.doc`、`.ppt`、`.xls`。 |
| `apple-vision` | macOS 上的 PDF 与 `.png`、`.jpg`、`.jpeg`、`.webp` | 按 OCR 框线以启发式规则还原阅读顺序、保守标题与对齐的 Markdown 表格 | 并非深度学习版面模型。几何不清楚时表格会退回段落。识别可能出错。需要 macOS Vision 与 PyObjC。 |
| `marker` | PDF | Marker 返回的 Markdown | 可选。适配器不合成 HTML 或 JSON。许可条款另计。 |
| `mineru` | PDF，以及适配器接受的图片扩展名 | `mineru-kit parse` 产出的 Markdown | 可选 MinerU 4.x。本项目从不传入 MinerU 的远程服务选项。模型下载与遥测属于 MinerU 自己的命令。 |

`docling` 与 `docling-native` 都使用 Docling 的 PDF 读取器，之后才分开。`docling` 会跑版面、表格与 OCR 模型。`docling-native` 使用 Docling 无需模型的 `NativePdfPipeline`。任一适配器把 PDF 序列化之后，`refine_pdf_markdown()` 与 `refine_pdf_html()` 可能按栏从左到右重排阅读顺序、把检测到的无框线表格留在行顺序，或按字号块还原 ATX 标题。若数字文字层盖不住转换后的文字（扫描件就是这种情况），这项修正会原样保留输出。

`docling` 也会在 OCR 前，把 180 度上下颠倒的扫描 PDF 页与照片转正，使用 RapidOCR 的检测器与方向分类器。数字页、正向扫描页，以及 90 或 270 度的页面保持原样。转正需要 Docling 已经使用的 RapidOCR 权重。这是 Docling 路径的行为。`apple-vision` 会按 EXIF 方向标签把照片转正，并以 300 dpi 渲染每一页 PDF。

## 支持的平台

以下内容依据代码、`pyproject.toml`、既有 README 的打包说明，以及这台 Mac 上实际跑过的命令。这不是“GitHub 每个 job 都通过”的声明。

- **Python。** `requires-python` 为 `>=3.11,<3.15`。GitHub 测试流程仍调度 Python 3.11 和 3.12。
- **macOS 应用。** 打包后的应用只给 Apple Silicon。配置为 `text`、`pdf` 与 `office-ocr`。已构建与尚未验证的项目见 README 状态表。
- **从源代码转换。** 引擎适配器存在于 macOS、Linux 与 Windows。`apple-vision` 只在 macOS 运行，而且必须能导入 `Vision` 与 `objc`。这台 Mac 上，`.venv/bin/document-converter list-engines` 报告 `apple-vision` 为 `not detected`，因为这两个模块不存在。
- **Windows 页面图片。** `docling-native` 在 `win32` 上关闭页面渲染，原因是 [docling-parse #357](https://github.com/docling-project/docling-parse/issues/357)。Docling 的模型流程仍需要页面图片，在 Windows 上仍有这一风险。
- **可选引擎。** Marker 与 MinerU 只在对应命令位于 `PATH` 时运行。本文档不新增它们的平台结果。

## 逐页 PDF 分析

`analyze_pdf_pages()` 把每一页分成 `text_based`、`scanned`、`hybrid`、`blank` 或 `unknown`。分类使用有效字符数（CJK 字符权重 2.5）以及是否有图片。使用 pypdf 时，图片覆盖率会留空。若 pypdf 与 PyMuPDF 都没安装，后备分析器会把每一页标成 `unknown`。

接着 `plan_page_route()` 对应为：

- `text_based`：原生文字提取
- `scanned` 与 `hybrid`：整页 OCR
- `blank` 与 `unknown`：跳过；`unknown` 会附警告

一页失败不会中止后续页面。OCR 重试与引擎回退有上限：默认额外重试 2 次，默认回退尝试 8 次。`merge_page_results()` 按从 1 起算的页码排序，并保留空白、跳过与失败页，不会为它们编造文字。

## 默认转换与逐页恢复

整份文档转换成功时，仍返回第一个成功引擎的结果。这条路径不会拆页。成功转换也不使用 `route_pdf_pages()` 的原生提取，因为 pypdf 的逐页文字会失去 Docling 的栏顺序、标题标记与 Markdown 表格。

`convert_one()` 的逐页恢复，只在输入是 PDF、而且整份转换抛出 `All engines failed` 时执行。之后每个独立页面仍使用同一套引擎选择。重试有上限。若至少一页恢复出文字，会返回拼接后的 Markdown 与纯文本。部分恢复不输出 Docling JSON，因为逐页 JSON 无法组成忠实的整份导出。只有每个恢复成功的页面都提供 HTML 时，才保留 HTML。

整份转换若成功但没有恢复出文字，结果原样返回，不会再逐页重试。非 PDF 输入维持原先路径。

## 基准测试方法

所有基准输入都是运行时由 `tests/pdf_samples.py` 与 `tests/ocr_samples.py` 产生的合成 PDF。报告写在 `outputs/`，该目录已被 gitignore。`*.pdf` 同样被 gitignore。

```bash
.venv/bin/python -m benchmarks.run_benchmark --output-dir outputs/benchmarks
```

可选参数见 [`benchmarks/README.md`](../benchmarks/README.md)。不可用的引擎会记成 `skipped`，不会让这次运行失败。

扫描样本需要 `tests/ocr_samples.py` 列表中的本地 CJK 字体。若这些字体都没安装，样本生成会失败。

### 这台 Mac 上测到的结果

命令：

```bash
.venv/bin/python -m benchmarks.run_benchmark --output-dir outputs/benchmarks-issue10
```

该命令在本地 `outputs/` 下写出 `outputs/benchmarks-issue10/benchmark_report.json` 与 `outputs/benchmarks-issue10/benchmark_report.md`。`outputs/` 已被 gitignore 且未提交，因此这些报告文件不在仓库里。本文档引用的数字就是记录。生成时间 `2026-12-14T09:31:14.566176+00:00`，平台 `macOS-27.2.1-arm64-arm-64bit`，Python 3.12.13。`docling` 与 `docling-native` 报告的 Docling 版本是 2.140.0。`apple-vision` 在每一个案例都被跳过，因为缺少 `Vision` 与 `objc`。这里不宣称任何 Apple Vision 准确率。

这些数字只测量相对本仓库合成标准答案的符合程度，不是真实文档的公开准确率分数。

数字文字案例（`digital_en`、`digital_en_ascii85`、`digital_zh_hant`、`digital_zh_hans`、`digital_ja`、`digital_ko`、`digital_mixed_zh_en`）在 `docling` 与 `docling-native` 上的 CER 与 WER 都是 `0.0000`。

| 案例 | `docling-native` CER | `docling` CER | 说明 |
|---|---:|---:|---|
| `digital_zh_table` | 0.4516 | 2.3226 | 标准答案是纯单元格文字。native 输出是摊平的行。Docling 会输出 Markdown 表格语法。 |
| `scanned_bilingual_ocr` | 0.9091 | 0.0000 | native 不做 OCR。 |
| `scanned_zh_hant_ocr` | 1.0000 | 0.0435 | 这里的 Docling CER 来自把两行用空白接起来，而不是换行。WER 为 `0.0000`。 |
| `scanned_zh_hans_ocr` | 1.0000 | 0.0435 | 与繁体案例相同的接行效果。WER 为 `0.0000`。 |
| `scanned_mixed_zh_en_ocr` | 0.9167 | 0.0208 | 同样的接行效果。WER 为 `0.0000`。 |
| `scanned_zh_table_ocr` | 0.9355 | 2.8387 | native 没有 OCR。Docling 的 CER 含 Markdown 表格语法，对照的是纯单元格文字。 |
| `scanned_zh_rotated_90_ocr` | 1.0769 | 0.0000 | native 不做 OCR。 |
| `scanned_zh_lowres_72dpi_ocr` | 1.0769 | 0.0000 | native 不做 OCR。 |

每个案例的跟踪内存峰值与运行时间，写在本地 `outputs/` 下的那份 Markdown 报告里；该目录已被 gitignore 且未提交。运行时间与内存会随机器改变。要取得另一台计算机的数字，请重新运行该命令。

### 基准测试限制

- 输入是合成文件，每案一页，由本项目绘制或编码。
- 不含扫描噪声、倾斜、手写，以及真实相机照片。
- `docling-native` 不能 OCR，因此扫描案 CER 接近 1.0 是预期结果。
- 表格 CER 会被 Markdown 语法抬高。
- 每个案例都会记录 WER。语言是 CJK 时请用 CER。
- 这个环境没有测到 `apple-vision` 结果。
- `tracemalloc` 不会报告进程的全部内存。

## 测试、回归钉选与数据许可

测试与基准测试使用本仓库产生的合成文件。真实客户文档、第三方论文与用户 PDF 不在套件内。`.gitignore` 排除 `*.pdf`、`*.docx` 及其他 Office 扩展名，也排除 `outputs/`。回归用的 PDF 在检查当时重新生成。

钉选的 PDF 回归检查在 `scripts/check_pdf_regression.py`。`tests/fixtures/regression/lock.json` 记录生成 PDF 的 SHA-256，以及 `docling` 与 `docling-native` 预期 Markdown 的哈希。`lock.sha256` 钉住这份 lock。一般运行不会改写这些钉选。`--update` 必须明确指定，而且生成的 PDF 哈希若漂移就会拒绝继续。目前钉选七个合成案例：英文文字、繁体中文、中英混合、CJK 格线表、双栏版面、标题层级，以及两页版面。这台 Mac 上，每个案例的 `auto` 都使用了 `docling`。

这些合成数据由本项目产生，内容不含第三方论文、政府文件、商业文档或用户文档。本项目自有的代码与文档采用 MIT 许可证（Copyright (c) 2026 Jake Chiu），见 [LICENSE](../LICENSE)。本页把测试方法与数据来源写进这个仓库，没有把数据集发布到别处。

CJK OCR 覆盖包括 `tests/test_cjk_ocr_quality.py`（离线合成检查）与 `tests/test_docling_ocr_models.py`（Docling 模型 OCR）。模型模块也断言：180 度扫描中文页在转正步骤之后能被读回。

## 本地验证与 GitHub CI

这个仓库在所有者的 Mac 上能跑的验证路径是：

```bash
bash scripts/local-ci.sh --fast
```

只要有任何测试被列成 `SKIPPED`，这个脚本就会失败。2026-12-14，在工作树仍只有文档变更时，结果如下：

- Stage 1：424 passed、15 deselected、0 skipped，覆盖率 88.87%
- Stage 1b：`tests/test_docling_ocr_models.py` 8 passed、0 skipped
- Stage 1c：`PASS 7 cases`

`.github/workflows/test.yml` 会忽略 `docs/**` 与 `README*.md`，所以只改文档不会启动该流程。

当时在 `main` 的 `24ae0eb`（合并 pull request #45）上，Test & Coverage 流程 [49248573504](https://github.com/Jake627520/document_converter/actions/runs/49248573504) 失败。Security & License Audit 那次运行成功。该次 Test 的 job 结果：

| Job | 结果 | 失败记录显示的原因 |
|---|---|---|
| Test on Python 3.11 与 3.12 | 失败 | 14 项失败。只安装 `.[dev,web]` 的 Linux job 没有 Docling，runner 也没有 `tests/ocr_samples.py` 列出的 CJK 字体。 |
| Tests on Windows（无 Docling） | 失败 | 同样是缺字体。另有若干 PDF 测试因没有 Docling 而 skip。README 说这套测试通过的句子已经过时。 |
| Tests with Docling on Ubuntu 与 Windows | 失败 | 两个 job 都是 16 项失败、413 项通过。这 16 项里，10 项是缺少 CJK 字体（`none of these fonts is installed`），6 项是 Docling 版面模型快照不在缓存里，且对外流量被关闭（`HF_HUB_OFFLINE=1`）。README 说 Docling Windows job 全部通过、没有 skip 的句子已经过时。 |
| Docling OCR with downloaded models (Linux) | 通过 | 这个 job 会安装 `fonts-wqy-zenhei`，并允许下载模型。 |
| Tests on macOS with Apple Vision OCR | 失败 | Vision 读回步骤成功。之后的整套测试在 PDF 转换失败，因为缺少 `docling-parse`。该 job 安装的是 `apple-vision` 与 `office`，没有装 `docling` extra。 |
| Release runtime tests | 通过 | 使用流程所描述的钉选 Linux wheel。 |

pull request #47 合并后（`a964672`，2026-12-15），Test & Coverage 流程 [49443654429](https://github.com/Jake627520/document_converter/actions/runs/49443654429) 第 2 次尝试，以及 Security & License Audit [49443654407](https://github.com/Jake627520/document_converter/actions/runs/49443654407)，都通过。8 个 Test job 全部通过。Tests on macOS with Apple Vision OCR 在重跑后通过。Security & License Audit 安装 `.[dev]`（pillow 13.0.0），并报告没有已知漏洞。

| Job | 结果 |
|---|---|
| Tests on macOS with Apple Vision OCR | 重跑后通过 |
| Release runtime tests | 通过 |
| Tests on Windows (no Docling) | 通过 |
| Docling OCR with downloaded models (Linux) | 通过 |
| Test on Python 3.11 | 通过 |
| Test on Python 3.12 | 通过 |
| Tests with Docling installed on ubuntu-latest | 通过 |
| Tests with Docling installed on windows-latest | 通过 |

`24ae0eb` 的失败已由 pull request #47 修好。在 `main` 的 `a964672`，所有 Test & Coverage job 与 Security & License Audit 都通过。本项目的本地验证路径是 `scripts/local-ci.sh --fast`。若某个托管 job 很重要，请直接读 GitHub 记录。

## 已知限制

- 右栏在 `x=200` 的紧凑双栏词表已修好，现在按词表的栏顺序读取（左栏从上到下，再读右栏）。代价是位置相近的紧凑无框线双栏表也会按栏读取，而不是行顺序。栏间距大于字高的 12 倍（12 pt 时即大于 144 pt）的宽距无框线双栏表仍是限制，仍按栏从左到右读取。它的几何（左栏约 `x=80-104`，右栏约 `x=330-342`）和已经正确的宽距双栏词表（左栏约 `x=72-114`，右栏约 `x=330-366`）几乎相同，所以只靠栏间距的规则无法让宽距表格维持行顺序，却不把宽距词表也改成行顺序。
- `docling-native` 不做 OCR；引擎警告也写明它不靠模型重建结构。
- 当数字文字层盖不住转换后的文字时，版面修正不会改写扫描 OCR 输出。
- 默认转换会附上页面覆盖摘要。完整 `QualityReport` 只在逐页合并时附上；否则请调用 `evaluate_quality()`。
- 整份转换失败后的逐页恢复不输出 JSON。
- 整份转换成功但没有恢复出文字时，不会再逐页重试。
- `apple-vision` 只在 macOS 可用，这台 Mac 没有测到它的结果。
- `24ae0eb` 的 Test & Coverage 环境失败已由 pull request #47 修好。在 `main` 的 `a964672`，所有 Test & Coverage job 与 Security & License Audit 都通过。
- 基准测试数字只适用于这组合成案例，以及产生它们的那台机器。
