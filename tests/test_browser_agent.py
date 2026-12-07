"""
"Browse for me": the browser agent's safety rules, page view, agent loop and mode, all offline.
A fake browser stands in for Playwright and a fake model for Groq, so nothing opens or calls out.
"""
import importlib
import itertools

import pytest
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

from src.langgraphagenticai.browser import safety
from src.langgraphagenticai.browser.session import BrowserError, format_snapshot
from src.langgraphagenticai.browser.tools import BROWSER_TOOL_NAMES, make_browser_tools
from src.langgraphagenticai.graph.graph_builder import GraphBuilder
from src.langgraphagenticai.memory.checkpointer import agent_config
from src.langgraphagenticai.nodes import browser_agent_node
from src.langgraphagenticai.nodes.browser_agent_node import BrowserAgentNode, compact_pages, steps_this_turn
from src.langgraphagenticai.ui.streamlitui.components import tool_call_status, tool_label, tool_result_status


# ---------------------------------------------------------------------------
# Safety rules
# ---------------------------------------------------------------------------

def test_only_web_pages_open():
    assert safety.check_url("books.toscrape.com") is None
    assert safety.check_url("https://en.wikipedia.org/wiki/Main_Page") is None
    for url in ("file:///C:/Windows/win.ini", "javascript:alert(1)", "chrome://settings", "ftp://x.com"):
        assert safety.check_url(url) is not None


def test_remote_browser_never_opens_the_servers_own_network():
    for url in ("http://localhost:8501", "http://127.0.0.1", "http://10.0.0.5/admin", "http://192.168.1.1",
                "http://169.254.169.254/latest/meta-data", "http://[::1]/"):
        assert safety.check_url(url, remote=True) is not None, url
        assert safety.check_url(url, remote=False) is None      # your own laptop: local pages are fine


def test_blocked_sites_from_settings(monkeypatch):
    monkeypatch.setenv("BROWSER_BLOCKED_SITES", "example.com, bad.org")
    assert safety.check_url("https://shop.example.com/x") is not None
    assert safety.check_url("https://bad.org") is not None
    assert safety.check_url("https://notexample.com") is None


@pytest.mark.parametrize("text", ["Buy now", "Pay", "Place your order", "Proceed to checkout", "Subscribe",
                                  "Delete account", "Confirm payment", "Donate"])
def test_never_clicks_money_or_delete_buttons(text):
    assert safety.check_click({"text": text}) == safety.STOP_MONEY


@pytest.mark.parametrize("text", ["Sign in", "Log in", "Login", "Sign up", "Create an account", "Register"])
def test_stops_at_sign_in(text):
    assert safety.check_click({"text": text}) == safety.STOP_LOGIN


@pytest.mark.parametrize("text", ["Travel", "Add to basket", "Next", "Display settings", "PayPal help", "Search"])
def test_ordinary_clicks_are_allowed(text):
    assert safety.check_click({"text": text}) is None


@pytest.mark.parametrize("field", [
    {"type": "password"}, {"name": "card-number"}, {"autocomplete": "cc-number"}, {"name": "cvv"},
    {"placeholder": "One-time code"}, {"id": "aadhaar"}, {"name": "account_number"}, {"placeholder": "PIN"},
])
def test_never_types_into_sensitive_fields(field):
    assert safety.check_typing(field, "anything") == safety.STOP_FIELD


def test_never_types_card_or_account_numbers():
    assert safety.check_typing({"type": "text", "name": "q"}, "4111 1111 1111 1111") == safety.STOP_NUMBER
    assert safety.check_typing({"type": "text", "name": "q"}, "travel books") is None
    assert safety.check_typing({"type": "search", "placeholder": "Search"}, "2026") is None


def test_captcha_is_noticed():
    assert safety.looks_like_captcha("Please verify you are human")
    assert safety.looks_like_captcha("", has_captcha_frame=True)
    assert not safety.looks_like_captcha("Travel books")


# ---------------------------------------------------------------------------
# How a page reads to the model
# ---------------------------------------------------------------------------

