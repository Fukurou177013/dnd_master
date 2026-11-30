from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.core.config import EMBEDDING_DIMENSIONS
from app.models import SrdChunk
from app.scripts.import_srd import ParsedChunk, import_corpus
from app.services.llm import ProviderRateLimitError
from tests.fakes import FakeEmbeddingProvider


def parsed_chunk() -> ParsedChunk:
    return ParsedChunk(
        source="SRD 5.2.1",
        section="Combat / Actions",
        title="Actions",
        content="On your turn you can take one action.",
        license="CC BY 4.0",
        metadata={"source_url": "https://example.com/srd"},
    )


def existing_chunk(chunk: ParsedChunk) -> SrdChunk:
    vector = [0.0] * EMBEDDING_DIMENSIONS
    vector[1] = 1.0
    return SrdChunk(
        chunk_key=chunk.chunk_key,
        source=chunk.source,
        section=chunk.section,
        title=chunk.title,
        content=chunk.content,
        embedding=vector,
        license=chunk.license,
        chunk_metadata=chunk.metadata,
    )


async def test_reembed_updates_existing_vectors(db_session) -> None:
    chunk = parsed_chunk()
    db_session.add(existing_chunk(chunk))
    await db_session.commit()
    factory = async_sessionmaker(db_session.bind, expire_on_commit=False)

    created, updated = await import_corpus(
        [chunk],
        reembed=True,
        embeddings=FakeEmbeddingProvider(),
        session_factory=factory,
    )

    assert (created, updated) == (0, 1)
    async with factory() as session:
        rows = (await session.scalars(select(SrdChunk))).all()
    assert len(rows) == 1
    assert rows[0].embedding[0] == 1.0
    assert rows[0].embedding[1] == 0.0


async def test_import_without_reembed_skips_existing_vector(db_session) -> None:
    chunk = parsed_chunk()
    db_session.add(existing_chunk(chunk))
    await db_session.commit()
    factory = async_sessionmaker(db_session.bind, expire_on_commit=False)

    created, updated = await import_corpus(
        [chunk],
        embeddings=FakeEmbeddingProvider(),
        session_factory=factory,
    )

    assert (created, updated) == (0, 0)
    async with factory() as session:
        rows = (await session.scalars(select(SrdChunk))).all()
    assert len(rows) == 1
    assert rows[0].embedding[1] == 1.0


class _RateLimitedOnceEmbedding:
    def __init__(self) -> None:
        self.calls = 0

    async def embed(self, texts: list[str]) -> list[list[float]]:
        self.calls += 1
        if self.calls == 1:
            raise ProviderRateLimitError("429", retry_after=0)
        return await FakeEmbeddingProvider().embed(texts)


async def test_reembed_retries_rate_limit_and_finishes(db_session) -> None:
    chunk = parsed_chunk()
    db_session.add(existing_chunk(chunk))
    await db_session.commit()
    factory = async_sessionmaker(db_session.bind, expire_on_commit=False)
    embeddings = _RateLimitedOnceEmbedding()

    created, updated = await import_corpus(
        [chunk],
        reembed=True,
        embeddings=embeddings,
        session_factory=factory,
        batch_size=1,
    )

    assert (created, updated) == (0, 1)
    assert embeddings.calls == 2
    async with factory() as session:
        rows = (await session.scalars(select(SrdChunk))).all()
    assert len(rows) == 1
    assert rows[0].embedding[0] == 1.0
