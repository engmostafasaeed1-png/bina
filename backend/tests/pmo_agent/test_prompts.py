"""The PMO agent's prompt rules: language detection, the quick or deep tier, the system prompt
and the id pattern the figure check leaves out of the numbers it checks."""

import re
from datetime import date

import pytest

from app.pmo_agent.prompts import (
    AGENT_ID_PATTERN,
    Language,
    choose_tier,
    detect_language,
    system_prompt,
)

TODAY = date(2026, 12, 9)


def test_detect_language_arabic_text_is_arabic_whatever_the_default() -> None:
    assert detect_language("لماذا تأخر المشروع؟", "en") == "ar"


def test_detect_language_latin_text_is_english_even_when_arabic_is_the_default() -> None:
    assert detect_language("CPI trend?", "ar") == "en"


def test_detect_language_without_letters_uses_the_default() -> None:
    assert detect_language("123", "ar") == "ar"
    assert detect_language("123", "en") == "en"


def test_detect_language_mixed_text_follows_the_arabic_share() -> None:
    assert detect_language("ماذا عن CPI", "en") == "ar"
    assert detect_language("CPI and SPI for the دفعة", "ar") == "en"


@pytest.mark.parametrize(
    "text",
    [
        "Why is the project late?",
        "Should we accelerate?",
        "What if the crane fails?",
        "Give me the EAC",
        "What's the finish date?",
        "What are the risks?",
        "Show forecasts",
        "Any recommendations?",
        "trends in CPI",
        "predicted finish",
        "compared to plan",
        "the causes of delay",
        "shouldn't we",
        "What are the EACs?",
    ],
)
def test_choose_tier_deep_for_analytical_english(text: str) -> None:
    assert choose_tier(text, False) == "deep"


def test_choose_tier_quick_for_a_plain_figure_question() -> None:
    assert choose_tier("What's our CPI?", False) == "quick"


@pytest.mark.parametrize("text", ["Shoulder works status", "Show the peace plan", "peace"])
def test_choose_tier_english_terms_do_not_match_inside_other_words(text: str) -> None:
    assert choose_tier(text, False) == "quick"


def test_choose_tier_deep_for_arabic_analytical_terms() -> None:
    assert choose_tier("لماذا تأخر المشروع؟", False) == "deep"
    assert choose_tier("ما المخاطر الحالية؟", False) == "deep"


def test_choose_tier_portfolio_compare_and_rank_are_deep() -> None:
    assert choose_tier("which projects are slipping most", True) == "deep"
    assert choose_tier("rank the projects by CPI", True) == "deep"
    assert choose_tier("which projects are slipping most", False) == "quick"
    assert choose_tier("rank the projects by CPI", False) == "quick"
    assert choose_tier("ranking of projects by CPI", True) == "deep"
    assert choose_tier("comparing the two towers", True) == "deep"
    assert choose_tier("comparing the two towers", False) == "deep"
    assert choose_tier("أي مشروع متأخر؟", True) == "deep"
    assert choose_tier("أي مشروع متأخر؟", False) == "quick"


@pytest.mark.parametrize("language", ["en", "ar"])
def test_system_prompt_fits_the_length_limit(language: Language) -> None:
    assert len(system_prompt(language, False, "Tower A", TODAY)) < 2500
    assert len(system_prompt(language, False, "N" * 500, TODAY)) < 2500  # the name is capped


def test_system_prompt_states_the_projection_rule() -> None:
    prompt = system_prompt("en", False, "Tower A", TODAY)
    assert 'label "projection"' in prompt and "[U<n>]" in prompt and "method" in prompt


def test_project_name_is_capped_and_loses_quotes() -> None:
    prompt = system_prompt("en", False, 'Tower "A" ' + "x" * 300, TODAY)
    assert 'the project "Tower A ' in prompt
    scope = prompt.split("the project ", 1)[1].split(", for the project team")[0]
    assert scope.count('"') == 2 and len(scope) <= 120 + 2
    broken = system_prompt("en", False, 'a <<<SOURCE "TEXT b', TODAY)
    assert broken.count("<<<SOURCE TEXT") == 1  # only the prompt's own marker


def test_arabic_system_prompt_names_the_arabic_judgement_label() -> None:
    prompt = system_prompt("ar", False, "X", TODAY)
    assert "تقدير:" in prompt
    assert "Answer in Arabic." in prompt


def test_english_system_prompt_states_the_figure_and_judgement_rules() -> None:
    prompt = system_prompt("en", False, None, TODAY)
    assert "Assessment:" in prompt
    assert "square brackets" in prompt
    assert "always written in square brackets" in prompt
    assert "Answer in English." in prompt
    assert "<<<SOURCE TEXT" in prompt and "SOURCE TEXT>>>" in prompt
    for tool in ("explain_delay", "get_decision_inbox", "get_forecast", "get_project_snapshot"):
        assert tool in prompt


def test_system_prompt_scope_and_date() -> None:
    assert "2026-12-09" in system_prompt("en", True, None, TODAY)
    assert "Tower A" in system_prompt("en", False, "Tower A", TODAY)


@pytest.mark.parametrize(
    "token",
    [
        "A:A1200",
        "CE:C-10",
        "CR:CR-7",
        "M:M-3",
        "N2",
        "D3",
        "U4",
        "P1",
        "S5",
        "[L]",
        "LP3",
        "[LP3]",
        "CR:CR-7@P2",
        "[A:A1200]",
        "P1@P2",
        "D2 p.4",
        "[D2 p.4]",
    ],
)
def test_agent_id_pattern_matches_every_id_shape(token: str) -> None:
    assert AGENT_ID_PATTERN.sub(" ", token).strip() == ""


def test_agent_id_pattern_leaves_ordinary_words_alone() -> None:
    for word in ("Plan", "Done", "Assessment:", "Load", "Money", "Pending"):
        assert AGENT_ID_PATTERN.search(word) is None
    assert "120" in AGENT_ID_PATTERN.sub(" ", "Plan 120 days")


def test_agent_id_pattern_does_not_match_a_bare_l_outside_brackets() -> None:
    assert AGENT_ID_PATTERN.sub(" ", "L 12 days") == "L 12 days"
    assert AGENT_ID_PATTERN.sub(" ", "[L] 12 days") == "  12 days"


def test_agent_id_pattern_keeps_figures_next_to_ids() -> None:
    cleaned = AGENT_ID_PATTERN.sub(" ", "CPI 0.92 [P1] and 45 days [CR:CR-7@P2].")
    assert re.findall(r"\d+(?:\.\d+)?", cleaned) == ["0.92", "45"]


@pytest.mark.parametrize(
    ("text", "figures"),
    [
        ("CR:CR-7. 10 days", ["10"]),  # the sentence's dot is not part of the code
        ("CE:C-10/5 costs", []),  # unbracketed: the joined suffix is part of the id
        ("A:A1200-5 days", []),  # unbracketed: the joined suffix is part of the id
        ("[A:A1200]-5 days", ["5"]),  # bracketed: the 5 is a figure of its own
        ("[CE:C-10]/5 costs", ["5"]),
    ],
)
def test_agent_id_pattern_joined_suffix_is_part_of_an_unbracketed_code(
    text: str, figures: list[str]
) -> None:
    cleaned = AGENT_ID_PATTERN.sub(" ", text)
    assert re.findall(r"\d+", cleaned) == figures
