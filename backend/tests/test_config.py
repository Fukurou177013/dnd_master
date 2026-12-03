import pytest
from pydantic import ValidationError

from app.core.config import EMBEDDING_DIMENSIONS, Settings

BASE_SETTINGS = {
    "database_url": "postgresql+psycopg://dnd:dnd@localhost:5433/dnd",
}


def build_settings(**overrides: object) -> Settings:
    return Settings(_env_file=None, **{**BASE_SETTINGS, **overrides})


def test_samesite_none_requires_secure_cookie() -> None:
    with pytest.raises(ValidationError) as excinfo:
        build_settings(session_cookie_samesite="none", cookie_secure=False)
    assert "COOKIE_SECURE" in str(excinfo.value)


def test_samesite_none_with_secure_cookie_is_allowed() -> None:
    settings = build_settings(session_cookie_samesite="none", cookie_secure=True)
    assert settings.session_cookie_samesite == "none"


def test_default_cookie_settings_are_allowed() -> None:
    settings = build_settings()
    assert settings.session_cookie_samesite == "lax"
    assert settings.cookie_secure is False


def test_wildcard_cors_origin_is_rejected() -> None:
    with pytest.raises(ValidationError) as excinfo:
        build_settings(cors_origins="*")
    assert "wildcard" in str(excinfo.value)

    with pytest.raises(ValidationError):
        build_settings(
            cors_origins="http://localhost:5173,https://*.example.com"
        )


def test_explicit_cors_origins_are_allowed() -> None:
    settings = build_settings(
        cors_origins="http://localhost:5173, https://app.example.com"
    )
    assert settings.cors_origin_list == [
        "http://localhost:5173",
        "https://app.example.com",
    ]


def test_embedding_dimensions_must_match_schema() -> None:
    with pytest.raises(ValidationError) as excinfo:
        build_settings(llm_embedding_dimensions=EMBEDDING_DIMENSIONS + 1)
    assert "srd_chunks.embedding" in str(excinfo.value)

    settings = build_settings(llm_embedding_dimensions=EMBEDDING_DIMENSIONS)
    assert settings.llm_embedding_dimensions == EMBEDDING_DIMENSIONS


def test_default_llm_url_is_local_ollama() -> None:
    settings = build_settings()
    assert settings.llm_base_url == "http://localhost:11434/v1"


@pytest.mark.parametrize(
    "url",
    [
        "https://opencode.ai/zen/go",
        "https://opencode.ai/zen/go/v1",
        "https://opencode.ai/inference/go",
        "https://opencode.ai/inference/go/v1",
    ],
)
def test_opencode_go_endpoint_is_rejected(url: str) -> None:
    with pytest.raises(ValidationError) as excinfo:
        build_settings(llm_base_url=url)
    assert "OpenCode Go" in str(excinfo.value)


@pytest.mark.parametrize(
    "url",
    [
        "https://opencode.ai./zen/go/v1",
        "https://opencode.ai/zen/%67o/v1",
        "https://opencode.ai/inference/%67o/v1",
    ],
)
def test_opencode_go_guard_normalizes_host_and_path(url: str) -> None:
    with pytest.raises(ValidationError, match="OpenCode Go"):
        build_settings(llm_base_url=url)


def test_opencode_pay_as_you_go_endpoint_is_allowed() -> None:
    settings = build_settings(
        llm_base_url="https://opencode.ai/inference/openai/v1"
    )
    assert settings.llm_base_url.endswith("/openai/v1")


def test_local_ollama_endpoint_is_allowed() -> None:
    settings = build_settings(llm_base_url="http://localhost:11434/v1")
    assert settings.llm_base_url == "http://localhost:11434/v1"


def test_moderation_defaults() -> None:
    settings = build_settings()
    assert settings.moderation_model == "glm-5.3-flash"
    assert settings.moderation_enabled is False
    assert settings.moderation_timeout_seconds == 15.0
    assert settings.moderation_max_tokens == 200
    assert settings.moderation_temperature == 0.0
    assert settings.llm_disable_thinking is False
    assert settings.llm_frequency_penalty == 0.0


@pytest.mark.parametrize(
    "variable",
    ["llm_chat_model", "moderation_model", "llm_embedding_model"],
)
@pytest.mark.parametrize("model", ["some-model-free", "big-pickle"])
def test_free_tier_model_id_is_rejected(variable: str, model: str) -> None:
    with pytest.raises(ValidationError) as excinfo:
        build_settings(**{variable: model})
    assert "HTTP 403" in str(excinfo.value)


def test_paid_console_model_ids_are_allowed() -> None:
    settings = build_settings(
        llm_chat_model="glm-5.3",
        moderation_model="glm-5.3-flash",
        llm_embedding_model="qwen3-embedding-8b",
    )
    assert settings.moderation_model == "glm-5.3-flash"


def test_retrieval_defaults() -> None:
    settings = build_settings()
    assert settings.retrieval_top_k == 4
    assert settings.retrieval_max_distance == 0.6
    assert settings.retrieval_relative_margin == 0.12


@pytest.mark.parametrize(
    "variable",
    ["retrieval_max_distance", "retrieval_relative_margin"],
)
@pytest.mark.parametrize("value", [-0.01, 2.01])
def test_retrieval_threshold_out_of_range_is_rejected(
    variable: str, value: float
) -> None:
    with pytest.raises(ValidationError) as excinfo:
        build_settings(**{variable: value})
    assert "0..2" in str(excinfo.value)


@pytest.mark.parametrize(
    "variable",
    ["retrieval_max_distance", "retrieval_relative_margin"],
)
@pytest.mark.parametrize("value", [0.0, 2.0])
def test_retrieval_threshold_boundaries_are_allowed(
    variable: str, value: float
) -> None:
    settings = build_settings(**{variable: value})
    assert getattr(settings, variable) == value


def test_retrieval_top_k_must_be_positive() -> None:
    with pytest.raises(ValidationError) as excinfo:
        build_settings(retrieval_top_k=0)
    assert "RETRIEVAL_TOP_K" in str(excinfo.value)
