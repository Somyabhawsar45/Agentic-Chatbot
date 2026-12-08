"""Pinned chats, history groups, the account card line, the typing greeting and the typing hints."""
from datetime import datetime, timedelta

from src.langgraphagenticai.database import db_utils
from src.langgraphagenticai.ui.streamlitui import components as c
from src.langgraphagenticai.ui.streamlitui.loadui import account_status, history_groups
from src.langgraphagenticai.ui.streamlitui.modes import hints


def _user(name):
    return db_utils.create_user(name, name, f"{name}@x.test", "hash")


def test_pinned_chats_come_first_and_only_the_owner_can_pin():
    owner, other = _user("pin_owner"), _user("pin_other")
    first = db_utils.create_conversation(owner, "Netra Agent", "first")
    second = db_utils.create_conversation(owner, "Netra Agent", "second")

    assert [c["id"] for c in db_utils.get_conversations(owner, "Netra Agent")] == [second, first]
    db_utils.set_pinned(owner, first, True)
    convos = db_utils.get_conversations(owner, "Netra Agent")
    assert [c["id"] for c in convos] == [first, second] and convos[0]["pinned"] == 1

    db_utils.set_pinned(other, second, True)                  # someone else's chat: nothing changes
    assert not next(c for c in db_utils.get_conversations(owner, "Netra Agent") if c["id"] == second)["pinned"]
    assert db_utils.owns_conversation(owner, first) and not db_utils.owns_conversation(other, first)


def test_history_groups_put_pinned_first_then_dates():
    now = datetime.now()
    convos = [
        {"id": 1, "title": "a", "created_at": now.isoformat(), "pinned": 0},
        {"id": 2, "title": "b", "created_at": (now - timedelta(days=1)).isoformat(), "pinned": 1},
        {"id": 3, "title": "c", "created_at": (now - timedelta(days=1)).isoformat(), "pinned": 0},
    ]
    groups = history_groups(convos)
    assert [name for name, _ in groups] == ["Pinned", "Today", "Yesterday"]
    assert [c["id"] for c in groups[0][1]] == [2]
    assert history_groups([]) == []


def test_account_status_line():
    assert account_status({"guest": True}, used=3, limit=10) == "7 messages left"
    assert account_status({"guest": True}, used=9, limit=10) == "1 message left"
    assert account_status({"guest": True}, used=15, limit=10) == "0 messages left"
    assert account_status({"username": "somya"}, used=0, limit=10) == "@somya"


def test_typed_greeting_escapes_and_keeps_words_whole():
    out = c.typed_html("Hi <b>Al</b>, ", "what can I help with?")
    assert "<b>" not in out and "&lt;" in out                       # names are escaped
    assert 'aria-label="Hi &lt;b&gt;Al&lt;/b&gt;, what can I help with?"' in out
    assert out.count('class="tw"') == 7                              # one per word
    assert ";color:#9dc0ff" in out and ";color:#4f8ef7" in out       # blue fades across the highlight
    assert 'class="type-cur"' in out


def test_typing_hints_css():
    css = c.typing_hints_css(['Say "hi"', "Two"])
    assert css.startswith("<style>") and "@keyframes netraHints" in css
    assert '{content:"Say \\"hi\\"▏"}' in css                       # typed letter by letter, quotes escaped
    assert '{content:"Two"}' in css
    assert "textarea:placeholder-shown" in css and "prefers-reduced-motion" in css
    assert c.typing_hints_css([]) == "" and c.typing_hints_css(["  "]) == ""


def test_typing_hints_play_once_then_rest():
    css = c.typing_hints_css(["One", "Two", "Three", "Four"], rest="Ask anything…")
    assert "infinite" not in css and "step-end 1 forwards" in css     # types once, never loops
    assert '100%{content:"Ask anything…"}' in css                       # ends on the still text
    assert ":focus-within" in css                                       # clicking in stops it
    assert '"Four' not in css                                           # only the first three hints


class _Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t

    def sleep(self, s):
        self.t += s


