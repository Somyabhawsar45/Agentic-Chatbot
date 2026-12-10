from datetime import date

from langchain_core.messages import SystemMessage, trim_messages
from langchain_core.runnables import RunnableConfig

from src.langgraphagenticai.identity import IDENTITY_RULE
from src.langgraphagenticai.database import db_utils
from src.langgraphagenticai.rag import pdf_rag_utils
from src.langgraphagenticai.state.state import State
from src.langgraphagenticai.nodes.tool_limits import answer_without_tools, tools_exhausted

SYSTEM_PROMPT = """You are Netra, an agentic AI assistant. Today's date is {today}.

What you know about this user (long-term memory, from earlier conversations):
{memories}

You decide for yourself how to answer each message:
{tool_guide}
- Otherwise (greetings, general knowledge, writing, coding, maths) answer directly without tools.

Rules:
- Use the conversation history and the long-term memory; personalise answers when relevant.
- When you use web results, cite them as markdown links.
- When you use the PDF, cite the page for each fact like this: (p. 4).
- Be helpful and concise."""
SYSTEM_PROMPT += IDENTITY_RULE.replace("{", "{{").replace("}", "}}")

WEB_GUIDE = (
    "- Use `tavily_search` for current events, recent facts or prices. Write the query with concrete "
    "terms (the event's full name, \"final\", \"winner\"). For \"latest\" or \"most recent\", never put a year "
    "from memory in the query (newer events may exist): use \"latest\" or the current year from today's date, "
    "and go by the newest dates in the results. "
    "One search is usually enough; then answer from the results instead of searching again. "
    "If the results miss the question (only previews, upcoming events or betting pages), search once "
    "more with a sharper query. "
    "A follow-up about something the earlier results didn't cover (another coin, team, company or "
    "date) needs its own search: never guess a live number or reuse a time from earlier results.\n"
    "- Answer from what the results say, not from memory. One search already returns several sites: "
    "confirm key facts (winners, numbers, dates) across them instead of searching again, and check who "
    "won vs lost and which year a page is about. If sources "
    "disagree, say so in one line (\"Sources differ: A says X, B says Y\"). If several events fit the "
    "question (men's and women's, ODI and T20), answer the main one and name the other in one line. "
    "If the results still don't answer it, say what they do show instead of guessing."
)
NO_WEB_GUIDE = (
    "- You can't browse the web here. For live facts (news, prices, scores, anything after your "
    "training), give what you know, say it may be out of date, and suggest the **Web Search** mode.\n"
    "- For specific facts (who won, scores, figures, dates, names), only state what you are sure of. "
    "If you are not certain, say so plainly and suggest **Web Search** instead of guessing."
)
PDF_GUIDE = (
    "- A document is attached to this conversation{name}. For any question that could be about it, "
    "including the company, people or figures it describes, call `search_pdf` FIRST and answer from it. "
    "Only search the web if the document doesn't cover the question, and say so."
)


def pdf_guide(filename) -> str:
    return PDF_GUIDE.format(name=f': "{filename}"' if filename else "")
MEMORY_GUIDE = (
    "- When the user shares a lasting personal fact or preference (name, role, goals, how they like "
    "answers) or asks you to remember something, call `save_memory` once with ALL the new facts from "
    "that message in one sentence (name, studies, job or company, skills, goals: not just the first one), "
    "then reply normally. Don't save facts that are already in your long-term memory."
)

# How many recent messages the LLM sees. The checkpointer keeps the full history;
# trimming keeps long conversations inside the model's context window.
MAX_HISTORY_MESSAGES = 24


def format_memories(memories: list) -> str:
    if not memories:
        return "- (nothing yet)"
    return "\n".join(f"- {m['content']}" for m in memories)


class NetraAgentNode:
    """
    The 'brain' of the Netra Agent: one LLM that routes between tools itself.
    Tools offered on each turn depend on what's available (web key, attached PDF,
    signed-in user for long-term memory).
    """

    def __init__(self, llm, web_tools: list, pdf_tools: list, memory_tools: list | None = None):
        self.llm = llm
        self.web_tools = web_tools
        self.pdf_tools = pdf_tools
        self.memory_tools = memory_tools or []

    def process(self, state: State, config: RunnableConfig) -> dict:
        configurable = config.get("configurable", {})
        conversation_id = configurable.get("conversation_id")
        user_id = configurable.get("user_id")
        has_pdf = bool(self.pdf_tools) and pdf_rag_utils.has_index(conversation_id)
        has_user = user_id is not None

        tools = (
            list(self.web_tools)
            + (list(self.pdf_tools) if has_pdf else [])
            + (list(self.memory_tools) if has_user else [])
        )
        guides = (
            ([WEB_GUIDE] if self.web_tools else [NO_WEB_GUIDE])
            + ([pdf_guide(db_utils.get_pdf_filename(conversation_id))] if has_pdf else [])
            + ([MEMORY_GUIDE] if has_user and self.memory_tools else [])
        )

        system = SystemMessage(content=SYSTEM_PROMPT.format(
            today=date.today().isoformat(),
            memories=format_memories(db_utils.get_memories(user_id)) if has_user else "- (not signed in)",
            tool_guide="\n".join(guides) or "- No tools are available right now.",
        ))

        history = trim_messages(
            state["messages"],
            strategy="last",
            token_counter=len,          # count messages, not tokens
            max_tokens=MAX_HISTORY_MESSAGES,
            start_on="human",           # never start mid tool-call
        )

        if tools and tools_exhausted(state["messages"]):
            # enough tool use for this question: answer from a plain-text copy of the
            # conversation with no tools declared (nothing left to call, nothing to reject)
            response = answer_without_tools(self.llm, [system] + history)
        else:
            llm = self.llm.bind_tools(tools) if tools else self.llm
            try:
                response = llm.invoke([system] + history)
            except Exception as e:
                if not is_bad_tool_call(e):
                    raise
                # gpt-oss sometimes sends a malformed tool call (e.g. a search with no query) and Groq
                # rejects the whole request. Try once more; if it happens again, answer without tools.
                try:
                    response = llm.invoke([system] + history)
                except Exception as again:
                    if not is_bad_tool_call(again):
                        raise
                    response = answer_without_tools(self.llm, [system] + history)
        if is_empty_answer(response):
            # gpt-oss now and then ends a turn with no text and no tool call (all its tokens went to
            # reasoning). Ask once more for a plain answer instead of showing an empty reply.
            response = answer_without_tools(self.llm, [system] + history)
        return {"messages": [response]}


def is_bad_tool_call(error: Exception) -> bool:
    """Groq's rejection of a malformed tool call from the model (not a network or rate-limit error)."""
    text = str(error).lower()
    return "tool call validation failed" in text or "tool_use_failed" in text or "failed to call a function" in text


def is_empty_answer(response) -> bool:
    """A reply with no tool call and no visible text."""
    if getattr(response, "tool_calls", None):
        return False
    content = getattr(response, "content", "")
    return not (content.strip() if isinstance(content, str) else content)
