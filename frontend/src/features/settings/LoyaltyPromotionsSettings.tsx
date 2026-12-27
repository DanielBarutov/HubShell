import { useEffect, useState } from "react";
import { Gift } from "lucide-react";
import { ApiError, GameClubApi } from "../../api";
import type {
  BackendLoyaltyGame,
  BackendLoyaltyProcess,
  BackendLoyaltyPromotion,
  LoyaltyCondition,
  LoyaltyPromotionPayload,
} from "../../api";
import { loyaltyConditionLabels } from "../../shared/constants";
import { cashMoney, localDateTimeValue } from "../../shared/formatters";

type Draft = {
  title: string;
  startsAt: string;
  endsAt: string;
  startsAtIso: string | null;
  endsAtIso: string | null;
  condition: LoyaltyCondition;
  gameKey: string;
  threshold: string;
  reward: string;
  repeatable: boolean;
  active: boolean;
};

const dateTime = new Intl.DateTimeFormat("ru-RU", {
  day: "2-digit",
  month: "2-digit",
  year: "numeric",
  hour: "2-digit",
  minute: "2-digit",
});

function parseMoneyCents(value: string): number | null {
  const normalized = value.trim().replace(",", ".");
  if (!/^\d+(?:\.\d{1,2})?$/.test(normalized)) return null;
  const [whole, fraction = ""] = normalized.split(".");
  const cents = Number(whole) * 100 + Number(fraction.padEnd(2, "0"));
  return Number.isSafeInteger(cents) ? cents : null;
}

function formatCentsInput(cents: number): string {
  const whole = Math.floor(cents / 100);
  const fraction = cents % 100;
  return fraction ? `${whole}.${String(fraction).padStart(2, "0")}` : String(whole);
}

function errorText(reason: unknown, fallback: string): string {
  if (reason instanceof ApiError && (reason.status === 401 || reason.status === 403)) {
    return "Нет доступа к настройке заданий";
  }
  return reason instanceof Error && reason.message ? reason.message : fallback;
}

function thresholdLabel(condition: LoyaltyCondition): string {
  if (condition === "game_time" || condition === "total_time") return "Порог, минут";
  if (condition === "visits") return "Порог, визитов";
  if (condition === "streak") return "Порог, дней";
  return "Порог, ₽";
}

function thresholdText(condition: LoyaltyCondition, threshold: number): string {
  if (condition === "game_time" || condition === "total_time") return `${threshold.toLocaleString("ru-RU")} мин`;
  if (condition === "visits") return `${threshold.toLocaleString("ru-RU")} визитов`;
  if (condition === "streak") return `${threshold.toLocaleString("ru-RU")} дней`;
  return cashMoney(threshold);
}

function newDraft(games: BackendLoyaltyGame[]): Draft {
  const start = new Date();
  const end = new Date(start.getTime() + 7 * 86_400_000);
  return {
    title: "",
    startsAt: localDateTimeValue(start),
    endsAt: localDateTimeValue(end),
    startsAtIso: null,
    endsAtIso: null,
    condition: "game_time",
    gameKey: games[0]?.key ?? "",
    threshold: "",
    reward: "",
    repeatable: false,
    active: true,
  };
}

function draftFromPromotion(promotion: BackendLoyaltyPromotion): Draft {
  return {
    title: promotion.title,
    startsAt: localDateTimeValue(new Date(promotion.starts_at)),
    endsAt: localDateTimeValue(new Date(promotion.ends_at)),
    startsAtIso: promotion.starts_at,
    endsAtIso: promotion.ends_at,
    condition: promotion.condition,
    gameKey: promotion.game_key ?? "",
    threshold: promotion.condition === "spend"
      ? formatCentsInput(promotion.threshold)
      : String(promotion.threshold),
    reward: formatCentsInput(promotion.reward_cents),
    repeatable: promotion.repeatable,
    active: promotion.active,
  };
}

