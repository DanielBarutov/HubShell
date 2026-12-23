import { useEffect, useRef, useState } from "react";
import { ApiError, GameClubApi } from "../../api";
import type {
  BackendClientLoyalty,
  BackendClientLoyaltyPromotion,
  LoyaltyCondition,
} from "../../api";
import { loyaltyConditionLabels } from "../../shared/constants";
import { cashMoney, formatMinutes } from "../../shared/formatters";

const POLL_INTERVAL_MS = 5000;

const dateTime = new Intl.DateTimeFormat("ru-RU", {
  day: "2-digit",
  month: "2-digit",
  year: "numeric",
  hour: "2-digit",
  minute: "2-digit",
});

const statusLabels: Record<BackendClientLoyaltyPromotion["status"], string> = {
  active: "Активна",
  upcoming: "Ожидается",
  ended: "Завершена",
};

function progressText(condition: LoyaltyCondition, value: number): string {
  if (condition === "game_time" || condition === "total_time") return formatMinutes(value);
  if (condition === "spend") return cashMoney(value);
  return value.toLocaleString("ru-RU");
}

function thresholdText(condition: LoyaltyCondition, value: number): string {
  if (condition === "game_time" || condition === "total_time") return formatMinutes(value);
  if (condition === "spend") return cashMoney(value);
  if (condition === "visits") return `${value.toLocaleString("ru-RU")} визитов`;
  return `${value.toLocaleString("ru-RU")} дней`;
}

function loyaltyErrorText(reason: unknown): string {
  if (reason instanceof ApiError && reason.status === 403) return "Нет доступа к заданиям и акциям";
  return reason instanceof Error && reason.message ? reason.message : "Не удалось загрузить задания и акции";
}

