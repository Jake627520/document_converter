# OCR 與 PDF 轉換品質

本頁說明如何判斷轉換品質、各引擎能做與不能做的事、程式碼支援的平台，以及本倉庫如何量測品質。
對應的 README 為 [English](../README.md)、[繁體中文](../README.zh-TW.md) 與 [简体中文](../README.zh-CN.md)。

寫出檔案，不代表內容一定正確。使用前請把輸出和原始文件對過。

## 如何判斷轉換品質

1. 執行 `document-converter list-engines`。結果會列出這個安裝實際擁有的引擎。
2. 若是 PDF，執行 `document-converter inspect paper.pdf`。表格會列出頁數、抽樣字元數、是否找到文字層、整份文件的分類（`text_based`、`scanned`、`hybrid` 或 `unknown`），以及實際使用的分析器。`inspect_pdf()` 會分析每一頁，因此混合文件後段的掃描頁也會改變分類。
3. 轉換後閱讀 CLI 印出的每一則警告。網頁與 macOS App 也會附上 `model-free`、`ocr` 這類註記。
4. 若完全抽不出文字，轉換器會拒絕寫出空檔，並說明原因。常見情況是掃描檔沒有可用的 OCR 引擎。
5. 把輸出和原文對過。確認標題、表格列、欄順序、繁體或簡體字形，以及頁面是否齊全。即使轉換成功，OCR 文字仍可能認錯。
6. 若需要規則式品質報告，請呼叫下方 Python API。CLI 與瀏覽器工作台不會印出這份報告。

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

