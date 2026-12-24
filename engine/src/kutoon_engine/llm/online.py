"""Which online service does what: reading SFX from the picture (Gemini or Qwen3-VL) and erasing
lettering with an image model (Nano Banana or Qwen image editing), each chosen in the app.

`COMIC_SFX_PROVIDER` / `COMIC_ERASE_PROVIDER`: "gemini" or "qwen"; when the one chosen has no key
(or none is chosen), whichever has one, Gemini first: what the app's settings show."""

from __future__ import annotations

import os

from PIL import Image

from kutoon_engine.llm.client import LLMRejected
from kutoon_engine.llm.gemini import SfxAnswer, gemini_client
from kutoon_engine.llm.qwen import qwen_client

SFX_PROVIDER_ENV = "COMIC_SFX_PROVIDER"
ERASE_PROVIDER_ENV = "COMIC_ERASE_PROVIDER"
NAMES = {"gemini": "Gemini", "qwen": "千问"}
IMAGE_NAMES = {"gemini": "Nano Banana", "qwen": "千问图像编辑"}


class OnlineClient:
    def __init__(self, vision, vision_name: str | None, image, image_name: str | None) -> None:
        self.vision, self.image = vision, image
        self.vision_name, self.image_name = vision_name, image_name

    @property
    def model(self) -> str:
        """The vision model (recorded with the draft, like the local model's name)."""
        return getattr(self.vision, "model", self.vision_name or "")

    @property
    def can_see(self) -> bool:
        return self.vision is not None

    @property
    def can_erase(self) -> bool:
        return self.image is not None

    def sfx(self, close_up: Image.Image, scene: Image.Image, language: str = "ko") -> SfxAnswer:
        if self.vision is None:
            raise LLMRejected("没有可用的看图服务：请在 App 设置里填写 Gemini 或阿里云百炼的 API Key")
        return self.vision.sfx(close_up, scene, language)

    def look(self, close_up: Image.Image, scene: Image.Image, language: str = "ko") -> SfxAnswer:
        if self.vision is None:
            raise LLMRejected("没有可用的看图服务：请在 App 设置里填写 Gemini 或阿里云百炼的 API Key")
        return self.vision.look(close_up, scene, language)

    def spots(self, close_up: Image.Image, scene: Image.Image, language: str = "ko") -> SfxAnswer:
        if self.vision is None:
            raise LLMRejected("没有可用的看图服务：请在 App 设置里填写 Gemini 或阿里云百炼的 API Key")
        return self.vision.spots(close_up, scene, language)

    def read_crop(self, image: Image.Image, language: str = "ko") -> str:
        """One crop's text read from the picture (handwriting, SFX, or what the local OCR missed)."""
        if self.vision is None:
            raise LLMRejected("没有可用的看图服务：请在 App 设置里填写 Gemini 或阿里云百炼的 API Key")
        return self.vision.read_crop(image, language)

    def erase_text(self, image: Image.Image, model: str | None = None, prompt: str | None = None) -> Image.Image:
        if self.image is None:
            raise LLMRejected("没有可用的 AI 去字服务：请在 App 设置里填写 Gemini 或阿里云百炼的 API Key")
        return self.image.erase_text(image, model=model, prompt=prompt)


def _pick(wanted: str, clients: dict[str, object | None]) -> tuple[object | None, str | None]:
    """The service chosen when it has a key, else the first that has one (as the app shows it)."""
    if clients.get(wanted) is not None:
        return clients[wanted], wanted
    for name in ("gemini", "qwen"):
        if clients[name] is not None:
            return clients[name], name
    return None, None


def online_client(vision_wanted: str | None = None) -> OnlineClient | None:
    """The services the user chose (and has keys for); None when no online service is set up.
    `vision_wanted` overrides the settings' reading service (one SFX set to Gemini or Qwen)."""
    clients = {"gemini": gemini_client(), "qwen": qwen_client()}
    vision, vision_name = _pick(vision_wanted or os.environ.get(SFX_PROVIDER_ENV, "").strip(), clients)
    image, image_name = _pick(os.environ.get(ERASE_PROVIDER_ENV, "").strip(), clients)
    if vision is None and image is None:
        return None
    return OnlineClient(vision, vision_name, image, image_name)


def join_stacked(text: str) -> str:
    """A vertical column some models answer one character per line (お / 目 / 覚 / め…, Qwen3-VL):
    joined back when most lines hold one or two characters; real columns are kept apart."""
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    if len(lines) > 2 and sum(len(line) <= 2 for line in lines) >= 0.7 * len(lines):
        return "".join(lines)
    return "\n".join(lines)


class OnlineReader:
    """Gemini / Qwen reading crops: the OCR of what the local models cannot read (a Japanese work's
    hand-drawn SFX and handwriting; its dialogue too when manga-ocr is not installed). Used as the
    OCR job's recognizer (`reads_plain`) and as its SFX reader."""

    reads_plain = True
    CONFIDENCE = 0.9  # no confidence given: as reliable as a local read

    def __init__(self, client: OnlineClient, language: str) -> None:
        self.client, self.language = client, language
        self.name = client.vision_name or "online"

    def read(self, image: Image.Image) -> str | None:
        text = self.client.read_crop(image, self.language).strip()
        return (join_stacked(text) if self.language == "ja" else text) or None

    def recognize(self, image: Image.Image) -> list:
        from kutoon_engine.ocr.text import OcrLine

        text = self.read(image) or ""
        lines = [line for line in text.splitlines() if line.strip()]
        return [OcrLine(line, self.CONFIDENCE, i / 10, 0.0) for i, line in enumerate(lines)]  # in reading order

    def close(self) -> None:
        pass
