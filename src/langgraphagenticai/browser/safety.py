"""
Safety rules for the browser agent. Every action is checked here before the browser does it,
so the rules hold even when the model ignores its instructions (or a web page tries to trick it).

  * only http(s) pages; in remote mode never the server's own network (localhost, 10.x, 192.168.x …)
  * never type into password, card, bank, OTP or ID fields, and never type anything that looks
    like a card or account number
  * never click buy / pay / checkout / subscribe / delete, and stop at sign-in pages
  * a CAPTCHA or bot check means stop: the person does that step, never Netra
"""
import ipaddress
import os
import re
from urllib.parse import urlparse

# Buttons and links Netra never clicks: money, accounts, deleting things.
BLOCKED_CLICK = re.compile(
    r"\b(buy|pay|pay now|place (your )?order|purchase|check ?out|proceed to (checkout|payment)|"
    r"complete (your )?(order|purchase|payment)|confirm (order|payment|purchase)|subscribe|donate|"
    r"delete|send money|transfer|sign ?in|log ?in|sign ?up|register|create (an )?account)\b",
    re.IGNORECASE,
)

# Form fields Netra never types into (matched on type, name, id, autocomplete and placeholder).
SENSITIVE_FIELD = re.compile(
    r"pass(word|wd|code)?|\bpwd\b|card|\bcc[-_]|cvv|cvc|expir|iban|swift|account.?(no|num)|routing|"
    r"\bssn\b|aadhaa?r|\bpan\b|passport|\botp\b|one.?time|\bpin\b|security.?code|verification.?code",
    re.IGNORECASE,
)

CAPTCHA_TEXT = re.compile(
    r"verify (that )?you are (a )?human|are you a robot|i'?m not a robot|unusual traffic|"
    r"complete the security check|press and hold",
    re.IGNORECASE,
)

STOP_LOGIN = ("Blocked: Netra doesn't sign in, sign up or create accounts. Stop here and tell the user to do "
              "this step themselves in the browser window.")
STOP_MONEY = ("Blocked: Netra never buys, pays, checks out, subscribes, donates or deletes anything. Stop here and "
              "tell the user to do this step themselves if they want to.")
STOP_FIELD = ("Blocked: this field asks for a password, card, bank, ID or one-time code. Netra never types these. "
              "Stop and tell the user to fill it in themselves.")
STOP_NUMBER = ("Blocked: that text looks like a card or account number. Netra never types these. "
               "Stop and tell the user to fill it in themselves.")
STOP_CAPTCHA = ("STOP: this page shows a CAPTCHA or bot check. Do not try to solve or get around it. "
                "Finish now and tell the user to complete it themselves in the browser window.")

_LOGIN = re.compile(r"\b(sign ?in|log ?in|sign ?up|register|create (an )?account)\b", re.IGNORECASE)


def blocked_sites() -> list:
    """Extra sites never opened (BROWSER_BLOCKED_SITES, comma-separated domains)."""
    return [d.strip().lower().lstrip(".") for d in os.environ.get("BROWSER_BLOCKED_SITES", "").split(",") if d.strip()]


_SCHEME = re.compile(r"^([a-zA-Z][a-zA-Z0-9+.\-]*):(?!\d)")   # "javascript:", "file:"; not "site.com:8080"


def normalize_url(url: str) -> str:
    """'books.toscrape.com' -> 'https://books.toscrape.com'. An address that already names its kind
    ('javascript:…', 'file:…') keeps it, so check_url can turn it away."""
    url = (url or "").strip()
    if url and "://" not in url and not _SCHEME.match(url):
        url = "https://" + url
    return url


def _private_host(host: str) -> bool:
    host = (host or "").strip("[]").lower()
    if host in ("localhost", "") or host.endswith(".localhost") or host.endswith(".internal") or host.endswith(".local"):
        return True
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return False
    return ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_unspecified


def check_url(url: str, remote: bool = False):
    """None if the page may be opened, otherwise the reason it may not."""
    parsed = urlparse(normalize_url(url))
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        return "Blocked: Netra only opens normal web pages (http or https addresses)."
    host = parsed.hostname.lower()
    if remote and _private_host(host):
        return "Blocked: Netra can't open addresses on the server's own network."
    for site in blocked_sites():
        if host == site or host.endswith("." + site):
            return f"Blocked: {site} is on this app's list of sites Netra doesn't open."
    return None


def check_click(element: dict):
    """None if the element may be clicked, otherwise the reason it may not."""
    label = " ".join(str(element.get(k) or "") for k in ("text", "name")).strip()
    if element.get("type") == "submit" and not label:
        return None
    if _LOGIN.search(label):
        return STOP_LOGIN
    if BLOCKED_CLICK.search(label):
        return STOP_MONEY
    return None


def check_typing(element: dict, text: str):
    """None if `text` may be typed into the element, otherwise the reason it may not."""
    field = " ".join(str(element.get(k) or "") for k in ("type", "name", "id", "autocomplete", "placeholder", "text"))
    if (element.get("type") or "").lower() == "password" or SENSITIVE_FIELD.search(field):
        return STOP_FIELD
    digits = re.sub(r"[\s\-]", "", text or "")
    if digits.isdigit() and 12 <= len(digits) <= 19:
        return STOP_NUMBER
    return None


def looks_like_captcha(text: str, has_captcha_frame: bool = False) -> bool:
    return has_captcha_frame or bool(CAPTCHA_TEXT.search(text or ""))
