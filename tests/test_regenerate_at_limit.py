"""At the guest limit, Regenerate / Edit say so and leave the chat as it is (they used to wipe the last turn)."""
import streamlit as st

from src.langgraphagenticai.database import db_utils
from src.langgraphagenticai.ui.streamlitui import chat_actions


class State(dict):
    __getattr__ = dict.__getitem__

    def __setattr__(self, key, value):
        self[key] = value


def _guest_chat(monkeypatch, name, sent):
    monkeypatch.setenv("GUEST_MESSAGE_LIMIT", "2")
    monkeypatch.setenv("GLOBAL_DAILY_LIMIT", "0")
    uid = db_utils.create_user(name, "G", f"{name}@x.test", "h")
    convo = db_utils.create_conversation(uid, "Basic Chatbot", "t")
    history = []
    for n in range(sent):
        for role, text in (("user", f"q{n}"), ("assistant", f"a{n}")):
            db_utils.add_message(convo, role, text)
            history.append((role, text))
    state = State(authenticated_user={"id": uid, "guest": True}, current_conversation_id=convo,
                  chat_history=list(history), editing=(convo, 0),
                  limit_input={"GROQ_API_KEY_IS_BUILTIN": True, "selected_usecase": "Basic Chatbot"})
    monkeypatch.setattr(st, "session_state", state)
    return convo, history, state


def test_regenerate_at_the_limit_keeps_the_last_turn(monkeypatch):
    convo, history, state = _guest_chat(monkeypatch, "limit_regen", sent=2)
    chat_actions._regenerate(convo, len(history) - 1, "Basic Chatbot")
    assert state.chat_history == history
    assert db_utils.get_messages(convo) == history
    assert "free guest messages" in state.pending_toast
    assert not state.get("pending_prompt") and state.editing is None


def test_edit_at_the_limit_keeps_the_chat(monkeypatch):
    convo, history, state = _guest_chat(monkeypatch, "limit_edit", sent=2)
    state.edit_text = "changed"
    chat_actions._send_edit(convo, 2, "edit_text", "Basic Chatbot")
    assert state.chat_history == history and not state.get("pending_prompt")


def test_regenerate_under_the_limit_still_works(monkeypatch):
    convo, history, state = _guest_chat(monkeypatch, "limit_ok", sent=1)
    chat_actions._regenerate(convo, 1, "Basic Chatbot")
    assert state.chat_history == history[:0] and state.pending_prompt == "q0"
