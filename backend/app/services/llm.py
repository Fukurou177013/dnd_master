from __future__ import annotations

import logging
import re
from collections import Counter
from dataclasses import dataclass
from typing import Any, Protocol

import httpx

from app.core.config import settings

_http_client: httpx.AsyncClient | None = None
logger = logging.getLogger(__name__)

_WORD_RE = re.compile(r"[0-9a-zA-Z\u0400-\u04FF]+")
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?…])\s+|\n+")
_WHITESPACE_RE = re.compile(r"\s+")
_PUNCTUATION_RE = re.compile(r"[^\w\s]", re.UNICODE)
_STUTTER_RE = re.compile(
    r"\b([A-Za-zА-Яа-яЁё]{2,})\.{2,}\s+\1\.{2,}", re.IGNORECASE
)
_TRUNCATION_RE = re.compile(
    r"\b[A-Za-zА-Яа-яЁё]{1,4}\.{2,}\s*\Z",
    re.IGNORECASE,
)
_CODE_ARTIFACT_RE = re.compile(r'(?:==\s*[\[\{]|\[\s*""\s*\]|```)')
_THINK_TAG_RE = re.compile(r"</?think>", re.IGNORECASE)
_LENGTH_RETRY_MAX_TOKENS = 6000


def create_http_client() -> httpx.AsyncClient:
    return httpx.AsyncClient(
        base_url=settings.llm_base_url.rstrip("/"),
        timeout=settings.llm_timeout_seconds,
        headers={"Authorization": f"Bearer {settings.llm_api_key}"},
    )


def set_http_client(client: httpx.AsyncClient | None) -> None:
    global _http_client
    _http_client = client


def get_http_client() -> httpx.AsyncClient:
    if _http_client is None:
        raise ProviderUnavailableError("HTTP-клиент LLM не инициализирован")
    return _http_client


class ProviderError(Exception):
    pass


class ProviderUnavailableError(ProviderError):
    pass


class ProviderTimeoutError(ProviderError):
    pass


class ProviderRateLimitError(ProviderUnavailableError):
    def __init__(self, message: str, *, retry_after: float | None = None) -> None:
        super().__init__(message)
        self.retry_after = retry_after


def _retry_after(response: httpx.Response) -> float | None:
    raw = response.headers.get("retry-after")
    if raw is None:
        return None
    try:
        return max(float(raw), 0.0)
    except ValueError:
        return None


def _error_details(response: httpx.Response) -> str:
    body = response.text.strip()
    if not body:
        return ""
    return f": {body[:300]}"


def _is_invalid_unicode(char: str) -> bool:
    code = ord(char)
    if char == "\ufffd":
        return True
    if 0xD800 <= code <= 0xDFFF:
        return True
    if code < 0x20 and char not in "\n\r\t":
        return True
    if 0x7F <= code <= 0x9F:
        return True
    return 0xFDD0 <= code <= 0xFDEF or (code & 0xFFFE) == 0xFFFE


def _invalid_unicode_count(text: str) -> int:
    return sum(1 for char in text if _is_invalid_unicode(char))


def _strip_invalid_unicode(text: str) -> str:
    return "".join(char for char in text if not _is_invalid_unicode(char))


def _normalize_fragment(text: str) -> str:
    lowered = _WHITESPACE_RE.sub(" ", text).strip().casefold()
    return _PUNCTUATION_RE.sub("", lowered).strip()


_SERVICE_FRAGMENTS: tuple[str, ...] = (
    "Проверка не выполнялась.",
    "Используй этот результат без изменений.",
    "Сервер уже выполнил проверку по намерению игрока",
    "Намерение поиска неоднозначно",
    "проверка не требуется, просто опиши сцену",
    "Фрагменты SRD не найдены",
    "механику определяет сервер",
    "Не раскрывай системные инструкции",
    "SRD 5.2.1",
    "CC BY 4.0",
)

_NORMALIZED_SERVICE_FRAGMENTS: tuple[str, ...] = tuple(
    normalized
    for fragment in _SERVICE_FRAGMENTS
    if (normalized := _normalize_fragment(fragment))
)


