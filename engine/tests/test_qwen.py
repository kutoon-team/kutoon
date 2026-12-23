"""Qwen on 百炼 as the domestic alternative to Gemini: request shapes, answers, refusals, and which
service each job uses."""

from __future__ import annotations

import io
import json
import urllib.error

import pytest
from PIL import Image

from kutoon_engine.llm import online, qwen
from kutoon_engine.llm.client import LLMRejected
from kutoon_engine.llm.qwen import QwenClient


def _client(monkeypatch, answers: list[dict]) -> tuple[QwenClient, list]:
    client = QwenClient("sk-test")
    sent = []

    def post(path, body):
        sent.append((path, body))
        return answers.pop(0)

    monkeypatch.setattr(client, "_post", post)
    return client, sent


def test_sfx_sends_the_close_up_and_the_scene_and_reads_the_answer(monkeypatch) -> None:
    answer = "韩文：쾅\n含义：门被用力关上\n译文：砰（备选：嘭）\n排列：斜排\n字体：brush"
    client, sent = _client(monkeypatch, [{"choices": [{"message": {"content": answer}}]}])
    result = client.sfx(Image.new("RGB", (120, 80)), Image.new("RGB", (1400, 2000)))
    assert result.reading == "쾅" and result.translation == "砰" and result.direction == "rotated"
    assert result.style == "brush"
    path, body = sent[0]
    assert path == "/compatible-mode/v1/chat/completions" and body["model"] == "qwen3-vl-plus"
    images = [p["image_url"]["url"] for p in body["messages"][0]["content"] if p["type"] == "image_url"]
    assert len(images) == 2 and all(u.startswith("data:image/jpeg;base64,") for u in images)


def test_erase_text_sends_the_crop_within_limits_and_downloads_the_result(monkeypatch) -> None:
    out = io.BytesIO()
    Image.new("RGB", (512, 384), "white").save(out, "PNG")
    client, sent = _client(
        monkeypatch, [{"output": {"choices": [{"message": {"content": [{"image": "https://x/y.png"}]}}]}}]
    )
    monkeypatch.setattr(client, "_download", lambda url: Image.open(io.BytesIO(out.getvalue())).convert("RGB"))
    result = client.erase_text(Image.new("RGB", (200, 150)))
    assert result.size == (512, 384)
    path, body = sent[0]
    assert path.endswith("/multimodal-generation/generation") and body["model"] == "qwen-image-2.1-pro"
    assert body["parameters"]["watermark"] is False and body["parameters"]["prompt_extend"] is False
    sent_image = body["input"]["messages"][0]["content"][0]["image"]
    import base64

    decoded = Image.open(io.BytesIO(base64.b64decode(sent_image.split(",", 1)[1])))
    assert min(decoded.size) >= qwen.MIN_SIDE  # a small crop is scaled up to what the model accepts


def test_a_content_check_refusal_is_reported_as_such(monkeypatch) -> None:
    client = QwenClient("sk-test")

    def refuse(*_a, **_k):
        body = json.dumps({"code": "DataInspectionFailed", "message": "Input data may contain inappropriate content."})
        raise urllib.error.HTTPError("u", 400, "Bad Request", {}, io.BytesIO(body.encode()))

    monkeypatch.setattr(qwen.urllib.request, "urlopen", refuse)
    with pytest.raises(LLMRejected, match="内容审核"):
        client.sfx(Image.new("RGB", (10, 10)), Image.new("RGB", (10, 10)))


def test_each_job_uses_the_service_chosen_for_it(monkeypatch) -> None:
    for name in ("COMIC_GEMINI_API_KEY", "COMIC_DASHSCOPE_API_KEY", "COMIC_SFX_PROVIDER", "COMIC_ERASE_PROVIDER"):
        monkeypatch.delenv(name, raising=False)
    assert online.online_client() is None

    monkeypatch.setenv("COMIC_DASHSCOPE_API_KEY", "sk-qwen")
    only_qwen = online.online_client()
    assert only_qwen.vision_name == only_qwen.image_name == "qwen"

    monkeypatch.setenv("COMIC_GEMINI_API_KEY", "g-key")
    both = online.online_client()
    assert both.vision_name == "gemini" and both.image_name == "gemini"  # Gemini first, as before
    monkeypatch.setenv("COMIC_SFX_PROVIDER", "qwen")
    mixed = online.online_client()
    assert mixed.vision_name == "qwen" and mixed.image_name == "gemini"

    monkeypatch.delenv("COMIC_DASHSCOPE_API_KEY")
    chosen_but_no_key = online.online_client()  # the app shows (and uses) the one that has a key
    assert chosen_but_no_key.vision_name == chosen_but_no_key.image_name == "gemini"

    vision_only = online.OnlineClient(None, None, object(), "gemini")
    assert not vision_only.can_see and vision_only.can_erase
    with pytest.raises(LLMRejected):
        vision_only.sfx(Image.new("RGB", (4, 4)), Image.new("RGB", (4, 4)))