def test_typewriter_paces_a_burst_and_finishes():
    clock, frames = _Clock(), []
    tw = c.Typewriter(lambda text, done: frames.append((text, done)), chars_per_sec=100,
                      max_catch_up=100, clock=clock, sleep=clock.sleep)
    tw.feed("x" * 500)                       # the whole answer arrives at once (Groq is fast)
    assert frames and len(frames[-1][0]) < 50 and not frames[-1][1]   # only a little is shown
    tw.finish()
    assert frames[-1] == ("x" * 500, True)
    assert 4.5 <= clock.t <= 5.5             # 500 chars at 100/s


def test_typewriter_catches_up_on_long_answers():
    clock = _Clock()
    tw = c.Typewriter(lambda *_: None, chars_per_sec=100, max_catch_up=2, clock=clock, sleep=clock.sleep)
    tw.feed("y" * 10_000)
    tw.finish()
    assert clock.t <= 2.5                    # a long answer never takes much longer than max_catch_up


def test_typewriter_reset_and_new_final_text():
    clock, frames = _Clock(), []
    tw = c.Typewriter(lambda text, done: frames.append((text, done)), clock=clock, sleep=clock.sleep)
    tw.feed("text before a tool call")
    tw.reset()
    tw.finish("the real answer")
    assert frames[-1] == ("the real answer", True)


def test_every_mode_has_hints():
    for usecase in ("Netra Agent", "Basic Chatbot", "Chatbot With Web", "Chat with PDF", "AI News", "Deep Research"):
        assert hints(usecase), usecase
    # removed modes show the hints of the mode that replaced them
    assert hints("AI News") == hints("Chatbot With Web")
    assert any("news" in h.lower() for h in hints("Chatbot With Web"))


def test_sample_report_pages_and_questions():
    from src.langgraphagenticai.ui.streamlitui import sample_doc
    pages = sample_doc.sample_pages()
    assert sample_doc.sample_available() and len(pages) == 7
    assert pages[0].startswith("MERIDIAN PAYMENTS LTD") and "4,820" in pages[1]   # page 2 = financial highlights
    assert len(sample_doc.SAMPLE_QUESTIONS) == 4 and all(q.endswith("?") for _, q in sample_doc.SAMPLE_QUESTIONS)


def test_tool_call_status_says_what_the_agent_is_doing():
    web = c.tool_call_status([{"name": "tavily_search", "args": {"query": "  latest   AI news "}}])
    assert web == "Searching the web for “latest AI news”…"
    long = c.tool_call_status([{"name": "tavily_search", "args": {"query": "x" * 200}}])
    assert len(long) < 80 and long.endswith("…”…")
    assert c.tool_call_status([{"name": "tavily_search", "args": {}}]) == "Searching the web…"
    assert c.tool_call_status([{"name": "search_pdf", "args": {"query": "q"}}]) == "Reading your document…"
    assert c.tool_call_status([{"name": "save_memory", "args": {}}]) == "Saving that to memory…"
    assert c.tool_call_status([{"name": "other"}]) == "Working…" and c.tool_call_status([]) == "Working…"


def test_tool_result_status():
    assert c.tool_result_status("tavily_search", 5) == "Reading 5 sources…"
    assert c.tool_result_status("tavily_search", 1) == "Reading 1 source…"
    assert c.tool_result_status("tavily_search", 0) == "Writing the answer…"
    assert c.tool_result_status("save_memory") == "Writing the answer…"


def test_thinking_label_is_escaped():
    from src.langgraphagenticai.ui.streamlitui.display_result import thinking_html
    out = thinking_html('Searching the web for “<b>x</b>”…')
    assert "<b>" not in out and "&lt;b&gt;" in out
    assert "Thinking…" in thinking_html()


