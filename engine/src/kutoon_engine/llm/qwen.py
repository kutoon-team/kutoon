"""Qwen on Alibaba Cloud Model Studio (百炼), the domestic alternative to Gemini (2026-12-19).

The same two jobs: Qwen3-VL reads and translates one sound effect from its close-up and scene
(same prompts and answer format as Gemini), and the Qwen image model erases lettering from a crop
(the Nano Banana path: the caller resizes, aligns and blends the answer as it does for Gemini).
Online only: the key is the user's, passed by the app at launch like the others.
"""

from __future__ import annotations

import base64
import io
import json
import logging
import os
import ssl
import time
import urllib.error
import urllib.request

import certifi
from PIL import Image

from kutoon_engine.llm.client import LLMRejected, LLMUnavailable
from kutoon_engine.llm.gemini import (
    ERASE_PROMPT,
    SCENE_WIDTH,
    SfxAnswer,
    look_prompt,
    parse,
    read_answer,
    read_prompt,
    sfx_prompt,
)

log = logging.getLogger(__name__)

DASHSCOPE_KEY_ENV = "COMIC_DASHSCOPE_API_KEY"
DASHSCOPE_BASE_ENV = "COMIC_DASHSCOPE_BASE"
QWEN_VL_MODEL_ENV = "COMIC_QWEN_VL_MODEL"
QWEN_IMAGE_MODEL_ENV = "COMIC_QWEN_IMAGE_MODEL"
DASHSCOPE_BASE = "https://dashscope.aliyuncs.com"
QWEN_VL_MODEL = "qwen3-vl-plus"
QWEN_IMAGE_MODEL = "qwen-image-2.1-pro"  # 百炼 retired qwen-image-2.0-pro (2026-12)
RETRIES = 3
#: The image model's input limits (px per side).
MIN_SIDE, MAX_SIDE = 384, 3072
#: Words the image model is asked to keep out of the result.
NEGATIVE = "文字, 字母, 汉字, 韩文, 数字, 拟声词, 签名, 水印, text, letters, words, watermark, signature"
#: What Alibaba's content check answers with (the image or the prompt was refused).
REFUSED_CODES = ("DataInspectionFailed", "data_inspection_failed", "InappropriateContent")


def _data_uri(image: Image.Image, fmt: str = "JPEG", width: int | None = None) -> str:
    if width and image.width > width:
        image = image.resize((width, max(1, round(image.height * width / image.width))))
    buf = io.BytesIO()
    image.convert("RGB").save(buf, fmt, **({"quality": 92} if fmt == "JPEG" else {}))
    mime = "image/jpeg" if fmt == "JPEG" else "image/png"
    return f"data:{mime};base64,{base64.b64encode(buf.getvalue()).decode()}"


def _fit(image: Image.Image) -> Image.Image:
    """Within the image model's limits: small crops scaled up, large ones down (aspect kept)."""
    w, h = image.size
    scale = 1.0
    if min(w, h) < MIN_SIDE:
        scale = MIN_SIDE / min(w, h)
    if max(w, h) * scale > MAX_SIDE:
        scale = MAX_SIDE / max(w, h)
    if scale == 1.0:
        return image
    return image.resize((max(1, round(w * scale)), max(1, round(h * scale))), Image.Resampling.LANCZOS)