def test_page_view_numbers_things_inline_and_lists_fields():
    snap = {
        "text": "Books to Scrape\n[4] Travel\n[5] Add to basket",
        "items": [{"id": 4, "tag": "a", "text": "Travel", "inline": True},
                  {"id": 5, "tag": "button", "text": "Add to basket", "inline": True},
                  {"id": 6, "tag": "input", "type": "search", "placeholder": "Search books", "inline": False}],
        "scrollY": 0, "height": 2400, "vh": 800,
    }
    text = format_snapshot("All products", "https://books.toscrape.com/", snap)
    assert text.startswith("Page: All products — https://books.toscrape.com/")
    assert "screen 1 of about 3 (scroll down for more)" in text
    assert "[4] Travel" in text
    assert '[6] field (search) "Search books"' in text
    assert "[4] link" not in text        # inline items aren't listed twice
    assert safety.STOP_CAPTCHA not in text


def test_page_view_says_stop_at_a_captcha():
    snap = {"text": "Are you a robot?", "items": [], "captcha": False, "scrollY": 0, "height": 800, "vh": 800}
    assert safety.STOP_CAPTCHA in format_snapshot("Check", "https://x.com", snap)


# ---------------------------------------------------------------------------
# A fake browser
# ---------------------------------------------------------------------------

def page(title, url, body, **extra):
    return {"text": f"Page: {title} — {url}\n\nOn screen:\n{body}", "url": url, "title": title,
            "screenshot": b"\xff\xd8jpeg", "captcha": False, **extra}


class FakeBrowser:
    def __init__(self):
        self.calls = []

    def open(self, url):
        self.calls.append(("open", url))
        return page("All products", "https://books.toscrape.com/", "[4] Travel\n[5] Mystery")

    def click(self, number):
        self.calls.append(("click", number))
        if number == 99:
            return {"error": safety.STOP_MONEY, "blocked": True}
        return page("Travel", "https://books.toscrape.com/travel", "[32] It's Only the Himalayas £45.17", label="Travel")

    def type(self, number, text, press_enter=False):
        self.calls.append(("type", number, text, press_enter))
        return page("Results", "https://books.toscrape.com/search", "1 result", label="Search")

    def scroll(self, direction="down"):
        self.calls.append(("scroll", direction))
        return page("Travel", "https://books.toscrape.com/travel", "more books")

    def back(self):
        self.calls.append(("back",))
        return page("All products", "https://books.toscrape.com/", "[4] Travel")

    def read(self):
        self.calls.append(("read",))
        return page("Travel", "https://books.toscrape.com/travel", "full text")


def fake_browser_graph(llm, browser, monkeypatch=None, max_steps=None):
    if monkeypatch is not None and max_steps:
        monkeypatch.setenv("BROWSER_MAX_STEPS", str(max_steps))
    builder = GraphBuilder(llm)
    builder.browser_agent_build_graph(tools=make_browser_tools(session_for=lambda key: browser))
    return builder.graph_builder.compile(checkpointer=builder.checkpointer)


def call(name, args, n):
    return AIMessage(content="", tool_calls=[{"name": name, "args": args, "id": f"call_{n}"}])


def browser_config(conversation_id=1, steps=15):
    config = agent_config(conversation_id, user_id=1)
    config["recursion_limit"] = 2 * steps + 6
    return config


# ---------------------------------------------------------------------------
# The agent loop
# ---------------------------------------------------------------------------

def test_agent_opens_clicks_then_answers(fake_llm_factory):
    script = iter([
        call("open_url", {"url": "books.toscrape.com"}, 1),
        call("click", {"element": 4}, 2),
        AIMessage(content="The cheapest travel book is It's Only the Himalayas (£45.17)."),
    ])
    llm = fake_llm_factory(lambda messages, bound: next(script))
    browser = FakeBrowser()
    graph = fake_browser_graph(llm, browser)

    result = graph.invoke({"messages": [HumanMessage(content="Cheapest travel book?")]}, browser_config())

    assert browser.calls == [("open", "books.toscrape.com"), ("click", 4)]
    assert result["messages"][-1].content.startswith("The cheapest travel book")
    # the model only has the browser tools
    assert sorted(llm.calls[0][1]["tools"]) == sorted(BROWSER_TOOL_NAMES)
    # each tool result starts with what was done, then the page
    tool_texts = [m.content for m in result["messages"] if isinstance(m, ToolMessage)]
    assert tool_texts[0].startswith("Opened books.toscrape.com\n\nPage: All products")
    assert tool_texts[1].startswith("Clicked “Travel”")


