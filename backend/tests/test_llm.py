import json
import logging

import httpx
import pytest

from app.core.config import settings
from app.services.llm import (
    ChatMessage,
    OpenAIChatProvider,
    OpenAIEmbeddingProvider,
    ProviderRateLimitError,
    ProviderUnavailableError,
    _is_degenerate,
    set_http_client,
)


def _response() -> httpx.Response:
    return httpx.Response(
        200,
        json={
            "choices": [
                {"message": {"content": "ok"}, "finish_reason": "stop"}
            ],
            "usage": {"completion_tokens": 1},
        },
    )


class _CaptureTransport(httpx.AsyncBaseTransport):
    def __init__(self, handler) -> None:
        self._handler = handler

    async def handle_async_request(
        self, request: httpx.Request
    ) -> httpx.Response:
        return self._handler(request)


class _SequenceTransport(httpx.AsyncBaseTransport):
    def __init__(self, responses: list[httpx.Response]) -> None:
        self._responses = list(responses)
        self.requests: list[dict] = []

    async def handle_async_request(
        self, request: httpx.Request
    ) -> httpx.Response:
        self.requests.append(json.loads(request.content))
        return self._responses.pop(0)


@pytest.mark.parametrize(
    ("disable_thinking", "has_thinking"),
    [(True, True), (False, False)],
)
async def test_chat_payload_controls_thinking(
    disable_thinking: bool,
    has_thinking: bool,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "llm_disable_thinking", disable_thinking)
    seen: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen.update(json.loads(request.content))
        return _response()

    client = httpx.AsyncClient(
        base_url="https://example.test/v1",
        transport=_CaptureTransport(handler),
    )
    set_http_client(client)
    try:
        result = await OpenAIChatProvider().complete(
            [ChatMessage(role="user", content="hi")],
            temperature=0.5,
            max_tokens=100,
        )
    finally:
        set_http_client(None)
        await client.aclose()

    assert result == "ok"
    assert ("thinking" in seen) is has_thinking
    if has_thinking:
        assert seen["thinking"] == {"type": "disabled"}
    assert seen["temperature"] == 0.5
    assert seen["max_tokens"] == 100


async def test_explicit_disable_thinking_override_controls_payload(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "llm_disable_thinking", True)
    seen: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen.update(json.loads(request.content))
        return _response()

    client = httpx.AsyncClient(
        base_url="https://example.test/v1",
        transport=_CaptureTransport(handler),
    )
    set_http_client(client)
    try:
        await OpenAIChatProvider().complete(
            [ChatMessage(role="user", content="hi")],
            temperature=0.5,
            max_tokens=100,
            disable_thinking=False,
        )
    finally:
        set_http_client(None)
        await client.aclose()

    assert "thinking" not in seen


async def test_completion_metadata_logs_model_and_tokens(
    caplog: pytest.LogCaptureFixture,
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "choices": [
                    {"message": {"content": "ok"}, "finish_reason": "stop"}
                ],
                "usage": {
                    "prompt_tokens": 11,
                    "completion_tokens": 3,
                    "total_tokens": 14,
                },
            },
        )

    client = httpx.AsyncClient(
        base_url="https://example.test/v1",
        transport=_CaptureTransport(handler),
    )
    set_http_client(client)
    try:
        with caplog.at_level(logging.INFO, logger="app.services.llm"):
            await OpenAIChatProvider(model="glm-5.3-flash").complete(
                [ChatMessage(role="user", content="hi")],
                temperature=0.5,
                max_tokens=100,
            )
    finally:
        set_http_client(None)
        await client.aclose()

    assert "model=glm-5.3-flash" in caplog.text
    assert "prompt_tokens=11" in caplog.text
    assert "total_tokens=14" in caplog.text


async def test_moderation_provider_overrides_model_and_timeout(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "llm_disable_thinking", True)
    seen: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen.update(json.loads(request.content))
        seen["timeout"] = request.extensions.get("timeout")
        return _response()

    client = httpx.AsyncClient(
        base_url="https://example.test/v1",
        transport=_CaptureTransport(handler),
    )
    set_http_client(client)
    try:
        await OpenAIChatProvider(model="glm-5.3-flash").complete(
            [ChatMessage(role="system", content="classify")],
            temperature=0.0,
            max_tokens=200,
            timeout=15.0,
        )
    finally:
        set_http_client(None)
        await client.aclose()

    assert seen["model"] == "glm-5.3-flash"
    assert seen["thinking"] == {"type": "disabled"}
    assert seen["timeout"]["read"] == 15.0


