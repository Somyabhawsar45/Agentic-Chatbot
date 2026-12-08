from langchain_core.messages import AIMessage, HumanMessage
from langgraph.types import Command

from src.langgraphagenticai.graph.graph_builder import GraphBuilder
from src.langgraphagenticai.nodes import research_nodes
from src.langgraphagenticai.nodes.research_nodes import parse_questions


class FakeTavilyClient:
    def __init__(self, api_key=None):
        pass

    def search(self, query, **kwargs):
        return {"results": [{"title": f"About {query}", "content": "facts", "url": f"https://src/{len(query)}"}]}


def _responder(critic_reply):
    def respond(messages, bound):
        system = messages[0].content
        if "research planner" in system:
            return AIMessage(content="1. history of topic\n2. latest news on topic\n- key numbers for topic")
        if "research assistant" in system:
            return AIMessage(content="- a fact (https://src/1)")
        if "report writer" in system:
            return AIMessage(content="# Report\nSummary...")
        if "strict reviewer" in system:
            return AIMessage(content=critic_reply)
        raise AssertionError(f"unexpected prompt: {system[:40]}")
    return respond


def _run(fake_llm_factory, monkeypatch, critic_reply, edited_plan=None):
    """Start research, check it pauses for human review, then resume with the (edited) plan."""
    monkeypatch.setattr(research_nodes, "TavilyClient", FakeTavilyClient)
    llm = fake_llm_factory(_responder(critic_reply))
    graph = GraphBuilder(llm, tavily_api_key="test-key").setup_graph("Deep Research")
    config = {"configurable": {"thread_id": "research-test"}}

    graph.invoke({"messages": [HumanMessage(content="Small modular reactors")]}, config)
    snapshot = graph.get_state(config)
    assert snapshot.next == ("human_review",)            # paused: waiting for the user
    assert len(snapshot.values["plan"]) == 3
    assert not any("research assistant" in msgs[0].content for msgs, _ in llm.calls)  # nobody researched yet

    plan = edited_plan if edited_plan is not None else snapshot.values["plan"]
    result = graph.invoke(Command(resume={"plan": plan}), config)
    writer_calls = sum(1 for msgs, _ in llm.calls if "report writer" in msgs[0].content)
    return result, writer_calls


def test_parse_questions_strips_numbering():
    assert parse_questions("1. alpha beta\n- gamma delta\n\n• epsilon zeta") == [
        "alpha beta", "gamma delta", "epsilon zeta"]


def test_parallel_researchers_then_approved_report(fake_llm_factory, monkeypatch):
    result, writer_calls = _run(fake_llm_factory, monkeypatch, "APPROVED")
    assert len(result["findings"]) == 3            # one per parallel researcher, merged
    assert result["messages"][-1].content.startswith("# Report")
    assert writer_calls == 1


def test_user_can_edit_the_plan(fake_llm_factory, monkeypatch):
    result, _ = _run(fake_llm_factory, monkeypatch, "APPROVED",
                     edited_plan=["my own question one", "my own question two"])
    assert result["plan"] == ["my own question one", "my own question two"]
    assert sorted(f["query"] for f in result["findings"]) == ["my own question one", "my own question two"]


def test_critic_triggers_at_most_one_revision(fake_llm_factory, monkeypatch):
    result, writer_calls = _run(fake_llm_factory, monkeypatch, "- add more numbers")
    assert writer_calls == 2                        # draft + one revision, then finalize
    assert result["messages"][-1].content.startswith("# Report")


def test_writer_gets_a_big_token_budget_and_flags_a_cut_off_report():
    from langchain_core.messages import AIMessage
    from src.langgraphagenticai.nodes.research_nodes import ResearchTeam, WRITER_MAX_TOKENS

    class Recorder:
        def __init__(self, finish):
            self.kwargs, self.finish = None, finish

        def invoke(self, messages, **kwargs):
            self.kwargs = kwargs
            return AIMessage(content="# Report\n| a | b |", response_metadata={"finish_reason": self.finish})

    llm = Recorder("stop")
    nodes = ResearchTeam(llm)
    out = nodes.writer({"topic": "t", "findings": []})
    assert llm.kwargs == {"max_tokens": WRITER_MAX_TOKENS} and WRITER_MAX_TOKENS >= 8000
    assert "shortened" not in out["draft"]
    cut = ResearchTeam(Recorder("length")).writer({"topic": "t", "findings": []})
    assert cut["draft"].endswith("*(This report was shortened to fit the length limit.)*")


# ---------------- citation check ----------------
from src.langgraphagenticai.nodes.research_nodes import normalize_url, verify_citations  # noqa: E402

READ = ["https://www.reuters.com/markets/ev-sales-2025/", "https://iea.org/reports/global-ev-outlook"]


def test_normalize_url_ignores_scheme_www_fragment_and_trailing_slash():
    assert normalize_url("https://www.Reuters.com/a/#top") == normalize_url("http://reuters.com/a") == "reuters.com/a"


def test_links_to_pages_the_researchers_read_are_kept():
    report = "Sales grew 25% ([Reuters](https://reuters.com/markets/ev-sales-2025)). See https://iea.org/reports/global-ev-outlook."
    clean, removed = verify_citations(report, READ)
    assert clean == report and removed == 0


def test_made_up_links_are_removed_but_their_text_stays():
    report = "Prices fell ([Bloomberg](https://bloomberg.com/made-up-story)) and https://fake.example/x said so."
    clean, removed = verify_citations(report, READ)
    assert removed == 2
    assert "bloomberg.com" not in clean and "fake.example" not in clean
    assert "Prices fell (Bloomberg)" in clean


def test_source_list_entries_left_without_a_link_are_dropped():
    report = "\n".join([
        "## Summary", "- Point one", "",
        "## Sources",
        "- [Reuters](https://www.reuters.com/markets/ev-sales-2025/)",
        "- [Invented](https://invented.example/page)",
        "1. Another invented one https://nowhere.example",
    ])
    clean, removed = verify_citations(report, READ)
    assert removed == 2
    assert "- Point one" in clean                      # lists outside Sources are untouched
    assert "Reuters" in clean and "Invented" not in clean and "Another invented" not in clean


def test_finalize_checks_links_against_the_findings():
    from src.langgraphagenticai.nodes.research_nodes import ResearchTeam
    team = ResearchTeam.__new__(ResearchTeam)
    state = {
        "draft": "Fact ([A](https://a.org/1)) and ([B](https://b.org/2)).",
        "findings": [{"query": "q", "notes": "n", "sources": [{"url": "https://a.org/1"}]}],
    }
    message = team.finalize(state)["messages"][0]
    assert "https://a.org/1" in message.content and "b.org" not in message.content