def test_only_the_latest_page_is_sent_in_full(fake_llm_factory, monkeypatch):
    monkeypatch.setattr(browser_agent_node, "KEEP_PAGES", 1)
    script = iter([
        call("open_url", {"url": "books.toscrape.com"}, 1),
        call("click", {"element": 4}, 2),
        AIMessage(content="done"),
    ])
    llm = fake_llm_factory(lambda messages, bound: next(script))
    graph = fake_browser_graph(llm, FakeBrowser())
    graph.invoke({"messages": [HumanMessage(content="go")]}, browser_config())

    last_messages, _ = llm.calls[-1]
    tool_msgs = [m for m in last_messages if isinstance(m, ToolMessage)]
    assert tool_msgs[0].content == "Opened books.toscrape.com (older page, no longer shown)"
    assert "Himalayas" in tool_msgs[1].content


def test_stubborn_model_is_stopped_after_max_steps(fake_llm_factory, monkeypatch):
    ids = itertools.count(1)

    def responder(messages, bound):
        if not bound.get("tools"):      # the forced answer: asked with no tools
            return AIMessage(content="Here is what I found so far.")
        return call("scroll", {"direction": "down"}, next(ids))

    llm = fake_llm_factory(responder)
    browser = FakeBrowser()
    graph = fake_browser_graph(llm, browser, monkeypatch, max_steps=3)

    result = graph.invoke({"messages": [HumanMessage(content="scroll forever")]}, browser_config(steps=3))
    assert len(browser.calls) == 3
    assert result["messages"][-1].content == "Here is what I found so far."


def test_one_action_per_step(fake_llm_factory):
    two = AIMessage(content="", tool_calls=[
        {"name": "click", "args": {"element": 4}, "id": "a"},
        {"name": "click", "args": {"element": 5}, "id": "b"},
    ])
    script = iter([two, AIMessage(content="ok")])
    llm = fake_llm_factory(lambda messages, bound: next(script))
    browser = FakeBrowser()
    fake_browser_graph(llm, browser).invoke({"messages": [HumanMessage(content="x")]}, browser_config())
    assert browser.calls == [("click", 4)]


def test_blocked_click_is_reported_to_the_model(fake_llm_factory):
    script = iter([call("click", {"element": 99}, 1), AIMessage(content="I stopped before paying.")])
    llm = fake_llm_factory(lambda messages, bound: next(script))
    result = fake_browser_graph(llm, FakeBrowser()).invoke(
        {"messages": [HumanMessage(content="buy it")]}, browser_config())
    tool_msg = next(m for m in result["messages"] if isinstance(m, ToolMessage))
    assert tool_msg.content == safety.STOP_MONEY


def test_screenshots_stream_to_the_page_but_not_to_the_model(fake_llm_factory):
    script = iter([call("open_url", {"url": "books.toscrape.com"}, 1), AIMessage(content="done")])
    llm = fake_llm_factory(lambda messages, bound: next(script))
    graph = fake_browser_graph(llm, FakeBrowser())

    events = [data for mode, data in graph.stream({"messages": [HumanMessage(content="go")]}, browser_config(),
                                                   stream_mode=["custom", "updates"]) if mode == "custom"]
    assert events == [{"browser": {"label": "Opened books.toscrape.com", "url": "https://books.toscrape.com/",
                                   "title": "All products", "shot": b"\xff\xd8jpeg", "captcha": False}}]
    saved = graph.get_state(browser_config()).values["messages"]
    assert all(b"jpeg" not in str(m.content).encode() for m in saved)


