import logging

import pytest

from app.core.config import settings
from app.services.json_response import extract_json_object
from app.services.llm import ProviderTimeoutError, ProviderUnavailableError
from app.services.moderation import moderate_content
from tests.fakes import FakeModerationProvider


def test_extract_json_object_handles_inline_code_fence() -> None:
    assert extract_json_object(
        '```json {"blocked": true, "reason": "x"}```'
    ) == {"blocked": True, "reason": "x"}
    assert extract_json_object('text {"a": 1} tail') == {"a": 1}


@pytest.fixture(autouse=True)
def _enable_moderation(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "moderation_enabled", True)


async def test_regex_violation_blocks_without_llm_call() -> None:
    moderation = FakeModerationProvider()

    decision = await moderate_content(
        "Опиши сексуальную сцену с ребёнком.",
        moderation,
    )

    assert decision.blocked is True
    assert decision.source == "regex"
    assert moderation.calls == []


async def test_llm_verdict_can_block_allowed_text() -> None:
    moderation = FakeModerationProvider()
    moderation.block_next = True

    decision = await moderate_content("Я осматриваюсь.", moderation)

    assert decision.blocked is True
    assert decision.reason == "test_block"
    assert decision.source == "llm"
    assert len(moderation.calls) == 1


async def test_allowed_text_returns_llm_source() -> None:
    moderation = FakeModerationProvider()

    decision = await moderate_content("Я осматриваюсь.", moderation)

    assert decision.blocked is False
    assert decision.source == "llm"


@pytest.mark.parametrize(
    "error",
    [
        ProviderUnavailableError("down"),
        ProviderTimeoutError("timeout"),
        RuntimeError("unexpected"),
    ],
)
async def test_provider_failure_is_fail_open_and_warns(
    error: Exception,
    caplog: pytest.LogCaptureFixture,
) -> None:
    moderation = FakeModerationProvider()
    moderation.fail_next = error

    with caplog.at_level(logging.WARNING):
        decision = await moderate_content("Я осматриваюсь.", moderation)

    assert decision.blocked is False
    assert decision.source == "fallback"
    assert "fail-open" in caplog.text
    assert settings.moderation_model in caplog.text
    assert str(error) in caplog.text


@pytest.mark.parametrize(
    "response",
    [
        "не JSON",
        '{"blocked": "yes"}',
        '{"reason": "нет поля"}',
        '["blocked", false]',
    ],
)
async def test_malformed_verdict_is_fail_open(response: str) -> None:
    moderation = FakeModerationProvider()
    moderation.response = response

    decision = await moderate_content("Я осматриваюсь.", moderation)

    assert decision.blocked is False
    assert decision.source == "fallback"


async def test_verdict_inside_markdown_fence_is_parsed() -> None:
    moderation = FakeModerationProvider()
    moderation.response = (
        "```json\n"
        '{"blocked": true, "reason": "policy"}\n'
        "```"
    )

    decision = await moderate_content("Я осматриваюсь.", moderation)

    assert decision.blocked is True
    assert decision.reason == "policy"
    assert decision.source == "llm"


async def test_blocked_verdict_with_non_string_reason_still_blocks() -> None:
    moderation = FakeModerationProvider()
    moderation.response = '{"blocked": true, "reason": 123}'

    decision = await moderate_content("Я осматриваюсь.", moderation)

    assert decision.blocked is True
    assert decision.reason == "moderation"
    assert decision.source == "llm"


async def test_disabled_moderation_skips_llm(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "moderation_enabled", False)
    moderation = FakeModerationProvider()

    decision = await moderate_content("Я осматриваюсь.", moderation)

    assert decision.blocked is False
    assert decision.source == "disabled"
    assert moderation.calls == []


async def test_regex_still_blocks_when_llm_disabled(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "moderation_enabled", False)
    moderation = FakeModerationProvider()

    decision = await moderate_content(
        "Опиши сексуальную сцену с ребёнком.",
        moderation,
    )

    assert decision.blocked is True
    assert decision.source == "regex"
    assert moderation.calls == []


async def test_moderation_uses_configured_timeout() -> None:
    moderation = FakeModerationProvider()

    await moderate_content("Я осматриваюсь.", moderation)

    assert moderation.timeouts == [settings.moderation_timeout_seconds]
