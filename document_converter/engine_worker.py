"""Child-process entry point for isolated Docling engine conversions.

The parent starts this module with ``[sys.executable, "-m",
"document_converter.engine_worker", ...]``. Frozen PyInstaller apps must not
spawn this worker: the packaged launcher would re-enter the GUI. Isolation
therefore falls back to the in-process thread runner when ``sys.frozen`` is set.

DoclingEngine still pins the CPU accelerator and RapidOCR ONNX backend here, so
macOS Apple Silicon conversions keep the same clean layout path as in-process
runs.
"""

from __future__ import annotations

import argparse
import base64
import json
import sys
from pathlib import Path

from document_converter.engines.base import EngineError
from document_converter.models import ConversionResult


WORKER_ENGINES = ("docling", "docling-native", "docling-office")


def _engine_for(name: str):
    if name == "docling":
        from document_converter.engines.docling_engine import DoclingEngine

        return DoclingEngine()
    if name == "docling-native":
        from document_converter.engines.docling_native_engine import DoclingNativePdfEngine

        return DoclingNativePdfEngine()
    if name == "docling-office":
        from document_converter.engines.docling_office_engine import DoclingOfficeEngine

        return DoclingOfficeEngine()
    raise EngineError(f"Isolated worker cannot run engine: {name}")


def result_to_payload(result: ConversionResult) -> dict:
    assets = {
        str(name): base64.b64encode(data).decode("ascii")
        for name, data in (result.assets or {}).items()
    }
    metadata = {}
    for key, value in dict(result.metadata or {}).items():
        try:
            json.dumps(value)
        except TypeError:
            continue
        metadata[str(key)] = value
    return {
        "source": str(result.source),
        "engine": result.engine,
        "markdown": result.markdown,
        "html": result.html,
        "json_text": result.json_text,
        "text": result.text,
        "assets": assets,
        "warnings": list(result.warnings or []),
        "metadata": metadata,
    }


def payload_to_result(payload: dict, source: Path) -> ConversionResult:
    assets = {
        str(name): base64.b64decode(data)
        for name, data in dict(payload.get("assets") or {}).items()
    }
    return ConversionResult(
        source=source,
        engine=str(payload.get("engine") or ""),
        markdown=payload.get("markdown"),
        html=payload.get("html"),
        json_text=payload.get("json_text"),
        text=payload.get("text"),
        assets=assets,
        warnings=list(payload.get("warnings") or []),
        metadata=dict(payload.get("metadata") or {}),
    )


def run_worker(engine_name: str, path: Path, image_mode: str) -> ConversionResult:
    engine = _engine_for(engine_name)
    if not engine.can_handle(path):
        raise EngineError(f"{engine_name} cannot handle {path.suffix or 'unknown'}")
    return engine.convert(path, image_mode)  # type: ignore[arg-type]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="document_converter.engine_worker")
    parser.add_argument("--engine", required=True, choices=WORKER_ENGINES)
    parser.add_argument("--path", required=True)
    parser.add_argument("--image-mode", default="none", choices=("none", "referenced", "embedded"))
    parser.add_argument("--result", required=True)
    args = parser.parse_args(argv)

    result_path = Path(args.result)
    source = Path(args.path)
    try:
        result = run_worker(args.engine, source, args.image_mode)
        payload = {"ok": True, "result": result_to_payload(result)}
        code = 0
    except Exception as exc:
        payload = {"ok": False, "error": str(exc)}
        code = 1
    result_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return code


if __name__ == "__main__":
    sys.exit(main())
