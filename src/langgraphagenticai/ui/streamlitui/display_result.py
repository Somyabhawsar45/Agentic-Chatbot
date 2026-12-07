import html
import json
import re
import time
import uuid

import streamlit as st
from langchain_core.messages import HumanMessage, AIMessage, AIMessageChunk, ToolMessage, SystemMessage

from src.langgraphagenticai.identity import IDENTITY_RULE
from src.langgraphagenticai import jobs, vision
from src.langgraphagenticai.database import db_utils
from src.langgraphagenticai.ui.streamlitui.modes import AGENT_MODES, NAV_ORDER, mode
from src.langgraphagenticai.ui.streamlitui.theme import html_block
from src.langgraphagenticai.ui.streamlitui.brand import eye_html
from src.langgraphagenticai.ui.streamlitui import sample_doc
from src.langgraphagenticai.ui.streamlitui.components import (  # noqa: F401  (re-exported)
    ResearchProgress, citation_chips_html, clean_markdown, clean_snippet, dedupe_citations, describe_step,
    friendly_error, get_domain, report_header_html, safe_url, share_title, share_url, source_pills_html,
    timeline_html, typed_html, unique_sources, copy_button_html, HINTS_OFF_CSS, Typewriter,
    tool_call_status, tool_result_status, tool_label, friendly_trace_label,
)

REPORT_MODES = ("Deep Research", "AI News")   # answers that get a "Download report" button
BACKGROUND_MODES = REPORT_MODES               # long runs that keep going when you switch modes
# answers you can stop and regenerate, and questions you can edit and send again
CHAT_MODES = ("Basic Chatbot", "Chatbot With Web", "Chat with PDF", "Browser Agent")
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


def welcome_hero_html(usecase: str, first_name: str, hint: str = "", eye: str = None) -> str:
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
  requestAnimationFrame(function(){ if (ghost) ghost.scrollIntoView({block: 'end', behavior: 'smooth'}); });
}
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
    // Ask Your Docs has a sample-PDF button above the chips: without a copy of it, show the heading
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


def user_message_html(content: str, image_name: str = None, thumb: str = None, pdf_name: str = None) -> str:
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


def render_user_message(content: str, image_name: str = None, thumb: str = None, pdf_name: str = None):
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


def render_turn_extras(extras: dict, answer: str):
    """An earlier answer's trace line, page chips and web sources, drawn the same way as when it was written."""
    if extras.get("browser"):
        render_browser_steps(extras["browser"])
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


# =====================================================================
# Browse for me: what the browser is doing
# =====================================================================

def _show_browser_step(slot, event: dict, steps: list, last: dict):
    """The browser's latest screenshot under the answer, with what it just did ("Step 3 · Clicked “Travel”").
    A small copy of each step is kept for the "Browser steps" gallery under the finished answer."""
    from src.langgraphagenticai.browser.session import shrink_jpeg
    shot = event.get("shot") or b""
    label = event.get("label") or "Step"
    steps.append({"label": label, "url": event.get("url") or "", "error": bool(event.get("error")),
                  "shot": shrink_jpeg(shot, 480, 55) if shot else b""})
    if shot:
        last["shot"] = shot
    caption = f"Step {len(steps)} · {label}"
    with slot.container():
        if last.get("shot"):
            st.image(last["shot"], caption=caption, width="stretch")
        else:
            st.caption(caption)
        if event.get("captcha"):
            st.warning("This page shows a bot check. Netra stops here: you can finish it in the browser window.",
                       icon=":material/front_hand:")


