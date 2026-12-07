"""The four modes: Chat, Web Search, Ask Your Docs, Deep Research (Netra Agent and News were folded in)."""
from langchain_core.messages import AIMessage, HumanMessage

from src.langgraphagenticai.graph.graph_builder import GraphBuilder
from src.langgraphagenticai.memory.checkpointer import agent_config
from src.langgraphagenticai.nodes.research_nodes import ResearchTeam
from src.langgraphagenticai.ui.streamlitui.modes import (AGENT_MODES, MODES, NAV_ORDER, current_mode, mode)


def test_sidebar_has_four_modes_with_new_names():
    assert NAV_ORDER[:4] == ["Basic Chatbot", "Chatbot With Web", "Chat with PDF", "Deep Research"]
    assert [mode(u)["label"] for u in NAV_ORDER[:4]] == ["Chat", "Web Search", "Ask Your Docs", "Deep Research"]
    # "Browse for me" is a fifth mode only where BROWSER_AGENT=1 (see test_browser_agent.py)
    assert set(MODES) == set(NAV_ORDER) | {"Browser Agent"}


def test_removed_modes_open_in_their_replacement():
    assert current_mode("Netra Agent") == "Basic Chatbot"
    assert current_mode("AI News") == "Chatbot With Web"
    assert current_mode("Deep Research") == "Deep Research"
    assert mode("AI News")["label"] == "Web Search"


def test_web_search_suggests_news():
    prompts = [p for _, p in mode("Chatbot With Web")["starters"]]
    assert any("news" in p.lower() for p in prompts)


def _tool_names(bound):
    return sorted(t if isinstance(t, str) else (getattr(t, "name", None) or t.get("name")) for t in (bound or {}).get("tools", []))


def test_chat_remembers_and_can_save_memory_but_has_no_web_or_pdf(fake_llm_factory):
    assert "Basic Chatbot" in AGENT_MODES
    llm = fake_llm_factory(lambda messages, bound: AIMessage(content="hi"))
    graph = GraphBuilder(llm, tavily_api_key="tvly-x").setup_graph("Basic Chatbot")
    config = agent_config(7, user_id=1)
    graph.invoke({"messages": [HumanMessage(content="My name is Somya")]}, config)
    graph.invoke({"messages": [HumanMessage(content="What is my name?")]}, config)

    messages, bound = llm.calls[-1]
    assert "My name is Somya" in [m.content for m in messages]   # short-term memory (checkpointer)
    assert _tool_names(bound) == ["save_memory"]                  # long-term memory, no web, no PDF
    assert "Web Search" in messages[0].content                    # points to Web Search for live facts


def test_web_search_has_search_and_memory(fake_llm_factory):
    llm = fake_llm_factory(lambda messages, bound: AIMessage(content="ok"))
    graph = GraphBuilder(llm, tavily_api_key="tvly-x").setup_graph("Chatbot With Web")
    graph.invoke({"messages": [HumanMessage(content="news?")]}, agent_config(8, user_id=1))
    names = _tool_names(llm.calls[-1][1])
    assert "save_memory" in names and "search_pdf" not in names and len(names) == 2


def test_research_writer_and_critic_use_the_writer_model():
    class Recorder:
        def __init__(self, name):
            self.name, self.used = name, 0

        def invoke(self, messages, **kwargs):
            self.used += 1
            return AIMessage(content="APPROVED\n# Report")

    fast, big = Recorder("fast"), Recorder("big")
    team = ResearchTeam(fast, writer_llm=big)
    team.writer({"topic": "t", "findings": []})
    team.critic({"topic": "t", "draft": "# Report", "findings": []})
    assert big.used == 2 and fast.used == 0
