"""
A suggested next question, shown in the empty message box after an answer ("↳ How do MoE models
save cost?"). Tapping the box fills it in (selected, so typing your own question replaces it).
"""
import re

import streamlit as st
from langchain_core.messages import HumanMessage, SystemMessage

from src.langgraphagenticai.ui.streamlitui.components import css_string

FOLLOWUP_MODEL = "openai/gpt-oss-20b"     # the fast model: this is one short line
MAX_CHARS = 70

PROMPT = (
    "Suggest the ONE question this user is most likely to ask next, as a natural follow-up to the "
    "answer they just got. Write it the way they would type it: plain words, at most 9 words, ending "
    "with a question mark. Reply with the question only: no quotes, no preface, no list."
)


def clean_followup(text: str) -> str | None:
    """One short question from the model's reply, or None when it isn't usable."""
    lines = [line.strip() for line in (text or "").splitlines() if line.strip()]
    if not lines:
        return None
    line = re.sub(r"^(?:[-*•\d.)\s]+|(?:follow[- ]?up|question)\s*:\s*)", "", lines[0], flags=re.IGNORECASE)
    line = line.strip().strip('"“”\'`*_ ').strip()
    if not line or len(line) > MAX_CHARS or "?" not in line:
        return None
    return line[: line.index("?") + 1]


def suggest_followup(api_key: str, question: str, answer: str) -> str | None:
    """Ask the fast model for a follow-up question. Any failure just means no suggestion."""
    if not api_key or not answer:
        return None
    try:
        from src.langgraphagenticai.LLMS.groqllm import build_llm
        reply = build_llm(api_key, FOLLOWUP_MODEL).invoke([
            SystemMessage(content=PROMPT),
            HumanMessage(content=f"Their question:\n{(question or '')[:1500]}\n\nThe answer:\n{answer[:4000]}"),
        ])
        return clean_followup(getattr(reply, "content", "") or "")
    except Exception:
        return None


def remember(cid, index: int, text: str | None):
    """Keep the suggestion for this chat's answer at `index` (a newer answer replaces it)."""
    store = st.session_state.setdefault("followups", {})
    if text:
        store[cid] = (index, text)
    else:
        store.pop(cid, None)


def current(cid, history: list) -> str | None:
    """The suggestion for this chat, only while its answer is still the last message."""
    index, text = st.session_state.get("followups", {}).get(cid, (None, None))
    if text and index == len(history) - 1 and history and history[-1][0] == "assistant":
        return text
    return None


def followup_css(text: str | None) -> str:
    """Shows the suggestion in the empty message box. More specific than HINTS_OFF_CSS, which turns
    the welcome screen's typed examples off inside a chat. The text is also kept in a CSS variable,
    where the page's script reads it when the box is tapped."""
    if not text:
        return ""
    # not while another chat or mode is opening: the old chat's suggestion stayed in the box for a moment,
    # and a quick tap filled it into the new page
    box = ('html:not(.netra-switching) [data-testid="stChatInput"][data-testid][data-testid]'
           ' div:has(> textarea:placeholder-shown)')
    return (
        "<style>"
        f"{box}{{--netra-followup:{css_string(text)};}}"
        f"{box}::after{{content:{css_string('↳ ' + text)} !important;animation:none !important;color:var(--text-3) !important;}}"
        f"{box} textarea::placeholder{{color:transparent !important;}}"
        "</style>"
    )