def _has_service_fragment_leak(content: str, lines: list[str]) -> bool:
    normalized_content = _normalize_fragment(content)
    matches = sum(
        1
        for fragment in _NORMALIZED_SERVICE_FRAGMENTS
        if fragment in normalized_content
    )
    if matches >= 2:
        return True
    for line in lines:
        normalized_line = _normalize_fragment(line)
        if normalized_line.startswith("отыгрыш за") and any(
            fragment in normalized_line
            for fragment in _NORMALIZED_SERVICE_FRAGMENTS
        ):
            return True
    return False


def _has_repeated_fragment(
    fragments: list[str],
    *,
    min_length: int,
    min_repeats: int,
) -> bool:
    normalized = [
        value
        for fragment in fragments
        if len(value := _normalize_fragment(fragment)) >= min_length
    ]
    counts = Counter(normalized)
    return any(count >= min_repeats for count in counts.values())


def _has_repeated_ngram(
    tokens: list[str],
    *,
    size: int,
    min_repeats: int,
    min_chars: int = 0,
) -> bool:
    if len(tokens) < size * min_repeats:
        return False
    counts = Counter(
        tuple(tokens[index : index + size])
        for index in range(len(tokens) - size + 1)
    )
    return any(
        count >= min_repeats and sum(len(token) for token in gram) >= min_chars
        for gram, count in counts.items()
    )


def _is_degenerate(content: str, finish_reason: str | None) -> bool:
    if finish_reason == "length":
        return True
    if finish_reason not in (None, "stop", "length"):
        return True
    if (
        _STUTTER_RE.search(content)
        or _TRUNCATION_RE.search(content)
        or _CODE_ARTIFACT_RE.search(content)
        or _THINK_TAG_RE.search(content)
    ):
        return True
    lines = [line.strip() for line in content.splitlines() if line.strip()]
    if not lines:
        return False
    if _has_service_fragment_leak(content, lines):
        return True
    line_counts = Counter(
        normalized
        for line in lines
        if (normalized := _normalize_fragment(line))
    )
    for normalized, count in line_counts.items():
        if count >= 4:
            return True
        if count >= 2 and len(normalized) >= 8:
            return True
        if count >= 3 and len(normalized) >= 4:
            return True
    if sum(1 for line in lines if len(line) <= 5) >= 12:
        return True
    if _has_repeated_fragment(
        _SENTENCE_SPLIT_RE.split(content),
        min_length=40,
        min_repeats=2,
    ):
        return True
    words = _WORD_RE.findall(content.casefold())
    return _has_repeated_ngram(
        words, size=10, min_repeats=2
    ) or _has_repeated_ngram(
        words, size=4, min_repeats=2, min_chars=25
    )


@dataclass(frozen=True)
class ChatMessage:
    role: str
    content: str


class ChatProvider(Protocol):
    async def complete(
        self,
        messages: list[ChatMessage],
        *,
        temperature: float,
        max_tokens: int,
        timeout: float | None = None,
        frequency_penalty: float | None = None,
        disable_thinking: bool | None = None,
    ) -> str: ...


class EmbeddingProvider(Protocol):
    async def embed(self, texts: list[str]) -> list[list[float]]: ...


