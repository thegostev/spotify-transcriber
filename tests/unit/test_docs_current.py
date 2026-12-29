"""Tests that the README and PRD describe the current single-analyzer design."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
README_PATH = REPO_ROOT / "README.md"
PRD_PATH = REPO_ROOT / "docs" / "prd.md"
PODCAST_MODE_PATH = REPO_ROOT / "docs" / "superwhisper-podcast-mode.md"
PRODUCT_LINE_INDEX = 2
STALE_WORDING_PATTERNS = (
    re.compile(r"\bplan\s*1\b"),
    re.compile(r"\bplan\s*2\b"),
    re.compile(r"\bplan[12]\b"),
    re.compile(r"\bollama\b"),
    re.compile(r"\bclean(?:up|ed|ing|s)?\b"),
    re.compile(r"\bsummar(?:y|ies|ise|ised|ising|ize|ized|izing)\b"),
)


def _readme_line(index: int) -> str:
    """Return the README line at the zero-based index."""
    return README_PATH.read_text(encoding="utf-8").splitlines()[index]


def _product_line() -> str:
    """Return the README product line under the title."""
    return _readme_line(PRODUCT_LINE_INDEX)


def _section(text: str, heading: str) -> str:
    """Return the body under a level-two Markdown heading, up to the next heading."""
    match = re.search(rf"^## {re.escape(heading)}[^\n]*\n(.*?)(?=^## |\Z)", text, re.MULTILINE | re.DOTALL)
    assert match, f"missing section: {heading}"
    return match.group(1)


def _prd_section(heading: str) -> str:
    """Return one section of the PRD document."""
    return _section(PRD_PATH.read_text(encoding="utf-8"), heading)


def _prd_user_story(number: int) -> str:
    """Return the lower-cased text of one numbered user story."""
    stories = _prd_section("User stories")
    match = re.search(rf"^{number}\.\s+(.*?)(?=^\d+\.\s|\Z)", stories, re.MULTILINE | re.DOTALL)
    assert match, f"missing user story {number}"
    return match.group(1).lower()


def test_readme_product_line_names_the_single_config_selected_analyzer() -> None:
    product_line = _product_line().lower()

    assert "one config-selected analyzer" in product_line
    assert "config.yaml" in product_line


@pytest.mark.parametrize("path", [README_PATH, PRD_PATH], ids=["readme", "prd"])
def test_docs_have_no_legacy_plan_ollama_cleanup_or_summary_wording(path: Path) -> None:
    text = path.read_text(encoding="utf-8").lower()

    found = [pattern.pattern for pattern in STALE_WORDING_PATTERNS if pattern.search(text)]
    assert not found, f"{path.name} still contains stale wording: {found}"


def test_prd_solution_states_one_config_selected_analyzer_and_the_note_pair() -> None:
    solution = _prd_section("Solution").lower()

    assert "one config-selected analyzer" in solution
    assert "config.yaml" in solution
    for backend in ("superwhisper", "command", "module"):
        assert backend in solution
    assert "episode note" in solution
    assert "analysis note" in solution


def test_prd_audience_centres_on_the_configurable_analyzer() -> None:
    audience = _prd_section("Audience").lower()

    assert "config.yaml" in audience
    assert "analyzer" in audience
    assert "command" in audience and "module" in audience


def test_prd_user_story_3_has_a_transcript_and_analysis_note_without_cleaned_wording() -> None:
    story = _prd_user_story(3)

    assert "episode note" in story
    assert "transcript" in story
    assert "analysis note" in story
    assert "cleaned" not in story


def test_prd_user_story_8_picks_one_analyzer_without_a_plan_fallback() -> None:
    story = _prd_user_story(8)

    assert "analyzer" in story
    assert "config.yaml" in story
    assert "plan" not in story
    assert "mlx" not in story
    assert "fallback" not in story


def test_prd_out_of_scope_matches_what_main_does_not_do() -> None:
    scope = _prd_section("Out of scope").lower()

    for item in (
        "speaker labels",
        "following a show",
        "back catalogue",
        "spotify-exclusive",
        "automatic fallback",
        "failure note",
    ):
        assert item in scope


def _prd_implementation_decisions() -> str:
    """Return the lower-cased Implementation decisions section of the PRD."""
    return _prd_section("Implementation decisions").lower()


def test_prd_implementation_decisions_name_the_three_analyzer_backends() -> None:
    decisions = _prd_implementation_decisions()

    assert "config.yaml" in decisions
    assert "analyzer.backend" in decisions
    for backend in ("superwhisper", "command", "module"):
        assert f"`{backend}`" in decisions


def test_prd_implementation_decisions_make_superwhisper_podcast_mode_the_default() -> None:
    decisions = _prd_implementation_decisions()

    assert "default" in decisions
    assert "podcast mode" in decisions
    assert "mode_key" in decisions


def test_prd_implementation_decisions_describe_rawresult_and_llmresult_passthrough() -> None:
    decisions = _prd_implementation_decisions()

    assert "rawresult" in decisions
    assert "llmresult" in decisions
    assert "passthrough" in decisions
    assert "one pass" in decisions


def test_prd_implementation_decisions_make_the_analysis_note_optional() -> None:
    decisions = _prd_implementation_decisions()

    assert "optional analysis note" in decisions
    assert "only when" in decisions
    assert "no analysis note" in decisions


def test_prd_implementation_decisions_cover_segments_and_timestamps() -> None:
    decisions = _prd_implementation_decisions()

    for item in ("segments", "word-level", "20-40", "[hh:mm:ss]", "00:00:00", "timestamps"):
        assert item in decisions


def test_prd_implementation_decisions_list_the_failure_reasons() -> None:
    decisions = _prd_implementation_decisions()

    for reason in ("`unmatched`", "`download`", "`analyzer`", "`write`"):
        assert reason in decisions
    assert "failure note" in decisions


def test_prd_implementation_decisions_replace_the_speech_to_text_and_text_pass_bullets() -> None:
    decisions = _prd_implementation_decisions()

    assert "speech-to-text" not in decisions
    assert "text pass" not in decisions
    assert "text-pass" not in decisions


def _prd_testing_decisions() -> str:
    """Return the lower-cased Testing decisions section of the PRD."""
    return _prd_section("Testing decisions").lower()


def _prd_further_notes() -> str:
    """Return the lower-cased Further notes section of the PRD."""
    return _prd_section("Further notes").lower()


def _podcast_mode_doc() -> str:
    """Return the lower-cased Superwhisper Podcast mode document."""
    return PODCAST_MODE_PATH.read_text(encoding="utf-8").lower()


def test_prd_testing_decisions_describe_the_test_layout_and_recorded_fixtures() -> None:
    decisions = _prd_testing_decisions()

    for folder in ("tests/unit", "tests/integration", "tests/contract"):
        assert folder in decisions
    assert "tests/fixtures" in decisions
    assert "recorded fixtures" in decisions


def test_prd_testing_decisions_describe_the_slow_marker() -> None:
    decisions = _prd_testing_decisions()

    assert "`slow`" in decisions
    assert "skipped by default" in decisions


@pytest.mark.xfail(strict=True, reason="LAG-1429")
def test_prd_testing_decisions_use_fakes_instead_of_speech_engine_fixtures() -> None:
    decisions = _prd_testing_decisions()

    assert "meta.json" not in decisions
    assert "fake `superwhisper_client`" in decisions
    assert "`command`" in decisions
    assert "`module`" in decisions


def test_prd_further_notes_drop_the_lfm3_audio_quality_question() -> None:
    notes = _prd_further_notes()

    assert "lfm3" not in notes
    assert "good enough" not in notes


@pytest.mark.xfail(strict=True, reason="LAG-1429")
def test_prd_further_notes_carry_the_long_file_limit_like_the_podcast_mode_doc() -> None:
    notes = _prd_further_notes()
    doc = _podcast_mode_doc()

    for text in (notes, doc):
        assert "15 minutes" in text
        assert "nova 3" in text
        assert "60-minute" in text
        assert "70,296" in text
    assert "docs/superwhisper-podcast-mode.md" in notes


@pytest.mark.xfail(strict=True, reason="LAG-1429")
@pytest.mark.parametrize("which", ["prd", "mode_doc"])
def test_prd_and_podcast_mode_doc_agree_on_what_the_mode_emits(which: str) -> None:
    text = _prd_implementation_decisions() if which == "prd" else _podcast_mode_doc()

    assert "rawresult" in text
    assert "llmresult" in text
    assert "one pass" in text
    assert "passthrough" in text
    assert "neither rewritten by podscribe" in text
    for key in ("title", "podcast", "guest", "host", "topics"):
        assert key in text
    assert "metadata block" in text
    assert "promoted into" in text
    assert "`category:`" in text
    assert "`filename:`" in text
    assert "header lines" in text
