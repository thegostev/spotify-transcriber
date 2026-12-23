"""Tests that the README describes the current single-analyzer design."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

README_PATH = Path(__file__).resolve().parents[2] / "README.md"
PRODUCT_LINE_INDEX = 2
STALE_WORDING_PATTERNS = (
    re.compile(r"\bplan\s*1\b"),
    re.compile(r"\bplan\s*2\b"),
    re.compile(r"\bplan[12]\b"),
    re.compile(r"\bollama\b"),
    re.compile(r"\bclean(?:up|ed|ing|s)?\b"),
    re.compile(r"\bsummar(?:y|ies|ise|ised|ising|ize|ized|izing)\b"),
)

pytestmark = pytest.mark.xfail(strict=True, reason="LAG-1426")


def _readme_line(index: int) -> str:
    """Return the README line at the zero-based index."""
    return README_PATH.read_text(encoding="utf-8").splitlines()[index]


def _product_line() -> str:
    """Return the README product line under the title."""
    return _readme_line(PRODUCT_LINE_INDEX)


def test_readme_product_line_names_the_single_config_selected_analyzer() -> None:
    product_line = _product_line().lower()

    assert "one config-selected analyzer" in product_line
    assert "config.yaml" in product_line


def test_readme_has_no_legacy_plan_ollama_cleanup_or_summary_wording() -> None:
    readme = README_PATH.read_text(encoding="utf-8").lower()

    found = [pattern.pattern for pattern in STALE_WORDING_PATTERNS if pattern.search(readme)]
    assert not found, f"README still contains stale wording: {found}"
