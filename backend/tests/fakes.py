from app.core.config import settings
from app.services.llm import ChatMessage

SUMMARY_SYSTEM_MARKER = "Верни только JSON"
INTRO_SYSTEM_MARKER = "Начни кампанию"
DEFAULT_MODERATION_JSON = '{"blocked": false, "reason": null}'
DEFAULT_INSPIRATION_JSON = '{"award": false}'

DEFAULT_SUMMARY_JSON = (
    '{"facts": ["Герой вошёл в подземелье"], '
    '"goals": ["Найти реликвию"], '
    '"npcs": ["Страж ворот"], '
    '"locations": ["Подземелье"], '
    '"open_threads": ["Дверь заперта"]}'
)

DEFAULT_INTRO = (
    "Вы просыпаетесь в тесной каморке над таверной. За окном моросит дождь, "
    "а внизу шумит вечерняя толпа. На столе лежит записка с незнакомой "
    "печатью: «Приходи к северным воротам до полуночи». За дверью слышны "
    "тяжёлые шаги. Что вы сделаете?"
)


class FakeChatProvider:
    def __init__(self) -> None:
        self.calls: list[list[ChatMessage]] = []
        self.max_tokens: list[int] = []
        self.frequency_penalties: list[float | None] = []
        self.disable_thinking_options: list[bool | None] = []
        self.fail_next: Exception | None = None
        self.fail_next_summary: Exception | None = None
        self.answer = "Мастер описывает исход. Источник: [1]."
        self.answers: list[str] | None = None
        self.intro_response = DEFAULT_INTRO
        self.intro_responses: list[str] | None = None
        self.summary_response: str = DEFAULT_SUMMARY_JSON

    def _select(self, kind: str) -> list[list[ChatMessage]]:
        if kind == "summary":
            marker = SUMMARY_SYSTEM_MARKER
        elif kind == "intro":
            marker = INTRO_SYSTEM_MARKER
        else:
            markers = (SUMMARY_SYSTEM_MARKER, INTRO_SYSTEM_MARKER)
            return [
                call
                for call in self.calls
                if not any(marker in call[0].content for marker in markers)
            ]
        return [call for call in self.calls if marker in call[0].content]

    @property
    def summary_calls(self) -> list[list[ChatMessage]]:
        return self._select("summary")

    @property
    def intro_calls(self) -> list[list[ChatMessage]]:
        return self._select("intro")

    @property
    def answer_calls(self) -> list[list[ChatMessage]]:
        return self._select("answer")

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
        del temperature, timeout
        self.calls.append(list(messages))
        self.max_tokens.append(max_tokens)
        self.frequency_penalties.append(frequency_penalty)
        self.disable_thinking_options.append(disable_thinking)
        system = messages[0].content
        is_summary = SUMMARY_SYSTEM_MARKER in system
        is_intro = INTRO_SYSTEM_MARKER in system
        if is_summary and self.fail_next_summary is not None:
            error = self.fail_next_summary
            self.fail_next_summary = None
            raise error
        if not is_summary and self.fail_next is not None:
            error = self.fail_next
            self.fail_next = None
            raise error
        if is_summary:
            return self.summary_response
        if is_intro:
            if self.intro_responses:
                return self.intro_responses.pop(0)
            return self.intro_response
        if self.answers:
            return self.answers.pop(0)
        return self.answer


class FakeModerationProvider:
    def __init__(self) -> None:
        self.calls: list[list[ChatMessage]] = []
        self.timeouts: list[float | None] = []
        self.block_next = False
        self.fail_next: Exception | None = None
        self.block_on_calls: set[int] = set()
        self.fail_on_calls: dict[int, Exception] = {}
        self.response: str | None = None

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
        del temperature, max_tokens, frequency_penalty, disable_thinking
        self.calls.append(list(messages))
        self.timeouts.append(timeout)
        call_index = len(self.calls)
        if call_index in self.fail_on_calls:
            raise self.fail_on_calls[call_index]
        if self.fail_next is not None:
            error = self.fail_next
            self.fail_next = None
            raise error
        if call_index in self.block_on_calls or self.block_next:
            self.block_next = False
            return '{"blocked": true, "reason": "test_block"}'
        if self.response is not None:
            return self.response
        return DEFAULT_MODERATION_JSON


class FakeInspirationProvider:
    def __init__(self) -> None:
        self.calls: list[list[ChatMessage]] = []
        self.award_next = False
        self.fail_next: Exception | None = None
        self.response: str | None = None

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
        del temperature, max_tokens, timeout, frequency_penalty, disable_thinking
        self.calls.append(list(messages))
        if self.fail_next is not None:
            error = self.fail_next
            self.fail_next = None
            raise error
        if self.award_next:
            self.award_next = False
            return '{"award": true}'
        if self.response is not None:
            return self.response
        return DEFAULT_INSPIRATION_JSON


class FakeEmbeddingProvider:
    def __init__(self, response_vector: list[float] | None = None) -> None:
        self.response_vector = response_vector
        self.calls = 0
        self.texts: list[list[str]] = []

    async def embed(self, texts: list[str]) -> list[list[float]]:
        self.calls += 1
        self.texts.append(list(texts))
        if self.response_vector is not None:
            return [list(self.response_vector) for _ in texts]
        vector = [0.0] * settings.llm_embedding_dimensions
        vector[0] = 1.0
        return [list(vector) for _ in texts]


class FixedRollGenerator:
    def __init__(
        self,
        d20: int = 20,
        d6: int = 4,
        d20_sequence: list[int] | None = None,
        die_sequence: list[int] | None = None,
    ) -> None:
        self.d20 = d20
        self.d6 = d6
        self.d20_sequence = d20_sequence
        self.die_sequence = die_sequence
        self.calls = 0

    def roll_d20(self) -> int:
        self.calls += 1
        if self.d20_sequence:
            return self.d20_sequence.pop(0)
        return self.d20

    def roll_d6(self) -> int:
        return self.d6

    def roll_die(self, sides: int) -> int:
        self.calls += 1
        if self.die_sequence:
            return self.die_sequence.pop(0)
        if sides == 20:
            return self.d20
        if sides == 6:
            return self.d6
        return 1
