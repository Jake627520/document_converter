from pathlib import Path
import json
import sys
import typer
from rich.console import Console
from rich.table import Table
from .pipeline import discover_inputs, process_batch, DEFAULT_PARALLEL, MAX_WORKER_LIMIT
from .detector import inspect_pdf
from .watcher import watch_directory, validate_watch_paths, validate_watch_interval
from .coverage import format_coverage_lines
from .limits import (
    DEFAULT_MAX_FILE_SIZE_MB,
    DEFAULT_MAX_PAGES,
    ResourceLimitError,
    check_input_bounds,
    default_engine_timeout_seconds,
)

app = typer.Typer(add_completion=False, no_args_is_help=True)
console = Console()


def _print_version(value: bool) -> None:
    if value:
        from . import __version__

        console.print(__version__, markup=False)
        raise typer.Exit()


@app.callback()
def _cli_root(
    version: bool = typer.Option(
        False,
        "--version",
        callback=_print_version,
        is_eager=True,
        help="Show the package version and exit.",
    ),
) -> None:
    """Local-first document conversion."""
    del version

@app.command()
def convert(
    source: Path = typer.Argument(..., exists=True, readable=True),
    to: list[str] = typer.Option(["md"], "--to", help="Outputs: md html json txt. Repeat --to."),
    output: Path = typer.Option(Path("./converted"), "--output", "-o"),
    engine: str = typer.Option("auto", "--engine", help="auto, docling, docling-native, docling-office, apple-vision, marker, mineru"),
    images: str = typer.Option("none", "--images", help="none, referenced, embedded"),
    clean: bool = typer.Option(False, "--clean", help="Clean up markdown formatting and page artifacts"),
    strip_page_numbers: bool = typer.Option(
        False,
        "--strip-page-numbers",
        help="With --clean, also drop lines holding only digits. Off by default because those lines "
             "are often table values rather than page numbers.",
    ),
    preserve_layout: bool = typer.Option(False, "--preserve-layout", help="Preserve raw page breaks and layout in markdown"),
    parallel: int = typer.Option(
        DEFAULT_PARALLEL,
        "--parallel",
        "-p",
        help=(
            f"Concurrent workers for batch conversion (1-{MAX_WORKER_LIMIT}; default {DEFAULT_PARALLEL}). "
            "Helps when converting many files; a single large PDF gains little because conversion is "
            "engine-bound (and under the GIL for in-process engines)."
        ),
    ),
    watch: bool = typer.Option(False, "--watch", help="Watch a directory for new or changed files"),
    watch_interval: float = typer.Option(1.0, "--watch-interval", help="Finite polling interval in seconds when --watch is enabled"),
    timeout: float = typer.Option(
        None,
        "--timeout",
        help="Seconds before an in-process engine conversion fails (default 300; 0 disables). Also DOCUMENT_CONVERTER_TIMEOUT.",
    ),
    max_pages: int = typer.Option(
        DEFAULT_MAX_PAGES,
        "--max-pages",
        help=f"Refuse PDFs with more pages than this (default {DEFAULT_MAX_PAGES}; 0 disables).",
    ),
    max_file_size_mb: float = typer.Option(
        DEFAULT_MAX_FILE_SIZE_MB,
        "--max-file-size-mb",
        help=f"Refuse inputs larger than this many MiB (default {DEFAULT_MAX_FILE_SIZE_MB:g}; 0 disables).",
    ),
    report: str = typer.Option(
        "text",
        "--report",
        help="text (default summary lines) or json (structured coverage report, no accuracy percentage).",
    ),
    mode: str = typer.Option(
        "balanced",
        "--mode",
        help=(
            "fast, balanced, or high-fidelity. Default balanced. "
            "An explicit --engine other than auto overrides mode routing."
        ),
    ),
    frontmatter: bool = typer.Option(
        False,
        "--frontmatter",
        help="Prepend YAML frontmatter with source, mode, engine, timestamp, coverage, and warnings.",
    ),
    obsidian: bool = typer.Option(
        False,
        "--obsidian",
        help="Write Obsidian/agent Markdown: YAML frontmatter plus the deterministic <stem>_assets folder when images are referenced.",
    ),
    clean_ocr: bool = typer.Option(
        False,
        "--clean-ocr",
        help="Opt-in OCR cleanup: strip repeated headers/footers and page numbers, repair hyphenation and CJK wraps, and normalize spacing.",
    ),
):
    """Convert local documents to Markdown/HTML/JSON/text."""
    valid = {"md", "html", "json", "txt"}
    bad = set(to) - valid
    if bad:
        raise typer.BadParameter(f"Unsupported output(s): {', '.join(sorted(bad))}")
    if engine not in {"auto", "text_direct", "docling", "docling-native", "docling-office", "apple-vision", "marker", "mineru"}:
        raise typer.BadParameter(
            "engine must be auto, text_direct, docling, docling-native, docling-office, apple-vision, marker, or mineru"
        )
    if images not in {"none", "referenced", "embedded"}:
        raise typer.BadParameter("images must be none, referenced, or embedded")
    if report not in {"text", "json"}:
        raise typer.BadParameter("--report must be text or json")
    if mode not in {"fast", "balanced", "high-fidelity"}:
        raise typer.BadParameter("--mode must be fast, balanced, or high-fidelity")
    if obsidian:
        frontmatter = True
    if timeout is None:
        timeout = default_engine_timeout_seconds()
    if timeout < 0:
        raise typer.BadParameter("--timeout cannot be negative")
    if max_pages < 0:
        raise typer.BadParameter("--max-pages cannot be negative")
    if max_file_size_mb < 0:
        raise typer.BadParameter("--max-file-size-mb cannot be negative")
    if parallel < 1:
        raise typer.BadParameter("--parallel must be at least 1")
    if parallel > MAX_WORKER_LIMIT:
        raise typer.BadParameter(f"--parallel cannot exceed the safe limit of {MAX_WORKER_LIMIT}")
    if watch:
        try:
            validate_watch_interval(watch, watch_interval)
            validate_watch_paths(source, output)
        except ValueError as exc:
            raise typer.BadParameter(str(exc)) from exc

        def report_watch_results(batch_results):
            for item in batch_results:
                if item["success"]:
                    console.print(f"[green]converted[/green] {item['path']}")
                    for warning in item.get("warnings", []):
                        console.print(f"[yellow]warning:[/yellow] {item['path']}: {warning}")
                else:
                    console.print(f"[red]failed[/red] {item['path']}: {item.get('error')}")

        try:
            watch_directory(
                source,
                output,
                interval=watch_interval,
                formats=to,
                engine_name=engine,
                image_mode=images,
                clean=clean,
                preserve_layout=preserve_layout,
                parallel=parallel,
                strip_bare_numbers=strip_page_numbers,
                timeout_seconds=timeout,
                max_pages=max_pages,
                max_file_size_mb=max_file_size_mb,
                mode=mode,
                frontmatter=frontmatter,
                obsidian=obsidian,
                clean_ocr=clean_ocr,
                on_results=report_watch_results,
            )
        except KeyboardInterrupt:
            console.print("Watch stopped.")
        return

    inputs = discover_inputs(source)
    batch_results = process_batch(
        inputs=inputs,
        output_dir=output,
        formats=to,
        engine_name=engine,
        image_mode=images,
        clean=clean,
        preserve_layout=preserve_layout,
        parallel=parallel,
        source_root=source,
        strip_bare_numbers=strip_page_numbers,
        timeout_seconds=timeout,
        max_pages=max_pages,
        max_file_size_mb=max_file_size_mb,
        mode=mode,
        frontmatter=frontmatter,
        obsidian=obsidian,
        clean_ocr=clean_ocr,
    )

    table = Table("Source", "Engine", "Type", "Outputs", "Status")
    json_reports = []
    for item in batch_results:
        path = item["path"]
        summary = (item.get("metadata") or {}).get("coverage_summary")
        if item["success"]:
            profile = item.get("metadata", {}).get("pdf_profile")
            doc_type = profile.classification if profile else path.suffix.lower()
            status = "OK"
            if item.get("warnings"):
                status = "OK (warnings)"
            table.add_row(str(path), item.get("engine", "-"), doc_type, ", ".join(to), status)
            for warning in item.get("warnings", []):
                console.print(f"[yellow]warning:[/yellow] {path}: {warning}")
            if summary and report == "text":
                for line in format_coverage_lines(summary):
                    console.print(line)
        else:
            table.add_row(str(path), "-", path.suffix.lower(), ", ".join(to), f"FAILED: {item.get('error')}")
        if summary:
            json_reports.append(summary)

    console.print(table)
    if report == "json":
        console.print(json.dumps({"files": json_reports}, ensure_ascii=False, indent=2), markup=False)
    if any(not item["success"] for item in batch_results):
        raise typer.Exit(code=1)

