import os
import tempfile
import threading
from concurrent.futures import Future, ThreadPoolExecutor

import streamlit as st

from src.langgraphagenticai.database import db_utils

# Indexing runs on its own thread, so a question sent while a PDF is still being read
# (which reruns the script) neither cancels the indexing nor gets "attach a PDF" back:
# the question waits for the PDF instead (see wait_for_pdf).
_executor = ThreadPoolExecutor(max_workers=4, thread_name_prefix="pdf-index")
_inflight: dict[int, tuple[str, Future]] = {}
_inflight_lock = threading.Lock()


def _index_bytes(data: bytes, conversation_id: int, filename: str) -> tuple[int, list]:
    from src.langgraphagenticai.rag import pdf_rag_utils

    with tempfile.NamedTemporaryFile(delete=False, suffix=".pdf") as tmp:
        tmp.write(data)
        tmp_path = tmp.name
    try:
        unread: list = []
        n_chunks = pdf_rag_utils.build_index(tmp_path, conversation_id, filename=filename, unread=unread)
        return n_chunks, unread
    finally:
        os.remove(tmp_path)


def _start(data: bytes, conversation_id: int, filename: str) -> Future:
    with _inflight_lock:
        running = _inflight.get(conversation_id)
        if running and running[0] == filename and not running[1].done():
            return running[1]
        future = _executor.submit(_index_bytes, data, conversation_id, filename)
        _inflight[conversation_id] = (filename, future)
    future.add_done_callback(lambda _f: _forget(conversation_id, future))
    return future


def _forget(conversation_id: int, future: Future) -> None:
    with _inflight_lock:
        if _inflight.get(conversation_id, (None, None))[1] is future:
            del _inflight[conversation_id]


def indexing_in_progress(conversation_id) -> str | None:
    """The name of the PDF still being read for this chat, if any."""
    if conversation_id is None:
        return None
    with _inflight_lock:
        running = _inflight.get(conversation_id)
    return running[0] if running and not running[1].done() else None


def _mark_ready(conversation_id: int, filename: str, result: tuple[int, list]) -> None:
    n_chunks, unread = result
    st.session_state.pdf_indexed_for = (conversation_id, filename)
    # the next question in this chat shows the PDF as a chip in its bubble
    st.session_state.pdf_note_for = (conversation_id, filename)
    # shown by loadui on the next rerun (survives st.rerun)
    note = f"📎 {filename} is ready · {n_chunks} passages indexed"
    if unread:
        pages = ", ".join(str(n) for n in unread[:5]) + ("…" if len(unread) > 5 else "")
        note += f" · couldn't read scanned page {pages} (service busy: attach it again in a minute)"
    st.session_state.pending_toast = note


def _reading_card(filename: str, still: bool = False):
    """
    A "Reading report.pdf…" card, shown at once. (st.spinner only appears after a short delay, and the
    welcome screen is hidden while the app works, so the page used to sit blank while a PDF was read.)
    Returns the placeholder; .empty() it when done.
    """
    import html
    box = st.empty()
    verb = "Still reading" if still else "Reading"
    box.markdown(
        f'<div class="pdf-reading"><span class="ring"></span><div><b>{verb} {html.escape(filename)}…</b>'
        '<span>Scanned pages take a few seconds more.</span></div></div>',
        unsafe_allow_html=True,
    )
    return box


def wait_for_pdf(conversation_id) -> bool:
    """
    If a PDF for this chat is still being read, wait for it (with a spinner).
    Returns True once it is indexed, False if nothing was running or it failed.
    """
    with _inflight_lock:
        running = _inflight.get(conversation_id) if conversation_id is not None else None
    if not running:
        return False
    filename, future = running
    card = _reading_card(filename, still=True)
    try:
        result = future.result()
    except Exception as e:
        card.empty()
        st.error(f"Couldn't read that PDF: {e}")
        return False
    card.empty()   # the answer follows on this same page
    _mark_ready(conversation_id, filename, result)
    return True


def index_uploaded_pdf(uploaded_file, usecase: str) -> bool:
    """
    Index a PDF attached with the + button of the chat box into the current
    conversation (creating the conversation if needed). Returns True on success.
    """
    if st.session_state.get("pdf_indexed_for") == (st.session_state.current_conversation_id, uploaded_file.name):
        return True  # same file re-sent with the next message

    card = _reading_card(uploaded_file.name)
    try:
        if st.session_state.current_conversation_id is None:
            user_id = st.session_state.authenticated_user["id"]
            title = db_utils.make_title(os.path.splitext(uploaded_file.name)[0])
            st.session_state.current_conversation_id = db_utils.create_conversation(user_id, usecase, title)
        cid = st.session_state.current_conversation_id
        result = _start(bytes(uploaded_file.getbuffer()), cid, uploaded_file.name).result()
    except Exception as e:
        card.empty()
        st.error(f"Couldn't read that PDF: {e}")
        return False
    card.empty()
    _mark_ready(cid, uploaded_file.name, result)
    return True
