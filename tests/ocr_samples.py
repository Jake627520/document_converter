"""A page of text drawn with an installed font, for the tests that run real OCR.

Drawing it at test time needs no fixture files, and checks what a user would
get: a photo or a scanned page read back as text.
"""
import os
from collections.abc import Sequence
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

# Downloaded by scripts/prepare-ci-env.sh when a runner has no system CJK font.
DOWNLOADED_CJK_FONT_DIR = Path.home() / ".cache" / "document-converter" / "fonts"
DOWNLOADED_CJK_FONT_NAME = "NotoSansSC-wght.ttf"
_WINDOWS_FONTS = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts"

# Fonts with Chinese glyphs: those macOS installs with the system, the
# WenQuanYi font the Linux CI job installs, common Windows Chinese fonts, and
# the open Noto face CI can download when a runner has none of the above.
FONTS = (
    "/System/Library/Fonts/STHeiti Medium.ttc",
    "/System/Library/Fonts/Hiragino Sans GB.ttc",
    "/System/Library/Fonts/PingFang.ttc",
    "/System/Library/Fonts/Supplemental/Arial Unicode.ttf",
    "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
    "C:/Windows/Fonts/msyh.ttc",
    "C:/Windows/Fonts/msjh.ttc",
    "C:/Windows/Fonts/simsun.ttc",
    "C:/Windows/Fonts/simhei.ttf",
    r"C:\Windows\Fonts\msyh.ttc",
    r"C:\Windows\Fonts\msjh.ttc",
    r"C:\Windows\Fonts\simsun.ttc",
    r"C:\Windows\Fonts\simhei.ttf",
    str(_WINDOWS_FONTS / "msyh.ttc"),
    str(_WINDOWS_FONTS / "msjh.ttc"),
    str(_WINDOWS_FONTS / "simsun.ttc"),
    str(_WINDOWS_FONTS / "simhei.ttf"),
    str(DOWNLOADED_CJK_FONT_DIR / DOWNLOADED_CJK_FONT_NAME),
    str(DOWNLOADED_CJK_FONT_DIR / "wqy-zenhei.ttc"),
)

ENGLISH = "Quarterly revenue grew"
CHINESE = "營收成長百分之十二"

# Distinctive Traditional vs Simplified Chinese ground-truth lines for script-preservation tests.
TRADITIONAL_CHINESE_LINES = (
    "繁體中文國家數據測試報告",
    "系統營運品質驗證完成",
)
SIMPLIFIED_CHINESE_LINES = (
    "简体中文国家数据测试报告",
    "系统运营质量验证完成",
)
MIXED_CJK_ENGLISH_LINES = (
    "Q4 財務報表 Revenue 成長 15%",
    "API 回應時間 Latency 低於 200ms",
)
CJK_TABLE_ROWS: tuple[tuple[str, ...], ...] = (
    ("項目", "數量", "備註"),
    ("繁體報告", "12", "已完成"),
    ("簡體資料", "8", "審核中"),
)
ROTATED_LOWRES_TEXT = "繁體中文旋轉與低解析度測試"


def font(size):
    for candidate in FONTS:
        if Path(candidate).is_file():
            return ImageFont.truetype(candidate, size)
    raise AssertionError(f"none of these fonts is installed: {FONTS}")


def page(width=1700, height=2200):
    """A white page with one English and one Chinese paragraph, well apart."""
    image = Image.new("RGB", (width, height), "white")
    draw = ImageDraw.Draw(image)
    draw.text((150, 200), ENGLISH, fill="black", font=font(72))
    draw.text((150, 600), CHINESE, fill="black", font=font(72))
    return image


def render_text_page(
    lines: Sequence[str],
    *,
    width: int = 1700,
    height: int = 2200,
    font_size: int = 72,
    rotate: int = 0,
) -> Image.Image:
    """Render one or more lines of text onto a white page, optionally rotated."""
    image = Image.new("RGB", (width, height), "white")
    draw = ImageDraw.Draw(image)
    loaded_font = font(font_size)
    y = max(font_size, 180) if height >= 800 else max(font_size, 80)
    x = 150 if width >= 1000 else 40
    for line in lines:
        draw.text((x, y), line, fill="black", font=loaded_font)
        y += int(font_size * 2.2)
    if rotate:
        image = image.rotate(rotate, expand=True, fillcolor="white")
    return image


def traditional_chinese_page(
    lines: Sequence[str] = TRADITIONAL_CHINESE_LINES,
) -> Image.Image:
    """A white page containing Traditional Chinese lines with distinctive glyphs."""
    return render_text_page(lines)


def simplified_chinese_page(
    lines: Sequence[str] = SIMPLIFIED_CHINESE_LINES,
) -> Image.Image:
    """A white page containing Simplified Chinese lines with distinctive glyphs."""
    return render_text_page(lines)


def mixed_cjk_english_page(
    lines: Sequence[str] = MIXED_CJK_ENGLISH_LINES,
) -> Image.Image:
    """A white page containing mixed Chinese and English text."""
    return render_text_page(lines)


def chinese_table_page(
    rows: Sequence[Sequence[str]] = CJK_TABLE_ROWS,
    *,
    width: int = 1700,
    height: int = 1200,
    font_size: int = 52,
) -> Image.Image:
    """A white page with a drawn grid table containing Chinese headers and cells."""
    image = Image.new("RGB", (width, height), "white")
    draw = ImageDraw.Draw(image)
    loaded_font = font(font_size)
    x0, y0 = 120, 150
    col_w, row_h = 480, 140
    for r_idx, row in enumerate(rows):
        for c_idx, cell in enumerate(row):
            x = x0 + c_idx * col_w
            y = y0 + r_idx * row_h
            draw.rectangle([x, y, x + col_w, y + row_h], outline="black", width=3)
            draw.text((x + 30, y + 40), cell, fill="black", font=loaded_font)
    return image


def rotated_chinese_page(
    text: str = ROTATED_LOWRES_TEXT,
    *,
    angle: int = 90,
) -> Image.Image:
    """A Chinese text page rotated by ``angle`` degrees (e.g. 90 or 180)."""
    return render_text_page((text,), rotate=angle)


def low_resolution_chinese_page(
    text: str = ROTATED_LOWRES_TEXT,
    *,
    width: int = 700,
    height: int = 360,
    font_size: int = 24,
) -> Image.Image:
    """A deliberately low-resolution Chinese text page intended for 72 DPI output."""
    return render_text_page((text,), width=width, height=height, font_size=font_size)


def squeezed(text):
    return "".join((text or "").split())