async def test_embedding_429_is_rate_limit_with_retry_after() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            429,
            headers={"Retry-After": "12"},
            json={"error": {"message": "rate limited"}},
        )

    client = httpx.AsyncClient(
        base_url="https://example.test/v1",
        transport=_CaptureTransport(handler),
    )
    set_http_client(client)
    try:
        with pytest.raises(ProviderRateLimitError) as excinfo:
            await OpenAIEmbeddingProvider().embed(["alpha"])
    finally:
        set_http_client(None)
        await client.aclose()

    assert excinfo.value.retry_after == 12.0
    assert "429" in str(excinfo.value)
    assert "rate limited" in str(excinfo.value)


@pytest.mark.parametrize(
    "payload",
    [
        {"data": {"unexpected": "object"}},
        {"data": [{"index": 0, "embedding": None}]},
        {"data": "oops"},
    ],
)
async def test_embedding_unexpected_shape_is_provider_error(
    payload: dict,
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=payload)

    client = httpx.AsyncClient(
        base_url="https://example.test/v1",
        transport=_CaptureTransport(handler),
    )
    set_http_client(client)
    try:
        with pytest.raises(ProviderUnavailableError):
            await OpenAIEmbeddingProvider().embed(["alpha"])
    finally:
        set_http_client(None)
        await client.aclose()


def _completion(content: str, finish_reason: str = "stop") -> httpx.Response:
    return httpx.Response(
        200,
        json={
            "choices": [
                {"message": {"content": content}, "finish_reason": finish_reason}
            ],
            "usage": {"completion_tokens": len(content)},
        },
    )


async def test_degenerate_repetition_is_retried(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "llm_frequency_penalty", 0.4)
    repeated = "— Ну? — Гвоздь подбадривает.\n" * 4
    transport = _SequenceTransport(
        [_completion(repeated), _completion("Чистый ответ мастера.")]
    )
    client = httpx.AsyncClient(
        base_url="https://example.test/v1", transport=transport
    )
    set_http_client(client)
    try:
        result = await OpenAIChatProvider().complete(
            [ChatMessage(role="user", content="hi")],
            temperature=0.5,
            max_tokens=800,
        )
    finally:
        set_http_client(None)
        await client.aclose()

    assert result == "Чистый ответ мастера."
    assert len(transport.requests) == 2
    assert transport.requests[0]["frequency_penalty"] == 0.4
    assert transport.requests[0]["temperature"] == 0.5
    assert "frequency_penalty" not in transport.requests[1]
    assert transport.requests[1]["temperature"] == 0.7


async def test_explicit_zero_frequency_penalty_is_not_sent(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "llm_frequency_penalty", 0.4)
    transport = _SequenceTransport([_completion("Чистый ответ мастера.")])
    client = httpx.AsyncClient(
        base_url="https://example.test/v1", transport=transport
    )
    set_http_client(client)
    try:
        result = await OpenAIChatProvider().complete(
            [ChatMessage(role="user", content="hi")],
            temperature=0.5,
            max_tokens=800,
            frequency_penalty=0.0,
        )
    finally:
        set_http_client(None)
        await client.aclose()

    assert result == "Чистый ответ мастера."
    assert len(transport.requests) == 1
    assert "frequency_penalty" not in transport.requests[0]


async def test_replacement_character_is_retried() -> None:
    broken = "Коза вздрогн\ufffdла и забилась под навес."
    clean = "Коза вздрогнула и забилась под навес."
    transport = _SequenceTransport(
        [_completion(broken), _completion(clean)]
    )
    client = httpx.AsyncClient(
        base_url="https://example.test/v1", transport=transport
    )
    set_http_client(client)
    try:
        result = await OpenAIChatProvider().complete(
            [ChatMessage(role="user", content="hi")],
            temperature=0.5,
            max_tokens=800,
        )
    finally:
        set_http_client(None)
        await client.aclose()

    assert result == clean
    assert "\ufffd" not in result
    assert len(transport.requests) == 2


