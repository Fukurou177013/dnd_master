import {
  useCallback,
  useEffect,
  useRef,
  useState,
  type FormEvent,
  type KeyboardEvent,
} from "react";
import { Link, useParams } from "react-router-dom";

import { api, ApiError } from "./api";
import type {
  Campaign,
  CampaignMessage,
  CampaignSummary,
  CharacterOptions,
  CharacterSummary,
  CombatEvent,
  CombatPayload,
  MessageRequest,
  Roll,
} from "./types";

function errorMessage(error: unknown): string {
  return error instanceof ApiError
    ? error.message
    : "Не удалось выполнить запрос";
}

function signed(value: number): string {
  return value >= 0 ? `+${value}` : `${value}`;
}

const LOG_EXPORT_LIMIT = 500;

const DIFFICULTY_LABELS: Record<string, string> = {
  very_easy: "очень лёгкая",
  easy: "лёгкая",
  medium: "средняя",
  hard: "сложная",
  very_hard: "очень сложная",
};

const MODE_LABELS: Record<string, string> = {
  advantage: "преимущество",
  disadvantage: "помеха",
};

function rollTitle(roll: Roll): string {
  if (roll.label) {
    return roll.label;
  }
  return `${roll.ability_label}${roll.skill ? ` · ${roll.skill}` : ""}`;
}

function rollDiceText(roll: Roll): string {
  const modeLabel =
    roll.mode && roll.mode !== "normal" ? MODE_LABELS[roll.mode] : undefined;
  const diceText =
    roll.dice && roll.dice.length > 1
      ? `2d20 [${roll.dice.join(", ")}] → ${roll.d20}`
      : `d20 ${roll.d20}`;
  const difficultyLabel = roll.difficulty
    ? DIFFICULTY_LABELS[roll.difficulty]
    : undefined;
  const dcText = difficultyLabel
    ? `DC ${roll.dc} (${difficultyLabel})`
    : `DC ${roll.dc}`;
  const modeText = modeLabel ? ` · ${modeLabel}` : "";
  const penaltyText = roll.exhaustion_penalty
    ? ` · штраф истощения ${roll.exhaustion_penalty}`
    : "";
  return `${diceText} ${signed(roll.modifier)} = ${roll.total} против ${dcText}${modeText}${penaltyText}`;
}

function rollOutcomeText(roll: Roll): string {
  const contestText = roll.contest ? " · контест" : "";
  const autoFailText = roll.auto_fail ? " · авто-провал" : "";
  return `${roll.success ? "Успех" : "Провал"}${roll.proficient ? " · владение" : ""}${contestText}${autoFailText}`;
}

function rollContestText(roll: Roll): string | null {
  const contest = roll.contest;
  if (!contest) {
    return null;
  }
  const active = contest.resolution === "contest:active";
  const resolution = active ? "активный" : "пассивный";
  if (contest.opponent_d20 !== null) {
    const modifier =
      contest.opponent_modifier !== null ? signed(contest.opponent_modifier) : "";
    return `Контест (${contest.opponent}, ${resolution}): d20 ${contest.opponent_d20} ${modifier} = ${contest.opponent_total}; цель ${contest.target}`;
  }
  return `Контест (${contest.opponent}, ${resolution}): значение ${contest.opponent_total}; цель ${contest.target}`;
}

const DAMAGE_TYPE_LABELS: Record<string, string> = {
  Acid: "кислотный",
  Bludgeoning: "дробящий",
  Cold: "холод",
  Fire: "огонь",
  Force: "силовой",
  Lightning: "молния",
  Necrotic: "некротический",
  Piercing: "колющий",
  Poison: "яд",
  Psychic: "психический",
  Radiant: "сияющий",
  Slashing: "режущий",
  Thunder: "гром",
};

const DEATH_SAVE_OUTCOME_LABELS: Record<string, string> = {
  success: "успех",
  failure: "провал",
  stabilized: "персонаж стабилен",
  dead: "персонаж погиб",
  critical_success: "критический успех: 1 хит",
  critical_failure: "критический провал: смерть",
};