`route_pdf_pages()` 是函式庫路徑。預設的 `convert_one()` 在整份文件轉換成功時，仍走整份轉換。轉換路徑上的逐頁恢復，只在所選引擎全部失敗之後才執行。見[預設轉換與逐頁恢復](#預設轉換與逐頁恢復)。

## 品質報告狀態

`evaluate_quality()` 檢查已經合併的逐頁結果。它只用本機規則，不呼叫 AI 模型，也不計算 CER、WER 或正確率百分比。狀態為 `good`，表示這些診斷規則沒有發現它們能偵測的問題。它不是 OCR 正確率分數。

| 狀態 | 何時回傳 |
|---|---|
| `unknown` | 合併後的文件沒有任何頁面。 |
| `poor` | 有頁面失敗、頁面覆蓋率低於 1.0、頁碼無效、非空白頁的空輸出比例至少 25%，或合併文字中 Unicode 替代字元（`U+FFFD`）至少佔 5%。 |
| `warning` | 尚未達到 `poor`，但有重複頁碼、被跳過的 `unknown` 頁、非空白頁輸出為空、替代字元比例至少 0.5%、重複行比例至少 30%，或呼叫時提供了 layout blocks / tables 且版面檢查發出警告。 |
| `good` | 上述 `poor` 與 `warning` 條件都沒有觸發。 |

閱讀順序、標題階層、表格結構與頁面區塊對應，只有在呼叫時傳入 `layout_blocks` 或 `tables` 才會檢查。省略這些參數時，評估器不會自行猜測版面，也不會因此改狀態。

門檻定義在 `document_converter/pdf/quality.py`：

- 替代字元警告：`0.005`
- 替代字元 poor：`0.05`
- 空輸出 poor：`0.25`
- 重複行警告：`0.30`
- 去掉前後空白後至少 8 個字元的行，才算非瑣碎行

空白頁可以沒有輸出，不會被當成空輸出風險。`unknown` 頁會被跳過、不做 OCR，並發出警告。

## CER、WER 與它們量的是什麼

本機基準測試把轉換文字和合成標準答案相比。

- **CER**（字元錯誤率）是 Unicode 字元上的 Levenshtein 編輯距離，再除以標準答案長度。標準答案為空時，假設文字也為空則為 `0.0`，否則為 `1.0`。
- **WER**（詞錯誤率）在以 Unicode 空白做 `str.split()` 之後，套用同一公式。沒有中文斷詞器。

中文、日文、韓文通常沒有空白詞界，因此 WER 不適合當 CJK 的詞級指標。CJK 請用 CER。

即使每個來源字元都在，格式差異仍可能拉高兩個指標。Docling 的 Markdown 表格會插入 `|` 邊線。把標準答案的兩行用空白接起來、而不是換行，也會增加編輯次數。表格 CER 偏高，本身不能證明 OCR 漏了儲存格文字。

基準測試的記憶體是 `tracemalloc.get_traced_memory()` 記錄的 Python 追蹤峰值。追蹤器以外的原生配置不會算進去。執行時間來自 `time.perf_counter()` 的牆鐘時間。每個引擎的第一個案例含模型或函式庫啟動，之後的案例比較能看出單檔時間。

## 引擎與限制

`auto` 依固定順序嘗試引擎。掃描 PDF 會依序試 `docling`、`mineru`、`marker`、`apple-vision`，最後才是 `docling-native`。有文字層的 PDF 會依序試 `docling`、`marker`、`mineru`，最後才是 `docling-native`。指定 `--engine` 時只使用該引擎。

| 引擎 | 讀取範圍 | 重建的結構 | 主要限制 |
|---|---|---|---|
| `text_direct` | UTF-8 的 `.md`、`.markdown`、`.txt` | Markdown 會轉成 HTML 與純文字 | 拒絕非 UTF-8 文字。不讀 PDF 或 Office。 |
| `docling` | PDF、Office、HTML、EPUB、圖片，以及其他 Docling 格式 | 版面與表格模型能載入時，可重建標題、表格與閱讀順序 | 需要 PyTorch。第一次使用時會下載版面與 OCR 模型，除非快取裡已經有。快取缺失且無法連網時，轉換可能失敗。 |
| `docling-native` | 僅 PDF | 引擎警告寫明：它不靠模型重建標題階層、Markdown 表格或閱讀順序 | 不做 OCR。掃描檔在這個引擎上抽不出文字。若數位 PDF 仍有文字層，轉接層仍會套用本專案的版面修正。在 Windows 上不把頁面畫成圖片，因此 Docling JSON 沒有頁面縮圖。 |
| `docling-office` | `.docx`、`.pptx`、`.xlsx` | 檔案裡宣告的標題、清單與表格 | 不讀文件裡圖片中的文字。不轉換舊版 `.doc`、`.ppt`、`.xls`。 |
| `apple-vision` | macOS 上的 PDF 與 `.png`、`.jpg`、`.jpeg`、`.webp` | 依 OCR 框線以啟發式規則還原閱讀順序、保守標題與對齊的 Markdown 表格 | 並非深度學習版面模型。幾何不清楚時表格會退回段落。辨識可能錯誤。需要 macOS Vision 與 PyObjC。 |
| `marker` | PDF | Marker 回傳的 Markdown | 選用。轉接層不合成 HTML 或 JSON。授權條款另計。 |
| `mineru` | PDF，以及轉接層接受的圖片副檔名 | `mineru-kit parse` 產出的 Markdown | 選用 MinerU 4.x。本專案從不傳入 MinerU 的遠端服務選項。模型下載與遙測屬於 MinerU 自己的指令。 |

`docling` 與 `docling-native` 都使用 Docling 的 PDF 讀取器，之後才分開。`docling` 會跑版面、表格與 OCR 模型。`docling-native` 使用 Docling 不需模型的 `NativePdfPipeline`。任一轉接層把 PDF 序列化之後，`refine_pdf_markdown()` 與 `refine_pdf_html()` 可能依欄由左到右重排閱讀順序、把偵測到的無框線表格留在列順序，或依字級區塊還原 ATX 標題。若數位文字層蓋不住轉換後的文字（掃描檔就是這種情況），這項修正會原樣保留輸出。

`docling` 也會在 OCR 前，把 180 度上下顛倒的掃描 PDF 頁與照片轉正，使用 RapidOCR 的偵測器與方向分類器。數位頁、正向掃描頁，以及 90 或 270 度的頁面維持原樣。轉正需要 Docling 已經使用的 RapidOCR 權重。這是 Docling 路徑的行為。`apple-vision` 會依 EXIF 方向標籤把照片轉正，並以 300 dpi 渲染每一頁 PDF。

## 支援的平台

以下內容依程式碼、`pyproject.toml`、既有 README 的打包說明，以及這台 Mac 上實際跑過的指令。這不是「GitHub 每個 job 都通過」的聲明。

- **Python。** `requires-python` 為 `>=3.11,<3.15`。GitHub 測試流程仍排程 Python 3.11 與 3.12。
- **macOS App。** 打包後的 App 只給 Apple Silicon。設定檔為 `text`、`pdf` 與 `office-ocr`。已建置與尚未驗證的項目見 README 狀態表。
- **從原始碼轉換。** 引擎轉接層存在於 macOS、Linux 與 Windows。`apple-vision` 只在 macOS 執行，而且必須能匯入 `Vision` 與 `objc`。這台 Mac 上，`.venv/bin/document-converter list-engines` 回報 `apple-vision` 為 `not detected`，因為這兩個模組不存在。
- **Windows 頁面圖片。** `docling-native` 在 `win32` 上關閉頁面渲染，原因是 [docling-parse #357](https://github.com/docling-project/docling-parse/issues/357)。Docling 的模型流程仍需要頁面圖片，在 Windows 上仍有這個風險。
- **選用引擎。** Marker 與 MinerU 只在對應指令位於 `PATH` 時執行。本文件不新增它們的平台結果。

## 逐頁 PDF 分析

`analyze_pdf_pages()` 把每一頁分成 `text_based`、`scanned`、`hybrid`、`blank` 或 `unknown`。分類使用有效字元數（CJK 字元權重 2.5）以及是否有圖片。使用 pypdf 時，圖片覆蓋率會留空。若 pypdf 與 PyMuPDF 都沒安裝，後備分析器會把每一頁標成 `unknown`。

接著 `plan_page_route()` 對應為：

- `text_based`：原生文字抽取
- `scanned` 與 `hybrid`：整頁 OCR
- `blank` 與 `unknown`：跳過；`unknown` 會附警告

一頁失敗不會中止後續頁面。OCR 重試與引擎後援有上限：預設額外重試 2 次，預設後援嘗試 8 次。`merge_page_results()` 依 1 起算的頁碼排序，並保留空白、跳過與失敗頁，不會為它們編造文字。

## 預設轉換與逐頁恢復

整份文件轉換成功時，仍回傳第一個成功引擎的結果。這條路徑不會拆頁。成功轉換也不使用 `route_pdf_pages()` 的原生抽取，因為 pypdf 的逐頁文字會失去 Docling 的欄順序、標題標記與 Markdown 表格。

`convert_one()` 的逐頁恢復，只在輸入是 PDF、而且整份轉換丟出 `All engines failed` 時執行。之後每個獨立頁面仍使用同一套引擎選擇。重試有上限。若至少一頁恢復出文字，會回傳串接後的 Markdown 與純文字。部分恢復不輸出 Docling JSON，因為逐頁 JSON 無法組成忠實的整份匯出。只有每個恢復成功的頁面都提供 HTML 時，才保留 HTML。

整份轉換若成功但沒有恢復出文字，結果原樣回傳，不會再逐頁重試。非 PDF 輸入維持原先路徑。

## 基準測試方法

所有基準輸入都是執行時由 `tests/pdf_samples.py` 與 `tests/ocr_samples.py` 產生的合成 PDF。報告寫在 `outputs/`，該目錄已被 gitignore。`*.pdf` 同樣被 gitignore。

```bash
.venv/bin/python -m benchmarks.run_benchmark --output-dir outputs/benchmarks
```

選用旗標見 [`benchmarks/README.md`](../benchmarks/README.md)。不可用的引擎會記成 `skipped`，不會讓這次執行失敗。

掃描樣本需要 `tests/ocr_samples.py` 清單中的本機 CJK 字型。若這些字型都沒安裝，樣本產生會失敗。

### 這台 Mac 上量到的結果

指令：

```bash
.venv/bin/python -m benchmarks.run_benchmark --output-dir outputs/benchmarks-issue10
```

該指令在本機 `outputs/` 底下寫出 `outputs/benchmarks-issue10/benchmark_report.json` 與 `outputs/benchmarks-issue10/benchmark_report.md`。`outputs/` 已被 gitignore 且未提交，因此這些報告檔不在倉庫裡。本文件引用的數字就是紀錄。產生時間 `2026-12-14T09:31:14.566176+00:00`，平台 `macOS-27.2.1-arm64-arm-64bit`，Python 3.12.13。`docling` 與 `docling-native` 回報的 Docling 版本是 2.140.0。`apple-vision` 在每一個案例都被跳過，因為缺少 `Vision` 與 `objc`。這裡不宣稱任何 Apple Vision 正確率。

這些數字只量測相對本倉庫合成標準答案的符合程度，不是真實文件的公開正確率分數。

數位文字案例（`digital_en`、`digital_en_ascii85`、`digital_zh_hant`、`digital_zh_hans`、`digital_ja`、`digital_ko`、`digital_mixed_zh_en`）在 `docling` 與 `docling-native` 上的 CER 與 WER 都是 `0.0000`。

| 案例 | `docling-native` CER | `docling` CER | 說明 |
|---|---:|---:|---|
| `digital_zh_table` | 0.4516 | 2.3226 | 標準答案是純儲存格文字。native 輸出是攤平的行。Docling 會輸出 Markdown 表格語法。 |
| `scanned_bilingual_ocr` | 0.9091 | 0.0000 | native 不做 OCR。 |
| `scanned_zh_hant_ocr` | 1.0000 | 0.0435 | 這裡的 Docling CER 來自把兩行用空白接起來，而不是換行。WER 為 `0.0000`。 |
| `scanned_zh_hans_ocr` | 1.0000 | 0.0435 | 與繁體案例相同的接行效果。WER 為 `0.0000`。 |
| `scanned_mixed_zh_en_ocr` | 0.9167 | 0.0208 | 同樣的接行效果。WER 為 `0.0000`。 |
| `scanned_zh_table_ocr` | 0.9355 | 2.8387 | native 沒有 OCR。Docling 的 CER 含 Markdown 表格語法，對照的是純儲存格文字。 |
| `scanned_zh_rotated_90_ocr` | 1.0769 | 0.0000 | native 不做 OCR。 |
| `scanned_zh_lowres_72dpi_ocr` | 1.0769 | 0.0000 | native 不做 OCR。 |

每個案例的追蹤記憶體峰值與執行時間，寫在本機 `outputs/` 底下的那份 Markdown 報告裡；該目錄已被 gitignore 且未提交。執行時間與記憶體會隨機器改變。要取得另一台電腦的數字，請重新執行該指令。

### 基準測試限制

- 輸入是合成檔，每案一頁，由本專案繪製或編碼。
- 不含掃描雜訊、歪斜、手寫，以及真實相機照片。
- `docling-native` 不能 OCR，因此掃描案 CER 接近 1.0 是預期結果。
- 表格 CER 會被 Markdown 語法拉高。
- 每個案例都會記錄 WER。語言是 CJK 時請用 CER。
- 這個環境沒有量到 `apple-vision` 結果。
- `tracemalloc` 不會回報行程的全部記憶體。

## 測試、回歸釘選與資料授權

測試與基準測試使用本倉庫產生的合成檔。真實客戶文件、第三方論文與使用者 PDF 不在套件內。`.gitignore` 排除 `*.pdf`、`*.docx` 及其他 Office 副檔名，也排除 `outputs/`。回歸用的 PDF 在檢查當下重新產生。

釘選的 PDF 回歸檢查在 `scripts/check_pdf_regression.py`。`tests/fixtures/regression/lock.json` 記錄產生 PDF 的 SHA-256，以及 `docling` 與 `docling-native` 預期 Markdown 的雜湊。`lock.sha256` 釘住這份 lock。一般執行不會改寫這些釘選。`--update` 必須明確指定，而且產生的 PDF 雜湊若漂移就會拒絕繼續。目前釘選七個合成案例：英文文字、繁體中文、中英混合、CJK 格線表、雙欄版面、標題階層，以及兩頁版面。這台 Mac 上，每個案例的 `auto` 都使用了 `docling`。

這些合成資料由本專案產生，內容不含第三方論文、政府檔案、商業文件或使用者文件。本專案自有的程式與文件採用 MIT 授權（Copyright (c) 2026 Jake Chiu），見 [LICENSE](../LICENSE)。本頁把測試方法與資料來源寫進這個倉庫，沒有把資料集發布到別處。

CJK OCR 覆蓋包括 `tests/test_cjk_ocr_quality.py`（離線合成檢查）與 `tests/test_docling_ocr_models.py`（Docling 模型 OCR）。模型模組也斷言：180 度掃描中文頁在轉正步驟之後能被讀回。

## 本機驗證與 GitHub CI

這個倉庫在擁有者的 Mac 上能跑的驗證路徑是：

```bash
bash scripts/local-ci.sh --fast
```

只要有任何測試被列成 `SKIPPED`，這支腳本就會失敗。2026-12-14，在工作樹仍只有文件變更時，結果如下：

- Stage 1：424 passed、15 deselected、0 skipped，覆蓋率 88.87%
- Stage 1b：`tests/test_docling_ocr_models.py` 8 passed、0 skipped
- Stage 1c：`PASS 7 cases`

`.github/workflows/test.yml` 會忽略 `docs/**` 與 `README*.md`，所以只改文件不會啟動該流程。

當時在 `main` 的 `24ae0eb`（合併 pull request #45）上，Test & Coverage 流程 [49248573504](https://github.com/Jake627520/document_converter/actions/runs/49248573504) 失敗。Security & License Audit 那次執行成功。該次 Test 的 job 結果：

| Job | 結果 | 失敗紀錄顯示的原因 |
|---|---|---|
| Test on Python 3.11 與 3.12 | 失敗 | 14 項失敗。只安裝 `.[dev,web]` 的 Linux job 沒有 Docling，runner 也沒有 `tests/ocr_samples.py` 列出的 CJK 字型。 |
| Tests on Windows（無 Docling） | 失敗 | 同樣是缺字型。另有若干 PDF 測試因沒有 Docling 而 skip。README 說這套測試通過的句子已經過時。 |
| Tests with Docling on Ubuntu 與 Windows | 失敗 | 兩個 job 都是 16 項失敗、413 項通過。這 16 項裡，10 項是缺少 CJK 字型（`none of these fonts is installed`），6 項是 Docling 版面模型快照不在快取裡，且對外流量被關閉（`HF_HUB_OFFLINE=1`）。README 說 Docling Windows job 全數通過、沒有 skip 的句子已經過時。 |
| Docling OCR with downloaded models (Linux) | 通過 | 這個 job 會安裝 `fonts-wqy-zenhei`，並允許下載模型。 |
| Tests on macOS with Apple Vision OCR | 失敗 | Vision 讀回步驟成功。之後的整套測試在 PDF 轉換失敗，因為缺少 `docling-parse`。該 job 安裝的是 `apple-vision` 與 `office`，沒有裝 `docling` extra。 |
| Release runtime tests | 通過 | 使用流程所描述的釘選 Linux wheel。 |

pull request #47 合併後（`a964672`，2026-12-15），Test & Coverage 流程 [49443654429](https://github.com/Jake627520/document_converter/actions/runs/49443654429) 第 2 次嘗試，以及 Security & License Audit [49443654407](https://github.com/Jake627520/document_converter/actions/runs/49443654407)，都通過。8 個 Test job 全部通過。Tests on macOS with Apple Vision OCR 在重跑後通過。Security & License Audit 安裝 `.[dev]`（pillow 13.0.0），並回報沒有已知漏洞。

| Job | 結果 |
|---|---|
| Tests on macOS with Apple Vision OCR | 重跑後通過 |
| Release runtime tests | 通過 |
| Tests on Windows (no Docling) | 通過 |
| Docling OCR with downloaded models (Linux) | 通過 |
| Test on Python 3.11 | 通過 |
| Test on Python 3.12 | 通過 |
| Tests with Docling installed on ubuntu-latest | 通過 |
| Tests with Docling installed on windows-latest | 通過 |

`24ae0eb` 的失敗已由 pull request #47 修好。在 `main` 的 `a964672`，所有 Test & Coverage job 與 Security & License Audit 都通過。本專案的本機驗證路徑是 `scripts/local-ci.sh --fast`。若某個託管 job 很重要，請直接讀 GitHub 紀錄。

## 已知限制

- 右欄在 `x=200` 的緊湊雙欄詞表已修好，現在依詞表的欄順序讀取（左欄由上到下，再讀右欄）。代價是位置相近的緊湊無框線雙欄表也會依欄讀取，而不是列順序。欄間距大於字高的 12 倍（12 pt 時即大於 144 pt）的寬距無框線雙欄表仍是限制，仍依欄由左到右讀取。它的幾何（左欄約 `x=80-104`，右欄約 `x=330-342`）和已經正確的寬距雙欄詞表（左欄約 `x=72-114`，右欄約 `x=330-366`）幾乎相同，所以只靠欄間距的規則無法讓寬距表格維持列順序，卻不把寬距詞表也改成列順序。
- `docling-native` 不做 OCR；引擎警告也寫明它不靠模型重建結構。
- 當數位文字層蓋不住轉換後的文字時，版面修正不會改寫掃描 OCR 輸出。
- 預設轉換會附上頁面覆蓋摘要。完整 `QualityReport` 只在逐頁合併時附上；否則請呼叫 `evaluate_quality()`。
- 整份轉換失敗後的逐頁恢復不輸出 JSON。
- 整份轉換成功但沒有恢復出文字時，不會再逐頁重試。
- `apple-vision` 只在 macOS 可用，這台 Mac 沒有量到它的結果。
- `24ae0eb` 的 Test & Coverage 環境失敗已由 pull request #47 修好。在 `main` 的 `a964672`，所有 Test & Coverage job 與 Security & License Audit 都通過。
- 基準測試數字只適用於這組合成案例，以及產生它們的那台機器。
