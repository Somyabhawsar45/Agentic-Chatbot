"""Everything the UI shows about each mode, in one place."""

# internal value -> display info
MODES = {
    "Basic Chatbot": {
        "icon": "chat",
        "label": "Chat",
        "caps": [("bolt", "Fast replies"), ("psychology", "Remembers you"), ("image", "Reads your images")],
        "tagline": "Talk, write, code and brainstorm. Fast answers that remember what you tell it.",
        "starters": [
            ("school", "Explain transformers like I'm new to AI"),
            ("mail", "Write a polite email asking for a deadline extension"),
            ("code", "Why is this slow: for x in a: if x in b: ..."),
            ("psychology", "Remember that I prefer short, bullet-point answers"),
        ],
    },
    "Chatbot With Web": {
        "icon": "public",
        "label": "Web Search",
        "caps": [("public", "Live web results"), ("link", "Cited sources"), ("newspaper", "News digests")],
        "tagline": "Live answers and news from the web, with sources, powered by Tavily.",
        "starters": [
            ("newspaper", "Today's top AI news, summarized with sources"),
            ("date_range", "This week in tech: the biggest stories"),
            ("sports_motorsports", "Who won the most recent Formula 1 race?"),
            ("currency_bitcoin", "What is the price of Bitcoin right now?"),
        ],
    },
    "Chat with PDF": {
        "icon": "description",
        "label": "Ask Your Docs",
        "caps": [("description", "Page-cited answers"), ("format_quote", "Exact quoted passages"), ("lock", "Your file stays in your chat")],
        "tagline": "Upload a PDF and ask about it. Answers cite page numbers and quote the source passages.",
        # shown once a document is loaded (questions that make sense for any kind of PDF)
        "starters": [
            ("summarize", "Summarize this document in 5 bullet points"),
            ("format_list_numbered", "What are the main topics, with page numbers?"),
            ("help", "What is this document for, and who is it for?"),
            ("lightbulb", "Explain the most important part in simple words"),
        ],
        "hints": ["Summarize this document", "What does it say about pricing?", "Explain page 3 in simple words"],
        "pdf": True,
    },
    "Deep Research": {
        "icon": "travel_explore",
        "label": "Deep Research",
        "caps": [("fact_check", "You approve the plan"), ("groups", "Parallel researchers"), ("rate_review", "Critic reviews the draft")],
        "tagline": "A team of agents: a planner, parallel researchers, a writer and a critic. You approve the plan before they start.",
        "starters": [
            ("bolt", "The future of small modular nuclear reactors"),
            ("smart_toy", "State of AI agents in 2026: tools, frameworks, adoption"),
            ("battery_charging_full", "Solid-state vs LFP batteries for EVs"),
            ("payments", "How UPI changed payments in India"),
        ],
    },
}

NAV_ORDER = ["Basic Chatbot", "Chatbot With Web", "Chat with PDF", "Deep Research"]

# Modes that were removed: their old chats open in the mode that replaced them.
LEGACY_MODES = {"Netra Agent": "Basic Chatbot", "AI News": "Chatbot With Web"}

# Chat and Web Search run the tool-using agent: LangGraph memory per chat (checkpointer) + long-term memory.
AGENT_MODES = ("Basic Chatbot", "Chatbot With Web")


def current_mode(usecase: str) -> str:
    """The mode a (possibly removed) mode's chats open in now."""
    return LEGACY_MODES.get(usecase, usecase)


def mode(usecase: str) -> dict:
    return MODES.get(current_mode(usecase), {"icon": "chat", "label": usecase, "tagline": "", "starters": [], "caps": []})


def hints(usecase: str) -> list:
    """Example questions the empty message box types out for this mode."""
    info = mode(usecase)
    return info.get("hints") or [prompt for _, prompt in info.get("starters", [])]
