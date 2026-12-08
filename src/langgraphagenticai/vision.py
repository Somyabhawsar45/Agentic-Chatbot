"""
Image understanding: screenshots, charts and photos attached in the message box.

The picture is shrunk and sent to a Groq vision model along with the question. The chat itself
keeps only a "[Image: name]" note (the picture isn't stored), plus a small thumbnail for the rest of
the session so it shows in the message bubble.
"""
import base64
from typing import Any
import io
import os
import re

IMAGE_TYPES = ["png", "jpg", "jpeg", "webp", "gif"]
MAX_UPLOAD_BYTES = 10 * 1024 * 1024       # bigger files are refused before they are opened
MAX_SIDE = 1568                           # long edge sent to the model (keeps small text readable)
THUMB_SIDE = 320
DEFAULT_QUESTION = "What's in this image? Describe it, and read out any text, numbers or chart values."

# Groq's vision models. The first one that works for the key is used; the others are fallbacks
# (Groq retires models now and then). Override with GROQ_VISION_MODELS="model-a, model-b".
DEFAULT_VISION_MODELS = [
    "qwen/qwen3.8-27b",
    "meta-llama/llama-4-scout-17b-16e-instruct",
    "meta-llama/llama-4-maverick-17b-128e-instruct",
]

IMAGE_NOTE = re.compile(r"\n*\[Image: ([^\]\n]{1,120})\]\s*$")


class VisionError(Exception):
    """A problem the user can fix (wrong file, too big): shown as a warning."""


def is_image(name: str) -> bool:
    return (name or "").rsplit(".", 1)[-1].lower() in IMAGE_TYPES


def with_image_note(text: str, name: str) -> str:
    """How a message with a picture is saved: the question, then a note naming the picture."""
    safe = re.sub(r"[\[\]\n]", " ", name or "image").strip()[:120] or "image"
    return f"{(text or '').strip()}\n\n[Image: {safe}]"


PDF_NOTE = re.compile(r"\n*\[PDF: ([^\]\n]{1,120})\]\s*$")


def with_pdf_note(text: str, name: str) -> str:
    """The first question after a PDF is attached is saved with a note naming the PDF (shown as a chip)."""
    safe = re.sub(r"[\[\]\n]", " ", name or "document.pdf").strip()[:120] or "document.pdf"
    return f"{(text or '').strip()}\n\n[PDF: {safe}]"


def split_pdf_note(content: str):
    """'question\\n\\n[PDF: report.pdf]' -> ('question', 'report.pdf'); no note -> (content, None)."""
    m = PDF_NOTE.search(content or "")
    if not m:
        return content, None
    return content[:m.start()], m.group(1)


def split_image_note(content: str):
    """'question\\n\\n[Image: chart.png]' -> ('question', 'chart.png'); no note -> (content, None)."""
    m = IMAGE_NOTE.search(content or "")
    if not m:
        return content, None
    return content[:m.start()], m.group(1)


def _data_uri(im, side: int, quality: int) -> str:
    im = im.copy()
    im.thumbnail((side, side))
    buf = io.BytesIO()
    im.save(buf, format="JPEG", quality=quality, optimize=True)
    return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode()


def prepare_image(data: bytes) -> tuple:
    """Uploaded bytes -> (data URI for the model, small thumbnail URI). Raises VisionError."""
    if not data:
        raise VisionError("That image is empty.")
    if len(data) > MAX_UPLOAD_BYTES:
        raise VisionError("That image is over 10 MB. Please attach a smaller one.")
    from PIL import Image, ImageOps
    try:
        with Image.open(io.BytesIO(data)) as opened:
            opened.seek(0)                               # GIFs: the first frame
            im: Image.Image = ImageOps.exif_transpose(opened)             # phone photos the right way up
            if im.mode in ("RGBA", "LA", "P"):
                im = im.convert("RGBA")
                bg = Image.new("RGB", im.size, (255, 255, 255))   # transparent screenshots on white
                bg.paste(im, mask=im.split()[-1])
                im = bg
            else:
                im = im.convert("RGB")
            return _data_uri(im, MAX_SIDE, 88), _data_uri(im, THUMB_SIDE, 75)
    except VisionError:
        raise
    except Exception:
        raise VisionError("Netra couldn't open that file as an image. Try a PNG, JPG or WebP.") from None


def vision_models() -> list:
    configured = [m.strip() for m in os.environ.get("GROQ_VISION_MODELS", "").split(",") if m.strip()]
    return list(dict.fromkeys(configured or DEFAULT_VISION_MODELS))


def vision_llm(api_key: str):
    """A streaming chat model that can see images: each vision model on each available key, in order."""
    import groq
    from langchain_groq import ChatGroq
    from pydantic import SecretStr
    from src.langgraphagenticai.LLMS.groqllm import builtin_key_pool

    pool = builtin_key_pool()
    keys = pool if api_key and api_key in pool else [api_key]
    chain = [(key, model) for model in vision_models() for key in keys]
    llms = []
    for i, (key, model) in enumerate(chain):
        extra: dict[str, Any] = {"reasoning_format": "hidden"} if model.startswith("qwen/") else {}   # no <think>
        llms.append(ChatGroq(api_key=SecretStr(key), model=model, streaming=True, temperature=0.3,
                             max_retries=4 if i == len(chain) - 1 else 0, **extra))   # see build_llm
    if len(llms) == 1:
        return llms[0]
    # a model that is retired, rate-limited, or refuses images (BadRequest) -> try the next one
    errors = (groq.RateLimitError, groq.AuthenticationError, groq.NotFoundError, groq.BadRequestError,
              groq.InternalServerError, groq.APITimeoutError, groq.APIConnectionError)
    return llms[0].with_fallbacks(llms[1:], exceptions_to_handle=errors)


def strip_thinking(text: str) -> str:
    """Some models write their reasoning in <think> tags first: never show it."""
    text = re.sub(r"<think>.*?</think>\s*", "", text or "", flags=re.S)
    return re.sub(r"<think>.*$", "", text, flags=re.S)
