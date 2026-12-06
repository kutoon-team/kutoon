"""Streaming chat client with split timeouts (design borrowed from novel_translate `web/llm.py`).

Why streaming: when DeepSeek is overloaded it queues the request and keeps the connection
alive with ": keep-alive" lines, so a plain socket timeout never fires (novel_translate once
hung for tens of minutes). Streaming tells "still queued" from "generating slowly":
  first_token  max wait from sending to the first generated content
  idle         max gap between two pieces of content once generation started
  total        hard cap for the whole request
"""

from __future__ import annotations

import json
import logging
import os
import ssl
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import certifi

log = logging.getLogger(__name__)

DEEPSEEK_BASE = "https://api.deepseek.com"
DEEPSEEK_MODEL = "deepseek-chat"
DEEPSEEK_KEY_ENV = "COMIC_DEEPSEEK_API_KEY"
#: Polish/extraction model and endpoint, set in the app's Settings (any OpenAI-compatible API).
DEEPSEEK_BASE_ENV = "COMIC_DEEPSEEK_BASE"
DEEPSEEK_MODEL_ENV = "COMIC_DEEPSEEK_MODEL"
#: Polish only (user decision 2026-11-06, plan F): the thinking model writes more natural Chinese.
POLISH_MODEL_ENV = "COMIC_POLISH_MODEL"
POLISH_MODEL = "deepseek-reasoner"


def is_reasoning(model: str) -> bool:
    """Thinking models: no temperature, reasoning eats the output budget, slow first token."""
    name = model.lower()
    return "reasoner" in name or name.endswith("-r1") or "thinking" in name


class LLMUnavailable(RuntimeError):
    """Overloaded, timed out, 429/5xx: worth retrying later."""


class LLMRejected(RuntimeError):
    """The request itself was refused (bad key, no balance, bad parameters): retrying is useless."""


