import re
from pathlib import Path
from typing import Literal
from urllib.parse import unquote, urlsplit

from pydantic import model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

BASE_DIR = Path(__file__).resolve().parents[2]

EMBEDDING_DIMENSIONS = 1024

_OPENCODE_HOSTS = {"opencode.ai", "www.opencode.ai"}
_OPENCODE_GO_PATH = re.compile(r"/(?:zen|inference)/go(?:/|$)")
_FREE_TIER_MODEL_SUFFIX = re.compile(r"-free$")
_FREE_TIER_MODEL_IDS = {"big-pickle"}


class Settings(BaseSettings):
    database_url: str
    cookie_secure: bool = False
    session_ttl_days: int = 30
    session_cookie_samesite: Literal["lax", "strict", "none"] = "lax"
    cors_origins: str = ""

    llm_base_url: str = "http://localhost:11434/v1"
    llm_api_key: str = "ollama"
    llm_chat_model: str = "qwen3:14b"
    llm_embedding_model: str = "qwen3-embedding-cpu"
    llm_embedding_dimensions: int = EMBEDDING_DIMENSIONS
    llm_timeout_seconds: float = 120.0
    llm_max_output_tokens: int = 700
    llm_temperature: float = 0.7
    llm_system_suffix: str = ""
    llm_disable_thinking: bool = False
    llm_frequency_penalty: float = 0.0

    moderation_model: str = "glm-5.3-flash"
    moderation_enabled: bool = False
    moderation_timeout_seconds: float = 15.0
    moderation_max_tokens: int = 200
    moderation_temperature: float = 0.0

    retrieval_top_k: int = 4
    retrieval_max_distance: float = 0.6
    retrieval_relative_margin: float = 0.12
    recent_message_limit: int = 12
    max_message_length: int = 4000
    chat_rate_limit_per_minute: int = 30
    auth_rate_limit_per_minute: int = 60

    model_config = SettingsConfigDict(
        env_file=BASE_DIR / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    @property
    def cors_origin_list(self) -> list[str]:
        return [
            origin.strip()
            for origin in self.cors_origins.split(",")
            if origin.strip()
        ]

    @model_validator(mode="after")
    def validate_deploy_safety(self) -> Settings:
        self._reject_opencode_go()
        self._reject_free_tier_models()

        if self.session_cookie_samesite == "none" and not self.cookie_secure:
            raise ValueError(
                "SESSION_COOKIE_SAMESITE=none требует COOKIE_SECURE=true: "
                "браузеры отклоняют SameSite=None cookie без Secure, "
                "и авторизация перестанет работать"
            )

        for origin in self.cors_origin_list:
            if "*" in origin:
                raise ValueError(
                    f"CORS_ORIGINS не может содержать wildcard ({origin}): "
                    "API использует cookie-сессии, поэтому credentialed-CORS "
                    "допустим только для явно перечисленных origin"
                )

        if self.llm_embedding_dimensions != EMBEDDING_DIMENSIONS:
            raise ValueError(
                "LLM_EMBEDDING_DIMENSIONS="
                f"{self.llm_embedding_dimensions} не совпадает со схемой "
                f"srd_chunks.embedding ({EMBEDDING_DIMENSIONS}). Для другой "
                "размерности обновите EMBEDDING_DIMENSIONS, создайте миграцию "
                "и заново импортируйте SRD-корпус"
            )

        if self.retrieval_top_k < 1:
            raise ValueError(
                f"RETRIEVAL_TOP_K={self.retrieval_top_k} должен быть не меньше 1"
            )
        for variable, value in (
            ("RETRIEVAL_MAX_DISTANCE", self.retrieval_max_distance),
            ("RETRIEVAL_RELATIVE_MARGIN", self.retrieval_relative_margin),
        ):
            if not 0.0 <= value <= 2.0:
                raise ValueError(
                    f"{variable}={value} должен быть в диапазоне 0..2: "
                    "граница отсекает нерелевантные фрагменты SRD; значение 2 "
                    "отключает только этот порог, оба порога 2 отключают лишь "
                    "фильтрацию по расстоянию"
                )

        return self

    def _reject_opencode_go(self) -> None:
        parsed = urlsplit(self.llm_base_url.strip())
        host = (parsed.hostname or "").rstrip(".").casefold()
        if host not in _OPENCODE_HOSTS and not host.endswith(".opencode.ai"):
            return
        path = unquote(parsed.path).casefold()
        if _OPENCODE_GO_PATH.search(path):
            raise ValueError(
                "LLM_BASE_URL указывает на OpenCode Go. Подписка Go разрешена "
                "только для coding-агента, а трафик приложения к ней направлять "
                "нельзя. Используйте локальную Ollama или другого провайдера "
                "(см. OPENCODE_GO_POLICY.md)"
            )

    def _reject_free_tier_models(self) -> None:
        models = (
            ("LLM_CHAT_MODEL", self.llm_chat_model),
            ("LLM_EMBEDDING_MODEL", self.llm_embedding_model),
            ("MODERATION_MODEL", self.moderation_model),
        )
        for variable, model in models:
            normalized = model.strip().casefold()
            if not (
                _FREE_TIER_MODEL_SUFFIX.search(normalized)
                or normalized in _FREE_TIER_MODEL_IDS
            ):
                continue
            raise ValueError(
                f"{variable}={model} указывает на модель бесплатного tier. "
                "Бесплатные чат-модели OpenCode доступны только внутри OpenCode, "
                "а сторонние клиенты получают HTTP 403 даже с API-ключом. "
                "Выберите платную модель Console (например, glm-5.3 или "
                "glm-5.3-flash) либо другого провайдера "
                "(см. OPENCODE_GO_POLICY.md)"
            )


settings = Settings()
