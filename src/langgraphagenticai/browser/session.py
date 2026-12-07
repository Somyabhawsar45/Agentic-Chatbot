"""
A real browser Netra can drive, through Playwright.

Two ways to run it, picked with BROWSER_MODE:
  * local  (default): opens Google Chrome (or Edge / Playwright's Chromium, with BROWSER_CHANNEL) on this computer, in a
                      window you can watch. For the laptop demo.
  * remote:           connects to a browser running at a hosted browser service, at BROWSER_CDP_URL
                      (a ws:// or wss:// address). For the live site, where the server can't run a browser.
The agent and its tools are the same either way.

Playwright's sync API only works on the thread that started it, while LangGraph runs tools on worker
threads and Streamlit runs each page refresh on a new one. So every browser call goes to one thread of
its own per session (`_call`), and the rest of the app talks to it from any thread.

Pages are described to the model as text, not pictures: what's on screen, plus a numbered list of the
links, buttons and fields it can use. That is far fewer tokens than a screenshot (Groq's free tier
allows about 8,000 tokens a minute). Screenshots are taken only for the person watching.
"""
import io
import logging
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor

from src.langgraphagenticai.browser import safety

logger = logging.getLogger(__name__)

MAX_ITEMS = 60            # links/buttons/fields numbered per page
MAX_SCREEN_TEXT = 1500    # characters of on-screen text per page
MAX_READ_TEXT = 4000      # characters for read_page (the whole page)
MAX_READ_LINKS = 30       # links (with their real addresses) for read_page
NAV_TIMEOUT_MS = 30000
ACTION_TIMEOUT_MS = 8000
VIEWPORT = {"width": 1280, "height": 800}
DEFAULT_CHANNEL = "chrome"   # local mode: Google Chrome (BROWSER_CHANNEL=msedge for Edge, chromium for Playwright's)
CHANNEL_NAMES = {"chrome": "Google Chrome", "msedge": "Microsoft Edge", "chromium": "Chromium"}

# Runs in the page. Numbers the visible links/buttons/fields (data-netra-id) and collects the text on screen.
SNAPSHOT_JS = r"""
(args) => {
  const [maxItems, maxText] = args;
  const sel = 'a[href], button, input:not([type=hidden]), select, textarea, summary, ' +
              '[role=button], [role=link], [role=tab], [role=menuitem], [role=checkbox], [onclick]';
  document.querySelectorAll('[data-netra-id]').forEach(e => e.removeAttribute('data-netra-id'));
  const vh = window.innerHeight, vw = window.innerWidth;
  const visible = (el) => {
    const r = el.getBoundingClientRect();
    if (r.width < 2 || r.height < 2 || r.bottom < 0 || r.top > vh || r.right < 0 || r.left > vw) return false;
    const s = getComputedStyle(el);
    return s.visibility !== 'hidden' && s.display !== 'none' && s.opacity !== '0';
  };
  const items = [];
  const label = (el) => {
    let t = (el.innerText || el.value || el.getAttribute('aria-label') || el.getAttribute('placeholder') ||
             el.getAttribute('title') || '').trim().replace(/\s+/g, ' ');
    if (!t) { const img = el.querySelector && el.querySelector('img[alt]'); if (img) t = img.alt; }
    return t.slice(0, 80);
  };
  const number = (el) => {
    if (el.hasAttribute('data-netra-id')) return null;
    if (items.length >= maxItems) return null;
    const id = items.length + 1;
    if (el.tagName === 'A') el.target = '_self';      // new tabs would leave Netra behind
    el.setAttribute('data-netra-id', String(id));
    const item = {
      id: id, tag: el.tagName.toLowerCase(), type: (el.getAttribute('type') || '').toLowerCase(),
      role: el.getAttribute('role') || '', text: label(el), name: el.getAttribute('name') || '',
      id_attr: el.id || '', autocomplete: el.getAttribute('autocomplete') || '',
      placeholder: el.getAttribute('placeholder') || '', inline: false,
    };
    items.push(item);
    return item;
  };
  // the text on screen, in reading order, with clickable things numbered where they appear: [4] Travel
  const parts = [];
  let total = 0;
  const walker = document.createTreeWalker(document.body || document.documentElement, NodeFilter.SHOW_TEXT);
  while (walker.nextNode() && total < maxText) {
    const node = walker.currentNode;
    const parent = node.parentElement;
    if (!parent) continue;
    const tag = parent.tagName;
    if (tag === 'SCRIPT' || tag === 'STYLE' || tag === 'NOSCRIPT') continue;
    const t = node.textContent.replace(/\s+/g, ' ').trim();
    if (!t || !visible(parent)) continue;
    const control = parent.closest(sel);
    let piece = t;
    if (control) {
      if (control.hasAttribute('data-netra-id')) continue;   // already written with its number
      const item = number(control);
      if (item) { item.inline = true; piece = '[' + item.id + '] ' + (item.text || t); }
    }
    parts.push(piece);
    total += piece.length + 1;
  }
  // fields and icon-only buttons have no text of their own: listed after the text
  for (const el of document.querySelectorAll(sel)) {
    if (items.length >= maxItems) break;
    if (el.hasAttribute('data-netra-id') || !visible(el)) continue;
    number(el);
  }
  const frames = document.querySelectorAll(
    'iframe[src*="recaptcha"], iframe[src*="hcaptcha"], iframe[src*="turnstile"], iframe[src*="challenges.cloudflare"]');
  return {
    items: items, text: parts.join('\n').slice(0, maxText), captcha: frames.length > 0,
    scrollY: Math.round(window.scrollY), height: Math.round(document.documentElement.scrollHeight), vh: vh,
  };
}
"""

