import concurrent.futures
import hashlib
import tempfile
from pathlib import Path
from .engines.base import EngineError
from .engines.docling_engine import DoclingEngine
from .engines.docling_native_engine import DoclingNativePdfEngine
from .engines.docling_office_engine import DoclingOfficeEngine, OFFICE_SUFFIXES
from .engines.apple_vision_engine import AppleVisionOcrEngine
from .engines.command_engine import MarkerEngine, MinerUEngine
from .engines.text_direct_engine import TextDirectEngine
from .models import ConversionResult, ImageMode, no_text_recovered_message
from .detector import inspect_pdf, PdfProfile
from .pdf.hybrid_coverage import fill_uncovered_pdf_pages
from .pdf.ocr_recovery import (
    DEFAULT_MAX_OCR_FALLBACK_ATTEMPTS,
    DEFAULT_MAX_OCR_RETRIES,
    iter_fallback_engines,
    run_with_retries,
)
from .pdf.page_router import _write_single_page_pdf
from .writer import write_result
from .formats import SUPPORTED
from .conversion_control import (
    check_cancelled,
    conversion_scope,
    current_max_file_size_mb,
    current_max_pages,
    current_mode,
)
from .coverage import attach_coverage_summary
from .engine_watchdog import convert_with_watchdog
from .limits import check_input_bounds
from .modes import auto_engine_names, coverage_ocr_engine_names, high_fidelity_warnings

DEFAULT_PARALLEL = 1
MAX_WORKER_LIMIT = 4

def discover_inputs(source: Path) -> list[Path]:
    if source.is_file():
        return [source]
    if source.is_dir():
        return sorted(
            p for p in source.rglob("*")
            if p.is_file() and p.suffix.lower() in SUPPORTED
        )
    raise FileNotFoundError(source)

def choose_engine(name: str, path: Path, profile: PdfProfile | None = None, mode: str | None = None):
    engines = {
        "text_direct": TextDirectEngine(),
        "docling": DoclingEngine(),
        "docling-native": DoclingNativePdfEngine(),
        "docling-office": DoclingOfficeEngine(),
        "apple-vision": AppleVisionOcrEngine(),
        "marker": MarkerEngine(),
        "mineru": MinerUEngine(),
    }
    if name != "auto":
        if name not in engines:
            raise EngineError(f"Unknown engine: {name}")
        engine = engines[name]
        if not engine.can_handle(path):
            raise EngineError(f"{name} cannot handle {path.suffix}")
        return [engine]

    # Auto engine selection strategy. An explicit --engine (handled above)
    # always overrides mode routing.
    suffix = path.suffix.lower()
    is_pdf = suffix == ".pdf"
    is_image = suffix in {".png", ".jpg", ".jpeg", ".webp"}
    is_text = suffix in {".md", ".markdown", ".txt"}
    names = auto_engine_names(
        suffix=suffix,
        is_pdf=is_pdf,
        is_image=is_image,
        is_text=is_text,
        is_scanned=bool(profile and profile.is_scanned),
        is_office=suffix in OFFICE_SUFFIXES,
        mode=mode,
    )
    return [engines[item] for item in names if item in engines]

def _apply_pdf_profile_notes(result: ConversionResult, profile: PdfProfile | None) -> None:
    if not profile:
        return
    result.metadata["pdf_profile"] = profile
    if profile.classification == "scanned":
        result.warnings.append(
            f"Scanned PDF detected ({profile.page_count} pages, {profile.total_chars} text chars). "
            f"Text recovery depends on OCR support in the {result.engine} engine; "
            "check the output before relying on it."
        )
    elif profile.classification == "hybrid":
        result.warnings.append(
            f"Sparse text or mixed PDF detected ({profile.page_count} pages, {profile.total_chars} text chars). "
            f"Some content may require OCR support in the {result.engine} engine."
        )


def _inspect_pdf_profile(path: Path) -> PdfProfile | None:
    if path.suffix.lower() != ".pdf":
        return None
    try:
        return inspect_pdf(path)
    except Exception:
        return None


def _convert_with_engines(path: Path, engine_name: str, image_mode: ImageMode) -> ConversionResult:
    """Whole-document engine loop. Successful output is unchanged from the previous convert_one path."""
    profile = _inspect_pdf_profile(path)
    errors: list[str] = []
    failures: list[Exception] = []
    for engine in choose_engine(engine_name, path, profile=profile):
        try:
            result = convert_with_watchdog(engine, path, image_mode)
            _apply_pdf_profile_notes(result, profile)
            return result
        except Exception as e:
            errors.append(f"{engine.name}: {e}")
            failures.append(e)
    raise EngineError("All engines failed:\n" + "\n".join(errors), failures=failures)


