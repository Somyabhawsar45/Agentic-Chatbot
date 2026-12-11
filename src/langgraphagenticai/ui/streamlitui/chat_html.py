"""Shared constants and the small HTML/JS pieces of the chat view (bubbles, welcome screen, thinking dots)."""
import html
import json
import re

import streamlit as st

from src.langgraphagenticai.ui.streamlitui.modes import NAV_ORDER, mode
from src.langgraphagenticai.ui.streamlitui.brand import eye_html
from src.langgraphagenticai.ui.streamlitui.components import (
    typed_html,
)

REPORT_MODES = ("Deep Research", "AI News")   # answers that get a "Download report" button
BACKGROUND_MODES = REPORT_MODES               # long runs that keep going when you switch modes
# answers you can stop and regenerate, and questions you can edit and send again
CHAT_MODES = ("Basic Chatbot", "Chatbot With Web", "Chat with PDF")
VISION_MODES = ("Basic Chatbot", "Chatbot With Web")   # attach a picture, ask about it

# a small, still Netra eye to the left of every answer (no "card" around answers any more)
AI_HEAD = '<div class="ai-head">' + eye_html(26, "still", px=64) + '</div>'


# =====================================================================
# Small helpers
# =====================================================================

BUSY_HTML = '<span class="netra-busy"></span>'   # while on the page, the chat box glows (theme.py)


def thinking_html(label: str = "Thinking…") -> str:
    """The Netra eye in a spinning 'scanning' ring, with a shimmering label (what Netra is doing now)."""
    return ('<div class="thinking"><div class="thinking-row">'
            f'<span class="eye-ring">{eye_html(24, px=96)}</span>'
            f'<span class="thinking-label">{html.escape(label)}</span></div></div>')


PDF_HINT = '<div class="hero-hint">Upload a PDF with the <b>+</b> in the message box below, or try a sample.</div>'


def welcome_hero_html(usecase: str, first_name: str, hint: str = "", eye: str | None = None) -> str:
    """The welcome screen's heading block for a mode. `first_name` is already HTML-escaped."""
    info = mode(usecase)
    if usecase == "Basic Chatbot":   # the greeting types itself out; its second half is blue
        title = typed_html(f"Hi {html.unescape(first_name)}, ", "what can I help with?")
    else:
        title = info["label"]
    caps = "".join(
        f'<span class="cap"><span class="material-symbols-outlined">{icon}</span>{html.escape(text)}</span>'
        for icon, text in info.get("caps", [])
    )
    # Chat greets you with the living eye; other modes show their own icon
    if usecase == "Basic Chatbot":
        badge = f'<div class="hero-badge hero-eye">{eye_html(58) if eye is None else eye}</div>'
    else:
        badge = f'<div class="hero-badge"><span class="material-symbols-outlined">{info["icon"]}</span></div>'
    # Built on ONE line on purpose: in Markdown, an indented line after a blank line
    # (e.g. when `hint` is empty) becomes a code block and shows raw "</div>".
    return ('<div class="hero">' + badge + f'<div class="hero-title">{title}</div>'
            + f'<div class="hero-sub">{html.escape(info["tagline"])}</div>'
            + (f'<div class="caps">{caps}</div>' if caps else "") + f'{hint}</div>')