# The page's main part if it has exactly one (a news article), else the whole page. A product list where
# every product is its own <article> must not shrink to its first product.
READ_JS = r"""
(args) => {
  const [maxText, maxLinks] = args;
  const only = (selector) => { const found = document.querySelectorAll(selector); return found.length === 1 ? found[0] : null; };
  const root = only('main, [role=main]') || only('article') || document.body;
  const text = (root ? root.innerText : '').replace(/\n\s*\n+/g, '\n').trim().slice(0, maxText);
  // the page's own links with their real addresses (not menus, headers, footers or sidebars),
  // so answers link to real pages instead of guessed ones
  const links = [], seen = new Set();
  for (const a of (root || document).querySelectorAll('a[href]')) {
    if (links.length >= maxLinks) break;
    if (a.closest('nav, header, footer, aside, [role=navigation]')) continue;
    const label = (a.innerText || a.title || a.getAttribute('aria-label') || '').trim().replace(/\s+/g, ' ');
    const href = a.href;
    if (label.length < 4 || !href.startsWith('http') || seen.has(href)) continue;
    seen.add(href);
    links.push(label.slice(0, 70) + ' → ' + href);
  }
  return {text: text, links: links};
}
"""


class BrowserError(Exception):
    """The browser couldn't be started or reached (shown to the person, not the model)."""


def browser_mode() -> str:
    return "remote" if os.environ.get("BROWSER_MODE", "local").strip().lower() == "remote" else "local"


def _headless() -> bool:
    return os.environ.get("BROWSER_HEADLESS", "").strip().lower() in ("1", "true", "yes")


def describe_item(item: dict) -> str:
    """One line for a control that has no text of its own, e.g. [31] field (search) "Search books\""""
    tag, kind = item.get("tag"), item.get("type")
    if tag == "a" or item.get("role") == "link":
        what = "link"
    elif tag in ("input", "textarea"):
        what = f"field ({kind or 'text'})" if tag == "input" else "text box"
        if kind in ("submit", "button"):
            what = "button"
        elif kind in ("checkbox", "radio"):
            what = kind
    elif tag == "select":
        what = "dropdown"
    else:
        what = "button"
    label = item.get("text") or item.get("placeholder") or item.get("name") or ""
    return f'[{item["id"]}] {what} "{label}"' if label else f'[{item["id"]}] {what}'