def test_a_draft_records_which_service_read_the_sfx(tmp_path, monkeypatch) -> None:
    from kutoon_engine.llm.gemini import SfxAnswer
    from kutoon_engine.llm.online import OnlineClient

    class Vision:
        model = "qwen3-vl-plus"

        def sfx(self, *_a):
            return SfxAnswer("쾅", "撞击", "砰", "full", "horizontal", "brush")

    client = OnlineClient(Vision(), "qwen", None, None)
    assert client.model == "qwen3-vl-plus" and client.can_see and not client.can_erase
    from kutoon_engine.review.service import _gemini_sfx_update
    from kutoon_engine.schemas import RegionKind, RegionOrigin, ReviewRegion

    region = ReviewRegion(
        id="s", kind=RegionKind.SFX, origin=RegionOrigin.AUTO, bubble_box=None, text_box=[0, 0, 9, 9], score=0.9
    )
    assert _gemini_sfx_update(region, client.sfx(None, None), client.vision_name)["sfx_translator"] == "qwen"


def test_what_the_picture_read_becomes_the_empty_source(tmp_path) -> None:
    from kutoon_engine.llm.gemini import SfxAnswer
    from kutoon_engine.review.service import _gemini_sfx_update
    from kutoon_engine.review.store import _filled
    from kutoon_engine.schemas import ChapterRegions, RegionKind, RegionOrigin, ReviewRegion

    answer = SfxAnswer("버럭", "发火", "嘭", "full", "horizontal", "brush")
    region = ReviewRegion(
        id="s", kind=RegionKind.SFX, origin=RegionOrigin.AUTO, bubble_box=None, text_box=[0, 0, 9, 9], score=0.9
    )
    assert _gemini_sfx_update(region, answer)["source_text"] == "버럭"  # the OCR found nothing
    ocr = region.model_copy(update={"source_text": "버력"})
    assert _gemini_sfx_update(ocr, answer)["source_text"] == "버력"  # what the user sees is kept

    # A chapter drafted before: the reading fills the empty source when it is opened.
    old = region.model_copy(update={"sfx_reading": "버럭"})
    doc = ChapterRegions(revision=1, layout_hash="h", detection=None, regions=[old], suppressed=[])
    assert _filled(doc).regions[0].source_text == "버럭"
    local = region.model_copy(update={"sfx_read": "버럭"})  # read by the handwriting model
    doc = ChapterRegions(revision=1, layout_hash="h", detection=None, regions=[local], suppressed=[])
    assert _filled(doc).regions[0].source_text == "버럭"


def test_a_drawn_sfx_is_translated_from_the_picture_unless_set_to_its_text() -> None:
    from kutoon_engine.schemas import Glyphs, RegionKind, RegionOrigin, ReviewRegion, TranslateFrom
    from kutoon_engine.translate.polish import from_picture, is_drawn, needs_polish

    sfx = ReviewRegion(
        id="s", kind=RegionKind.SFX, origin=RegionOrigin.AUTO, bubble_box=None, text_box=[0, 0, 9, 9], score=0.9
    )
    assert is_drawn(sfx) and not from_picture(sfx), "drawn, translated from its text by default"
    chosen = sfx.model_copy(update={"translate_from": TranslateFrom.PICTURE})
    assert from_picture(chosen) and not from_picture(chosen.model_copy(update={"glyphs": Glyphs.PRINT}))
    assert from_picture(sfx.model_copy(update={"sfx_translator": "qwen"})), "translated so before: kept"
    by_text = sfx.model_copy(update={"translate_from": TranslateFrom.TEXT, "sfx_translator": "gemini"})
    assert not from_picture(by_text) and needs_polish(by_text), "polish translates it from its source"
    dialogue = ReviewRegion(
        id="d", kind=RegionKind.BUBBLE, origin=RegionOrigin.AUTO, bubble_box=[0, 0, 9, 9], text_box=None, score=0.9
    )
    assert not is_drawn(dialogue) and is_drawn(dialogue.model_copy(update={"glyphs": Glyphs.DRAWN}))
