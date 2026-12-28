# Document Converter 文档转换工具

[English](README.md) | [繁體中文](README.zh-TW.md) | **简体中文**

本地优先的文档转换工具：包括命令行工具、在你自己电脑上运行的浏览器工作台、
打包好的 macOS 应用，以及供 Codex 与 Claude 使用的 agent 技能（[`SKILL.md`](SKILL.md)）。
文档全部在你的电脑上转换，不会上传到任何远程服务。

这个项目是怎么做出来的，以及十个“看起来没问题、查了才知道有问题”的缺陷：
见[案例研究](docs/case-study/README.zh-CN.md)。

如何判断转换质量、各引擎限制、支持平台，以及合成基准测试：见
[OCR 与 PDF 转换质量](docs/ocr-quality.zh-CN.md)。英文版与繁體中文版分别在
[docs/ocr-quality.md](docs/ocr-quality.md) 与
[docs/ocr-quality.zh-TW.md](docs/ocr-quality.zh-TW.md)。

---

## 1. 能转换什么

**输入格式。** 一个安装能接受什么，取决于它装了哪些引擎。

| 输入 | 从源代码运行（已装 Docling） | macOS 应用 `text` 版 | macOS 应用 `pdf` 版 | macOS 应用 `office-ocr` 版 |
|---|---|---|---|---|
| Markdown `.md` `.markdown` | ✅ | ✅ | ✅ | ✅ |
| UTF-8 文本 `.txt` | ✅ | ✅ | ✅ | ✅ |
| **有文字层的** PDF | ✅ | ❌ | ✅ | ✅ |
| **扫描或拍照的** PDF | ✅ 需 OCR：Docling 的模型（首次使用时下载），或在 Mac 上装 `apple-vision` extra | ❌ | ❌ | ✅ macOS 自带 OCR |
| Office `.docx` `.pptx` `.xlsx` 及旧格式 | ✅（`.docx` `.pptx` `.xlsx` 只装 `office` extra 也可以，不需 PyTorch） | ❌ | ❌ | ✅ 仅 `.docx` `.pptx` `.xlsx` |
| `.html` `.htm` `.epub` `.csv` `.rtf` OpenDocument | ✅ | ❌ | ❌ | ❌ |
| 图片 `.png` `.jpg` `.jpeg` `.webp` | ✅ 需 OCR，与扫描件相同 | ❌ | ❌ | ✅ macOS 自带 OCR |

不支持的文件会在转换开始前就被拒绝，而且提示会告诉你**哪些格式可以**。
例如在 `pdf` 版应用上传 Word 文件，你会看到：

> 這個版本不支援「.docx」檔案。可以轉換的格式：.markdown、.md、.pdf、.txt。

**文本文件必须是 UTF-8 编码。** Big5、GBK 或 UTF-16 的文件会被明确拒绝，
并提示你先另存为 UTF-8 —— 它不会把文件转成乱码：

> 「規格.txt」不是 UTF-8 編碼的文字檔（常見的是 Big5、GBK 或 UTF-16）。請先用文字編輯器另存為 UTF-8 再轉換。

**数量与大小限制。** 网页与 macOS app 一次最多 5 个文件，单个文件和全部合计各不超过 24 MiB（约 25 MB），
整个请求上限 25 MiB（约 26 MB）。1 MiB 是 1,048,576 字节，而 Finder 显示的 1 MB 是
1,000,000 字节，所以 Finder 显示 25.1 MB 的文件仍可上传。CLI 没有大小或文件数量限制。

**绝不会给你空文件。** 如果转换提取不到任何文字 —— 没有文字层的扫描件、
整页都是图片、或文件本身是空的 —— 系统会明确说明原因，
而不是让你下载一个 0 字节的文件。

> 界面文字目前为繁体中文，上面引用的提示即为实际显示内容。

**输出格式。**

| 输出 | 从源代码运行（CLI 与浏览器） | macOS 应用 `text` 版 | macOS 应用 `pdf` 版 | macOS 应用 `office-ocr` 版 |
|---|---|---|---|---|
| Markdown（`.md`） | ✅ | ✅ | ✅ | ✅ |
| HTML（`.html`） | ✅ | ✅ | ✅ | ✅ |
| 纯文本（`.txt`） | ✅ | ✅ | ✅ | ✅ |
| Docling JSON（`.json`） | ✅ 文件经 Docling 引擎解析时 | — | ✅ 仅限 PDF 输入 | ✅ Office 文件与有文字层的 PDF |