class QwenClient:
    def __init__(
        self,
        key: str,
        vl_model: str = QWEN_VL_MODEL,
        image_model: str = QWEN_IMAGE_MODEL,
        base: str = DASHSCOPE_BASE,
        timeout: float = 180.0,
    ) -> None:
        self.key, self.model, self.image_model, self.base = key, vl_model, image_model, base.rstrip("/")
        self.timeout = timeout
        self._ssl = ssl.create_default_context(cafile=certifi.where())

    # -- sound effects (Qwen3-VL) ------------------------------------------------------------------

    def sfx(self, close_up: Image.Image, scene: Image.Image, language: str = "ko") -> SfxAnswer:
        """Read and translate one sound effect. Raises LLMUnavailable or LLMRejected."""
        # Not asked where it is drawn: tried on a crowd's 짝짝 (2026-12-24), Qwen3-VL returned an
        # evenly spaced row of boxes, not the letters (Gemini found all 14).
        return parse(self._ask(close_up, scene, sfx_prompt(language, spots=False)))

    def look(self, close_up: Image.Image, scene: Image.Image, language: str = "ko") -> SfxAnswer:
        return parse(self._ask(close_up, scene, look_prompt(language)))

    def spots(self, close_up: Image.Image, scene: Image.Image, language: str = "ko") -> SfxAnswer:
        raise LLMRejected("千问目前标不准拟声词的位置：按原图位置重复需要 Gemini 的 API Key")

    def read_crop(self, image: Image.Image, language: str = "ko") -> str:
        """The text of one crop, as written (lines joined by newlines; empty when there is none)."""
        body = {
            "model": self.model,
            "temperature": 0,
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {"type": "image_url", "image_url": {"url": _data_uri(image, fmt="PNG")}},
                        {"type": "text", "text": read_prompt(language)},
                    ],
                }
            ],
        }
        data = self._post("/compatible-mode/v1/chat/completions", body)
        choices = data.get("choices") or []
        text = ((choices[0].get("message") or {}).get("content") if choices else None) or ""
        if isinstance(text, list):
            text = "".join(p.get("text", "") for p in text if isinstance(p, dict))
        return read_answer(text)

    def _ask(self, close_up: Image.Image, scene: Image.Image, prompt: str) -> str:
        body = {
            "model": self.model,
            "temperature": 0.3,
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": "图1："},
                        {"type": "image_url", "image_url": {"url": _data_uri(close_up)}},
                        {"type": "text", "text": "图2："},
                        {"type": "image_url", "image_url": {"url": _data_uri(scene, width=SCENE_WIDTH)}},
                        {"type": "text", "text": prompt},
                    ],
                }
            ],
        }
        data = self._post("/compatible-mode/v1/chat/completions", body)
        choices = data.get("choices") or []
        text = ((choices[0].get("message") or {}).get("content") if choices else None) or ""
        if isinstance(text, list):  # some models answer with parts
            text = "".join(p.get("text", "") for p in text if isinstance(p, dict))
        if not text.strip():
            raise LLMUnavailable(f"千问没有回答（{choices[0].get('finish_reason') if choices else 'empty'}）")
        return text

    # -- erasing lettering (Qwen image editing) ----------------------------------------------------

    def erase_text(self, image: Image.Image, model: str | None = None, prompt: str | None = None) -> Image.Image:
        """The image with its lettering removed, at the model's own size (callers resize it back)."""
        body = {
            "model": model or self.image_model,
            "input": {
                "messages": [
                    {
                        "role": "user",
                        "content": [{"image": _data_uri(_fit(image), "PNG")}, {"text": prompt or ERASE_PROMPT}],
                    }
                ]
            },
            "parameters": {"n": 1, "watermark": False, "prompt_extend": False, "negative_prompt": NEGATIVE},
        }
        data = self._post("/api/v1/services/aigc/multimodal-generation/generation", body)
        url = None
        for choice in (data.get("output") or {}).get("choices") or []:
            for part in (choice.get("message") or {}).get("content") or []:
                if isinstance(part, dict) and part.get("image"):
                    url = part["image"]
                    break
        if not url:
            log.warning("Qwen image returned no image: %s", json.dumps(data)[:300])
            raise LLMUnavailable("千问图像编辑没有返回图片")
        return self._download(url)

    def _download(self, url: str) -> Image.Image:
        last = ""
        for attempt in range(RETRIES):
            try:
                with urllib.request.urlopen(url, timeout=self.timeout, context=self._ssl) as response:
                    return Image.open(io.BytesIO(response.read())).convert("RGB")
            except (urllib.error.URLError, TimeoutError, OSError) as exc:
                last = f"下载千问的结果失败：{exc}"
            time.sleep(2.0 * (attempt + 1))
        raise LLMUnavailable(last)

    def _post(self, path: str, body: dict) -> dict:
        request = urllib.request.Request(
            f"{self.base}{path}",
            json.dumps(body).encode(),
            {"Content-Type": "application/json", "Authorization": f"Bearer {self.key}"},
        )
        last = ""
        for attempt in range(RETRIES):
            try:
                with urllib.request.urlopen(request, timeout=self.timeout, context=self._ssl) as response:
                    return json.loads(response.read())
            except urllib.error.HTTPError as exc:
                message = exc.read().decode("utf-8", "replace")[:300]
                if any(code in message for code in REFUSED_CODES):
                    raise LLMRejected("阿里云拒绝处理这张图（内容审核），多半是画面内容触发了它的安全策略") from None
                if exc.code == 429 or exc.code >= 500:
                    last = f"千问返回 HTTP {exc.code}：{message}"
                else:
                    reason = {400: "（请求无效）", 401: "（密钥无效）", 403: "（无权限，或没有开通这个模型）"}.get(
                        exc.code, ""
                    )
                    raise LLMRejected(f"千问拒绝请求 HTTP {exc.code}{reason}：{message}") from None
            except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError) as exc:
                last = f"连不上阿里云百炼：{exc}"
            time.sleep(2.0 * (attempt + 1))
        raise LLMUnavailable(last)


def qwen_client() -> QwenClient | None:
    """Qwen client from the environment (the app passes the key at launch); None if unset."""
    key = os.environ.get(DASHSCOPE_KEY_ENV, "").strip()
    if not key:
        return None
    return QwenClient(
        key,
        os.environ.get(QWEN_VL_MODEL_ENV, "").strip() or QWEN_VL_MODEL,
        os.environ.get(QWEN_IMAGE_MODEL_ENV, "").strip() or QWEN_IMAGE_MODEL,
        os.environ.get(DASHSCOPE_BASE_ENV, "").strip() or DASHSCOPE_BASE,
    )