def test_chat_box_placeholder_never_changes():
    # a different placeholder makes Streamlit build a new chat box, which dropped the 2nd message
    import pathlib
    main = pathlib.Path("src/langgraphagenticai/main.py").read_text(encoding="utf-8")
    assert main.count("st.chat_input(CHAT_BOX_PLACEHOLDER") == main.count("st.chat_input(") == 2
    assert c.CHAT_BOX_PLACEHOLDER == "Message Netra…"
    assert "research" in c.welcome_box_text("Deep Research")
    assert "PDF" in c.welcome_box_text("Chat with PDF")
    # short enough for a phone's message box (about 25 characters fit)
    assert all(len(c.welcome_box_text(m)) <= 26 for m in ("Deep Research", "Chat with PDF", "Basic Chatbot"))


def test_live_feel_script_survives_streamlit():
    import re
    from src.langgraphagenticai.ui.streamlitui.display_result import live_feel_js
    out = live_feel_js()
    assert out.count("<script>") == 1 == out.count("</script>")         # only one script per st.html runs
    script = re.search(r"<script>(.*)</script>", out, re.S).group(1)
    assert "<div" not in script and "<span" not in script                # tags in a script got it dropped
    assert "data:image" not in out and len(out) < 20_000                  # no picture re-sent on every rerun
    assert "CSS.highlights" in script and "stChatInputSubmitButton" in script


def test_instant_views_have_every_mode_and_stay_small():
    from src.langgraphagenticai.ui.streamlitui.display_result import instant_views_html, welcome_hero_html
    out = instant_views_html("Asha", "Deep Research")
    for slug in ("basic_chatbot", "chatbot_with_web", "chat_with_pdf", "deep_research"):
        assert f"nt-pv-{slug}" in out
    assert "nt-cur-deep_research" in out and "data:image" not in out and len(out) < 8_000
    assert "Deep Research" in welcome_hero_html("Deep Research", "Asha") and "hero-eye" in welcome_hero_html("Basic Chatbot", "Asha")


def test_guest_opening_script_survives_streamlit():
    import re
    from src.langgraphagenticai.ui.streamlitui.theme import CSS, GUEST_OPENING_JS
    assert GUEST_OPENING_JS.count("<script>") == 1 == GUEST_OPENING_JS.count("</script>")
    script = re.search(r"<script>(.*)</script>", GUEST_OPENING_JS, re.S).group(1)
    assert "<div" not in script and "<span" not in script                # tags in a script got it dropped
    assert "st-key-guest_btn" in script and ".netra-opening" in CSS


def test_guest_setup_uses_a_cheap_hash():
    # the guest's password is a random secret nobody knows; full-strength bcrypt only slowed "Try it now"
    import pathlib
    src = pathlib.Path("app.py").read_text(encoding="utf-8")
    assert "gensalt(rounds=4)" in src and "GUEST_OPENING_JS" in src


def test_new_question_gets_a_thinking_card_until_the_answer_card():
    import pathlib
    src = pathlib.Path("src/langgraphagenticai/ui/streamlitui/display_result.py").read_text(encoding="utf-8")
    assert 'key="ai_msg_pending"' in src
    # taken away when the answer card or job card shows, and whatever happens
    assert src.count("self._clear_pending()") >= 3


def test_report_footnotes_render_as_numbers():
    from src.langgraphagenticai.ui.streamlitui.components import clean_markdown
    out = clean_markdown("in the US[^1]. More[^2][^3]\n[^1]: A source\n```\nx = a[^1]\n```")
    assert "US[1]. More[2][3]" in out and "[1] A source" in out
    assert "x = a[^1]" in out                       # code is left alone


def test_trace_line_uses_plain_tool_names():
    from src.langgraphagenticai.ui.streamlitui.components import tool_label
    assert tool_label("tavily_search") == "web search"
    assert tool_label("search_pdf") == "your document" and tool_label("save_memory") == "memory"


def test_phone_menu_tap_only_closes_it_and_delete_asks_twice():
    from src.langgraphagenticai.ui.streamlitui.loadui import PHONE_SIDEBAR_JS
    assert "pointerdown" in PHONE_SIDEBAR_JS and "stopImmediatePropagation" in PHONE_SIDEBAR_JS
    assert "Tap again to delete" in PHONE_SIDEBAR_JS and "st-key-dangerzone_" in PHONE_SIDEBAR_JS
    script = PHONE_SIDEBAR_JS.split("<script>", 1)[1]
    assert "<div" not in script and "<span" not in script