const FEAT_LABELS: Record<string, string> = {
  Alert: "Бдительность",
  Archery: "Стрельба из лука",
  "Great Weapon Fighting": "Бой с большим оружием",
  "Savage Attacker": "Беспощадный атакующий",
};

const FEATURE_LABELS: Record<string, string> = {
  "Sneak Attack": "Скрытая атака",
};

function damageRollText(roll: CombatEvent["damage"]): string {
  return (roll ?? [])
    .map((entry) => {
      const parts = [`${entry.amount}`];
      if (entry.dice) {
        parts.push(`(${entry.dice})`);
      }
      if (entry.type) {
        parts.push(DAMAGE_TYPE_LABELS[entry.type] ?? entry.type);
      }
      if (entry.critical) {
        parts.push("крит.");
      }
      if (entry.applied_feats && entry.applied_feats.length > 0) {
        parts.push(
          `черты: ${entry.applied_feats
            .map((feat) => FEAT_LABELS[feat] ?? feat)
            .join(", ")}`,
        );
      }
      if (
        entry.alternate_amount !== null &&
        entry.alternate_amount !== undefined
      ) {
        parts.push(`выбран ${entry.amount}, отброшен ${entry.alternate_amount}`);
      }
      if (entry.feature) {
        parts.push(
          `особенность: ${FEATURE_LABELS[entry.feature] ?? entry.feature}`,
        );
      }
      return parts.join(" ");
    })
    .join(" + ");
}

function slotLevelText(slotLevel: number | undefined): string {
  return slotLevel !== undefined ? `, ячейкой ${slotLevel} уровня` : "";
}

function slotsRestoredText(
  slots: Record<string, number> | undefined,
): string {
  if (!slots) {
    return "";
  }
  if ("pact" in slots) {
    return ` Восстановлены ячейки магии договора: ${slots.pact}`;
  }
  const perLevel = Object.entries(slots)
    .map(([level, count]) => `уровень ${level} — ${count}`)
    .join(", ");
  return ` Восстановлены ячейки заклинаний: ${perLevel}`;
}

const RESOURCE_LABELS: Record<string, string> = {
  rages: "ярость",
  bardic_inspiration: "вдохновение барда",
  channel_divinity: "божественный канал",
  second_wind: "второе дыхание",
  focus_points: "очки фокуса",
  lay_on_hands: "наложение рук",
  sorcery_points: "очки чародейства",
  magical_cunning: "магическая хитрость",
};

const ABILITY_LABELS: Record<string, string> = {
  rage: "ярость",
  rage_end: "завершение ярости",
  dodge: "уклонение",
  second_wind: "второе дыхание",
  lay_on_hands: "наложение рук",
  divine_spark: "божественная искра",
  turn_undead: "изгнание нежити",
  flurry: "шквал ударов",
  step_of_the_wind: "шаг ветра",
  bardic_inspiration: "бардовское вдохновение",
  stunning_strike: "оглушающий удар",
  magical_cunning: "магическая хитрость",
  sorcery_conversion: "конвертация чародейства",
  resourceful: "находчивость",
};

function resourceLabel(resource: string | undefined): string {
  return RESOURCE_LABELS[resource ?? ""] ?? resource ?? "ресурс";
}

function resourcesRestoredText(
  restored: Record<string, number> | undefined,
): string {
  if (!restored || Object.keys(restored).length === 0) {
    return "";
  }
  const perResource = Object.entries(restored)
    .map(([resource, count]) => `${resourceLabel(resource)} — ${count}`)
    .join(", ");
  return `; классовые ресурсы: ${perResource}`;
}

