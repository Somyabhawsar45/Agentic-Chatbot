"""
Reading scanned PDFs: pages that are pictures of text (no text layer) are read by a Groq vision model.

A scanned PDF stores each page as an image. pypdf pulls that image out, it is shrunk like any
attached picture, and the vision model writes out the page's text (tables as rows). Several pages
are read at once. No OCR library or system package is needed, so it also works on Streamlit Cloud.

    OCR_MAX_PAGES  most scanned pages read per PDF (default 20); later scanned pages are skipped
    OCR_ENABLED    "false" turns it off (scanned PDFs then get the usual "no text" message)
"""
import io
import logging
import os
import time
from concurrent.futures import ThreadPoolExecutor

logger = logging.getLogger(__name__)

MIN_PAGE_CHARS = 25      # a page with less text than this is treated as scanned
PARALLEL_PAGES = 4
RETRY_PAUSE_S = 3.0     # wait before the second try of pages that failed
OCR_PROMPT = (
    "This is one page of a scanned document. Write out ALL of its text exactly as printed, in reading "
    "order. Keep headings, numbers and units exactly. Write each table row on its own line with cells "
    "separated by ' | '. Do not describe the page, summarise or add anything: reply with the text only. "
    "If the page has no text, reply with nothing."
)


def enabled() -> bool:
    return os.getenv("OCR_ENABLED", "true").strip().lower() not in ("0", "false", "no", "off") \
        and bool(os.getenv("GROQ_API_KEY"))


def max_pages() -> int:
    try:
        return max(1, int(os.getenv("OCR_MAX_PAGES", "20")))
    except ValueError:
        return 20


def needs_ocr(text: str) -> bool:
    return len((text or "").strip()) < MIN_PAGE_CHARS


def page_image(page):
    """The biggest picture on a PDF page (a scan is one full-page image), or None."""
    best, best_area = None, 0
    try:
        for image in page.images:
            im = image.image
            area = im.width * im.height
            if area > best_area:
                best, best_area = im, area
    except Exception:          # an image format pypdf/Pillow can't decode
        return best
    return best


def _image_uri(im) -> str:
    from src.langgraphagenticai.vision import MAX_SIDE, _data_uri
    if im.mode != "RGB":
        im = im.convert("RGB")
    return _data_uri(im, MAX_SIDE, 85)


def read_page(llm, im) -> str:
    from langchain_core.messages import HumanMessage
    from src.langgraphagenticai.vision import strip_thinking
    reply = llm.invoke([HumanMessage(content=[
        {"type": "text", "text": OCR_PROMPT},
        {"type": "image_url", "image_url": {"url": _image_uri(im)}},
    ])])
    return strip_thinking(str(getattr(reply, "content", "") or "")).strip()


def fill_scanned_pages(reader, texts: list, llm=None, unread: list | None = None) -> int:
    """
    Read pages that have (almost) no text with the vision model, in place in `texts`
    (index 0 = page 1). Returns how many pages were read this way. Pages that still fail after a
    second, slower try are added to `unread` (page numbers from 1), so the app can say so.
    """
    if not enabled():
        return 0
    todo = [i for i, t in enumerate(texts) if needs_ocr(t)][: max_pages()]
    images = {}
    for i in todo:
        im = page_image(reader.pages[i])
        if im is not None:
            images[i] = im
    if not images:
        return 0
    if llm is None:
        from src.langgraphagenticai.vision import vision_llm
        llm = vision_llm(os.environ.get("GROQ_API_KEY", ""))

    def work(i):
        try:
            return i, read_page(llm, images[i])
        except Exception as e:   # one unreadable page shouldn't sink the whole document
            logger.warning("OCR failed on page %s: %s", i + 1, type(e).__name__)
            return i, ""

    read = 0
    failed = []
    with ThreadPoolExecutor(max_workers=PARALLEL_PAGES) as pool:
        for i, text in pool.map(work, sorted(images)):
            if text:
                texts[i] = text
                read += 1
            else:
                failed.append(i)
    # Pages that failed (usually a burst rate limit from reading pages in parallel): once more,
    # one at a time after a short pause, which most per-minute limits allow.
    for n, i in enumerate(failed):
        time.sleep(RETRY_PAUSE_S if n == 0 else 0.5)
        _, text = work(i)
        if text:
            texts[i] = text
            read += 1
        elif unread is not None:
            unread.append(i + 1)
    return read


def image_to_pdf_bytes(images: list) -> bytes:
    """Pictures -> an image-only PDF (a 'scanned' document). Used by tests and the sample maker."""
    buf = io.BytesIO()
    first, rest = images[0], images[1:]
    first.save(buf, format="PDF", save_all=True, append_images=rest)
    return buf.getvalue()
