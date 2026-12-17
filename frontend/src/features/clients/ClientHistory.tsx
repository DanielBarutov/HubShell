import { useEffect, useState } from "react";
import type {
  BackendPaymentMethod, BackendTariff, ClientHistoryCursor, ClientHistoryEntry,
  ClientHistoryKind, GameClubApi,
} from "../../api";
import type { Workstation } from "../../types";
import { ANALYTICS_TIME_ZONE, getAnalyticsDateInputValue, getAnalyticsPeriodBounds } from "../dashboard/analytics";

const kinds: Record<ClientHistoryKind, string> = {
  top_up: "Пополнение",
  debit: "Списание",
  minutes: "Поминутная оплата",
  session: "Игровая сессия",
  product_sale: "Покупка товара",
  package_purchase: "Покупка пакета",
};
const paymentNames: Record<string, string> = {
  balance: "Депозит", cash: "Наличные", transfer: "Перевод",
};
const dateTime = new Intl.DateTimeFormat("ru-RU", {
  timeZone: ANALYTICS_TIME_ZONE, day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit",
});
const amount = new Intl.NumberFormat("ru-RU", { maximumFractionDigits: 2 });
const time = (value: string) => dateTime.format(new Date(value));

type Props = {
  api?: GameClubApi;
  clientId: string;
  workstations: Workstation[];
  tariffs: BackendTariff[];
  paymentMethods: BackendPaymentMethod[];
};
type FeedProps = Omit<Props, "api"> & {
  api: GameClubApi;
  startAt: string;
  endAt: string;
  kind?: ClientHistoryKind;
  sessionId?: string;
};

export function ClientHistory(props: Props) {
  const today = getAnalyticsDateInputValue();
  const [start, setStart] = useState(today);
  const [end, setEnd] = useState(today);
  const [kind, setKind] = useState<ClientHistoryKind | "">("");
  const valid = start && end && start <= end && Date.parse(end) - Date.parse(start) < 31 * 86_400_000;

  return (
    <section className="panel-section rounded-xl border border-primary/15 bg-base-200/40 p-4">
      <div className="mb-2 flex items-center justify-between gap-2">
        <h3 className="font-semibold">История операций</h3>
        <span className="text-xs text-base-content/65">Время Москвы</span>
      </div>
      {!props.api ? <p className="text-sm">История доступна при подключении к серверу.</p> : (
        <>
          <div className="mb-3 grid grid-cols-2 gap-2">
            <label className="min-w-0 text-xs">С
              <input aria-label="Начало периода" type="date" className="input input-sm w-full min-w-0" value={start} onChange={(e) => setStart(e.target.value)} />
            </label>
            <label className="min-w-0 text-xs">По
              <input aria-label="Конец периода" type="date" className="input input-sm w-full min-w-0" value={end} onChange={(e) => setEnd(e.target.value)} />
            </label>
            <select aria-label="Тип операции" className="select select-sm w-full" value={kind} onChange={(e) => setKind(e.target.value as ClientHistoryKind | "")}>
              <option value="">Все операции</option>
              {Object.entries(kinds).map(([key, label]) => <option key={key} value={key}>{label}</option>)}
            </select>
            <button type="button" className="btn btn-sm" onClick={() => {
              const date = getAnalyticsDateInputValue();
              setStart(date);
              setEnd(date);
            }}>Сегодня</button>
          </div>
          {valid ? (
            <HistoryFeed key={`${props.clientId}:${start}:${end}:${kind}`} {...props} api={props.api} {...getAnalyticsPeriodBounds(start, end)} kind={kind || undefined} />
          ) : <p role="status" className="text-sm">Выберите период не длиннее 31 дня. Начало должно быть не позже конца.</p>}
        </>
      )}
    </section>
  );
}