Docling JSON 是引擎对文档结构的解析结果，因此只有经过引擎读取的文件才有。
Markdown 和文本文件是直接读取的，而 `text` 版应用完全不包含引擎。

## 2. macOS 应用

仅支持 Apple Silicon（M 系列芯片）的 Mac。共有三个经过审查的配置：

| 配置 | 接受的文件 | 包含内容 |
|---|---|---|
| `text` | UTF-8 编码的 `.md`、`.markdown`、`.txt` | 不包含任何文档引擎和模型 |
| `pdf` | 以上格式，外加**已有文字层的 PDF** | Docling 无需模型的 PDF 读取器 —— 没有 OCR、没有 AI 模型、没有 PyTorch，也不会下载任何内容 |
| `office-ocr` | 以上格式，外加 Word、PowerPoint、Excel（`.docx`、`.pptx`、`.xlsx`）、**扫描的 PDF** 和图片（`.png`、`.jpg`、`.jpeg`、`.webp`） | `pdf` 版的内容，加上 Docling 的 Office 读取器和 PyObjC（用于调用 macOS 自带的文字识别）—— 没有 OCR 引擎、没有 AI 模型、没有 PyTorch，也不会下载任何内容 |

`pdf` 版只提取 PDF 中原本就有的文字，不会重建标题层级或表格。扫描的 PDF 没有文字层，
应用会明确告诉你，而不是返回一个空文件。`text` 和 `pdf` 版都不接受 Office 文档和图片。

`office-ocr` 版会先读取 PDF 的文字层；只有图片的 PDF 和图片文件，交给 macOS 自带的文字识别
（Apple 的 Vision 框架，也就是「照片」App 能选取图中文字的那套识别器）。识别结果会以启发式规则还原阅读顺序、保守标题与对齐表格；这不是深度学习版面模型，网页也会提醒你核对。同一份 PDF 若既有文字页又有扫描页，只会读取文字层，扫描页不会被识别。Word、PowerPoint、Excel 会保留标题、列表与表格。
不接受旧版 `.doc`、`.ppt`、`.xls`。

### 打开应用

- **你自己构建的应用**：直接双击即可打开。macOS 只会拦截来自互联网的文件。
- **别人发给你的应用**（下载、隔空投送或通过聊天软件发送）：首次打开会被拦截，
  因为候选包只有 ad-hoc 签名，没有 Developer ID 签名，也没有经过 Apple 公证。
  从 macOS 15 开始，「按住 Control 点按 › 打开」已无法绕过这一拦截。请先尝试打开应用一次，
  再前往**系统设置 › 隐私与安全性**，在「安全性」部分找到该应用，
  点击**仍要打开**并输入管理员密码。

请不要为了绕过这一步而关闭 Gatekeeper。

### 使用方法

1. 双击 `Document Converter.app`。它会启动本地服务，并用默认浏览器打开
   `http://127.0.0.1:<port>`。
2. 拖入或选择最多 **5 个**文件。单个文件和所选文件的合计大小各不得超过 **24 MiB（约 25 MB）**。
3. 选择输出格式，点击**开始转换**。一份文档会下载为单个文件，多份文档会下载为 ZIP。
   下载的文件以原始文档的名称命名，中文文件名同样适用。
4. 上传的文件以系统生成的名称暂存在系统临时文件夹中，每次转换完成后即被删除。
5. 关闭浏览器不会停止应用。请使用页面上的**结束本地服务**，或在终端按 Ctrl-C。如果页面打不开，仍可用**活动监视器**退出 `Document Converter`。

运行应用无需安装 Python、Node.js、Docker 或 VS Code。

### 验证状态

