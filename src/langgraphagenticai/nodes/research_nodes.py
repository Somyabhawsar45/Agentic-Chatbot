"""
Deep Research: a small multi-agent team built with LangGraph.

    START -> planner -> human_review --(Send x N, parallel)--> researcher -> writer -> critic
                                                                          ^          |
                                                                          +-- revise-+--> finalize -> END

* planner       splits the topic into focused web-search questions
* human_review  PAUSES the graph (interrupt) so the user can edit/approve the plan
* researcher  one agent per question, run in PARALLEL (LangGraph `Send` API):
              Tavily search + summarise into notes with numbered sources
* writer      writes a cited markdown report from all notes (or revises it)
* critic      reviews the draft; either approves or asks for one revision
* finalize    checks every link against the pages the researchers actually read (links to
              anything else are removed), then puts the report into the conversation
"""
import re
from datetime import date

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage
from langgraph.types import Send, interrupt
from tavily import TavilyClient

from src.langgraphagenticai.tools.tavily_pool import RotatingTavilyClient
from src.langgraphagenticai.nodes.tool_limits import invoke_plain

from src.langgraphagenticai.state.state import ResearchState, ResearchTask

WRITER_MAX_TOKENS = 8192    # room for gpt-oss's reasoning AND a full report
MAX_QUESTIONS = 4            # planner proposes up to this many
MAX_REVIEWED_QUESTIONS = 6   # the user may add a couple more when reviewing
MAX_REVISIONS = 1


def _text(response) -> str:
    content = getattr(response, "content", response)
    return content if isinstance(content, str) else str(content)


_MD_LINK = re.compile(r"\[([^\]\n]*)\]\((https?://[^\s)]+)\)")
_BARE_URL = re.compile(r"(?<![(\[<])\bhttps?://[^\s)\]>]+")


def normalize_url(url: str) -> str:
    """Compare links loosely: no scheme, no 'www.', no #fragment, no trailing slash or punctuation."""
    url = (url or "").strip().rstrip(".,;:")
    url = re.sub(r"^https?://", "", url, flags=re.I)
    url = re.sub(r"^www\.", "", url, flags=re.I)
    return url.split("#", 1)[0].rstrip("/").lower()


def verify_citations(report: str, allowed_urls) -> tuple:
    """
    Keep only links to pages the researchers actually read. A markdown link to anything else
    becomes its plain text, a bare unknown URL is dropped, and a 'Sources' line left with no link
    is removed. Returns (clean_report, number_of_links_removed).
    """
    allowed = {normalize_url(u) for u in allowed_urls if u}
    removed = 0

    def link(match):
        nonlocal removed
        text, url = match.group(1), match.group(2)
        if normalize_url(url) in allowed:
            return match.group(0)
        removed += 1
        return text

    def bare(match):
        nonlocal removed
        if normalize_url(match.group(0)) in allowed:
            return match.group(0)
        removed += 1
        return ""

    report = _MD_LINK.sub(link, report or "")
    report = _BARE_URL.sub(bare, report)
    lines, in_sources = [], False
    for line in report.splitlines():
        heading = line.strip().lstrip("#").strip().rstrip(":").lower()
        if line.strip().startswith("#") or heading in ("sources", "references"):
            in_sources = heading in ("sources", "references")
        elif in_sources and re.match(r"^\s*(?:[-*]|\d+[.)])\s", line) and "http" not in line:
            continue        # a source entry whose link was removed: nothing left to point to
        lines.append(line)
    return "\n".join(lines), removed


def parse_questions(text: str, limit: int = MAX_QUESTIONS) -> list:
    """Planner output (one question per line, maybe numbered/bulleted) -> clean list."""
    questions = []
    for line in text.splitlines():
        line = re.sub(r"^\s*(?:[-*•]|\d+[.)])\s*", "", line).strip().strip('"')
        if len(line) > 5:
            questions.append(line)
    return questions[:limit]


