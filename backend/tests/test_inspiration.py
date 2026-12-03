from uuid import UUID

from httpx import AsyncClient
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.models import Character
from app.schemas.campaign import CampaignMessageCreate
from app.services.campaigns import get_campaign
from app.services.characters import get_character
from app.services.game_master import _ensure_user_message
from app.services.llm import ProviderUnavailableError
from tests.fakes import (
    FakeChatProvider,
    FakeInspirationProvider,
    FakeModerationProvider,
    FixedRollGenerator,
)

PASSWORD = "correct horse battery staple"

AWARD_TEXT = "Я бросаюсь наперерез телеге, чтобы спасти ребёнка."


def character_payload() -> dict:
    return {
        "name": "Ariel",
        "level": 1,
        "species": "Elf",
        "character_class": "Wizard",
        "background": "Sage",
        "ability_score_method": "manual",
        "background_ability_bonus": {"constitution": 2, "intelligence": 1},
        "strength": 8,
        "dexterity": 14,
        "constitution": 12,
        "intelligence": 16,
        "wisdom": 10,
        "charisma": 10,
        "current_hp": 7,
        "data": {"skills": ["Arcana", "History"]},
    }


async def register_and_login(client: AsyncClient, email: str) -> None:
    response = await client.post(
        "/api/v1/auth/register",
        json={
            "email": email,
            "password": PASSWORD,
            "display_name": "Test User",
        },
    )
    assert response.status_code == 201, response.text
    response = await client.post(
        "/api/v1/auth/login",
        json={"email": email, "password": PASSWORD},
    )
    assert response.status_code == 200, response.text


async def setup_campaign(client: AsyncClient) -> tuple[str, str]:
    await register_and_login(client, "hero@example.com")
    response = await client.post("/api/v1/characters", json=character_payload())
    assert response.status_code == 201, response.text
    character_id = response.json()["id"]

    response = await client.post(
        "/api/v1/campaigns",
        json={"name": "Lost Mine", "character_id": character_id},
    )
    assert response.status_code == 201, response.text
    return character_id, response.json()["id"]


async def character_inspiration(
    client: AsyncClient,
    character_id: str,
) -> bool:
    response = await client.get(f"/api/v1/characters/{character_id}")
    assert response.status_code == 200, response.text
    return response.json()["inspiration"]


async def test_master_award_flips_flag_and_announces_it(
    client: AsyncClient,
    fake_chat: FakeChatProvider,
    fake_inspiration: FakeInspirationProvider,
) -> None:
    character_id, campaign_id = await setup_campaign(client)
    fake_inspiration.award_next = True

    response = await client.post(
        f"/api/v1/campaigns/{campaign_id}/messages",
        json={"content": AWARD_TEXT, "client_message_id": "inspire-me"},
    )
    assert response.status_code == 200, response.text
    exchange = response.json()
    assert exchange["inspiration_awarded"] is True
    assert await character_inspiration(client, character_id) is True

    assert len(fake_inspiration.calls) == 1
    assert AWARD_TEXT in fake_inspiration.calls[0][1].content
    answer_system = fake_chat.answer_calls[-1][0].content
    assert "выдал персонажу вдохновение" in answer_system

    messages = await client.get(f"/api/v1/campaigns/{campaign_id}/messages")
    user_message = next(
        item for item in messages.json() if item["role"] == "user"
    )
    assert user_message["content"] == AWARD_TEXT


async def test_no_award_keeps_flag_false(
    client: AsyncClient,
    fake_chat: FakeChatProvider,
    fake_inspiration: FakeInspirationProvider,
) -> None:
    character_id, campaign_id = await setup_campaign(client)

    response = await client.post(
        f"/api/v1/campaigns/{campaign_id}/messages",
        json={"content": "Я осматриваю комнату.", "client_message_id": "no-award"},
    )
    assert response.status_code == 200, response.text
    assert response.json()["inspiration_awarded"] is False
    assert await character_inspiration(client, character_id) is False
    assert len(fake_inspiration.calls) == 1
    assert "не выдавал вдохновение" in fake_chat.answer_calls[-1][0].content


async def test_already_inspired_skips_verdict_and_award(
    client: AsyncClient,
    fake_inspiration: FakeInspirationProvider,
) -> None:
    character_id, campaign_id = await setup_campaign(client)
    response = await client.patch(
        f"/api/v1/characters/{character_id}/sheet",
        json={"inspiration": True},
    )
    assert response.status_code == 200, response.text
    fake_inspiration.award_next = True

    response = await client.post(
        f"/api/v1/campaigns/{campaign_id}/messages",
        json={"content": AWARD_TEXT, "client_message_id": "already"},
    )
    assert response.status_code == 200, response.text
    assert response.json()["inspiration_awarded"] is False
    assert fake_inspiration.calls == []
    assert await character_inspiration(client, character_id) is True


async def test_blocked_input_does_not_award(
    client: AsyncClient,
    fake_moderation: FakeModerationProvider,
    fake_inspiration: FakeInspirationProvider,
) -> None:
    character_id, campaign_id = await setup_campaign(client)
    fake_moderation.block_next = True
    fake_inspiration.award_next = True

    response = await client.post(
        f"/api/v1/campaigns/{campaign_id}/messages",
        json={"content": "Я делаю что-то запрещённое.", "client_message_id": "blocked"},
    )
    assert response.status_code == 200, response.text
    assert response.json()["inspiration_awarded"] is False
    assert await character_inspiration(client, character_id) is False


