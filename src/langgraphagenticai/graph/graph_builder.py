from langgraph.graph import StateGraph
from src.langgraphagenticai.state.state import State
from langgraph.graph import START,END
from src.langgraphagenticai.tools.search_tool import get_tools,create_tool_node
from langgraph.prebuilt import tools_condition


class GraphBuilder:
    def __init__(self, model, tavily_api_key=None, writer_model=None):
        self.llm=model
        self.tavily_api_key = tavily_api_key
        self.writer_llm = writer_model or model   # Deep Research's writer and critic (a bigger model)
        self.graph_builder=StateGraph(State)
        self.checkpointer = None  # Chat, Web Search and Deep Research use LangGraph memory

    def netra_agent_build_graph(self, web: bool = True, pdf: bool = True):
        """
        The unified Netra Agent (ReAct loop with long-term memory):

            START -> agent --(tool calls?)--> tools -> agent -> ... -> END

        The agent LLM decides on every turn whether to answer directly, search
        the web, search the PDF attached to the conversation, or save a fact to
        the user's long-term memory.

        Two kinds of memory:
          * short-term: the checkpointer stores each conversation (thread_id)
          * long-term:  `save_memory` stores user facts shared by ALL conversations
        """
        from src.langgraphagenticai.nodes.netra_agent_node import NetraAgentNode
        from src.langgraphagenticai.tools.pdf_tool import search_pdf
        from src.langgraphagenticai.tools.memory_tool import save_memory
        from src.langgraphagenticai.memory.checkpointer import get_checkpointer

        web_tools = get_tools(self.tavily_api_key) if (web and self.tavily_api_key) else []
        pdf_tools = [search_pdf] if pdf else []
        memory_tools = [save_memory]

        agent = NetraAgentNode(self.llm, web_tools=web_tools, pdf_tools=pdf_tools, memory_tools=memory_tools)

        self.graph_builder.add_node("agent", agent.process)
        self.graph_builder.add_node("tools", create_tool_node(web_tools + pdf_tools + memory_tools))
        self.graph_builder.add_edge(START, "agent")
        self.graph_builder.add_conditional_edges("agent", tools_condition)
        self.graph_builder.add_edge("tools", "agent")

        self.checkpointer = get_checkpointer()

    def pdf_rag_build_graph(self, conversation_id):
        """
        Builds a graph for PDF-based RAG question answering.
        """
        from src.langgraphagenticai.nodes.pdf_rag_node import PdfRagNode
        pdf_rag_node = PdfRagNode(self.llm, conversation_id)

        self.graph_builder.add_node("pdf_rag", pdf_rag_node.process)
        self.graph_builder.add_edge(START, "pdf_rag")
        self.graph_builder.add_edge("pdf_rag", END)


    def deep_research_build_graph(self):
        """
        Multi-agent Deep Research with a human in the loop:

            planner -> human_review (interrupt: user edits/approves the plan)
                    -> researcher x N (parallel, Send API) -> writer <-> critic -> finalize

        Researchers' findings are merged by the `operator.add` reducer in ResearchState.
        `interrupt` needs a checkpointer to pause and later resume the run.
        """
        from src.langgraphagenticai.state.state import ResearchState
        from src.langgraphagenticai.nodes.research_nodes import ResearchTeam
        from src.langgraphagenticai.memory.checkpointer import get_checkpointer

        team = ResearchTeam(self.llm, self.tavily_api_key, writer_llm=self.writer_llm)
        self.graph_builder = StateGraph(ResearchState)

        self.graph_builder.add_node("planner", team.planner)
        self.graph_builder.add_node("human_review", team.human_review)
        self.graph_builder.add_node("researcher", team.researcher)
        self.graph_builder.add_node("writer", team.writer)
        self.graph_builder.add_node("critic", team.critic)
        self.graph_builder.add_node("finalize", team.finalize)

        self.graph_builder.add_edge(START, "planner")
        self.graph_builder.add_edge("planner", "human_review")
        self.graph_builder.add_conditional_edges("human_review", team.dispatch, ["researcher"])
        self.graph_builder.add_edge("researcher", "writer")
        self.graph_builder.add_edge("writer", "critic")
        self.graph_builder.add_conditional_edges("critic", team.after_critic, ["writer", "finalize"])
        self.graph_builder.add_edge("finalize", END)

        self.checkpointer = get_checkpointer()

    def setup_graph(self, usecase: str, conversation_id=None):
        """
        Sets up the graph for the selected use case.
        """
        if usecase == "Netra Agent":        # removed from the UI; kept for old callers
            self.netra_agent_build_graph()
        if usecase == "Deep Research":
            self.deep_research_build_graph()
        if usecase == "Basic Chatbot":
            # Chat: the agent with long-term memory, no web and no PDF tools (fast)
            self.netra_agent_build_graph(web=False, pdf=False)
        if usecase == "Chatbot With Web":
            # Web Search: the agent with Tavily search and long-term memory
            self.netra_agent_build_graph(web=True, pdf=False)
        if usecase == "Chat with PDF":
            self.pdf_rag_build_graph(conversation_id)

        return self.graph_builder.compile(checkpointer=self.checkpointer)
