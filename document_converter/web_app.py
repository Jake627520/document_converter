"""Loopback-only browser interface for local document conversion."""
from __future__ import annotations

import contextvars
import io
import json
import re
import tempfile
import uuid
import zipfile
from pathlib import Path
from threading import Event, Lock
from urllib.parse import quote, unquote

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.responses import HTMLResponse, JSONResponse, Response
from starlette.concurrency import run_in_threadpool

from .models import ConversionResult
from .formats import OFFICE_OCR_SUPPORTED, OFFICE_SUFFIXES, PDF_TEXT_SUPPORTED, SUPPORTED, TEXT_SUPPORTED
from .web_security import (
    ALLOWED_TARGETS,
    CSP_DIRECTIVES,
    DEFAULT_LOCALE,
    MAX_ACTIVE_REQUESTS,
    MAX_FILE_COUNT,
    RequestAdmission,
    RequestBodyCounter,
    RequestBodyTooLarge,
    SECURITY_HEADERS,
    SUPPORTED_LOCALES,
    content_disposition,
    content_length_exceeds_limit,
    host_is_local,
    normalize_locale,
    origin_is_same_local,
    safe_output_stem,
    supported_suffix,
    valid_file_count,
    valid_target,
)
from .writer import plain_text_of, write_result

MAX_REQUEST_BYTES = 25 * 1024 * 1024
MAX_FILE_BYTES = 24 * 1024 * 1024
MAX_WARNINGS_HEADER_CHARS = 6000
WARNINGS_HEADER_PREFIX = "UTF-8''"


def size_limit(limit: int, locale: str = DEFAULT_LOCALE) -> str:
    """State a byte limit in both units a reader may be comparing against.

    The limits are set in mebibytes (1 MiB = 1,048,576 bytes), but Finder on
    macOS reports sizes in decimal megabytes (1 MB = 1,000,000 bytes). Naming
    only one leaves the reader comparing two different numbers: 24 MiB is
    about 25 MB, and a file Finder shows as 25.1 MB is still accepted.
    """
    mib = limit // (1024 * 1024)
    mb = round(limit / 1_000_000)
    if locale == "en":
        return f"{mib} MiB (approx. {mb} MB)"
    elif locale == "zh-CN":
        return f"{mib} MiB（约 {mb} MB）"
    return f"{mib} MiB（約 {mb} MB）"

TEXT_PROFILE = "text-only"
PDF_PROFILE = "pdf-text"
OFFICE_OCR_PROFILE = "office-ocr"
RELEASE_FORMATS = {
    TEXT_PROFILE: TEXT_SUPPORTED,
    PDF_PROFILE: PDF_TEXT_SUPPORTED,
    OFFICE_OCR_PROFILE: OFFICE_OCR_SUPPORTED,
}
# Docling JSON is the engine's own parse of a document, so a release that runs
# no engine cannot offer it at all, and in the pdf release only a PDF produces
# one: Markdown and text files are read directly. Markdown, HTML and plain text
# are available from every release, since the writer renders the last two from
# the Markdown.
RELEASE_TARGETS = {
    TEXT_PROFILE: frozenset({"md", "html", "txt"}),
    PDF_PROFILE: frozenset({"md", "html", "txt", "json"}),
    # Office files and text-layer PDFs are parsed by Docling; recognized text
    # has no Docling document, so OCR output offers no JSON.
    OFFICE_OCR_PROFILE: frozenset({"md", "html", "txt", "json"}),
}
MEDIA_TYPES = {
    "md": "text/markdown; charset=utf-8",
    "html": "text/html; charset=utf-8",
    "json": "application/json; charset=utf-8",
    "txt": "text/plain; charset=utf-8",
}

OUTPUT_NAMES = {"md": "Markdown", "html": "HTML", "txt": "純文字", "json": "Docling JSON"}
OUTPUT_NAMES_BY_LOCALE = {
    "zh-TW": {"md": "Markdown", "html": "HTML", "txt": "純文字", "json": "Docling JSON"},
    "zh-CN": {"md": "Markdown", "html": "HTML", "txt": "纯文本", "json": "Docling JSON"},
    "en": {"md": "Markdown", "html": "HTML", "txt": "Plain Text", "json": "Docling JSON"},
}

TRANSLATIONS: dict[str, dict[str, str]] = {
    "zh-TW": {
        "app_title": "文件轉換工作台",
        "brand_badge": "僅限本機使用",
        "eyebrow": "PRIVATE DOCUMENT WORKSPACE",
        "hero_h1": "讓文件轉換，<br>回到簡單。",
        "hero_p": "在這台電腦上將文件轉成 Markdown 或 HTML。選擇檔案、挑選格式，完成後立即下載。",
        "choose_doc_h2": "選擇文件",
        "choose_doc_hint": "最多 5 個檔案 · 單檔 24 MiB（約 25 MB）",
        "drop_title": "將文件拖放到這裡",
        "drop_p": "或從電腦中選取檔案",
        "choose_btn": "選擇檔案",
        "file_hint": "支援 PDF、Office、圖片、Markdown、文字與其他文件格式。",
        "file_list_aria": "已選擇的文件",
        "out_fmt_h2": "輸出格式",
        "out_fmt_hint": "選擇一種格式",
        "fmt_md_ext": "Markdown",
        "fmt_md_desc": ".md · 適合筆記與知識庫",
        "fmt_html_ext": "HTML",
        "fmt_html_desc": ".html · 可用瀏覽器直接開啟",
        "fmt_txt_ext": "純文字",
        "fmt_txt_desc": ".txt · 只有文字，不含格式",
        "fmt_json_ext": "Docling JSON",
        "fmt_json_desc": ".json · 文件結構，需引擎解析",
        "submit_btn": "開始轉換 →",
        "submitting_btn": "正在本機轉換…",
        "privacy_note": "文件由本機服務處理，轉換後會立即清除暫存檔。<br>引擎或模型的網路行為取決於其安裝與設定。",
        "footer_text": "<strong>支援格式</strong>　PDF、Word、PowerPoint、Excel、HTML、EPUB、Markdown、文字、圖片、CSV、RTF、OpenDocument。",
        "remove_btn": "移除",
        "remove_aria": "移除",
        "preview_heading": "預覽",
        "copy_btn": "複製 Markdown",
        "copied_btn": "已複製",
        "clean_ocr_label": "清理 OCR 雜訊",
        "clean_ocr_hint": "選用；移除重複頁首頁尾與頁碼，並修復斷字與中英間距，不會改預設輸出",
        "obsidian_zip_label": "匯出 Obsidian ZIP",
        "obsidian_zip_hint": "將 Markdown、YAML 前置資料與 assets/<文件>/ 圖片打包成可放入筆記庫的 ZIP",
        "download_obsidian_zip": "下載 Obsidian ZIP",
        "download_selected": "下載此檔",
        "result_select_aria": "選擇要預覽的轉換結果",
        "status_need_file": "請先選擇至少一個文件。",
        "status_single_limit": "單一檔案超過 24 MiB（約 25 MB），請移除或縮小檔案。",
        "status_total_limit": "檔案總量超過 24 MiB（約 25 MB），請減少檔案或分批轉換。",
        "status_processing": "文件正在這台電腦上處理。",
        "status_done": "轉換完成，下載已開始。",
        "note_model_free": "這次用的是不跑模型的 PDF 讀取方式（docling-native）：只取出文字，不還原標題層級、表格與閱讀順序。",
        "note_ocr": "這次的文字是用 macOS 內建的文字辨識（apple-vision）認出來的，並以啟發式規則還原閱讀順序、標題與保守表格；這不是深度學習版面模型，也可能認錯，使用前請核對。",
        "warnings_heading": "轉換警告",
        "coverage_heading": "頁面覆蓋摘要",
        "cancel_btn": "取消轉換",
        "quit_btn": "結束本機服務",
        "lifecycle_note": "關閉此分頁不會停止本機服務。請用「結束本機服務」，或在終端機按 Ctrl-C。",
        "status_cancelled": "轉換已取消。",
        "status_failed": "轉換失敗。請確認文件格式及本機引擎。",
        "mode_h2": "轉換模式",
        "mode_hint": "只影響自動引擎選擇",
        "mode_fast": "快速",
        "mode_balanced": "平衡",
        "mode_high": "高保真",
        "mode_fast_desc": "優先快速抽出文字，適合已有文字層的檔案",
        "mode_balanced_desc": "在速度與結構還原之間取得平衡",
        "mode_high_desc": "優先還原標題、表格與閱讀順序",
        "obsidian_label": "Obsidian / YAML 前置資料",
        "obsidian_hint": "僅 Markdown 可用；在檔案開頭加入來源、模式與覆蓋摘要",
        "inspect_btn": "先檢測檔案",
        "inspect_busy": "正在檢測檔案…",
        "inspect_heading": "檢測結果",
        "inspect_apply": "套用建議模式",
        "inspect_failed": "檢測失敗。請確認檔案格式後再試。",
        "inspect_pages": "頁數",
        "inspect_text_pages": "文字頁",
        "inspect_scanned_pages": "掃描頁",
        "inspect_recommend": "建議模式",
        "inspect_reason_text": "文字檔可直接讀取，快速模式即可。",
        "inspect_reason_text_pdf": "PDF 已有文字層，快速模式通常足夠。",
        "inspect_reason_scanned": "掃描或影像頁需要較完整的辨識與結構還原。",
        "inspect_reason_hybrid": "同時有文字頁與掃描頁，建議使用平衡模式。",
        "inspect_reason_office": "Office 文件適合以平衡模式解析結構。",
        "inspect_reason_image": "圖片需要文字辨識，建議使用平衡或高保真模式。",
        "inspect_reason_unknown": "無法可靠判斷內容，建議先用平衡模式。",
        "inspect_reason_other": "此格式以平衡模式轉換即可。",
        "status_converting": "正在轉換（{n} 個檔案）… {s}s",
        "status_page_progress": "第 {page}／{total} 頁 · {s}s",
        "preview_rendered": "渲染預覽",
        "preview_source": "原始碼",
        "preview_side_by_side": "並排預覽",
        "preview_single_pane": "單欄預覽",
        "preview_original": "原始 PDF",
        "download_again": "再次下載",
        "download_zip_again": "再次下載 ZIP",
        "result_heading": "轉換結果",
    },
    "zh-CN": {
        "app_title": "文件转换工作台",
        "brand_badge": "仅限本地使用",
        "eyebrow": "PRIVATE DOCUMENT WORKSPACE",
        "hero_h1": "让文件转换，<br>回归简单。",
        "hero_p": "在这台电脑上将文件转成 Markdown 或 HTML。选择文件、挑选格式，完成后立即下载。",
        "choose_doc_h2": "选择文件",
        "choose_doc_hint": "最多 5 个文件 · 单文件 24 MiB（约 25 MB）",
        "drop_title": "将文件拖放到这里",
        "drop_p": "或从电脑中选取文件",
        "choose_btn": "选择文件",
        "file_hint": "支持 PDF、Office、图片、Markdown、文本与其他文档格式。",
        "file_list_aria": "已选择的文件",
        "out_fmt_h2": "输出格式",
        "out_fmt_hint": "选择一种格式",
        "fmt_md_ext": "Markdown",
        "fmt_md_desc": ".md · 适合笔记与知识库",
        "fmt_html_ext": "HTML",
        "fmt_html_desc": ".html · 可用浏览器直接打开",
        "fmt_txt_ext": "纯文本",
        "fmt_txt_desc": ".txt · 仅保留文本，无排版",
        "fmt_json_ext": "Docling JSON",
        "fmt_json_desc": ".json · 文档结构，需引擎解析",
        "submit_btn": "开始转换 →",
        "submitting_btn": "正在本地转换…",
        "privacy_note": "文件由本地服务处理，转换后立即清理临时文件。<br>引擎或模型的网络行为取决于其安装与配置。",
        "footer_text": "<strong>支持格式</strong>　PDF、Word、PowerPoint、Excel、HTML、EPUB、Markdown、文本、图片、CSV、RTF、OpenDocument。",
        "remove_btn": "移除",
        "remove_aria": "移除",
        "preview_heading": "预览",
        "copy_btn": "复制 Markdown",
        "copied_btn": "已复制",
        "clean_ocr_label": "清理 OCR 噪声",
        "clean_ocr_hint": "可选；移除重复页眉页脚与页码，并修复断字与中英间距，不会改默认输出",
        "obsidian_zip_label": "导出 Obsidian ZIP",
        "obsidian_zip_hint": "将 Markdown、YAML 前置数据与 assets/<文档>/ 图片打包成可放入笔记库的 ZIP",
        "download_obsidian_zip": "下载 Obsidian ZIP",
        "download_selected": "下载此文件",
        "result_select_aria": "选择要预览的转换结果",
        "status_need_file": "请先选择至少一个文件。",
        "status_single_limit": "单文件超过 24 MiB（约 25 MB），请移除或缩小文件。",
        "status_total_limit": "文件总量超过 24 MiB（约 25 MB），请减少文件或分批转换。",
        "status_processing": "文件正在这台电脑上处理。",
        "status_done": "转换完成，下载已开始。",
        "note_model_free": "这次使用的是不运行模型的 PDF 读取方式（docling-native）：只提取文本，不还原标题层级、表格和阅读顺序。",
        "note_ocr": "这次的文字是用 macOS 自带的文字识别（apple-vision）识别出来的，并以启发式规则还原阅读顺序、标题和保守表格；这不是深度学习版面模型，也可能识别错误，使用前请核对。",
        "warnings_heading": "转换警告",
        "coverage_heading": "页面覆盖摘要",
        "cancel_btn": "取消转换",
        "quit_btn": "结束本地服务",
        "lifecycle_note": "关闭此标签页不会停止本地服务。请使用“结束本地服务”，或在终端按 Ctrl-C。",
        "status_cancelled": "转换已取消。",
        "status_failed": "转换失败。请检查文件格式及本地引擎。",
        "mode_h2": "转换模式",
        "mode_hint": "只影响自动引擎选择",
        "mode_fast": "快速",
        "mode_balanced": "平衡",
        "mode_high": "高保真",
        "mode_fast_desc": "优先快速提取文本，适合已有文本层的文件",
        "mode_balanced_desc": "在速度与结构还原之间取得平衡",
        "mode_high_desc": "优先还原标题、表格和阅读顺序",
        "obsidian_label": "Obsidian / YAML 前置数据",
        "obsidian_hint": "仅 Markdown 可用；在文件开头加入来源、模式与覆盖摘要",
        "inspect_btn": "先检测文件",
        "inspect_busy": "正在检测文件…",
        "inspect_heading": "检测结果",
        "inspect_apply": "应用建议模式",
        "inspect_failed": "检测失败。请确认文件格式后再试。",
        "inspect_pages": "页数",
        "inspect_text_pages": "文本页",
        "inspect_scanned_pages": "扫描页",
        "inspect_recommend": "建议模式",
        "inspect_reason_text": "文本文件可直接读取，快速模式即可。",
        "inspect_reason_text_pdf": "PDF 已有文本层，快速模式通常足够。",
        "inspect_reason_scanned": "扫描或图像页需要更完整的识别与结构还原。",
        "inspect_reason_hybrid": "同时有文本页与扫描页，建议使用平衡模式。",
        "inspect_reason_office": "Office 文件适合以平衡模式解析结构。",
        "inspect_reason_image": "图片需要文字识别，建议使用平衡或高保真模式。",
        "inspect_reason_unknown": "无法可靠判断内容，建议先用平衡模式。",
        "inspect_reason_other": "此格式以平衡模式转换即可。",
        "status_converting": "正在转换（{n} 个文件）… {s}s",
        "status_page_progress": "第 {page}／{total} 页 · {s}s",
        "preview_rendered": "渲染预览",
        "preview_source": "原始码",
        "preview_side_by_side": "并排预览",
        "preview_single_pane": "单栏预览",
        "preview_original": "原始 PDF",
        "download_again": "再次下载",
        "download_zip_again": "再次下载 ZIP",
        "result_heading": "转换结果",
    },
    "en": {
        "app_title": "Document Converter Workbench",
        "brand_badge": "Local Only",
        "eyebrow": "PRIVATE DOCUMENT WORKSPACE",
        "hero_h1": "Simple, private<br>document conversion.",
        "hero_p": "Convert documents to Markdown or HTML right on this computer. Select files, choose a format, and download immediately.",
        "choose_doc_h2": "Select Documents",
        "choose_doc_hint": "Up to 5 files · 24 MiB each (approx. 25 MB)",
        "drop_title": "Drop documents here",
        "drop_p": "or choose files from your computer",
        "choose_btn": "Choose Files",
        "file_hint": "Supports PDF, Office, images, Markdown, text, and other document formats.",
        "file_list_aria": "Selected documents",
        "out_fmt_h2": "Output Format",
        "out_fmt_hint": "Choose one format",
        "fmt_md_ext": "Markdown",
        "fmt_md_desc": ".md · Best for notes and knowledge bases",
        "fmt_html_ext": "HTML",
        "fmt_html_desc": ".html · Viewable directly in any browser",
        "fmt_txt_ext": "Plain Text",
        "fmt_txt_desc": ".txt · Unformatted text only",
        "fmt_json_ext": "Docling JSON",
        "fmt_json_desc": ".json · Document structure, requires parser engine",
        "submit_btn": "Convert Now →",
        "submitting_btn": "Converting locally…",
        "privacy_note": "Documents processed locally; temporary files cleared immediately after conversion.<br>Engine and model network behavior depends on their installation and settings.",
        "footer_text": "<strong>Supported formats:</strong> PDF, Word, PowerPoint, Excel, HTML, EPUB, Markdown, Text, Images, CSV, RTF, OpenDocument.",
        "remove_btn": "Remove",
        "remove_aria": "Remove",
        "preview_heading": "Preview",
        "copy_btn": "Copy Markdown",
        "copied_btn": "Copied",
        "clean_ocr_label": "Clean OCR noise",
        "clean_ocr_hint": "Optional; remove repeated headers, footers, and page numbers, and repair hyphenation and CJK spacing. Default output stays unchanged.",
        "obsidian_zip_label": "Export Obsidian ZIP",
        "obsidian_zip_hint": "Bundle Markdown, YAML frontmatter, and images under assets/<document>/ for a vault-ready ZIP",
        "download_obsidian_zip": "Download Obsidian ZIP",
        "download_selected": "Download this file",
        "result_select_aria": "Select a converted file to preview",
        "status_need_file": "Please select at least one document.",
        "status_single_limit": "Single file exceeds 24 MiB (approx. 25 MB). Please remove or shrink the file.",
        "status_total_limit": "Total size exceeds 24 MiB (approx. 25 MB). Please reduce files or convert in batches.",
        "status_processing": "Processing document locally on this computer.",
        "status_done": "Conversion complete. Download has started.",
        "note_model_free": "This used the model-free PDF reader (docling-native): it extracts the text but does not rebuild heading levels, tables or reading order.",
        "note_ocr": "This text was recognized by macOS's built-in OCR (apple-vision) and rebuilt with heuristic layout reconstruction for reading order, headings, and conservative tables. This is not a deep-learning layout model, and it can be wrong. Check it before relying on it.",
        "warnings_heading": "Conversion warnings",
        "coverage_heading": "Page coverage summary",
        "cancel_btn": "Cancel conversion",
        "quit_btn": "Quit local server",
        "lifecycle_note": "Closing this tab does not stop the local server. Use Quit local server, or press Ctrl-C in the terminal.",
        "status_cancelled": "Conversion cancelled.",
        "status_failed": "Conversion failed. Please verify the document format and local engines.",
        "mode_h2": "Conversion mode",
        "mode_hint": "Affects automatic engine selection only",
        "mode_fast": "Fast",
        "mode_balanced": "Balanced",
        "mode_high": "High fidelity",
        "mode_fast_desc": "Prefer a quick text extract, best for files that already have a text layer",
        "mode_balanced_desc": "Balance conversion speed with heading, table, and reading-order recovery",
        "mode_high_desc": "Prefer recovering headings, tables, and reading order",
        "obsidian_label": "Obsidian / YAML frontmatter",
        "obsidian_hint": "Markdown only; prepend source, mode, and coverage summary",
        "inspect_btn": "Inspect files",
        "inspect_busy": "Inspecting files…",
        "inspect_heading": "Inspection summary",
        "inspect_apply": "Apply recommended mode",
        "inspect_failed": "Inspection failed. Please verify the file format and try again.",
        "inspect_pages": "Pages",
        "inspect_text_pages": "Text pages",
        "inspect_scanned_pages": "Scanned pages",
        "inspect_recommend": "Recommended mode",
        "inspect_reason_text": "Text files can be read directly, so Fast is enough.",
        "inspect_reason_text_pdf": "This PDF already has a text layer, so Fast is usually enough.",
        "inspect_reason_scanned": "Scanned or image-only pages need fuller recognition and structure recovery.",
        "inspect_reason_hybrid": "The file mixes text pages and scanned pages, so Balanced is recommended.",
        "inspect_reason_office": "Office documents are a good fit for Balanced structure parsing.",
        "inspect_reason_image": "Images need text recognition, so Balanced or High fidelity is recommended.",
        "inspect_reason_unknown": "The content could not be classified reliably, so Balanced is recommended.",
        "inspect_reason_other": "Balanced is a reasonable default for this format.",
        "status_converting": "Converting ({n} file(s))… {s}s",
        "status_page_progress": "Page {page}/{total} · {s}s",
        "preview_rendered": "Rendered",
        "preview_source": "Source",
        "preview_side_by_side": "Side-by-side",
        "preview_single_pane": "Single pane",
        "preview_original": "Original PDF",
        "download_again": "Download again",
        "download_zip_again": "Download ZIP again",
        "result_heading": "Conversion result",
    },
}

