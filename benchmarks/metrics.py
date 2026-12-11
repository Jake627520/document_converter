"""Edit-distance metrics (CER and WER) for local synthetic OCR/PDF benchmarks.

Metric definitions:
- CER (Character Error Rate):
    ``(substitutions + deletions + insertions) / len(reference)``
    using standard Levenshtein edit distance over Unicode code points.
    If ``reference`` is empty: returns ``0.0`` when ``hypothesis`` is also
    empty, otherwise ``1.0``.
- WER (Word Error Rate):
    Same formula applied to token sequences produced by splitting on Unicode
    whitespace (``str.split()``). No Chinese word segmenter is used.
    WER is not a fair word-level metric for Chinese/Japanese text without
    whitespace word boundaries; use CER for CJK evaluation.
    If ``reference`` has no tokens: returns ``0.0`` when ``hypothesis`` also
    has no tokens, otherwise ``1.0``.
"""
from __future__ import annotations

import unicodedata
from collections.abc import Sequence
from typing import Literal, TypeVar

_T = TypeVar("_T")
UnicodeNormForm = Literal["NFC", "NFD", "NFKC", "NFKD"]
_VALID_NORM_FORMS = frozenset({"NFC", "NFD", "NFKC", "NFKD"})

METRIC_DEFINITIONS: dict[str, str] = {
    "cer": (
        "Character Error Rate = (substitutions + deletions + insertions) / "
        "number of ground-truth characters using Levenshtein edit distance. "
        "Empty ground truth yields 0.0 if hypothesis is also empty, else 1.0."
    ),
    "wer": (
        "Word Error Rate = (substitutions + deletions + insertions) / "
        "number of ground-truth tokens after splitting on Unicode whitespace "
        "(str.split()). No Chinese word segmenter is used; WER is not a fair "
        "Chinese word-level metric—use CER for CJK."
    ),
}


def edit_distance(reference: Sequence[_T], hypothesis: Sequence[_T]) -> int:
    """Compute Levenshtein edit distance between two sequences."""
    n = len(reference)
    m = len(hypothesis)
    if n == 0:
        return m
    if m == 0:
        return n

    prev = list(range(m + 1))
    curr = [0] * (m + 1)
    for i in range(1, n + 1):
        curr[0] = i
        ref_item = reference[i - 1]
        for j in range(1, m + 1):
            cost = 0 if ref_item == hypothesis[j - 1] else 1
            curr[j] = min(
                prev[j] + 1,        # deletion
                curr[j - 1] + 1,    # insertion
                prev[j - 1] + cost, # substitution
            )
        prev, curr = curr, prev
    return prev[m]


def normalize_unicode(text: str, form: UnicodeNormForm = "NFC") -> str:
    """Normalize Unicode text using the specified form (NFC, NFD, NFKC, or NFKD)."""
    if form not in _VALID_NORM_FORMS:
        raise ValueError(f"Unsupported Unicode normalization form: {form!r}")
    return unicodedata.normalize(form, text)


def tokenize_words(text: str) -> list[str]:
    """Split text into word tokens on Unicode whitespace (no CJK segmenter)."""
    return text.split()


def character_error_rate(
    reference: str,
    hypothesis: str,
    *,
    normalize: UnicodeNormForm | None = None,
) -> float:
    """Compute Character Error Rate (CER) against ground-truth text.

    When ``normalize`` is provided (e.g. ``"NFC"`` or ``"NFKC"``), both
    ``reference`` and ``hypothesis`` are Unicode-normalized before computing
    Levenshtein edit distance.
    """
    if normalize is not None:
        reference = normalize_unicode(reference, normalize)
        hypothesis = normalize_unicode(hypothesis, normalize)
    if not reference:
        return 0.0 if not hypothesis else 1.0
    return edit_distance(reference, hypothesis) / len(reference)


def word_error_rate(
    reference: str,
    hypothesis: str,
    *,
    normalize: UnicodeNormForm | None = None,
) -> float:
    """Compute Word Error Rate (WER) using Unicode whitespace tokenization."""
    if normalize is not None:
        reference = normalize_unicode(reference, normalize)
        hypothesis = normalize_unicode(hypothesis, normalize)
    ref_tokens = tokenize_words(reference)
    hyp_tokens = tokenize_words(hypothesis)
    if not ref_tokens:
        return 0.0 if not hyp_tokens else 1.0
    return edit_distance(ref_tokens, hyp_tokens) / len(ref_tokens)


# Short aliases for convenience
cer = character_error_rate
wer = word_error_rate
