import { useEffect, useRef, useState } from "react";
import {
  ApiError,
  type BackendAnalyticsFinanceFilters,
  type BackendFinanceJournal,
  type FinanceJournalMetric,
  type GameClubApi,
} from "../../api";

const pageSize = 25;
const moscowDate = new Intl.DateTimeFormat("ru-RU", {
  timeZone: "Europe/Moscow", dateStyle: "short", timeStyle: "short",
});
const kindLabels = {
  payment: "Прямая оплата",
  refund: "Возврат",
  top_up: "Пополнение депозита",
  debit: "Расход депозита",
};

export function FinanceJournal({
  api, period, metric, title, labels, money, onClose,
}: {
  api: GameClubApi;
  period: BackendAnalyticsFinanceFilters;
  metric: FinanceJournalMetric;
  title: string;
  labels: {
    workstations: ReadonlyMap<string, string>;
    tariffs: ReadonlyMap<string, string>;
    paymentMethods: ReadonlyMap<string, string>;
  };
  money: (cents: number) => string;
  onClose: () => void;
}) {
  const heading = useRef<HTMLHeadingElement>(null);
  const [offset, setOffset] = useState(0);
  const [attempt, setAttempt] = useState(0);
  const [page, setPage] = useState<BackendFinanceJournal | null>(null);
  const [error, setError] = useState<number | null>(null);

  useEffect(() => heading.current?.focus(), []);
  useEffect(() => {
    let active = true;
    void api.getFinanceJournal(period, metric, offset, pageSize).then(
      (data) => { if (active) setPage(data); },
      (reason: unknown) => { if (active) setError(reason instanceof ApiError ? reason.status : 0); },
    );
    return () => { active = false; };
  }, [api, period, metric, offset, attempt]);

  const loading = page === null && error === null;
  const label = (values: ReadonlyMap<string, string>, key: string | null) =>
    key ? values.get(key) ?? key : "—";

  return (
    <section id="finance-journal" className="card mb-4 gap-3 border border-primary/25 p-4" aria-labelledby="finance-journal-title" aria-busy={loading}>
      <header className="flex items-start justify-between gap-3">
        <div>
          <h3 id="finance-journal-title" ref={heading} tabIndex={-1}>{title}: операции</h3>
          <p>Время операций по Москве</p>
        </div>
        <button type="button" className="btn btn-ghost btn-sm" onClick={onClose}>Закрыть</button>
      </header>
      {loading && <p role="status">Загружаем операции…</p>}
      {error !== null && (
        <p role="alert">
          {error === 403 ? "У вас нет права на финансовую детализацию." : "Не удалось загрузить операции."}
          {error !== 403 && (
            <button type="button" className="btn btn-ghost btn-sm" onClick={() => {
              setError(null);
              setAttempt(attempt + 1);
            }}>Повторить</button>
          )}
        </p>
      )}
      {page?.total_cents === null && <p>Источник данных недоступен.</p>}
      {page && page.total_cents !== null && (
        <>
          <p role="status">Итого за период: <strong>{money(page.total_cents)}</strong>. Операций: {page.total_count}.</p>
          {metric === "recognized_revenue_cents" && !page.refunds_available && (
            <p>Источник данных о возвратах недоступен.</p>
          )}
          {page.items.length === 0 ? <p>Операций по выбранным фильтрам нет.</p> : (
            <div className="analytics-table-scroll overflow-x-auto">
              <table className="analytics-data-table table table-sm">
                <thead>
                  <tr>
                    <th scope="col">Дата и время</th><th scope="col">Тип</th>
                    <th scope="col">Сумма</th><th scope="col">Оплата</th>
                    <th scope="col">Место</th><th scope="col">Тариф</th>
                    <th scope="col">Оператор</th><th scope="col">Исходная операция</th>
                  </tr>
                </thead>
                <tbody>
                  {page.items.map((row) => (
                    <tr key={row.source_id}>
                      <td className="whitespace-nowrap">{moscowDate.format(new Date(row.occurred_at))}</td>
                      <td>{row.kind === "payment" && row.operation_type === "product_sale"
                        ? "Продажа товара" : kindLabels[row.kind]}</td>
                      <td className="whitespace-nowrap tabular-nums">{money(row.amount_cents)}</td>
                      <td>{row.payment_method_key === "balance"
                        ? "Депозит" : label(labels.paymentMethods, row.payment_method_key)}</td>
                      <td>{row.equipment_type === "xbox" && "Xbox · "}{label(labels.workstations, row.workstation_key)}</td>
                      <td>{row.tariff_name ?? label(labels.tariffs, row.tariff_key)}</td>
                      <td>{row.operator_key ?? "—"}</td>
                      <td><code className="break-all">{row.operation_reference}</code></td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </>
      )}
      {(offset > 0 || (page && offset + pageSize < page.total_count)) && (
        <nav className="join self-start" aria-label="Страницы денежных операций">
          <button type="button" className="btn btn-sm join-item" disabled={loading || offset === 0}
            onClick={() => { setPage(null); setError(null); setOffset(offset - pageSize); }}>Назад</button>
          <button type="button" className="btn btn-sm join-item" disabled={!page || offset + pageSize >= page.total_count}
            onClick={() => { setPage(null); setOffset(offset + pageSize); }}>Далее</button>
        </nav>
      )}
    </section>
  );
}
