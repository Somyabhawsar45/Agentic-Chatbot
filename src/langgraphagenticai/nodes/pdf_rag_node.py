import re

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage

from src.langgraphagenticai.identity import IDENTITY_RULE
from src.langgraphagenticai.state.state import State
from src.langgraphagenticai.rag import pdf_rag_utils

PASSAGES_PER_QUESTION = 6

# Questions about the document as a whole: answered from its beginning and end plus the closest passages,
# not just from a few passages that share words with the question.
WHOLE_DOCUMENT = re.compile(
    r"\b(summar\w*|overview|conclu\w*|key (points?|findings?|takeaways?|ideas?)|main (points?|topics?|ideas?|findings?)"
    r"|tl;?dr|gist|outline|abstract|what('s| is) (this|the) (document|doc|pdf|file|report|paper|book)"
    r"|what is (it|this) about|(document|pdf|file|report|paper|book) about)\b",
    re.IGNORECASE,
)

SYSTEM_PROMPT = """You are Netra, a helpful assistant answering questions about an uploaded document{name}.
Answer from the passages below and nothing else.
- Cite the page for each fact like this: (p. 4), using only the page numbers in the [Page N] labels
  (never a section, table or figure number).
- If the user asks for something the document doesn't have under that name (for example "the
  conclusion" of a manual with no conclusion section), say so in one short sentence, then give the
  closest useful answer from the passages (for example what the document covers and how it ends).
- Only say you can't answer when the passages really have nothing relevant, and suggest a more
  specific question.
- Be clear and well organised; use short bullet points for summaries.
{identity}

Passages from the document:
{context}"""

REWRITE_PROMPT = (
    "Rewrite the user's last question as one standalone search query for the document, using the "
    "conversation to fill in what 'it', 'that' or 'more' refers to. Reply with the query only."
)


def is_whole_document_question(question: str) -> bool:
    return bool(WHOLE_DOCUMENT.search(question or ""))


class PdfRagNode:
    """
    Retrieval-Augmented Generation node for PDF Q&A with multi-turn memory.
    Answers cite page numbers, and the retrieved passages are returned as
    `citations` so the UI can show the exact quotes under the answer.
    """
    def __init__(self, model, conversation_id):
        self.llm = model
        self.conversation_id = conversation_id

    def _search_query(self, question: str, history: list) -> str:
        """A follow-up ("and the second one?") becomes a full query; a first question is used as is."""
        if not history:
            return question
        recent = "\n".join(
            f"{'User' if isinstance(m, HumanMessage) else 'Assistant'}: {str(m.content)[:400]}"
            for m in history[-4:]
        )
        try:
            # "nostream": this helper call must not show up as the answer being typed
            response = self.llm.with_config(tags=["nostream"]).invoke([
                SystemMessage(content=REWRITE_PROMPT),
                HumanMessage(content=f"Conversation:\n{recent}\n\nLast question: {question}"),
            ])
            query = str(getattr(response, "content", "") or "").strip().strip('"')
            return query[:300] or question
        except Exception:
            return question

    def process(self, state: State) -> dict:
        last_message = state["messages"][-1]
        question = last_message.content if hasattr(last_message, "content") else str(last_message)
        history = list(state["messages"][:-1])

        query = self._search_query(question, history)
        passages = pdf_rag_utils.retrieve(self.conversation_id, query, k=PASSAGES_PER_QUESTION)
        if is_whole_document_question(question):
            passages = pdf_rag_utils.merge_passages(pdf_rag_utils.document_passages(self.conversation_id), passages)
        context = pdf_rag_utils.format_passages(passages) if passages else "No passages found in the document."

        filename = None
        try:
            from src.langgraphagenticai.database import db_utils
            filename = db_utils.get_pdf_filename(self.conversation_id)
        except Exception:
            pass

        messages: list[BaseMessage] = [SystemMessage(content=SYSTEM_PROMPT.format(
            name=f' ("{filename}")' if filename else "", context=context, identity=IDENTITY_RULE.strip()))]
        messages.extend(history)
        messages.append(HumanMessage(content=question))

        response = self.llm.invoke(messages)

        return {
            "messages": [AIMessage(content=response.content)],
            "context": context,
            "citations": passages,
        }