def test_cut_off_answer_is_kept_even_without_stop():
    import inspect
    from src.langgraphagenticai.ui.streamlitui.display_result import DisplayResultStreamlit
    src = inspect.getsource(DisplayResultStreamlit._save_stopped_answer)
    assert "if not stopped" not in src and "partial_answer" in src


def test_site_names_drop_web_prefixes():
    assert c.get_domain("https://www-pub.iaea.org/MTCD/x.pdf") == "iaea.org"
    assert c.get_domain("https://www.bbc.co.uk/news") == "bbc.co.uk"
    assert c.get_domain("https://m.youtube.com/watch") == "youtube.com"
    assert c.get_domain("https://en.m.wikipedia.org/wiki/X") == "en.m.wikipedia.org"
    assert c.get_domain("https://WWW.Example.com:8080/a?b") == "example.com"
    assert c.get_domain("www.com") == "www.com" and c.get_domain("not a link") == "not a link"


def test_old_saved_trace_lines_read_like_new_ones():
    old = "Agent trace · 3 steps · 4.2s · used tavily_search, search_pdf, tavily_search"
    assert c.friendly_trace_label(old) == "Agent trace · 3 steps · 4.2s · used web search, your document"
    new = "Agent trace · 1 step · 0.8s · used web search"
    assert c.friendly_trace_label(new) == new
    assert c.friendly_trace_label("Agent trace · 1 step · 0.8s · no tools needed").endswith("no tools needed")


def test_attached_pdf_shows_in_the_question_bubble():
    from src.langgraphagenticai import vision
    from src.langgraphagenticai.ui.streamlitui.display_result import user_message_html
    saved = vision.with_pdf_note("Who is the head baker?", "orion.pdf")
    assert vision.split_pdf_note(saved) == ("Who is the head baker?", "orion.pdf")
    assert vision.split_pdf_note("plain question") == ("plain question", None)
    bubble = user_message_html("Who is the head baker?", pdf_name="orion <b>.pdf")
    assert "picture_as_pdf" in bubble and "orion &lt;b&gt;.pdf" in bubble


def test_new_question_gets_its_edit_button_once_answered():
    import inspect
    from src.langgraphagenticai.ui.streamlitui.display_result import DisplayResultStreamlit
    src = inspect.getsource(DisplayResultStreamlit)
    assert "self._show_new_edit_button()" in src and "self._edit_slot = st.empty()" in src
    assert "and not self.user_message" not in inspect.getsource(DisplayResultStreamlit._render_user)


def test_phone_start_screen_note_sits_clear_of_the_cards():
    from src.langgraphagenticai.ui.streamlitui.theme import CSS
    assert 'html:has([class*="st-key-starter_"]) .stToastContainer{top: 124px' in CSS


def test_failed_answer_does_not_redraw_an_older_edit_button(monkeypatch):
    """After a failed answer the question is taken back, so the last pair in the chat is an older one
    that already has its Edit button: drawing another with the same key crashed the page."""
    from unittest.mock import MagicMock
    from src.langgraphagenticai.ui.streamlitui import display_result as dr

    state = {"current_conversation_id": 7,
             "chat_history": [("user", "q1"), ("assistant", "a1"), ("user", "q2"), ("assistant", "a2")]}
    monkeypatch.setattr(dr.st, "session_state", type("S", (dict,), {"__getattr__": dict.__getitem__})(state))
    ui = dr.DisplayResultStreamlit.__new__(dr.DisplayResultStreamlit)
    ui.usecase, ui.graph = next(iter(dr.CHAT_MODES)), object()

    old = ui._edit_slot = MagicMock()
    ui._edit_index = 4                               # q3 failed and was taken back
    ui._show_new_edit_button()
    old.container.assert_not_called()

    slot = ui._edit_slot = MagicMock()
    ui._edit_index = 2                               # q2 was just answered
    ui._show_new_edit_button()
    slot.container.assert_called_once()
    assert slot.container.call_args.kwargs["key"] == "useractions_2"