def _pdf_page_count(path: Path) -> int:
    try:
        import pypdf

        return len(pypdf.PdfReader(str(path)).pages)
    except Exception:
        pass
    try:
        import fitz

        with fitz.open(str(path)) as doc:
            return len(doc)
    except Exception:
        return 0


def _convert_isolated_page(
    page_pdf: Path,
    engine_name: str,
    image_mode: ImageMode,
    page_number: int,
    warnings: list[str],
) -> ConversionResult:
    """Convert one isolated page PDF without re-entering convert_one recovery."""
    profile = _inspect_pdf_profile(page_pdf)
    errors: list[str] = []
    failures: list[Exception] = []
    engines = choose_engine(engine_name, page_pdf, profile=profile)
    for engine in iter_fallback_engines(engines, max_attempts=DEFAULT_MAX_OCR_FALLBACK_ATTEMPTS):
        if not engine.can_handle(page_pdf):
            continue

        def _once(current=engine) -> ConversionResult:
            return convert_with_watchdog(current, page_pdf, image_mode)

        def _on_retry(
            retry_number: int,
            max_retries: int,
            exc: Exception,
            current=engine,
        ) -> None:
            warnings.append(
                f"page {page_number} retry {retry_number}/{max_retries}: {current.name}: {exc}"
            )

        try:
            result = run_with_retries(
                _once,
                max_retries=DEFAULT_MAX_OCR_RETRIES,
                on_retry=_on_retry,
            )
            _apply_pdf_profile_notes(result, profile)
            return result
        except Exception as e:
            errors.append(f"{engine.name}: {e}")
            failures.append(e)
    detail = "\n".join(errors) if errors else "no engine available"
    raise EngineError("All engines failed:\n" + detail, failures=failures)


def recover_failed_pdf_via_pages(
    path: Path,
    engine_name: str,
    image_mode: ImageMode,
    original_error: EngineError,
) -> ConversionResult | None:
    """Recover a failed whole-document PDF by converting isolated pages.

    Uses the same engine selection as convert_one for each single-page PDF.
    Does not call convert_one, route_pdf_pages, or native pypdf extraction.
    Per-page Docling JSON cannot be merged into a faithful document export, so
    json_text is left unset and that limitation is recorded in metadata.
    """
    try:
        page_count = _pdf_page_count(path)
    except Exception:
        return None
    if page_count < 1:
        return None

    markdown_parts: list[str] = []
    text_parts: list[str] = []
    html_parts: list[str] = []
    html_faithful = True
    assets: dict[str, bytes] = {}
    warnings: list[str] = [
        "Whole-document PDF conversion failed; recovered pages independently."
    ]
    engines_used: list[str] = []
    recovered_pages: list[int] = []
    failed_pages: list[int] = []

    with tempfile.TemporaryDirectory() as tmp_dir:
        tmp_root = Path(tmp_dir)
        for page_number in range(1, page_count + 1):
            page_pdf = tmp_root / f"page_{page_number}.pdf"
            try:
                _write_single_page_pdf(path, page_number, page_pdf)
            except Exception as exc:
                failed_pages.append(page_number)
                warnings.append(f"page {page_number} failed: {exc}")
                continue
            try:
                page_result = _convert_isolated_page(
                    page_pdf,
                    engine_name,
                    image_mode,
                    page_number,
                    warnings,
                )
            except Exception as exc:
                failed_pages.append(page_number)
                warnings.append(f"page {page_number} failed: {exc}")
                continue

            recovered_pages.append(page_number)
            if page_result.engine and page_result.engine not in engines_used:
                engines_used.append(page_result.engine)
            if page_result.markdown:
                markdown_parts.append(page_result.markdown)
            if page_result.text:
                text_parts.append(page_result.text)
            if page_result.html:
                html_parts.append(page_result.html)
            else:
                html_faithful = False
            assets.update(page_result.assets)
            for warning in page_result.warnings:
                if warning not in warnings:
                    warnings.append(warning)

    markdown = "\n\n".join(part for part in markdown_parts if part.strip())
    text = "\n\n".join(part for part in text_parts if part.strip())
    html = "\n".join(html_parts) if html_faithful and html_parts else None
    engine = ",".join(engines_used) if engines_used else "page-recovery"
    result = ConversionResult(
        source=path,
        engine=engine,
        markdown=markdown or None,
        text=text or None,
        html=html,
        # Concatenating page-level JSON would invent a document structure that
        # no engine actually produced. Keep honest markdown/text instead.
        json_text=None,
        assets=assets,
        warnings=warnings,
        metadata={
            "page_recovery": True,
            "page_recovery_pages": recovered_pages,
            "page_recovery_failed_pages": failed_pages,
            "page_recovery_json": (
                "omitted; per-page conversion JSON cannot be assembled into a "
                "faithful whole-document export"
            ),
            "page_recovery_original_error": str(original_error),
        },
    )
    profile = _inspect_pdf_profile(path)
    if profile:
        result.metadata["pdf_profile"] = profile
    if not result.has_recovered_text():
        return None
    return result