function HistoryFeed(props: FeedProps) {
  const { api, clientId, startAt, endAt, kind, sessionId } = props;
  const [items, setItems] = useState<ClientHistoryEntry[]>([]);
  const [next, setNext] = useState<ClientHistoryCursor | null>(null);
  const [before, setBefore] = useState<ClientHistoryCursor>();
  const [retry, setRetry] = useState(0);
  const [state, setState] = useState<"loading" | "ready" | "error">("loading");

  useEffect(() => {
    const controller = new AbortController();
    void api.listClientHistory(clientId, { startAt, endAt, kind, sessionId, before }, controller.signal)
      .then((page) => {
        if (controller.signal.aborted) return;
        setItems((current) => before ? [...current, ...page.items] : page.items);
        setNext(page.next_cursor);
        setState("ready");
      })
      .catch(() => {
        if (!controller.signal.aborted) setState("error");
      });
    return () => controller.abort();
  }, [api, clientId, startAt, endAt, kind, sessionId, before, retry]);

  return (
    <>
      {items.length > 0 && (
        <ul className="list divide-y divide-base-content/10">
          {items.map((item) => <HistoryRow key={`${item.kind}:${item.id}`} item={item} feed={props} />)}
        </ul>
      )}
      {state === "loading" && <p role="status" className="py-2 text-sm">Загружаем {sessionId ? "списания" : "историю"}…</p>}
      {state === "ready" && items.length === 0 && <p role="status" className="py-2 text-sm">За этот период операций нет.</p>}
      {state === "error" && (
        <div className="py-2 text-sm">
          <p role="alert">Не удалось загрузить {sessionId ? "списания" : "историю"}.</p>
          <button type="button" className="btn btn-sm mt-1" onClick={() => { setState("loading"); setRetry(retry + 1); }}>Повторить</button>
        </div>
      )}
      {state === "ready" && next && (
        <button type="button" className="btn btn-sm mt-2 w-full" onClick={() => { setState("loading"); setBefore(next); }}>Показать ещё</button>
      )}
    </>
  );
}

function HistoryRow({ item, feed }: { item: ClientHistoryEntry; feed: FeedProps }) {
  const [expanded, setExpanded] = useState(false);
  const place = feed.workstations.find((pc) => pc.id === item.workstation_id)?.name;
  const tariff = feed.tariffs.find((entry) => entry.id === item.tariff_id)?.name;
  const summary = item.kind === "minutes" && !feed.sessionId;
  const payments = item.payment_parts.map(({ method, amount_cents }) => {
    const name = feed.paymentMethods.find((entry) => entry.key === method)?.name ?? paymentNames[method] ?? method;
    return `${name}: ${amount.format(amount_cents / 100)} ₽`;
  });
  return (
    <li className="list-row grid-cols-[minmax(0,1fr)_auto] gap-x-2 gap-y-1 px-0 py-2 text-sm">
      <div className="min-w-0">
        <strong className="block wrap-anywhere">{item.product_name ?? kinds[item.kind]}{item.quantity !== null ? ` × ${item.quantity}` : ""}</strong>
        <time dateTime={item.session_started_at ?? item.occurred_at} className="text-xs text-base-content/70">
          {time(item.session_started_at ?? item.occurred_at)}
        </time>
        {item.session_ended_at && <span className="text-xs text-base-content/70"> до {time(item.session_ended_at)}</span>}
        {item.session_status === "active" && <p className="text-xs text-base-content/70">Идёт сейчас</p>}
        {(place || tariff || item.duration_minutes) && (
          <p className="wrap-anywhere text-xs text-base-content/70">{[place, item.kind !== "package_purchase" || !item.reason ? tariff : null, item.duration_minutes ? `${item.duration_minutes} мин` : null].filter(Boolean).join(", ")}</p>
        )}
        {item.reason && item.kind !== "minutes" && <p className="wrap-anywhere text-xs text-base-content/70">{item.reason}</p>}
        {payments.length > 0 && <p className="wrap-anywhere text-xs text-base-content/70">{payments.join(", ")}</p>}
        {!!item.bonus_amount_cents && <p className="text-xs">Бонусами: {amount.format(item.bonus_amount_cents / 100)}</p>}
        {item.actor_id && !item.actor_id.startsWith("v2-device:") && <p className="wrap-anywhere text-xs text-base-content/70">Автор: {item.actor_id}</p>}
      </div>
      {item.amount_cents !== null && (
        <strong className="whitespace-nowrap tabular-nums">{item.amount_cents > 0 ? "+" : ""}{amount.format(item.amount_cents / 100)} ₽</strong>
      )}
      {summary && item.session_id && (
        <div className="col-span-2">
          <button type="button" className="btn btn-xs" aria-expanded={expanded} onClick={() => setExpanded(!expanded)}>
            {expanded ? "Скрыть списания" : `Показать списания (${item.operation_count})`}
          </button>
          {expanded && <HistoryFeed {...feed} kind="minutes" sessionId={item.session_id} />}
        </div>
      )}
    </li>
  );
}
