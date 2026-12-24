"""Gemini, for sound effects: one SFX at a time, looking at the picture.

DeepSeek only reads text, and the OCR of hand-drawn SFX is often wrong or empty, so its SFX
translations were guesses. Sent one by one like a person would in the Gemini app (a close-up at
full resolution plus the scene around it, no boxes drawn over the letters, no OCR to mislead it),
Gemini reads the lettering itself and translates it with the scene in mind. The user compared
the 59 SFX of 作品W3 1화 and chose this for every SFX (2026-11-07); a batched request
with numbered boxes on a downscaled page did much worse (the letters too small and covered).
"""

from __future__ import annotations

import base64
import io
import json
import logging
import os
import re
import ssl
import time
import urllib.error
import urllib.request
from dataclasses import dataclass

import certifi
from PIL import Image

from kutoon_engine.llm.client import LLMRejected, LLMUnavailable

log = logging.getLogger(__name__)

GEMINI_KEY_ENV = "COMIC_GEMINI_API_KEY"
GEMINI_MODEL_ENV = "COMIC_GEMINI_MODEL"
GEMINI_BASE_ENV = "COMIC_GEMINI_BASE"
GEMINI_IMAGE_MODEL_ENV = "COMIC_GEMINI_IMAGE_MODEL"
#: Nano Banana 2: removes complex lettering (translucent letters over hair, motion-blurred strokes
#: over a rainy sky) far better than LaMa or the local redraw (user's find, 2026-11-09).
GEMINI_IMAGE_MODEL = "gemini-3.1-flash-image"
#: Lettering looks the app can draw (ids shared with EngineKit's ArtStyle.catalog), described for
#: Gemini by how the ORIGINAL lettering looks.
ART_STYLES = {
    "sign-pen": "签字笔/马克笔手写，笔画粗细大致均匀、收笔尖，常见于半透明大字、喘息低语",
    "marker": "圆头马克笔手写，轻快",
    "marker-thin": "细笔手写，轻声细碎",
    "soft-hand": "圆润柔和的手写，可爱",
    "clumsy": "笨拙、歪扭、发抖的手写",
    "pen": "潦草的钢笔字",
    "brush": "粗重的毛笔，撞击打斗",
    "brush-run": "飞白明显的毛笔行书，挥动、疾风",
    "brush-kai": "规整的毛笔楷书，沉重古风",
    "weibei": "方硬厚重的碑刻感粗字，爆炸巨响",
    "xingkai": "流畅的行楷",
    "cursive": "飘逸的草书",
    "print": "规整的印刷体/黑体",
}
_STYLE_LIST = "；".join(f"{k}（{v}）" for k, v in ART_STYLES.items())

#: Image models letter what they erase (a bubble left empty got new words, 2026-11-10): writing is
#: forbidden first and last, and nothing names a language to translate into.
NO_TEXT = (
    "Do not write, draw or add any text: no letters, words, numbers, symbols, sound effects, signatures or "
    "watermarks, in any language or script."
)
ERASE_PROMPT = (  # dialogue or captions
    f"Erase the lettering from this comic image so it looks like the original artwork before any text was "
    f"lettered on it. {NO_TEXT} A speech bubble or caption box whose text is erased must stay empty: only its own "
    "plain fill inside its outline. Where letters covered the picture, continue only what is visible around them "
    "(the same lines, textures and shading); do not add any new object, hand, body part, face or detail. Keep the "
    "image size, composition, framing, style and colours exactly the same; do not crop or zoom. The result must "
    "contain no new text of any kind."
)
#: Sound effects: a generic "remove all lettering" also deleted the speech bubble below the SFX and
#: invented hair (作品W2 1화 촤아아, 2026-11-09); naming what to keep fixed both. Bubbles are left
#: alone rather than "kept with their text": asked to keep the text, the model redraws it.
SFX_ERASE_PROMPT = (
    "This is a webtoon panel. Remove ONLY the large hand-drawn sound-effect lettering (the big stylised letters "
    f"drawn over the artwork, with their outlines and any glow or shadow). {NO_TEXT} Do not touch or redraw any "
    "speech bubble; leave every bubble exactly as it is. Behind the lettering, continue only what is already "
    "visible around it: the same objects, lines, textures, flat colours and shading. Do not add any new object, "
    "person, hair, body part or detail, and do not change anything outside the lettering. Keep the image size, "
    "composition and framing exactly the same; do not crop or zoom. The result must contain no new text."
)
#: 智能去字: a person painted over the lettering to remove; only the painted pixels are taken from
#: the answer, so the prompt names no kind of text and nothing to keep.
BRUSH_ERASE_PROMPT = (
    "Remove all the lettering from this comic image: text, sound effects and stylised letters, with their "
    f"outlines, glows and shadows. {NO_TEXT} Where letters covered the picture, continue only what is visible "
    "around them (the same objects, lines, textures, flat colours and shading); an emptied speech bubble stays "
    "empty. Do not add any new object, person, hair, body part or detail. Keep the image size, composition and "
    "framing exactly the same; do not crop or zoom. The result must contain no new text of any kind."
)
#: Added on the one retry after a result with text in it.
RETRY_NO_TEXT = (
    "Important: a previous attempt wrote new text into the image. Where the lettering was, leave only plain "
    "artwork or an empty bubble, with no writing of any kind."
)
GEMINI_MODEL = "gemini-3.8-flash"
GEMINI_BASE = "https://generativelanguage.googleapis.com/v1beta"
SCENE_WIDTH = 700  # px: the scene is context, the close-up carries the detail
RETRIES = 3