@dataclass
class ChatClient:
    base: str
    model: str
    key: str | None = None
    first_token: float = 75.0
    idle: float = 45.0
    socket_timeout: float = 30.0
    _ssl: ssl.SSLContext = field(default_factory=lambda: ssl.create_default_context(cafile=certifi.where()))

    @property
    def host(self) -> str:
        return self.base.split("//", 1)[-1].split("/", 1)[0]

    def chat(
        self,
        messages: list[dict[str, str]],
        *,
        json_mode: bool = False,
        total: float = 240.0,
        retries: int = 2,
        wait: float = 5.0,
        on_text: Callable[[str], None] | None = None,
        **params: Any,
    ) -> tuple[str, dict]:
        """Returns (text, usage). Retries only `LLMUnavailable`; `LLMRejected` is raised at once.

        `on_text` gets the answer received so far each time it grows (for progress reporting).
        """
        body: dict[str, Any] = {"model": self.model, "messages": messages, **params}
        if json_mode:
            body["response_format"] = {"type": "json_object"}
        for attempt in range(max(1, retries)):
            try:
                return self._once(body, total, on_text)
            except LLMUnavailable as exc:
                if attempt == retries - 1:
                    raise
                log.warning("%s unavailable (%s); retrying", self.host, exc)
                time.sleep(wait * (attempt + 1))
        raise AssertionError("unreachable")

    def chat_json(self, system: str, user: str, *, retries: int = 2, **params: Any) -> tuple[dict, dict]:
        """JSON-mode call; re-asks once when the model returns invalid JSON.

        The usual cause (novel_translate experience) is the model looping on one item until the
        output cap truncates the JSON, so the retry adds a frequency penalty.
        """
        messages = [{"role": "system", "content": system}, {"role": "user", "content": user}]
        last: Exception | None = None
        for attempt in range(max(1, retries)):
            extra = {"frequency_penalty": 0.55} if attempt else {}
            text, usage = self.chat(messages, json_mode=True, **{**params, **extra})
            try:
                parsed = json.loads(_strip_fences(text))
                if not isinstance(parsed, dict):
                    raise json.JSONDecodeError("top level is not an object", text, 0)
                return parsed, usage
            except json.JSONDecodeError as exc:
                last = exc
                log.warning("%s returned invalid JSON; asking again", self.host)
        raise LLMUnavailable(f"{self.host} 返回的不是合法 JSON：{last}")

    def _once(
        self, body: dict[str, Any], total: float, on_text: Callable[[str], None] | None = None
    ) -> tuple[str, dict]:
        data = json.dumps({**body, "stream": True, "stream_options": {"include_usage": True}}).encode()
        headers = {"Content-Type": "application/json"}
        if self.key:
            headers["Authorization"] = f"Bearer {self.key}"
        request = urllib.request.Request(self.base.rstrip("/") + "/chat/completions", data, headers)
        t0 = time.monotonic()
        try:
            context = self._ssl if self.base.startswith("https") else None
            response = urllib.request.urlopen(request, timeout=self.socket_timeout, context=context)
        except urllib.error.HTTPError as exc:
            message = exc.read().decode("utf-8", "replace")[:300]
            if exc.code == 429 or exc.code >= 500:
                raise LLMUnavailable(f"{self.host} 返回 HTTP {exc.code}：{message}") from None
            reason = {401: "（密钥无效）", 402: "（余额不足）"}.get(exc.code, "")
            raise LLMRejected(f"{self.host} 拒绝请求 HTTP {exc.code}{reason}：{message}") from None
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise LLMUnavailable(f"连不上 {self.host}：{exc}") from None

        parts: list[str] = []
        usage: dict = {}
        started: float | None = None
        last = t0
        with response:
            while True:
                now = time.monotonic()
                if started is None and now - t0 > self.first_token:
                    raise LLMUnavailable(f"{self.host} 无响应：排队 {int(now - t0)} 秒仍未开始生成")
                if started is not None and now - last > self.idle:
                    raise LLMUnavailable(f"{self.host} 生成中途卡住超过 {int(self.idle)} 秒")
                if now - t0 > total:
                    raise LLMUnavailable(f"{self.host} 请求超过 {int(total)} 秒未完成")
                try:
                    raw = response.readline()
                except (TimeoutError, OSError) as exc:
                    raise LLMUnavailable(f"{self.host} 连接中断/超时：{exc}") from None
                if not raw:
                    break
                line = raw.decode("utf-8", "replace").strip()
                if not line.startswith("data:"):
                    continue  # blank line or ": keep-alive"
                payload = line[5:].strip()
                if payload == "[DONE]":
                    break
                try:
                    chunk = json.loads(payload)
                except json.JSONDecodeError:
                    continue
                if chunk.get("error"):
                    raise LLMUnavailable(f"{self.host} 流中返回错误：{str(chunk['error'])[:300]}")
                usage = chunk.get("usage") or usage
                for choice in chunk.get("choices") or []:
                    delta = choice.get("delta") or {}
                    if delta.get("content") or delta.get("reasoning_content"):
                        started = started or time.monotonic()
                        last = time.monotonic()
                    if delta.get("content"):
                        parts.append(delta["content"])
                        if on_text is not None:
                            on_text("".join(parts))
        if started is None:
            raise LLMUnavailable(f"{self.host} 返回了空结果")
        return "".join(parts), usage


def _strip_fences(text: str) -> str:
    text = text.strip()
    if text.startswith("```"):
        text = text.split("\n", 1)[1] if "\n" in text else ""
        text = text.rsplit("```", 1)[0]
    return text.strip()


def deepseek_client() -> ChatClient | None:
    """DeepSeek client from the environment (the app passes the Keychain value at launch); None if unset."""
    key = os.environ.get(DEEPSEEK_KEY_ENV, "").strip()
    if not key:
        return None
    base = os.environ.get(DEEPSEEK_BASE_ENV, "").strip().rstrip("/") or DEEPSEEK_BASE
    model = os.environ.get(DEEPSEEK_MODEL_ENV, "").strip() or DEEPSEEK_MODEL
    return ChatClient(base=base, model=model, key=key)


def polish_client() -> ChatClient | None:
    """The polish model (same key and endpoint as `deepseek_client`); thinking models get longer waits."""
    client = deepseek_client()
    if client is None:
        return None
    model = os.environ.get(POLISH_MODEL_ENV, "").strip() or POLISH_MODEL
    if is_reasoning(model):
        return ChatClient(base=client.base, model=model, key=client.key, first_token=300.0, idle=120.0)
    return ChatClient(base=client.base, model=model, key=client.key)
