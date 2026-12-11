"""
"Heyyyy what is India squad for wc 2023" on Fast got no answer and no message: gpt-oss-20b spent its whole
2,048-token default output budget on hidden reasoning, and the empty reply was treated as a success.
"""
import streamlit as st
from langchain_core.messages import AIMessage

from src.langgraphagenticai.LLMS import groqllm
from src.langgraphagenticai.ui.streamlitui import streaming


class State(dict):
    __getattr__ = dict.get

    def __setattr__(self, key, value):
        self[key] = value


def _models(llm):
    return [llm.runnable, *llm.fallbacks]


def test_fast_model_thinks_briefly_and_has_room_to_answer(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "k1")
    monkeypatch.delenv("GROQ_API_KEYS", raising=False)
    monkeypatch.delenv("GROQ_FALLBACK_MODELS", raising=False)
    fast, smart = _models(groqllm.build_llm("k1", "openai/gpt-oss-20b"))
    assert fast.model_name == "openai/gpt-oss-20b"
    assert fast.reasoning_effort == "low" and fast.max_tokens == 4096
    # Smart answers this question fine at its default settings: left as it was
    assert smart.model_name == "openai/gpt-oss-120b"
    assert smart.reasoning_effort is None and smart.max_tokens is None
    # the same settings when Fast is the fallback behind Smart
    _, fast_fallback = _models(groqllm.build_llm("k1", "openai/gpt-oss-120b"))
    assert fast_fallback.reasoning_effort == "low" and fast_fallback.max_tokens == 4096


def test_course_api_model_gets_the_same_settings(monkeypatch):
    from src.langgraphagenticai.api import routes
    monkeypatch.setenv("GROQ_API_KEY", "k1")
    monkeypatch.delenv("NETRA_API_MODEL", raising=False)
    llm = routes.get_llm()
    assert llm.reasoning_effort == "low" and llm.max_tokens == 4096
    monkeypatch.setenv("NETRA_API_MODEL", "openai/gpt-oss-120b")
    assert routes.get_llm().reasoning_effort is None


class EmptyGraph:
    """A run that ends with an AIMessage that has no text and no tool call."""

    def __init__(self, interrupt=False):
        self.interrupt = interrupt

    def stream(self, inputs, config=None, stream_mode=None):
        if self.interrupt:
            yield "updates", {"__interrupt__": ()}
            return
        yield "updates", {"agent": {"messages": [AIMessage(content="", response_metadata={"finish_reason": "length"})]}}


def _run(monkeypatch, graph):
    state = State(current_conversation_id=1)
    monkeypatch.setattr(st, "session_state", state)
    errors = []
    monkeypatch.setattr(streaming.st, "error", lambda text, *a, **k: errors.append(text))
    answer = streaming.stream_graph_answer(graph, {"messages": []}, answer_nodes={"agent"})
    return answer, state, errors


def test_an_empty_answer_says_so_and_gives_the_question_back(monkeypatch):
    answer, state, errors = _run(monkeypatch, EmptyGraph())
    assert answer == ""
    assert errors == [streaming.EMPTY_ANSWER_MESSAGE]
    assert state.answer_failed is True        # _answer_turn then takes the question back (not counted)


def test_a_paused_run_is_not_an_empty_answer(monkeypatch):
    # Deep Research waiting for plan approval also ends with no answer text: that is not a failure
    answer, state, errors = _run(monkeypatch, EmptyGraph(interrupt=True))
    assert answer == "" and errors == [] and not state.answer_failed