#: Where the comic comes from and what its lettering is written in, by the work's language.
_ORIGIN = {"ko": ("一部韩国条漫", "韩文"), "ja": ("一部日本漫画", "日文")}


def sfx_prompt(language: str = "ko", spots: bool = True) -> str:
    """`spots`: also where it is drawn, when drawn several times (Gemini; Qwen3-VL places them badly)."""
    comic, script = _ORIGIN.get(language, _ORIGIN["ko"])
    # Without the places, still whether it repeats: Gemini is then asked where (review/service.py).
    prompt = PROMPT if spots else PROMPT.replace(_SPOTS, _REPEATS)
    return prompt.replace("一部韩国条漫", comic).replace("韩文", script)


def spots_prompt(language: str = "ko") -> str:
    """Only where the SFX is drawn (the 按原图位置重复 button): every occurrence's box."""
    return SPOTS_PROMPT.replace("一部韩国条漫", _ORIGIN.get(language, _ORIGIN["ko"])[0])


def look_prompt(language: str = "ko") -> str:
    return LOOK_PROMPT.replace("一部韩国条漫", _ORIGIN.get(language, _ORIGIN["ko"])[0])


def read_prompt(language: str = "ko") -> str:
    """Plain reading of a crop (dialogue, handwriting, an SFX): the text only, as written."""
    comic, script = _ORIGIN.get(language, _ORIGIN["ko"])
    vertical = "（可能是竖排，从右往左读）" if language == "ja" else ""
    return (
        f"这是{comic}里的一个气泡、一段文字或一个手写拟声词{vertical}。按阅读顺序逐字抄出图中的{script}原文，"
        "每列（或每行）一行；不要翻译，不要解释，不要抄注音假名（汉字旁的小字）。图里没有文字就只输出：无"
    )