export function ClientLoyalty({
  api,
  clientId,
  onLoaded,
}: {
  api: GameClubApi;
  clientId: string;
  onLoaded?: () => void;
}) {
  const [loyalty, setLoyalty] = useState<BackendClientLoyalty | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const loadRef = useRef<() => void>(() => {});
  const pendingRef = useRef<Promise<void> | null>(null);

  useEffect(() => {
    let active = true;
    let inFlight = false;
    let fetching = false;
    let refreshAfterCurrent = false;
    let timer: ReturnType<typeof setTimeout> | undefined;

    setLoyalty(null);
    setError(null);
    setLoading(true);

    function stopTimer() {
      if (timer !== undefined) {
        clearTimeout(timer);
        timer = undefined;
      }
    }

    function schedule() {
      stopTimer();
      if (!active || document.visibilityState !== "visible") return;
      timer = setTimeout(() => {
        timer = undefined;
        if (inFlight) {
          refreshAfterCurrent = true;
        } else {
          void load();
        }
      }, POLL_INTERVAL_MS);
    }

    async function load() {
      if (!active || inFlight) return;
      inFlight = true;
      stopTimer();
      let settled: Promise<void> | null = null;
      try {
        const previous = pendingRef.current;
        if (previous) await previous;
        if (!active) return;
        fetching = true;
        // Интервал следующего опроса отсчитывается от старта запроса, а не от ответа.
        schedule();
        const request = api.getClientLoyalty(clientId);
        settled = request.then(
          () => undefined,
          () => undefined,
        );
        pendingRef.current = settled;
        const value = await request;
        if (!active) return;
        setLoyalty(value);
        setError(null);
        setLoading(false);
        onLoaded?.();
      } catch (reason: unknown) {
        if (!active) return;
        setLoading(false);
        setError(loyaltyErrorText(reason));
      } finally {
        fetching = false;
        if (settled && pendingRef.current === settled) pendingRef.current = null;
        inFlight = false;
        if (!active) return;
        if (refreshAfterCurrent) {
          refreshAfterCurrent = false;
          if (document.visibilityState === "visible") {
            void load();
            return;
          }
        }
      }
    }

    function onVisibilityChange() {
      if (document.visibilityState === "visible") {
        if (fetching) {
          refreshAfterCurrent = true;
        } else if (!inFlight) {
          void load();
        }
      } else {
        refreshAfterCurrent = false;
        stopTimer();
      }
    }

    loadRef.current = () => { void load(); };
    document.addEventListener("visibilitychange", onVisibilityChange);
    void load();

    return () => {
      active = false;
      stopTimer();
      document.removeEventListener("visibilitychange", onVisibilityChange);
      loadRef.current = () => {};
    };
  }, [api, clientId, onLoaded]);

  const retry = () => {
    if (!loyalty) {
      setLoading(true);
      setError(null);
    }
    loadRef.current();
  };

  const gameTitle = (key: string | null) =>
    loyalty?.games.find((game) => game.game_key === key)?.title ?? key;

  return (
    <section className="panel-section rounded-xl border border-primary/15 bg-base-200/40 p-4" aria-label="Задания и акции">
      <h3 className="mb-2 font-semibold">Задания и акции</h3>
      {loading && (
        <p role="status" className="text-sm text-base-content/65">
          <span className="loading loading-spinner loading-xs mr-2" />Загружаем задания и акции…
        </p>
      )}
      {!loading && error && (
        <div role="alert" className="alert alert-error alert-soft text-sm">
          <span>{error}</span>
          <button type="button" className="btn btn-sm btn-ghost" onClick={retry}>
            Повторить
          </button>
        </div>
      )}
      {!loading && loyalty && (
        <div className="flex flex-col gap-3 text-sm">
          <div>
            <h4 className="mb-1 text-xs font-semibold uppercase tracking-wide text-base-content/60">Игры и часы</h4>
            {loyalty.games.length ? (
              <ul className="list divide-y divide-base-content/10">
                {loyalty.games.map((game) => (
                  <li key={game.game_key} className="flex justify-between gap-2 py-1">
                    <span>{game.title}</span>
                    <strong>{formatMinutes(game.minutes)}</strong>
                  </li>
                ))}
              </ul>
            ) : (
              <p className="text-base-content/65">Игровая активность ещё не зафиксирована</p>
            )}
          </div>
          <div>
            <h4 className="mb-1 text-xs font-semibold uppercase tracking-wide text-base-content/60">Активные акции</h4>
            {loyalty.promotions.length ? (
              <ul className="space-y-2">
                {loyalty.promotions.map((promotion) => (
                  <li key={promotion.id} className="border-t border-primary/15 pt-2">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <strong>{promotion.title}</strong>
                      <span className="badge badge-soft badge-neutral">{statusLabels[promotion.status]}</span>
                    </div>
                    <p className="text-xs text-base-content/70">
                      {loyaltyConditionLabels[promotion.condition]}
                      {promotion.condition === "game_time" && promotion.game_key ? ` · ${gameTitle(promotion.game_key)}` : ""}
                    </p>
                    <p>
                      Прогресс: {progressText(promotion.condition, promotion.progress)} из{" "}
                      {thresholdText(promotion.condition, promotion.threshold)}
                    </p>
                    <p className="text-xs text-base-content/70">
                      Выдано наград: {promotion.awarded_count} · сумма: {cashMoney(promotion.rewarded_cents)}
                    </p>
                  </li>
                ))}
              </ul>
            ) : (
              <p className="text-base-content/65">Акции и задания пока не настроены</p>
            )}
          </div>
          <div>
            <h4 className="mb-1 text-xs font-semibold uppercase tracking-wide text-base-content/60">История выдач</h4>
            {loyalty.rewards.length ? (
              <ul className="space-y-1">
                {loyalty.rewards.map((reward) => (
                  <li key={reward.id} className="border-t border-primary/15 pt-1 break-words">
                    <time dateTime={reward.issued_at} className="text-xs text-base-content/65">
                      {dateTime.format(new Date(reward.issued_at))}
                    </time>
                    {" · "}
                    <strong>{reward.promotion_title}</strong>
                    {" · "}Достижение №{reward.achievement_number}
                    {" · "}{cashMoney(reward.reward_cents)}
                  </li>
                ))}
              </ul>
            ) : (
              <p className="text-base-content/65">Наград пока нет</p>
            )}
          </div>
        </div>
      )}
    </section>
  );
}