@app.command("inspect")
def inspect_cmd(
    source: Path = typer.Argument(..., exists=True, readable=True),
    max_pages: int = typer.Option(
        DEFAULT_MAX_PAGES,
        "--max-pages",
        help=f"Refuse PDFs with more pages than this (default {DEFAULT_MAX_PAGES}; 0 disables).",
    ),
    max_file_size_mb: float = typer.Option(
        DEFAULT_MAX_FILE_SIZE_MB,
        "--max-file-size-mb",
        help=f"Refuse inputs larger than this many MiB (default {DEFAULT_MAX_FILE_SIZE_MB:g}; 0 disables).",
    ),
):
    """Inspect whether a PDF has text layers or is scanned/image-based."""
    if max_pages < 0:
        raise typer.BadParameter("--max-pages cannot be negative")
    if max_file_size_mb < 0:
        raise typer.BadParameter("--max-file-size-mb cannot be negative")
    inputs = discover_inputs(source)
    table = Table()
    table.add_column("File", overflow="fold")
    table.add_column("Pages")
    table.add_column("Chars")
    table.add_column("Layer")
    table.add_column("Type")
    table.add_column("Tool")
    source_root = source if source.is_dir() else source.parent
    for path in inputs:
        display_path = path.relative_to(source_root).as_posix() if source.is_dir() else path.name
        if path.suffix.lower() == ".pdf":
            try:
                check_input_bounds(path, max_pages=max_pages, max_file_size_mb=max_file_size_mb)
                prof = inspect_pdf(path)
                table.add_row(
                    display_path,
                    str(prof.page_count),
                    str(prof.total_chars),
                    "Yes" if prof.has_text_layer else "No",
                    prof.classification,
                    prof.details.get("analyzer", "default"),
                )
            except ResourceLimitError as e:
                table.add_row(display_path, "-", "-", "-", f"ERROR: {e}", "-")
            except Exception as e:
                table.add_row(display_path, "-", "-", "-", f"ERROR: {e}", "-")
        else:
            table.add_row(display_path, "-", "-", "-", "non-pdf", "-")
    console.print(table)