PROMPT = (
    "图1是一部韩国条漫里一个韩文拟声词或拟态词的特写，图2是它所在的画面。"
    "请先认出图1里写的韩文是什么（看不清就说明你的判断依据），说明它在这个画面里表示什么声音、动作或情绪，"
    "然后给出最贴切、最像中文漫画里会用的中文拟声词/拟态词翻译（尽量 1–4 个字），再给 1–2 个备选。"
    "如果图1里其实不是文字（只是画面的一部分），译文写「无」。"
    "再看图1里字是怎么排的：横排（一行字，可以略微倾斜）、竖排（每个字都是正的，一个字一个字往下叠）、"
    "斜排（整行字跟着转了个大角度，字本身也是歪的或侧着的）。"
    f"再从这些字体风格里选出和图1原字笔触最像的一种（只写英文代号）：{_STYLE_LIST}。"
    "最后按这个格式各写一行（译文那一行只写一个译文，不要括号、不要备选）：\n韩文：xxx\n含义：一句话\n译文：xxx\n排列：横排/竖排/斜排"
    "\n字体：代号" + "\n" + "{spots}"
)
#: Where the same SFX is drawn several times over the close-up (a crowd clapping 짝짝 all over):
#: one box per occurrence, so the translation is lettered at each.
_SPOTS = (
    "如果图1里同一个拟声词在不同地方画了好几遍（比如一群人鼓掌，满画面都是 짝짝），再写一行「位置：」，"
    "从左到右、从上到下列出每一处的框，格式 [左,上,右,下]，坐标按图1的宽和高换算成 0 到 1000 的整数，"
    "框之间用 ; 隔开；只画了一遍就不要写这一行。"
)
_REPEATS = "如果图1里同一个拟声词在不同地方画了好几遍（比如一群人鼓掌，满画面都是 짝짝），再写一行：重复：是"
PROMPT = PROMPT.replace("{spots}", _SPOTS)
SPOTS_PROMPT = "图1是一部韩国条漫里一处拟声词或拟态词的特写，图2是它所在的画面。不用翻译。" + _SPOTS.replace(
    "再写一行", "写一行"
).replace("只画了一遍就不要写这一行。", "只画了一遍就写：位置：一处")
#: For SFX translated before Gemini reported how they look: only the arrangement and the style.
LOOK_PROMPT = (
    "图1是一部韩国条漫里一个拟声词或拟态词的特写，图2是它所在的画面。不用翻译，只看图1里的字："
    "字是怎么排的：横排（一行字，可以略微倾斜）、竖排（每个字都是正的，一个字一个字往下叠）、"
    "斜排（整行字跟着转了个大角度，字本身也是歪的或侧着的）；"
    f"再从这些字体风格里选出和原字笔触最像的一种（只写英文代号）：{_STYLE_LIST}。"
    "按这个格式各写一行：\n排列：横排/竖排/斜排\n字体：代号"
)
NOT_TEXT = {"无", "無", "（无）", "(无)", "none", "None"}


@dataclass(frozen=True)
class SfxAnswer:
    reading: str | None  # the Korean Gemini read in the picture
    meaning: str | None  # one line: what the sound or motion is in the scene
    translation: str | None  # None: Gemini says it is not lettering
    full: str  # the whole answer, for the logs
    direction: str | None = None  # horizontal / vertical / rotated, as the original lettering runs
    style: str | None = None  # ART_STYLES id closest to the original lettering
    #: Each place the same SFX is drawn (two or more), as (left, top, right, bottom) fractions of
    #: the close-up; empty when it is drawn once.
    spots: tuple[tuple[float, float, float, float], ...] = ()


def _jpeg(image: Image.Image, width: int | None = None) -> str:
    if width and image.width > width:
        image = image.resize((width, max(1, round(image.height * width / image.width))))
    buf = io.BytesIO()
    image.convert("RGB").save(buf, "JPEG", quality=92)
    return base64.b64encode(buf.getvalue()).decode()


#: Gemini formats the labels freely: 韩文：x, **韩文**：x, **韩文：** x.
_LABEL = r"{}\s*\**\s*[:：]\s*\**\s*(.+)"
#: An explanation or alternatives after the translation: 哈哈（备选：呵呵）, 慌慌 / 慌忙, 嗒嗒、啪嗒.
_ASIDE = re.compile(r"\s*(?:[（(]|备选|或译|/|／|；|、).*$")


def _line(text: str, label: str) -> str | None:
    found = re.findall(_LABEL.format(label), text)
    value = found[-1] if found else ""
    value = value.strip().strip("*「」\"'“”").strip()
    return value or None


def parse(text: str) -> SfxAnswer:
    translation = _line(text, "译文")
    if translation is not None:
        translation = _ASIDE.sub("", translation).strip().strip("*「」\"'“”").strip() or None
    if translation in NOT_TEXT:
        translation = None
    reading = _line(text, "韩文") or _line(text, "日文")
    if reading is not None:
        reading = _ASIDE.sub("", reading).strip() or None
        if reading in NOT_TEXT:
            reading = None
    arranged = _ASIDE.sub("", _line(text, "排列") or "")  # 竖排（一个字一个字往下）, 横排/斜排: the first
    hits = sorted((arranged.find(word), d) for word, d in _DIRECTIONS if word in arranged)
    direction = hits[0][1] if hits else None
    return SfxAnswer(reading, _line(text, "含义"), translation, text.strip(), direction, _style(text), spots(text))


_BOX = re.compile(r"\[\s*(\d+(?:\.\d+)?)\s*,\s*(\d+(?:\.\d+)?)\s*,\s*(\d+(?:\.\d+)?)\s*,\s*(\d+(?:\.\d+)?)\s*\]")