def _ocr_engines_for_coverage(path: Path) -> list:
    catalog = {
        "docling": DoclingEngine(),
        "mineru": MinerUEngine(),
        "marker": MarkerEngine(),
        "apple-vision": AppleVisionOcrEngine(),
    }
    engines = [catalog[name] for name in coverage_ocr_engine_names() if name in catalog]
    available = []
    for engine in engines:
        try:
            if engine.can_handle(path):
                available.append(engine)
        except Exception:
            continue
    return available


def convert_one(path: Path, engine_name: str, image_mode: ImageMode) -> ConversionResult:
    if not path.exists():
        raise FileNotFoundError(f"Input file not found: {path}")

    check_cancelled()
    check_input_bounds(
        path,
        max_pages=current_max_pages(),
        max_file_size_mb=current_max_file_size_mb(),
    )

    def _run() -> ConversionResult:
        try:
            result = _convert_with_engines(path, engine_name, image_mode)
            result.metadata["mode"] = current_mode()
            if engine_name == "auto" and current_mode() == "high-fidelity":
                for warning in high_fidelity_warnings():
                    if warning not in result.warnings:
                        result.warnings.append(warning)
            if path.suffix.lower() == ".pdf":
                native_engine = DoclingNativePdfEngine() if result.engine == "docling-native" else None
                result = fill_uncovered_pdf_pages(
                    path,
                    result,
                    ocr_engines=_ocr_engines_for_coverage(path),
                    native_engine=native_engine,
                )
            return attach_coverage_summary(path, result)
        except EngineError as exc:
            # Successful whole-document conversion already returned. Page recovery
            # runs only after every selected engine failed, and only for PDFs.
            if path.suffix.lower() == ".pdf" and str(exc).startswith("All engines failed"):
                recovered = recover_failed_pdf_via_pages(
                    path,
                    engine_name,
                    image_mode,
                    original_error=exc,
                )
                if recovered is not None:
                    recovered.metadata["mode"] = current_mode()
                    return attach_coverage_summary(path, recovered)
            raise

    from .conversion_control import _deadline

    if _deadline.get() is None:
        with conversion_scope(
            max_pages=current_max_pages(),
            max_file_size_mb=current_max_file_size_mb(),
            mode=current_mode(),
        ):
            check_input_bounds(
                path,
                max_pages=current_max_pages(),
                max_file_size_mb=current_max_file_size_mb(),
            )
            return _run()
    return _run()

def _process_single_item(
    path: Path,
    output_dir: Path,
    formats: list[str],
    engine_name: str,
    image_mode: str,
    clean: bool,
    preserve_layout: bool,
    source_root: Path | None,
    output_stem: str,
    strip_bare_numbers: bool = False,
    timeout_seconds: float | None = None,
    max_pages: int | None = None,
    max_file_size_mb: float | None = None,
    mode: str = "balanced",
    frontmatter: bool = False,
    obsidian: bool = False,
    clean_ocr: bool = False,
) -> dict:
    rel_parent = path.parent.relative_to(source_root) if (source_root and source_root.is_dir()) else Path(".")
    target_outdir = output_dir / rel_parent
    try:
        with conversion_scope(
            timeout_seconds=timeout_seconds,
            max_pages=max_pages,
            max_file_size_mb=max_file_size_mb,
            mode=mode,
        ):
            result = convert_one(path, engine_name, image_mode)
        if not result.has_recovered_text():
            return {
                "path": path,
                "success": False,
                "engine": result.engine,
                "error": no_text_recovered_message(result),
                "warnings": list(result.warnings),
                "metadata": dict(result.metadata),
            }
        write_result(
            result=result,
            output_dir=target_outdir,
            formats=formats,
            clean=clean,
            preserve_layout=preserve_layout,
            output_stem=output_stem,
            image_mode=image_mode,
            strip_bare_numbers=strip_bare_numbers,
            frontmatter=frontmatter or obsidian,
            obsidian=obsidian,
            mode=mode,
            clean_ocr=clean_ocr,
        )
        return {
            "path": path,
            "success": True,
            "engine": result.engine,
            "warnings": result.warnings,
            "metadata": result.metadata,
        }
    except Exception as exc:
        from .conversion_control import ConversionControlError

        error = str(exc)
        if isinstance(exc, ConversionControlError):
            error = str(exc)
        return {
            "path": path,
            "success": False,
            "error": error,
            "warnings": [],
            "metadata": {},
        }

