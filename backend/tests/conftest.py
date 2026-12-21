import asyncio
import os

import psycopg
import pytest
from httpx import ASGITransport, AsyncClient
from psycopg import sql
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.core.config import settings
from app.db.base import Base
from app.db.session import get_db
from app.main import app
from app.models import (  # noqa: F401
    Campaign,
    CampaignMemory,
    CampaignMessage,
    CampaignSceneState,
    CatalogItem,
    Character,
    CharacterCondition,
    MonsterStatblock,
    RuleOption,
    SrdChunk,
    User,
    UserSession,
)
from app.rules.rules_catalog import RULES_FILE
from app.scripts.import_monsters import load_monsters
from app.scripts.import_rules import load_rules
from app.scripts.parse_monsters import MONSTERS_FILE, load_monsters_file
from app.scripts.parse_rules import load_rules_file
from app.services.dice import get_roll_generator
from app.services.llm import (
    get_chat_provider,
    get_embedding_provider,
    get_inspiration_provider,
    get_moderation_provider,
)
from app.services.rate_limit import reset_rate_limits
from tests.fakes import (
    FakeChatProvider,
    FakeEmbeddingProvider,
    FakeInspirationProvider,
    FakeModerationProvider,
    FixedRollGenerator,
)


def pytest_asyncio_loop_factories(
    config: pytest.Config,
    item: pytest.Item,
) -> dict[str, type[asyncio.AbstractEventLoop]]:
    del config, item
    return {"selector": asyncio.SelectorEventLoop}


TEST_DB_NAME = os.environ.get("TEST_DB_NAME", "dnd_test")
TEST_DATABASE_URL = os.environ.get(
    "TEST_DATABASE_URL",
    f"postgresql+psycopg://dnd:dnd@localhost:5433/{TEST_DB_NAME}",
)
TEST_ADMIN_URL = os.environ.get(
    "TEST_ADMIN_URL",
    "postgresql://dnd:dnd@localhost:5433/postgres",
)
TEST_SYNC_DATABASE_URL = os.environ.get(
    "TEST_SYNC_DATABASE_URL",
    f"postgresql://dnd:dnd@localhost:5433/{TEST_DB_NAME}",
)

engine = create_async_engine(TEST_DATABASE_URL, pool_pre_ping=True)
TestSessionLocal = async_sessionmaker(engine, expire_on_commit=False)


def _ensure_test_database() -> None:
    with psycopg.connect(TEST_ADMIN_URL, autocommit=True) as connection:
        exists = connection.execute(
            "SELECT 1 FROM pg_database WHERE datname = %s",
            (TEST_DB_NAME,),
        ).fetchone()
        if exists is None:
            connection.execute(
                sql.SQL("CREATE DATABASE {}").format(sql.Identifier(TEST_DB_NAME))
            )


async def _create_schema() -> None:
    async with engine.begin() as connection:
        await connection.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
        await connection.run_sync(Base.metadata.drop_all)
        await connection.run_sync(Base.metadata.create_all)
    await engine.dispose()


async def _seed_rules() -> None:
    rows = load_rules_file(RULES_FILE)
    async with TestSessionLocal() as session:
        await load_rules(session, rows)
    monsters = load_monsters_file(MONSTERS_FILE)
    async with TestSessionLocal() as session:
        await load_monsters(session, monsters)


def pytest_sessionstart(session) -> None:
    del session
    _ensure_test_database()
    asyncio.run(_create_schema(), loop_factory=asyncio.SelectorEventLoop)
    asyncio.run(_seed_rules(), loop_factory=asyncio.SelectorEventLoop)


@pytest.fixture(autouse=True)
def clean_database():
    reset_rate_limits()
    with psycopg.connect(TEST_SYNC_DATABASE_URL, autocommit=True) as connection:
        connection.execute(
            "TRUNCATE TABLE users, srd_chunks, catalog_items CASCADE"
        )
    yield


@pytest.fixture
async def db_session():
    async with TestSessionLocal() as session:
        yield session


@pytest.fixture
def fake_chat() -> FakeChatProvider:
    return FakeChatProvider()


@pytest.fixture
def fake_embeddings() -> FakeEmbeddingProvider:
    return FakeEmbeddingProvider()


@pytest.fixture
def fake_moderation(monkeypatch: pytest.MonkeyPatch) -> FakeModerationProvider:
    monkeypatch.setattr(settings, "moderation_enabled", True)
    return FakeModerationProvider()


@pytest.fixture
def fake_inspiration() -> FakeInspirationProvider:
    return FakeInspirationProvider()


@pytest.fixture
def roll_generator() -> FixedRollGenerator:
    return FixedRollGenerator()


@pytest.fixture
async def client(
    db_session,
    fake_chat: FakeChatProvider,
    fake_embeddings: FakeEmbeddingProvider,
    fake_moderation: FakeModerationProvider,
    fake_inspiration: FakeInspirationProvider,
    roll_generator: FixedRollGenerator,
):
    async def override_get_db():
        yield db_session

    app.dependency_overrides[get_db] = override_get_db
    app.dependency_overrides[get_chat_provider] = lambda: fake_chat
    app.dependency_overrides[get_embedding_provider] = lambda: fake_embeddings
    app.dependency_overrides[get_moderation_provider] = lambda: fake_moderation
    app.dependency_overrides[get_inspiration_provider] = lambda: fake_inspiration
    app.dependency_overrides[get_roll_generator] = lambda: roll_generator
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        yield client
    app.dependency_overrides.clear()

