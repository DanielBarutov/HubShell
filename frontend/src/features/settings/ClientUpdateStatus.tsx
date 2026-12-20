import { useEffect, useRef, useState } from "react";
import { Download, Power, RefreshCw } from "lucide-react";
import { GameClubApi } from "../../api";
import type { BackendClientUpdateStatus, ClientUpdateDeviceStatus } from "../../api";
import { describeClientUpdateReason } from "../../adapters";
import type { Workstation } from "../../types";
import { generateUUID } from "../../utils/uuid";

const phases = {
  polling: "Ожидаем готовность ПК",
  preparing: "Подготовка обновления",
  authorized: "Обновление клиентов",
  failed: "Ошибка доставки",
  completed: "Доставка завершена",
};
const statuses: Record<ClientUpdateDeviceStatus, string> = {
  confirmed: "Обновлён", unreachable: "Нет свежего ответа", failed: "Ошибка",
  rolled_back: "Выполнен откат", active_session: "Идёт сеанс", pending_facts: "Ожидаем сверку",
  not_ready: "Не готов", waiting_gui: "Ожидаем запуск клиента", ready: "Готов",
  installing: "Замена файла", verifying: "Проверка запуска",
  awaiting_agent: "Ожидаем службу обновления", disabled: "Отключён оператором",
};
const releaseFreshnessMs = 30_000;