def spots(text: str) -> tuple[tuple[float, float, float, float], ...]:
    """The boxes on the 位置 line(s), as fractions of the close-up: two or more distinct ones, else
    none (drawn once, or nothing usable)."""
    at = text.rfind("位置")
    if at < 0:
        return ()
    boxes: list[tuple[float, float, float, float]] = []
    for match in _BOX.finditer(text[at:]):
        a, b, c, d = (min(1000.0, float(v)) / 1000 for v in match.groups())
        box = (min(a, c), min(b, d), max(a, c), max(b, d))
        if box[2] - box[0] < 0.01 or box[3] - box[1] < 0.01:
            continue
        if any(_overlap(box, other) > 0.6 for other in boxes):
            continue  # the same place listed twice
        boxes.append(box)
    return tuple(boxes) if len(boxes) >= 2 else ()


def _overlap(a: tuple[float, ...], b: tuple[float, ...]) -> float:
    w = min(a[2], b[2]) - max(a[0], b[0])
    h = min(a[3], b[3]) - max(a[1], b[1])
    if w <= 0 or h <= 0:
        return 0.0
    smaller = min((a[2] - a[0]) * (a[3] - a[1]), (b[2] - b[0]) * (b[3] - b[1]))
    return w * h / smaller


def read_answer(text: str) -> str:
    """A reading answer as text: code fences and a "nothing here" answer dropped."""
    text = text.strip().strip("`").strip()
    return "" if text in NOT_TEXT else text


def _style(text: str) -> str | None:
    """The first art style id named on the 字体 line (Gemini may add words around it)."""
    line = (_line(text, "字体") or "").lower()
    hits = sorted((line.find(k), -len(k), k) for k in ART_STYLES if k in line)  # marker-thin before marker
    return hits[0][2] if hits else None


_DIRECTIONS = (("斜", "rotated"), ("旋转", "rotated"), ("竖", "vertical"), ("横", "horizontal"))