async def test_inspiration_provider_failure_is_fail_open(
    client: AsyncClient,
    fake_inspiration: FakeInspirationProvider,
) -> None:
    character_id, campaign_id = await setup_campaign(client)
    fake_inspiration.fail_next = ProviderUnavailableError("judge down")

    response = await client.post(
        f"/api/v1/campaigns/{campaign_id}/messages",
        json={"content": AWARD_TEXT, "client_message_id": "judge-down"},
    )
    assert response.status_code == 200, response.text
    assert response.json()["inspiration_awarded"] is False
    assert await character_inspiration(client, character_id) is False
    assert len(fake_inspiration.calls) == 1


async def test_inspiration_garbage_json_is_fail_open(
    client: AsyncClient,
    fake_inspiration: FakeInspirationProvider,
) -> None:
    character_id, campaign_id = await setup_campaign(client)
    fake_inspiration.response = "Вдохновение! Наградить!"

    response = await client.post(
        f"/api/v1/campaigns/{campaign_id}/messages",
        json={"content": AWARD_TEXT, "client_message_id": "judge-garbage"},
    )
    assert response.status_code == 200, response.text
    assert response.json()["inspiration_awarded"] is False
    assert await character_inspiration(client, character_id) is False


async def test_replay_does_not_call_verdict_again(
    client: AsyncClient,
    fake_chat: FakeChatProvider,
    fake_moderation: FakeModerationProvider,
    fake_inspiration: FakeInspirationProvider,
) -> None:
    character_id, campaign_id = await setup_campaign(client)
    fake_inspiration.award_next = True
    payload = {
        "content": AWARD_TEXT,
        "client_message_id": "replay-inspiration",
    }

    first = await client.post(
        f"/api/v1/campaigns/{campaign_id}/messages",
        json=payload,
    )
    assert first.status_code == 200, first.text
    assert first.json()["inspiration_awarded"] is True
    assert len(fake_inspiration.calls) == 1
    moderation_calls = len(fake_moderation.calls)
    answer_calls = len(fake_chat.answer_calls)

    second = await client.post(
        f"/api/v1/campaigns/{campaign_id}/messages",
        json=payload,
    )
    assert second.status_code == 200, second.text
    assert second.json()["inspiration_awarded"] is True
    assert second.json()["assistant_message"]["id"] == (
        first.json()["assistant_message"]["id"]
    )
    assert len(fake_inspiration.calls) == 1
    assert len(fake_moderation.calls) == moderation_calls
    assert len(fake_chat.answer_calls) == answer_calls
    assert await character_inspiration(client, character_id) is True


async def test_retry_after_failure_does_not_regrant_spent_inspiration(
    client: AsyncClient,
    fake_chat: FakeChatProvider,
    fake_inspiration: FakeInspirationProvider,
) -> None:
    character_id, campaign_id = await setup_campaign(client)
    fake_inspiration.award_next = True
    fake_chat.fail_next = ProviderUnavailableError("master down")
    payload = {
        "content": AWARD_TEXT,
        "client_message_id": "retry-spent",
    }

    first = await client.post(
        f"/api/v1/campaigns/{campaign_id}/messages",
        json=payload,
    )
    assert first.status_code == 503
    assert await character_inspiration(client, character_id) is True

    spent = await client.patch(
        f"/api/v1/characters/{character_id}/sheet",
        json={"inspiration": False},
    )
    assert spent.status_code == 200, spent.text
    assert spent.json()["inspiration"] is False

    second = await client.post(
        f"/api/v1/campaigns/{campaign_id}/messages",
        json=payload,
    )
    assert second.status_code == 200, second.text
    assert second.json()["inspiration_awarded"] is True
    assert await character_inspiration(client, character_id) is False


async def test_safe_redirect_reverts_award(
    client: AsyncClient,
    fake_moderation: FakeModerationProvider,
    fake_inspiration: FakeInspirationProvider,
) -> None:
    character_id, campaign_id = await setup_campaign(client)
    fake_inspiration.award_next = True
    fake_moderation.block_on_calls = {3}

    response = await client.post(
        f"/api/v1/campaigns/{campaign_id}/messages",
        json={"content": AWARD_TEXT, "client_message_id": "safe-redirect"},
    )
    assert response.status_code == 200, response.text
    assert response.json()["inspiration_awarded"] is False
    assert await character_inspiration(client, character_id) is False


async def test_concurrent_award_is_not_granted_twice(
    client: AsyncClient,
    db_session,
    roll_generator: FixedRollGenerator,
) -> None:
    character_id, campaign_id = await setup_campaign(client)
    me = await client.get("/api/v1/auth/me")
    assert me.status_code == 200, me.text
    user_id = UUID(me.json()["id"])

    campaign = await get_campaign(db_session, user_id, UUID(campaign_id))
    assert campaign is not None
    character = await get_character(
        db_session, user_id, UUID(character_id)
    )
    assert character is not None
    assert character.inspiration is False

    session_factory = async_sessionmaker(
        db_session.bind, expire_on_commit=False
    )
    async with session_factory() as other:
        stored = await other.get(Character, character.id)
        assert stored is not None
        stored.inspiration = True
        await other.commit()

    user_message, roll, replay = await _ensure_user_message(
        db_session,
        campaign=campaign,
        character=character,
        payload=CampaignMessageCreate(
            content="Я бросаюсь на помощь.",
            client_message_id="concurrent-award",
        ),
        roll_generator=roll_generator,
        incoming_blocked=False,
        inspiration_awarded=True,
    )

    assert replay is None
    assert roll is None
    assert user_message.message_metadata["inspiration_awarded"] is False
    await db_session.refresh(character)
    assert character.inspiration is True