export function ClientUpdateStatus({ api, pcs }: { api: GameClubApi; pcs: Workstation[] }) {
  const [data, setData] = useState<BackendClientUpdateStatus | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [reload, setReload] = useState(0);
  const [retrying, setRetrying] = useState<string | null>(null);
  const [retryError, setRetryError] = useState<string | null>(null);
  const [restartingAll, setRestartingAll] = useState(false);
  const [restartSuccess, setRestartSuccess] = useState<string | null>(null);
  const [restartError, setRestartError] = useState<string | null>(null);
  const retryOperations = useRef<Record<string, string>>({});
  const retryController = useRef<AbortController | null>(null);
  const restartingRef = useRef(false);

  useEffect(() => {
    let active = true;
    let timer: ReturnType<typeof setTimeout>;
    let controller: AbortController | null = null;
    setLoading(true);
    setError(null);
    async function poll() {
      const request = new AbortController();
      controller = request;
      const deadline = setTimeout(() => request.abort(), 10000);
      try {
        const current = await api.getClientUpdateStatus(request.signal);
        if (active) { setData(current); setError(null); }
      } catch (reason) {
        if (active) {
          setData(null);
          setError(request.signal.aborted ? "Сервер не отвечает" : reason instanceof Error ? reason.message : "Не удалось получить статус доставки");
        }
      } finally {
        clearTimeout(deadline);
        if (active) { setLoading(false); timer = setTimeout(() => void poll(), 5000); }
      }
    }
    void poll();
    return () => { active = false; clearTimeout(timer); controller?.abort(); retryController.current?.abort(); };
  }, [api, reload]);

  async function retryCurrent(deploymentId: string, roundId?: string | null) {
    const key = `${deploymentId}:${roundId ?? ""}`;
    const operation = retryOperations.current[key] ??= generateUUID();
    const request = new AbortController();
    retryController.current = request;
    const deadline = setTimeout(() => request.abort(), 10000);
    setRetrying(deploymentId);
    setRetryError(null);
    try {
      await api.retryClientUpdateCurrent(deploymentId, operation, request.signal);
      delete retryOperations.current[key];
      setReload((value) => value + 1);
    } catch (reason) {
      setRetryError(request.signal.aborted ? "Повтор не подтверждён сервером. Обновите статус и повторите запрос."
        : reason instanceof Error ? reason.message : "Не удалось повторить обновление");
    } finally {
      clearTimeout(deadline);
      setRetrying(null);
    }
  }

  const restartTargets = pcs.filter((pc) => {
    if (pc.equipmentType === "xbox" || pc.status === "offline" || pc.status === "maintenance") {
      return false;
    }
    return true;
  });

  async function restartAll() {
    if (restartingRef.current || restartTargets.length === 0) {
      return;
    }
    if (!window.confirm(`Перезагрузить ${restartTargets.length} ПК? Клиенты будут заблокированы, перезагрузка Windows начнётся через 5 секунд.`)) {
      return;
    }
    restartingRef.current = true;
    setRestartingAll(true);
    setRestartSuccess(null);
    setRestartError(null);
    try {
      const results = await Promise.allSettled(
        restartTargets.map((pc) => api.dispatchDeviceCommand(pc.id, "system.restart", generateUUID())),
      );
      const succeeded = results.filter((result) => result.status === "fulfilled").length;
      const failures = restartTargets.flatMap((pc, index) => {
        const result = results[index];
        return result.status === "rejected"
          ? [`${pc.name}: ${result.reason instanceof Error ? result.reason.message : "не удалось отправить команду"}`]
          : [];
      });
      if (succeeded > 0) {
        setRestartSuccess(`Команда перезапуска отправлена: ${succeeded} из ${restartTargets.length} ПК`);
      }
      if (failures.length > 0) {
        setRestartError(`${succeeded > 0 ? "Не удалось отправить команду" : "Команда перезапуска не отправлена"}: ${failures.join("; ")}`);
      }
    } finally {
      restartingRef.current = false;
      setRestartingAll(false);
    }
  }

  const delivery = data?.deployment;
  const independent = delivery?.mode === "independent";
  const observedAt = Date.parse(delivery?.observed_at ?? "");
  const devices = delivery?.devices.map((device) => {
    const age = observedAt - Date.parse(device.received_at ?? "");
    const fresh = age >= 0 && age <= releaseFreshnessMs;
    return { ...device, fresh, pc: pcs.find((pc) => pc.id === device.workstation_id) };
  }) ?? [];
  const currentCount = devices.filter((device) => device.fresh && device.running_release_id === delivery?.release_id).length;
  const legacyDevices = independent ? devices.filter((device) => device.deployment_id) : devices;
  return <section className="card card-border mb-4 border-primary/15 bg-base-100/70" aria-label="Обновления клиентов">
    <div className="card-body gap-4 p-4 sm:p-5">
      <div className="flex flex-col gap-2 sm:flex-row sm:items-center sm:justify-between">
        <h2 className="card-title text-base"><Download size={18} aria-hidden="true" />Обновления клиентов</h2>
        <div className="flex flex-wrap items-center gap-2">
          <button type="button" className="btn btn-sm btn-ghost" disabled={loading || retrying !== null}
            onClick={() => setReload((value) => value + 1)} aria-label="Обновить статус доставки">
            <RefreshCw size={14} aria-hidden="true" />Обновить
          </button>
          <button type="button" className="btn btn-sm btn-ghost"
            disabled={restartTargets.length === 0 || restartingAll}
            onClick={() => void restartAll()}>
            <Power size={14} aria-hidden="true" />{restartingAll ? "Отправляем…" : "Перезагрузить доступные ПК"}
          </button>
        </div>
      </div>
      {loading && <p role="status" className="text-sm text-base-content/65">Загружаем статус обновления…</p>}
      {error && <p role="alert" className="alert alert-error alert-soft text-sm">Статус недоступен: {error}</p>}
      {retryError && <p role="alert" className="alert alert-error alert-soft text-sm">{retryError}</p>}
      {restartSuccess && <p role="status" className="text-sm text-success">{restartSuccess}</p>}
      {restartError && <p role="alert" className="alert alert-error alert-soft text-sm">{restartError}</p>}
      {!loading && data && !delivery && <p className="text-sm text-base-content/65">Доставок ещё не было.</p>}
      {!loading && delivery && <>
        {independent && <>
          <div>
            <p className="break-all font-medium">{delivery.release_id}</p>
            <p className="text-xs text-base-content/60">Состояние на {new Date(delivery.observed_at).toLocaleString("ru-RU")}</p>
          </div>
          {delivery.total > 0 ? <>
            <p className="text-sm"><strong>{currentCount}/{delivery.total} ПК</strong> на текущей версии</p>
            <div className="overflow-x-auto">
              <table className="table table-sm">
                <caption className="sr-only">Фактические версии клиентов</caption>
                <thead><tr><th>ПК</th><th>Версия клиента</th><th>Состояние</th><th>Последняя проверка</th><th>Последний ответ</th></tr></thead>
                <tbody>{devices.map((device) => {
                  const reasonInfo = device.error_code ? describeClientUpdateReason(device.error_code) : undefined;
                  return <tr key={device.device_id}>
                    <th>{device.pc?.name ?? device.device_id}</th>
                    <td className="max-w-64 break-all">{device.running_release_id ?? "—"}</td>
                    <td>{!device.fresh ? "Нет свежего ответа"
                      : !device.running_release_id ? "Версия неизвестна"
                      : device.running_release_id === delivery.release_id ? "На текущей версии" : "Другая версия"}
                      {device.status === "disabled" && <p className="text-xs text-base-content/60">Отключён оператором</p>}</td>
                    <td className="max-w-80">
                      {device.pc?.clientUpdateResult ?? "—"}
                      {device.error_code && <p className="text-xs text-error">
                        Причина: {device.error_code}
                        {reasonInfo && ` — ${reasonInfo.text}.${reasonInfo.action ? ` ${reasonInfo.action}` : ""}`}
                      </p>}
                    </td>
                    <td>{device.received_at ? <time dateTime={device.received_at}>{new Date(device.received_at).toLocaleTimeString("ru-RU")}</time> : "—"}</td>
                  </tr>;
                })}</tbody>
              </table>
            </div>
          </> : <p className="text-sm text-base-content/65">Управляемых ПК пока нет.</p>}
        </>}
        {!independent && <>
        <div className="flex flex-col gap-2 sm:flex-row sm:items-center sm:justify-between">
          <div><p className="break-all font-medium">{delivery.release_id}</p>
            <p className="text-xs text-base-content/60">Начато {new Date(delivery.created_at).toLocaleString("ru-RU")}</p></div>
          <span className={`badge badge-soft ${delivery.phase === "failed" ? "badge-error" : delivery.phase === "completed" ? "badge-success" : "badge-info"}`}>
            {phases[delivery.phase]}
          </span>
        </div>
        {delivery.total > 0 ? <p className="text-sm">Подтверждено обновление: <strong>{delivery.confirmed}/{delivery.total} ПК</strong></p>
          : <p className="text-sm text-base-content/65">Управляемых ПК пока нет.</p>}
        <p className="text-xs text-base-content/60">Состояние на {new Date(delivery.observed_at).toLocaleString("ru-RU")}</p>
        {delivery.phase === "failed" ? <p className="text-sm text-error">Парк остаётся закрытым до устранения ошибки.</p>
          : delivery.phase === "polling" ? <p className="text-sm text-base-content/65">Занятый или недоступный ПК задерживает обновление всего парка.</p>
          : delivery.phase !== "completed" && <p className="text-sm text-base-content/65">Новые сеансы заблокированы на время обновления.</p>}
        </>}
        {legacyDevices.length > 0 && <details className="collapse collapse-arrow" open={!independent}>
          <summary className="collapse-title text-sm font-medium">{independent ? "Серверные задания обновления" : "Устройства доставки"} ({legacyDevices.length})</summary>
          <div className="collapse-content overflow-x-auto">
          <table className="table table-sm">
            <caption className="sr-only">Состояние обновления каждого ПК</caption>
            <thead><tr><th>ПК</th><th>Версия клиента</th><th>Состояние</th><th>Последний ответ</th></tr></thead>
            <tbody>{legacyDevices.map((device) => <tr key={device.device_id}>
              <th>{device.pc?.name ?? device.device_id}</th>
              <td className="max-w-64 break-all">{independent
                ? <span>Назначено: {device.assigned_release_id ?? delivery.release_id}</span>
                : <span>{device.old_release_id ?? "—"} → {device.running_release_id ?? "—"}</span>}</td>
              <td><span>{statuses[device.status] ?? "Неизвестно"}</span>
                {device.error_code && <p className="text-xs text-error">Код: {device.error_code}</p>}
                {independent && device.deployment_id && (device.status === "failed" || device.status === "rolled_back") &&
                  <button type="button" className="btn btn-xs btn-outline mt-2" disabled={retrying !== null}
                    onClick={() => void retryCurrent(device.deployment_id!, device.round_id)}
                  aria-label={`Повторить обновление на ${device.pc?.name ?? device.device_id}`}>
                    {retrying === device.deployment_id ? "Отправляем…" : "Повторить с текущей версией"}
                  </button>}</td>
              <td>{device.received_at ? <time dateTime={device.received_at}>{new Date(device.received_at).toLocaleTimeString("ru-RU")}</time> : "—"}</td>
            </tr>)}</tbody>
          </table>
          </div>
        </details>}
      </>}
    </div>
  </section>;
}