| | |
|---|---|
| ✅ 已在 Apple Silicon Mac 上验证（2026-10-12／13） | `pdf` 候选包已完成构建、ad-hoc 签名和压缩；能像普通应用一样打开并转换真实文档；冻结后的运行环境报告未加载任何禁止的模块；包含 124 个第三方许可声明文件 |
| ✅ 已重新构建并检查（2026-11-08，macOS 27.2） | `pdf` 候选包由 `ccd843d` 构建，内含 Pillow 13.0.0，具备纯文本、Docling JSON 输出和下载文件名功能；9 项 release 测试通过；`--diagnostics` 显示 `pdf-text`、没有加载禁用模块；`pip-audit` 在固定版本中未发现已知漏洞；冻结后的应用在不打开浏览器的模式下，把中文文件名的文字层 PDF 转成纯文本和 JSON 并沿用原文件名、两个文件以 ZIP 返回、拒绝 `.docx`、对扫描件说明原因。尚未经 Finder 打开 |
| ✅ 已在所有者的 Mac 上构建并检查（2026-12-17，macOS 27.2.1） | `office-ocr` 候选包由 `4fa8881`（PR #50 的合并）构建，位于 `build/private-release/candidate-office-ocr-4fa8881/`。ZIP `Document-Converter-macos-arm64-office-ocr-local-candidate.zip` 为 81,906,366 字节（约 78 MiB），SHA-256 `4e78eb4c6fe939e7aec49f8d8fd42fb67d1f4ffa6cfd7227aaef3557fc1ba5ef`。`Document Converter.app` 约 182 MiB。`codesign --verify --deep --strict` 通过。签名为 ad-hoc，没有 Developer ID，也没有公证。`--diagnostics` 显示 `"profile": "office-ocr"`、`"frozen": true` 和 `"forbidden_loaded": []`。`audit_notices.py --profile office-ocr` 通过：全部 71 个固定的发行版都有许可声明，且 `pyobjc-core`、`pyobjc-framework-CoreML` 和 `pyobjc-framework-Vision` 13.0 使用各自源代码发行版中已审查的 `License.txt`。`legal/LICENSE` 和应用内的 MIT `LICENSE`，都与根目录 `LICENSE` 字节相同（SHA-256 前缀 `78ee9b0d`）。冻结后的首次请求测试：4 项通过（diagnostics、图片 OCR、扫描 PDF OCR、文字层 PDF）。6 项 `OfficeOcr` release 测试通过。这 6 项运行的是源代码里未冻结的 release，并没有运行已构建的 `.app`。构建报告 `distribution_ready: false`。干净的目标 Mac 和干净的 macOS 虚拟机仍未验证，应用也尚未在干净的机器上经 Finder 打开。干净机器验证和其余 CHG-006 关卡仍未完成：fresh-context acceptance review、权利人确认、安装包内容与 native inventory 确认、独立验收 |
| ⏳ 尚未验证 | 在第二台 Mac 上安装 —— [`docs-release/macos-vm-verification.md`](docs-release/macos-vm-verification.md) 介绍了如何用免费的 macOS 虚拟机进行验证 |
| ➖ 不打算做 | Developer ID 签名和 Apple 公证 —— 所有者于 2026-10-29 决定维持 ad-hoc 签名，因为 App 不上架 App Store，接收者也很少（[ROADMAP](docs/ROADMAP.md)）；接收者按上方步骤打开一次即可，每个候选包仍标记为 `distribution_ready: false` |
| ❌ 不提供 | Windows App —— 没有安装包；在 Windows 上从源代码运行，见下方说明 |

### 自行构建

```sh
RELEASE_PROFILE=pdf BUILD_PYTHON="$HOME/.local/bin/python3.12" \
  sh scripts/packaging/bootstrap_macos.sh --output-dir build/private-release/candidate-pdf
```

改成 `RELEASE_PROFILE=office-ocr`（并换一个输出目录）即构建 `office-ocr` 版；去掉 `RELEASE_PROFILE` 即构建 `text` 版。完整的构建与验收流程请参阅
[`docs-release/macos.md`](docs-release/macos.md)。v0.3.0 清单见
[`docs-release/RELEASE_CHECKLIST.md`](docs-release/RELEASE_CHECKLIST.md)。
候选包保持 ad-hoc 签名，仅供本地使用；不计划 Developer ID 签名或 Apple notarization。

## 3. 从源代码运行（开发者）

支持 Python 3.11 至 3.14；CI 测试 3.11 和 3.12。

