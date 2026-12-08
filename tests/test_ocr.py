"""Scanned PDFs: image-only pages are read by the vision model (faked here: no API calls)."""
from langchain_core.messages import AIMessage
from PIL import Image, ImageDraw
from pypdf import PdfReader

from src.langgraphagenticai.rag import ocr, pdf_rag_utils


class FakeVision:
    """Answers every page with a fixed transcription and records how many pages it saw."""

    def __init__(self, text="Fleet size: 1,875 trucks. COO: Meera Iyer."):
        self.text, self.calls = text, 0

    def invoke(self, messages):
        self.calls += 1
        content = messages[0].content
        assert content[1]["image_url"]["url"].startswith("data:image/jpeg;base64,")
        return AIMessage(content=self.text)


def scanned_pdf(tmp_path, pages=2):
    images = []
    for i in range(pages):
        im = Image.new("RGB", (600, 800), "white")
        ImageDraw.Draw(im).text((40, 40), f"page {i + 1}", fill="black")
        images.append(im)
    path = tmp_path / "scan.pdf"
    path.write_bytes(ocr.image_to_pdf_bytes(images))
    return str(path)


def test_scanned_pages_have_no_text_layer(tmp_path):
    assert pdf_rag_utils.extract_pages(scanned_pdf(tmp_path)) == ["", ""]


def test_scanned_pages_are_read_by_the_vision_model(tmp_path, monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "k")
    path = scanned_pdf(tmp_path)
    texts = ["", ""]
    fake = FakeVision()
    assert ocr.fill_scanned_pages(PdfReader(path), texts, llm=fake) == 2
    assert fake.calls == 2 and texts[0].startswith("Fleet size")


def test_ocr_reads_at_most_the_page_limit(tmp_path, monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "k")
    monkeypatch.setenv("OCR_MAX_PAGES", "2")
    path = scanned_pdf(tmp_path, pages=3)
    texts = ["", "", ""]
    assert ocr.fill_scanned_pages(PdfReader(path), texts, llm=FakeVision()) == 2
    assert texts[2] == ""


def test_pages_with_text_are_left_alone(tmp_path, monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "k")
    path = scanned_pdf(tmp_path)
    texts = ["This page already has plenty of real text in it.", ""]
    fake = FakeVision()
    ocr.fill_scanned_pages(PdfReader(path), texts, llm=fake)
    assert fake.calls == 1 and texts[0].startswith("This page already")


def test_a_failing_page_does_not_sink_the_document(tmp_path, monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "k")

    class Flaky(FakeVision):
        def invoke(self, messages):
            self.calls += 1
            if self.calls == 1:
                raise RuntimeError("model busy")
            return AIMessage(content="second page text")

    texts = ["", ""]
    assert ocr.fill_scanned_pages(PdfReader(scanned_pdf(tmp_path)), texts, llm=Flaky()) == 1
    assert "second page text" in texts


def test_ocr_can_be_turned_off(tmp_path, monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "k")
    monkeypatch.setenv("OCR_ENABLED", "false")
    fake = FakeVision()
    assert ocr.fill_scanned_pages(PdfReader(scanned_pdf(tmp_path)), ["", ""], llm=fake) == 0
    assert fake.calls == 0


def test_indexing_a_scanned_pdf_end_to_end(tmp_path, monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "k")
    fake = FakeVision()
    import src.langgraphagenticai.vision as vision
    monkeypatch.setattr(vision, "vision_llm", lambda key: fake)

    from langchain_core.embeddings import Embeddings

    class TinyEmbeddings(Embeddings):
        def embed_documents(self, texts):
            return [[float(len(t)), 1.0] for t in texts]

        def embed_query(self, text):
            return [float(len(text)), 1.0]

    monkeypatch.setattr(pdf_rag_utils, "get_embeddings", lambda: TinyEmbeddings())
    chunks = pdf_rag_utils.build_index(scanned_pdf(tmp_path), 7, filename="scan.pdf")
    assert chunks == 2 and fake.calls == 2
    assert "Meera Iyer" in pdf_rag_utils.retrieve(7, "Who is the COO?", k=1)[0]["text"]