_RELEASE_PROFILE: str | None = None
_SHUTDOWN_CALLBACK = None
_JOBS: dict[str, Event] = {}
_JOBS_LOCK = Lock()
ADMISSION_EXEMPT_PATHS = frozenset({"/health", "/cancel", "/quit"})


def _admission_exempt(path: str) -> bool:
    return path in ADMISSION_EXEMPT_PATHS or path.startswith("/status/")


def set_shutdown_callback(callback) -> None:
    global _SHUTDOWN_CALLBACK
    _SHUTDOWN_CALLBACK = callback


def _register_job(job_id: str) -> Event:
    event = Event()
    with _JOBS_LOCK:
        _JOBS[job_id] = event
    from .conversion_control import init_progress

    init_progress(job_id, stage="queued")
    return event


def _cancel_job(job_id: str) -> bool:
    with _JOBS_LOCK:
        event = _JOBS.get(job_id)
    if event is None:
        return False
    event.set()
    return True


def _drop_job(job_id: str) -> None:
    with _JOBS_LOCK:
        _JOBS.pop(job_id, None)
    from .conversion_control import clear_progress

    clear_progress(job_id)


def _form_flag(value: str | None) -> bool:
    return str(value or "").strip().lower() in {"1", "true", "on", "yes"}


_MODE_RANK = {"fast": 0, "balanced": 1, "high-fidelity": 2}
_REASON_KEYS = {
    "text": "inspect_reason_text",
    "text_pdf": "inspect_reason_text_pdf",
    "scanned": "inspect_reason_scanned",
    "hybrid": "inspect_reason_hybrid",
    "office": "inspect_reason_office",
    "image": "inspect_reason_image",
    "unknown": "inspect_reason_unknown",
    "other": "inspect_reason_other",
}


def _localized_reason(reason_code: str, locale: str) -> str:
    table = TRANSLATIONS.get(locale, TRANSLATIONS[DEFAULT_LOCALE])
    return table.get(_REASON_KEYS.get(reason_code, "inspect_reason_other"), reason_code)


def _recommend_mode(suffix: str, classification: str) -> tuple[str, str]:
    if suffix in TEXT_SUPPORTED:
        return "fast", "text"
    if suffix == ".pdf":
        if classification == "text_based":
            return "fast", "text_pdf"
        if classification == "scanned":
            return "high-fidelity", "scanned"
        if classification == "hybrid":
            return "balanced", "hybrid"
        return "balanced", "unknown"
    if suffix in OFFICE_SUFFIXES or suffix in {".doc", ".ppt", ".xls", ".odt", ".ods", ".odp", ".rtf"}:
        return "balanced", "office"
    if suffix in {".png", ".jpg", ".jpeg", ".webp"}:
        return "balanced", "image"
    return "balanced", "other"


def _pdf_page_breakdown(path: Path) -> dict:
    """Inspect a PDF without importing detector in frozen release profiles."""
    summary = {
        "page_count": 0,
        "text_pages": 0,
        "scanned_pages": 0,
        "classification": "unknown",
    }
    if _RELEASE_PROFILE is None:
        try:
            from .detector import inspect_pdf

            profile = inspect_pdf(path)
            details = dict(profile.details or {})
            scanned = list(details.get("scanned_pages") or [])
            ocr_pages = list(details.get("ocr_pages") or [])
            page_classes = details.get("page_classifications") or {}
            text_pages = 0
            if isinstance(page_classes, dict) and page_classes:
                text_pages = sum(1 for value in page_classes.values() if value == "text_based")
                if not scanned:
                    scanned = [int(number) for number, value in page_classes.items() if value == "scanned"]
            elif profile.classification == "text_based":
                text_pages = profile.page_count
            elif profile.classification == "scanned":
                scanned = list(range(1, profile.page_count + 1))
            summary.update(
                {
                    "page_count": int(profile.page_count or 0),
                    "text_pages": int(text_pages),
                    "scanned_pages": len(scanned or ocr_pages),
                    "classification": profile.classification,
                }
            )
            return summary
        except Exception:
            pass
    try:
        from .pdf.page_analyzer import analyze_pdf_pages

        pages = analyze_pdf_pages(path)
        if pages:
            text_pages = sum(1 for page in pages if page.classification == "text_based")
            scanned_pages = sum(1 for page in pages if page.classification == "scanned" or page.needs_ocr)
            classes = {page.classification for page in pages}
            if "hybrid" in classes or (text_pages and scanned_pages):
                classification = "hybrid"
            elif scanned_pages and not text_pages:
                classification = "scanned"
            elif text_pages:
                classification = "text_based"
            else:
                classification = "unknown"
            summary.update(
                {
                    "page_count": len(pages),
                    "text_pages": text_pages,
                    "scanned_pages": scanned_pages,
                    "classification": classification,
                }
            )
            return summary
    except Exception:
        pass
    return summary


def inspect_document(path: Path, original_name: str, locale: str = DEFAULT_LOCALE) -> dict:
    """Return a lightweight per-file inspection summary for the workbench."""
    suffix = path.suffix.lower()
    classification = "non-pdf"
    page_count = None
    text_pages = None
    scanned_pages = None
    if suffix == ".pdf":
        pdf = _pdf_page_breakdown(path)
        classification = str(pdf.get("classification") or "unknown")
        page_count = int(pdf.get("page_count") or 0)
        text_pages = int(pdf.get("text_pages") or 0)
        scanned_pages = int(pdf.get("scanned_pages") or 0)
    recommended_mode, reason_code = _recommend_mode(suffix, classification)
    return {
        "filename": original_name,
        "format": suffix.lstrip(".") or "unknown",
        "suffix": suffix,
        "page_count": page_count,
        "text_pages": text_pages,
        "scanned_pages": scanned_pages,
        "classification": classification,
        "recommended_mode": recommended_mode,
        "reason_code": reason_code,
        "reason": _localized_reason(reason_code, locale),
    }


def _strongest_mode(modes: list[str]) -> str:
    chosen = "fast"
    for mode in modes:
        if _MODE_RANK.get(mode, 1) > _MODE_RANK.get(chosen, 0):
            chosen = mode if mode in _MODE_RANK else "balanced"
    return chosen if modes else "balanced"


def configure_text_release():
    """Permanently restrict this process to the reviewed text-only release."""
    _configure_release(TEXT_PROFILE)


def configure_pdf_release():
    """Permanently restrict this process to the reviewed PDF-and-text release.

    PDF conversion uses the model-free reader only, so the process never loads a
    deep-learning runtime and never downloads model weights.
    """
    _configure_release(PDF_PROFILE)


def configure_office_ocr_release():
    """Permanently restrict this process to the reviewed Office-and-OCR release.

    Office files go through Docling's readers, PDFs with a text layer through
    the model-free reader, and scans and images through the OCR macOS ships.
    The process loads no deep-learning runtime and downloads no model.
    """
    _configure_release(OFFICE_OCR_PROFILE)


def _configure_release(profile: str):
    global _RELEASE_PROFILE
    if _RELEASE_PROFILE is not None and _RELEASE_PROFILE != profile:
        raise RuntimeError(f"This process is already configured as the {_RELEASE_PROFILE} release")
    _RELEASE_PROFILE = profile


def release_profile() -> str | None:
    return _RELEASE_PROFILE


def release_targets() -> frozenset[str] | None:
    """Output formats this release can produce, or None outside a release."""
    if _RELEASE_PROFILE is None:
        return None
    return RELEASE_TARGETS[_RELEASE_PROFILE]


def release_formats() -> frozenset[str] | None:
    """Input suffixes the configured release accepts, or None outside a release."""
    if _RELEASE_PROFILE is None:
        return None
    return RELEASE_FORMATS[_RELEASE_PROFILE]


def _convert_text(path):
    """UTF-8-only path used by text/pdf release profiles.

    Read here rather than through TextDirectEngine: importing anything under
    document_converter.engines runs the package's __init__, which loads every
    adapter, and the text release forbids that package outright. convert_upload's
    failure handler answers a UnicodeDecodeError by naming Big5, GBK and UTF-16.
    """
    content = path.read_text(encoding="utf-8")
    return ConversionResult(source=path, engine="text_direct", markdown=content, text=plain_text_of(content, path.suffix))


def convert_one(path, engine_name, image_mode):
    """Use the same writer while keeping optional engines out of text releases."""
    from .conversion_control import _deadline, conversion_scope, current_mode
    from .coverage import attach_coverage_summary

    def _run():
        result = _convert_one_unchecked(path, engine_name, image_mode)
        try:
            return attach_coverage_summary(path, result)
        except Exception:
            return result

    if _deadline.get() is None:
        with conversion_scope(mode=current_mode()):
            return _run()
    return _run()


def _convert_one_unchecked(path, engine_name, image_mode):
    if _RELEASE_PROFILE == TEXT_PROFILE:
        if path.suffix.lower() not in TEXT_SUPPORTED:
            raise ValueError("The text release accepts Markdown and UTF-8 text only")
        return _convert_text(path)
    if _RELEASE_PROFILE == PDF_PROFILE:
        suffix = path.suffix.lower()
        if suffix not in PDF_TEXT_SUPPORTED:
            raise ValueError("This release accepts PDF, Markdown and UTF-8 text only")
        if suffix != ".pdf":
            return _convert_text(path)
        # Imported here so the text-only release never reaches engine code.
        from .engine_watchdog import convert_with_watchdog
        from .engines.docling_native_engine import DoclingNativePdfEngine
        return convert_with_watchdog(DoclingNativePdfEngine(), path, "none")
    if _RELEASE_PROFILE == OFFICE_OCR_PROFILE:
        suffix = path.suffix.lower()
        if suffix not in OFFICE_OCR_SUPPORTED:
            raise ValueError("This release accepts Office, PDF, image, Markdown and UTF-8 text files only")
        if suffix in TEXT_SUPPORTED:
            return _convert_text(path)
        if suffix in OFFICE_SUFFIXES:
            from .engine_watchdog import convert_with_watchdog
            from .engines.docling_office_engine import DoclingOfficeEngine
            return convert_with_watchdog(DoclingOfficeEngine(), path, "none")
        if suffix == ".pdf":
            from .engines.apple_vision_engine import AppleVisionOcrEngine
            from .engines.docling_native_engine import DoclingNativePdfEngine
            from .pdf.hybrid_coverage import convert_office_ocr_pdf
            return convert_office_ocr_pdf(
                path,
                native_engine=DoclingNativePdfEngine(),
                ocr_engine=AppleVisionOcrEngine(),
            )
        from .engine_watchdog import convert_with_watchdog
        from .engines.apple_vision_engine import AppleVisionOcrEngine
        return convert_with_watchdog(AppleVisionOcrEngine(), path, "none")
    from .pipeline import convert_one as pipeline_convert_one
    return pipeline_convert_one(path, engine_name, image_mode)