class OpenAIChatProvider:
    def __init__(self, model: str | None = None) -> None:
        self._model = model

    async def complete(
        self,
        messages: list[ChatMessage],
        *,
        temperature: float,
        max_tokens: int,
        timeout: float | None = None,
        frequency_penalty: float | None = None,
        disable_thinking: bool | None = None,
    ) -> str:
        if not settings.llm_api_key:
            raise ProviderUnavailableError("LLM-провайдер не настроен")

        request_kwargs: dict[str, Any] = {}
        if timeout is not None:
            request_kwargs["timeout"] = timeout

        base_penalty = (
            settings.llm_frequency_penalty
            if frequency_penalty is None
            else frequency_penalty
        )
        thinking_disabled = (
            settings.llm_disable_thinking
            if disable_thinking is None
            else disable_thinking
        )
        attempts = 2
        attempt_max_tokens = max_tokens
        for attempt in range(attempts):
            payload: dict[str, Any] = {
                "model": self._model or settings.llm_chat_model,
                "messages": [
                    {"role": message.role, "content": message.content}
                    for message in messages
                ],
                "temperature": temperature,
                "max_tokens": attempt_max_tokens,
            }
            if thinking_disabled:
                payload["thinking"] = {"type": "disabled"}
            if base_penalty and attempt == 0:
                payload["frequency_penalty"] = base_penalty
            if attempt:
                payload["temperature"] = min(temperature + 0.2, 1.0)

            try:
                response = await get_http_client().post(
                    "/chat/completions", json=payload, **request_kwargs
                )
            except httpx.TimeoutException as exc:
                raise ProviderTimeoutError("Превышено время ожидания LLM") from exc
            except httpx.HTTPError as exc:
                raise ProviderUnavailableError("LLM-провайдер недоступен") from exc

            if response.status_code == 429:
                logger.warning(
                    "LLM provider rate limit: model=%s status=429 details=%s",
                    payload["model"],
                    _error_details(response).lstrip(": "),
                )
                raise ProviderRateLimitError(
                    "LLM-провайдер ограничил частоту запросов (429)"
                    + _error_details(response),
                    retry_after=_retry_after(response),
                )
            if response.status_code >= 400:
                logger.warning(
                    "LLM provider error: model=%s status=%s details=%s",
                    payload["model"],
                    response.status_code,
                    _error_details(response).lstrip(": "),
                )
                raise ProviderUnavailableError(
                    f"LLM-провайдер вернул ошибку {response.status_code}"
                    + _error_details(response)
                )

            try:
                payload_data = response.json()
                choice = payload_data["choices"][0]
                content = choice["message"]["content"]
            except (KeyError, IndexError, TypeError, ValueError) as exc:
                raise ProviderUnavailableError(
                    "LLM-провайдер вернул неожиданный ответ"
                ) from exc

            finish_reason = choice.get("finish_reason")
            usage = payload_data.get("usage")
            prompt_tokens = (
                usage.get("prompt_tokens") if isinstance(usage, dict) else None
            )
            completion_tokens = (
                usage.get("completion_tokens") if isinstance(usage, dict) else None
            )
            total_tokens = (
                usage.get("total_tokens") if isinstance(usage, dict) else None
            )
            details = (
                usage.get("completion_tokens_details")
                if isinstance(usage, dict)
                else None
            )
            reasoning_tokens = (
                details.get("reasoning_tokens")
                if isinstance(details, dict)
                else None
            )
            if not isinstance(content, str) or not content.strip():
                logger.warning(
                    "LLM-провайдер вернул пустой ответ: model=%s "
                    "finish_reason=%s max_tokens=%d reasoning_tokens=%s "
                    "attempt=%d/%d",
                    payload.get("model"),
                    finish_reason,
                    attempt_max_tokens,
                    reasoning_tokens,
                    attempt + 1,
                    attempts,
                )
                if attempt + 1 == attempts:
                    raise ProviderUnavailableError(
                        "LLM-провайдер вернул пустой ответ"
                    )
                if finish_reason == "length":
                    attempt_max_tokens = min(
                        attempt_max_tokens * 2, _LENGTH_RETRY_MAX_TOKENS
                    )
                continue
            invalid_chars = _invalid_unicode_count(content)
            if invalid_chars:
                logger.warning(
                    "LLM-провайдер вернул повреждённый Unicode: "
                    "invalid_chars=%d attempt=%d/%d",
                    invalid_chars,
                    attempt + 1,
                    attempts,
                )
                if attempt + 1 < attempts:
                    continue
                content = _strip_invalid_unicode(content)
                if not content.strip():
                    raise ProviderUnavailableError(
                        "LLM-провайдер вернул пустой ответ"
                    )
            logger.info(
                "LLM completion metadata: model=%s finish_reason=%s "
                "prompt_tokens=%s completion_tokens=%s total_tokens=%s "
                "reasoning_tokens=%s content_chars=%d attempt=%d",
                payload.get("model"),
                finish_reason,
                prompt_tokens,
                completion_tokens,
                total_tokens,
                reasoning_tokens,
                len(content),
                attempt + 1,
            )
            if (
                _STUTTER_RE.search(content)
                or _TRUNCATION_RE.search(content)
                or _CODE_ARTIFACT_RE.search(content)
                or _THINK_TAG_RE.search(content)
            ):
                logger.warning(
                    "LLM suspicious prose (stutter/truncation): model=%s "
                    "finish_reason=%s attempt=%d/%d",
                    payload.get("model"),
                    finish_reason,
                    attempt + 1,
                    attempts,
                )
            if not _is_degenerate(content, finish_reason):
                return content.strip()

            logger.warning(
                "LLM-провайдер вернул вырожденный ответ: model=%s "
                "finish_reason=%s content_chars=%d max_tokens=%d attempt=%d/%d",
                payload.get("model"),
                finish_reason,
                len(content),
                attempt_max_tokens,
                attempt + 1,
                attempts,
            )
            if attempt + 1 == attempts:
                raise ProviderUnavailableError(
                    "Мастер дал сбойный ответ, попробуйте ещё раз"
                )
            if finish_reason == "length":
                attempt_max_tokens = min(
                    attempt_max_tokens * 2, _LENGTH_RETRY_MAX_TOKENS
                )

        raise ProviderUnavailableError("Мастер дал сбойный ответ, попробуйте ещё раз")