def format_snapshot(title: str, url: str, snap: dict) -> str:
    """The page as the model reads it."""
    lines = [f"Page: {title or '(no title)'} — {url}"]
    height, vh, y = snap.get("height") or 0, snap.get("vh") or 1, snap.get("scrollY") or 0
    if height > vh * 1.1:
        screens = max(1, round(height / vh))
        at = min(screens, int(y / vh) + 1)
        more = " (scroll down for more)" if y + vh < height - 10 else " (end of page)"
        lines.append(f"Showing screen {at} of about {screens}{more}")
    if safety.looks_like_captcha(snap.get("text", ""), snap.get("captcha", False)):
        lines.append(safety.STOP_CAPTCHA)
    items = snap.get("items") or []
    lines.append("")
    lines.append("On screen (a number in [ ] is something you can click or type into, e.g. click(4)):")
    lines.append(snap.get("text") or "(no text)")
    others = [i for i in items if not i.get("inline")]
    if others:
        lines.append("")
        lines.append("Fields and other controls:")
        lines.extend(describe_item(i) for i in others)
    if not items:
        lines.append("")
        lines.append("Nothing to click on screen. Try scroll, go_back or open_url.")
    return "\n".join(lines)


def format_read(title: str, url: str, text: str, links: list) -> str:
    """read_page's result: the whole page's text, then its links with their real addresses."""
    out = f"Page: {title or '(no title)'} — {url}\n\nFull text of the page:\n{text or '(no text)'}"
    if links:
        out += "\n\nLinks on this page (use these exact addresses):\n" + "\n".join(links)
    return out


def shrink_jpeg(data: bytes, width: int = 640, quality: int = 60) -> bytes:
    """A smaller copy of a screenshot (kept under each answer)."""
    try:
        from PIL import Image
        img = Image.open(io.BytesIO(data)).convert("RGB")
        if img.width > width:
            img = img.resize((width, round(img.height * width / img.width)))
        out = io.BytesIO()
        img.save(out, format="JPEG", quality=quality, optimize=True)
        return out.getvalue()
    except Exception:
        return data


