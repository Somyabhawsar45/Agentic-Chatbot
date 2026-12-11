"""Writing an answer live: the Stop button, web sources and PDF citations, and streaming a graph's output."""
import html
import json
import logging
import time

import streamlit as st
from langchain_core.messages import AIMessage, AIMessageChunk, ToolMessage

from src.langgraphagenticai import vision
from src.langgraphagenticai.ui.streamlitui.theme import html_block
from src.langgraphagenticai.ui.streamlitui.components import (
    citation_chips_html, clean_markdown, clean_snippet, dedupe_citations, describe_step,
    friendly_error, get_domain, source_pills_html,
    timeline_html, unique_sources, Typewriter,
    tool_call_status, tool_result_status, tool_label, friendly_trace_label,
)
from src.langgraphagenticai.ui.streamlitui.chat_html import AI_HEAD, BUSY_HTML, render_thinking


# =====================================================================
# Stop generating
# =====================================================================
# While an answer is written, a "Stop" pill floats over the message box. Clicking it makes Streamlit
# end this run and start a new one. The text written so far is kept in session state as it streams,
# and the new run saves it as the answer (DisplayResultStreamlit._save_stopped_answer).

def _request_stop():
    st.session_state.stop_requested = True


def _show_stop_button():
    slot = st.bottom.empty()           # the message box's own area at the bottom of the page
    with slot.container(key="stopgen"):
        st.button("Stop", icon=":material/stop_circle:", key="stop_gen_btn", on_click=_request_stop,
                  help="Stop generating")
    return slot


def _keep_partial(text: str):
    st.session_state.partial_answer = {"cid": st.session_state.get("current_conversation_id"), "text": text}


def _drop_partial():
    st.session_state.pop("partial_answer", None)


EMPTY_ANSWER_MESSAGE = "Netra couldn't finish that answer. Send it again, or pick Smart in the model menu."


def _show_empty_answer():
    """The model ended without writing anything (e.g. all of its output went to hidden reasoning).
    Say so, and give the question back like any failed answer. It used to be treated as a success:
    the question stayed on screen with no answer and no message."""
    logging.getLogger("netra").warning("Empty answer from the model")
    st.error(EMPTY_ANSWER_MESSAGE)
    st.session_state.answer_failed = True     # _answer_turn gives the message back (not counted)


MAX_TURN_EXTRAS = 300


def _turn_extras() -> dict:
    """
    "conversation:index" -> what was shown under that answer (trace, page chips, web sources), so it
    still shows after the next message. Kept for this browser session; the oldest are dropped.
    """
    extras = st.session_state.setdefault("turn_extras", {})
    while len(extras) > MAX_TURN_EXTRAS:
        extras.pop(next(iter(extras)))
    return extras


# =====================================================================
# Sources & citations
# =====================================================================

def render_search_results(results: list):
    """Detailed source cards (title, domain, snippet). Only http(s) links are rendered."""
    for i, r in enumerate(unique_sources(results)[:8], 1):
        title = html.escape(r.get("title") or "Untitled")
        link = html.escape(r["url"], quote=True)
        snippet = html.escape(clean_snippet(r.get("content", ""), max_len=200))
        domain = html.escape(get_domain(r["url"]))
        st.markdown(html_block(
            f"""<div style="background:var(--bg-raised);border:1px solid var(--border);border-left:3px solid var(--accent);
            border-radius:12px;padding:12px 16px;margin-bottom:10px;">
            <div style="display:flex;align-items:center;gap:8px;margin-bottom:6px;">
            <span class="src-num">{i}</span>
            <span style="color:var(--text-4);font-size:11.5px;">{domain}</span></div>
            <a href="{link}" target="_blank" rel="noopener noreferrer" style="color:var(--text);font-weight:600;font-size:13.5px;
            text-decoration:none;line-height:1.4;display:block;margin-bottom:4px;">{title}</a>
            <div style="color:var(--text-3);font-size:12.5px;line-height:1.6;">{snippet}</div></div>"""),
            unsafe_allow_html=True,
        )


def parse_tavily_results(msg: ToolMessage) -> list:
    """Extract the list of {title, url, content} results from a Tavily ToolMessage."""
    if not isinstance(msg.content, str):
        return []
    try:
        raw = json.loads(msg.content)
    except json.JSONDecodeError:
        return []
    if isinstance(raw, dict):
        return raw.get("results", []) or []
    if isinstance(raw, list):
        return raw
    return []


