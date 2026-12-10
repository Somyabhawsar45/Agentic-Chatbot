"""Widget callbacks for the chat view (edit, regenerate, share, mode switch...): they run before the next rerun."""

import streamlit as st

from src.langgraphagenticai import jobs, vision
from src.langgraphagenticai.database import db_utils
from src.langgraphagenticai.ui.streamlitui.modes import AGENT_MODES
from src.langgraphagenticai.ui.streamlitui.components import (
    share_title, timeline_html,
)
from src.langgraphagenticai.ui.streamlitui.chat_html import AI_HEAD, BUSY_HTML, thinking_html


# =====================================================================
# Widget callbacks (run before the next rerun)
# =====================================================================

def _refused_by_limit() -> bool:
    """Regenerate / Edit send the question again, so they count as a message. When the limit is
    reached, say so and leave the chat as it is: rewinding first made the last question and answer
    vanish, and only the limit note was left (the hidden messages still count toward the limit)."""
    from src.langgraphagenticai.main import limit_message, limit_reached
    user_input = st.session_state.get("limit_input")
    reason = limit_reached(user_input) if user_input else None
    if not reason:
        return False
    st.session_state.editing = None
    st.session_state.pending_toast = limit_message(st.session_state.authenticated_user, reason)
    return True


def _image_of(conversation_id, index: int):
    return (st.session_state.get("msg_images") or {}).get(f"{conversation_id}:{index}")


def _rewind(conversation_id: int, index: int, text: str, usecase: str):
    """
    Regenerate / Edit: the chat goes back to just before message `index` (your question), then `text`
    is sent as a new message. A picture attached to that question goes along again while this
    session still has it.
    """
    user = st.session_state.authenticated_user
    if (st.session_state.get("current_conversation_id") != conversation_id
            or not db_utils.owns_conversation(user["id"], conversation_id)):
        return
    if _refused_by_limit():
        return
    image = _image_of(conversation_id, index)
    db_utils.hide_messages_from(conversation_id, index)
    st.session_state.chat_history = st.session_state.chat_history[:index]
    images = st.session_state.get("msg_images") or {}
    for key in [k for k in images if k.startswith(f"{conversation_id}:") and int(k.split(":")[1]) >= index]:
        images.pop(key)
    if usecase in AGENT_MODES:
        # the agent's own memory of this chat is rebuilt from the saved messages on the next turn
        from src.langgraphagenticai.memory.checkpointer import delete_thread
        delete_thread(conversation_id)
    st.session_state.editing = None
    st.session_state.pending_prompt = text
    st.session_state.pending_image = image


def _regenerate(conversation_id: int, answer_index: int, usecase: str):
    history = st.session_state.chat_history
    question_index = answer_index - 1
    # only the newest answer can be written again (an older button can linger until the page refreshes)
    if answer_index != len(history) - 1:
        return
    if not 0 <= question_index < len(history) or history[question_index][0] != "user":
        return
    question, _ = vision.split_image_note(history[question_index][1])
    question, _ = vision.split_pdf_note(question)
    _rewind(conversation_id, question_index, question, usecase)


def _start_edit(conversation_id: int, index: int):
    st.session_state.editing = (conversation_id, index)


def _cancel_edit():
    st.session_state.editing = None


def _send_edit(conversation_id: int, index: int, key: str, usecase: str):
    text = (st.session_state.get(key) or "").strip()
    if not text:
        st.session_state.pending_toast = "The message is empty."
        return
    _rewind(conversation_id, index, text, usecase)

def _switch_mode(usecase: str):
    """A mode chip on the phone welcome screen (the sidebar with the modes starts closed on phones)."""
    st.session_state.selected_usecase_value = usecase


def _start_prompt(prompt: str):
    st.session_state.pending_prompt = prompt


def _set_research_action(action: str, job_id: str):
    st.session_state.research_action = (action, job_id)


def _request_run_again(conversation_id: int):
    st.session_state.run_again = conversation_id


def _create_share(conversation_id: int, index: int, content: str, usecase: str):
    user = st.session_state.authenticated_user
    # no toast: the Share box already shows the link, and on phones the toast covered its Copy button
    db_utils.create_share(user["id"], conversation_id, index, usecase, share_title(content), content)


def _stop_sharing(token: str):
    if db_utils.delete_share(token, st.session_state.authenticated_user["id"]):
        st.toast("Link removed. It no longer works.")


@st.fragment(run_every=1.0)
def _live_job_view(job_id: str):
    """
    Watches a background job and redraws only itself once a second. When the job stops running
    it reruns the whole page, which then shows the saved report, the plan to review or the error.
    """
    job = jobs.get(job_id)
    if job is None:
        return
    snap = job.snapshot()
    if snap["status"] != "running":
        st.rerun()
    if snap["queued"]:
        st.markdown(
            f'<div class="queue-card"><span class="material-symbols-outlined">hourglass_top</span>'
            f'<div><b>You’re in line · #{snap["queued"]}</b><br>Netra is busy with other research right now. '
            'Yours starts automatically in a moment; you can switch chats meanwhile.</div></div>',
            unsafe_allow_html=True)
        st.markdown(BUSY_HTML, unsafe_allow_html=True)
        return
    label = f"{snap['elapsed']:.0f}s · {len(snap['trace'])} steps · keeps running if you switch chats"
    if snap["progress_html"]:
        # Deep Research: the live agent map says it all; one quiet line under it, details on demand
        st.markdown(snap["progress_html"], unsafe_allow_html=True)
        st.markdown(BUSY_HTML, unsafe_allow_html=True)   # separate: its element is hidden (it only makes the chat box glow)
        with st.expander(label, icon=":material/progress_activity:", expanded=False):
            st.markdown(timeline_html(snap["trace"]) if snap["trace"] else "Starting…", unsafe_allow_html=True)
        return
    with st.expander(label, icon=":material/progress_activity:", expanded=False):
        st.markdown(timeline_html(snap["trace"]) if snap["trace"] else "Starting…", unsafe_allow_html=True)
    with st.container(key="ai_msg_live_job"):
        st.markdown(AI_HEAD, unsafe_allow_html=True)
        st.markdown(thinking_html(), unsafe_allow_html=True)
    st.markdown(BUSY_HTML, unsafe_allow_html=True)