def test_follow_up_continues_the_same_conversation(fake_llm_factory):
    script = iter([
        call("open_url", {"url": "books.toscrape.com"}, 1), AIMessage(content="Opened it."),
        call("click", {"element": 4}, 2), AIMessage(content="Travel has 11 books."),
    ])
    llm = fake_llm_factory(lambda messages, bound: next(script))
    graph = fake_browser_graph(llm, FakeBrowser())
    graph.invoke({"messages": [HumanMessage(content="open books")]}, browser_config(3))
    graph.invoke({"messages": [HumanMessage(content="now travel")]}, browser_config(3))
    texts = [str(m.content) for m in llm.calls[-1][0]]
    assert "open books" in texts and "Opened it." in texts


def test_browser_that_wont_start_tells_the_model_to_stop(fake_llm_factory):
    def broken(key):
        raise BrowserError("No browser found")

    open_url = make_browser_tools(session_for=broken)[0]
    text = open_url.invoke({"url": "x.com"}, config=agent_config(1))
    assert "couldn't start" in text and "Do not call any more browser tools" in text


def test_steps_and_compaction_helpers(monkeypatch):
    monkeypatch.setattr(browser_agent_node, "KEEP_PAGES", 1)
    msgs = [HumanMessage(content="q"), call("scroll", {}, 1),
            ToolMessage(content="Scrolled down\n\npage 1", tool_call_id="call_1", name="scroll"),
            call("scroll", {}, 2), ToolMessage(content="Scrolled down\n\npage 2", tool_call_id="call_2", name="scroll")]
    assert steps_this_turn(msgs) == 2
    compact = compact_pages(msgs)
    assert compact[2].content == "Scrolled down (older page, no longer shown)"
    assert compact[4].content.endswith("page 2")
    assert compact[2].tool_call_id == "call_1"


# ---------------------------------------------------------------------------
# What the chat shows, and where the mode appears
# ---------------------------------------------------------------------------

def test_status_lines_for_browser_steps():
    assert tool_call_status([{"name": "open_url", "args": {"url": "https://www.books.toscrape.com/x"}}]) == \
        "Opening books.toscrape.com…"
    assert tool_call_status([{"name": "click", "args": {"element": 7}}]) == "Clicking [7]…"
    assert tool_call_status([{"name": "type_text", "args": {"text": "travel"}}]) == "Typing “travel”…"
    assert tool_label("click") == "the browser"
    assert tool_result_status("scroll") == "Looking at the page…"


def test_mode_shows_only_where_enabled(monkeypatch):
    from src.langgraphagenticai.ui.streamlitui import modes
    try:
        monkeypatch.delenv("BROWSER_AGENT", raising=False)
        importlib.reload(modes)
        assert "Browser Agent" not in modes.NAV_ORDER
        assert modes.current_mode("Browser Agent") == "Chatbot With Web"   # an old browser chat still opens

        monkeypatch.setenv("BROWSER_AGENT", "1")
        importlib.reload(modes)
        assert modes.NAV_ORDER[-1] == "Browser Agent"
        assert modes.mode("Browser Agent")["label"] == "Browse for me"
        assert "Browser Agent" in modes.AGENT_MODES
    finally:
        monkeypatch.delenv("BROWSER_AGENT", raising=False)
        importlib.reload(modes)


def test_max_steps_setting(monkeypatch):
    from src.langgraphagenticai.settings import browser_max_steps
    monkeypatch.delenv("BROWSER_MAX_STEPS", raising=False)
    assert browser_max_steps() == 15
    monkeypatch.setenv("BROWSER_MAX_STEPS", "8")
    assert browser_max_steps() == 8
    assert BrowserAgentNode(llm=None, tools=[]).max_steps == 8


def test_broken_tool_call_is_asked_again(fake_llm_factory):
    attempts = itertools.count(1)

    def responder(messages, bound):
        if bound.get("tools") and next(attempts) <= 2:
            raise RuntimeError("Error code: 400 - Failed to parse tool call arguments as JSON")
        return AIMessage(content="Found it.")

    llm = fake_llm_factory(responder)
    result = fake_browser_graph(llm, FakeBrowser()).invoke(
        {"messages": [HumanMessage(content="go")]}, browser_config())
    assert result["messages"][-1].content == "Found it."


