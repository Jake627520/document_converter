import json
import re
from pathlib import Path, PurePath
from .base import Engine, EngineError
from .orientation import upright_input
from ..formats import SUPPORTED
from ..models import ConversionResult, ImageMode
from ..writer import markdown_to_text

# Docling's Markdown serializer HTML-escapes the document's own text, so a
# document reading "Inbound & Outbound" is exported as "Inbound &amp; Outbound".
# Markdown is not HTML and the plain-text output certainly is not, and the
# document model itself holds the unescaped text - the JSON export proves it -
# so the entities are undone here, at the one place both Docling adapters
# serialize through. The HTML export is left exactly as Docling produced it:
# there the entities belong, and re-escaping an already escaped document would
# be the same mistake in the other direction.
#
# This is the precise inverse of html.escape, applied in one pass, so it undoes
# exactly one level: a document whose own text is "&amp;" is exported by Docling
# as "&amp;amp;" and still reads "&amp;" afterwards.
_ENTITIES = {"&amp;": "&", "&lt;": "<", "&gt;": ">", "&quot;": '"', "&#x27;": "'", "&#39;": "'"}
_ENTITY = re.compile("|".join(map(re.escape, _ENTITIES)))


def unescape_markdown(md: str) -> str:
    """Undo one level of the HTML escaping Docling's Markdown serializer adds."""
    return _ENTITY.sub(lambda match: _ENTITIES[match.group(0)], md or "")

def _cpu_pipeline_options():
    """Build PDF/image pipeline options that stay on CPU with RapidOCR ONNX.

    Docling's default accelerator is ``auto``, which selects Apple MPS on
    Apple Silicon. Layout and TableFormer on MPS have produced spurious
    pictures and tables for digital PDFs that convert cleanly on CPU.
    RapidOCR's ONNX backend is preferred when onnxruntime is installed so
    OCR does not fall back to the Torch checkpoints that PyTorch 2.16
    refuses to load.
    """
    from docling.datamodel.accelerator_options import AcceleratorOptions
    from docling.datamodel.pipeline_options import PdfPipelineOptions

    options = PdfPipelineOptions(
        accelerator_options=AcceleratorOptions(device="cpu"),
    )
    try:
        import onnxruntime  # noqa: F401
        from docling.datamodel.pipeline_options import RapidOcrOptions

        options.ocr_options = RapidOcrOptions(backend="onnxruntime")
    except Exception:
        pass
    return options


def _document_converter():
    """Create a DocumentConverter, pinning CPU/ONNX when Docling options exist."""
    from docling.document_converter import DocumentConverter

    try:
        from docling.datamodel.base_models import InputFormat
        from docling.document_converter import ImageFormatOption, PdfFormatOption

        pipeline_options = _cpu_pipeline_options()
        return DocumentConverter(
            format_options={
                InputFormat.PDF: PdfFormatOption(pipeline_options=pipeline_options),
                InputFormat.IMAGE: ImageFormatOption(pipeline_options=pipeline_options),
            }
        )
    except Exception:
        return DocumentConverter()


class DoclingEngine(Engine):
    name = "docling"

    def can_handle(self, path: Path) -> bool:
        return path.suffix.lower() in SUPPORTED

    def convert(self, path: Path, image_mode: ImageMode) -> ConversionResult:
        if not self.can_handle(path):
            raise EngineError(f"docling cannot handle {path.suffix or 'unknown'}")
        try:
            from docling.document_converter import DocumentConverter  # noqa: F401
        except Exception as e:
            raise EngineError(f"Docling is not installed: {e}") from e

        try:
            converter = _document_converter()
            with upright_input(path) as source_path:
                result = converter.convert(str(source_path))
            return build_result(result.document, path, self.name, image_mode)
        except Exception as e:
            raise EngineError(f"Docling failed for {path}: {e}") from e

def export_document(doc, image_mode: ImageMode):
    """Serialize a Docling document, using the current serializer API where available."""
    # Use the current Docling serializer API where available.
    if image_mode == "referenced" and hasattr(doc, "export_to_markdown_with_images"):
        md, md_files = doc.export_to_markdown_with_images("referenced", "assets")
        html = None
        assets = {}
        for name, data in md_files:
            assets[PurePath(name).as_posix()] = data
        if hasattr(doc, "export_to_html_with_images"):
            html, html_files = doc.export_to_html_with_images("referenced", "assets")
            for name, data in html_files:
                assets[PurePath(name).as_posix()] = data
    elif image_mode == "embedded" and hasattr(doc, "export_to_markdown_with_images"):
        md, _ = doc.export_to_markdown_with_images("embedded", "assets")
        html = doc.export_to_html() if hasattr(doc, "export_to_html") else None
        assets = {}
    else:
        md = doc.export_to_markdown()
        html = doc.export_to_html() if hasattr(doc, "export_to_html") else None
        assets = {}
    return unescape_markdown(md), html, assets

def build_result(doc, path: Path, engine_name: str, image_mode: ImageMode) -> ConversionResult:
    """Turn a Docling document into this project's normalized conversion result."""
    md, html, assets = export_document(doc, image_mode)
    if path.suffix.lower() == ".pdf" and path.is_file():
        from ..pdf.layout import refine_pdf_html, refine_pdf_markdown

        md = refine_pdf_markdown(path, md)
        html = refine_pdf_html(path, html)
    json_text = json.dumps(doc.export_to_dict(), ensure_ascii=False, indent=2)
    return ConversionResult(
        source=path,
        engine=engine_name,
        markdown=md,
        html=html,
        json_text=json_text,
        text=markdown_to_text(md),
        assets=assets,
    )