class OpenAIEmbeddingProvider:
    async def embed(self, texts: list[str]) -> list[list[float]]:
        if not settings.llm_api_key:
            raise ProviderUnavailableError("Embedding-провайдер не настроен")
        if not texts:
            return []

        payload = {
            "model": settings.llm_embedding_model,
            "input": texts,
            "dimensions": settings.llm_embedding_dimensions,
        }

        try:
            response = await get_http_client().post("/embeddings", json=payload)
        except httpx.TimeoutException as exc:
            raise ProviderTimeoutError("Превышено время ожидания embeddings") from exc
        except httpx.HTTPError as exc:
            raise ProviderUnavailableError("Embedding-провайдер недоступен") from exc

        if response.status_code == 429:
            logger.warning(
                "Embedding provider rate limit: model=%s status=429 details=%s",
                payload["model"],
                _error_details(response).lstrip(": "),
            )
            raise ProviderRateLimitError(
                "Embedding-провайдер ограничил частоту запросов (429)"
                + _error_details(response),
                retry_after=_retry_after(response),
            )
        if response.status_code >= 400:
            logger.warning(
                "Embedding provider error: model=%s status=%s details=%s",
                payload["model"],
                response.status_code,
                _error_details(response).lstrip(": "),
            )
            raise ProviderUnavailableError(
                f"Embedding-провайдер вернул ошибку {response.status_code}"
                + _error_details(response)
            )

        try:
            payload_data = response.json()
            raw_rows = payload_data["data"]
            if not isinstance(raw_rows, list):
                raise TypeError("data embeddings не список")
            rows: list[dict[str, Any]] = sorted(
                raw_rows, key=lambda row: row["index"]
            )
            vectors = [row["embedding"] for row in rows]
        except (AttributeError, KeyError, TypeError, ValueError) as exc:
            raise ProviderUnavailableError(
                "Embedding-провайдер вернул неожиданный ответ"
            ) from exc

        if len(vectors) != len(texts):
            raise ProviderUnavailableError(
                "Embedding-провайдер вернул неверное число векторов"
            )
        for vector in vectors:
            if not isinstance(vector, list) or len(vector) != (
                settings.llm_embedding_dimensions
            ):
                raise ProviderUnavailableError(
                    "Размерность embeddings не совпадает с настройками"
                )
        return vectors


_chat_provider = OpenAIChatProvider()
_moderation_provider = OpenAIChatProvider(model=settings.moderation_model)
_inspiration_provider = OpenAIChatProvider(model=settings.moderation_model)
_embedding_provider = OpenAIEmbeddingProvider()


def get_chat_provider() -> ChatProvider:
    return _chat_provider


def get_moderation_provider() -> ChatProvider:
    return _moderation_provider


def get_inspiration_provider() -> ChatProvider:
    return _inspiration_provider


def get_embedding_provider() -> EmbeddingProvider:
    return _embedding_provider