def render_browser_steps(steps: list):
    """Every step of a browser run as small screenshots, folded away under the answer."""
    if not steps:
        return
    with st.expander(f"Browser steps · {len(steps)}", icon=":material/ads_click:"):
        cols = st.columns(3)
        for i, step in enumerate(steps):
            with cols[i % 3]:
                caption = f"{i + 1}. {step.get('label') or 'Step'}"
                if step.get("shot"):
                    st.image(step["shot"], caption=caption, width="stretch")
                else:
                    st.caption(caption)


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
    try:
        raw = json.loads(msg.content)
    except (json.JSONDecodeError, TypeError):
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
    config: dict = None,
    show_sources: bool = False,
    show_trace: bool = False,
    card_key: str = "ai_msg_live",
    status: str = "Thinking…",
    extras_key: str = "turnextra_live",
    extras: dict = None,
    browser: bool = False,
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
    With `browser` (Browse for me), the "custom" stream also carries each browser step's screenshot.
    """
    busy = st.empty()
    busy.markdown(BUSY_HTML, unsafe_allow_html=True)
    trace_lines = []
    web_results = []
    pdf_citations = []

    slot = st.empty()
    with slot.container(key=card_key):
        st.markdown(AI_HEAD, unsafe_allow_html=True)
        placeholder = st.empty()
        render_thinking(placeholder, status)
    # under the answer: the trace (a small "✓ 3 steps · 2.5s" line), then page chips and web sources
    extras_row = st.container(key=extras_key)
    live = extras_row.empty() if browser else None      # the browser's latest screenshot while it works
    browser_steps, last_shot = [], {}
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
        modes = ["messages", "updates"] + (["custom"] if browser else [])
        for stream_mode, data in graph.stream(inputs, config=config, stream_mode=modes):
            if stream_mode == "custom":
                event = data.get("browser") if isinstance(data, dict) else None
                if event and live is not None:
                    _show_browser_step(live, event, browser_steps, last_shot)
                continue
            if stream_mode == "messages":
                chunk, meta = data
                if (
                    isinstance(chunk, AIMessageChunk)
                    and isinstance(chunk.content, str)
                    and chunk.content
                    and meta.get("langgraph_node") in answer_nodes
                    # helper calls inside an answer node (e.g. Ask Your Docs rewriting a follow-up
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
                if trace is not None:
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
        if live is not None:
            live.empty()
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

    if live is not None:
        live.empty()
    if not answer:
        slot.empty()
        return ""
    placeholder.markdown(clean_markdown(answer))
    if browser_steps:
        with extras_row:
            render_browser_steps(browser_steps)
    if show_sources:
        with extras_row:
            render_pdf_citations(pdf_citations, answer)
            render_sources(web_results)
    if extras is not None:
        extras.update(
            trace={"label": trace_label, "lines": list(trace_lines)} if trace_label else None,
            pdf=dedupe_citations(pdf_citations) if show_sources else [],
            web=_slim_sources(web_results) if show_sources else [],
            browser=browser_steps,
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
        return ""
    placeholder.markdown(clean_markdown(answer))
    return answer


# =====================================================================
# Widget callbacks (run before the next rerun)
# =====================================================================

def _image_of(conversation_id, index: int):
    return (st.session_state.get("msg_images") or {}).get(f"{conversation_id}:{index}")


def _rewind(conversation_id: int, index: int, text: str, usecase: str):
    """
    Regenerate / Edit: the chat goes back to just before message `index` (your question), then `text`
    is sent as a new message. A picture attached to that question goes along again while this
    session still has it.
    """
    user = st.session_state.authenticated_user
    if (st.session_state.get("current_conversation_id") != conversation_id
            or not db_utils.owns_conversation(user["id"], conversation_id)):
        return
    image = _image_of(conversation_id, index)
    db_utils.hide_messages_from(conversation_id, index)
    st.session_state.chat_history = st.session_state.chat_history[:index]
    images = st.session_state.get("msg_images") or {}
    for key in [k for k in images if k.startswith(f"{conversation_id}:") and int(k.split(":")[1]) >= index]:
        images.pop(key)
    if usecase in AGENT_MODES:
        # the agent's own memory of this chat is rebuilt from the saved messages on the next turn
        from src.langgraphagenticai.memory.checkpointer import delete_thread
        delete_thread(conversation_id)
    st.session_state.editing = None
    st.session_state.pending_prompt = text
    st.session_state.pending_image = image


def _regenerate(conversation_id: int, answer_index: int, usecase: str):
    history = st.session_state.chat_history
    question_index = answer_index - 1
    # only the newest answer can be written again (an older button can linger until the page refreshes)
    if answer_index != len(history) - 1:
        return
    if not 0 <= question_index < len(history) or history[question_index][0] != "user":
        return
    question, _ = vision.split_image_note(history[question_index][1])
    question, _ = vision.split_pdf_note(question)
    _rewind(conversation_id, question_index, question, usecase)


def _start_edit(conversation_id: int, index: int):
    st.session_state.editing = (conversation_id, index)


def _cancel_edit():
    st.session_state.editing = None


def _send_edit(conversation_id: int, index: int, key: str, usecase: str):
    text = (st.session_state.get(key) or "").strip()
    if not text:
        st.session_state.pending_toast = "The message is empty."
        return
    _rewind(conversation_id, index, text, usecase)

def _switch_mode(usecase: str):
    """A mode chip on the phone welcome screen (the sidebar with the modes starts closed on phones)."""
    st.session_state.selected_usecase_value = usecase


def _start_prompt(prompt: str):
    st.session_state.pending_prompt = prompt


def _set_research_action(action: str, job_id: str):
    st.session_state.research_action = (action, job_id)


def _request_run_again(conversation_id: int):
    st.session_state.run_again = conversation_id


def _create_share(conversation_id: int, index: int, content: str, usecase: str):
    user = st.session_state.authenticated_user
    # no toast: the Share box already shows the link, and on phones the toast covered its Copy button
    db_utils.create_share(user["id"], conversation_id, index, usecase, share_title(content), content)


def _stop_sharing(token: str):
    if db_utils.delete_share(token, st.session_state.authenticated_user["id"]):
        st.toast("Link removed. It no longer works.")


@st.fragment(run_every=1.0)
def _live_job_view(job_id: str):
    """
    Watches a background job and redraws only itself once a second. When the job stops running
    it reruns the whole page, which then shows the saved report, the plan to review or the error.
    """
    job = jobs.get(job_id)
    if job is None:
        return
    snap = job.snapshot()
    if snap["status"] != "running":
        st.rerun()
    if snap["queued"]:
        st.markdown(
            f'<div class="queue-card"><span class="material-symbols-outlined">hourglass_top</span>'
            f'<div><b>You’re in line · #{snap["queued"]}</b><br>Netra is busy with other research right now. '
            'Yours starts automatically in a moment; you can switch chats meanwhile.</div></div>',
            unsafe_allow_html=True)
        st.markdown(BUSY_HTML, unsafe_allow_html=True)
        return
    label = f"{snap['elapsed']:.0f}s · {len(snap['trace'])} steps · keeps running if you switch chats"
    if snap["progress_html"]:
        # Deep Research: the live agent map says it all; one quiet line under it, details on demand
        st.markdown(snap["progress_html"], unsafe_allow_html=True)
        st.markdown(BUSY_HTML, unsafe_allow_html=True)   # separate: its element is hidden (it only makes the chat box glow)
        with st.expander(label, icon=":material/progress_activity:", expanded=False):
            st.markdown(timeline_html(snap["trace"]) if snap["trace"] else "Starting…", unsafe_allow_html=True)
        return
    with st.expander(label, icon=":material/progress_activity:", expanded=False):
        st.markdown(timeline_html(snap["trace"]) if snap["trace"] else "Starting…", unsafe_allow_html=True)
    with st.container(key="ai_msg_live_job"):
        st.markdown(AI_HEAD, unsafe_allow_html=True)
        st.markdown(thinking_html(), unsafe_allow_html=True)
    st.markdown(BUSY_HTML, unsafe_allow_html=True)


# =====================================================================
# Main view
# =====================================================================

class DisplayResultStreamlit:
    def __init__(self, usecase, graph, user_message, image: dict = None, api_key: str = None):
        self.usecase = usecase
        self.graph = graph
        self.user_message = user_message
        self.image = image           # {"uri", "thumb", "name"} when a picture came with the message
        self.api_key = api_key
        self._last_run_id = None
        self._job = None             # latest background job of this chat (Deep Research / AI News)
        self._job_started = False
        self._pending = None         # the stand-in "thinking" card under a new question
        self._edit_slot = None       # where the new question's Edit button goes once it is answered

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

    def _persist_answer(self, answer: str, extras: dict = None) -> int:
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
        extras = {}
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
        if len(history) < 2 or history[-1][0] != "assistant" or history[-2][0] != "user":
            return
        index = len(history) - 2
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
        sources = []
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
                link = share_url(st.context.url, share["token"])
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

        # the sample PDF lives in Ask Your Docs only (the Chat page stays clean)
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
            hint = '<div class="hero-hint">Your document is ready. Ask anything about it below.</div>'
        elif pdf_mode:
            hint = PDF_HINT
        st.markdown(welcome_hero_html(self.usecase, first_name, hint), unsafe_allow_html=True)

        # no PDF at hand? one click loads a sample report, then the cards ask about it
        if pdf_mode and not sample_open and sample_doc.sample_available():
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
        st.markdown(HINTS_OFF_CSS, unsafe_allow_html=True)   # no typed suggestions inside a chat

        for index, (role, message) in enumerate(history):
            if role == "user":
                self._render_user(message, index)
            else:
                self._render_assistant(message, index)

        handler = {
            "Basic Chatbot": self._run_basic_chatbot,
            "Chatbot With Web": self._run_web_search,
            "AI News": self._run_ai_news,
            "Chat with PDF": self._run_chat_with_pdf,
            "Deep Research": self._run_deep_research,
            "Browser Agent": self._run_browser_agent,
        }.get(self.usecase)
        if handler and self.graph is not None:   # graph is None when only showing saved history (no API key)
            try:
                if self.image is not None and self.usecase in VISION_MODES:
                    self._run_vision()
                else:
                    handler()
                self._show_new_edit_button()
            finally:
                self._clear_pending()
        if self.usecase in BACKGROUND_MODES and not self._job_started:
            self._render_job_state()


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
        with st.container(key=f"usermsg_{len(st.session_state.chat_history)}"):   # as _render_user draws it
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

    def _run_agent(self, show_sources: bool, show_trace: bool, status: str = "Thinking…", browser: bool = False):
        """Chat, Web Search and Browse for me: a tool-using agent, with this chat's memory kept by the checkpointer."""
        if not self._start_turn():
            return
        from src.langgraphagenticai.memory.checkpointer import agent_config

        user_id = st.session_state.authenticated_user["id"]
        config = self._run_config(agent_config(st.session_state.current_conversation_id, user_id))
        if browser:
            # each browser action is two graph steps (agent, tools), plus the final answer
            from src.langgraphagenticai.settings import browser_max_steps
            config["recursion_limit"] = 2 * browser_max_steps() + 6

        # The checkpointer already remembers this thread, so normally we send ONLY the
        # new message. If the thread has no checkpoint yet (e.g. a conversation saved
        # before memory existed), seed it once from the saved chat history.
        remembered = self.graph.get_state(config).values.get("messages")
        new_messages = [HumanMessage(content=self.user_message)] if remembered else self._history_as_messages()

        self._answer_turn(lambda extras_key, extras: stream_graph_answer(
            self.graph, {"messages": new_messages}, answer_nodes={"agent"}, config=config,
            show_sources=show_sources, show_trace=show_trace, card_key=self._next_card_key(), status=status,
            extras_key=extras_key, extras=extras, browser=browser,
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

    def _run_browser_agent(self):
        """Browse for me: Netra works a real browser; each step's screenshot shows as it happens."""
        self._run_agent(show_sources=False, show_trace=True, status="Opening the browser…", browser=True)

    def _run_ai_news(self):
        if self._busy() or self._run_again(lambda text: self._start_job({"messages": [HumanMessage(content=text)]})):
            return
        if not self._start_turn():
            return
        self._start_job({"messages": [HumanMessage(content=self.user_message)]})

    def _run_chat_with_pdf(self):
        if not self.user_message:
            return
        from src.langgraphagenticai.rag import pdf_rag_utils
        if not pdf_rag_utils.has_index(st.session_state.current_conversation_id):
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
    def _start_job(self, inputs, thread_id: str = None, progress: ResearchProgress = None, auto_approve: bool = False):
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
    def _run_config(self, base: dict = None) -> dict:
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