async def test_replacement_character_is_stripped_after_retry() -> None:
    transport = _SequenceTransport(
        [
            _completion("Первый ответ\ufffd"),
            _completion("Второй ответ\ufffd"),
        ]
    )
    client = httpx.AsyncClient(
        base_url="https://example.test/v1", transport=transport
    )
    set_http_client(client)
    try:
        result = await OpenAIChatProvider().complete(
            [ChatMessage(role="user", content="hi")],
            temperature=0.5,
            max_tokens=800,
        )
    finally:
        set_http_client(None)
        await client.aclose()

    assert result == "Второй ответ"
    assert "\ufffd" not in result
    assert len(transport.requests) == 2


async def test_repeated_sentence_is_retried() -> None:
    repeated = (
        "Вы видите тёмный коридор и слышите шаги за спиной. "
        "Вы видите тёмный коридор и слышите шаги за спиной."
    )
    transport = _SequenceTransport(
        [_completion(repeated), _completion("Чистый ответ мастера.")]
    )
    client = httpx.AsyncClient(
        base_url="https://example.test/v1", transport=transport
    )
    set_http_client(client)
    try:
        result = await OpenAIChatProvider().complete(
            [ChatMessage(role="user", content="hi")],
            temperature=0.5,
            max_tokens=800,
        )
    finally:
        set_http_client(None)
        await client.aclose()

    assert result == "Чистый ответ мастера."
    assert len(transport.requests) == 2


async def test_repeated_phrase_inside_new_sentences_is_retried() -> None:
    repeated = (
        "Стены коридора покрыты мхом, а факелы давно погасли и пахнут "
        "сыростью. Впереди стены коридора покрыты мхом, а факелы давно "
        "погасли и пахнут сыростью."
    )
    transport = _SequenceTransport(
        [_completion(repeated), _completion("Чистый ответ мастера.")]
    )
    client = httpx.AsyncClient(
        base_url="https://example.test/v1", transport=transport
    )
    set_http_client(client)
    try:
        result = await OpenAIChatProvider().complete(
            [ChatMessage(role="user", content="hi")],
            temperature=0.5,
            max_tokens=800,
        )
    finally:
        set_http_client(None)
        await client.aclose()

    assert result == "Чистый ответ мастера."
    assert len(transport.requests) == 2


async def test_varied_narrative_is_not_degenerate() -> None:
    answer = (
        "Дождь стучит по черепице, и внизу гудит таверна. "
        "За окном мелькает фонарь, а на столе лежит записка с незнакомой "
        "печатью.\n\n"
        "Хозяин поднимает глаза и спрашивает, что вы будете делать дальше."
    )
    transport = _SequenceTransport([_completion(answer)])
    client = httpx.AsyncClient(
        base_url="https://example.test/v1", transport=transport
    )
    set_http_client(client)
    try:
        result = await OpenAIChatProvider().complete(
            [ChatMessage(role="user", content="hi")],
            temperature=0.5,
            max_tokens=800,
        )
    finally:
        set_http_client(None)
        await client.aclose()

    assert result == answer
    assert len(transport.requests) == 1


def test_duplicated_footer_line_is_degenerate() -> None:
    answer = (
        "Багор — это длинный шест с крюком.\n\n"
        "**Твоё действие?****\n\n"
        "**Твоё действие?**"
    )
    assert _is_degenerate(answer, "stop") is True


def test_repeated_phrase_loop_inside_sentence_is_degenerate() -> None:
    answer = (
        "Ты обыскиваешь сторожку. Снаружи раз обыск сторожки продолжается "
        "обыск сторожки продолжается обыск сторожки продолжается обыск."
    )
    assert _is_degenerate(answer, "stop") is True


def test_repeated_short_sentence_loop_is_degenerate() -> None:
    answer = (
        "Голос сказал: «Двенадцать лет солдатской службы... "
        "Двенадцать лет солдатской службы...»"
    )
    assert _is_degenerate(answer, "stop") is True


def test_repeated_short_wait_lines_are_degenerate() -> None:
    answer = (
        "| Боец | Инициатива |\n|---|---|\n| Сэр Калоглот | **17** |\n\n"
        "Wait...\n\n"
        "Таблица сбилась.\n\n"
        "Wait...\n\n"
        "Что за бред я несу?\n\n"
        "Wait..."
    )
    assert _is_degenerate(answer, "stop") is True