def encode_warnings_header(warnings: list[str]) -> str:
    """Encode conversion warnings for an HTTP header without dropping Unicode.

    Header values must be latin-1, so the JSON payload is percent-encoded after
    an RFC 5987-style UTF-8 prefix. The workbench decodes this and renders each
    warning as text, never as HTML.
    """
    cleaned = [str(item).replace("\r", " ").replace("\n", " ").strip() for item in warnings]
    cleaned = [item for item in cleaned if item]
    payload = json.dumps(cleaned, ensure_ascii=False, separators=(",", ":"))
    encoded = WARNINGS_HEADER_PREFIX + quote(payload, safe="")
    if len(encoded) <= MAX_WARNINGS_HEADER_CHARS:
        return encoded
    truncated = cleaned[: max(1, len(cleaned) // 2)]
    truncated.append("Additional conversion warnings were omitted because the header was too long.")
    payload = json.dumps(truncated, ensure_ascii=False, separators=(",", ":"))
    return WARNINGS_HEADER_PREFIX + quote(payload, safe="")


def decode_warnings_header(value: str | None) -> list[str]:
    """Decode ``X-Conversion-Warnings``; invalid values yield no warnings."""
    if not value:
        return []
    raw = value[len(WARNINGS_HEADER_PREFIX) :] if value.startswith(WARNINGS_HEADER_PREFIX) else value
    try:
        parsed = json.loads(unquote(raw))
    except Exception:
        return []
    if not isinstance(parsed, list):
        return []
    return [str(item) for item in parsed if str(item).strip()]


def _engine_tokens(engine_name: str | None) -> set[str]:
    return {part.strip() for part in str(engine_name or "").split(",") if part.strip()}


def _request_locale(request: Request, form_lang: str | None = None) -> str:
    """Determine client locale from form field, query parameter, or Accept-Language header."""
    if form_lang and form_lang in SUPPORTED_LOCALES:
        return form_lang
    query_lang = request.query_params.get("lang") if hasattr(request, "query_params") else None
    if query_lang:
        return normalize_locale(query_lang)
    accept = request.headers.get("accept-language")
    if accept:
        return normalize_locale(accept)
    return DEFAULT_LOCALE


class LocalRequestBoundary:
    """Restrict local requests, active work, complete ASGI body size, and enforce CSP."""

    def __init__(self, app):
        self.app = app
        self.admission = RequestAdmission(MAX_ACTIVE_REQUESTS)

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        async def secure_send(message):
            if message["type"] == "http.response.start":
                raw_headers = list(message.get("headers", []))
                existing = {k.lower() for k, _ in raw_headers}
                for k, v in SECURITY_HEADERS.items():
                    key_bytes = k.lower().encode("latin-1")
                    if key_bytes not in existing:
                        raw_headers.append((key_bytes, v.encode("latin-1")))
                message["headers"] = raw_headers
            await send(message)

        headers = dict(scope.get("headers", []))
        accept = headers.get(b"accept-language", b"").decode("latin-1")
        req_locale = normalize_locale(accept) if accept else DEFAULT_LOCALE
        if not host_is_local(headers.get(b"host")):
            msg = (
                "Please open using http://127.0.0.1 or http://localhost; this service only accepts local connections."
                if req_locale == "en"
                else (
                    "请使用 http://127.0.0.1 或 http://localhost 打开；本服务仅接受本地连接。"
                    if req_locale == "zh-CN"
                    else "請用 http://127.0.0.1 或 http://localhost 開啟；本服務只接受本機連線。"
                )
            )
            await self._error(send, 400, msg.encode())
            return
        if scope.get("method") == "POST":
            fetch_site = headers.get(b"sec-fetch-site", b"").decode("latin-1").lower()
            if fetch_site == "cross-site":
                msg = (
                    "Cross-site requests are not accepted."
                    if req_locale == "en"
                    else ("不接受跨站请求。" if req_locale == "zh-CN" else "不接受跨站請求。")
                )
                await self._error(send, 403, msg.encode())
                return
            origin = headers.get(b"origin")
            if origin and not origin_is_same_local(origin, headers.get(b"host")):
                msg = (
                    "Cross-origin requests are not accepted."
                    if req_locale == "en"
                    else ("不接受跨来源请求。" if req_locale == "zh-CN" else "不接受跨來源請求。")
                )
                await self._error(send, 403, msg.encode())
                return
        path = scope.get("path") or ""
        exempt = _admission_exempt(path)
        if not exempt and not self.admission.try_enter():
            msg = (
                "Local converter is busy, please try again later."
                if req_locale == "en"
                else ("本地转换器忙碌中，请稍后再试。" if req_locale == "zh-CN" else "本機轉換器忙碌中，請稍後再試。")
            )
            await self._error(send, 429, msg.encode())
            return
        try:
            oversize_body = (
                f"Total upload request must not exceed {size_limit(MAX_REQUEST_BYTES, req_locale)}. Please reduce file count or convert in batches."
                if req_locale == "en"
                else (
                    f"整个上传请求不得超过 {size_limit(MAX_REQUEST_BYTES, req_locale)}。请减少文件数量或分批转换。"
                    if req_locale == "zh-CN"
                    else f"整個上傳請求不得超過 {size_limit(MAX_REQUEST_BYTES, req_locale)}。請減少檔案數量或分批轉換。"
                )
            ).encode()
            if content_length_exceeds_limit(headers.get(b"content-length"), MAX_REQUEST_BYTES):
                await self._error(send, 413, oversize_body)
                return
            counter = RequestBodyCounter(MAX_REQUEST_BYTES)
            exceeded = False
            sent_oversize = False
            app_started_response = False

            async def limited_receive():
                nonlocal exceeded
                if exceeded:
                    return {"type": "http.disconnect"}
                message = await receive()
                if message["type"] == "http.request":
                    try:
                        counter.account(len(message.get("body", b"")))
                    except RequestBodyTooLarge:
                        # Raising into Starlette's multipart parser is turned
                        # into HTTP 400, so stop the body and emit 413 below.
                        exceeded = True
                        return {"type": "http.disconnect"}
                return message

            async def bounded_send(message):
                nonlocal sent_oversize, app_started_response
                if exceeded:
                    if not sent_oversize:
                        sent_oversize = True
                        await self._error(send, 413, oversize_body)
                    return
                if message["type"] == "http.response.start":
                    app_started_response = True
                await secure_send(message)

            try:
                await self.app(scope, limited_receive, bounded_send)
            except RequestBodyTooLarge:
                exceeded = True
            except Exception:
                if not exceeded:
                    raise
            if exceeded and not sent_oversize and not app_started_response:
                await self._error(send, 413, oversize_body)
        finally:
            if not exempt:
                self.admission.leave()

    @staticmethod
    async def _error(send, status: int, body: bytes):
        headers = [
            (b"content-type", b"text/plain; charset=utf-8"),
            (b"content-length", str(len(body)).encode()),
            (b"content-security-policy", CSP_DIRECTIVES.encode()),
            (b"x-content-type-options", b"nosniff"),
            (b"x-frame-options", b"DENY"),
            (b"referrer-policy", b"no-referrer"),
        ]
        await send({"type": "http.response.start", "status": status, "headers": headers})
        await send({"type": "http.response.body", "body": body})


app = FastAPI(title="Document Converter", docs_url=None, redoc_url=None)


@app.exception_handler(RequestValidationError)
async def _explain_invalid_request(request: Request, exc: RequestValidationError):
    """Answer a malformed request in the client's language, not with its own schema."""
    loc = _request_locale(request)
    missing_file = any(tuple(error.get("loc", ()))[-1:] == ("files",) for error in exc.errors())
    if loc == "en":
        detail = (
            f"Please select 1 to {MAX_FILE_COUNT} files." if missing_file
            else "Invalid request format. Please refresh the page and try again."
        )
    elif loc == "zh-CN":
        detail = (
            f"请先选择 1 到 {MAX_FILE_COUNT} 个文件。" if missing_file
            else "请求格式不正确。请刷新页面后重试。"
        )
    else:
        detail = (
            f"請先選擇 1 到 {MAX_FILE_COUNT} 個檔案。" if missing_file
            else "請求格式不正確。請重新整理頁面後再試一次。"
        )
    return JSONResponse(status_code=400, content={"detail": detail})


app.add_middleware(LocalRequestBoundary)


@app.get("/", response_class=HTMLResponse)
async def index(request: Request, lang: str | None = None):
    client_locale = normalize_locale(lang) if lang is not None else _request_locale(request)
    if _RELEASE_PROFILE == TEXT_PROFILE:
        return HTMLResponse(text_release_page(client_locale))
    if _RELEASE_PROFILE == PDF_PROFILE:
        return HTMLResponse(pdf_release_page(client_locale))
    if _RELEASE_PROFILE == OFFICE_OCR_PROFILE:
        return HTMLResponse(office_ocr_release_page(client_locale))
    return HTMLResponse(base_page(client_locale))


@app.get("/health")
async def health():
    from .web_security import MAX_ACTIVE_REQUESTS

    return JSONResponse(
        {
            "ok": True,
            "release": release_profile(),
            "max_active_requests": MAX_ACTIVE_REQUESTS,
        }
    )


@app.post("/cancel")
async def cancel_conversion(job_id: str = Form(...)):
    cancelled = _cancel_job(job_id)
    return JSONResponse({"cancelled": cancelled, "job_id": job_id})


@app.get("/status/{job_id}")
async def conversion_status(job_id: str):
    from .conversion_control import get_progress, valid_progress_job_id

    if not valid_progress_job_id(job_id):
        raise HTTPException(404, "Unknown conversion job.")
    snapshot = get_progress(job_id)
    if snapshot is None:
        raise HTTPException(404, "Unknown conversion job.")
    return JSONResponse(snapshot)


@app.post("/quit")
async def quit_server():
    callback = _SHUTDOWN_CALLBACK
    if callback is not None:
        callback()
    return JSONResponse({"status": "stopping"})


@app.post("/convert")
async def convert_upload(
    request: Request,
    target: str = Form(...),
    files: list[UploadFile] = File(...),
    lang: str | None = Form(None),
    job_id: str | None = Form(None),
    mode: str = Form("balanced"),
    obsidian: str | None = Form(None),
    frontmatter: str | None = Form(None),
    clean_ocr: str | None = Form(None),
    obsidian_zip: str | None = Form(None),
):
    locale = _request_locale(request, lang)
    permitted = release_targets() or ALLOWED_TARGETS
    names_map = OUTPUT_NAMES_BY_LOCALE.get(locale, OUTPUT_NAMES)
    sep = ", " if locale == "en" else "、"
    offered = sep.join(names_map[item] for item in sorted(permitted))
    if not valid_target(target):
        if locale == "en":
            raise HTTPException(400, f"Please choose an output format: {offered}.")
        elif locale == "zh-CN":
            raise HTTPException(400, f"请选择一种输出格式：{offered}。")
        raise HTTPException(400, f"請選擇一種輸出格式：{offered}。")
    if target not in permitted:
        if locale == "en":
            raise HTTPException(400, f"This release does not offer this output format. Available: {offered}.")
        elif locale == "zh-CN":
            raise HTTPException(400, f"此版本不提供这种输出格式。可用的输出：{offered}。")
        raise HTTPException(400, f"此版本不提供這種輸出格式。可用的輸出：{offered}。")
    if not valid_file_count(len(files)):
        if locale == "en":
            raise HTTPException(400, f"Please select 1 to {MAX_FILE_COUNT} files.")
        elif locale == "zh-CN":
            raise HTTPException(400, f"一次请选择 1 到 {MAX_FILE_COUNT} 个文件。")
        raise HTTPException(400, f"一次請選擇 1 到 {MAX_FILE_COUNT} 個檔案。")

    selected_mode = mode if mode in {"fast", "balanced", "high-fidelity"} else "balanced"
    want_obsidian_zip = _form_flag(obsidian_zip)
    want_frontmatter = (target == "md" or want_obsidian_zip) and (
        _form_flag(obsidian) or _form_flag(frontmatter) or want_obsidian_zip
    )
    want_clean_ocr = _form_flag(clean_ocr)
    if want_obsidian_zip:
        target = "md"
    job_id = (job_id or request.headers.get("x-conversion-job") or uuid.uuid4().hex).strip()
    cancel_event = _register_job(job_id)
    coverage_summaries: list[dict] = []
    try:
        return await _convert_upload_body(
            request,
            target,
            files,
            locale,
            produced_job=(
                job_id,
                cancel_event,
                coverage_summaries,
                selected_mode,
                want_frontmatter,
                want_clean_ocr,
                want_obsidian_zip,
            ),
        )
    finally:
        _drop_job(job_id)


async def _convert_upload_body(request, target, files, locale, produced_job):
    job_id, cancel_event, coverage_summaries, selected_mode, want_frontmatter, want_clean_ocr, want_obsidian_zip = produced_job
    with tempfile.TemporaryDirectory(prefix="document-converter-") as temp_root:
        root = Path(temp_root)
        produced: list[tuple[str, bytes]] = []
        obsidian_entries: list[tuple[str, bytes]] = []
        used_slugs: set[str] = set()
        image_mode = "referenced" if want_obsidian_zip else "none"
        # Codes, not text: the page shows each in the reader's language.
        notes: set[str] = set()
        warnings: list[str] = []
        from .conversion_control import display_filename, update_progress

        total_files = len(files)
        for file_index, upload in enumerate(files, start=1):
            if cancel_event.is_set() or await request.is_disconnected():
                raise HTTPException(409, _cancelled_message(locale))
            original_name = upload.filename or "document"
            update_progress(
                job_id,
                stage="converting",
                file_index=file_index,
                total_files=total_files,
                filename=display_filename(original_name),
                current_page=0,
                total_pages=0,
            )
            suffix = supported_suffix(original_name)
            allowed = release_formats()
            if suffix is None or (allowed is not None and suffix not in allowed):
                raise HTTPException(400, _unsupported_input(suffix or Path(original_name).suffix.lower(), locale))
            content = await upload.read(MAX_FILE_BYTES + 1)
            if len(content) > MAX_FILE_BYTES:
                if locale == "en":
                    raise HTTPException(413, f"Single file must not exceed {size_limit(MAX_FILE_BYTES, locale)}. Please reduce file size or convert in batches.")
                elif locale == "zh-CN":
                    raise HTTPException(413, f"单文件不得超过 {size_limit(MAX_FILE_BYTES, locale)}。请缩小文件或分批转换。")
                raise HTTPException(413, f"單一檔案不得超過 {size_limit(MAX_FILE_BYTES, locale)}。請縮小檔案或分批轉換。")
            safe_input = root / f"input-{uuid.uuid4().hex}{suffix}"
            safe_input.write_bytes(content)
            try:
                from .conversion_control import conversion_scope

                def _convert_in_worker(
                    path=safe_input,
                    event=cancel_event,
                    chosen_mode=selected_mode,
                    current_job=job_id,
                    chosen_images=image_mode,
                ):
                    with conversion_scope(cancel_event=event, mode=chosen_mode, job_id=current_job):
                        return convert_one(path, "auto", chosen_images)

                result: ConversionResult = await run_in_threadpool(
                    contextvars.copy_context().run, _convert_in_worker
                )
                if cancel_event.is_set():
                    raise HTTPException(409, _cancelled_message(locale))
                _reject_text_free_result(result, locale)
                output_dir = root / f"output-{uuid.uuid4().hex}"
                write_result(
                    result,
                    output_dir,
                    [target],
                    source_name=f"{safe_output_stem(original_name)}{suffix}",
                    frontmatter=want_frontmatter,
                    obsidian=want_frontmatter,
                    mode=selected_mode,
                    clean_ocr=want_clean_ocr,
                    image_mode=image_mode,
                )
                output_path = output_dir / f"{safe_input.stem}.{target}"
                if not output_path.is_file():
                    raise HTTPException(422, _unavailable_target(target, result, locale))
                produced.append((safe_output_stem(original_name), output_path.read_bytes()))
                if want_obsidian_zip:
                    from .obsidian_export import (
                        collect_safe_assets,
                        collision_safe_stem,
                        rewrite_markdown_assets,
                    )

                    slug = collision_safe_stem(safe_output_stem(original_name), used_slugs)
                    markdown = output_path.read_text(encoding="utf-8")
                    packed_assets, asset_map = collect_safe_assets(result.assets, slug)
                    markdown = rewrite_markdown_assets(markdown, asset_map)
                    assets_dir = output_dir / f"{safe_input.stem}_assets"
                    if assets_dir.is_dir() and not packed_assets:
                        for asset_path in sorted(assets_dir.rglob("*")):
                            if asset_path.is_file():
                                relative = asset_path.relative_to(assets_dir).as_posix()
                                packed_assets.update(
                                    collect_safe_assets({relative: asset_path.read_bytes()}, slug)[0]
                                )
                    obsidian_entries.append((f"{slug}.md", markdown.encode("utf-8")))
                    obsidian_entries.extend(packed_assets.items())
                engines_used = _engine_tokens(result.engine)
                if "docling-native" in engines_used:
                    notes.add("model-free")
                if "apple-vision" in engines_used:
                    notes.add("ocr")
                summary = (result.metadata or {}).get("coverage_summary")
                if isinstance(summary, dict):
                    coverage_summaries.append(summary)
                prefix = f"{original_name}: " if len(files) > 1 else ""
                for warning in result.warnings:
                    item = f"{prefix}{warning}".strip()
                    if item and item not in warnings:
                        warnings.append(item)
            except HTTPException:
                raise
            except Exception as exc:
                cause = exc if isinstance(exc, UnicodeDecodeError) else getattr(exc, "__cause__", None)
                if isinstance(cause, UnicodeDecodeError) or "not valid UTF-8" in str(exc):
                    if locale == "en":
                        msg = f"'{original_name}' is not a UTF-8 text file. Please resave as UTF-8 in a text editor."
                    elif locale == "zh-CN":
                        msg = f"「{original_name}」不是 UTF-8 编码的文本文件（常见的为 Big5、GBK 或 UTF-16）。请先使用文本编辑器另存为 UTF-8 后再转换。"
                    else:
                        msg = f"「{original_name}」不是 UTF-8 編碼的文字檔（常見的是 Big5、GBK 或 UTF-16）。請先用文字編輯器另存為 UTF-8 再轉換。"
                    raise HTTPException(422, msg) from exc
                missing = _missing_component(exc)
                if missing is not None:
                    raise HTTPException(422, _missing_component_message(original_name, missing, locale)) from exc
                reason = str(exc).replace(str(safe_input), f"「{original_name}」")
                reason = reason.replace(safe_input.name, f"「{original_name}」").replace(str(root), "").strip()
                if locale == "en":
                    detail = "Conversion failed. Please verify the file content and local engines."
                elif locale == "zh-CN":
                    detail = "转换失败。请确认文件内容与本地安装的引擎。"
                else:
                    detail = "轉換失敗。請確認檔案內容與本機已安裝的引擎。"
                raise HTTPException(422, f"{detail} ({reason[:300]})" if reason else detail) from exc
            finally:
                await upload.close()

        if want_obsidian_zip:
            from .obsidian_export import build_obsidian_zip

            body = build_obsidian_zip(obsidian_entries)
            disposition = content_disposition("obsidian-vault", "zip")
            media_type = "application/zip"
        elif len(produced) == 1:
            stem, body = produced[0]
            disposition = content_disposition(stem, target)
            media_type = MEDIA_TYPES[target]
        else:
            archive = io.BytesIO()
            with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as bundle:
                names = _archive_names([stem for stem, _ in produced], target)
                for name, (_, data) in zip(names, produced):
                    safe_name = name.replace("\\", "/").split("/")[-1]
                    if ".." in safe_name or not safe_name:
                        continue
                    bundle.writestr(safe_name, data)
            body = archive.getvalue()
            disposition = content_disposition("converted-documents", "zip")
            media_type = "application/zip"

    headers = {"Content-Disposition": disposition, "X-Content-Type-Options": "nosniff"}
    if notes:
        headers["X-Conversion-Notes"] = ",".join(sorted(notes))
    if warnings:
        headers["X-Conversion-Warnings"] = encode_warnings_header(warnings)
    if coverage_summaries:
        headers["X-Conversion-Coverage"] = encode_warnings_header(
            [json.dumps(item, ensure_ascii=False, separators=(",", ":")) for item in coverage_summaries]
        )
        headers["X-Conversion-Job"] = job_id
    return Response(body, media_type=media_type, headers=headers)


@app.post("/inspect")
async def inspect_upload(
    request: Request,
    files: list[UploadFile] = File(...),
    lang: str | None = Form(None),
):
    locale = _request_locale(request, lang)
    if not valid_file_count(len(files)):
        if locale == "en":
            raise HTTPException(400, f"Please select 1 to {MAX_FILE_COUNT} files.")
        elif locale == "zh-CN":
            raise HTTPException(400, f"一次请选择 1 到 {MAX_FILE_COUNT} 个文件。")
        raise HTTPException(400, f"一次請選擇 1 到 {MAX_FILE_COUNT} 個檔案。")

    reports: list[dict] = []
    with tempfile.TemporaryDirectory(prefix="document-converter-") as temp_root:
        root = Path(temp_root)
        for upload in files:
            original_name = upload.filename or "document"
            suffix = supported_suffix(original_name)
            allowed = release_formats()
            if suffix is None or (allowed is not None and suffix not in allowed):
                await upload.close()
                raise HTTPException(400, _unsupported_input(suffix or Path(original_name).suffix.lower(), locale))
            content = await upload.read(MAX_FILE_BYTES + 1)
            if len(content) > MAX_FILE_BYTES:
                await upload.close()
                if locale == "en":
                    raise HTTPException(413, f"Single file must not exceed {size_limit(MAX_FILE_BYTES, locale)}. Please reduce file size or convert in batches.")
                elif locale == "zh-CN":
                    raise HTTPException(413, f"单文件不得超过 {size_limit(MAX_FILE_BYTES, locale)}。请缩小文件或分批转换。")
                raise HTTPException(413, f"單一檔案不得超過 {size_limit(MAX_FILE_BYTES, locale)}。請縮小檔案或分批轉換。")
            safe_input = root / f"input-{uuid.uuid4().hex}{suffix}"
            safe_input.write_bytes(content)
            try:
                report = await run_in_threadpool(inspect_document, safe_input, original_name, locale)
                reports.append(report)
            except HTTPException:
                raise
            except Exception as exc:
                if locale == "en":
                    detail = "Inspection failed. Please verify the file content."
                elif locale == "zh-CN":
                    detail = "检测失败。请确认文件内容。"
                else:
                    detail = "檢測失敗。請確認檔案內容。"
                raise HTTPException(422, f"{detail} ({str(exc)[:300]})") from exc
            finally:
                await upload.close()

    recommended = _strongest_mode([str(item.get("recommended_mode") or "balanced") for item in reports])
    return JSONResponse({"files": reports, "recommended_mode": recommended})


def _cancelled_message(locale: str) -> str:
    if locale == "en":
        return "Conversion cancelled."
    if locale == "zh-CN":
        return "转换已取消。"
    return "轉換已取消。"


def _archive_names(stems: list[str], target: str) -> list[str]:
    """Distinct entry names, so two uploads sharing a name do not overwrite each other."""
    taken: set[str] = set()
    names = []
    for stem in stems:
        candidate = f"{stem}.{target}"
        index = 1
        while candidate in taken:
            index += 1
            candidate = f"{stem}-{index}.{target}"
        taken.add(candidate)
        names.append(candidate)
    return names


def _accepted_inputs(locale: str = DEFAULT_LOCALE) -> str:
    """The accepted suffixes, so a rejection can say what would work."""
    allowed = release_formats()
    formats = sorted(allowed if allowed is not None else SUPPORTED)
    sep = ", " if locale == "en" else "、"
    return sep.join(formats)


def _unsupported_input(suffix: str, locale: str = DEFAULT_LOCALE) -> str:
    """Rejecting a file is only useful if it also says what this release takes."""
    if locale == "en":
        named = f"does not support '{suffix}' files" if suffix else "does not support files without an extension"
        return f"This release {named}. Accepted formats: {_accepted_inputs(locale)}."
    elif locale == "zh-CN":
        named = f"不支持「{suffix}」文件" if suffix else "不支持没有扩展名的文件"
        return f"该版本{named}。可转换格式：{_accepted_inputs(locale)}。"
    else:
        named = f"不支援「{suffix}」檔案" if suffix else "不支援沒有副檔名的檔案"
        return f"這個版本{named}。可以轉換的格式：{_accepted_inputs(locale)}。"


def _no_text_recovered(result: ConversionResult, locale: str = DEFAULT_LOCALE) -> str:
    """Never hand over an empty file; say what happened instead."""
    allowed = release_formats()
    if allowed is not None and not allowed - TEXT_SUPPORTED:
        if locale == "en":
            return "No text was extracted from this file. The file may be empty or contain only whitespace."
        elif locale == "zh-CN":
            return "该文件未提取出任何文本。文件可能为空，或仅包含空白字符。"
        else:
            return "這個檔案沒有抽出任何文字。檔案可能是空的，或只有空白。"

    profile = result.metadata.get("pdf_profile") if result.metadata else None
    if profile is not None and profile.classification == "unknown":
        if locale == "en":
            return (
                "No text was extracted from this file. The file structure could not be parsed reliably "
                "or may be empty. Extracting text requires a readable text layer or an OCR-capable engine."
            )
        elif locale == "zh-CN":
            return (
                "该文件未提取出任何文本。文件结构无法可靠解析或文件为空。"
                "提取文本需要可读取的文本层或具备 OCR 的引擎。"
            )
        else:
            return (
                "這個檔案沒有抽出任何文字。檔案結構無法可靠解析或檔案是空的。"
                "取出文字需要可讀取的文字層或具備 OCR 的引擎。"
            )

    if result.engine == "apple-vision":
        if locale == "en":
            return "No text was recognized. OCR ran, but the pages may be blank, pictures without text, or too faint to read."
        elif locale == "zh-CN":
            return "没有识别出任何文字。OCR 已运行，但页面可能是空白的、只有不含文字的图片，或字迹太淡无法辨认。"
        else:
            return "沒有辨識出任何文字。OCR 已經跑過，但頁面可能是空白的、只有不含文字的圖片，或字太淡認不出來。"

    if result.engine == "docling-office":
        if locale == "en":
            return (
                "No text was extracted from this file. The document may be empty or hold only pictures; "
                "text inside pictures in a Word, PowerPoint or Excel file is not read."
            )
        elif locale == "zh-CN":
            return "该文件未提取出任何文本。文档可能是空的，或只有图片；Word、PowerPoint、Excel 文件内图片里的文字不会被读取。"
        else:
            return "這個檔案沒有抽出任何文字。文件可能是空的，或只有圖片；Word、PowerPoint、Excel 檔案裡圖片中的文字不會被讀取。"

    if locale == "en":
        remedy = (
            "This release does not include OCR text recognition."
            if _RELEASE_PROFILE is not None
            else (
                f"Scanned files require an OCR-capable engine (used: {result.engine}). "
                "This project bundles none. On a Mac, apple-vision uses the system's own text recognition "
                "(pip install pyobjc-framework-Vision pypdfium2); Docling's full install, Marker or MinerU "
                "can be installed separately, under their own terms. "
                "`document-converter list-engines` shows what is installed."
            )
        )
        return (
            "No text was extracted from this file. It may be a scanned document, image-only page, "
            f"or empty. {remedy}"
        )
    elif locale == "zh-CN":
        remedy = (
            "此版本不包含 OCR 文本识别，无法从图像中提取文本。"
            if _RELEASE_PROFILE is not None
            else (
                f"扫描件需要具备 OCR 的引擎才能提取文本（本次使用的引擎：{result.engine}）。"
                "本项目不附带 OCR。在 Mac 上，apple-vision 使用系统自带的文字识别"
                "（pip install pyobjc-framework-Vision pypdfium2）；也可另行安装 Docling 完整版、Marker 或 MinerU，"
                "并按其各自的条款使用。"
                "`document-converter list-engines` 会列出已安装的引擎。"
            )
        )
        return (
            "该文件未提取出任何文本。可能是扫描或拍照的文件（仅有图像、无文本层）、"
            f"整页均为图片，或文件本身为空。{remedy}"
        )
    else:
        remedy = (
            "此版本不包含 OCR 文字辨識，無法從影像中取出文字。"
            if _RELEASE_PROFILE is not None
            else (
                f"掃描檔需要具備 OCR 的引擎才能取出文字（這次使用的引擎：{result.engine}）。"
                "本專案不附 OCR。在 Mac 上，apple-vision 使用系統內建的文字辨識"
                "（pip install pyobjc-framework-Vision pypdfium2）；也可另行安裝 Docling 完整版、Marker 或 MinerU，"
                "並依其各自的條款使用。"
                "`document-converter list-engines` 會列出已安裝的引擎。"
            )
        )
        return (
            "這個檔案沒有抽出任何文字。可能是掃描或拍照的檔案（只有影像、沒有文字層）、"
            f"整頁都是圖片，或檔案本身是空的。{remedy}"
        )


def _missing_component(error: BaseException) -> ImportError | None:
    failures = getattr(error, "failures", ()) or (error,)
    causes = []
    for failure in failures:
        while failure is not None and not isinstance(failure, ImportError):
            failure = failure.__cause__
        causes.append(failure)
    return causes[0] if all(causes) else None


_INSTALL_HINT = re.compile(r"pip install [^`\n]+")


def _missing_component_message(original_name: str, error: ImportError, locale: str = DEFAULT_LOCALE) -> str:
    module = error.name or getattr(error.__cause__, "name", None)
    hint = _INSTALL_HINT.search(str(error))
    if locale == "en":
        named = f" (Python module {module})" if module else ""
        how = (
            f"Install with: {hint.group(0).strip()}" if hint
            else "Please install the corresponding engine according to the README 'Running from source' section and try again."
        )
        return f"This installation lacks a component required to convert '{original_name}'{named}, so it cannot be converted. {how}"
    elif locale == "zh-CN":
        named = f"（Python 模块 {module}）" if module else ""
        how = (
            f"安装方式：{hint.group(0).strip()}" if hint
            else "请依 README「从源代码运行」一节安装对应的引擎后再试。"
        )
        return f"该安装缺少转换「{original_name}」所需的组件{named}，所以无法转换。{how}"
    else:
        named = f"（Python 模組 {module}）" if module else ""
        how = (
            f"安裝方式：{hint.group(0).strip()}" if hint
            else "請依 README「從原始碼執行」一節安裝對應的引擎後再試。"
        )
        return f"這個安裝缺少轉換「{original_name}」所需的元件{named}，所以無法轉換。{how}"


def _unavailable_target(target: str, result: ConversionResult, locale: str = DEFAULT_LOCALE) -> str:
    if target == "json" and "apple-vision" in _engine_tokens(result.engine):
        if locale == "en":
            return (
                "Text recognized by OCR has no Docling JSON: no document engine parsed this file. "
                "Please use Markdown, HTML, or plain text."
            )
        elif locale == "zh-CN":
            return "OCR 识别出来的文字没有 Docling JSON：这个文件没有经过文档引擎解析。请改用 Markdown、HTML 或纯文本。"
        return "OCR 辨識出來的文字沒有 Docling JSON：這個檔案沒有經過文件引擎解析。請改用 Markdown、HTML 或純文字。"
    if target == "json":
        if locale == "en":
            return (
                "This file has no Docling JSON output. JSON is a parsed structure from a document engine; "
                "Markdown and plain text files are read directly without engine parsing. "
                "Please use Markdown, HTML, or plain text."
            )
        elif locale == "zh-CN":
            return (
                "该文件无可输出的 Docling JSON。JSON 是文档引擎解析出的结构，"
                "Markdown 与纯文本文件为直接读取，未经过引擎解析。请改用 Markdown、HTML 或纯文本。"
            )
        else:
            return (
                "這個檔案沒有可輸出的 Docling JSON。JSON 是文件引擎解析出來的結構，"
                "Markdown 與純文字檔是直接讀取的，沒有經過引擎解析。請改用 Markdown、HTML 或純文字。"
            )
    if locale == "en":
        return f"This file cannot produce {target} format (engine: {result.engine})."
    elif locale == "zh-CN":
        return f"该文件无法输出 {target} 格式（引擎：{result.engine}）。"
    else:
        return f"這個檔案無法輸出 {target} 格式（引擎：{result.engine}）。"


def _reject_text_free_result(result: ConversionResult, locale: str = DEFAULT_LOCALE):
    if not result.has_recovered_text():
        raise HTTPException(422, _no_text_recovered(result, locale))


SOURCE_ACCEPT = (
    'accept=".pdf,.docx,.doc,.pptx,.ppt,.xlsx,.xls,.html,.htm,.epub,.md,.markdown,.txt,'
    '.png,.jpg,.jpeg,.webp,.csv,.rtf,.odt,.ods,.odp"'
)


def _release_page(locale: str, accept: str, texts: dict[str, dict[str, str]], offer_json: bool = True) -> str:
    """The shared page, saying what one release accepts and does instead.

    Each text is replaced by its key in every language, not only the page's:
    the page carries all three translations and switches between them without
    asking the server again, and a key cannot drift from the text it replaces
    the way a copied sentence did.
    """
    page = base_page(locale).replace(SOURCE_ACCEPT, f'accept="{accept}"')
    if not offer_json:
        t = TRANSLATIONS.get(locale, TRANSLATIONS[DEFAULT_LOCALE])
        page = page.replace(
            '<label class="format"><input type="radio" name="target" value="json"><span>'
            f'<span class="ext" id="fmt_json_ext">{t["fmt_json_ext"]}</span>'
            f'<span class="desc" id="fmt_json_desc">{t["fmt_json_desc"]}</span></span></label>',
            "",
        )
    for language, replacements in texts.items():
        for key, text in replacements.items():
            page = page.replace(TRANSLATIONS[language][key], text)
    return page


PDF_TEXT = {
    "zh-TW": {
        "file_hint": "支援 PDF（需有文字層）、Markdown 與 UTF-8 文字。",
        "footer_text": (
            "<strong>支援格式</strong>\u3000PDF（僅限已有文字層者）、Markdown（.md、.markdown）、UTF-8 文字（.txt）。"
            "PDF 會抽取檔案內既有的文字，不重建標題階層與表格；掃描檔沒有文字層，此版本不含 OCR，會說明原因而不轉出空檔。"
            "此版本不提供 Office 與圖片格式。"
        ),
        "privacy_note": "文件由本機服務處理，轉換後會立即清除暫存檔。<br>此版本只使用不需模型的本機 PDF 讀取器，不下載任何模型。",
        "fmt_json_desc": ".json · 文件結構，僅 PDF 可輸出",
    },
    "zh-CN": {
        "file_hint": "支持 PDF（需有文本层）、Markdown 与 UTF-8 文本。",
        "footer_text": (
            "<strong>支持格式</strong>\u3000PDF（仅限已有文本层者）、Markdown（.md、.markdown）、UTF-8 文本（.txt）。"
            "PDF 会提取文件内既有的文本，不重建标题层级与表格；扫描件没有文本层，此版本不含 OCR，会说明原因而不输出空文件。"
            "此版本不提供 Office 与图片格式。"
        ),
        "privacy_note": "文件由本地服务处理，转换后立即清理临时文件。<br>此版本只使用不需模型的本地 PDF 读取器，不下载任何模型。",
        "fmt_json_desc": ".json · 文档结构，仅 PDF 可输出",
    },
    "en": {
        "file_hint": "Supports PDF (with a text layer), Markdown, and UTF-8 text.",
        "footer_text": (
            "<strong>Supported formats:</strong> PDF (text layer only), Markdown (.md, .markdown), UTF-8 text (.txt). "
            "Extracts the text a PDF already holds, without heading levels or tables; a scan has no text layer and this "
            "release has no OCR, so it says why instead of returning an empty file. Office and image formats are not supported."
        ),
        "privacy_note": (
            "Documents processed locally; temporary files cleared immediately after conversion.<br>"
            "This release uses a model-free local PDF reader only and never downloads any models."
        ),
        "fmt_json_desc": ".json · Document structure, PDF only",
    },
}


def pdf_release_page(locale: str = DEFAULT_LOCALE) -> str:
    """Keep the shared interface truthful about this release's inputs and limits."""
    return _release_page(locale, ".pdf,.md,.markdown,.txt", PDF_TEXT)


# What the Office-and-OCR release says instead of the source install's text.
OFFICE_OCR_TEXT = {
    "zh-TW": {
        "file_hint": "支援 PDF、Word（docling-office）、PowerPoint、Excel、圖片、Markdown 與 UTF-8 文字（text_direct）。掃描頁用 apple-vision。",
        "footer_text": (
            "<strong>支援格式</strong>\u3000PDF、Word（.docx）、PowerPoint（.pptx）、Excel（.xlsx）、"
            "圖片（.png、.jpg、.jpeg、.webp）、Markdown、UTF-8 文字。PDF 會先讀文字層；掃描頁與圖片用 macOS 內建的文字辨識讀取："
            "以啟發式規則還原閱讀順序、標題與保守表格，並非深度學習版面模型。同一份 PDF 若同時有文字頁與掃描頁，會依頁處理；無法辨識的掃描頁會列出頁碼，不會當成完整結果。"
            "不支援舊版 .doc、.ppt、.xls。"
        ),
        "privacy_note": "文件由本機服務處理，轉換後會立即清除暫存檔。<br>此版本不含任何模型，文字辨識使用 macOS 內建的功能，不下載任何東西。",
        "fmt_json_desc": ".json · 文件結構，OCR 辨識的文字不提供",
    },
    "zh-CN": {
        "file_hint": "支持 PDF、Word（docling-office）、PowerPoint、Excel、图片、Markdown 与 UTF-8 文本（text_direct）。扫描页使用 apple-vision。",
        "footer_text": (
            "<strong>支持格式</strong>\u3000PDF、Word（.docx）、PowerPoint（.pptx）、Excel（.xlsx）、"
            "图片（.png、.jpg、.jpeg、.webp）、Markdown、UTF-8 文本。PDF 会先读文本层；扫描页与图片使用 macOS 自带的文字识别读取："
            "以启发式规则还原阅读顺序、标题与保守表格，并非深度学习版面模型。同一份 PDF 若同时有文本页与扫描页，会按页处理；无法识别的扫描页会列出页码，不会当成完整结果。"
            "不支持旧版 .doc、.ppt、.xls。"
        ),
        "privacy_note": "文件由本地服务处理，转换后立即清理临时文件。<br>此版本不含任何模型，文字识别使用 macOS 自带的功能，不下载任何东西。",
        "fmt_json_desc": ".json · 文档结构，OCR 识别的文字不提供",
    },
    "en": {
        "file_hint": "Supports PDF, Word (docling-office), PowerPoint, Excel, images, Markdown, and UTF-8 text (text_direct). Scanned pages use apple-vision.",
        "footer_text": (
            "<strong>Supported formats:</strong> PDF, Word (.docx), PowerPoint (.pptx), Excel (.xlsx), "
            "images (.png, .jpg, .jpeg, .webp), Markdown, UTF-8 text. A PDF text layer is read first; scanned pages and images "
            "are read with the OCR built into macOS and rebuilt with heuristic layout reconstruction, not a deep-learning layout model. A PDF that mixes text pages "
            "and scanned pages is handled page by page; any scanned page that could not be read is listed by page number "
            "instead of being treated as a complete conversion. Older .doc, .ppt and .xls are not supported."
        ),
        "privacy_note": (
            "Documents processed locally; temporary files cleared immediately after conversion.<br>"
            "This release contains no model; text recognition uses the OCR built into macOS, and nothing is downloaded."
        ),
        "fmt_json_desc": ".json · Document structure, not for OCR text",
    },
}


def office_ocr_release_page(locale: str = DEFAULT_LOCALE) -> str:
    """Say what the Office-and-OCR release reads, and how it reads a scan."""
    return _release_page(locale, ".pdf,.docx,.pptx,.xlsx,.png,.jpg,.jpeg,.webp,.md,.markdown,.txt", OFFICE_OCR_TEXT)


TEXT_ONLY_TEXT = {
    "zh-TW": {
        "file_hint": "支援 Markdown 與 UTF-8 文字。",
        "footer_text": "<strong>支援格式</strong>\u3000Markdown（.md、.markdown）、UTF-8 文字（.txt）。此版本不提供 PDF、Office、圖片或 OCR。",
        "privacy_note": "文件由本機服務處理，轉換後會立即清除暫存檔。<br>此版本不包含文件引擎或模型，不需要下載模型。",
    },
    "zh-CN": {
        "file_hint": "支持 Markdown 与 UTF-8 文本。",
        "footer_text": "<strong>支持格式</strong>\u3000Markdown（.md、.markdown）、UTF-8 文本（.txt）。此版本不提供 PDF、Office、图片或 OCR。",
        "privacy_note": "文件由本地服务处理，转换后立即清理临时文件。<br>此版本不包含文档引擎或模型，不需要下载模型。",
    },
    "en": {
        "file_hint": "Supports Markdown and UTF-8 text.",
        "footer_text": (
            "<strong>Supported formats:</strong> Markdown (.md, .markdown), UTF-8 text (.txt). "
            "This release does not provide PDF, Office, images, or OCR."
        ),
        "privacy_note": (
            "Documents processed locally; temporary files cleared immediately after conversion.<br>"
            "This release contains no document engines or models and does not download models."
        ),
    },
}


def text_release_page(locale: str = DEFAULT_LOCALE) -> str:
    """Keep the shared interface truthful about the bundled input formats."""
    # It runs no engine, so it has no Docling JSON to offer.
    return _release_page(locale, ".md,.markdown,.txt", TEXT_ONLY_TEXT, offer_json=False)


def base_page(locale: str = DEFAULT_LOCALE) -> str:
    """Generate the workbench HTML page for the given locale."""
    t = TRANSLATIONS.get(locale, TRANSLATIONS[DEFAULT_LOCALE])
    i18n_json = json.dumps(TRANSLATIONS, ensure_ascii=False)
    lang_select_aria = (
        "選擇語言" if locale == "zh-TW" else ("选择语言" if locale == "zh-CN" else "Language selection")
    )
    preview_title = (
        "文件預覽" if locale == "zh-TW" else ("文档预览" if locale == "zh-CN" else "Document Preview")
    )
    mode_section = ""
    if release_profile() is None:
        mode_section = (
            '<section class="section"><div class="head">'
            f'<h2 id="mode_h2">{t["mode_h2"]}</h2>'
            f'<span class="hint" id="mode_hint">{t["mode_hint"]}</span></div>'
            '<div class="mode-options">'
            f'<label class="format"><input type="radio" name="mode" value="fast"><span><span class="ext" id="mode_fast">{t["mode_fast"]}</span><span class="desc" id="mode_fast_desc">{t["mode_fast_desc"]}</span></span></label>'
            f'<label class="format"><input type="radio" name="mode" value="balanced" checked><span><span class="ext" id="mode_balanced">{t["mode_balanced"]}</span><span class="desc" id="mode_balanced_desc">{t["mode_balanced_desc"]}</span></span></label>'
            f'<label class="format"><input type="radio" name="mode" value="high-fidelity"><span><span class="ext" id="mode_high">{t["mode_high"]}</span><span class="desc" id="mode_high_desc">{t["mode_high_desc"]}</span></span></label>'
            "</div></section>"
        )
    return f'''<!doctype html>
<html lang="{locale}"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><meta name="color-scheme" content="light"><title>{t["app_title"]}</title>
<style>
:root{{font-family:Inter,-apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif;color:#20252d;background:#f5f6f8;font-synthesis:none;--muted:#657080;--line:#d9dee6;--blue:#2864d7}}*{{box-sizing:border-box}}body{{margin:0;min-height:100vh}}.topbar{{height:68px;border-bottom:1px solid var(--line);background:#fff;display:flex;align-items:center;justify-content:space-between;padding:0 max(24px,calc((100vw - 1120px)/2))}}.topbar-right{{display:flex;align-items:center;gap:10px}}.brand{{display:flex;align-items:center;gap:11px;font-weight:680;letter-spacing:-.02em}}.mark{{width:34px;height:34px;border-radius:10px;background:#20252d;color:#fff;display:grid;place-items:center}}.badge{{font-size:12px;color:#405065;border:1px solid var(--line);border-radius:999px;padding:7px 11px}}.badge:before{{content:"";display:inline-block;width:7px;height:7px;background:#36a66e;border-radius:50%;margin-right:7px}}.lang-select{{background:#fff;border:1px solid var(--line);border-radius:7px;padding:6px 10px;font-size:12px;color:#405065;cursor:pointer;font-family:inherit}}.wrap{{max-width:920px;padding:66px 24px 72px;margin:auto}}.eyebrow{{text-transform:uppercase;font-size:11px;letter-spacing:.12em;color:var(--blue);font-weight:750}}.hero h1{{font-size:clamp(32px,5vw,46px);letter-spacing:-.045em;line-height:1.1;margin:12px 0}}.hero p{{color:var(--muted);font-size:16px;line-height:1.6;margin:0;max-width:660px}}.workspace{{margin-top:34px;background:#fff;border:1px solid var(--line);border-radius:16px;box-shadow:0 8px 28px #20252d0b;overflow:hidden}}.section{{padding:26px 28px;border-bottom:1px solid #e9ecf0}}.head{{display:flex;justify-content:space-between;align-items:baseline;gap:12px;margin-bottom:16px}}.section h2{{font-size:15px;margin:0}}.hint{{font-size:12px;color:var(--muted)}}.drop{{min-height:190px;border:1.5px dashed #b8c4d4;border-radius:12px;background:#fafbfd;display:flex;flex-direction:column;justify-content:center;align-items:center;text-align:center;padding:22px;transition:.15s}}.drop.drag{{border-color:var(--blue);background:#f0f5ff}}.upload{{width:42px;height:42px;background:#edf3ff;color:var(--blue);border-radius:12px;display:grid;place-items:center;margin-bottom:12px}}.drop strong{{font-size:14px}}.drop p{{margin:6px 0 12px;color:var(--muted);font-size:12px}}.choose{{background:#fff;border:1px solid var(--line);border-radius:7px;padding:8px 13px;font-size:12px;font-weight:650;cursor:pointer}}.vh{{position:absolute;width:1px;height:1px;padding:0;margin:-1px;overflow:hidden;clip:rect(0,0,0,0);white-space:nowrap;border:0}}.files{{list-style:none;margin:14px 0 0;padding:0;display:grid;gap:8px}}.row{{display:flex;align-items:center;gap:11px;border:1px solid #e5e9ef;border-radius:9px;padding:10px 12px}}.file-icon{{width:30px;height:34px;display:grid;place-items:center;background:#f1f4f8;color:#58677b;border-radius:6px;font-size:9px;font-weight:800}}.file-name{{font-size:12px;font-weight:620;overflow-wrap:anywhere}}.file-size{{font-size:11px;color:var(--muted);margin-top:3px}}.remove{{margin-left:auto;border:0;background:transparent;color:#718096;cursor:pointer;padding:8px}}.options{{display:grid;grid-template-columns:1fr 1fr;gap:12px}}.mode-options{{display:grid;grid-template-columns:1fr 1fr 1fr;gap:12px}}.obsidian-row{{margin-top:14px;display:flex;align-items:flex-start;gap:10px;font-size:12px}}.obsidian-row[hidden]{{display:none}}.obsidian-row input{{margin-top:2px;accent-color:var(--blue)}}.inspect-row{{margin-top:14px;display:flex;align-items:center;gap:10px;flex-wrap:wrap}}.inspect-btn,.apply-mode,.preview-toggle,.download-again{{background:#fff;border:1px solid var(--line);border-radius:7px;padding:6px 12px;font-size:12px;font-weight:600;cursor:pointer;color:#405065}}.inspect-box,.result-box{{margin-top:12px;padding:11px 13px;border-radius:8px;background:#f7f9fc;border:1px solid var(--line);font-size:12px;display:none}}.inspect-box.show,.result-box.show{{display:block}}.inspect-box div,.result-box li{{margin:4px 0}}.preview-tools{{display:flex;gap:8px;flex-wrap:wrap;align-items:center}}.format{{display:flex;align-items:center;gap:12px;border:1px solid var(--line);border-radius:10px;padding:14px;cursor:pointer;min-height:74px}}.format:has(input:checked){{border-color:var(--blue);box-shadow:0 0 0 2px #2864d71a;background:#f8faff}}.format input{{accent-color:var(--blue);width:16px;height:16px}}.ext{{font-size:12px;font-weight:750;color:#33445d}}.desc{{display:block;font-size:11px;color:var(--muted);margin-top:4px}}.format:focus-within{{outline:3px solid #2864d744;outline-offset:2px}}.preview-section{{padding:26px 28px;border-bottom:1px solid #e9ecf0}}.preview-frame{{width:100%;height:380px;border:1px solid var(--line);border-radius:8px;background:#fff}}.preview-pre{{max-height:380px;overflow:auto;background:#fafbfd;border:1px solid var(--line);border-radius:8px;padding:14px;font-size:12px;line-height:1.5;margin:0;white-space:pre-wrap;word-break:break-all}}.copy-btn{{background:#fff;border:1px solid var(--line);border-radius:7px;padding:6px 12px;font-size:12px;font-weight:600;cursor:pointer;color:#405065}}.actions{{padding:20px 28px 24px;display:flex;align-items:center;gap:16px}}.submit{{border:0;border-radius:8px;background:var(--blue);color:white;font-weight:680;padding:11px 19px;cursor:pointer}}.submit:hover{{background:#1f4fae}}.submit:disabled{{opacity:.55;cursor:wait}}.privacy{{font-size:11px;line-height:1.5;color:var(--muted)}}.status{{margin:0 28px 20px;padding:11px 13px;border-radius:8px;background:#eff7f2;color:#1f7a55;font-size:12px;display:none}}.status.show{{display:block}}.status.error{{background:#fff1f0;color:#a13c31}}.warnings{{margin:0 28px 20px;padding:11px 13px 11px 28px;border-radius:8px;background:#fff8e8;color:#8a5a00;font-size:12px;display:none}}.warnings.show{{display:block}}.warnings li{{margin:4px 0}}.coverage{{margin:0 28px 20px;padding:11px 13px;border-radius:8px;background:#eef4ff;color:#234;font-size:12px;display:none}}.coverage.show{{display:block}}.lifecycle{{margin:12px 0 0;color:#7a8492;font-size:11px;line-height:1.55}}.quit,.cancel{{border:1px solid var(--line);background:#fff;border-radius:8px;padding:10px 14px;cursor:pointer;font-weight:650}}.footer{{margin:17px 0 0;color:#7a8492;font-size:11px;line-height:1.55}}.footer strong{{color:#515d6d}}.progress-wrap{{margin:0 28px 16px;display:none}}.progress-wrap.show{{display:block}}.progress-bar{{height:8px;background:#e6ebf2;border-radius:999px;overflow:hidden}}.progress-fill{{height:100%;width:0;background:var(--blue)}}.preview-layout{{display:block}}.preview-layout.split{{display:grid;grid-template-columns:1fr 1fr;gap:12px;align-items:stretch}}.pdf-pane[hidden]{{display:none}}.preview-pane-label{{font-size:11px;color:var(--muted);margin:0 0 6px}}.row.active{{border-color:var(--blue);background:#f8faff}}.result-pick{{border:0;background:transparent;padding:0;text-align:left;cursor:pointer;min-width:0;flex:1;font:inherit;color:inherit}}@media(max-width:860px){{.preview-layout.split{{grid-template-columns:1fr}}}}@media(max-width:600px){{.topbar{{height:60px;padding:0 18px}}.wrap{{padding:42px 16px 48px}}.section,.preview-section{{padding:21px 18px}}.actions{{padding:17px 18px 20px;align-items:flex-start;flex-direction:column}}.status,.warnings,.progress-wrap{{margin:0 18px 18px}}.options,.mode-options{{gap:8px;grid-template-columns:1fr}}.format{{padding:11px 9px}}.hero p{{font-size:14px}}}}@media(prefers-reduced-motion:reduce){{*,*:before,*:after{{scroll-behavior:auto!important;transition:none!important}}}}
</style></head><body>
<script id="i18n-data" type="application/json">{i18n_json}</script>
<header class="topbar"><div class="brand"><span class="mark" aria-hidden="true">↗</span><span id="app-title">{t["app_title"]}</span></div><div class="topbar-right"><select id="lang-select" class="lang-select" aria-label="{lang_select_aria}"><option value="zh-TW"{" selected" if locale == "zh-TW" else ""}>繁體中文</option><option value="zh-CN"{" selected" if locale == "zh-CN" else ""}>简体中文</option><option value="en"{" selected" if locale == "en" else ""}>English</option></select><span class="badge" id="brand-badge">{t["brand_badge"]}</span></div></header>
<main class="wrap"><section class="hero"><div class="eyebrow" id="eyebrow">{t["eyebrow"]}</div><h1 id="hero-h1">{t["hero_h1"]}</h1><p id="hero-p">{t["hero_p"]}</p></section>
<form id="form" class="workspace" enctype="multipart/form-data"><section class="section"><div class="head"><h2 id="choose_doc_h2">{t["choose_doc_h2"]}</h2><span class="hint" id="choose_doc_hint">{t["choose_doc_hint"]}</span></div><div id="drop" class="drop"><div class="upload" aria-hidden="true">↑</div><strong id="drop_title">{t["drop_title"]}</strong><p id="drop_p">{t["drop_p"]}</p><label class="choose" for="files" id="choose_btn">{t["choose_btn"]}</label><input class="vh" id="files" type="file" multiple accept=".pdf,.docx,.doc,.pptx,.ppt,.xlsx,.xls,.html,.htm,.epub,.md,.markdown,.txt,.png,.jpg,.jpeg,.webp,.csv,.rtf,.odt,.ods,.odp" aria-describedby="file-hint"><span id="file-hint" class="vh">{t["file_hint"]}</span></div><ul id="list" class="files" aria-label="{t["file_list_aria"]}"></ul><div class="inspect-row"><button type="button" id="inspect-btn" class="inspect-btn">{t["inspect_btn"]}</button></div><div id="inspect-box" class="inspect-box" hidden></div></section>
<section class="section"><div class="head"><h2 id="out_fmt_h2">{t["out_fmt_h2"]}</h2><span class="hint" id="out_fmt_hint">{t["out_fmt_hint"]}</span></div><div class="options"><label class="format"><input type="radio" name="target" value="md" checked><span><span class="ext" id="fmt_md_ext">{t["fmt_md_ext"]}</span><span class="desc" id="fmt_md_desc">{t["fmt_md_desc"]}</span></span></label><label class="format"><input type="radio" name="target" value="html"><span><span class="ext" id="fmt_html_ext">{t["fmt_html_ext"]}</span><span class="desc" id="fmt_html_desc">{t["fmt_html_desc"]}</span></span></label><label class="format"><input type="radio" name="target" value="txt"><span><span class="ext" id="fmt_txt_ext">{t["fmt_txt_ext"]}</span><span class="desc" id="fmt_txt_desc">{t["fmt_txt_desc"]}</span></span></label><label class="format"><input type="radio" name="target" value="json"><span><span class="ext" id="fmt_json_ext">{t["fmt_json_ext"]}</span><span class="desc" id="fmt_json_desc">{t["fmt_json_desc"]}</span></span></label></div><label class="obsidian-row" id="obsidian-row"><input type="checkbox" id="obsidian" name="obsidian" value="true"><span><span id="obsidian_label">{t["obsidian_label"]}</span><span class="desc" id="obsidian_hint">{t["obsidian_hint"]}</span></span></label><label class="obsidian-row" id="clean-ocr-row"><input type="checkbox" id="clean-ocr" name="clean_ocr" value="true"><span><span id="clean_ocr_label">{t["clean_ocr_label"]}</span><span class="desc" id="clean_ocr_hint">{t["clean_ocr_hint"]}</span></span></label><label class="obsidian-row" id="obsidian-zip-row"><input type="checkbox" id="obsidian-zip" name="obsidian_zip" value="true"><span><span id="obsidian_zip_label">{t["obsidian_zip_label"]}</span><span class="desc" id="obsidian_zip_hint">{t["obsidian_zip_hint"]}</span></span></label></section>
{mode_section}
<section id="preview-section" class="preview-section" style="display:none"><div class="head"><h2 id="preview-heading">{t["preview_heading"]}</h2><div class="preview-tools"><button type="button" id="preview-layout-toggle" class="preview-toggle" hidden>{t["preview_side_by_side"]}</button><button type="button" id="preview-rendered" class="preview-toggle">{t["preview_rendered"]}</button><button type="button" id="preview-source" class="preview-toggle">{t["preview_source"]}</button><button type="button" id="download-again" class="download-again">{t["download_again"]}</button><button type="button" id="download-selected" class="download-again" hidden>{t["download_selected"]}</button><button type="button" id="download-obsidian-zip" class="download-again">{t["download_obsidian_zip"]}</button><button type="button" id="copy-preview" class="copy-btn">{t["copy_btn"]}</button></div></div><div id="preview-layout" class="preview-layout"><div id="pdf-pane" class="pdf-pane" hidden><p class="preview-pane-label" id="preview-original">{t["preview_original"]}</p><iframe id="pdf-preview-frame" class="preview-frame" title="{t["preview_original"]}"></iframe></div><div id="markdown-pane" class="markdown-pane"><div id="preview-frame-wrap" class="preview-frame-wrap" style="display:none"><iframe id="preview-frame" sandbox="" class="preview-frame" title="{preview_title}"></iframe></div><div id="preview-raw-wrap" class="preview-raw-wrap" style="display:none"><pre class="preview-pre"><code id="preview-code"></code></pre></div></div></div></section>
<section id="result-section" class="preview-section" style="display:none"><div class="head"><h2 id="result-heading">{t["result_heading"]}</h2><div class="preview-tools"><button type="button" id="download-zip-again" class="download-again">{t["download_zip_again"]}</button><button type="button" id="download-obsidian-zip-batch" class="download-again">{t["download_obsidian_zip"]}</button></div></div><ul id="result-files" class="files" aria-label="{t["result_select_aria"]}"></ul><div id="result-box" class="result-box"></div></section>
<div class="actions"><button id="submit" class="submit" type="submit">{t["submit_btn"]}</button><button id="cancel" class="cancel" type="button" hidden>{t["cancel_btn"]}</button><button id="quit" class="quit" type="button">{t["quit_btn"]}</button><span class="privacy" id="privacy-note">{t["privacy_note"]}</span></div><div id="progress-wrap" class="progress-wrap" hidden><div class="progress-bar" role="progressbar" aria-valuemin="0" aria-valuemax="100" aria-valuenow="0" id="progress-bar"><div id="progress-fill" class="progress-fill"></div></div></div><p id="status" class="status" role="status" aria-live="polite"></p><ul id="warnings" class="warnings" hidden></ul><div id="coverage" class="coverage" hidden></div></form>
<p class="lifecycle" id="lifecycle-note">{t["lifecycle_note"]}</p>
<p class="footer" id="footer-text">{t["footer_text"]}</p></main>
<script>
const input=document.querySelector('#files'),list=document.querySelector('#list'),drop=document.querySelector('#drop'),form=document.querySelector('#form'),status=document.querySelector('#status'),warningsBox=document.querySelector('#warnings'),coverageBox=document.querySelector('#coverage'),button=document.querySelector('#submit'),cancelBtn=document.querySelector('#cancel'),quitBtn=document.querySelector('#quit'),langSelect=document.querySelector('#lang-select'),copyBtn=document.querySelector('#copy-preview'),previewSection=document.querySelector('#preview-section'),previewFrameWrap=document.querySelector('#preview-frame-wrap'),previewFrame=document.querySelector('#preview-frame'),previewRawWrap=document.querySelector('#preview-raw-wrap'),previewCode=document.querySelector('#preview-code'),inspectBtn=document.querySelector('#inspect-btn'),inspectBox=document.querySelector('#inspect-box'),obsidianBox=document.querySelector('#obsidian'),obsidianRow=document.querySelector('#obsidian-row'),cleanOcrBox=document.querySelector('#clean-ocr'),obsidianZipBox=document.querySelector('#obsidian-zip'),previewRenderedBtn=document.querySelector('#preview-rendered'),previewSourceBtn=document.querySelector('#preview-source'),downloadAgainBtn=document.querySelector('#download-again'),downloadSelectedBtn=document.querySelector('#download-selected'),downloadObsidianZipBtn=document.querySelector('#download-obsidian-zip'),downloadObsidianZipBatchBtn=document.querySelector('#download-obsidian-zip-batch'),downloadZipAgainBtn=document.querySelector('#download-zip-again'),resultSection=document.querySelector('#result-section'),resultFiles=document.querySelector('#result-files'),progressWrap=document.querySelector('#progress-wrap'),progressFill=document.querySelector('#progress-fill'),progressBar=document.querySelector('#progress-bar'),previewLayout=document.querySelector('#preview-layout'),pdfPane=document.querySelector('#pdf-pane'),pdfPreviewFrame=document.querySelector('#pdf-preview-frame'),previewLayoutToggle=document.querySelector('#preview-layout-toggle');
let selected=[];let currentPreviewText='';let lastWarnings=[];let currentJob=null;let currentAbort=null;let timerId=null;let progressTimer=null;let startedAt=0;let lastDownloadUrl=null;let lastDownloadName='converted-document';let lastInspect=null;let previewKind='';let markdownView='rendered';let pdfBlobUrl=null;let previewLayoutMode='split';let lastProgress=null;let batchItems=[];let activeBatchIndex=0;let selectedDownloadUrl=null;let selectedDownloadName='converted-document';let lastCoverageHeader=null;const PREFS_KEY='doc_conv_prefs_v1';
const I18N=JSON.parse(document.getElementById('i18n-data').textContent);let currentLang=document.documentElement.lang||'zh-TW';
function t(k){{return (I18N[currentLang]&&I18N[currentLang][k])||(I18N['en']&&I18N['en'][k])||k}}
function decodeWarnings(header){{if(!header)return[];try{{const raw=header.startsWith("UTF-8''")?decodeURIComponent(header.slice(7)):header;const parsed=JSON.parse(raw);return Array.isArray(parsed)?parsed.map(item=>String(item)).filter(item=>item.trim()):[]}}catch(e){{return[]}}}}
function showWarnings(items){{lastWarnings=items||[];if(!warningsBox)return;warningsBox.replaceChildren();if(!lastWarnings.length){{warningsBox.hidden=true;warningsBox.classList.remove('show');return}}const heading=document.createElement('li');heading.textContent=t('warnings_heading');heading.style.fontWeight='650';heading.style.listStyle='none';heading.style.marginLeft='-16px';warningsBox.append(heading);lastWarnings.forEach(item=>{{const li=document.createElement('li');li.textContent=item;warningsBox.append(li)}});warningsBox.hidden=false;warningsBox.classList.add('show')}}
function showCoverage(header){{if(!coverageBox)return;coverageBox.replaceChildren();if(!header){{coverageBox.hidden=true;coverageBox.classList.remove('show');return}}let items=[];try{{items=decodeWarnings(header).map(item=>JSON.parse(item))}}catch(e){{items=[]}}if(!items.length){{coverageBox.hidden=true;coverageBox.classList.remove('show');return}}const heading=document.createElement('strong');heading.textContent=t('coverage_heading');coverageBox.append(heading);items.forEach(item=>{{const line=document.createElement('div');const uncovered=(item.empty_or_uncovered_pages||[]).join(', ')||'none';line.textContent=(item.source||'')+': '+(item.total_pages||0)+' pages, '+(item.pages_with_text_coverage||0)+' with text/OCR coverage, '+(item.ocr_pages||0)+' OCR pages, uncovered/empty: '+uncovered;coverageBox.append(line)}});coverageBox.hidden=false;coverageBox.classList.add('show')}}
function size(n){{return n<1e6?(n/1e3).toFixed(0)+' KB':(n/1e6).toFixed(1)+' MB'}}
function draw(){{list.replaceChildren();selected.forEach((file,i)=>{{const li=document.createElement('li');li.className='row';const icon=document.createElement('span');icon.className='file-icon';icon.textContent=(file.name.split('.').pop()||'FILE').slice(0,4).toUpperCase();icon.setAttribute('aria-hidden','true');const info=document.createElement('span');info.style.minWidth='0';const name=document.createElement('span');name.className='file-name';name.textContent=file.name;const meta=document.createElement('span');meta.className='file-size';meta.textContent=size(file.size);info.append(name,meta);const remove=document.createElement('button');remove.type='button';remove.className='remove';remove.textContent=t('remove_btn');remove.setAttribute('aria-label',t('remove_aria')+' '+file.name);remove.onclick=()=>{{selected.splice(i,1);revokePdfBlob();draw()}};li.append(icon,info,remove);list.append(li)}})}}
function add(files){{selected=selected.concat(Array.from(files)).slice(0,5);revokePdfBlob();draw()}}input.addEventListener('change',e=>{{add(e.target.files);input.value=''}});['dragenter','dragover'].forEach(name=>drop.addEventListener(name,e=>{{e.preventDefault();drop.classList.add('drag')}}));['dragleave','drop'].forEach(name=>drop.addEventListener(name,e=>{{e.preventDefault();drop.classList.remove('drag')}}));drop.addEventListener('drop',e=>add(e.dataTransfer.files));
function readPrefs(){{try{{const raw=localStorage.getItem(PREFS_KEY);if(!raw)return{{}};const parsed=JSON.parse(raw);return parsed&&typeof parsed==='object'?parsed:{{}}}}catch(e){{return{{}}}}}}
function writePrefs(patch){{try{{const next=Object.assign(readPrefs(),patch||{{}});localStorage.setItem(PREFS_KEY,JSON.stringify(next));if(next.lang)localStorage.setItem('doc_conv_lang',next.lang)}}catch(e){{}}}}
function detectLanguage(){{try{{const prefs=JSON.parse(localStorage.getItem('doc_conv_prefs_v1')||'{{}}');if(prefs&&prefs.lang&&I18N[prefs.lang])return prefs.lang}}catch(e){{}}let saved=null;try{{saved=localStorage.getItem('doc_conv_lang')}}catch(e){{}}if(saved&&I18N[saved])return saved;const nav=(navigator.languages&&navigator.languages[0])||navigator.language||'';const lower=nav.toLowerCase();const parts=lower.split(/[-_]/);if(parts[0]==='zh'){{if(parts.includes('hant'))return 'zh-TW';if(parts.includes('hans'))return 'zh-CN';if(['tw','hk','mo'].some(p=>parts.includes(p)))return 'zh-TW';return 'zh-CN'}}if(lower.startsWith('en'))return 'en';return 'en'}}
function currentTarget(){{const el=form.querySelector('[name=target]:checked');return el?el.value:'md'}}
function persistFormPrefs(){{const modeEl=form.querySelector('[name=mode]:checked');writePrefs({{mode:modeEl?modeEl.value:'balanced',target:currentTarget(),frontmatter:!!(obsidianBox&&obsidianBox.checked),clean_ocr:!!(cleanOcrBox&&cleanOcrBox.checked),obsidian_zip:!!(obsidianZipBox&&obsidianZipBox.checked),previewView:markdownView,previewLayout:previewLayoutMode,lang:currentLang}})}}
function restoreFormPrefs(){{const prefs=readPrefs();if(prefs.target){{const radio=form.querySelector('[name=target][value="'+prefs.target+'"]');if(radio)radio.checked=true}}if(prefs.mode){{const mode=form.querySelector('[name=mode][value="'+prefs.mode+'"]');if(mode)mode.checked=true}}if(obsidianBox&&typeof prefs.frontmatter==='boolean')obsidianBox.checked=prefs.frontmatter;if(cleanOcrBox&&typeof prefs.clean_ocr==='boolean')cleanOcrBox.checked=prefs.clean_ocr;if(obsidianZipBox&&typeof prefs.obsidian_zip==='boolean')obsidianZipBox.checked=prefs.obsidian_zip;if(prefs.previewView==='source'||prefs.previewView==='rendered')markdownView=prefs.previewView;if(prefs.previewLayout==='single'||prefs.previewLayout==='split')previewLayoutMode=prefs.previewLayout}}
function syncObsidian(){{const md=currentTarget()==='md';if(obsidianRow)obsidianRow.hidden=!md;if(obsidianBox){{obsidianBox.disabled=!md;if(!md)obsidianBox.checked=false}}const zipRow=document.querySelector('#obsidian-zip-row');if(zipRow)zipRow.hidden=!md;if(obsidianZipBox){{obsidianZipBox.disabled=!md;if(!md)obsidianZipBox.checked=false}}}}
function convertingLabel(){{const seconds=Math.max(0,Math.floor((Date.now()-startedAt)/1000));if(lastProgress&&lastProgress.total_pages>0){{return t('status_page_progress').replace('{{page}}',String(lastProgress.current_page||0)).replace('{{total}}',String(lastProgress.total_pages)).replace('{{s}}',String(seconds))}}return t('status_converting').replace('{{n}}',String(selected.length)).replace('{{s}}',String(seconds))}}
function stopTimer(){{if(timerId){{clearInterval(timerId);timerId=null}}}}
function stopProgressPoll(){{if(progressTimer){{clearInterval(progressTimer);progressTimer=null}}}}
function hideProgress(){{if(progressWrap){{progressWrap.hidden=true;progressWrap.classList.remove('show')}}if(progressFill)progressFill.style.width='0%';if(progressBar)progressBar.setAttribute('aria-valuenow','0');lastProgress=null}}
function updateProgress(data){{lastProgress=data||null;if(!progressWrap)return;progressWrap.hidden=false;progressWrap.classList.add('show');let pct=0;if(data&&data.total_pages>0)pct=Math.max(0,Math.min(100,Math.round(100*(data.current_page||0)/data.total_pages)));else if(data&&data.total_files>0)pct=Math.max(0,Math.min(100,Math.round(100*(Math.max(0,(data.file_index||1)-1))/data.total_files)));if(progressFill)progressFill.style.width=pct+'%';if(progressBar)progressBar.setAttribute('aria-valuenow',String(pct));status.textContent=convertingLabel()}}
async function pollStatus(){{if(!currentJob)return;try{{const response=await fetch('/status/'+encodeURIComponent(currentJob),{{headers:{{'Accept-Language':currentLang}}}});if(!response.ok)return;updateProgress(await response.json())}}catch(e){{}}}}
function startProgressPoll(){{stopProgressPoll();pollStatus();progressTimer=setInterval(pollStatus,800)}}
function startTimer(){{stopTimer();startedAt=Date.now();status.textContent=convertingLabel();timerId=setInterval(()=>{{status.textContent=convertingLabel()}},1000);startProgressPoll()}}
function revokePdfBlob(){{if(pdfBlobUrl){{URL.revokeObjectURL(pdfBlobUrl);pdfBlobUrl=null}}if(pdfPreviewFrame)pdfPreviewFrame.removeAttribute('src')}}
function revokeSelectedDownload(){{if(selectedDownloadUrl){{URL.revokeObjectURL(selectedDownloadUrl);selectedDownloadUrl=null}}}}
function selectedPdfFile(){{if(batchItems.length){{const item=batchItems[activeBatchIndex];return item&&item.original&&/\\.pdf$/i.test(item.original.name||'')?item.original:null}}return selected.length===1&&/\\.pdf$/i.test(selected[0].name||'')?selected[0]:null}}
function applyPreviewLayout(){{const pdf=selectedPdfFile();const canSplit=!!(pdf&&pdfBlobUrl);if(previewLayoutToggle){{previewLayoutToggle.hidden=!canSplit;previewLayoutToggle.textContent=previewLayoutMode==='split'?t('preview_single_pane'):t('preview_side_by_side')}}if(previewLayout)previewLayout.classList.toggle('split',canSplit&&previewLayoutMode==='split');if(pdfPane)pdfPane.hidden=!(canSplit&&previewLayoutMode==='split');if(canSplit&&pdfPreviewFrame&&previewLayoutMode==='split')pdfPreviewFrame.src=pdfBlobUrl}}
function preparePdfPreview(){{revokePdfBlob();const pdf=selectedPdfFile();if(pdf)pdfBlobUrl=URL.createObjectURL(pdf);applyPreviewLayout()}}
function rememberDownload(blob,name){{if(lastDownloadUrl)URL.revokeObjectURL(lastDownloadUrl);lastDownloadUrl=URL.createObjectURL(blob);lastDownloadName=name||'converted-document'}}
function triggerDownload(){{if(!lastDownloadUrl)return;const a=document.createElement('a');a.href=lastDownloadUrl;a.download=lastDownloadName;a.click()}}
function triggerSelectedDownload(){{const item=batchItems[activeBatchIndex];if(item&&item.blob){{revokeSelectedDownload();selectedDownloadUrl=URL.createObjectURL(item.blob);selectedDownloadName=item.name||'converted-document';const a=document.createElement('a');a.href=selectedDownloadUrl;a.download=selectedDownloadName;a.click();return}}triggerDownload()}}
async function inflateRaw(bytes){{if(typeof DecompressionStream==='undefined')throw new Error('deflate unavailable');const stream=new Blob([bytes]).stream().pipeThrough(new DecompressionStream('deflate-raw'));return new Uint8Array(await new Response(stream).arrayBuffer())}}
async function unzipEntries(blob){{const buf=new Uint8Array(await blob.arrayBuffer());const view=new DataView(buf.buffer);let eocd=-1;for(let i=buf.length-22;i>=0;i--){{if(view.getUint32(i,true)===0x06054b50){{eocd=i;break}}}}if(eocd<0)return[];const count=view.getUint16(eocd+10,true);let offset=view.getUint32(eocd+16,true);const decoder=new TextDecoder('utf-8');const entries=[];for(let n=0;n<count;n++){{if(view.getUint32(offset,true)!==0x02014b50)break;const method=view.getUint16(offset+10,true);const comp=view.getUint32(offset+20,true);const nameLen=view.getUint16(offset+28,true);const extraLen=view.getUint16(offset+30,true);const commentLen=view.getUint16(offset+32,true);const localOff=view.getUint32(offset+42,true);const name=decoder.decode(buf.slice(offset+46,offset+46+nameLen));offset+=46+nameLen+extraLen+commentLen;if(!name||name.endsWith('/')||name.includes('..')||name.startsWith('/')||name.includes('\\\\'))continue;const localNameLen=view.getUint16(localOff+26,true);const localExtra=view.getUint16(localOff+28,true);const dataStart=localOff+30+localNameLen+localExtra;const packed=buf.slice(dataStart,dataStart+comp);let data=packed;if(method===8)data=await inflateRaw(packed);else if(method!==0)continue;entries.push({{name:name,data:data}})}}return entries}}
async function copyText(text){{if(navigator.clipboard&&navigator.clipboard.writeText){{try{{await navigator.clipboard.writeText(text);return true}}catch(e){{}}}}try{{const area=document.createElement('textarea');area.value=text;area.setAttribute('readonly','');area.style.position='fixed';area.style.left='-9999px';document.body.append(area);area.select();const ok=document.execCommand('copy');area.remove();return ok}}catch(e){{return false}}}}
function escapeHtml(value){{return String(value).replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;').replace(/"/g,'&quot;')}}
function safeHref(url){{const trimmed=String(url||'').trim();return /^(https?:|mailto:)/i.test(trimmed)?trimmed:''}}
function renderInline(text){{let out=text;out=out.replace(/`([^`]+)`/g,'<code>$1</code>');out=out.replace(/\\[([^\\]]+)\\]\\(([^)]+)\\)/g,(m,label,href)=>{{const safe=safeHref(href.replace(/&amp;/g,'&'));return safe?'<a href="'+escapeHtml(safe)+'" rel="noopener noreferrer">'+label+'</a>':label}});out=out.replace(/\\*\\*([^*]+)\\*\\*/g,'<strong>$1</strong>');out=out.replace(/__([^_]+)__/g,'<strong>$1</strong>');out=out.replace(/\\*([^*]+)\\*/g,'<em>$1</em>');out=out.replace(/_([^_]+)_/g,'<em>$1</em>');return out}}
function renderMarkdown(src){{
  const lines=String(src||'').replace(/\\r\\n/g,'\\n').split('\\n');
  const html=[];let i=0;let inCode=false;let code=[];
  const flushPara=(buf)=>{{if(buf.length)html.push('<p>'+renderInline(escapeHtml(buf.join(' ')))+'</p>')}};
  let para=[];
  while(i<lines.length){{
    const line=lines[i];
    if(line.startsWith('```')){{flushPara(para);para=[];if(inCode){{html.push('<pre><code>'+escapeHtml(code.join('\\n'))+'</code></pre>');code=[];inCode=false}}else{{inCode=true}}i++;continue}}
    if(inCode){{code.push(line);i++;continue}}
    if(/^\\s*\\|.+\\|\\s*$/.test(line) && i+1<lines.length && /^\\s*\\|?\\s*:?-+:?\\s*(\\|\\s*:?-+:?\\s*)+\\|?\\s*$/.test(lines[i+1])){{
      flushPara(para);para=[];
      const split=row=>row.replace(/^\\s*\\|/,'').replace(/\\|\\s*$/,'').split('|').map(cell=>cell.trim());
      const headers=split(line);i+=2;const rows=[];
      while(i<lines.length && /^\\s*\\|.+\\|\\s*$/.test(lines[i])){{rows.push(split(lines[i]));i++}}
      html.push('<table><thead><tr>'+headers.map(h=>'<th>'+renderInline(escapeHtml(h))+'</th>').join('')+'</tr></thead><tbody>'+rows.map(r=>'<tr>'+r.map(c=>'<td>'+renderInline(escapeHtml(c))+'</td>').join('')+'</tr>').join('')+'</tbody></table>');
      continue;
    }}
    const heading=line.match(/^(#{{1,6}})\\s+(.*)$/);
    if(heading){{flushPara(para);para=[];html.push('<h'+heading[1].length+'>'+renderInline(escapeHtml(heading[2]))+'</h'+heading[1].length+'>');i++;continue}}
    if(/^\\s*([-*+]|\\d+\\.)\\s+/.test(line)){{
      flushPara(para);para=[];
      const ordered=/^\\s*\\d+\\.\\s+/.test(line);const tag=ordered?'ol':'ul';const items=[];
      while(i<lines.length && /^\\s*([-*+]|\\d+\\.)\\s+/.test(lines[i])){{items.push('<li>'+renderInline(escapeHtml(lines[i].replace(/^\\s*([-*+]|\\d+\\.)\\s+/,'')))+'</li>');i++}}
      html.push('<'+tag+'>'+items.join('')+'</'+tag+'>');continue;
    }}
    if(!line.trim()){{flushPara(para);para=[];i++;continue}}
    para.push(line);i++;
  }}
  if(inCode)html.push('<pre><code>'+escapeHtml(code.join('\\n'))+'</code></pre>');
  flushPara(para);
  return html.join('');
}}
function markdownDocument(body){{return '<!doctype html><html><head><meta charset="utf-8"><style>body{{font:14px/1.55 sans-serif;padding:12px;color:#20252d}}pre{{background:#f5f6f8;padding:8px;overflow:auto}}code{{font-family:ui-monospace,monospace}}table{{border-collapse:collapse}}td,th{{border:1px solid #d9dee6;padding:4px 8px}}a{{color:#2864d7}}</style></head><body>'+body+'</body></html>'}}
function showPreview(targetVal,text){{
  currentPreviewText=text;previewKind=targetVal;previewSection.style.display='block';
  const md=targetVal==='md';
  if(previewRenderedBtn)previewRenderedBtn.hidden=!md;
  if(previewSourceBtn)previewSourceBtn.hidden=!md;
  preparePdfPreview();
  if(targetVal==='html'){{previewFrameWrap.style.display='block';previewRawWrap.style.display='none';previewFrame.srcdoc=text;return}}
  if(md && markdownView==='rendered'){{previewRawWrap.style.display='none';previewFrameWrap.style.display='block';previewFrame.srcdoc=markdownDocument(renderMarkdown(text));return}}
  previewFrameWrap.style.display='none';previewRawWrap.style.display='block';previewCode.textContent=text;
}}
function showMultiResult(coverageHeader){{
  if(!resultSection||!resultFiles)return;
  resultFiles.replaceChildren();
  let items=[];try{{items=decodeWarnings(coverageHeader).map(item=>JSON.parse(item))}}catch(e){{items=[]}}
  const rows=batchItems.length?batchItems:selected.map(file=>({{name:file.name,original:file,text:'',blob:null}}));
  rows.forEach((item,idx)=>{{
    const li=document.createElement('li');li.className='row'+(idx===activeBatchIndex?' active':'');
    const pick=document.createElement('button');pick.type='button';pick.className='result-pick';pick.setAttribute('aria-label',t('result_select_aria')+' '+(item.original&&item.original.name||item.name));
    const name=document.createElement('span');name.className='file-name';name.textContent=(item.original&&item.original.name)||item.name;
    pick.append(name);
    const summary=items[idx];
    if(summary){{const meta=document.createElement('span');meta.className='file-size';meta.textContent=(summary.total_pages||0)+' pages, '+(summary.pages_with_text_coverage||0)+' covered';pick.append(meta)}}
    pick.onclick=()=>selectBatchItem(idx);
    li.append(pick);
    resultFiles.append(li);
  }});
  resultSection.style.display='block';
}}
function selectBatchItem(index){{
  if(!batchItems.length)return;
  activeBatchIndex=Math.max(0,Math.min(index,batchItems.length-1));
  const item=batchItems[activeBatchIndex];
  if(downloadSelectedBtn)downloadSelectedBtn.hidden=false;
  if(item&&item.text)showPreview(previewKind||'md', item.text);
  showMultiResult(lastCoverageHeader);
}}
function renderInspect(payload){{
  lastInspect=payload;if(!inspectBox)return;inspectBox.replaceChildren();
  const heading=document.createElement('strong');heading.textContent=t('inspect_heading');inspectBox.append(heading);
  (payload.files||[]).forEach(item=>{{
    const line=document.createElement('div');
    const pages=item.page_count==null?'':(' · '+t('inspect_pages')+' '+item.page_count+' · '+t('inspect_text_pages')+' '+(item.text_pages||0)+' · '+t('inspect_scanned_pages')+' '+(item.scanned_pages||0));
    line.textContent=(item.filename||'')+' · '+(item.format||'')+pages+' · '+t('inspect_recommend')+' '+(item.recommended_mode||'')+' — '+(item.reason||'');
    inspectBox.append(line);
  }});
  if(payload.recommended_mode && form.querySelector('[name=mode]')){{
    const apply=document.createElement('button');apply.type='button';apply.className='apply-mode';apply.id='inspect-apply';apply.textContent=t('inspect_apply');
    apply.onclick=()=>{{const radio=form.querySelector('[name=mode][value="'+payload.recommended_mode+'"]');if(radio)radio.checked=true}};
    inspectBox.append(apply);
  }}
  inspectBox.hidden=false;inspectBox.classList.add('show');
}}
function updateLanguage(lang,persist=true){{if(!I18N[lang])lang='en';currentLang=lang;if(persist){{try{{localStorage.setItem('doc_conv_lang',lang)}}catch(e){{}}writePrefs({{lang:lang}})}}document.documentElement.lang=lang;if(langSelect){{langSelect.value=lang;langSelect.setAttribute('aria-label',lang==='zh-TW'?'選擇語言':(lang==='zh-CN'?'选择语言':'Language selection'))}}if(previewFrame){{previewFrame.title=lang==='zh-TW'?'文件預覽':(lang==='zh-CN'?'文档预览':'Document Preview')}}const textIds=['app-title','brand-badge','eyebrow','hero-p','choose_doc_h2','choose_doc_hint','drop_title','drop_p','choose_btn','file-hint','out_fmt_h2','out_fmt_hint','fmt_md_ext','fmt_md_desc','fmt_html_ext','fmt_html_desc','fmt_txt_ext','fmt_txt_desc','fmt_json_ext','fmt_json_desc','preview-heading','copy-preview','mode_h2','mode_hint','mode_fast','mode_balanced','mode_high','mode_fast_desc','mode_balanced_desc','mode_high_desc','obsidian_label','obsidian_hint','clean_ocr_label','clean_ocr_hint','obsidian_zip_label','obsidian_zip_hint','inspect-btn','preview-rendered','preview-source','preview-original','download-again','download-selected','download-obsidian-zip','download-obsidian-zip-batch','download-zip-again','result-heading'];const keyMap={{'app-title':'app_title','brand-badge':'brand_badge','eyebrow':'eyebrow','hero-p':'hero_p','choose_doc_h2':'choose_doc_h2','choose_doc_hint':'choose_doc_hint','drop_title':'drop_title','drop_p':'drop_p','choose_btn':'choose_btn','file-hint':'file_hint','out_fmt_h2':'out_fmt_h2','out_fmt_hint':'out_fmt_hint','fmt_md_ext':'fmt_md_ext','fmt_md_desc':'fmt_md_desc','fmt_html_ext':'fmt_html_ext','fmt_html_desc':'fmt_html_desc','fmt_txt_ext':'fmt_txt_ext','fmt_txt_desc':'fmt_txt_desc','fmt_json_ext':'fmt_json_ext','fmt_json_desc':'fmt_json_desc','preview-heading':'preview_heading','copy-preview':'copy_btn','mode_h2':'mode_h2','mode_hint':'mode_hint','mode_fast':'mode_fast','mode_balanced':'mode_balanced','mode_high':'mode_high','mode_fast_desc':'mode_fast_desc','mode_balanced_desc':'mode_balanced_desc','mode_high_desc':'mode_high_desc','obsidian_label':'obsidian_label','obsidian_hint':'obsidian_hint','clean_ocr_label':'clean_ocr_label','clean_ocr_hint':'clean_ocr_hint','obsidian_zip_label':'obsidian_zip_label','obsidian_zip_hint':'obsidian_zip_hint','inspect-btn':'inspect_btn','preview-rendered':'preview_rendered','preview-source':'preview_source','preview-original':'preview_original','download-again':'download_again','download-selected':'download_selected','download-obsidian-zip':'download_obsidian_zip','download-obsidian-zip-batch':'download_obsidian_zip','download-zip-again':'download_zip_again','result-heading':'result_heading'}};textIds.forEach(id=>{{const el=document.getElementById(id);if(el)el.textContent=t(keyMap[id])}});const heroH1=document.getElementById('hero-h1');if(heroH1)heroH1.innerHTML=t('hero_h1');const priv=document.getElementById('privacy-note');if(priv)priv.innerHTML=t('privacy_note');const footer=document.getElementById('footer-text');if(footer)footer.innerHTML=t('footer_text');const list=document.getElementById('list');if(list)list.setAttribute('aria-label',t('file_list_aria'));if(resultFiles)resultFiles.setAttribute('aria-label',t('result_select_aria'));if(button&&!button.disabled)button.textContent=t('submit_btn');if(cancelBtn)cancelBtn.textContent=t('cancel_btn');if(quitBtn)quitBtn.textContent=t('quit_btn');const life=document.getElementById('lifecycle-note');if(life)life.textContent=t('lifecycle_note');if(lastWarnings.length)showWarnings(lastWarnings);if(lastInspect)renderInspect(lastInspect);if(previewLayoutToggle&&!previewLayoutToggle.hidden)previewLayoutToggle.textContent=previewLayoutMode==='split'?t('preview_single_pane'):t('preview_side_by_side');if(pdfPreviewFrame)pdfPreviewFrame.title=t('preview_original');draw();if(batchItems.length)showMultiResult(lastCoverageHeader)}}
if(langSelect)langSelect.addEventListener('change',e=>updateLanguage(e.target.value));
const detected=detectLanguage();if(detected&&detected!==currentLang&&!location.search.includes('lang='))updateLanguage(detected,false);
restoreFormPrefs();syncObsidian();
form.querySelectorAll('[name=target]').forEach(el=>el.addEventListener('change',()=>{{syncObsidian();persistFormPrefs()}}));
form.querySelectorAll('[name=mode]').forEach(el=>el.addEventListener('change',persistFormPrefs));
if(obsidianBox)obsidianBox.addEventListener('change',persistFormPrefs);
if(cleanOcrBox)cleanOcrBox.addEventListener('change',persistFormPrefs);
if(obsidianZipBox)obsidianZipBox.addEventListener('change',persistFormPrefs);
if(copyBtn)copyBtn.addEventListener('click',async()=>{{if(!currentPreviewText)return;const ok=await copyText(currentPreviewText);if(ok){{copyBtn.textContent=t('copied_btn');setTimeout(()=>{{copyBtn.textContent=t('copy_btn')}},2000)}}}});
if(previewRenderedBtn)previewRenderedBtn.addEventListener('click',()=>{{markdownView='rendered';persistFormPrefs();if(previewKind==='md')showPreview('md',currentPreviewText)}});
if(previewSourceBtn)previewSourceBtn.addEventListener('click',()=>{{markdownView='source';persistFormPrefs();if(previewKind==='md')showPreview('md',currentPreviewText)}});
if(previewLayoutToggle)previewLayoutToggle.addEventListener('click',()=>{{previewLayoutMode=previewLayoutMode==='split'?'single':'split';persistFormPrefs();applyPreviewLayout()}});
if(downloadAgainBtn)downloadAgainBtn.addEventListener('click',triggerDownload);
if(downloadSelectedBtn)downloadSelectedBtn.addEventListener('click',triggerSelectedDownload);
if(downloadZipAgainBtn)downloadZipAgainBtn.addEventListener('click',triggerDownload);
async function exportObsidianZip(){{
  if(!selected.length){{status.textContent=t('status_need_file');status.className='status show error';return}}
  const data=new FormData();selected.forEach(file=>data.append('files',file));
  data.append('target','md');data.append('lang',currentLang);data.append('obsidian_zip','true');data.append('obsidian','true');
  if(cleanOcrBox&&cleanOcrBox.checked)data.append('clean_ocr','true');
  const modeEl=form.querySelector('[name=mode]:checked');if(modeEl)data.append('mode',modeEl.value);
  const response=await fetch('/convert',{{method:'POST',headers:{{'Accept-Language':currentLang}},body:data}});
  if(!response.ok){{let detail=t('status_failed');try{{detail=(await response.json()).detail||detail}}catch{{}}throw new Error(detail)}}
  const blob=await response.blob();rememberDownload(blob,'obsidian-vault.zip');triggerDownload();
}}
if(downloadObsidianZipBtn)downloadObsidianZipBtn.addEventListener('click',()=>{{exportObsidianZip().catch(error=>{{status.textContent=error.message||t('status_failed');status.className='status show error'}})}});
if(downloadObsidianZipBatchBtn)downloadObsidianZipBatchBtn.addEventListener('click',()=>{{exportObsidianZip().catch(error=>{{status.textContent=error.message||t('status_failed');status.className='status show error'}})}});
if(inspectBtn)inspectBtn.addEventListener('click',async()=>{{
  if(!selected.length){{status.textContent=t('status_need_file');status.className='status show error';return}}
  if(selected.some(f=>f.size>24*1048576)){{status.textContent=t('status_single_limit');status.className='status show error';return}}
  if(selected.reduce((n,f)=>n+f.size,0)>24*1048576){{status.textContent=t('status_total_limit');status.className='status show error';return}}
  inspectBtn.disabled=true;status.textContent=t('inspect_busy');status.className='status show';
  try{{
    const data=new FormData();selected.forEach(file=>data.append('files',file));data.append('lang',currentLang);
    const response=await fetch('/inspect',{{method:'POST',headers:{{'Accept-Language':currentLang}},body:data}});
    if(!response.ok){{let detail=t('inspect_failed');try{{detail=(await response.json()).detail||detail}}catch{{}}throw new Error(detail)}}
    renderInspect(await response.json());status.className='status';
  }}catch(error){{status.textContent=error.message||t('inspect_failed');status.className='status show error'}}
  finally{{inspectBtn.disabled=false}}
}});
if(cancelBtn)cancelBtn.addEventListener('click',async()=>{{stopTimer();stopProgressPoll();hideProgress();if(currentAbort)currentAbort.abort();if(currentJob){{const data=new FormData();data.append('job_id',currentJob);try{{await fetch('/cancel',{{method:'POST',headers:{{'Accept-Language':currentLang}},body:data}})}}catch(e){{}}}}status.textContent=t('status_cancelled');status.className='status show'}});
if(quitBtn)quitBtn.addEventListener('click',async()=>{{try{{await fetch('/quit',{{method:'POST',headers:{{'Accept-Language':currentLang}}}});status.textContent=t('lifecycle_note');status.className='status show'}}catch(e){{status.textContent=t('lifecycle_note');status.className='status show'}}}});
form.addEventListener('submit',async e=>{{
  e.preventDefault();status.className='status';showWarnings([]);showCoverage(null);revokePdfBlob();revokeSelectedDownload();hideProgress();batchItems=[];activeBatchIndex=0;lastCoverageHeader=null;
  if(previewSection)previewSection.style.display='none';if(resultSection)resultSection.style.display='none';if(downloadSelectedBtn)downloadSelectedBtn.hidden=true;persistFormPrefs();
  if(!selected.length){{status.textContent=t('status_need_file');status.classList.add('show','error');return}}
  if(selected.some(f=>f.size>24*1048576)){{status.textContent=t('status_single_limit');status.classList.add('show','error');return}}
  if(selected.reduce((n,f)=>n+f.size,0)>24*1048576){{status.textContent=t('status_total_limit');status.classList.add('show','error');return}}
  button.disabled=true;button.textContent=t('submitting_btn');if(cancelBtn)cancelBtn.hidden=false;status.classList.add('show');startTimer();
  currentJob=(crypto.randomUUID&&crypto.randomUUID())||String(Date.now());currentAbort=new AbortController();
  try{{
    const data=new FormData();selected.forEach(file=>data.append('files',file));
    const targetVal=currentTarget();data.append('target',targetVal);data.append('lang',currentLang);data.append('job_id',currentJob);
    const modeEl=form.querySelector('[name=mode]:checked');if(modeEl)data.append('mode',modeEl.value);
    if(targetVal==='md'&&obsidianBox&&obsidianBox.checked)data.append('obsidian','true');
    if(cleanOcrBox&&cleanOcrBox.checked)data.append('clean_ocr','true');
    if(targetVal==='md'&&obsidianZipBox&&obsidianZipBox.checked)data.append('obsidian_zip','true');
    const response=await fetch('/convert',{{method:'POST',headers:{{'Accept-Language':currentLang,'X-Conversion-Job':currentJob}},body:data,signal:currentAbort.signal}});
    if(!response.ok){{let detail=t('status_failed');try{{detail=(await response.json()).detail||detail}}catch{{}}throw new Error(detail)}}
    const blob=await response.blob();
    const disposition=response.headers.get('content-disposition')||'';
    const encoded=disposition.match(/UTF-8''([^;]+)/i);const plain=disposition.match(/filename="([^"]+)"/);
    const filename=encoded?decodeURIComponent(encoded[1]):(plain?plain[1]:'converted-document');
    rememberDownload(blob,filename);triggerDownload();
    lastCoverageHeader=response.headers.get('x-conversion-coverage');
    const wantsZip=selected.length>1||(obsidianZipBox&&obsidianZipBox.checked)||/\\.zip$/i.test(filename);
    if(wantsZip){{
      try{{
        const entries=await unzipEntries(blob);
        const markdowns=entries.filter(entry=>/\\.md$/i.test(entry.name));
        batchItems=markdowns.map((entry,idx)=>{{
          const text=new TextDecoder('utf-8').decode(entry.data);
          return {{name:entry.name,text:text,blob:new Blob([entry.data],{{type:'text/markdown;charset=utf-8'}}),original:selected[idx]||null}};
        }});
        activeBatchIndex=0;
        if(batchItems.length===1&&selected.length===1){{showPreview(targetVal, batchItems[0].text)}}
        else if(batchItems.length){{showMultiResult(lastCoverageHeader);selectBatchItem(0)}}
        else if(selected.length===1){{showPreview(targetVal, await blob.text())}}
        else {{showMultiResult(lastCoverageHeader)}}
      }}catch(err){{if(selected.length===1){{try{{showPreview(targetVal, await blob.text())}}catch(e){{}}}}else showMultiResult(lastCoverageHeader)}}
    }}else if(selected.length===1&&previewSection){{
      try{{showPreview(targetVal, await blob.text())}}catch(err){{}}
    }}else if(selected.length>1){{showMultiResult(lastCoverageHeader)}}
    const notes=(response.headers.get('x-conversion-notes')||'').split(',');const sep=currentLang==='en'?' ':'';
    stopTimer();stopProgressPoll();hideProgress();
    status.textContent=t('status_done')+(notes.includes('model-free')?sep+t('note_model_free'):'')+(notes.includes('ocr')?sep+t('note_ocr'):'');
    status.classList.add('show');
    showWarnings(decodeWarnings(response.headers.get('x-conversion-warnings')));
    showCoverage(response.headers.get('x-conversion-coverage'));
  }}catch(error){{
    stopTimer();stopProgressPoll();hideProgress();
    status.textContent=error.name==='AbortError'?t('status_cancelled'):error.message;status.classList.add('show','error');showWarnings([]);showCoverage(null);
  }}finally{{
    stopTimer();stopProgressPoll();button.disabled=false;button.textContent=t('submit_btn');if(cancelBtn)cancelBtn.hidden=true;currentJob=null;currentAbort=null;
  }}
}});
</script></body></html>'''


PAGE = base_page(DEFAULT_LOCALE)