def process_batch(
    inputs: list[Path],
    output_dir: Path,
    formats: list[str],
    engine_name: str = "auto",
    image_mode: str = "none",
    clean: bool = False,
    preserve_layout: bool = False,
    parallel: int = DEFAULT_PARALLEL,
    source_root: Path | None = None,
    strip_bare_numbers: bool = False,
    timeout_seconds: float | None = None,
    max_pages: int | None = None,
    max_file_size_mb: float | None = None,
    mode: str = "balanced",
    frontmatter: bool = False,
    obsidian: bool = False,
    clean_ocr: bool = False,
) -> list[dict]:
    """
    Process a list of input documents sequentially or in parallel.
    Fault-tolerant: individual file errors do not abort the overall batch.
    Rejects unsafe worker counts instead of silently increasing or clamping them.
    """
    if parallel < 1 or parallel > MAX_WORKER_LIMIT:
        raise ValueError(f"parallel must be between 1 and {MAX_WORKER_LIMIT}")

    # Preserve nested source directories. If inputs would otherwise target the
    # same output stem, add the extension and, for remaining collisions, a
    # stable digest of the source identity.
    output_stems: dict[Path, str] = {}
    groups: dict[tuple[str, str], list[Path]] = {}
    source_is_dir = source_root is not None and source_root.is_dir()
    for path in inputs:
        rel_path = path.relative_to(source_root) if source_is_dir else Path(path.name)
        # macOS commonly uses case-insensitive filesystems. Group the normalized
        # destination before assigning names so case-only variants cannot race
        # to write the same file when no source_root is supplied.
        output_parent = rel_path.parent.as_posix().casefold()
        groups.setdefault((output_parent, path.stem.casefold()), []).append(path)

    for paths in groups.values():
        if len(paths) == 1:
            output_stems[paths[0]] = paths[0].stem
            continue
        paths = sorted(paths, key=lambda item: (item.as_posix().casefold(), item.as_posix()))
        stem = paths[0].stem
        candidates: dict[str, list[Path]] = {}
        for path in paths:
            candidates.setdefault(f"{stem}_{path.suffix.lower().lstrip('.')}", []).append(path)
        for candidate, colliding_paths in candidates.items():
            for path in colliding_paths:
                identity = (
                    path.relative_to(source_root).as_posix()
                    if source_is_dir
                    else path.as_posix()
                )
                digest = hashlib.sha256(identity.encode("utf-8")).hexdigest()[:8]
                output_stems[path] = (
                    candidate if len(colliding_paths) == 1 else f"{candidate}_{digest}"
                )

    if parallel == 1 or len(inputs) <= 1:
        # Sequential execution
        return [
            _process_single_item(
                path=p,
                output_dir=output_dir,
                formats=formats,
                engine_name=engine_name,
                image_mode=image_mode,
                clean=clean,
                preserve_layout=preserve_layout,
                source_root=source_root,
                output_stem=output_stems[p],
                strip_bare_numbers=strip_bare_numbers,
                timeout_seconds=timeout_seconds,
                max_pages=max_pages,
                max_file_size_mb=max_file_size_mb,
                mode=mode,
                frontmatter=frontmatter,
                obsidian=obsidian,
                clean_ocr=clean_ocr,
            )
            for p in inputs
        ]

    # Parallel execution with a hard resource-safe worker limit.
    workers = parallel
    results = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as executor:
        future_to_path = {
            executor.submit(
                _process_single_item,
                p,
                output_dir,
                formats,
                engine_name,
                image_mode,
                clean,
                preserve_layout,
                source_root,
                output_stems[p],
                strip_bare_numbers,
                timeout_seconds,
                max_pages,
                max_file_size_mb,
                mode,
                frontmatter,
                obsidian,
                clean_ocr,
            ): p
            for p in inputs
        }
        for future in concurrent.futures.as_completed(future_to_path):
            results.append(future.result())

    # Return results sorted by input path order
    path_order = {p: i for i, p in enumerate(inputs)}
    results.sort(key=lambda r: path_order.get(r["path"], 0))
    return results