function combatEventLines(event: CombatEvent): string[] {
  switch (event.type) {
    case "attack":
    case "monster_attack": {
      const label =
        (event.action ?? "атака") + slotLevelText(event.slot_level);
      const hit = event.hit ? "попадание" : "промах";
      const crit = event.critical ? " (критический бросок)" : "";
      const ac =
        event.target_ac !== null && event.target_ac !== undefined
          ? ` против AC ${event.target_ac}`
          : "";
      const penalty = event.exhaustion_penalty
        ? ` (штраф истощения ${event.exhaustion_penalty})`
        : "";
      const damage = damageRollText(event.damage);
      return [
        `${label}: ${event.attacker} → ${event.target}: d20 ${event.d20} ${signed(event.attack_bonus ?? 0)} = ${event.attack_total}${penalty}${ac} — ${hit}${crit}` +
          (damage ? `; урон ${damage}` : ""),
      ];
    }
    case "save": {
      const outcome = event.success ? "успех" : "провал";
      const damage = damageRollText(event.damage);
      const half =
        event.save_effect === "half" && event.success
          ? " (половина урона)"
          : "";
      const actionLabel = event.action ? ` от «${event.action}»` : "";
      return [
        `Спасбросок${actionLabel} ${event.actor} (${event.ability}${slotLevelText(event.slot_level)}): d20 ${event.d20} ${signed(event.modifier ?? 0)} = ${event.total} против DC ${event.dc} — ${outcome}` +
          (damage ? `; урон ${damage}` : "") +
          half,
      ];
    }
    case "damage": {
      const typeLabel = event.damage_type
        ? ` (${DAMAGE_TYPE_LABELS[event.damage_type] ?? event.damage_type})`
        : "";
      const status = event.dead
        ? " — цель повержена"
        : event.knocked_out
          ? " — цель без сознания"
          : "";
      const tempText =
        event.temp_hp_before !== undefined &&
        event.temp_hp_after !== undefined &&
        event.temp_hp_before !== event.temp_hp_after
          ? ` (временные хиты ${event.temp_hp_before} → ${event.temp_hp_after})`
          : "";
      return [
        `Урон ${event.amount}${typeLabel}: хиты ${event.hp_before} → ${event.hp_after}${tempText}${status}`,
      ];
    }
    case "heal":
      return [
        `Лечение ${event.amount}: хиты ${event.hp_before} → ${event.hp_after}`,
      ];
    case "temp_hp":
      return [
        `Временные хиты: ${event.temp_hp_before} → ${event.temp_hp_after}`,
      ];
    case "death_save": {
      const outcome =
        DEATH_SAVE_OUTCOME_LABELS[event.outcome ?? ""] ?? event.outcome;
      return [
        `Спасбросок от смерти: d20 ${event.d20} — ${outcome} (успехи ${event.successes}/3, провалы ${event.failures}/3)`,
      ];
    }
    case "death_save_failure": {
      const source = event.source ?? "неизвестный источник";
      if (!event.failures_added) {
        if (source.includes("истощение")) {
          return [`Смерть от истощения (${source})`];
        }
        return [`Массивный урон: мгновенная смерть (${source})`];
      }
      const outcome = event.dead
        ? "персонаж погиб"
        : `провалы ${event.failures}/3`;
      return [
        `Провал спасброска от смерти без броска: +${event.failures_added} (${source}) — ${outcome}`,
      ];
    }
    case "condition": {
      if (event.reason === "removed") {
        return [
          `Состояние «${event.condition}» снято с ${event.target} (источник: ${event.source})`,
        ];
      }
      if (event.reason === "reduced") {
        return [
          `Состояние «${event.condition}» у ${event.target} уменьшено до уровня ${event.level} (источник: ${event.source})`,
        ];
      }
      return [
        `Состояние «${event.condition}» на ${event.target} (источник: ${event.source})`,
      ];
    }
    case "concentration_save":
      return [
        `Спасбросок концентрации: d20 ${event.d20} ${signed(event.modifier ?? 0)} = ${event.total} против DC ${event.dc} — ${event.success ? "удержана" : "прервана"}`,
      ];
    case "concentration_break":
      return [`Концентрация на «${event.spell}» прервана`];
    case "short_rest":
      return [
        `Короткий отдых: хиты ${event.hp_before} → ${event.hp_after}, костей хитов потрачено ${event.hit_dice_spent}, осталось ${event.hit_dice_remaining}` +
          slotsRestoredText(event.slots_restored) +
          resourcesRestoredText(event.resources_restored),
      ];
    case "long_rest": {
      const restored: string[] = [];
      if (event.hit_dice_restored) {
        restored.push(`восстановлено костей хитов ${event.hit_dice_restored}`);
      }
      const slots = slotsRestoredText(event.slots_restored).trim();
      if (slots) {
        restored.push(slots);
      }
      if (event.death_saves_reset) {
        restored.push("спасброски от смерти сброшены");
      }
      const resources = resourcesRestoredText(event.resources_restored).trim();
      if (resources) {
        restored.push(resources);
      }
      return [
        `Долгий отдых: хиты ${event.hp_before} → ${event.hp_after}, кости хитов восстановлены, временные хиты сняты (${event.temp_hp_removed})` +
          (restored.length ? `; ${restored.join(", ")}` : ""),
      ];
    }
    case "resource": {
      const label = resourceLabel(event.resource);
      const parts: string[] = [];
      if (event.spent) {
        parts.push(`потрачено ${event.spent}`);
      }
      if (event.restored) {
        parts.push(`восстановлено ${event.restored}`);
      }
      const change = parts.length ? `: ${parts.join(", ")}` : "";
      return [
        `${label} (${event.actor})${change} — осталось ${event.remaining} из ${event.total}`,
      ];
    }
    case "ability": {
      const label = ABILITY_LABELS[event.ability ?? ""] ?? event.ability ?? "способность";
      const target = event.target ? ` → ${event.target}` : "";
      const detail = event.detail ? `: ${event.detail}` : "";
      return [`${label} (${event.actor})${target}${detail}`];
    }
    case "rage": {
      if (event.state === "start") {
        return [
          `Ярость (${event.actor}): началась — бонус урона ${event.damage_bonus}, осталось раундов ${event.rounds_left}`,
        ];
      }
      const reason = event.reason ? ` (${event.reason})` : "";
      return [`Ярость (${event.actor}): закончилась${reason}`];
    }
    default:
      return [];
  }
}