def test_single_footer_line_is_not_degenerate() -> None:
    answer = "Багор — это длинный шест с крюком.\n\n**Твоё действие?**"
    assert _is_degenerate(answer, "stop") is False


def test_degenerate_footer_with_service_fragments_is_rejected() -> None:
    answer = (
        "Ты выходишь под дождь и слышишь шаги за спиной.\n\n"
        "*Отыгрыш за Теста: уровень механика не выдумывается сервер "
        "определяет сложность D&D 5e SRD 5.2.1 CC BY 4.0 механику "
        "определяет сервер*"
    )
    assert _is_degenerate(answer, "stop") is True


def test_two_service_fragments_outside_footer_are_rejected() -> None:
    answer = (
        "Я не выдумываю правила: механику определяет сервер. "
        "Проверка не выполнялась, поэтому просто опиши сцену."
    )
    assert _is_degenerate(answer, "stop") is True


def test_single_service_quote_is_not_degenerate() -> None:
    answer = (
        "Сервер передал мне только служебную строку: "
        "«Проверка не выполнялась.» Дальше я описываю сцену сам."
    )
    assert _is_degenerate(answer, "stop") is False


def test_latin_spell_names_are_not_degenerate() -> None:
    answer = (
        "Ты бросаешь Eldritch Blast в сыщика, а Hex искажает его тень. "
        "Заклинание срывается с губ, и в воздухе пахнет серой."
    )
    assert _is_degenerate(answer, "stop") is False


def test_plain_footer_without_service_fragments_is_allowed() -> None:
    answer = (
        "Дождь стихает.\n\n"
        "*Отыгрыш за Теста: уровень 1 Warlock (Wayfarer). "
        "Твои навыки — Insight и Stealth.*"
    )
    assert _is_degenerate(answer, "stop") is False


def test_stutter_and_truncated_fragment_are_degenerate() -> None:
    answer = (
        "*Стекло мутнеет их... их... ихний. Простите. Стекло мутнеет...*\n\n"
        "Но если вас это раздражает как читателя — могу при...\n\n"
        "*Что делаете?*"
    )
    assert _is_degenerate(answer, "stop") is True


def test_unexpected_finish_reason_is_degenerate() -> None:
    assert _is_degenerate("Связный ответ мастера.", "content_filter") is True


def test_code_artifact_tail_is_degenerate() -> None:
    answer = (
        "Твой конь рвётся из стреножения, и ты слышишь шум в низине "
        "rel==[\"\"]"
    )
    assert _is_degenerate(answer, "stop") is True


def test_think_tag_leak_is_degenerate() -> None:
    answer = "Ты садишься у очага и слушаешь жрицу.</think>Ты садишься у очага."
    assert _is_degenerate(answer, "stop") is True


def test_coherent_meta_answer_is_not_degenerate() -> None:
    answer = (
        "«Ихний» — простонародная форма, которую я дал Козлу для его речи. "
        "Если хотите, заменю на «их» и вернусь к сцене.\n\n*Что делаете?*"
    )
    assert _is_degenerate(answer, "stop") is False


async def test_service_fragment_leak_raises_after_retry() -> None:
    leak = (
        "Ты выходишь под дождь.\n\n"
        "*Отыгрыш за Теста: механику определяет сервер "
        "SRD 5.2.1 CC BY 4.0*"
    )
    transport = _SequenceTransport([_completion(leak), _completion(leak)])
    client = httpx.AsyncClient(
        base_url="https://example.test/v1", transport=transport
    )
    set_http_client(client)
    try:
        with pytest.raises(ProviderUnavailableError, match="сбойный"):
            await OpenAIChatProvider().complete(
                [ChatMessage(role="user", content="hi")],
                temperature=0.5,
                max_tokens=800,
            )
    finally:
        set_http_client(None)
        await client.aclose()

    assert len(transport.requests) == 2


