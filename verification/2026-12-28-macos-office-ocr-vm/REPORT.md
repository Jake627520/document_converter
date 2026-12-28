# macOS arm64 `office-ocr` candidate: clean VM verification

Verified by the project owner in a clean UTM Apple Virtualization macOS guest VM
(6 GB RAM, 64 GB disk, no shared folders, no Homebrew/uv Python) following
`docs-release/macos-vm-verification.md`.

- Date: 2026-12-28
- Repo commit under test: `4fa8881` (candidate build under `build/private-release/candidate-office-ocr-4fa8881/`; repo `main` at `5c77354`)
- Artifact: `Document-Converter-macos-arm64-office-ocr-local-candidate.zip` (81,906,366 bytes, ad-hoc signed, `distribution_ready: false`)
- SHA-256: `4e78eb4c6fe939e7aec49f8d8fd42fb67d1f4ffa6cfd7227aaef3557fc1ba5ef`

## 驗收紀錄表

| 項目 | 結果 |
|---|---|
| 主機 macOS 版本與晶片 | macOS 27.3.1 (Build 26C91), Apple M5 Pro (arm64) |
| 客體 macOS 版本 | macOS 27.3.1 (Build 26C91), arm64 (UTM 5.0.9-2 Apple Virtualization) |
| ZIP SHA-256 與建置輸出一致 | ☑ `4e78eb4c6fe939e7aec49f8d8fd42fb67d1f4ffa6cfd7227aaef3557fc1ba5ef` |
| 隔離標籤確實貼上（`xattr -p` 有輸出） | ☑ `0083;6b321956;Safari;AB2E7658-A253-44C3-AF8A-F667864307DF` |
| Gatekeeper 阻擋訊息（逐字） | 標題：`未打開「Document Converter」`；內文：`Apple 無法驗證「Document Converter」是否為惡意軟體，它可能會損害你的 Mac 或危害你的隱私權。`；按鈕：`完成` / `丟到垃圾桶` |
| 經系統設定放行後可啟動 | ☑ 於「系統設定 → 隱私權與安全性 → 安全性」點「強制打開」（macOS 27.3.1 繁中按鈕文案）並輸入密碼後，自動於 Safari 開啟 `http://127.0.0.1`（文件轉換工作台・僅限本機使用） |
| `--diagnostics` 的 `forbidden_loaded` 為空 | ☑ `[]`（完整輸出見下方） |
| `office-ocr`：`.docx` 轉檔成功 | ☑ 產出 `sample-text.md`（92 bytes） |
| `office-ocr`：掃描 PDF 以 macOS OCR 辨識出文字 | ☑ 產出 `sample-scanned.md`（46 bytes，吻合合成測試字串長度；未另行截圖開檔內文） |
| `office-ocr`：圖片以 macOS OCR 辨識出文字 | ☑ 產出 `sample-ocr.md`（47 bytes，吻合合成測試字串長度；未另行截圖開檔內文） |
| `office-ocr`：文字層 PDF 轉檔成功 | ☑ 產出 `sample-text-layer.md`（71 bytes） |
| `pdf`：文字層 PDF 轉檔成功 | N/A（本次僅驗證 `office-ocr` 候選包） |
| `pdf`：掃描 PDF 回報無文字層 | N/A（本次僅驗證 `office-ocr` 候選包） |
| `pdf`：`.docx` 被拒絕 | N/A（本次僅驗證 `office-ocr` 候選包） |
| 客體系統無 Homebrew／uv 的 Python | ☑ `which -a python3 python3.12` 僅回傳 `/usr/bin/python3`（macOS stub） |

## Frozen application `--diagnostics`

Executed inside the clean VM against the extracted app bundle:

```sh
~/Downloads/Doc*/Doc*.app/Contents/MacOS/Doc* --diagnostics
```

```json
{
  "profile": "office-ocr",
  "inputs": [
    ".docx",
    ".jpeg",
    ".jpg",
    ".markdown",
    ".md",
    ".pdf",
    ".png",
    ".pptx",
    ".txt",
    ".webp",
    ".xlsx"
  ],
  "outputs": [
    "html",
    "json",
    "md",
    "txt"
  ],
  "frozen": true,
  "python": "3.12.13 (main, Jun 23 2026, 15:44:24) [Clang 22.1.3 ]",
  "paths": [
    "/Users/cowcow/Downloads/Document-Converter-macos-arm64-office-ocr-local-candidate/Document Converter.app/Contents/Frameworks/base_library.zip",
    "/Users/cowcow/Downloads/Document-Converter-macos-arm64-office-ocr-local-candidate/Document Converter.app/Contents/Frameworks/python3.12/lib-dynload",
    "/Users/cowcow/Downloads/Document-Converter-macos-arm64-office-ocr-local-candidate/Document Converter.app/Contents/Frameworks"
  ],
  "forbidden_loaded": []
}
```

## Notes

- All 4 conversion inputs were synthetic test fixtures (`sample-text.docx`, `sample-ocr.png`, `sample-scanned.pdf`, `sample-text-layer.pdf`), transferred into the clean VM via a temporary LAN HTTP server (which was shut down and removed immediately after verification).
- On macOS 27.3.1 (Traditional Chinese), the System Settings override button under **系統設定 → 隱私權與安全性 → 安全性** is labeled **「強制打開」** (rather than the older「仍要打開」); consider reflecting this wording in end-user install instructions if targeting macOS 27+.
- Per owner decision (2026-10-29), this candidate remains ad-hoc signed (`distribution_ready: false`) and does not disable Gatekeeper or strip quarantine xattrs.
