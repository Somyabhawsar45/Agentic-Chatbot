"""
The browser agent's tools: open_url, click, type_text, scroll, go_back, read_page.

Each tool does one action in this conversation's browser and returns the page as text (that is what the
model reads). The first line of every result says what was done ("Clicked “Travel”"), which is also
what the chat shows for that step. Screenshots go to the person watching through LangGraph's "custom"
stream: they are never sent to the model and never saved in the conversation's memory.
"""
import logging
from typing import Annotated, Literal
from urllib.parse import urlparse

from langchain_core.runnables import RunnableConfig
from langchain_core.tools import tool

from src.langgraphagenticai.browser import session as browser_session

logger = logging.getLogger(__name__)

BROWSER_TOOL_NAMES = ("open_url", "click", "type_text", "scroll", "go_back", "read_page")

# Older pages are hidden from the model to save tokens, so it writes down what it needs as it goes.
Note = Annotated[str, "Facts you saw on the CURRENT page and will need for your answer, e.g. "
                      "'Himalayas £45.17; Full Moon £49.43'. Facts, not plans: older pages are hidden from you "
                      "later. Empty if nothing new."]


def _key(config: RunnableConfig) -> str:
    return str((config or {}).get("configurable", {}).get("thread_id") or "default")


def _emit(event: dict):
    """Send a step (with its screenshot) to whoever is streaming the run; nothing happens otherwise."""
    try:
        from langgraph.config import get_stream_writer
        get_stream_writer()({"browser": event})
    except Exception:
        pass


def _short(text: str, limit: int = 40) -> str:
    text = " ".join(str(text or "").split())
    return text if len(text) <= limit else text[:limit - 1].rstrip() + "…"


def _site(url: str) -> str:
    host = urlparse(url or "").hostname or url or ""
    return host[4:] if host.startswith("www.") else host


def _opened(url: str, result: dict) -> str:
    """'Opened books.toscrape.com' for a site's home page, 'Opened “Page title”' for a page deeper in."""
    path = urlparse(result.get("url") or url or "").path.strip("/")
    title = (result.get("title") or "").split(" | ")[0]
    if path and path not in ("index.html", "index.htm") and title:
        return f"Opened “{_short(title)}”"
    return f"Opened {_site(result.get('url') or url)}"


def make_browser_tools(session_for=browser_session.get_session) -> list:
    """`session_for(key)` gives the browser for a conversation (tests pass a fake one)."""

    def run(config, action, do, doing: str = None):
        """`action` names the step: a string, or a function of the result (a click's label is only known
        after it). `doing` names it if it fails ("Clicking [7]")."""
        name = doing or (action if isinstance(action, str) else "That step")
        try:
            result = do(session_for(_key(config)))
        except browser_session.BrowserError as e:
            logger.warning("Browser unavailable: %s", e)
            _emit({"label": "The browser couldn't start", "error": True})
            return (f"The browser couldn't start ({e}). Do not call any more browser tools. "
                    "Tell the user the browser isn't available right now.")
        except Exception as e:   # a timeout, a detached element, a page that crashed: let the model try again
            reason = _short(str(e).splitlines()[0] if str(e) else type(e).__name__, 160)
            _emit({"label": f"{name} didn't work", "error": True})
            return (f"{name} didn't work: {reason}\n"
                    "Look at the page again (scroll or read_page) and try another way, or answer with what you have.")
        if result.get("error"):
            _emit({"label": _short(result["error"], 70), "blocked": bool(result.get("blocked")), "error": True})
            return result["error"]
        label = action if isinstance(action, str) else action(result)
        _emit({"label": label, "url": result.get("url", ""), "title": result.get("title", ""),
               "shot": result.get("screenshot") or b"", "captcha": bool(result.get("captcha"))})
        return f"{label}\n\n{result['text']}"

    @tool
    def open_url(url: str, config: RunnableConfig, note: Note = "") -> str:
        """Open a web page in the browser, e.g. "books.toscrape.com" or a full https:// address.
        To search the web, open https://html.duckduckgo.com/html/?q=your+search+words"""
        return run(config, lambda r: _opened(url, r), lambda s: s.open(url), doing=f"Opening {_site(url)}")

    @tool
    def click(element: int, config: RunnableConfig, note: Note = "") -> str:
        """Click a link, button or checkbox, by its number in [ ] from the latest page view."""
        return run(config, lambda r: f"Clicked “{_short(r.get('label'))}”", lambda s: s.click(element),
                   doing=f"Clicking [{element}]")

    @tool
    def type_text(element: int, text: str, config: RunnableConfig, press_enter: bool = False,
                  note: Note = "") -> str:
        """Type text into a field (or pick an option in a dropdown), by its number in [ ].
        Set press_enter to true to submit it, e.g. for a search box."""
        return run(config, f"Typed “{_short(text, 30)}”" + " and pressed Enter" * bool(press_enter),
                   lambda s: s.type(element, text, press_enter))

    @tool
    def scroll(config: RunnableConfig, direction: Literal["down", "up"] = "down", note: Note = "") -> str:
        """Scroll the page to see more of it."""
        return run(config, f"Scrolled {direction}", lambda s: s.scroll(direction))

    @tool
    def go_back(config: RunnableConfig, note: Note = "") -> str:
        """Go back to the previous page."""
        return run(config, "Went back", lambda s: s.back())

    @tool
    def read_page(config: RunnableConfig, note: Note = "") -> str:
        """Read the full text of the current page: a whole list of products or results at once, an article,
        a product's details. Better than scrolling through a list."""
        return run(config, "Read the whole page", lambda s: s.read())

    return [open_url, click, type_text, scroll, go_back, read_page]