def render_sources(results: list):
    """Numbered domain pills under the answer, plus a details box with the source cards."""
    unique = unique_sources(results)
    if not unique:
        return
    st.markdown(source_pills_html(unique), unsafe_allow_html=True)
    with st.expander(f"Source details · {len(unique)}", icon=":material/public:", expanded=False):
        render_search_results(unique)


def render_pdf_citations(citations: list, answer: str = ""):
    """'p. 7' chips under the answer (the pages it cites first); each opens the exact passage."""
    chips = citation_chips_html(citations, answer)
    if chips:
        st.markdown(chips, unsafe_allow_html=True)


# =====================================================================
# Live execution trace
# =====================================================================

def stream_graph_answer(
    graph,
    inputs,
    answer_nodes: set,
    config: dict | None = None,
    show_sources: bool = False,
    show_trace: bool = False,
    card_key: str = "ai_msg_live",
    status: str = "Thinking…",
    extras_key: str = "turnextra_live",
    extras: dict | None = None,
) -> str:
    """
    Runs the graph and types the assistant's answer out token by token, inside
    a Netra message card. Until the first words arrive, a short line says what Netra is doing:
    `status` at first, then e.g. 'Searching the web for "x"…' and 'Reading 5 sources…'.

    - "messages" stream mode gives LLM tokens as they are generated; only tokens
      from `answer_nodes` are shown.
    - "updates" stream mode gives each node's output as it finishes. It drives
      the live execution trace, collects web sources / PDF citations (shown once,
      under the answer) and notices when the graph pauses for human review.
    Returns the final answer text ("" if the run paused or failed). What was shown under it (trace,
    page chips, web sources) goes into `extras`, so the answer can be drawn the same way later.
    The layout (busy marker, card, extras row) matches DisplayResultStreamlit._render_assistant.
    (Deep Research and AI News don't use this: they run as background jobs, see jobs.py.)
    """
    busy = st.empty()
    busy.markdown(BUSY_HTML, unsafe_allow_html=True)
    trace_lines = []
    web_results = []
    pdf_citations: list = []

    slot = st.empty()
    with slot.container(key=card_key):
        st.markdown(AI_HEAD, unsafe_allow_html=True)
        placeholder = st.empty()
        render_thinking(placeholder, status)
    # under the answer: the trace (a small "✓ 3 steps · 2.5s" line), then page chips and web sources
    extras_row = st.container(key=extras_key)
    trace = extras_row.status("Agent trace", expanded=False) if show_trace else None
    trace_box = trace.empty() if trace is not None else None
    stop = _show_stop_button()

    answer = ""
    fallback_answer = ""  # complete AIMessage from node output, if tokens didn't stream
    typer = Typewriter(lambda text, done: placeholder.markdown(clean_markdown(text)))
    started = last_step = time.perf_counter()
    step_count = 0
    tools_used = []
    paused = False

    try:
        for stream_mode, data in graph.stream(inputs, config=config, stream_mode=["messages", "updates"]):
            if stream_mode == "messages":
                chunk, meta = data
                if (
                    isinstance(chunk, AIMessageChunk)
                    and isinstance(chunk.content, str)
                    and chunk.content
                    and meta.get("langgraph_node") in answer_nodes
                    # helper calls inside an answer node (e.g. Ask a PDF rewriting a follow-up
                    # into a search query) are tagged "nostream": their text is not the answer
                    and "nostream" not in (meta.get("tags") or [])
                ):
                    answer += chunk.content
                    _keep_partial(answer)
                    typer.feed(answer)
                continue

            for node, node_output in data.items():
                if node == "__interrupt__":
                    paused = True
                    continue
                if not isinstance(node_output, dict):
                    continue
                now = time.perf_counter()
                step_count += 1
                if trace is not None and trace_box is not None:
                    trace_lines.extend(describe_step(node, node_output, now - last_step))
                    trace_box.markdown(timeline_html(trace_lines), unsafe_allow_html=True)
                    # the status line above already says what is happening in plain words
                    trace.update(label=f"Agent trace · {step_count} step{'' if step_count == 1 else 's'}…")
                last_step = now

                pdf_citations.extend(node_output.get("citations") or [])     # Chat with PDF node
                for f in node_output.get("findings") or []:                 # Deep Research
                    web_results.extend(f.get("sources", []))

                msgs = node_output.get("messages", [])
                if not isinstance(msgs, list):
                    msgs = [msgs]
                for m in msgs:
                    if isinstance(m, ToolMessage):
                        tools_used.append(m.name or node)
                        found = 0
                        if (m.name or "").startswith("tavily"):
                            found = len(parse_tavily_results(m))
                            web_results.extend(parse_tavily_results(m))
                        elif m.name == "search_pdf" and isinstance(m.artifact, list):
                            pdf_citations.extend(m.artifact)
                        # any text before the tool call wasn't the final answer
                        answer, fallback_answer = "", ""
                        _keep_partial("")
                        typer.reset()
                        render_thinking(placeholder, tool_result_status(m.name, found))
                    elif isinstance(m, AIMessage) and getattr(m, "tool_calls", None):
                        # the agent decided to use a tool: say which, before it runs
                        answer, fallback_answer = "", ""
                        _keep_partial("")
                        typer.reset()
                        render_thinking(placeholder, tool_call_status(m.tool_calls))
                    elif isinstance(m, AIMessage) and isinstance(m.content, str) and m.content:
                        fallback_answer = m.content
    except Exception as e:
        if trace is not None:
            trace.update(label="Run failed", state="error")
        slot.empty()
        busy.empty()
        stop.empty()
        _drop_partial()
        st.error(friendly_error(e))
        st.session_state.answer_failed = True     # _answer_turn gives the message back (not counted)
        return ""

    answer = answer or fallback_answer
    if answer and not paused:
        typer.finish(answer)      # type out the rest at reading pace (Stop still works meanwhile)
    busy.empty()
    stop.empty()
    _drop_partial()
    elapsed = time.perf_counter() - started
    trace_label = None
    if trace is not None:
        if paused:
            trace.update(label=f"Plan ready · {elapsed:.1f}s · waiting for your approval", state="complete")
        else:
            used = (f" · used {', '.join(dict.fromkeys(tool_label(t) for t in tools_used))}" if tools_used
                    else " · no tools needed")
            steps = f"{step_count} step{'' if step_count == 1 else 's'}"
            trace_label = f"Agent trace · {steps} · {elapsed:.1f}s{used}"
            trace.update(label=trace_label, state="complete", expanded=False)

    if not answer:
        slot.empty()
        if not paused:
            _show_empty_answer()
        return ""
    placeholder.markdown(clean_markdown(answer))
    if show_sources:
        with extras_row:
            render_pdf_citations(pdf_citations, answer)
            render_sources(web_results)
    if extras is not None:
        extras.update(
            trace={"label": trace_label, "lines": list(trace_lines)} if trace_label else None,
            pdf=dedupe_citations(pdf_citations) if show_sources else [],
            web=_slim_sources(web_results) if show_sources else [],
        )
    return answer