function combatCardLines(combat: CombatPayload): string[] {
  const lines: string[] = [];
  if (combat.note) {
    lines.push(`Примечание: ${combat.note}`);
  }
  for (const entry of combat.initiative) {
    lines.push(
      `Инициатива ${entry.combatant}: d20 ${entry.d20} ${signed(entry.bonus)} = ${entry.total}`,
    );
  }
  for (const event of combat.events) {
    lines.push(...combatEventLines(event));
  }
  return lines;
}

function mergeMessages(
  current: CampaignMessage[],
  incoming: CampaignMessage[],
): CampaignMessage[] {
  const byId = new Map(current.map((message) => [message.id, message]));
  for (const message of incoming) {
    byId.set(message.id, message);
  }
  return [...byId.values()].sort((left, right) => left.sequence - right.sequence);
}

function summaryIsEmpty(summary: CampaignSummary): boolean {
  return (
    summary.facts.length === 0 &&
    summary.goals.length === 0 &&
    summary.npcs.length === 0 &&
    summary.locations.length === 0 &&
    summary.open_threads.length === 0
  );
}

function logFileName(name: string): string {
  const safe = Array.from(name.trim())
    .map((char) =>
      /[<>:"/\\|?*]/.test(char) || char.charCodeAt(0) < 32 ? "-" : char,
    )
    .join("")
    .replace(/\s+/g, "_")
    .slice(0, 80);
  return `${safe || "campaign"}-log.txt`;
}

function buildLogText(
  campaign: Campaign,
  character: CharacterSummary | null,
  messages: CampaignMessage[],
  notice: string | null = null,
): string {
  const header = [
    campaign.name,
    character
      ? `${character.name} · ${character.species} · ${character.character_class} · уровень ${character.level}`
      : null,
    `Выгрузка: ${new Date().toLocaleString("ru-RU")}`,
    notice,
  ]
    .filter((line): line is string => Boolean(line))
    .join("\n");

  const blocks = messages.map((message) => {
    const lines = [
      message.role === "user" ? "Вы" : "Мастер",
      "",
      message.content.trim(),
    ];
    if (message.roll) {
      lines.push(
        "",
        rollTitle(message.roll),
        rollDiceText(message.roll),
        rollOutcomeText(message.roll),
      );
      const contestText = rollContestText(message.roll);
      if (contestText) {
        lines.push(contestText);
      }
    }
    if (message.combat) {
      lines.push(
        "",
        `Бой (рассчитано сервером)${
          message.combat.round !== undefined
            ? ` · раунд ${message.combat.round}`
            : ""
        }`,
      );
      lines.push(...combatCardLines(message.combat));
      if (message.combat.combat_over) {
        lines.push("Бой завершён");
      }
    }
    if (message.sources.length > 0) {
      lines.push("", `Источники SRD (${message.sources.length})`);
      for (const source of message.sources) {
        lines.push(
          "",
          source.title,
          `${source.section} · ${source.source} · ${source.license}`,
          source.excerpt,
        );
      }
    }
    return lines.join("\n");
  });

  return [header, ...blocks].join("\n\n---\n\n");
}

export function CampaignChatPage() {
  const { campaignId = "" } = useParams();
  const [campaign, setCampaign] = useState<Campaign | null>(null);
  const [character, setCharacter] = useState<CharacterSummary | null>(null);
  const [options, setOptions] = useState<CharacterOptions | null>(null);
  const [messages, setMessages] = useState<CampaignMessage[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const [content, setContent] = useState("");
  const [sending, setSending] = useState(false);
  const [sendError, setSendError] = useState<string | null>(null);
  const [inspirationNotice, setInspirationNotice] = useState<string | null>(
    null,
  );
  const [savingLog, setSavingLog] = useState(false);
  const [lastAttempt, setLastAttempt] = useState<MessageRequest | null>(null);
  const endRef = useRef<HTMLDivElement | null>(null);
  const mountedRef = useRef(true);
  const pollTokenRef = useRef(0);
  const loadTokenRef = useRef(0);
  const campaignIdRef = useRef(campaignId);
  const initialSummaryPollRef = useRef(false);

  const refreshSummary = useCallback(
    async (previous: string) => {
      const token = ++pollTokenRef.current;
      for (let attempt = 0; attempt < 8; attempt += 1) {
        await new Promise<void>((resolve) =>
          window.setTimeout(() => resolve(), 2500),
        );
        if (!mountedRef.current || pollTokenRef.current !== token) {
          return;
        }
        try {
          const fresh = await api.campaign(campaignId);
          if (!mountedRef.current || pollTokenRef.current !== token) {
            return;
          }
          setCampaign(fresh);
          if (JSON.stringify(fresh.summary) !== previous) {
            return;
          }
        } catch {
          return;
        }
      }
    },
    [campaignId],
  );

  const load = useCallback(async () => {
    if (!campaignId) {
      setLoading(false);
      setCampaign(null);
      return;
    }
    const token = ++loadTokenRef.current;
    pollTokenRef.current += 1;
    setLoading(true);
    setError(null);
    setMessages([]);
    setCampaign(null);
    setCharacter(null);
    setSending(false);
    setSendError(null);
    setInspirationNotice(null);
    setLastAttempt(null);
    try {
      const [nextCampaign, nextMessages, nextOptions, characters] =
        await Promise.all([
          api.campaign(campaignId),
          api.messages(campaignId),
          api.characterOptions(),
          api.characters(),
        ]);
      if (!mountedRef.current || loadTokenRef.current !== token) {
        return;
      }
      setCampaign(nextCampaign);
      setMessages(nextMessages);
      setOptions(nextOptions);
      setCharacter(
        characters.find((item) => item.id === nextCampaign.character_id) ??
          null,
      );
    } catch (loadError) {
      if (!mountedRef.current || loadTokenRef.current !== token) {
        return;
      }
      setError(errorMessage(loadError));
    } finally {
      if (mountedRef.current && loadTokenRef.current === token) {
        setLoading(false);
      }
    }
  }, [campaignId]);

  useEffect(() => {
    campaignIdRef.current = campaignId;
    mountedRef.current = true;
    void load();
    return () => {
      mountedRef.current = false;
    };
  }, [load, campaignId]);

  useEffect(() => {
    endRef.current?.scrollIntoView({ behavior: "smooth", block: "end" });
  }, [messages.length]);

  useEffect(() => {
    initialSummaryPollRef.current = false;
  }, [campaignId]);

  const hasOnlyIntro = messages.length === 1 && messages[0].role === "assistant";

  useEffect(() => {
    if (initialSummaryPollRef.current) {
      return;
    }
    if (!campaign || !hasOnlyIntro || !summaryIsEmpty(campaign.summary)) {
      return;
    }
    initialSummaryPollRef.current = true;
    void refreshSummary(JSON.stringify(campaign.summary));
  }, [campaign, hasOnlyIntro, refreshSummary]);

  const maxMessageLength = options?.limits.max_message_length;

  async function send(request: MessageRequest) {
    const requestCampaignId = campaignId;
    const isCurrent = () =>
      mountedRef.current && campaignIdRef.current === requestCampaignId;
    setSending(true);
    setSendError(null);
    setInspirationNotice(null);
    try {
      const exchange = await api.sendMessage(requestCampaignId, request);
      if (!isCurrent()) {
        return;
      }
      setMessages((previous) =>
        mergeMessages(previous, [
          exchange.user_message,
          exchange.assistant_message,
        ]),
      );
      const current = await api.campaign(requestCampaignId);
      if (!isCurrent()) {
        return;
      }
      setCampaign(current);
      setContent("");
      setLastAttempt(null);
      try {
        const fresh = await api.character(current.character_id);
        if (!isCurrent()) {
          return;
        }
        setCharacter(fresh);
        if (exchange.inspiration_awarded) {
          setInspirationNotice(
            fresh.inspiration
              ? "Мастер выдал вдохновение. Флаг уже выставлен на листе персонажа."
              : "Вдохновение было выдано за этот ход, но флаг сейчас не поднят.",
          );
        }
      } catch {
        if (isCurrent() && exchange.inspiration_awarded) {
          setInspirationNotice(
            "Мастер выдал вдохновение, но лист не удалось перечитать.",
          );
        }
      }
      if (exchange.memory_update_scheduled) {
        void refreshSummary(JSON.stringify(current.summary));
      }
    } catch (sendFailure) {
      if (!isCurrent()) {
        return;
      }
      const retryable =
        !(sendFailure instanceof ApiError) || sendFailure.status >= 500;
      setLastAttempt(retryable ? request : null);
      setSendError(errorMessage(sendFailure));
      if (
        sendFailure instanceof ApiError &&
        (sendFailure.status === 503 || sendFailure.status === 504)
      ) {
        try {
          setMessages(await api.messages(requestCampaignId));
        } catch {
          setSendError(
            "Сообщение сохранено, но историю не удалось перезагрузить.",
          );
        }
      }
    } finally {
      if (isCurrent()) {
        setSending(false);
      }
    }
  }

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const text = content.trim();
    if (!text || sending) {
      return;
    }
    if (lastAttempt && lastAttempt.content === text) {
      await send(lastAttempt);
      return;
    }
    await send({
      content: text,
      client_message_id: crypto.randomUUID(),
    });
  }

  function handleComposerKeyDown(event: KeyboardEvent<HTMLTextAreaElement>) {
    if (event.key === "Enter" && !event.shiftKey) {
      event.preventDefault();
      event.currentTarget.form?.requestSubmit();
    }
  }

  async function handleSaveLog() {
    if (!campaign || savingLog) {
      return;
    }
    setSavingLog(true);
    try {
      let logMessages = messages;
      let notice: string | null = null;
      try {
        logMessages = await api.messages(campaignId, LOG_EXPORT_LIMIT);
        if (logMessages.length >= LOG_EXPORT_LIMIT) {
          notice =
            `Внимание: в выгрузку вошли последние ${LOG_EXPORT_LIMIT} ` +
            "сообщений; более старые недоступны через API.";
        }
      } catch {
        logMessages = messages;
        notice =
          "Внимание: полную историю загрузить не удалось; в выгрузку вошли " +
          "только сообщения, уже открытые в кампании.";
      }
      const text = buildLogText(campaign, character, logMessages, notice);
      const blob = new Blob(["\ufeff", text], {
        type: "text/plain;charset=utf-8",
      });
      const url = URL.createObjectURL(blob);
      const anchor = document.createElement("a");
      anchor.href = url;
      anchor.download = logFileName(campaign.name);
      document.body.append(anchor);
      anchor.click();
      anchor.remove();
      URL.revokeObjectURL(url);
    } finally {
      setSavingLog(false);
    }
  }

  if (loading) {
    return <p className="muted">Открываем кампанию...</p>;
  }

  if (!campaign) {
    return (
      <div className="page">
        <p className="alert error">{error ?? "Кампания не найдена"}</p>
        <Link className="button ghost" to="/campaigns">
          Вернуться к кампаниям
        </Link>
      </div>
    );
  }

  return (
    <div className="page chat-page">
      <header className="page-header">
        <div>
          <p className="eyebrow">Кампания</p>
          <h2>{campaign.name}</h2>
          <p className="muted">
            {character
              ? `${character.name} · ${character.species} · ${character.character_class} · ${character.current_hp}/${character.max_hp} HP${character.temp_hp > 0 ? ` (+${character.temp_hp})` : ""}`
              : "Персонаж не найден"}
          </p>
          {character && <HpBar character={character} />}
        </div>
        <div className="button-row">
          <button
            className="button ghost"
            type="button"
            onClick={() => void handleSaveLog()}
            disabled={messages.length === 0 || savingLog}
            title="Скачать историю кампании в формате .txt"
          >
            {savingLog ? "Сохраняем..." : "Сохранить лог"}
          </button>
          <Link className="button ghost" to="/campaigns">
            К кампаниям
          </Link>
        </div>
      </header>

      {error && <p className="alert error">{error}</p>}
      {inspirationNotice && (
        <p className="alert inspiration-notice">{inspirationNotice}</p>
      )}

      <div className="chat-layout">
        <section className="card chat-card">
          <div className="messages" aria-live="polite">
            {messages.length === 0 && (
              <div className="empty chat-empty">
                <p>Мастер ждёт вашего действия.</p>
                <p className="muted small">
                  Опишите, что делает персонаж. Если нужна проверка, мастер
                  бросит d20 на сервере и применит модификатор.
                </p>
              </div>
            )}

            {messages.map((message) => (
              <article
                key={message.id}
                className={`message ${message.role}`}
              >
                <div className="message-role">
                  {message.role === "user" ? "Вы" : "Мастер"}
                </div>
                <p className="message-text">{message.content}</p>
                {message.roll && <RollCard roll={message.roll} />}
                {message.combat && <CombatCard combat={message.combat} />}
                {message.sources.length > 0 && (
                  <details className="sources">
                    <summary>
                      Источники SRD ({message.sources.length})
                    </summary>
                    <ul>
                      {message.sources.map((source) => (
                        <li key={source.id}>
                          <strong>{source.title}</strong>
                          <p className="muted small">
                            {source.section} · {source.source} ·{" "}
                            {source.license}
                          </p>
                          <p className="small">{source.excerpt}</p>
                        </li>
                      ))}
                    </ul>
                  </details>
                )}
              </article>
            ))}
            <div ref={endRef} />
          </div>

          <form className="composer" onSubmit={handleSubmit}>
            <textarea
              value={content}
              onChange={(event) => setContent(event.target.value)}
              onKeyDown={handleComposerKeyDown}
              maxLength={maxMessageLength}
              rows={3}
              aria-label="Действие персонажа"
              placeholder="Что делает ваш персонаж?"
              disabled={sending || maxMessageLength === undefined}
              required
            />

            <div className="composer-controls">
              <span className="muted small">
                Проверки, атаки, урон, отдых и спасброски от смерти считает
                сервер по намерению персонажа.
              </span>
              <button
                className="button primary"
                type="submit"
                disabled={sending || !content.trim()}
              >
                {sending ? "Мастер думает..." : "Отправить"}
              </button>
            </div>

            {sendError && (
              <div className="alert error send-error">
                <span>{sendError}</span>
                {lastAttempt && (
                  <button
                    className="button ghost"
                    type="button"
                    onClick={() => void send(lastAttempt)}
                    disabled={sending}
                  >
                    Повторить
                  </button>
                )}
              </div>
            )}
          </form>
        </section>

        <aside className="card memory-card">
          <h3>Память кампании</h3>
          <p className="muted small">
            Резюме обновляется после вступления и каждого ответа и не заменяет
            историю.
          </p>
          <MemorySection title="Факты" values={campaign.summary.facts} />
          <MemorySection title="Цели" values={campaign.summary.goals} />
          <MemorySection title="NPC" values={campaign.summary.npcs} />
          <MemorySection
            title="Локации"
            values={campaign.summary.locations}
          />
          <MemorySection
            title="Незавершённые события"
            values={campaign.summary.open_threads}
          />
          {campaign.premise && (
            <section className="memory-section">
              <h4>Пожелание к кампании</h4>
              <p className="small">{campaign.premise}</p>
            </section>
          )}
        </aside>
      </div>
    </div>
  );
}

function D20Die({ value, dimmed = false }: { value: number; dimmed?: boolean }) {
  const tone = value === 20 ? "crit" : value === 1 ? "fumble" : "";
  const classes = ["d20", tone, dimmed ? "dim" : ""].filter(Boolean).join(" ");
  return (
    <span className={classes} aria-hidden="true">
      <span>{value}</span>
    </span>
  );
}

function RollDice({ roll }: { roll: Roll }) {
  if (roll.dice && roll.dice.length > 1) {
    const keptIndex = roll.dice.indexOf(roll.d20);
    return (
      <span className="roll-dice">
        {roll.dice.map((die, index) => (
          <D20Die
            key={`${die}-${index}`}
            value={die}
            dimmed={index !== keptIndex}
          />
        ))}
      </span>
    );
  }
  return <D20Die value={roll.d20} />;
}

function HpBar({ character }: { character: CharacterSummary }) {
  const maxHp = character.max_hp > 0 ? character.max_hp : 1;
  const ratio = Math.min(1, Math.max(0, character.current_hp / maxHp));
  const tone = ratio > 0.5 ? "" : ratio > 0.25 ? "warn" : "low";
  const tempRatio = Math.min(1 - ratio, character.temp_hp / maxHp);
  return (
    <div
      className="hp-bar"
      title={`Хиты ${character.current_hp}/${character.max_hp}`}
    >
      <span
        className={`hp-fill${tone ? ` ${tone}` : ""}`}
        style={{ width: `${ratio * 100}%` }}
      />
      {character.temp_hp > 0 && (
        <span className="hp-temp" style={{ width: `${tempRatio * 100}%` }} />
      )}
      <span className="hp-label">
        {character.current_hp}/{character.max_hp}
        {character.temp_hp > 0 ? ` +${character.temp_hp}` : ""}
      </span>
    </div>
  );
}

function RollCard({ roll }: { roll: Roll }) {
  const contestText = rollContestText(roll);
  return (
    <div
      className={`roll-card ${roll.success ? "success" : "failure"}`}
      title="Бросок рассчитан сервером"
    >
      <div className="roll-dice-row">
        <RollDice roll={roll} />
        <div className="roll-info">
          <strong>{rollTitle(roll)}</strong>
          <span>{rollDiceText(roll)}</span>
        </div>
        <span className="roll-outcome">{rollOutcomeText(roll)}</span>
      </div>
      {contestText && <span className="roll-contest">{contestText}</span>}
    </div>
  );
}

function CombatCard({ combat }: { combat: CombatPayload }) {
  const lines = combatCardLines(combat);
  if (lines.length === 0) {
    return null;
  }
  return (
    <div className="combat-card" title="Боевые события рассчитаны сервером">
      <strong>
        Бой{combat.round !== undefined ? ` · раунд ${combat.round}` : ""}
      </strong>
      <ul>
        {lines.map((line, index) => (
          <li key={`${line}-${index}`}>{line}</li>
        ))}
      </ul>
      {combat.combat_over && <span className="combat-over">Бой завершён</span>}
    </div>
  );
}

function MemorySection({
  title,
  values,
}: {
  title: string;
  values: string[];
}) {
  return (
    <section className="memory-section">
      <h4>{title}</h4>
      {values.length === 0 ? (
        <p className="muted small">Пока пусто</p>
      ) : (
        <ul>
          {values.map((value, index) => (
            <li key={`${value}-${index}`}>{value}</li>
          ))}
        </ul>
      )}
    </section>
  );
}
