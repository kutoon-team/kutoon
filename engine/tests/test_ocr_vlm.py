"""PaddleOCR-VL on llama.cpp (Windows): Korean answers are kept, anything else goes to the system OCR."""

from __future__ import annotations

from PIL import Image

from kutoon_engine.ocr import recognize_region
from kutoon_engine.ocr.text import OcrLine
from kutoon_engine.ocr.vlm import VlmRecognizer, is_korean_text


def test_korean_text_guard() -> None:
    assert is_korean_text("이대로, 죽어도…")
    assert is_korean_text("미도 씨가\n많이 느껴야")
    assert not is_korean_text("ひなえ…")  # read as Japanese
    assert not is_korean_text("なっ")
    assert not is_korean_text("\\(5k\\)")  # noise
    assert not is_korean_text("")
    assert not is_korean_text("하 ひなえ")  # any kana: not a Korean bubble


class _System:
    name = "system"

    def __init__(self) -> None:
        self.calls = 0

    def recognize(self, image):
        self.calls += 1
        return [OcrLine(text="시스템", confidence=0.8, top=0, left=0)]


def _vlm(answer):
    def chat(content, max_tokens, **sampling):
        assert content[0]["image_url"]["url"].startswith("data:image/png;base64,")
        assert content[1]["text"] == "OCR:" and sampling["temperature"] == 0
        if isinstance(answer, Exception):
            raise answer
        return answer, {}

    return chat


def test_korean_lines_are_kept_in_reading_order() -> None:
    system = _System()
    lines = VlmRecognizer(_vlm("어, 진짜요?\n안 챙겨주셔도\n되는데…"), system).recognize(Image.new("RGB", (40, 20)))
    assert [line.text for line in lines] == ["어, 진짜요?", "안 챙겨주셔도", "되는데…"]
    assert [line.top for line in lines] == sorted(line.top for line in lines)
    assert system.calls == 0


def test_non_korean_or_failed_answers_fall_back_to_the_system_ocr() -> None:
    for answer in ("ひなえ…", "\\(5k\\)", "", RuntimeError("server gone")):
        system = _System()
        recognizer = VlmRecognizer(_vlm(answer), system)
        assert [line.text for line in recognizer.recognize(Image.new("RGB", (40, 20)))] == ["시스템"]
        assert recognizer.fallbacks == 1 and system.calls == 1


def test_recognize_region_gives_a_vlm_the_plain_crop() -> None:
    seen = []

    class Reader:
        class layout:
            width, height = 400, 400

        def crop(self, y0, y1):
            return Image.new("RGB", (400, y1 - y0), "white")

    class Region:
        text_box = (10, 10, 110, 60)
        bubble_box = None

    class Vlm:
        reads_plain = True

        def recognize(self, image):
            seen.append(image.size)
            return [OcrLine(text="하아…", confidence=0.9, top=0, left=0)]

    text, _ = recognize_region(Vlm(), Reader(), Region())
    assert text == "하아…"
    assert seen == [(116, 66)]  # the box plus the crop padding, not enhanced or upscaled
