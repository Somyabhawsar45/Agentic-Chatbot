"""
Web Search evaluation: questions with one settled answer (winners of finished events and so on)
run through the app's real Web Search agent (the same LangGraph agent, prompt and search tool).

Each answer is scored on:
  * correct       - contains every expected fact
  * searched      - the agent actually searched instead of answering from memory
  * cited         - shows at least one source
  * two_sources   - shows two or more different sites (a cross-checked answer)
  * clean_sources - shows no social or user-posted site (Instagram, Facebook, Quora, ...)

"Shown" means what a visitor sees: the source pills under the answer (every web result the agent
read this turn, as the app draws them) plus any links written in the answer itself.
"""
import json
import re
import time
from pathlib import Path

from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

from evals import metrics
from src.langgraphagenticai.tools.web_sources import domain_of, is_low_quality

DATA_DIR = Path(__file__).parent / "data"
_URL = re.compile(r"https?://[^\s)\]>\"']+")


def load_cases(path: Path = DATA_DIR / "web_golden.jsonl") -> list:
    return [json.loads(line) for line in Path(path).read_text(encoding="utf-8").splitlines() if line.strip()]


def build_agent(llm, tavily_api_key):
    """The Web Search mode's graph, compiled without a checkpointer (each question stands alone)."""
    from src.langgraphagenticai.graph.graph_builder import GraphBuilder
    builder = GraphBuilder(llm, tavily_api_key=tavily_api_key)
    builder.netra_agent_build_graph(web=True, pdf=False)
    return builder.graph_builder.compile()


def cited_sites(answer: str) -> list:
    """Different sites linked in the answer, in order of first appearance."""
    sites = []
    for url in _URL.findall(answer or ""):
        site = domain_of(url.rstrip(".,;"))
        if site and site not in sites:
            sites.append(site)
    return sites


def result_sites(messages: list) -> list:
    """Different sites among the web results the agent read (the app shows them as source pills)."""
    sites = []
    for m in messages:
        if not isinstance(m, ToolMessage):
            continue
        try:
            data = json.loads(m.content) if isinstance(m.content, str) else m.content
        except ValueError:
            continue
        for r in (data or {}).get("results", []) if isinstance(data, dict) else []:
            site = domain_of(r.get("url", ""))
            if site and site not in sites:
                sites.append(site)
    return sites


def score(case: dict, answer: str, searches: int, shown_sites: list | tuple = ()) -> dict:
    sites = list(shown_sites) + [s for s in cited_sites(answer) if s not in shown_sites]
    return {
        "correct": metrics.all_facts_present(answer, case["expected_facts"]),
        "searched": searches > 0,
        "searches": searches,
        "cited": bool(sites),
        "two_sources": len(sites) >= 2,
        "clean_sources": not any(is_low_quality("https://" + s) for s in sites),
        "sites": sites,
    }


def run_case(case: dict, agent) -> dict:
    result = {"id": case["id"], "question": case["question"]}
    started = time.perf_counter()
    try:
        state = agent.invoke(
            {"messages": [HumanMessage(content=case["question"])]},
            config={"configurable": {"conversation_id": None, "user_id": None}, "recursion_limit": 12},
        )
    except Exception as e:   # one failed question shouldn't hide the rest
        result.update(error=f"{type(e).__name__}: {e}"[:300], latency_s=round(time.perf_counter() - started, 2))
        return result
    result["latency_s"] = round(time.perf_counter() - started, 2)
    messages = state["messages"]
    answer = str(messages[-1].content)
    searches = sum(len(m.tool_calls) for m in messages if isinstance(m, AIMessage) and getattr(m, "tool_calls", None))
    result["answer"] = answer
    result.update(score(case, answer, searches, result_sites(messages)))
    return result


def aggregate(results: list) -> dict:
    ok = [r for r in results if not r.get("error")]

    def rate(key):
        return sum(1 for r in ok if r.get(key)) / len(ok) if ok else None

    latencies = [r["latency_s"] for r in ok]
    return {
        "questions": len(results),
        "errors": len(results) - len(ok),
        "web_accuracy": rate("correct"),
        "search_rate": rate("searched"),
        "avg_searches": sum(r.get("searches", 0) for r in ok) / len(ok) if ok else None,
        "web_citation_rate": rate("cited"),
        "two_source_rate": rate("two_sources"),
        "clean_source_rate": rate("clean_sources"),
        "avg_latency_s": sum(latencies) / len(latencies) if latencies else None,
    }


def run_eval(llm, tavily_api_key, cases: list, on_case=None, pause_s: float = 0.0) -> dict:
    agent = build_agent(llm, tavily_api_key)
    results = []
    for case in cases:
        result = run_case(case, agent)
        results.append(result)
        if on_case:
            on_case(result)
        if pause_s:
            time.sleep(pause_s)
    return {"summary": aggregate(results), "results": results}


def to_markdown(summary: dict, results: list, meta: dict, failures: list | None = None) -> str:
    def pct(v):
        return "n/a" if v is None else f"{v * 100:.0f}%"

    lines = ["# Netra Web Search evaluation", "",
             " · ".join(f"**{k}:** {v}" for k, v in meta.items() if v not in (None, "")), "",
             f"{summary['questions']} questions with one settled answer, run through the real Web Search agent.", "",
             "| Metric | Score | Meaning |", "|---|---|---|",
             f"| Accuracy | **{pct(summary['web_accuracy'])}** | answer contains the right fact |",
             f"| Searched | **{pct(summary['search_rate'])}** | looked it up instead of answering from memory |",
             f"| Sources shown | **{pct(summary['web_citation_rate'])}** | at least one source under the answer |",
             f"| Two sources | **{pct(summary['two_source_rate'])}** | two or more different sites |",
             f"| Clean sources | **{pct(summary['clean_source_rate'])}** | no social or user-posted sites |"]
    if summary.get("avg_searches") is not None:
        lines.append(f"| Searches | **{summary['avg_searches']:.1f}** avg | web searches per question |")
    if summary.get("avg_latency_s") is not None:
        lines.append(f"| Latency | **{summary['avg_latency_s']:.1f}s** avg | per question |")
    if summary.get("errors"):
        lines.append(f"| Errors | **{summary['errors']}** | questions that raised an exception |")
    if failures is not None:
        lines += ["", "## Thresholds", ""]
        lines += [f"- ❌ {f}" for f in failures] if failures else ["- ✅ all metrics meet their minimum"]
    lines += ["", "## Per question", "", "| ID | Question | Correct | Sources | Time |", "|---|---|---|---|---|"]
    for r in results:
        if r.get("error"):
            lines.append(f"| {r['id']} | {r['question']} | error | {r['error'][:60]} | |")
            continue
        lines.append(f"| {r['id']} | {r['question']} | {'✅' if r['correct'] else '❌'} | "
                     f"{', '.join(r['sites']) or '—'} | {r['latency_s']:.1f}s |")
    return "\n".join(lines) + "\n"