```bash
python -m venv .venv
source .venv/bin/activate          # Windows PowerShell: .\.venv\Scripts\Activate.ps1
python -m pip install -U pip
```

如果 `python -m venv` 失败，说明这个 Python 缺少 venv 模块。在 Debian 或 Ubuntu 上，
用 `sudo apt install python3-venv` 安装后再运行一次。或改用
[uv](https://docs.astral.sh/uv/) 创建环境，它不需要这个模块；之后把下面的 `pip`
换成 `uv pip`：

```bash
uv venv .venv && source .venv/bin/activate
uv pip install -e .
```

不要用 `pip install --user`：较新的 Linux 发行版会在虚拟环境外拒绝它（PEP 668），
而且它会把这个项目的软件包混进你的用户目录。

按需选择安装层级：

- **最小安装**（仅 UTF-8 Markdown / 纯文本 + CLI + PDF inspect 检测）：
  ```bash
  pip install -e .
  ```
  未安装 Docling 时，`.md` 与 `.txt` 仍可正常转换；PDF/Office 会在 `list-engines` 显示 `not detected`，在执行 `convert` 时给出引擎不可用错误，而不是安装失败。

- **常用安装**（包含 Docling，可转换 PDF/Office 等格式）：
  ```bash
  pip install -e ".[docling]"
  ```

- **浏览器工作台**：
  ```bash
  pip install -e ".[web]"
  # 或连同 Docling：
  pip install -e ".[docling,web]"
  ```

- **完整安装**（Docling + 浏览器工作台）：
  ```bash
  pip install -e ".[full]"
  ```

- **不需 PyTorch 的 Office 转换**（通过 Docling 的读取器转 `.docx`、`.pptx`、`.xlsx`，约 0.4 GB，不用模型）：
  ```bash
  pip install -e ".[office]"
  ```

- **Mac 上无需下载任何东西的 OCR**（用 macOS 自带的文字识别读取扫描 PDF 与照片）：
  ```bash
  pip install -e ".[apple-vision]"
  ```

Windows 上的源代码安装，预期在 Python 3.11 至 3.14 运行。`.github/workflows/test.yml` 仍定义 `windows` job（web extra、不含 Docling）以及 `windows-latest` 上的 `docling` job。当时在 `main` 的 `24ae0eb`，Test & Coverage 流程让这些 job 失败。无 Docling 的 Windows job 失败，是因为合成 OCR 页需要该 runner 没有的 CJK 字体，而且没有安装 Docling。Docling Windows job 的 16 项失败里，10 项是缺少 CJK 字体，6 项是版面模型不在 Hugging Face 缓存里，而 `HF_HUB_OFFLINE=1` 阻止了下载。pull request #47 合并后（`main` 的 `a964672`），这两个 Windows job 通过。本项目的本地验证是 `bash scripts/local-ci.sh --fast`。该次本地结果与 GitHub job 结果写在[OCR 与 PDF 转换质量](docs/ocr-quality.zh-CN.md)。离线的 Docling job 仍不下载 Docling 模型，因此那些 job 不会检查模型流程（版面、表格、OCR）。Linux 的 `docling-models` job 会下载模型，在那次 `24ae0eb` 的 `main` 运行中通过。

在 Windows 上，`docling-native` 不会把页面渲染成图片：Docling 的页面渲染器在 Windows 上，后台线程结束时会破坏内存（[docling-parse #357](https://github.com/docling-project/docling-parse/issues/357)），导致转换随机崩溃。文本、Markdown 与 HTML 的结果不变，只是 Docling JSON 中没有每一页的缩略图。Docling 的模型流程需要这些页面图片，因此仍会渲染，在 docling-parse 修复之前仍有这一风险。

### 浏览器工作台

```bash
document-converter web             # http://127.0.0.1:8765 ; --port 8766 for another port
```

服务器只绑定本地回环地址（loopback）。限制与应用相同：最多五个文件、单个文件和合计
各 24 MiB（约 25 MB）、单次请求 25 MiB（约 26 MB）。它使用与 CLI 相同的 `auto` 引擎选择，因此会使用已安装的
任何引擎（包括 Marker 和 MinerU），但不会为你安装任何引擎。

0.3.0 工作台会检查每个上传文件、建议转换模式，并通过 `GET /status/{job_id}`
报告逐页进度。转换后可以预览 Markdown、一键复制、从批次结果下载单个文件、
把 PDF 与预览并排对照、把这些选择存在 `localStorage`、选择启用 OCR 清理，
以及导出可供 Obsidian 使用的 ZIP。

### 命令行

```bash
document-converter --version
document-converter convert paper.pdf --to md
document-converter convert paper.pdf --to md --to html --to json --to txt
document-converter convert ./documents --to md --output ./converted
document-converter inspect paper.pdf
document-converter list-engines
document-converter convert paper.pdf --to md --mode fast
document-converter convert paper.pdf --to md --frontmatter
document-converter convert paper.pdf --to md --obsidian --images referenced
document-converter convert paper.pdf --to md --clean-ocr
document-converter mcp
```

`document-converter --version` 会打印 `0.3.0`。
`document-converter mcp` 启动本地 stdio MCP 服务器。可用可重复的 `--allowed-root DIR` 或 `DOCUMENT_CONVERTER_ALLOWED_ROOTS`（按平台路径分隔符分开）把可读文件限制在这些目录内，并在解析符号链接后检查；两者都未设置时，保持原来的本地路径行为。
`inspect` 会报告 PDF 是否有文字层。转换后请阅读警告。写出的文件仍可能有 OCR 错误、缺页，或被摊平的表格。如何判断输出，见[OCR 与 PDF 转换质量](docs/ocr-quality.zh-CN.md)。

指定引擎：

```bash
document-converter convert paper.pdf --engine docling --to md
document-converter convert paper.pdf --engine docling-native --to md   # no PyTorch, no model download
document-converter convert report.docx --engine docling-office --to md  # Word/PowerPoint/Excel，不用模型
document-converter convert scan.pdf --engine apple-vision --to md       # macOS 自带 OCR
document-converter convert paper.pdf --engine marker --to md
document-converter convert paper.pdf --engine mineru --to md
```

清理 Markdown 中的杂讯：

```bash
document-converter convert paper.pdf --to md --clean
document-converter convert paper.pdf --to md --clean --strip-page-numbers
document-converter convert paper.pdf --to md --clean-ocr
```

`--clean` 会删除带标注的页码，例如 `Page 3 of 12`、`4 / 20` 和 `- 5 -`。
只有数字的行会被保留，因为引擎常把表格单元格和其他数值单独放在一行；
只有当文档的页码以单独数字的形式残留、并且你能接受同时删除单独数值时，才添加 `--strip-page-numbers`。

`--clean-ocr` 是另一项可选步骤，用于整理 OCR 输出：当重复页眉、页脚和页码在多页出现时予以移除，并修复英文断字、中文句子中的换行，以及中文标点旁多余的空白。表格、代码块、标题和 YAML 前置数据不会被改写。默认转换不会启用这项清理。

### 并行批次转换

```bash
document-converter convert ./documents --to md --output ./converted --parallel 4
```

- 默认 1 个 worker，安全上限为 4。
- 适合一次转换**多个文件**（目录或批次输入）。
- **单个大 PDF** 通常加速有限：时间主要花在转换引擎；进程内引擎还受 Python GIL 限制。
- 单文件失败不会中断整批其余文件。

### 无需 PyTorch 的 PDF 转换（`docling-native`）

Docling 默认的 PDF 流程会运行布局和表格模型：需要安装数 GB 的 PyTorch，
并在首次使用时下载模型权重。`docling-native` 改用 Docling 无需模型的 `NativePdfPipeline`：

```bash
pip install "docling-slim[convert-core,format-pdf]" typer rich pypdf
pip install -e . --no-deps
```

这样安装约 0.4 GB。它只转换 PDF，不重建文档结构，不做 OCR，每次转换都会以警告记录这一限制。
`auto` 会把它排在最后，因此在安装了模型版引擎时会优先使用模型版。

### 不需 PyTorch 的 Office 转换（`docling-office`）

Word、PowerPoint、Excel 文件完全不需要模型：Docling 用 python-docx、python-pptx 和
openpyxl 读取，保留标题、列表与表格。`docling-office` 把 Docling 限定在这三种格式，
因此绝不会走到需要模型权重的流程。用 `pip install -e ".[office]"` 安装；没有安装完整版
Docling 时，`auto` 会使用它。文档中的图片仍保留为图片，不会读出图中的文字。

### OCR（文字识别）

扫描件和照片里没有可以直接提取的文字，必须「识别」出来。支持两种方式，`auto` 会使用已安装的那一种：

| | Docling 的模型 | `apple-vision` |
|---|---|---|
| 安装 | `pip install -e ".[docling]"` | `pip install -e ".[apple-vision]"` |
| 可用平台 | macOS、Linux、Windows | 仅 macOS |
| 需要下载 | 首次使用时下载版面模型（Hugging Face）与 OCR 模型（RapidOCR） | 不需要：识别器是 macOS 自带的 |
| 输出 | 标题、表格与阅读顺序 | 启发式阅读顺序、标题与保守表格 |
| 语言 | RapidOCR 的中英文模型 | 繁体中文、简体中文、英文 |

`apple-vision` 使用 Apple 的 Vision 框架，也就是「照片」App 能选取图中文字的那套识别器。
它把 PDF 每一页以 300 dpi 渲染成图片后识别，再根据 OCR 框线以启发式规则还原阅读顺序、保守标题与对齐表格。
每次转换都会附上警告，提醒文字是识别出来的、版面还原不是深度学习模型、使用前请核对。Docling OCR 之前，本项目会把 180 度上下颠倒的扫描页与照片转正。GitHub 仍定义一个 Linux job，用 Docling 模型读回一页画有英文与繁体中文的页面，以及一个 macOS job，用 Vision 读回同一页。当时在 `main` 的 `24ae0eb`，Linux 模型 job 通过。macOS job 的 Vision 读回步骤通过，之后的整套测试因缺少 `docling-parse` 失败。pull request #47 合并后（`main` 的 `a964672`），这些 job 通过。本地 `scripts/local-ci.sh --fast` 的 Stage 1b 会跑 `tests/test_docling_ocr_models.py`。这台 Mac 上 `apple-vision` 为 `not detected`，因为缺少 Vision 与 objc，所以本 README 不引用 Apple Vision 准确率。CJK 扫描请用 CER 判断。细节见[OCR 与 PDF 转换质量](docs/ocr-quality.zh-CN.md)。

### 可选引擎

```bash
pip install ".[marker]"   # check the package and model license terms first
pip install ".[mineru]"   # MinerU 4.x; read docs/LICENSE_AUDIT.md first
```

`mineru` 可选依赖会安装 MinerU 4.x，它会带入 PyTorch，并从 Hugging Face 或
ModelScope 下载模型文件（`mineru-models-download`）。本项目只运行 `mineru-kit parse`，
在你的电脑上转换，从不使用 MinerU 的远程服务选项。MinerU 的另一个命令 `mineru`
会为 mineru.net 收集使用数据：首次运行时会询问，默认为“是”；
运行 `mineru telemetry disable` 可以关闭。

## 4. 工作原理

每个引擎都生成同一种标准化的转换结果，再由 writer 转换为你需要的输出格式。
解析与输出相互分离，因此新增输入或输出格式时无需修改 CLI。
引擎都通过 `document_converter/engines/` 中的适配器（adapter）接入；输出序列化集中在 `writer.py`。

转换成功时，仍以整份文档执行。转换器会先分类 PDF（`inspect` 会分析每一页）。
对 Docling 的 PDF 输出，若数字文字层盖得住转换后的文字，版面修正可能还原双栏阅读顺序、把无框线表格留在行顺序，或按字号还原标题层级。
若 PDF 上所选引擎全部失败，转换会以有上限的重试，逐页再转一次。部分恢复会写出 Markdown 与纯文本，并省略 Docling JSON。
整份转换成功但没有恢复出文字时，不会再逐页重试。

`document_converter/pdf/` 里的库可以分析每一页、把每页送到原生提取、OCR 或跳过、按页码合并，并返回规则式质量报告。CLI 不会打印这份报告。如何解读它、以及它不代表什么，见[OCR 与 PDF 转换质量](docs/ocr-quality.zh-CN.md)。

### 用到哪些技术

本项目自己编写的是：操作界面、引擎选择逻辑、扫描件检测、Markdown 清理器、
HTML 渲染器，以及打包流程。**实际的文档解析由下列组件完成**：

| 用途 | 组件 | 许可 | 是否打包进 macOS 应用 |
|---|---|---|---|
| PDF 读取（不跑模型） | **Docling** `docling-slim`、`docling-core`、`docling-parse` | MIT | ✅ `pdf`、`office-ocr` 版 |
| Docling 底层的 PDF 解析 | **pypdfium2** 与 Google 的 **PDFium** | BSD-3-Clause / Apache-2.0 | ✅ `pdf`、`office-ocr` 版 |
| 浏览器界面 | **FastAPI**、**Starlette**、**Uvicorn** | MIT / BSD | ✅ 三版 |
| 命令行界面 | **Typer**、**Rich** | MIT | — 应用没有命令行 |
| 扫描件检测 | **pypdf**，没有时改用内置的流分析器 | BSD-3-Clause | — 应用直接读取文字层 |
| 打包成应用 | **PyInstaller** | GPL-2.0-or-later，**附 Bootloader 例外条款** | ✅ 仅启动器 |
| 含版面与表格模型的 PDF 流程 | Docling 的模型流程，需 **PyTorch** 并下载模型权重 | 代码 MIT，模型条款另计 | ❌ |
| Office 读取（不运行模型） | 通过 Docling 使用 **python-docx**、**python-pptx**、**openpyxl** | MIT | ✅ `office-ocr` 版 |
| Docling 模型流程中的 OCR | **RapidOCR** 与 PaddleOCR 模型，由 **ONNX Runtime** 运行 | Apache-2.0 / MIT | ❌ |
| macOS 上的 OCR | Apple 的 **Vision** 框架，通过 **PyObjC** 调用 | macOS 自带 / MIT | ✅ `office-ocr` 版含 PyObjC；Vision 是 macOS 自带的 |
| 其他 PDF／OCR 引擎 | **Marker**、**MinerU** | 代码 Apache-2.0；模型与附加条款另计 | ❌ |

**OCR：本项目没有附带任何 OCR。** 所有 macOS 版本都不含任何 OCR 引擎或模型。
`text` 和 `pdf` 版会把扫描件明确报告为「没有文字层」，而不是硬猜内容；
`office-ocr` 版通过 PyObjC 使用 macOS 本来就有的识别器。
从源码安装时，OCR 来自 Docling 的模型流程、`apple-vision`（使用 macOS 本来就有的识别器），
或你自己安装的 Marker、MinerU（受其自身条款约束）——
核查记录见 [`docs/LICENSE_AUDIT.md`](docs/LICENSE_AUDIT.md)。

### Fork 自己运行：SOP

这个仓库公开是为了让人阅读与运行。本项目自有的代码与文档采用 MIT 许可证（见第 8 节），
Copyright (c) 2026 Jake Chiu：fork 来阅读、研究、运行、修改或再分发都可以，
但须保留版权声明与许可声明。第三方组件仍适用各自的许可。

```bash
# 1. 在 GitHub 上 fork，然后 clone 你的 fork
git clone https://github.com/<你的账号>/document_converter.git
cd document_converter

# 2. Python 3.11 到 3.14
python -m venv .venv && source .venv/bin/activate
python -m pip install -U pip

# 3. 只要 Markdown 与文本：不含引擎，安装量最小
pip install -e ".[web]"

# 4. 加上 PDF 但不要 PyTorch：约 0.4 GB，不下载任何模型
pip install "docling-slim[convert-core,format-pdf]"

#    或改成含版面与表格模型的 PDF：数 GB，会下载模型权重
#    pip install docling

# 5. 确认实际装到什么，再启动浏览器界面
document-converter list-engines
document-converter web
```

`list-engines` 会打印出**这个安装实际拥有的引擎**，所以第 5 步告诉你的是真实情况，
而不是文档上的理想情况。

要运行本项目对自己做的那套检查：

```bash
pip install -e ".[dev,web,docling]"
bash scripts/local-ci.sh --fast
python -m pytest
FORCE_COLOR=1 python -m pytest
document-converter --help
document-converter list-engines
python -m benchmarks.score_layout_cleanup
python3 scripts/packaging/audit_notices.py --profile pdf   # 需要网络
```

`scripts/local-ci.sh --fast` 会跑单元测试、Docling 模型 OCR 测试，以及钉选的 PDF 回归检查；只要有任何测试被 skip，就会失败。本地合成基准测试是：

```bash
.venv/bin/python -m benchmarks.run_benchmark --output-dir outputs/benchmarks
```

GitHub 仍有 Linux、Windows、macOS 与 Docling 模型的 Test & Coverage job。当时在 `main` 的 `24ae0eb`，有几个 job 因环境原因失败（缺少 CJK 字体、未安装 Docling、模型缓存缺失且对外流量关闭、macOS 缺少 `docling-parse`）。这些失败已由 pull request #47 修好。在 `main` 的 `a964672`，所有 Test & Coverage job 与 Security & License Audit 都通过。本地验证路径是 `scripts/local-ci.sh --fast`。见[OCR 与 PDF 转换质量](docs/ocr-quality.zh-CN.md)。

打包 macOS 应用需要 Apple Silicon Mac，流程见
[`docs-release/macos.md`](docs-release/macos.md)。v0.3.0 验证清单（含未签名的本地候选包检查）见
[`docs-release/RELEASE_CHECKLIST.md`](docs-release/RELEASE_CHECKLIST.md)。

## 5. 你的文档

> [!IMPORTANT]
> 1. 转换任何文档（PDF、Office 文档、图片或扫描件）之前，请确认你有权处理该文档，
>    必要时也有权分发。
> 2. 请勿将客户机密资料、真实商业文档、个人数据或未经授权的受版权保护文档提交到本仓库。
> 3. 自动化测试只使用自行合成、属于公有领域或不含敏感信息的文档。

## 6. 安全与隐私

- **本地优先。** 文档由本地安装的引擎处理。并非每一种引擎、软件包与模型下载器的组合
  都经过网络行为审计；处理敏感文件前，请先确认你选用的引擎。
- **上传文件。** 以系统生成的名称暂存，每次请求结束后删除，转换失败时同样如此。
- **日志。** CLI 会报告处理状态和错误。第三方引擎可能会自行记录日志。
- **敏感文件。** `.gitignore` 已涵盖常见的输出文件、凭据、临时素材和模型缓存，
  但它不会移除已被跟踪的文件；每次 commit 前请先检查 `git status`。

## 7. 支持

这是个人项目，公开是为了让人阅读与使用。它按现状提供，**不承诺支持、不承诺回答问题、
不承诺修复问题，也不承诺持续维护**。Issue 与 pull request 可能不会得到回复。
处理重要文档前请先检查输出结果：各引擎的限制在上面、在[OCR 与 PDF 转换质量](docs/ocr-quality.zh-CN.md)都有说明，每次转换也都会记录为警告。

## 8. 许可

**本项目。** 本项目自有的代码与文档采用 [MIT 许可证](LICENSE)，Copyright (c) 2026 Jake Chiu。
任何人都可以使用、复制、修改与再分发这些内容，但须在所有副本或实质部分保留版权声明与许可声明。
MIT 许可证自第一次把根目录 `LICENSE` 换成 MIT 许可证正文的那个 commit 起适用。这次变更没有发行标签。
先前在旧的专有许可下取得的副本，不会自动变成 MIT。`LICENSE` 文件具有权威；本段只是摘要。

**第三方组件**各自保留原有的许可。本项目的内容不把它们改为 MIT，也不限制原作者授予的权利。
请参阅 [`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md) 和
[`docs/LICENSE_AUDIT.md`](docs/LICENSE_AUDIT.md)。每个安装包的 `legal/` 文件夹
都附有所有组件的许可与声明原文。

macOS 应用的 `pdf` 版包含部分基于 FreeType Team 和 Independent JPEG Group 成果的软件。

> 本页为译文，仅供参考。许可条款以英文 [`LICENSE`](LICENSE) 为准；
> 第三方许可以 `THIRD_PARTY_NOTICES.md`、`docs/` 中的文档及各组件许可原文为准。