function payloadFromDraft(draft: Draft): { payload: LoyaltyPromotionPayload | null; error: string | null } {
  const title = draft.title.trim();
  if (!title) return { payload: null, error: "Укажите название задания." };
  const start = new Date(draft.startsAtIso ?? draft.startsAt);
  const end = new Date(draft.endsAtIso ?? draft.endsAt);
  if (!draft.startsAt || !draft.endsAt || Number.isNaN(start.getTime()) || Number.isNaN(end.getTime())) {
    return { payload: null, error: "Укажите даты начала и окончания задания." };
  }
  if (start.getTime() >= end.getTime()) {
    return { payload: null, error: "Начало задания должно быть раньше окончания." };
  }
  if (draft.condition === "game_time" && !draft.gameKey) {
    return { payload: null, error: "Выберите игру для условия «Время в игре»." };
  }
  const thresholdInput = draft.threshold.trim();
  const threshold = draft.condition === "spend"
    ? parseMoneyCents(thresholdInput)
    : /^\d+$/.test(thresholdInput) ? Number(thresholdInput) : null;
  if (threshold === null || !Number.isSafeInteger(threshold) || threshold <= 0) {
    return { payload: null, error: "Укажите положительный целый порог." };
  }
  const reward = parseMoneyCents(draft.reward);
  if (reward === null) {
    return { payload: null, error: "Укажите сумму бонусов в рублях с точностью до 0,01." };
  }
  return {
    payload: {
      title,
      starts_at: draft.startsAtIso ?? start.toISOString(),
      ends_at: draft.endsAtIso ?? end.toISOString(),
      condition: draft.condition,
      game_key: draft.condition === "game_time" ? draft.gameKey : null,
      threshold,
      reward_cents: reward,
      repeatable: draft.repeatable,
      active: draft.active,
    },
    error: null,
  };
}