def test_always_broken_tool_calls_end_in_an_answer_not_an_error(fake_llm_factory):
    def responder(messages, bound):
        if bound.get("tools"):
            raise RuntimeError("Failed to parse tool call arguments as JSON")
        return AIMessage(content="Here is what I have so far.")

    result = fake_browser_graph(fake_llm_factory(responder), FakeBrowser()).invoke(
        {"messages": [HumanMessage(content="go")]}, browser_config())
    assert result["messages"][-1].content == "Here is what I have so far."


def test_other_errors_are_not_hidden(fake_llm_factory):
    def responder(messages, bound):
        raise RuntimeError("Invalid API key")

    with pytest.raises(RuntimeError, match="Invalid API key"):
        fake_browser_graph(fake_llm_factory(responder), FakeBrowser()).invoke(
            {"messages": [HumanMessage(content="go")]}, browser_config())


def test_notes_are_shown_back_to_the_model(fake_llm_factory):
    script = iter([
        AIMessage(content="", tool_calls=[{"name": "click", "args": {"element": 4, "note": "Himalayas £45.17"},
                                           "id": "c1"}]),
        AIMessage(content="Cheapest: Himalayas."),
    ])
    llm = fake_llm_factory(lambda messages, bound: next(script))
    fake_browser_graph(llm, FakeBrowser()).invoke({"messages": [HumanMessage(content="go")]}, browser_config())
    system = llm.calls[-1][0][0].content
    assert "Your notes so far" in system and "- Himalayas £45.17" in system
    assert "Your notes so far" not in llm.calls[0][0][0].content


def test_going_round_in_circles_gets_a_nudge(fake_llm_factory):
    script = iter([call("click", {"element": 39}, 1), call("go_back", {}, 2), call("click", {"element": 39}, 3),
                   AIMessage(content="done")])
    llm = fake_llm_factory(lambda messages, bound: next(script))
    fake_browser_graph(llm, FakeBrowser()).invoke({"messages": [HumanMessage(content="go")]}, browser_config())
    systems = [msgs[0].content for msgs, _ in llm.calls]
    assert "go round in circles" not in systems[2]
    assert "You already did click(element=39)" in systems[3]


def test_every_browser_tool_takes_a_note():
    for t in make_browser_tools(session_for=lambda key: FakeBrowser()):
        assert "note" in t.tool_call_schema.model_json_schema()["properties"], t.name


def test_latest_full_read_stays_whole(monkeypatch):
    monkeypatch.setattr(browser_agent_node, "KEEP_PAGES", 1)
    msgs = [HumanMessage(content="q"), call("read_page", {}, 1),
            ToolMessage(content="Read the whole page\n\nall 11 books", tool_call_id="call_1", name="read_page"),
            call("click", {"element": 3}, 2),
            ToolMessage(content="Clicked “A”\n\nbook page", tool_call_id="call_2", name="click"),
            call("go_back", {}, 3),
            ToolMessage(content="Went back\n\nlist again", tool_call_id="call_3", name="go_back")]
    compact = compact_pages(msgs)
    assert compact[2].content.endswith("all 11 books")
    assert compact[4].content == "Clicked “A” (older page, no longer shown)"
    assert compact[6].content.endswith("list again")


def test_full_read_lists_real_links():
    from src.langgraphagenticai.browser.session import format_read
    text = format_read("Travel", "https://books.toscrape.com/travel", "11 books",
                       ["The Great Railway Bazaar → https://books.toscrape.com/catalogue/the-great-railway-bazaar_446/"])
    assert "Links on this page (use these exact addresses):" in text
    assert "the-great-railway-bazaar_446" in text
    assert "Links on this page" not in format_read("T", "https://x.com", "text", [])


@pytest.mark.parametrize("message", [
    "Failed to parse tool call arguments as JSON",
    "Parsing failed. The model generated output that could not be parsed. See 'failed_generation' for more details.",
    "Error code: 400 - {'error': {'code': 'tool_use_failed'}}",
])
def test_groq_broken_output_errors_are_recognised(message):
    from src.langgraphagenticai.nodes.browser_agent_node import broken_tool_call
    assert broken_tool_call(RuntimeError(message))
    assert not broken_tool_call(RuntimeError("Invalid API key"))