def _slug(usecase: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", usecase.lower()).strip("_")    # as loadui.slugify (nav keys)


def instant_views_html(first_name: str, current: str) -> str:
    """
    Hidden copies of every mode's welcome heading (and which mode is open), so live_feel_js can
    show a mode the moment it's tapped instead of after the server's reply. The eye's picture is
    left out (copied from the page in the browser) to keep this small on every rerun.
    """
    eye = re.sub(r'src="data:[^"]*"', 'src=""', eye_html(58))
    heroes = "".join(
        f'<div class="nt-pv nt-pv-{_slug(u)}">'
        + welcome_hero_html(u, first_name, PDF_HINT if u == "Chat with PDF" else "", eye=eye) + '</div>'
        for u in NAV_ORDER)
    return f'<div class="nt-views"><span class="nt-cur nt-cur-{_slug(current)}"></span>{heroes}</div>'


def live_feel_js() -> str:
    """
    Runs in the browser, so it doesn't wait on the server (which is a long way from most visitors):
    * the moment you send, your message and Netra's thinking eye show up (a stand-in, replaced by
      the real ones as soon as the server draws them; before this the page sat still for ~1.3 s);
    * a streamed answer is revealed at the screen's own frame rate with a soft fade on the newest
      letters, so it flows like ChatGPT / Claude instead of jumping a few words at a time whenever a
      network packet lands. Text that has arrived but isn't shown yet is painted transparent with the
      CSS Custom Highlight API (no change to the page's elements); browsers without it get the server's
      pacing as before.
    Use with st.html(..., unsafe_allow_javascript=True); the pop-mark span hides the element's box.
    """
    # the eye's picture is copied from the page in the browser instead of being sent with every rerun
    ghost_ai = re.sub(r'src="data:[^"]*"', 'src=""', thinking_html())
    return ('<span class="pop-mark"></span><script>(function(){\n'
            'var GHOST_AI = ' + _js(ghost_ai) + ';\n'
            'var MODES = ' + _js({_slug(u): {"label": mode(u)["label"], "icon": mode(u)["icon"],
                                            "starters": [list(x) for x in mode(u).get("starters", [])]}
                                 for u in NAV_ORDER}) + ';\n'
            'var ORDER = ' + _js([_slug(u) for u in NAV_ORDER]) + ';\n'
            + _LIVE_FEEL_BODY + _INSTANT_VIEWS_BODY + '\n})();</script>')


def _js(value) -> str:
    # "<" escaped: tags inside a script made Streamlit's sanitizer drop the whole script
    return json.dumps(value).replace("<", "\\u003c").replace(">", "\\u003e")


_LIVE_FEEL_BODY = r"""
if (window.__netraLive) return; window.__netraLive = true;
var doc = document, root = doc.documentElement;
var TAU = 0.25, MIN_RATE = 140, FADE = 30;      // catch up on what arrived in ~0.25 s; fade the last 30 letters
var LIVE = '[class*="st-key-ai_msg_live_"], [class*="st-key-ai_msg_report_live_"]';

function isStale(el){ return !!(el.closest && el.closest('[data-stale="true"]')); }
function scriptState(){ var a = doc.querySelector('[data-testid="stApp"]'); return a ? a.getAttribute('data-test-script-state') : null; }

/* ---------- your message shows the moment you send it ---------- */
var ghost = null, info = null;
function removeGhost(){
  if (ghost) ghost.remove();
  ghost = null; info = null; root.classList.remove('netra-sending');
}
function showGhost(text){
  text = (text || '').trim();
  if (!text || doc.querySelector('.netra-busy')) return;      // nothing typed, or an answer is being written
  var host = doc.querySelector('[data-testid="stMainBlockContainer"]');
  if (!host) return;
  removeGhost();
  ghost = doc.createElement('div'); ghost.className = 'netra-ghost';
  var row = doc.createElement('div'); row.className = 'msg-user';
  var bubble = doc.createElement('div'); bubble.className = 'bubble-user'; bubble.textContent = text;
  row.appendChild(bubble); ghost.appendChild(row);
  var ai = doc.createElement('div'); ai.className = 'st-key-ai_msg_ghost'; ai.innerHTML = GHOST_AI;
  var eye = doc.querySelector('.netra-eye img'), img = ai.querySelector('img');
  if (eye && img) img.src = eye.src; else if (img) img.remove();
  ghost.appendChild(ai);
  info = {bubbles: new Set(doc.querySelectorAll('.bubble-user')),
          cards: new Set(doc.querySelectorAll('[class*="st-key-ai_msg_"]')),
          alerts: new Set(doc.querySelectorAll('[data-testid="stAlert"]')),
          started: Date.now(), ran: false, row: row};
  root.classList.add('netra-sending');
  host.appendChild(ghost);
  follow = Date.now();
}
/* ---------- after you send, the chat follows the answer down, even if you had scrolled up first
   (Streamlit only sticks to the bottom when you were already there, e.g. not after picking a model) ---------- */
var follow = 0;
function scroller(){ return doc.querySelector('[data-testid="stAppScrollToBottomContainer"]'); }
function keepFollowing(){
  if (!follow) return;
  var now = Date.now();
  var busy = !!ghost || scriptState() === 'running';
  if (now - follow > 240000 || (!busy && now - follow > 1500)) { follow = 0; return; }
  var sc = scroller();
  if (sc && sc.scrollHeight - sc.clientHeight - sc.scrollTop > 2) sc.scrollTop = sc.scrollHeight;
}
// your own scroll takes over, so you can read while the answer is still coming
['wheel', 'touchmove'].forEach(function(t){ doc.addEventListener(t, function(){ follow = 0; }, {capture: true, passive: true}); });
doc.addEventListener('keydown', function(e){
  if (/^(PageUp|PageDown|ArrowUp|ArrowDown|Home|End)$/.test(e.key) && !(e.target && e.target.closest && e.target.closest('textarea, input'))) follow = 0;
}, true);
function fresh(list, seen){
  for (var i = 0; i < list.length; i++){
    var el = list[i];
    if (!seen.has(el) && !(ghost && ghost.contains(el)) && !isStale(el)) return true;
  }
  return false;
}
function checkGhost(){
  if (!ghost) return;
  var state = scriptState();
  if (state === 'running') info.ran = true;
  if (Date.now() - info.started > 30000 || (info.ran && state && state !== 'running')
      || fresh(doc.querySelectorAll('[class*="st-key-ai_msg_"]'), info.cards)
      || fresh(doc.querySelectorAll('[data-testid="stAlert"]'), info.alerts)){
    removeGhost(); return;
  }
  // the real bubble is drawn: keep only the stand-in thinking eye under it
  if (info.row.style.display !== 'none' && fresh(doc.querySelectorAll('.bubble-user'), info.bubbles)){
    info.row.style.display = 'none';
  }
}
doc.addEventListener('keydown', function(e){
  if (e.key !== 'Enter' || e.shiftKey || e.isComposing) return;
  var t = e.target;
  if (t && t.tagName === 'TEXTAREA' && t.closest('[data-testid="stChatInput"]')) showGhost(t.value);
}, true);
doc.addEventListener('click', function(e){
  var b = e.target && e.target.closest && e.target.closest('[data-testid="stChatInputSubmitButton"]');
  if (!b || b.disabled) return;
  var t = doc.querySelector('[data-testid="stChatInput"] textarea');
  showGhost(t && t.value);
}, true);

/* ---------- a suggested follow-up in the empty box: tapping the box fills it in ---------- */
function useFollowup(t){
  if (!t || t.value) return;
  var holder = t.parentElement;
  var text = holder ? getComputedStyle(holder).getPropertyValue('--netra-followup').trim() : '';
  if (!text) return;
  try { text = JSON.parse(text); } catch (err) { text = text.replace(/^["']|["']$/g, ''); }
  if (!text) return;
  // React keeps its own copy of the value: set it the way a keystroke would
  var setter = Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value').set;
  setter.call(t, text);
  t.dispatchEvent(new Event('input', {bubbles: true}));
  // selected, so typing your own question replaces it
  requestAnimationFrame(function(){ try { t.select(); } catch (err) {} });
}
// a tap or click only: the box also gets focus on its own after an answer, which must not fill it
doc.addEventListener('pointerdown', function(e){
  var box = e.target && e.target.closest && e.target.closest('[data-testid="stChatInput"]');
  if (!box || (e.target.closest('button'))) return;
  var t = box.querySelector('textarea');
  useFollowup(t);
}, true);

/* ---------- answers flow in smoothly ---------- */
var HL = !!(window.CSS && CSS.highlights && window.Highlight);
var states = new WeakMap(), lastT = performance.now(), painted = false;
function answerBox(card){
  var boxes = card.querySelectorAll('[data-testid="stMarkdownContainer"]'), found = null;
  for (var i = 0; i < boxes.length; i++){
    var b = boxes[i];
    if (b.querySelector('.thinking')) { states.delete(b); continue; }   // the answer starts over after it
    if (!b.querySelector('.ai-head')) found = b;
  }
  return found;
}
function at(nodes, index){
  var seen = 0;
  for (var i = 0; i < nodes.length; i++){
    var n = nodes[i].length;
    if (index <= seen + n) return [nodes[i], index - seen];
    seen += n;
  }
  var last = nodes[nodes.length - 1];
  return [last, last.length];
}
function span(nodes, a, b, into){
  if (b <= a) return;
  var r = doc.createRange(), p = at(nodes, a), q = at(nodes, b);
  r.setStart(p[0], p[1]); r.setEnd(q[0], q[1]); into.push(r);
}
function frame(now){
  var dt = Math.min(0.1, Math.max(0, (now - lastT) / 1000)); lastT = now;
  try { checkGhost(); } catch (e) {}
  try { keepFollowing(); } catch (e) {}
  if (HL) try {
    var hide = [], f1 = [], f2 = [], f3 = [];
    var cards = doc.querySelectorAll(LIVE);
    for (var c = 0; c < cards.length; c++){
      if (isStale(cards[c])) continue;
      var box = answerBox(cards[c]);
      if (!box) continue;
      var nodes = [], total = 0, w = doc.createTreeWalker(box, NodeFilter.SHOW_TEXT);
      while (w.nextNode()){ nodes.push(w.currentNode); total += w.currentNode.length; }
      if (!total) continue;
      var s = states.get(box);
      if (!s){ s = {shown: 0}; states.set(box, s); }
      if (s.shown > total) s.shown = total;
      var backlog = total - s.shown;
      if (backlog > 0) s.shown = Math.min(total, s.shown + dt * Math.max(MIN_RATE, backlog / TAU));
      var cut = Math.floor(s.shown);
      if (cut >= total) continue;
      span(nodes, cut, total, hide);
      var third = FADE / 3;
      span(nodes, Math.max(0, cut - third), cut, f1);
      span(nodes, Math.max(0, cut - 2 * third), Math.max(0, cut - third), f2);
      span(nodes, Math.max(0, cut - FADE), Math.max(0, cut - 2 * third), f3);
    }
    if (hide.length || painted){
      CSS.highlights.set('nt-hide', new Highlight(...hide));
      CSS.highlights.set('nt-f1', new Highlight(...f1));
      CSS.highlights.set('nt-f2', new Highlight(...f2));
      CSS.highlights.set('nt-f3', new Highlight(...f3));
      painted = hide.length > 0;
    }
  } catch (e) { HL = false; try { CSS.highlights.clear(); } catch (e2) {} }
  requestAnimationFrame(frame);
}
requestAnimationFrame(frame);
"""


_INSTANT_VIEWS_BODY = r"""
/* ---------- modes, New chat and old chats open at once ---------- */
var view = null, viewInfo = null, tpl = {}, lastSnap = 0;
function mainBlock(){ return doc.querySelector('[data-testid="stMainBlockContainer"] > [data-testid="stVerticalBlock"]'); }
function topOf(el){
  var main = mainBlock();
  while (el && el.parentElement && el.parentElement !== main) el = el.parentElement;
  return el && el.parentElement === main ? el : null;
}
function snapTemplates(){
  // copies of the real starter cards and mode chips, so a stand-in looks exactly like the real page
  var s = doc.querySelector('.stMain [class*="st-key-starter_0"]');
  if (s && !isStale(s) && !s.closest('.netra-view')) { var b = topOf(s); if (b) tpl.starters = b.cloneNode(true); }
  var c = doc.querySelector('.stMain [class*="st-key-mode_chips"]');
  if (c && !isStale(c) && !c.closest('.netra-view')) { var t = topOf(c); if (t) tpl.chips = t.cloneNode(true); }
  var p = doc.querySelector('.stMain [class*="st-key-sample_pdf_btn"]');
  if (p && !isStale(p) && !p.closest('.netra-view')) { var q = topOf(p); if (q) tpl.sample = q.cloneNode(true); }
}
function currentMode(){
  var m = doc.querySelector('.nt-cur'), k = m && (m.className.match(/nt-cur-(\w+)/) || [])[1];
  return k || null;
}
function onWelcome(){ var h = doc.querySelector('.stMain .hero'); return !!(h && !isStale(h) && !h.closest('.netra-view, .nt-views')); }
function fillEye(el){
  var img = el.querySelector('.hero-eye img');
  if (!img) return;
  var src = doc.querySelector('.stMain .netra-eye img[src^="data:"], [data-testid="stSidebar"] img');
  if (src) img.src = src.src; else img.remove();
}
function setButton(el, icon, text){
  var i = el.querySelector('[data-testid="stIconMaterial"]'), p = el.querySelector('p');
  if (i) i.textContent = icon;
  if (p) p.textContent = text;
}
function inert(el){
  el.querySelectorAll('button').forEach(function(b){ b.tabIndex = -1; });
  el.setAttribute('aria-hidden', 'true');
}
function welcomeView(slug){
  var src = doc.querySelector('.nt-pv-' + slug + ' .hero');
  if (!src) return null;
  var box = doc.createElement('div');
  var hero = src.cloneNode(true); fillEye(hero);
  var md = doc.createElement('div'); md.setAttribute('data-testid', 'stMarkdownContainer'); md.appendChild(hero);
  var realMd = doc.querySelector('.stMain [data-testid="stMarkdownContainer"]');   // Streamlit's own text styling
  if (realMd) md.className = realMd.className;
  box.appendChild(md);
  var meta = MODES[slug] || {};
  if (slug === 'chat_with_pdf'){
    // Ask a PDF has a sample-PDF button above the chips: without a copy of it, show the heading
    // only, so nothing below has to move when the real page arrives
    if (!tpl.sample) return box;
    box.appendChild(tpl.sample.cloneNode(true));
  }
  if (tpl.chips){
    var chips = tpl.chips.cloneNode(true), others = ORDER.filter(function(m){ return m !== slug; });
    chips.querySelectorAll('[class*="st-key-modechip_"]').forEach(function(c, i){
      var m = MODES[others[i]]; if (m) setButton(c, m.icon, m.label); else c.remove();
    });
    box.appendChild(chips);
  }
  if (tpl.starters && slug !== 'chat_with_pdf' && meta.starters && meta.starters.length){
    var st = tpl.starters.cloneNode(true);
    for (var i = 0; i < 8; i++){
      var card = st.querySelector('[class*="st-key-starter_' + i + '"]');
      if (!card) continue;
      var item = meta.starters[i];
      if (item) setButton(card, item[0], item[1]); else card.remove();
    }
    box.appendChild(st);
  }
  return box;
}
function skeletonView(){
  var box = doc.createElement('div');
  box.className = 'nt-skel';
  [['sk-user', 0], ['sk-ai', 3], ['sk-user short', 0], ['sk-ai', 2]].forEach(function(part){
    var d = doc.createElement('div'); d.className = part[0];
    for (var i = 0; i < part[1]; i++){ var l = doc.createElement('i'); if (i === part[1] - 1) l.className = 's'; d.appendChild(l); }
    box.appendChild(d);
  });
  return box;
}
function removeView(){
  if (view) view.remove();
  view = null; viewInfo = null; root.classList.remove('netra-switching');
  doc.querySelectorAll('.nt-nav-on').forEach(function(n){ n.classList.remove('nt-nav-on'); });
}
function showView(content, navSlug){
  var host = doc.querySelector('[data-testid="stMainBlockContainer"]');
  if (!host || !content) return;
  removeView(); removeGhost();
  view = doc.createElement('div'); view.className = 'netra-view'; view.appendChild(content);
  inert(view);
  if (navSlug){
    var nav = doc.querySelector('[data-testid="stSidebar"] [class*="st-key-navitem_' + navSlug + '"]');
    if (nav) nav.classList.add('nt-nav-on');
  }
  // the stand-in starts exactly where the real page's content starts (under the invisible spacer rows)
  var target = null, main = mainBlock();
  if (main) for (var k = 0; k < main.children.length; k++){
    var c = main.children[k], r = c.getBoundingClientRect();
    if (r.height > 12 && !c.querySelector('[class*="st-key-topbar"]')) { target = r.top; break; }
  }
  viewInfo = {started: Date.now(), ran: false};
  root.classList.add('netra-switching');
  host.appendChild(view);
  if (target !== null){
    var shift = target - view.getBoundingClientRect().top;
    if (Math.abs(shift) < 240) view.style.marginTop = shift + 'px';
  }
}
function checkView(){
  if (!view) return;
  var state = scriptState(), age = Date.now() - viewInfo.started;
  if (state && state !== 'notRunning') viewInfo.ran = true;
  if ((viewInfo.ran && state === 'notRunning') || age > 10000 || (!viewInfo.ran && age > 4000)) removeView();
}
doc.addEventListener('click', function(e){
  var t = e.target && e.target.closest ? e.target : null;
  if (!t || e.button) return;
  if (t.closest('.netra-view')) return;
  try {
    if (Date.now() - lastSnap > 300) { snapTemplates(); lastSnap = Date.now(); }
    var cur = currentMode(), m;
    var nav = t.closest('[class*="st-key-navitem_"] button');
    if (nav){
      m = (nav.closest('[class*="st-key-navitem_"]').className.match(/st-key-navitem_(\w+)/) || [])[1];
      if (m && m !== cur) showView(welcomeView(m), m);
      return;
    }
    var chip = t.closest('[class*="st-key-modechip_"] button');
    if (chip){
      m = ((chip.closest('[class*="st-key-modechip_"]').className.match(/st-key-modechip_(\w+)/) || [])[1] || '').toLowerCase();
      if (m && m !== cur) showView(welcomeView(m), m);
      return;
    }
    if (t.closest('[class*="st-key-newchat_wrap"] button')){
      if (cur && !onWelcome()) showView(welcomeView(cur));
      return;
    }
    var convo = t.closest('[class*="st-key-convo_"] button');
    if (convo){
      if (!convo.closest('[class*="st-key-histitem_on_"]')) showView(skeletonView());
      return;
    }
    var starter = t.closest('.stMain [class*="st-key-starter_btn_"] button');
    if (starter){
      var p = starter.querySelector('p');
      if (p) showGhost(p.textContent);
    }
  } catch (x) {}
}, true);
(function watch(){ try { checkView(); } catch (e) {} requestAnimationFrame(watch); })();
// frames pause in a background tab: a timer makes sure a stand-in never outstays the real page
setInterval(function(){ try { checkView(); checkGhost(); } catch (e) {} }, 150);
"""


def render_thinking(placeholder, label: str = "Thinking…"):
    placeholder.markdown(thinking_html(label), unsafe_allow_html=True)


def user_message_html(content: str, image_name: str | None = None, thumb: str | None = None, pdf_name: str | None = None) -> str:
    safe = html.escape(content or "").replace("\n", "<br>")
    picture = ""
    if pdf_name:
        picture = (f'<div class="bubble-file"><span class="material-symbols-outlined">picture_as_pdf</span>'
                   f'{html.escape(pdf_name)}</div>')
    if thumb and thumb.startswith("data:image/"):
        picture = f'<img class="bubble-img" src="{thumb}" alt="{html.escape(image_name or "image", quote=True)}">'
    elif image_name:
        picture = (f'<div class="bubble-file"><span class="material-symbols-outlined">image</span>'
                   f'{html.escape(image_name)}</div>')
    return f'<div class="msg-user"><div class="bubble-user">{picture}{safe}</div></div>'


def render_user_message(content: str, image_name: str | None = None, thumb: str | None = None, pdf_name: str | None = None):
    """Your message as a bubble on the right. An attached picture shows above the text, or, after a
    reload (only its name is saved), as a small file chip. A PDF attached with it shows as a chip."""
    st.markdown(user_message_html(content, image_name, thumb, pdf_name), unsafe_allow_html=True)


def show_sent_message_early(slot, text: str):
    """
    The first message of a chat, shown the moment it is sent, with Netra 'thinking' under it. The
    welcome screen is hidden straight away, and checking limits and getting the model ready can take
    a few seconds on the live server: without this the page sat empty meanwhile.
    """
    with slot.container():
        st.markdown(user_message_html(text), unsafe_allow_html=True)
        with st.container(key="ai_msg_early"):
            # the eye on its own, like every answer: sharing one block pulled "Thinking…" off the left edge
            st.markdown(AI_HEAD, unsafe_allow_html=True)
            st.markdown(thinking_html(), unsafe_allow_html=True)


def turn_mark_html(latest: bool) -> str:
    """Hidden marker at the end of an answer; the CSS shows the newest answer's actions all the time."""
    return f'<span class="turn-mark{" turn-latest" if latest else ""}"></span>'