export function LoyaltyPromotionsSettings({ api }: { api: GameClubApi }) {
  const [promotions, setPromotions] = useState<BackendLoyaltyPromotion[]>([]);
  const [baseGames, setBaseGames] = useState<BackendLoyaltyGame[]>([]);
  const [processes, setProcesses] = useState<BackendLoyaltyProcess[]>([]);
  const [processesLoading, setProcessesLoading] = useState(true);
  const [processesError, setProcessesError] = useState<string | null>(null);
  const [processesReload, setProcessesReload] = useState(0);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [reload, setReload] = useState(0);
  const [editor, setEditor] = useState<BackendLoyaltyPromotion | null | undefined>(undefined);
  const [draft, setDraft] = useState<Draft | null>(null);
  const [saving, setSaving] = useState(false);
  const [saveError, setSaveError] = useState<string | null>(null);
  const [saved, setSaved] = useState(false);
  const [processTitle, setProcessTitle] = useState("");
  const [processName, setProcessName] = useState("");
  const [creatingProcess, setCreatingProcess] = useState(false);
  const [pendingProcessId, setPendingProcessId] = useState<string | null>(null);
  const [processError, setProcessError] = useState<string | null>(null);

  useEffect(() => {
    let active = true;
    setLoading(true);
    setLoadError(null);
    setEditor(undefined);
    setDraft(null);
    void Promise.all([api.listLoyaltyPromotions(), api.listLoyaltyGames()])
      .then(([items, gameList]) => {
        if (!active) return;
        setPromotions(items);
        setBaseGames(gameList);
      })
      .catch((reason: unknown) => {
        if (active) setLoadError(errorText(reason, "Не удалось загрузить задания"));
      })
      .finally(() => { if (active) setLoading(false); });
    return () => { active = false; };
  }, [api, reload]);

  useEffect(() => {
    let active = true;
    setProcessesLoading(true);
    setProcessesError(null);
    void api.listLoyaltyProcesses()
      .then((processList) => {
        if (active) setProcesses(processList);
      })
      .catch((reason: unknown) => {
        if (active) setProcessesError(errorText(reason, "Не удалось загрузить свои процессы"));
      })
      .finally(() => { if (active) setProcessesLoading(false); });
    return () => { active = false; };
  }, [api, processesReload]);

  function startNew() {
    setDraft(newDraft(games));
    setEditor(null);
    setSaveError(null);
    setSaved(false);
  }

  function startEdit(promotion: BackendLoyaltyPromotion) {
    setDraft(draftFromPromotion(promotion));
    setEditor(promotion);
    setSaveError(null);
    setSaved(false);
  }

  function closeEditor() {
    setEditor(undefined);
    setDraft(null);
    setSaveError(null);
  }

  function updateDraft(patch: Partial<Draft>) {
    setDraft((current) => current ? { ...current, ...patch } : current);
    setSaved(false);
  }

  const validation = draft ? payloadFromDraft(draft) : { payload: null, error: null };

  async function submit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (editor === undefined || !validation.payload || saving) return;
    setSaving(true);
    setSaveError(null);
    setSaved(false);
    try {
      const result = editor
        ? await api.updateLoyaltyPromotion(editor.id, validation.payload)
        : await api.createLoyaltyPromotion(validation.payload);
      setPromotions((current) => editor
        ? current.map((item) => item.id === result.id ? result : item)
        : [result, ...current.filter((item) => item.id !== result.id)]);
      setEditor(undefined);
      setDraft(null);
      setSaved(true);
    } catch (reason: unknown) {
      setSaveError(errorText(reason, "Не удалось сохранить задание"));
    } finally {
      setSaving(false);
    }
  }

  async function addProcess(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (creatingProcess || pendingProcessId !== null) return;
    const title = processTitle.trim();
    const process_name = processName.trim();
    if (!title || !process_name) {
      setProcessError("Укажите название и процесс Windows.");
      return;
    }
    setCreatingProcess(true);
    setProcessError(null);
    try {
      const created = await api.createLoyaltyProcess({ title, process_name });
      setProcesses((current) => [...current, created]);
      setProcessTitle("");
      setProcessName("");
    } catch (reason: unknown) {
      setProcessError(errorText(reason, "Не удалось добавить процесс"));
    } finally {
      setCreatingProcess(false);
    }
  }

  async function toggleProcess(process: BackendLoyaltyProcess) {
    if (creatingProcess || pendingProcessId !== null) return;
    setPendingProcessId(process.id);
    setProcessError(null);
    try {
      const updated = await api.updateLoyaltyProcess(process.id, { active: !process.active });
      setProcesses((current) => current.map((item) => item.id === updated.id ? updated : item));
    } catch (reason: unknown) {
      setProcessError(errorText(reason, "Не удалось обновить процесс"));
    } finally {
      setPendingProcessId(null);
    }
  }

  // Игры из /loyalty/games могут не включать процесс, созданный во время загрузки.
  const games: BackendLoyaltyGame[] = [
    ...baseGames,
    ...processes
      .filter((process) => !baseGames.some((game) => game.key === process.key))
      .map((process) => ({ key: process.key, title: process.title })),
  ];

  const gameTitle = (key: string | null) => games.find((game) => game.key === key)?.title ?? key;

  return (
    <section className="card card-border mb-4 border-primary/15 bg-base-100/70" aria-label="Задания">
      <div className="card-body gap-4 p-4 sm:p-5">
        <div className="flex flex-col gap-2 sm:flex-row sm:items-center sm:justify-between">
          <h2 className="card-title text-base"><Gift size={18} />Задания</h2>
          <button type="button" className="btn btn-primary btn-sm" onClick={startNew} disabled={loading || saving || loadError !== null}>
            Новое задание
          </button>
        </div>
        {saved && editor === undefined && <p role="status" className="text-sm text-success">Задание сохранено</p>}
        {loading && <p role="status" className="text-sm text-base-content/65"><span className="loading loading-spinner loading-xs mr-2" />Загружаем задания…</p>}
        {!loading && loadError && (
          <div role="alert" className="alert alert-error alert-soft text-sm">
            <span>{loadError}</span>
            <button type="button" className="btn btn-sm btn-ghost" onClick={() => setReload((value) => value + 1)}>Загрузить заново</button>
          </div>
        )}
        {!loading && !loadError && editor !== undefined && draft && (
          <form className="flex flex-col gap-3 rounded-xl border border-primary/15 bg-base-200/50 p-3" onSubmit={(event) => void submit(event)}>
            <h3 className="font-semibold">{editor ? "Изменение задания" : "Новое задание"}</h3>
            <label className="flex flex-col gap-1 text-xs text-base-content/70">
              Название
              <input className="input input-sm w-full" value={draft.title} disabled={saving}
                onChange={(event) => updateDraft({ title: event.target.value })} />
            </label>
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
              <label className="flex flex-col gap-1 text-xs text-base-content/70">
                Начало задания
                <input type="datetime-local" className="input input-sm w-full" value={draft.startsAt} disabled={saving}
                  onChange={(event) => updateDraft({ startsAt: event.target.value, startsAtIso: null })} />
              </label>
              <label className="flex flex-col gap-1 text-xs text-base-content/70">
                Окончание задания
                <input type="datetime-local" className="input input-sm w-full" value={draft.endsAt} disabled={saving}
                  onChange={(event) => updateDraft({ endsAt: event.target.value, endsAtIso: null })} />
              </label>
            </div>
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
              <label className="flex flex-col gap-1 text-xs text-base-content/70">
                Условие
                <select className="select select-sm w-full" value={draft.condition} disabled={saving}
                  onChange={(event) => {
                    const condition = event.target.value as LoyaltyCondition;
                    updateDraft({
                      condition,
                      gameKey: condition === "game_time" ? draft.gameKey || games[0]?.key || "" : draft.gameKey,
                    });
                  }}>
                  {(Object.entries(loyaltyConditionLabels) as Array<[LoyaltyCondition, string]>).map(([value, label]) => (
                    <option key={value} value={value}>{label}</option>
                  ))}
                </select>
              </label>
              {draft.condition === "game_time" && (
                <label className="flex flex-col gap-1 text-xs text-base-content/70">
                  Игра
                  <select className="select select-sm w-full" value={draft.gameKey} disabled={saving || !games.length}
                    onChange={(event) => updateDraft({ gameKey: event.target.value })}>
                    {!games.length && <option value="">Нет доступных игр</option>}
                    {games.map((game) => <option key={game.key} value={game.key}>{game.title}</option>)}
                  </select>
                </label>
              )}
              <label className="flex flex-col gap-1 text-xs text-base-content/70">
                {thresholdLabel(draft.condition)}
                <input className="input input-sm w-full" inputMode={draft.condition === "spend" ? "decimal" : "numeric"}
                  value={draft.threshold} disabled={saving}
                  onChange={(event) => updateDraft({ threshold: event.target.value })} />
              </label>
              <label className="flex flex-col gap-1 text-xs text-base-content/70">
                Сумма бонусов, ₽
                <input className="input input-sm w-full" inputMode="decimal" value={draft.reward} disabled={saving}
                  onChange={(event) => updateDraft({ reward: event.target.value })} />
              </label>
            </div>
            <div className="flex flex-wrap gap-4">
              <label className="flex items-center gap-2 text-sm">
                <input type="checkbox" className="toggle toggle-sm" checked={draft.repeatable} disabled={saving}
                  onChange={(event) => updateDraft({ repeatable: event.target.checked })} />
                Повторяемо
              </label>
              <label className="flex items-center gap-2 text-sm">
                <input type="checkbox" className="toggle toggle-sm" checked={draft.active} disabled={saving}
                  onChange={(event) => updateDraft({ active: event.target.checked })} />
                Активна
              </label>
            </div>
            {validation.error && <p role="alert" className="text-sm text-error">{validation.error}</p>}
            {saveError && <div role="alert" className="alert alert-error alert-soft text-sm"><span>{saveError}</span></div>}
            <div className="card-actions justify-end">
              <button type="button" className="btn btn-ghost btn-sm" onClick={closeEditor} disabled={saving}>Отмена</button>
              <button type="submit" className="btn btn-primary btn-sm" disabled={saving || validation.payload === null}>
                {saving ? "Сохраняем…" : "Сохранить задание"}
              </button>
            </div>
          </form>
        )}
        {!loading && !loadError && (promotions.length ? (
          <ul className="space-y-2">
            {promotions.map((promotion) => (
              <li key={promotion.id} className="rounded-xl border border-base-300 bg-base-100 px-3 py-2">
                <div className="flex flex-wrap items-start justify-between gap-2">
                  <div className="min-w-0 grow">
                    <strong className="block">{promotion.title}</strong>
                    <p className="text-xs text-base-content/65">
                      {dateTime.format(new Date(promotion.starts_at))} — {dateTime.format(new Date(promotion.ends_at))}
                    </p>
                    <p className="text-sm text-base-content/75">
                      {loyaltyConditionLabels[promotion.condition]}
                      {promotion.condition === "game_time" && promotion.game_key ? ` · ${gameTitle(promotion.game_key)}` : ""}
                      {` · порог ${thresholdText(promotion.condition, promotion.threshold)}`}
                    </p>
                    <p className="text-xs text-base-content/65">
                      Бонус: {cashMoney(promotion.reward_cents)} · {promotion.repeatable ? "Повторяемо" : "Разово"} · {promotion.active ? "Активна" : "Остановлена"}
                    </p>
                  </div>
                  <button type="button" className="btn btn-ghost btn-sm" onClick={() => startEdit(promotion)} disabled={saving}>
                    Изменить
                  </button>
                </div>
              </li>
            ))}
          </ul>
        ) : (
          <p className="p-3 text-sm text-base-content/65">Задания ещё не настроены</p>
        ))}
        {!loadError && (
          <section className="border-t border-base-300 pt-4" aria-label="Свои процессы">
            <h3 className="font-semibold">Свои процессы</h3>
            <p className="text-xs text-base-content/65">Процессы Windows для условия «Время в игре»</p>
            {processesLoading && (
              <p className="p-3 text-sm text-base-content/65">Загружаем свои процессы…</p>
            )}
            {!processesLoading && processesError && (
              <div role="alert" className="alert alert-error alert-soft mt-3 text-sm">
                <span>{processesError}</span>
                <button type="button" className="btn btn-sm btn-ghost"
                  onClick={() => setProcessesReload((value) => value + 1)}>Загрузить заново</button>
              </div>
            )}
            {!processesLoading && !processesError && (
              <>
                {processes.length ? (
                  <ul className="mt-3 space-y-2">
                    {processes.map((process) => (
                      <li key={process.id} className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-base-300 bg-base-100 px-3 py-2">
                        <div className="min-w-0 grow">
                          <strong className="block">{process.title}</strong>
                          <p className="text-xs text-base-content/65">
                            {process.process_name} · {process.active ? "Включён" : "Отключён"}
                          </p>
                        </div>
                        <button type="button" className="btn btn-ghost btn-sm"
                          onClick={() => void toggleProcess(process)}
                          disabled={creatingProcess || pendingProcessId !== null}>
                          {pendingProcessId === process.id
                            ? "Обновляем…"
                            : process.active ? "Отключить" : "Включить"}
                        </button>
                      </li>
                    ))}
                  </ul>
                ) : (
                  <p className="p-3 text-sm text-base-content/65">Свои процессы пока не добавлены</p>
                )}
                <form className="mt-3 flex flex-col gap-3 rounded-xl border border-primary/15 bg-base-200/50 p-3"
                  onSubmit={(event) => void addProcess(event)}>
                  <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                    <label className="flex flex-col gap-1 text-xs text-base-content/70">
                      Название процесса
                      <input className="input input-sm w-full" value={processTitle}
                        disabled={creatingProcess || pendingProcessId !== null}
                        onChange={(event) => setProcessTitle(event.target.value)} />
                    </label>
                    <label className="flex flex-col gap-1 text-xs text-base-content/70">
                      Процесс Windows
                      <input className="input input-sm w-full" placeholder="pubg.exe" value={processName}
                        disabled={creatingProcess || pendingProcessId !== null}
                        onChange={(event) => setProcessName(event.target.value)} />
                    </label>
                  </div>
                  {processError && <div role="alert" className="alert alert-error alert-soft text-sm"><span>{processError}</span></div>}
                  <div className="card-actions justify-end">
                    <button type="submit" className="btn btn-primary btn-sm"
                      disabled={creatingProcess || pendingProcessId !== null}>
                      {creatingProcess ? "Добавляем…" : "Добавить процесс"}
                    </button>
                  </div>
                </form>
              </>
            )}
          </section>
        )}
      </div>
    </section>
  );
}
