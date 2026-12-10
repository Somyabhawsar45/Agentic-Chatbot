"""A suggested follow-up in the message box, and shorter typed examples on phones."""
from src.langgraphagenticai.ui.streamlitui import components as c
from src.langgraphagenticai.ui.streamlitui import followup
from src.langgraphagenticai.ui.streamlitui.modes import NAV_ORDER, PHONE_HINT_MAX, phone_hints


def test_clean_followup():
    assert followup.clean_followup("How do MoE models save cost?") == "How do MoE models save cost?"
    assert followup.clean_followup('"What about pricing?"\nmore') == "What about pricing?"
    assert followup.clean_followup("Follow-up: Is it safe? Really?") == "Is it safe?"
    assert followup.clean_followup("1. Which one is faster?") == "Which one is faster?"
    assert followup.clean_followup("No question here") is None
    assert followup.clean_followup("") is None
    assert followup.clean_followup("Why " + "very " * 30 + "long?") is None


def test_followup_css_beats_hints_off():
    css = followup.followup_css('Say "hi"?')
    assert '--netra-followup:"Say \\"hi\\"?"' in css
    assert "↳ Say" in css and "!important" in css
    assert '[data-testid="stChatInput"][data-testid][data-testid]' in css
    assert followup.followup_css(None) == "" and followup.followup_css("") == ""


def test_every_mode_has_short_phone_hints():
    for usecase in NAV_ORDER:
        short = phone_hints(usecase)
        assert short, usecase
        assert all(len(h) <= PHONE_HINT_MAX for h in short), usecase


def test_phone_hints_swap_in_on_phones():
    css = c.typing_hints_css(["A long example question"], phone_hints=["Short one"])
    assert "@keyframes netraHintsPhone" in css and "@media (max-width: 640px)" in css
    assert "Short one" in css.split("@keyframes netraHintsPhone")[1]
    assert "netraHintsPhone" not in c.typing_hints_css(["A long example question"])
