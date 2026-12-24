import shutil
import subprocess
import tempfile
from pathlib import Path
from .base import Engine, EngineError
from ..models import ConversionResult, ImageMode

# Optional Marker and MinerU CLIs can stall on a first-run model fetch. Bound
# every subprocess so a hung converter becomes an EngineError, not a silent wait.
ENGINE_TIMEOUT_SECONDS = 300


def _timeout_seconds() -> float:
    try:
        from ..conversion_control import current_timeout_seconds

        timeout = current_timeout_seconds()
    except Exception:
        timeout = float(ENGINE_TIMEOUT_SECONDS)
    if timeout <= 0:
        return float(ENGINE_TIMEOUT_SECONDS)
    return timeout


def _run_cli(cmd: list[str]) -> None:
    timeout = _timeout_seconds()
    try:
        subprocess.run(
            cmd,
            check=True,
            capture_output=True,
            text=True,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired as e:
        raise EngineError(
            f"Engine timed out after {timeout:g} seconds: {cmd[0]}"
        ) from e
    except subprocess.CalledProcessError as e:
        raise EngineError(e.stderr or str(e)) from e


class MarkerEngine(Engine):
    name = "marker"

    def can_handle(self, path: Path) -> bool:
        return path.suffix.lower() == ".pdf"

    def convert(self, path: Path, image_mode: ImageMode) -> ConversionResult:
        exe = shutil.which("marker_single") or shutil.which("marker")
        if not exe:
            raise EngineError("Marker CLI not found. Install marker-pdf.")
        with tempfile.TemporaryDirectory(prefix="document-converter-marker-") as tmp:
            outdir = Path(tmp)
            cmd = [exe, str(path), "--output_dir", str(outdir)]
            _run_cli(cmd)
            candidates = list(outdir.rglob("*.md"))
            if not candidates:
                raise EngineError("Marker completed but no Markdown output was found.")
            md_path = max(candidates, key=lambda p: p.stat().st_mtime)
            md = md_path.read_text(encoding="utf-8")
        return ConversionResult(source=path, engine=self.name, markdown=md,
                                text=md, warnings=["Marker fallback does not synthesize HTML/JSON."])

class MinerUEngine(Engine):
    name = "mineru"

    def can_handle(self, path: Path) -> bool:
        return path.suffix.lower() in {".pdf", ".png", ".jpg", ".jpeg", ".webp"}

    def convert(self, path: Path, image_mode: ImageMode) -> ConversionResult:
        # MinerU 4.x parses a file with `mineru-kit parse`. Its other command,
        # `mineru`, has no `kit` subcommand, and every `mineru` subcommand,
        # its own `parse` included, first prepares MinerU's usage telemetry; so
        # it is never called here. No --remote or --remote-url is passed, so
        # the document is parsed on this machine, not by a parse service.
        exe = shutil.which("mineru-kit")
        if not exe:
            raise EngineError("MinerU CLI not found. Install MinerU 4.x, which provides mineru-kit.")
        with tempfile.TemporaryDirectory(prefix="document-converter-mineru-") as tmp:
            outdir = Path(tmp)
            out_md = outdir / f"{path.stem}.md"
            cmd = [exe, "parse", str(path), "-o", str(out_md), "--tier", "standard"]
            _run_cli(cmd)
            if not out_md.exists():
                raise EngineError("MinerU completed but Markdown output was not found.")
            md = out_md.read_text(encoding="utf-8")
        return ConversionResult(source=path, engine=self.name, markdown=md,
                                text=md, warnings=["MinerU fallback output is currently consumed as Markdown."])
