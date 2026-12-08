"""
Netra design system — black + electric blue.

All styling lives here. Streamlit containers created with `key="..."` get a CSS
class `st-key-...`, which is how the cards, nav items and buttons below are
targeted without fragile DOM selectors.
"""
from pathlib import Path


def html_block(markup: str) -> str:
    """
    Flatten an HTML snippet onto one line before giving it to st.markdown.

    Markdown treats a line indented by 4+ spaces after a blank line as a CODE BLOCK,
    which is how stray "</div>" boxes appeared on screen. One line = no surprises.
    """
    return " ".join(line.strip() for line in markup.splitlines() if line.strip())


FONTS = """
<link rel="preconnect" href="https://fonts.googleapis.com">
<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<!-- one variable-weight Inter file covers every weight used (400-700) instead of four separate files -->
<link href="https://fonts.googleapis.com/css2?family=Inter:wght@400..700&display=swap" rel="stylesheet">
<!-- display=block: icons stay blank for a moment instead of showing their names ("travel_explore") while the font loads -->
<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Material+Symbols+Outlined:opsz,wght,FILL,GRAD@20,400,0,0&display=block" />
"""

# Browsers keep an icon font blank for only ~3 s; on a slow phone (and in the screenshot Streamlit
# Cloud takes for link previews, which LinkedIn shows under a post) the icons then read
# "travel_explore", "description", "hub". The CSS keeps each icon an empty 1-letter box until this
# marks the font as loaded; after 6 s they show anyway (theme.py: .ms-ready). Use with st.html(...,
# unsafe_allow_javascript=True); the pop-mark span hides the element's own box.
FONT_READY_JS = """<span class="pop-mark"></span><script>(function(){
if (window.__netraIcons) return; window.__netraIcons = true;
var root = document.documentElement, start = Date.now();
function ready(){ root.classList.add('ms-ready'); }
function check(){
  if (!document.fonts || !document.fonts.load) return ready();
  document.fonts.load('18px "Material Symbols Outlined"', 'home').then(function(faces){
    // no faces yet = the font's stylesheet hasn't arrived: look again shortly
    if (faces && faces.length) ready(); else if (Date.now() - start < 6000) setTimeout(check, 250); else ready();
  }, ready);
}
try { check(); } catch (e) { ready(); }
setTimeout(ready, 6000);
})();</script>"""

# "Try it now" on the sign-in page: the guest account is made and the whole app drawn in one run (about two
# seconds on the live server), and the page sat empty meanwhile. The Netra eye shows at once instead, until
# the app is there (or the run ends with a message, e.g. the guest limit).
# It also scrolls a new sign-in / sign-up message into view on phones.
GUEST_OPENING_JS = """<span class="pop-mark"></span><script>(function(){
if (window.__netraOpening) return; window.__netraOpening = true;
var doc = document, cover = null, info = null;
function state(){ var a = doc.querySelector('[data-testid="stApp"]'); return a && a.getAttribute('data-test-script-state'); }
function show(){
  if (cover) return;
  cover = doc.createElement('div'); cover.className = 'netra-opening';
  var pic = doc.querySelector('.auth-hero .netra-eye img');
  if (pic) {
    var logo = doc.createElement('span'); logo.className = 'netra-cover-logo';
    var img = doc.createElement('img'); img.alt = 'Netra'; img.src = pic.src;
    logo.appendChild(img); cover.appendChild(logo);
  }
  var t = doc.createElement('div'); t.className = 'netra-opening-text'; t.textContent = 'Opening Netra…';
  cover.appendChild(t);
  doc.body.appendChild(cover);
  info = {start: Date.now(), ran: false};
}
function hide(){
  var c = cover; cover = null;
  if (!c) return;
  c.classList.add('out'); setTimeout(function(){ c.remove(); }, 180);
}
doc.addEventListener('click', function(e){
  var b = e.target && e.target.closest ? e.target.closest('[class*="st-key-guest_btn"] button') : null;
  if (b && !e.button) show();
}, true);
// a sign-in or sign-up message ("Passwords do not match.") shows under the form, below the screen on
// a phone, so tapping the button seemed to do nothing: bring a new message into view
// (Streamlit reuses the element, so it is checked each time it becomes visible or its text changes)
setInterval(function(){
  doc.querySelectorAll('[data-testid="stForm"] [data-testid="stAlert"], [class*="st-key-guest_entry"] [data-testid="stAlert"]').forEach(function(a){
    var r = a.getBoundingClientRect(), shown = r.height > 0 && a.closest('[data-stale="true"]') === null;
    var key = shown ? a.textContent : '';
    if (key && key !== a.__ntShown && (r.bottom > window.innerHeight || r.top < 0))
      a.scrollIntoView({block: 'center', behavior: 'smooth'});
    a.__ntShown = key;
  });
}, 200);
setInterval(function(){
  if (!cover) return;
  var s = state(), age = Date.now() - info.start;
  if (s === 'running') info.ran = true;
  if ((info.ran && s === 'notRunning') || age > 15000 || (!info.ran && age > 5000)) hide();
}, 100);
})();</script>"""

# The app's stylesheet lives in theme.css (plain CSS: editor highlighting and linting work on it).
CSS = (Path(__file__).with_name("theme.css")).read_text(encoding="utf-8")


def minify_css(markup: str) -> str:
    """
    Smaller stylesheet for the browser: drops /* comments */ and extra whitespace, and puts it on one
    line. Spaces around ':' and '>' are kept on purpose ("div :not(pre)" is not "div:not(pre)").
    """
    import re
    markup = re.sub(r"/\*.*?\*/", "", markup, flags=re.S)
    markup = re.sub(r"\s+", " ", markup)
    markup = re.sub(r"\s*([{};])\s*", r"\1", markup)
    return markup.replace(";}", "}").strip()


def _cite_quote_rules(n: int = 24) -> str:
    """Quote N under a row of page chips shows while chip N is ticked (see components.citation_chips_html)."""
    return "".join(f".cite-row:has(> label:nth-of-type({i}) input:checked) > .cite-pops > .cite-pop:nth-child({i})"
                   "{display:block}" for i in range(1, n + 1))


CSS = minify_css(CSS.replace("</style>", _cite_quote_rules() + "\n</style>"))