class BrowserSession:
    """One browser (one tab) for one conversation."""

    def __init__(self, mode: str = None, cdp_url: str = None, headless: bool = None, channel: str = None):
        self.mode = mode or browser_mode()
        self.cdp_url = cdp_url if cdp_url is not None else os.environ.get("BROWSER_CDP_URL", "")
        self.headless = _headless() if headless is None else headless
        self.channel = channel if channel is not None else (os.environ.get("BROWSER_CHANNEL") or DEFAULT_CHANNEL)
        self.items = {}            # number -> element info from the latest snapshot (for the safety checks)
        self.last_used = time.monotonic()
        self._pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="netra-browser")
        self._pw = self._browser = self._context = self._page = None

    @property
    def remote(self) -> bool:
        return self.mode == "remote"

    # ---------------- plumbing ----------------
    def _call(self, fn, *args, timeout: float = 90):
        self.last_used = time.monotonic()
        return self._pool.submit(fn, *args).result(timeout=timeout)

    def _ensure(self):
        """Start the browser on first use, and again if its window was closed."""
        if self._page is not None and not self._page.is_closed():
            try:
                if self._browser is None or self._browser.is_connected():
                    return self._page
            except Exception:
                pass
        self._stop()
        from playwright.sync_api import sync_playwright
        self._pw = sync_playwright().start()
        try:
            if self.remote:
                if not self.cdp_url:
                    raise BrowserError("BROWSER_MODE is remote but BROWSER_CDP_URL is not set.")
                self._browser = self._pw.chromium.connect_over_cdp(self.cdp_url, timeout=NAV_TIMEOUT_MS)
                self._context = self._browser.contexts[0] if self._browser.contexts else \
                    self._browser.new_context(viewport=VIEWPORT)
            else:
                self._browser = self._launch_local()
                self._context = self._browser.new_context(viewport=VIEWPORT)
        except BrowserError:
            self._stop()
            raise
        except Exception as e:
            self._stop()
            raise BrowserError(f"Couldn't start the browser: {e}") from e
        self._context.set_default_timeout(ACTION_TIMEOUT_MS)
        self._context.set_default_navigation_timeout(NAV_TIMEOUT_MS)
        # links and redirects are checked too, not only open_url
        self._context.route("**/*", self._guard_navigation)
        self._page = self._context.new_page()
        # a link that still opens a new tab: follow it there
        self._context.on("page", self._adopt_page)
        return self._page

    def _guard_navigation(self, route):
        request = route.request
        if request.is_navigation_request() and safety.check_url(request.url, remote=self.remote):
            route.abort("blockedbyclient")
        else:
            route.continue_()

    def _launch_local(self):
        """The browser BROWSER_CHANNEL names (Google Chrome unless set). If it isn't installed, only
        Playwright's own Chromium is tried: never a different browser than the one asked for."""
        channels = [self.channel] if self.channel and self.channel != "chromium" else []
        channels.append(None)   # Playwright's own Chromium (`playwright install chromium`)
        last = None
        for channel in channels:
            try:
                kwargs = {"headless": self.headless}
                if channel:
                    kwargs["channel"] = channel
                return self._pw.chromium.launch(**kwargs)
            except Exception as e:      # that browser isn't installed: try the next one
                last = e
        name = CHANNEL_NAMES.get(self.channel, self.channel or "Chromium")
        raise BrowserError(f"{name} wasn't found on this computer. Install it, or set BROWSER_CHANNEL "
                           f"(chrome, msedge or chromium). Details: {last}")

    def _adopt_page(self, page):
        self._page = page

    def _stop(self):
        for thing in (self._context, self._browser):
            try:
                if thing is not None and not self.remote:
                    thing.close()
            except Exception:
                pass
        try:
            if self._browser is not None and self.remote:
                self._browser.close()      # disconnects; the hosted service ends the session
        except Exception:
            pass
        try:
            if self._pw is not None:
                self._pw.stop()
        except Exception:
            pass
        self._pw = self._browser = self._context = self._page = None
        self.items = {}

    def _settle(self, page):
        """Wait briefly for the page to finish loading after an action."""
        try:
            page.wait_for_load_state("domcontentloaded", timeout=NAV_TIMEOUT_MS)
            page.wait_for_load_state("networkidle", timeout=2500)
        except Exception:
            pass

    def _snapshot(self, page) -> dict:
        snap = page.evaluate(SNAPSHOT_JS, [MAX_ITEMS, MAX_SCREEN_TEXT])
        self.items = {i["id"]: i for i in snap.get("items") or []}
        try:
            shot = page.screenshot(type="jpeg", quality=55)
        except Exception:
            shot = b""
        return {
            "text": format_snapshot(page.title(), page.url, snap),
            "url": page.url,
            "title": page.title(),
            "screenshot": shot,
            "captcha": safety.looks_like_captcha(snap.get("text", ""), snap.get("captcha", False)),
        }

    def _element(self, page, number: int):
        info = self.items.get(int(number))
        if info is None:
            return None, None
        return info, page.locator(f'[data-netra-id="{int(number)}"]').first

    # ---------------- actions (run on the browser thread) ----------------
    def _do_open(self, url):
        page = self._ensure()
        page.goto(safety.normalize_url(url), wait_until="domcontentloaded")
        self._settle(page)
        return self._snapshot(page)

    def _do_click(self, number):
        page = self._ensure()
        info, el = self._element(page, number)
        if el is None:
            return {"error": f"There is no element [{number}] on this page. Use a number from the latest list."}
        reason = safety.check_click(info)
        if reason:
            return {"error": reason, "blocked": True}
        el.scroll_into_view_if_needed()
        el.click()
        self._settle(page)
        return self._snapshot(page) | {"label": info.get("text") or f"[{number}]"}

    def _do_type(self, number, text, press_enter):
        page = self._ensure()
        info, el = self._element(page, number)
        if el is None:
            return {"error": f"There is no element [{number}] on this page. Use a number from the latest list."}
        reason = safety.check_typing(info, text)
        if reason:
            return {"error": reason, "blocked": True}
        if info.get("tag") == "select":
            el.select_option(label=text)
        else:
            el.fill(text)
        if press_enter:
            el.press("Enter")
            self._settle(page)
        return self._snapshot(page) | {"label": info.get("text") or info.get("placeholder") or f"[{number}]"}

    def _do_scroll(self, direction):
        page = self._ensure()
        step = int(VIEWPORT["height"] * 0.8) * (-1 if direction == "up" else 1)
        page.mouse.wheel(0, step)
        page.wait_for_timeout(400)
        return self._snapshot(page)

    def _do_back(self):
        page = self._ensure()
        page.go_back(wait_until="domcontentloaded")
        self._settle(page)
        return self._snapshot(page)

    def _do_read(self):
        page = self._ensure()
        found = page.evaluate(READ_JS, [MAX_READ_TEXT, MAX_READ_LINKS])
        snap = self._snapshot(page)
        snap["text"] = format_read(snap["title"], snap["url"], found.get("text") or "", found.get("links") or [])
        return snap

    # ---------------- public API (any thread) ----------------
    def open(self, url: str) -> dict:
        reason = safety.check_url(url, remote=self.remote)
        if reason:
            return {"error": reason, "blocked": True}
        return self._call(self._do_open, url)

    def click(self, number: int) -> dict:
        return self._call(self._do_click, number)

    def type(self, number: int, text: str, press_enter: bool = False) -> dict:
        return self._call(self._do_type, number, text, press_enter)

    def scroll(self, direction: str = "down") -> dict:
        return self._call(self._do_scroll, direction)

    def back(self) -> dict:
        return self._call(self._do_back)

    def read(self) -> dict:
        return self._call(self._do_read)

    def current_url(self) -> str:
        page = self._page
        try:
            return page.url if page is not None and not page.is_closed() else ""
        except Exception:
            return ""

    def close(self):
        try:
            self._call(self._stop, timeout=30)
        except Exception:
            pass
        self._pool.shutdown(wait=False)


# ---------------- one session per conversation ----------------

IDLE_SECONDS = 10 * 60
_sessions = {}
_lock = threading.Lock()
_sweeper = None


def _idle_seconds() -> int:
    try:
        return max(60, int(os.environ.get("BROWSER_IDLE_MINUTES", "10")) * 60)
    except ValueError:
        return IDLE_SECONDS


def _sweep():
    """Close browsers nobody has used for a while (so windows don't pile up)."""
    while True:
        time.sleep(60)
        limit = _idle_seconds()
        with _lock:
            stale = [k for k, s in _sessions.items() if time.monotonic() - s.last_used > limit]
            closing = [_sessions.pop(k) for k in stale]
        for session in closing:
            session.close()


def get_session(key: str, factory=BrowserSession) -> BrowserSession:
    """The browser for this conversation, started on first use and kept for follow-up questions."""
    global _sweeper
    with _lock:
        session = _sessions.get(key)
        if session is None:
            session = _sessions[key] = factory()
        if _sweeper is None:
            _sweeper = threading.Thread(target=_sweep, name="netra-browser-sweeper", daemon=True)
            _sweeper.start()
        return session


def close_session(key: str):
    with _lock:
        session = _sessions.pop(key, None)
    if session is not None:
        session.close()
