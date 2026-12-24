"""Local-first document converter."""

from importlib.metadata import PackageNotFoundError, version

try:
    __version__ = version("document-converter-skill")
except PackageNotFoundError:
    __version__ = "0.2.0"
