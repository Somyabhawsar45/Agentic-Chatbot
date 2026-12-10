from typing import Any
import html
import uuid

import streamlit as st
from langchain_core.messages import HumanMessage, AIMessage, SystemMessage

from src.langgraphagenticai.identity import IDENTITY_RULE
from src.langgraphagenticai import jobs, vision
from src.langgraphagenticai.database import db_utils
from src.langgraphagenticai.ui.streamlitui.modes import AGENT_MODES, NAV_ORDER, mode
from src.langgraphagenticai.ui.streamlitui.theme import html_block
from src.langgraphagenticai.ui.streamlitui import followup, sample_doc
from src.langgraphagenticai.ui.streamlitui.components import (  # noqa: F401  (re-exported)
    ResearchProgress, citation_chips_html, clean_markdown, clean_snippet, dedupe_citations, describe_step,
    friendly_error, get_domain, report_header_html, safe_url, share_title, share_url, source_pills_html,
    timeline_html, typed_html, unique_sources, copy_button_html, HINTS_OFF_CSS, Typewriter,
    tool_call_status, tool_result_status, tool_label, friendly_trace_label,
)


# The chat view is split across chat_html (pieces of HTML), streaming (writing answers live) and
# chat_actions (button callbacks). Everything stays importable from here, as before.
from src.langgraphagenticai.ui.streamlitui.chat_html import (  # noqa: F401
    AI_HEAD, BACKGROUND_MODES, BUSY_HTML, CHAT_MODES, PDF_HINT, REPORT_MODES, VISION_MODES,
    instant_views_html, live_feel_js, render_thinking, render_user_message, show_sent_message_early,
    thinking_html, turn_mark_html, user_message_html, welcome_hero_html,
)
from src.langgraphagenticai.ui.streamlitui.streaming import (  # noqa: F401
    _turn_extras, parse_tavily_results, render_pdf_citations, render_search_results, render_sources,
    render_turn_extras, stream_graph_answer, stream_llm_answer,
)
from src.langgraphagenticai.ui.streamlitui.chat_actions import (  # noqa: F401
    _cancel_edit, _create_share, _image_of, _live_job_view, _regenerate, _request_run_again, _send_edit,
    _set_research_action, _start_edit, _start_prompt, _stop_sharing, _switch_mode,
)


# =====================================================================
# Main view
# =====================================================================