def stream_llm_answer(llm, messages: list, card_key: str, extras_key: str = "turnextra_live") -> str:
    """Like stream_graph_answer, for one direct model call (questions about a picture)."""
    busy = st.empty()
    busy.markdown(BUSY_HTML, unsafe_allow_html=True)
    slot = st.empty()
    with slot.container(key=card_key):
        st.markdown(AI_HEAD, unsafe_allow_html=True)
        placeholder = st.empty()
        render_thinking(placeholder, "Looking at your picture…")
    st.container(key=extras_key)          # nothing goes here, but the layout matches every other answer
    stop = _show_stop_button()
    raw = ""
    typer = Typewriter(lambda text, done: placeholder.markdown(clean_markdown(text)))
    try:
        for chunk in llm.stream(messages):
            text = chunk.content if isinstance(chunk.content, str) else ""
            if not text:
                continue
            raw += text
            shown = vision.strip_thinking(raw)
            _keep_partial(shown)
            if shown.strip():
                typer.feed(shown)
    except Exception as e:
        slot.empty()
        busy.empty()
        stop.empty()
        _drop_partial()
        st.error(friendly_error(e))
        st.session_state.answer_failed = True     # _answer_turn gives the message back (not counted)
        return ""
    answer = vision.strip_thinking(raw).strip()
    if answer:
        typer.finish(answer)
    busy.empty()
    stop.empty()
    _drop_partial()
    if not answer:
        slot.empty()
        _show_empty_answer()
        return ""
    placeholder.markdown(clean_markdown(answer))
    return answer


def render_turn_extras(extras: dict, answer: str):
    """An earlier answer's trace line, page chips and web sources, drawn the same way as when it was written."""
    trace = extras.get("trace")
    if trace:
        with st.status(friendly_trace_label(trace["label"]), state="complete", expanded=False):
            st.markdown(timeline_html(trace["lines"]), unsafe_allow_html=True)
    render_pdf_citations(extras.get("pdf") or [], answer)
    render_sources(extras.get("web") or [])


def _slim_sources(results: list) -> list:
    """What an answer's sources need to be drawn again later (kept small: it stays in the session)."""
    return [{"title": r.get("title"), "url": r.get("url"), "content": (r.get("content") or "")[:400]}
            for r in unique_sources(results)[:8]]