class ResearchTeam:
    def __init__(self, llm, tavily_api_key=None, writer_llm=None):
        self.llm = llm                       # planner and researchers (fast)
        self.writer_llm = writer_llm or llm  # writer and critic (quality matters most here)
        # the app's Tavily keys in turn (TAVILY_API_KEY + TAVILY_API_KEYS), or the visitor's own key
        self.tavily = RotatingTavilyClient(tavily_api_key, client_factory=TavilyClient)

    # ---------------- PLANNER ----------------
    def planner(self, state: ResearchState) -> dict:
        topic = state["messages"][-1].content
        response = invoke_plain(self.llm, [
            SystemMessage(content=(
                f"You are a research planner. Today is {date.today().isoformat()}. "
                f"Break the user's topic into {MAX_QUESTIONS - 1} to {MAX_QUESTIONS} focused web-search "
                "queries that together cover it well (background, latest developments, numbers, "
                "different viewpoints). Return ONLY the queries, one per line, no numbering."
            )),
            HumanMessage(content=topic),
        ])
        plan = parse_questions(_text(response)) or [topic]
        return {"topic": topic, "plan": plan, "revisions": 0}

    # ---------------- HUMAN REVIEW (human-in-the-loop) ----------------
    def human_review(self, state: ResearchState) -> dict:
        """
        Pause the graph and hand the plan to the user. `interrupt()` stops here;
        the UI later resumes with Command(resume={"plan": [...edited questions...]}).
        """
        decision = interrupt({"topic": state.get("topic", ""), "plan": state.get("plan", [])})
        plan = state.get("plan", [])
        if isinstance(decision, dict) and decision.get("plan"):
            edited = [q.strip() for q in decision["plan"] if isinstance(q, str) and q.strip()]
            plan = edited[:MAX_REVIEWED_QUESTIONS] or plan
        return {"plan": plan}

    def dispatch(self, state: ResearchState) -> list:
        """Fan-out: one parallel researcher per planned question."""
        return [Send("researcher", {"query": q}) for q in state["plan"]]

    # ---------------- RESEARCHER (runs in parallel) ----------------
    def researcher(self, task: ResearchTask) -> dict:
        query = task["query"]
        try:
            results = self.tavily.search(query=query, max_results=3).get("results", [])
        except Exception as e:
            return {"findings": [{"query": query, "notes": f"(search failed: {e})", "sources": []}]}

        sources = [{"title": r.get("title", ""), "url": r.get("url", ""), "content": r.get("content", "")}
                   for r in results]
        material = "\n\n".join(
            f"[{i}] {s['title']} ({s['url']})\n{s['content'][:1500]}" for i, s in enumerate(sources, 1)
        )
        response = invoke_plain(self.llm, [
            SystemMessage(content=(
                "You are a research assistant. From the search results, write 3-6 concise factual "
                "bullet notes that answer the question. Keep numbers and dates. End each bullet with "
                "the source URL in parentheses. Do not invent facts."
            )),
            HumanMessage(content=f"Question: {query}\n\nSearch results:\n{material or '(no results)'}"),
        ])
        return {"findings": [{"query": query, "notes": _text(response), "sources": sources}]}

    # ---------------- WRITER ----------------
    def writer(self, state: ResearchState) -> dict:
        notes = "\n\n".join(f"### {f['query']}\n{f['notes']}" for f in state.get("findings", []))
        instructions = (
            "You are a report writer. Using ONLY the research notes, write a well-structured markdown "
            "report on the topic: a short summary first, then sections with headings, then a "
            "'Sources' list. Cite facts inline as markdown links to the source URLs. Be concise."
        )
        messages = [SystemMessage(content=instructions),
                    HumanMessage(content=f"Topic: {state['topic']}\n\nResearch notes:\n{notes}")]
        if state.get("draft") and state.get("critique"):
            messages.append(HumanMessage(content=(
                f"Here is your previous draft:\n{state['draft']}\n\n"
                f"Reviewer feedback:\n{state['critique']}\n\nRewrite the report fixing these issues."
            )))
        # gpt-oss "thinks" before writing and that reasoning uses the same token budget as the report,
        # so the default budget cut long reports off mid-table. Give the writer plenty of room.
        response = invoke_plain(self.writer_llm, messages, max_tokens=WRITER_MAX_TOKENS)
        draft = _text(response)
        if (getattr(response, "response_metadata", None) or {}).get("finish_reason") == "length":
            draft = draft.rstrip() + "\n\n*(This report was shortened to fit the length limit.)*"
        return {"draft": draft}

    # ---------------- CRITIC ----------------
    def critic(self, state: ResearchState) -> dict:
        response = invoke_plain(self.writer_llm, [
            SystemMessage(content=(
                "You are a strict reviewer. Check the report against the topic: is it accurate to the "
                "notes, complete, well cited and clear? If it is good, reply with exactly APPROVED. "
                "Otherwise reply with a short bullet list of concrete fixes."
            )),
            HumanMessage(content=f"Topic: {state['topic']}\n\nReport:\n{state['draft']}"),
        ])
        return {"critique": _text(response).strip(), "revisions": state.get("revisions", 0) + 1}

    def after_critic(self, state: ResearchState) -> str:
        approved = state.get("critique", "").upper().startswith("APPROVED")
        if approved or state.get("revisions", 0) > MAX_REVISIONS:
            return "finalize"
        return "writer"

    # ---------------- FINALIZE ----------------
    def finalize(self, state: ResearchState) -> dict:
        draft = state.get("draft") or "I couldn't produce a report."
        read = [src.get("url") for f in state.get("findings", []) for src in f.get("sources", [])]
        report, _removed = verify_citations(draft, read)
        return {"messages": [AIMessage(content=report)]}