class DisplayResultStreamlit:
    def __init__(self, usecase, graph, user_message, image: dict | None = None, api_key: str | None = None):
        self.usecase = usecase
        self.graph = graph
        self.user_message = user_message
        self.image = image           # {"uri", "thumb", "name"} when a picture came with the message
        self.api_key = api_key
        self._last_run_id: Any = None
        self._job: Any = None        # latest background job of this chat (Deep Research / AI News)
        self._job_started = False
        self._pending: Any = None    # the stand-in "thinking" card under a new question
        self._edit_slot: Any = None  # where the new question's Edit button goes once it is answered
        self._edit_index = -1        # that question's place in the chat
        self._answered = -1          # place of the answer written in this run (for the follow-up)
        self._box_css: Any = None    # the message box's style slot: hints off, or a suggested follow-up

        if "chat_history" not in st.session_state:
            st.session_state.chat_history = []

    # ---------------- persistence ----------------
    def _ensure_conversation(self, first_message: str):
        if st.session_state.current_conversation_id is None:
            user_id = st.session_state.authenticated_user["id"]
            title = db_utils.make_title(first_message)
            new_id = db_utils.create_conversation(user_id, self.usecase, title)
            st.session_state.current_conversation_id = new_id

    def _persist(self, role: str, content: str) -> int:
        st.session_state.chat_history.append((role, content))
        db_utils.add_message(st.session_state.current_conversation_id, role, content)
        index = len(st.session_state.chat_history) - 1
        # sources of an earlier answer that used this place in the chat (before an Edit / Regenerate)
        _turn_extras().pop(f"{st.session_state.current_conversation_id}:{index}", None)
        return index

    def _persist_answer(self, answer: str, extras: dict | None = None) -> int:
        """Save the assistant answer, its sources and its LangSmith run id. Returns its index (-1: none)."""
        if not answer:
            return -1
        index = self._persist("assistant", answer)
        key = f"{st.session_state.current_conversation_id}:{index}"
        if extras:
            _turn_extras()[key] = extras
        if self._last_run_id:
            st.session_state.run_ids[key] = self._last_run_id
        return index

    def _answer_turn(self, write) -> str:
        """
        Writes a new answer with exactly the layout _render_assistant draws it with later: one
        `turn_N` box holding [card + extras row] [action row] [marker]. Streamlit matches page parts by
        their place, so when the next message is sent, every part of this answer is redrawn in place
        and nothing from it is left behind under the new answer. The action row and marker places are
        taken before writing starts, so an older answer's row (Regenerate) can't linger there either.

        `write(extras_key, extras)` streams the answer into the current container and returns it.
        """
        index = len(st.session_state.chat_history)
        extras: dict = {}
        with st.container(key=f"turn_{index}"):
            head = st.container(key=f"turnhead_{index}")
            actions_slot, mark_slot = st.empty(), st.empty()
            st.session_state.answer_failed = False
            self._clear_pending()
            with head:
                answer = write(f"turnextra_{index}", extras)
            if not answer and st.session_state.pop("answer_failed", False):
                self._give_back_question()
            saved = self._persist_answer(answer, extras)
            self._answered = saved
            if saved >= 0:
                with actions_slot.container():
                    self._render_actions(answer, saved)
                mark_slot.markdown(turn_mark_html(latest=True), unsafe_allow_html=True)
        return answer

    def _show_new_edit_button(self):
        """The question just sent gets its Edit button as soon as its answer is written. It used to show
        only after the page next refreshed (the next tap anywhere)."""
        slot, self._edit_slot = self._edit_slot, None
        cid = st.session_state.current_conversation_id
        history = st.session_state.chat_history
        if slot is None or self.usecase not in CHAT_MODES or cid is None or self.graph is None:
            return
        # only when THIS question was kept and answered: after a failed answer the question is taken back,
        # and the last pair is an older one that already has its Edit button (same key: a crash)
        index = self._edit_index
        if index < 0 or len(history) != index + 2 or history[index][0] != "user" or history[-1][0] != "assistant":
            return
        with slot.container(key=f"useractions_{index}", horizontal=True, horizontal_alignment="right"):
            st.button("Edit", icon=":material/edit:", key=f"edit_{cid}_{index}",
                      help="Edit and send again", on_click=_start_edit, args=(cid, index))

    def _clear_pending(self):
        """The real answer card is about to show: take the stand-in away."""
        if self._pending is not None:
            self._pending.empty()
            self._pending = None

    def _give_back_question(self):
        """The answer failed with an error: the question isn't kept or counted, so sending it again
        doesn't cost another free message and the agent doesn't see it twice."""
        cid = st.session_state.current_conversation_id
        history = st.session_state.chat_history
        if cid is None or not history or history[-1][0] != "user":
            return
        try:
            if not db_utils.drop_unanswered_question(cid):
                return
            history.pop()
            # it was a new chat: don't leave an empty one in the sidebar (a PDF chat keeps its document)
            if not history and self.usecase in AGENT_MODES:
                db_utils.delete_conversation(cid)
                st.session_state.current_conversation_id = None
            if self.usecase in AGENT_MODES:
                # the agent's memory may already hold the question; rebuilt from saved messages next turn
                from src.langgraphagenticai.memory.checkpointer import delete_thread
                delete_thread(cid)
        except Exception:
            return
        st.caption("This message wasn't counted. Send it again in a moment.")

    def _next_card_key(self) -> str:
        # unique per stream (a research run can stream twice in one rerun: pause + auto-approve);
        # reports get the "ai_msg_report" prefix for the reading layout
        kind = "report_live" if self.usecase in REPORT_MODES else "live"
        return f"ai_msg_{kind}_{len(st.session_state.chat_history)}_{uuid.uuid4().hex[:6]}"

    # ---------------- rendering ----------------
    def _render_assistant(self, content: str, index: int):
        is_report = self.usecase in REPORT_MODES
        # sources are kept by the job that wrote this report (while the server keeps it in memory)
        sources: list = []
        if is_report and self._job is not None and self._job.status == "done" and self._job.answer == content:
            sources = unique_sources(self._job.sources)
        # one wrapper per answer, so its action toolbar can show up when you hover the answer
        # (while a new answer is being written below, this one is no longer the latest)
        latest = index == len(st.session_state.chat_history) - 1 and not self.user_message
        # the same layout as _answer_turn wrote it (keys and places), so redrawing an answer when the
        # next message is sent changes nothing on screen and leaves nothing of it behind
        extras = _turn_extras().get(f"{st.session_state.current_conversation_id}:{index}") or {}
        with st.container(key=f"turn_{index}"):
            with st.container(key=f"turnhead_{index}"):
                st.empty()                       # where the "working" marker sits while an answer is written
                with st.container(key=f"ai_msg_{'report_' if is_report else ''}{index}"):
                    st.markdown(AI_HEAD, unsafe_allow_html=True)
                    if is_report:
                        st.markdown(report_header_html(content, sources=len(sources)), unsafe_allow_html=True)
                    st.markdown(clean_markdown(content))
                with st.container(key=f"turnextra_{index}"):
                    if sources:
                        render_sources(sources)
                    elif extras:
                        render_turn_extras(extras, content)
            with st.empty().container():         # the same wrapper _answer_turn puts the actions in
                self._render_actions(content, index)
            # last, so nothing above it moves; the CSS shows the newest answer's actions all the time
            st.markdown(turn_mark_html(latest), unsafe_allow_html=True)

    def _render_actions(self, content: str, index: int):
        cid = st.session_state.current_conversation_id
        if cid is None:
            return
        # one small row: Copy (one click, straight to the clipboard), Share, and Download for reports
        history = st.session_state.chat_history
        can_regenerate = (self.usecase in CHAT_MODES and self.graph is not None and index == len(history) - 1
                          and index > 0 and history[index - 1][0] == "user")
        with st.container(key=f"msgactions_{index}", horizontal=True, vertical_alignment="center", gap="small"):
            st.html(copy_button_html(content, f"{cid}-{index}"), width="content", unsafe_allow_javascript=True)
            # Always the same three parts. When this stops being the newest answer, Regenerate is
            # switched off and hidden (theme.py) rather than left out: leaving it out moved Share one
            # place and a second Share showed while the next answer was written.
            st.button("Regenerate", icon=":material/refresh:", help="Write this answer again",
                      key=f"regen_{cid}_{index}", disabled=not can_regenerate,
                      on_click=_regenerate if can_regenerate else None, args=(cid, index, self.usecase))
            self._render_share(cid, index, content)
            if self.usecase in REPORT_MODES:
                st.download_button(
                    "Download", data=content, file_name=f"netra-report-{cid}-{index}.md",
                    mime="text/markdown", icon=":material/download:", key=f"dl_{cid}_{index}",
                )

    def _render_share(self, cid: int, index: int, content: str):
        """Public read-only link to this one answer (nothing else from the chat is shared)."""
        user = st.session_state.authenticated_user
        with st.popover("Share", icon=":material/ios_share:"):
            st.markdown('<span class="pop-mark pop-share"></span>', unsafe_allow_html=True)
            share = db_utils.get_share_for(user["id"], cid, index)
            if share:
                link = share_url(st.context.url or "", share["token"])
                st.caption("Anyone with this link can read **this answer only**.")
                st.markdown(f'<div class="share-link">{html.escape(link)}</div>', unsafe_allow_html=True)
                with st.container(horizontal=True, gap="small"):
                    st.html(copy_button_html(link, f"link-{cid}-{index}", "Copy link"), width="content",
                            unsafe_allow_javascript=True)
                    st.button("Stop sharing", icon=":material/link_off:", key=f"unshare_{cid}_{index}",
                              on_click=_stop_sharing, args=(share["token"],))
            else:
                st.caption("A public link to **this answer only**. The rest of the chat stays private.")
                st.button("Create link", icon=":material/link:", type="primary", key=f"share_{cid}_{index}",
                          on_click=_create_share, args=(cid, index, content, self.usecase))

    def _render_welcome(self):
        info = mode(self.usecase)
        user = st.session_state.get("authenticated_user") or {}
        first_name = html.escape(((user.get("name") or user.get("username") or "").split() or ["there"])[0])

        # the sample PDF lives in Ask a PDF only (the Chat page stays clean)
        pdf_mode = self.usecase == "Chat with PDF"
        hint = ""
        sample_open = pdf_mode and sample_doc.is_sample_open()
        has_doc = False
        if pdf_mode:
            from src.langgraphagenticai.rag import pdf_rag_utils
            has_doc = pdf_rag_utils.has_index(st.session_state.get("current_conversation_id"))
        if sample_open:
            hint = (f'<div class="hero-hint">📎 <b>{html.escape(sample_doc.SAMPLE_NAME)}</b> is loaded. '
                    'Try a question below, or attach your own PDF.</div>')
        elif pdf_mode and has_doc:
            from src.langgraphagenticai.database import db_utils
            name = db_utils.get_pdf_filename(st.session_state.get("current_conversation_id")) or "Your document"
            hint = (f'<div class="hero-hint">📎 <b>{html.escape(name)}</b> is ready. '
                    'Ask anything about it below.</div>')
        elif pdf_mode:
            hint = PDF_HINT
        st.markdown(welcome_hero_html(self.usecase, first_name, hint), unsafe_allow_html=True)

        # no PDF at hand? one click loads a sample report, then the cards ask about it
        if pdf_mode and not sample_open and not has_doc and sample_doc.sample_available():
            _, mid, _ = st.columns([1, 1.1, 1])
            with mid:
                with st.container(key="sample_pdf"):
                    if st.button("Try it with a sample PDF", icon=":material/picture_as_pdf:", key="sample_pdf_btn",
                                 width="stretch", help="Loads a short annual report so you can see page-cited answers"):
                        if sample_doc.load_sample(self.usecase):
                            waiting = st.session_state.pop("pdf_waiting_question", None)
                            if waiting:
                                st.session_state.pending_prompt = waiting   # answered about the sample
                            st.rerun()

        # phones only (CSS): the other modes as small chips, since the sidebar starts closed there
        with st.container(key="mode_chips", horizontal=True, horizontal_alignment="center", gap="small"):
            for other in NAV_ORDER:
                if other != self.usecase:
                    st.button(mode(other)["label"], icon=f":material/{mode(other)['icon']}:",
                              key=f"modechip_{other.replace(' ', '_')}", on_click=_switch_mode, args=(other,))

        if sample_open:
            starters = sample_doc.SAMPLE_QUESTIONS
        elif pdf_mode and not has_doc:
            starters = []   # nothing to ask about yet: the sample button above is the suggestion
        else:
            starters = info.get("starters", [])
        if not starters:
            return

        _, middle, _ = st.columns([0.08, 1, 0.08])
        with middle:
            cols = st.columns(2)
            for i, (icon, prompt) in enumerate(starters):
                with cols[i % 2]:
                    with st.container(key=f"starter_{i}"):
                        st.button(prompt, icon=f":material/{icon}:", key=f"starter_btn_{i}",
                                  width="stretch", on_click=_start_prompt, args=(prompt,))

    def _render_plan_review(self, job):
        text_key = f"research_plan_text_{job.id}"
        if text_key not in st.session_state:
            st.session_state[text_key] = "\n".join(job.snapshot()["plan"])
        with st.container(key="plan_review"):
            st.markdown(html_block(
                """<div class="plan-title">🗺️  Research plan</div>
                <div class="plan-sub">Edit, add or remove questions (one per line). The researcher
                agents start in parallel when you approve.</div>"""),
                unsafe_allow_html=True,
            )
            st.text_area("Research plan", key=text_key, height=150, label_visibility="collapsed")
            c1, c2, _ = st.columns([2.2, 1.2, 4])
            with c1:
                st.button("Approve & research", type="primary", icon=":material/play_arrow:", key="plan_go",
                          on_click=_set_research_action, args=("approve", job.id), width="stretch")
            with c2:
                st.button("Cancel", key="plan_cancel", on_click=_set_research_action, args=("cancel", job.id),
                          width="stretch")

    # ---------------- entry point ----------------
    def display_result_on_ui(self):
        self._save_stopped_answer()
        history = st.session_state.chat_history
        if self.usecase in BACKGROUND_MODES:
            self._job = jobs.latest_for(st.session_state.current_conversation_id)

        if not history and not self.user_message:
            self._render_welcome()
            return
        # no typed suggestions inside a chat; the last answer's suggested follow-up instead
        self._box_css = st.empty()
        cid = st.session_state.current_conversation_id
        self._box_css.markdown(HINTS_OFF_CSS + followup.followup_css(followup.current(cid, history)),
                               unsafe_allow_html=True)

        for index, (role, message) in enumerate(history):
            if role == "user":
                self._render_user(message, index)
            else:
                self._render_assistant(message, index)

        handler = {
            "Basic Chatbot": self._run_basic_chatbot,
            "Chatbot With Web": self._run_web_search,
            "Chat with PDF": self._run_chat_with_pdf,
            "Deep Research": self._run_deep_research,
        }.get(self.usecase)
        if handler and self.graph is not None:   # graph is None when only showing saved history (no API key)
            try:
                if self.image is not None and self.usecase in VISION_MODES:
                    self._run_vision()
                else:
                    handler()
                self._show_new_edit_button()
                self._suggest_followup()
            finally:
                self._clear_pending()
        if self.usecase in BACKGROUND_MODES and not self._job_started:
            self._render_job_state()


    def _suggest_followup(self):
        """After a new answer: a likely next question, shown in the empty message box."""
        history = st.session_state.chat_history
        index = self._answered
        if index < 1 or index != len(history) - 1 or history[index - 1][0] != "user" or self._box_css is None:
            return
        cid = st.session_state.current_conversation_id
        text = followup.suggest_followup(self.api_key, history[index - 1][1], history[index][1])
        followup.remember(cid, index, text)
        if text:
            self._box_css.markdown(HINTS_OFF_CSS + followup.followup_css(text), unsafe_allow_html=True)

    def _save_stopped_answer(self):
        """An answer was cut off while being written: 'Stop' was clicked, or a new message was sent (or
        anything else tapped) before it finished. Keep what was written so far. A new message used to
        throw the half-written answer away, so the chat showed two questions in a row and then one
        answer to both."""
        st.session_state.pop("stop_requested", None)
        partial = st.session_state.pop("partial_answer", None)
        cid = st.session_state.current_conversation_id
        history = st.session_state.chat_history
        if not partial or cid is None or partial.get("cid") != cid:
            return
        if not history or history[-1][0] != "user":
            return
        text = (partial.get("text") or "").strip()
        self._persist("assistant", f"{text}\n\n*Stopped*" if text else "*Stopped before answering.*")
        if self.usecase in AGENT_MODES:
            # the interrupted run may have left a half-finished tool call in the agent's memory;
            # it is rebuilt from the saved messages on the next turn instead
            from src.langgraphagenticai.memory.checkpointer import delete_thread
            delete_thread(cid)

    def _render_user(self, content: str, index: int):
        """Your message. In chat modes an Edit button (shown on hover) lets you change it and send it again."""
        cid = st.session_state.current_conversation_id
        question, image_name = vision.split_image_note(content)
        question, pdf_name = vision.split_pdf_note(question)
        image = _image_of(cid, index) or {}
        # also while a new answer is being written (tapping Edit then keeps what was written so far)
        editable = self.usecase in CHAT_MODES and cid is not None and self.graph is not None
        if editable and st.session_state.get("editing") == (cid, index):
            key = f"edit_text_{cid}_{index}"
            with st.container(key=f"useredit_{index}"):
                st.text_area("Edit your message", value=question, key=key, label_visibility="collapsed")
                if image_name:
                    st.caption("The picture is sent again with it." if image.get("uri")
                               else "The picture isn't kept after a reload, so only the text is sent.")
                with st.container(horizontal=True, horizontal_alignment="right", gap="small"):
                    st.button("Cancel", key=f"edit_cancel_{cid}_{index}", on_click=_cancel_edit)
                    st.button("Send", type="primary", icon=":material/send:", key=f"edit_send_{cid}_{index}",
                              on_click=_send_edit, args=(cid, index, key, self.usecase))
            return
        with st.container(key=f"usermsg_{index}"):
            render_user_message(question, image_name, image.get("thumb"), pdf_name)
            if editable:
                with st.container(key=f"useractions_{index}", horizontal=True, horizontal_alignment="right"):
                    st.button("Edit", icon=":material/edit:", key=f"edit_{cid}_{index}",
                              help="Edit and send again", on_click=_start_edit, args=(cid, index))

    # ---------------- modes ----------------
    def _start_turn(self) -> bool:
        """Show + save the user's message. False if there is no new message."""
        if not self.user_message:
            return False
        note = st.session_state.get("pdf_note_for")
        pdf_name = None
        if note and note[0] is not None and note[0] == st.session_state.current_conversation_id:
            pdf_name = note[1]
            st.session_state.pop("pdf_note_for", None)
        self._edit_index = len(st.session_state.chat_history)
        with st.container(key=f"usermsg_{self._edit_index}"):   # as _render_user draws it
            render_user_message(self.user_message, pdf_name=pdf_name)
            self._edit_slot = st.empty()   # the Edit button, once the answer is written (same place as later)
            # Netra "thinking" under the question while the chat is saved and the model gets ready (about
            # a second on the live server); without it the page showed only the question meanwhile.
            # Inside the question's box, so the page keeps the same layout as when the chat is redrawn.
            self._pending = st.empty()
            with self._pending.container(key="ai_msg_pending"):
                st.markdown(AI_HEAD, unsafe_allow_html=True)
                st.markdown(thinking_html(), unsafe_allow_html=True)
        self._ensure_conversation(self.user_message)
        self._persist("user", vision.with_pdf_note(self.user_message, pdf_name) if pdf_name else self.user_message)
        return True

    def _memory_note(self) -> str:
        user = st.session_state.get("authenticated_user") or {}
        memories = db_utils.get_memories(user.get("id"))
        if not memories:
            return ""
        return "\n\nWhat you know about the user:\n" + "\n".join(f"- {m['content']}" for m in memories)

    def _run_agent(self, show_sources: bool, show_trace: bool, status: str = "Thinking…"):
        """Chat and Web Search: the tool-using agent, with this chat's memory kept by the checkpointer."""
        if not self._start_turn():
            return
        from src.langgraphagenticai.memory.checkpointer import agent_config

        user_id = st.session_state.authenticated_user["id"]
        config = self._run_config(agent_config(st.session_state.current_conversation_id, user_id))

        # The checkpointer already remembers this thread, so normally we send ONLY the
        # new message. If the thread has no checkpoint yet (e.g. a conversation saved
        # before memory existed), seed it once from the saved chat history.
        remembered = self.graph.get_state(config).values.get("messages")
        new_messages = [HumanMessage(content=self.user_message)] if remembered else self._history_as_messages()

        self._answer_turn(lambda extras_key, extras: stream_graph_answer(
            self.graph, {"messages": new_messages}, answer_nodes={"agent"}, config=config,
            show_sources=show_sources, show_trace=show_trace, card_key=self._next_card_key(), status=status,
            extras_key=extras_key, extras=extras,
        ))

    def _run_vision(self):
        """A picture came with the message: a vision model answers, with the chat so far as context."""
        image = self.image
        question = (self.user_message or "").strip() or vision.DEFAULT_QUESTION
        self._ensure_conversation(question)
        cid = st.session_state.current_conversation_id
        index = len(st.session_state.chat_history)
        st.session_state.setdefault("msg_images", {})[f"{cid}:{index}"] = image   # thumbnail + resend
        with st.container(key=f"usermsg_{index}"):
            render_user_message(question, image["name"], image["thumb"])
            self._edit_slot = st.empty()   # the Edit button, once the answer is written
        self._edit_index = index
        self._persist("user", vision.with_image_note(question, image["name"]))

        system = SystemMessage(content=(
            "You are Netra, a helpful AI assistant that can see images. Look carefully at the picture the "
            "user attached: read any text, numbers, code, tables or chart values exactly, describe what "
            "matters for their question, and say plainly when something is too small or unclear to read "
            "instead of guessing. Answer in clear markdown." + IDENTITY_RULE + self._memory_note()
        ))
        past = self._history_as_messages()[:-1]
        current = HumanMessage(content=[
            {"type": "text", "text": question},
            {"type": "image_url", "image_url": {"url": image["uri"]}},
        ])
        self._answer_turn(lambda extras_key, extras: stream_llm_answer(
            vision.vision_llm(self.api_key), [system] + past + [current],
            card_key=self._next_card_key(), extras_key=extras_key))
        if self.usecase in AGENT_MODES:
            # the agent picks this exchange up from the saved chat on its next turn
            from src.langgraphagenticai.memory.checkpointer import delete_thread
            delete_thread(cid)

    def _run_basic_chatbot(self):
        self._run_agent(show_sources=False, show_trace=False)

    def _run_web_search(self):
        # the agent first decides whether (and what) to search; tool_call_status takes over from here
        self._run_agent(show_sources=True, show_trace=True, status="Planning the search…")

    def _run_chat_with_pdf(self):
        if not self.user_message:
            return
        from src.langgraphagenticai.rag import pdf_rag_utils
        from src.langgraphagenticai.ui.streamlitui.pdf_upload import wait_for_pdf
        cid = st.session_state.current_conversation_id
        if not pdf_rag_utils.has_index(cid) and not wait_for_pdf(cid):
            # no PDF yet: keep the question, and answer it as soon as a PDF is attached (main.py)
            st.session_state.pdf_waiting_question = self.user_message
            st.info(f"📎 Attach a PDF with the **+** in the message box, and Netra will answer: "
                    f"*{self.user_message.strip()[:160]}*")
            if not st.session_state.chat_history:
                self.user_message = None
                self._render_welcome()
            return
        if not self._start_turn():
            return
        history = self._history_as_messages()
        self._answer_turn(lambda extras_key, extras: stream_graph_answer(
            self.graph, {"messages": history}, answer_nodes={"pdf_rag"},
            config=self._run_config(), show_sources=True, card_key=self._next_card_key(),
            status="Reading your document…", extras_key=extras_key, extras=extras,
        ))

    def _run_deep_research(self):
        from langgraph.types import Command
        from src.langgraphagenticai.nodes.research_nodes import MAX_REVIEWED_QUESTIONS, parse_questions

        job = self._job
        action, action_job = st.session_state.pop("research_action", None) or (None, None)
        if job is not None and action_job == job.id and job.status == "paused":
            if action == "approve":
                edited = parse_questions(st.session_state.get(f"research_plan_text_{job.id}", ""),
                                         limit=MAX_REVIEWED_QUESTIONS) or job.plan
                self._start_research(Command(resume={"plan": edited}), job.thread_id,
                                     ResearchProgress(total=len(edited), resumed=True, plan=edited))
                return
            if action == "cancel":
                jobs.cancel(job)          # the job view below then offers "Run again"
                return

        if self._busy() or self._run_again(lambda text: self._new_research(text)):
            return
        if self.user_message and job is not None and job.status == "paused":
            jobs.cancel(job)              # a new topic replaces a plan that was waiting for approval
        if not self._start_turn():
            return
        self._new_research(self.user_message)

    def _new_research(self, topic: str):
        thread_id = f"research-{st.session_state.current_conversation_id}-{uuid.uuid4().hex[:8]}"
        self._start_research({"messages": [HumanMessage(content=topic)]}, thread_id, ResearchProgress())

    def _start_research(self, inputs, thread_id: str, progress: ResearchProgress):
        self._start_job(inputs, thread_id=thread_id, progress=progress,
                        auto_approve=True)   # no approval step: the planner's questions go straight to the researchers

    # ---------------- background jobs (Deep Research / AI News) ----------------
    def _start_job(self, inputs, thread_id: str | None = None, progress: ResearchProgress | None = None, auto_approve: bool = False):
        base = {"configurable": {"thread_id": thread_id}, "recursion_limit": 30} if thread_id else None
        job = jobs.start(self.graph, inputs, self._run_config(base), st.session_state.current_conversation_id,
                         self.usecase, thread_id=thread_id, progress=progress, auto_approve=auto_approve)
        self._job, self._job_started = job, True
        self._clear_pending()
        _live_job_view(job.id)

    def _busy(self) -> bool:
        """A new message while this chat's job is still running: say so instead of starting a second run."""
        if self.user_message and self._job is not None and self._job.status == "running":
            st.info("Netra is still working on the previous request in this chat. "
                    "It will appear here when it's done, or start a **New chat** to ask something else.")
            self.user_message = None
            return True
        return False

    def _run_again(self, start) -> bool:
        """'Run again' was clicked: re-run the last question of this chat (it is already saved)."""
        cid = st.session_state.current_conversation_id
        history = st.session_state.chat_history
        if cid is None or st.session_state.get("run_again") != cid or not history or history[-1][0] != "user":
            return False
        st.session_state.run_again = None
        start(history[-1][1])
        return True

    def _render_job_state(self):
        """Show what the chat's background job is doing, or offer to run an unanswered question again."""
        cid = st.session_state.current_conversation_id
        history = st.session_state.chat_history
        job = self._job
        snap = job.snapshot() if job is not None else None

        if snap and snap["status"] == "running":
            _live_job_view(job.id)
            return
        if snap and snap["status"] == "paused" and self.usecase == "Deep Research":
            if snap["progress_html"]:
                st.markdown(snap["progress_html"], unsafe_allow_html=True)
            self._render_plan_review(job)
            return
        if snap and snap["status"] == "done" and not job.delivered:
            job.delivered = True
            if not (history and history[-1] == ("assistant", snap["answer"])):   # reopened chats already have it
                history.append(("assistant", snap["answer"]))      # the worker already saved it to the DB
                if job.run_id:
                    st.session_state.run_ids[f"{cid}:{len(history) - 1}"] = job.run_id
                st.rerun()

        if not history or history[-1][0] != "user":
            return
        # the last question has no answer: the run failed, was cancelled, or was lost in an app restart
        if snap and snap["status"] == "error":
            st.error(snap["error"])
        elif snap and snap["status"] == "cancelled":
            st.info("Research cancelled.")
        else:
            st.info("This request didn't finish (the app may have restarted).")
        if self.graph is not None:
            st.button("Run again", icon=":material/refresh:", key=f"run_again_{cid}",
                      on_click=_request_run_again, args=(cid,))

    # ---------------- utils ----------------
    def _run_config(self, base: dict | None = None) -> dict:
        """
        RunnableConfig for a graph run. The run id, name, tags and metadata label each
        run in LangSmith (when LANGSMITH_TRACING is on), so traces can be filtered by
        feature, user or conversation, and 👍/👎 feedback attaches to the right run.
        """
        config = dict(base or {})
        self._last_run_id = uuid.uuid4()
        config["run_id"] = self._last_run_id
        config["run_name"] = f"netra · {self.usecase}"
        config["tags"] = ["netra", self.usecase]
        config["metadata"] = {
            "usecase": self.usecase,
            "user_id": (st.session_state.get("authenticated_user") or {}).get("id"),
            "conversation_id": st.session_state.get("current_conversation_id"),
            "model": st.session_state.get("selected_groq_model"),
        }
        return config

    def _history_as_messages(self):
        """Saved (role, text) history -> LangChain messages (includes the current question)."""
        return [
            HumanMessage(content=m) if r == "user" else AIMessage(content=m)
            for r, m in st.session_state.chat_history
        ]