def test_a_failed_step_says_what_failed():
    class Flaky(FakeBrowser):
        def click(self, number):
            raise TimeoutError("Timeout 8000ms exceeded")

    click_tool = make_browser_tools(session_for=lambda key: Flaky())[1]
    text = click_tool.invoke({"element": 7}, config=agent_config(1))
    assert text.startswith("Clicking [7] didn't work: Timeout 8000ms exceeded")


def test_step_label_names_deep_pages():
    from src.langgraphagenticai.browser.tools import _opened
    assert _opened("books.toscrape.com", {"url": "https://books.toscrape.com/", "title": "All products"}) == \
        "Opened books.toscrape.com"
    deep = {"url": "https://books.toscrape.com/catalogue/the-great-railway-bazaar_446/index.html",
            "title": "The Great Railway Bazaar | Books to Scrape - Sandbox"}
    assert _opened(deep["url"], deep) == "Opened “The Great Railway Bazaar”"


def test_chrome_is_the_default_and_edge_is_never_a_silent_fallback(monkeypatch):
    from src.langgraphagenticai.browser.session import BrowserSession

    tried = []

    class FakeChromium:
        def launch(self, **kwargs):
            tried.append(kwargs.get("channel"))
            raise RuntimeError("not installed")

    class FakePlaywright:
        chromium = FakeChromium()

    monkeypatch.delenv("BROWSER_CHANNEL", raising=False)
    session = BrowserSession(headless=True)
    assert session.channel == "chrome"
    session._pw = FakePlaywright()
    with pytest.raises(BrowserError, match="Google Chrome wasn't found"):
        session._launch_local()
    assert tried == ["chrome", None]          # Chrome, then Playwright's own Chromium; never Edge
    session.close()

    monkeypatch.setenv("BROWSER_CHANNEL", "msedge")
    edge = BrowserSession(headless=True)
    assert edge.channel == "msedge"
    edge.close()


def test_final_answer_that_keeps_calling_tools_falls_back_to_the_notes(fake_llm_factory, monkeypatch):
    ids = itertools.count(1)

    def responder(messages, bound):
        if not bound.get("tools"):     # the forced answer: gpt-oss reaches for a tool anyway, Groq says no
            raise RuntimeError("Tool choice is none, but model called a tool")
        return AIMessage(content="", tool_calls=[{"name": "scroll", "args": {"note": "Einstein: Try not to become a man of success"},
                                                  "id": f"c{next(ids)}"}])

    graph = fake_browser_graph(fake_llm_factory(responder), FakeBrowser(), monkeypatch, max_steps=2)
    result = graph.invoke({"messages": [HumanMessage(content="Einstein quotes")]}, browser_config(steps=2))
    answer = result["messages"][-1].content
    assert answer.startswith("I ran out of browser steps")
    assert "Einstein: Try not to become a man of success" in answer


def test_a_copied_tool_line_is_not_accepted_as_the_answer(fake_llm_factory, monkeypatch):
    forced = iter([AIMessage(content='[I called: scroll({"direction": "down"})]'),
                   AIMessage(content="Einstein said: Try not to become a man of success.")])
    ids = itertools.count(1)

    def responder(messages, bound):
        if not bound.get("tools"):
            return next(forced)
        return call("scroll", {"direction": "down"}, next(ids))

    graph = fake_browser_graph(fake_llm_factory(responder), FakeBrowser(), monkeypatch, max_steps=1)
    result = graph.invoke({"messages": [HumanMessage(content="quotes")]}, browser_config(steps=1))
    assert result["messages"][-1].content == "Einstein said: Try not to become a man of success."


def test_the_latest_three_pages_are_kept_by_default():
    msgs = [HumanMessage(content="q")]
    for n in range(1, 6):
        msgs += [call("scroll", {}, n),
                 ToolMessage(content=f"Scrolled down\n\npage {n}", tool_call_id=f"call_{n}", name="scroll")]
    pages = [m.content for m in compact_pages(msgs) if isinstance(m, ToolMessage)]
    assert pages[:2] == ["Scrolled down (older page, no longer shown)"] * 2
    assert [p.split("\n")[-1] for p in pages[2:]] == ["page 3", "page 4", "page 5"]
