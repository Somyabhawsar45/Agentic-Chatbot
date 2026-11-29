"""Edit / Regenerate history rewinding, and the image helpers (no real API calls)."""
import base64
import io

import pytest
from PIL import Image

from src.langgraphagenticai import vision
from src.langgraphagenticai.database import db_utils


def _chat_with(messages):
    uid = db_utils.create_user("rewind_user", "R", "r@example.com", "x")
    cid = db_utils.create_conversation(uid, "Basic Chatbot", "t")
    for role, text in messages:
        db_utils.add_message(cid, role, text)
    return uid, cid


def test_hide_messages_from_rewinds_the_chat_but_keeps_counting_them():
    uid, cid = _chat_with([("user", "q1"), ("assistant", "a1"), ("user", "q2"), ("assistant", "a2")])
    db_utils.save_feedback(cid, 3, 1)

    db_utils.hide_messages_from(cid, 2)          # back to just before "q2"
    db_utils.add_message(cid, "user", "q2 edited")

    assert db_utils.get_messages(cid) == [("user", "q1"), ("assistant", "a1"), ("user", "q2 edited")]
    assert db_utils.count_user_messages(uid) == 3          # the hidden "q2" still counts toward limits
    assert db_utils.get_feedback(cid) == {}                 # the rating of the hidden answer is gone


def test_hide_messages_from_counts_only_visible_messages():
    _, cid = _chat_with([("user", "q1"), ("assistant", "a1"), ("user", "q2"), ("assistant", "a2")])
    db_utils.hide_messages_from(cid, 3)
    db_utils.hide_messages_from(cid, 1)          # second rewind counts from the visible list
    assert db_utils.get_messages(cid) == [("user", "q1")]


def test_image_note_round_trip():
    stored = vision.with_image_note("What does this chart show?", "q3 [final].png")
    assert stored.endswith("[Image: q3  final .png]")
    assert vision.split_image_note(stored) == ("What does this chart show?", "q3  final .png")
    assert vision.split_image_note("no picture here") == ("no picture here", None)


def test_strip_thinking_hides_reasoning_even_while_streaming():
    assert vision.strip_thinking("<think>let me look</think>It is a cat.") == "It is a cat."
    assert vision.strip_thinking("<think>still thinking") == ""


def _png(size=(2400, 1200), mode="RGBA") -> bytes:
    buf = io.BytesIO()
    Image.new(mode, size, (255, 0, 0, 128) if mode == "RGBA" else (255, 0, 0)).save(buf, "PNG")
    return buf.getvalue()


def test_prepare_image_shrinks_and_makes_a_thumbnail():
    uri, thumb = vision.prepare_image(_png())
    assert uri.startswith("data:image/jpeg;base64,") and thumb.startswith("data:image/jpeg;base64,")
    big = Image.open(io.BytesIO(base64.b64decode(uri.split(",", 1)[1])))
    small = Image.open(io.BytesIO(base64.b64decode(thumb.split(",", 1)[1])))
    assert max(big.size) == vision.MAX_SIDE and max(small.size) == vision.THUMB_SIDE


@pytest.mark.parametrize("data", [b"", b"not an image at all"])
def test_prepare_image_refuses_bad_files(data):
    with pytest.raises(vision.VisionError):
        vision.prepare_image(data)


def test_vision_models_can_be_configured(monkeypatch):
    monkeypatch.setenv("GROQ_VISION_MODELS", "a/model, b/model, a/model")
    assert vision.vision_models() == ["a/model", "b/model"]
    monkeypatch.delenv("GROQ_VISION_MODELS")
    assert vision.vision_models() == vision.DEFAULT_VISION_MODELS