async def test_provider_error_logs_model_status_and_details(
    caplog: pytest.LogCaptureFixture,
) -> None:
    transport = _SequenceTransport(
        [
            httpx.Response(
                400,
                json={
                    "error": {
                        "code": "inference_failed",
                        "message": "Endpoint is unavailable.",
                    }
                },
            )
        ]
    )
    client = httpx.AsyncClient(
        base_url="https://example.test/v1", transport=transport
    )
    set_http_client(client)
    try:
        with caplog.at_level(logging.WARNING), pytest.raises(
            ProviderUnavailableError
        ):
            await OpenAIChatProvider().complete(
                [ChatMessage(role="user", content="hi")],
                temperature=0.55,
                max_tokens=800,
            )
    finally:
        set_http_client(None)
        await client.aclose()

    assert "LLM provider error" in caplog.text
    assert settings.llm_chat_model in caplog.text
    assert "400" in caplog.text
    assert "inference_failed" in caplog.text


async def test_length_truncated_response_retries_with_larger_budget() -> None:
    transport = _SequenceTransport(
        [
            _completion("История обрывается на полуслове", "length"),
            _completion("Полный ответ мастера.", "stop"),
        ]
    )
    client = httpx.AsyncClient(
        base_url="https://example.test/v1", transport=transport
    )
    set_http_client(client)
    try:
        result = await OpenAIChatProvider().complete(
            [ChatMessage(role="user", content="hi")],
            temperature=0.55,
            max_tokens=800,
        )
    finally:
        set_http_client(None)
        await client.aclose()

    assert result == "Полный ответ мастера."
    assert len(transport.requests) == 2
    assert transport.requests[0]["max_tokens"] == 800
    assert transport.requests[1]["max_tokens"] == 1600


async def test_empty_content_on_length_retries_with_larger_budget() -> None:
    transport = _SequenceTransport(
        [
            _completion("", "length"),
            _completion("Полный ответ мастера.", "stop"),
        ]
    )
    client = httpx.AsyncClient(
        base_url="https://example.test/v1", transport=transport
    )
    set_http_client(client)
    try:
        result = await OpenAIChatProvider().complete(
            [ChatMessage(role="user", content="hi")],
            temperature=0.55,
            max_tokens=800,
        )
    finally:
        set_http_client(None)
        await client.aclose()

    assert result == "Полный ответ мастера."
    assert len(transport.requests) == 2
    assert transport.requests[0]["max_tokens"] == 800
    assert transport.requests[1]["max_tokens"] == 1600


async def test_empty_content_retries_once() -> None:
    transport = _SequenceTransport(
        [
            _completion("   ", "stop"),
            _completion("Полный ответ мастера.", "stop"),
        ]
    )
    client = httpx.AsyncClient(
        base_url="https://example.test/v1", transport=transport
    )
    set_http_client(client)
    try:
        result = await OpenAIChatProvider().complete(
            [ChatMessage(role="user", content="hi")],
            temperature=0.55,
            max_tokens=800,
        )
    finally:
        set_http_client(None)
        await client.aclose()

    assert result == "Полный ответ мастера."
    assert len(transport.requests) == 2
    assert transport.requests[1]["max_tokens"] == 800


async def test_empty_content_raises_after_retry() -> None:
    transport = _SequenceTransport(
        [
            _completion("", "length"),
            _completion("", "length"),
        ]
    )
    client = httpx.AsyncClient(
        base_url="https://example.test/v1", transport=transport
    )
    set_http_client(client)
    try:
        with pytest.raises(ProviderUnavailableError, match="пустой"):
            await OpenAIChatProvider().complete(
                [ChatMessage(role="user", content="hi")],
                temperature=0.55,
                max_tokens=800,
            )
    finally:
        set_http_client(None)
        await client.aclose()

    assert len(transport.requests) == 2
    assert transport.requests[1]["max_tokens"] == 1600


async def test_truncated_response_raises_after_retry() -> None:
    transport = _SequenceTransport(
        [
            _completion("История обрывается", "length"),
            _completion("История снова обрывается", "length"),
        ]
    )
    client = httpx.AsyncClient(
        base_url="https://example.test/v1", transport=transport
    )
    set_http_client(client)
    try:
        with pytest.raises(ProviderUnavailableError, match="сбойный"):
            await OpenAIChatProvider().complete(
                [ChatMessage(role="user", content="hi")],
                temperature=0.55,
                max_tokens=800,
            )
    finally:
        set_http_client(None)
        await client.aclose()

    assert len(transport.requests) == 2
    assert transport.requests[1]["max_tokens"] == 1600