class GeminiClient:
    def __init__(self, key: str, model: str = GEMINI_MODEL, base: str = GEMINI_BASE, timeout: float = 120.0) -> None:
        self.key, self.model, self.base, self.timeout = key, model, base.rstrip("/"), timeout
        self.image_model = os.environ.get(GEMINI_IMAGE_MODEL_ENV, "").strip() or GEMINI_IMAGE_MODEL
        self._ssl = ssl.create_default_context(cafile=certifi.where())

    def sfx(self, close_up: Image.Image, scene: Image.Image, language: str = "ko") -> SfxAnswer:
        """Read and translate one sound effect. Raises LLMUnavailable (retry later, or another
        model) or LLMRejected (the request itself is wrong: key, quota)."""
        return parse(self._ask([close_up, scene], sfx_prompt(language)))

    def read_crop(self, image: Image.Image, language: str = "ko") -> str:
        """The text of one crop, as written (lines joined by newlines; empty when there is none)."""
        buf = io.BytesIO()
        image.convert("RGB").save(buf, format="PNG")
        body = {
            "contents": [
                {
                    "role": "user",
                    "parts": [
                        {"inline_data": {"mime_type": "image/png", "data": base64.b64encode(buf.getvalue()).decode()}},
                        {"text": read_prompt(language)},
                    ],
                }
            ],
            "generationConfig": {"temperature": 0},
        }
        data = self._post(f"/models/{self.model}:generateContent", body)
        parts = (((data.get("candidates") or [{}])[0]).get("content") or {}).get("parts") or []
        return read_answer("".join(p.get("text", "") for p in parts if not p.get("thought")))

    def _ask(self, images: list[Image.Image], prompt: str) -> str:
        close_up, scene = images
        body = {
            "contents": [
                {
                    "role": "user",
                    "parts": [
                        {"text": "图1："},
                        {"inline_data": {"mime_type": "image/jpeg", "data": _jpeg(close_up)}},
                        {"text": "图2："},
                        {"inline_data": {"mime_type": "image/jpeg", "data": _jpeg(scene, SCENE_WIDTH)}},
                        {"text": prompt},
                    ],
                }
            ],
            "generationConfig": {"temperature": 0.3},
        }
        data = self._post(f"/models/{self.model}:generateContent", body)
        candidates = data.get("candidates") or []
        if not candidates:
            reason = (data.get("promptFeedback") or {}).get("blockReason", "no answer")
            raise LLMUnavailable(f"Gemini 没有回答（{reason}）")
        candidate = candidates[0]
        parts = (candidate.get("content") or {}).get("parts") or []
        text = "".join(p.get("text", "") for p in parts if not p.get("thought"))
        if not text.strip():
            raise LLMUnavailable(f"Gemini 没有回答（{candidate.get('finishReason', 'empty')}）")
        return text

    def look(self, close_up: Image.Image, scene: Image.Image, language: str = "ko") -> SfxAnswer:
        """How an already translated SFX is drawn: arrangement and closest art style only."""
        return parse(self._ask([close_up, scene], look_prompt(language)))

    def spots(self, close_up: Image.Image, scene: Image.Image, language: str = "ko") -> SfxAnswer:
        """Where the SFX is drawn, each occurrence (`SfxAnswer.spots`)."""
        return parse(self._ask([close_up, scene], spots_prompt(language)))

    def erase_text(self, image: Image.Image, model: str | None = None, prompt: str | None = None) -> Image.Image:
        """The image with its lettering removed by the image model (Nano Banana), at the model's
        own size (callers resize it back). Raises LLMUnavailable / LLMRejected."""
        buf = io.BytesIO()
        image.convert("RGB").save(buf, "PNG")
        body = {
            "contents": [
                {
                    "role": "user",
                    "parts": [
                        {"inline_data": {"mime_type": "image/png", "data": base64.b64encode(buf.getvalue()).decode()}},
                        {"text": prompt or ERASE_PROMPT},
                    ],
                }
            ],
            "generationConfig": {"responseModalities": ["IMAGE"]},
        }
        data = self._post(f"/models/{model or self.image_model}:generateContent", body)
        for candidate in data.get("candidates") or []:
            for part in (candidate.get("content") or {}).get("parts") or []:
                inline = part.get("inlineData") or part.get("inline_data")
                if inline and inline.get("data"):
                    return Image.open(io.BytesIO(base64.b64decode(inline["data"]))).convert("RGB")
        reasons = [(data.get("promptFeedback") or {}).get("blockReason")]
        reasons += [c.get("finishReason") for c in data.get("candidates") or []]
        reason = ", ".join(r for r in reasons if r and r != "STOP") or "no image"
        log.warning("Nano Banana returned no image: %s", reason)
        if reason == "no image" or any(k in reason for k in ("SAFETY", "PROHIBITED", "IMAGE_SAFETY", "OTHER")):
            # Seen on adult panels (作品W3 8화, 2026-11-15): Google's own filter, not a failure here.
            raise LLMRejected(f"Google 拒绝处理这张图（{reason}），多半是画面内容触发了它的安全策略")
        raise LLMUnavailable(f"Nano Banana 没有返回图片（{reason}）")

    def _post(self, path: str, body: dict) -> dict:
        data = json.dumps(body).encode()
        request = urllib.request.Request(
            f"{self.base}{path}", data, {"Content-Type": "application/json", "x-goog-api-key": self.key}
        )
        last = ""
        for attempt in range(RETRIES):
            try:
                with urllib.request.urlopen(request, timeout=self.timeout, context=self._ssl) as response:
                    return json.loads(response.read())
            except urllib.error.HTTPError as exc:
                message = exc.read().decode("utf-8", "replace")[:300]
                if exc.code == 429 or exc.code >= 500:
                    last = f"Gemini 返回 HTTP {exc.code}：{message}"
                else:
                    reason = {400: "（请求无效）", 401: "（密钥无效）", 403: "（无权限或密钥无效）"}.get(exc.code, "")
                    raise LLMRejected(f"Gemini 拒绝请求 HTTP {exc.code}{reason}：{message}") from None
            except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError) as exc:
                last = f"连不上 Gemini：{exc}"
            time.sleep(2.0 * (attempt + 1))
        raise LLMUnavailable(last)


def gemini_client() -> GeminiClient | None:
    """Gemini client from the environment (the app passes the Keychain value at launch); None if unset."""
    key = os.environ.get(GEMINI_KEY_ENV, "").strip()
    if not key:
        return None
    model = os.environ.get(GEMINI_MODEL_ENV, "").strip() or GEMINI_MODEL
    base = os.environ.get(GEMINI_BASE_ENV, "").strip() or GEMINI_BASE
    return GeminiClient(key, model, base)