@app.command("list-engines")
def list_engines():
    """Show available engines."""
    import shutil
    rows = [
        ("text_direct", "built-in (always available)", "UTF-8 Markdown / plain text"),
        ("docling", "pip install docling", "primary/local"),
        ("docling-native", 'pip install "docling-slim[convert-core,format-pdf]"', "model-free PDF text reader"),
        ("docling-office", 'pip install "docling-slim[convert-core,format-office]"', "model-free Office reader"),
        ("apple-vision", "pip install pyobjc-framework-Vision pypdfium2", "macOS built-in OCR"),
        ("marker", "pip install marker-pdf", "optional PDF fallback"),
        ("mineru", "pip install 'mineru>=4,<5'", "optional PDF/OCR fallback"),
    ]
    for name, install, role in rows:
        if name == "text_direct":
            found = "installed"
        else:
            found = "installed" if (
                # docling-slim alone provides the docling namespace; PDF reading
                # also needs docling-parse, and the full pipeline its layout models.
                (name == "docling" and all(map(_importable, ("docling.document_converter", "docling_parse", "docling_ibm_models")))) or
                (name == "docling-native" and all(map(_importable, ("docling.pipeline.native_pdf_pipeline", "docling_parse")))) or
                (name == "docling-office" and all(map(_importable, ("docling", "docx", "pptx", "openpyxl")))) or
                (name == "apple-vision" and sys.platform == "darwin" and _importable("Vision")) or
                (name == "marker" and shutil.which("marker_single")) or
                (name == "mineru" and shutil.which("mineru-kit"))
            ) else "not detected"
        # soft_wrap: an install command broken across lines reads as two commands.
        # markup=False: Rich would otherwise swallow an extras list such as
        # [convert-core,format-office] as a style tag.
        console.print(f"{name:14} {found:12} {role:26} {install}", soft_wrap=True, markup=False)

@app.command("mcp")
def mcp(
    allowed_root: list[Path] = typer.Option(
        [],
        "--allowed-root",
        help=(
            "Restrict MCP reads to this directory. Repeatable. "
            "Also DOCUMENT_CONVERTER_ALLOWED_ROOTS (os.pathsep-delimited). "
            "When unset, any local path remains readable."
        ),
    ),
):
    """Start a local stdio MCP server (JSON-RPC 2.0). No network listener."""
    from .mcp_server import configure_allowed_roots, serve

    configure_allowed_roots([str(path) for path in allowed_root])
    serve()

@app.command("web")
def web(
    port: int = typer.Option(8765, "--port", min=1024, max=65535, help="Local browser port (server binds only to 127.0.0.1)"),
):
    """Start the local browser workbench at http://127.0.0.1:<port>."""
    try:
        import uvicorn
    except ImportError as exc:
        raise typer.BadParameter('Install the web extra first: pip install -e ".[web]"') from exc
    from . import web_app

    config = uvicorn.Config(
        web_app.app, host="127.0.0.1", port=port, reload=False, access_log=False
    )
    server = uvicorn.Server(config)
    web_app.set_shutdown_callback(lambda: setattr(server, "should_exit", True))
    server.run()

def _importable(name: str) -> bool:
    try:
        __import__(name)
        return True
    except Exception:
        return False

if __name__ == "__main__":
    app()
