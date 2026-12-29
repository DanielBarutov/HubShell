import { useEffect, useState } from "react";
import {
  ApiError,
  type BackendWidgetNotification,
  type GameClubApi,
  type WidgetNotificationPayload,
} from "../../api";
import { WidgetNotificationForm } from "./WidgetNotificationForm";

function errorText(reason: unknown, fallback: string): string {
  if (reason instanceof ApiError && reason.status === 403) {
    return "Нет доступа к настройкам уведомлений слева от виджета";
  }
  return reason instanceof Error && reason.message ? reason.message : fallback;
}

export function WidgetNotificationsSettings({ api }: { api: GameClubApi }) {
  const [items, setItems] = useState<BackendWidgetNotification[]>([]);
  const [editing, setEditing] = useState<BackendWidgetNotification | null>(null);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [deletingId, setDeletingId] = useState<string | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [savedMessage, setSavedMessage] = useState<string | null>(null);
  const [reload, setReload] = useState(0);

  useEffect(() => {
    let active = true;
    setLoading(true);
    setLoadError(null);
    void api.getWidgetNotifications()
      .then((result) => {
        if (!active) return;
        setItems(result);
      })
      .catch((reason: unknown) => {
        if (active) setLoadError(errorText(reason, "Не удалось загрузить уведомления"));
      })
      .finally(() => { if (active) setLoading(false); });
    return () => { active = false; };
  }, [api, reload]);

  const busy = loading || saving || deletingId !== null;

  async function saveNotification(payload: WidgetNotificationPayload) {
    setSaving(true);
    setActionError(null);
    setSavedMessage(null);
    try {
      if (editing) {
        const updated = await api.updateWidgetNotification(editing.id, payload);
        setItems((current) => current.map((item) => item.id === updated.id ? updated : item));
        setSavedMessage("Уведомление обновлено");
      } else {
        const created = await api.createWidgetNotification(payload);
        setItems((current) => [...current, created]);
        setSavedMessage("Уведомление создано");
      }
      setEditing(null);
    } finally {
      setSaving(false);
    }
  }

  async function remove(item: BackendWidgetNotification) {
    if (!window.confirm("Удалить уведомление?")) return;
    setDeletingId(item.id);
    setActionError(null);
    setSavedMessage(null);
    try {
      await api.deleteWidgetNotification(item.id);
      setItems((current) => current.filter((entry) => entry.id !== item.id));
      if (editing?.id === item.id) setEditing(null);
      setSavedMessage("Уведомление удалено");
    } catch (reason: unknown) {
      setActionError(errorText(reason, "Не удалось удалить уведомление"));
    } finally {
      setDeletingId(null);
    }
  }

  return (
    <section className="card card-border mb-4 border-primary/15 bg-base-100/70" aria-label="Уведомления слева от виджета">
      <div className="card-body gap-4 p-4 sm:p-5">
        <h2 className="card-title text-base">Уведомления слева от виджета</h2>
        {loading && (
          <p role="status" className="text-sm text-base-content/65">
            <span className="loading loading-spinner loading-xs mr-2" />Загружаем уведомления…
          </p>
        )}
        {!loading && loadError && (
          <div role="alert" className="alert alert-error alert-soft text-sm">
            <span>{loadError}</span>
            <button type="button" className="btn btn-sm btn-ghost" onClick={() => setReload((value) => value + 1)}>
              Загрузить заново
            </button>
          </div>
        )}
        {savedMessage && !loading && !loadError && (
          <div role="status" className="alert alert-success alert-soft text-sm">
            <span>{savedMessage}</span>
          </div>
        )}
        {actionError && !loading && (
          <div role="alert" className="alert alert-error alert-soft text-sm">
            <span>{actionError}</span>
          </div>
        )}
        {!loading && !loadError && (
          <>
            <div className="flex flex-col gap-2">
              <h3 className="text-sm font-semibold">Список уведомлений</h3>
              {items.length === 0 ? (
                <p className="text-sm text-base-content/65">Уведомлений пока нет</p>
              ) : (
                items.map((item) => (
                  <div
                    key={item.id}
                    className="settings-row flex flex-col gap-2 rounded-xl border border-base-300 bg-base-100 px-3 py-2 sm:flex-row sm:items-center sm:justify-between"
                  >
                    <div className="min-w-0 flex flex-col gap-1">
                      <strong className="whitespace-pre-wrap break-words">{item.text}</strong>
                      <div className="flex flex-wrap items-center gap-2 text-xs text-base-content/70!">
                        <span className={item.enabled ? "badge badge-success badge-soft" : "badge badge-neutral badge-soft"}>
                          {item.enabled ? "Показывать" : "Скрыто"}
                        </span>
                        {item.audience_clients && <span className="badge badge-outline">Клиенты</span>}
                        {item.audience_guests && <span className="badge badge-outline">Гости</span>}
                        <span>{item.duration_seconds} сек.</span>
                      </div>
                    </div>
                    <div className="flex shrink-0 items-center gap-2">
                      <button
                        type="button"
                        className="btn btn-ghost btn-sm"
                        disabled={busy}
                        onClick={() => {
                          setEditing(item);
                          setActionError(null);
                          setSavedMessage(null);
                        }}
                      >
                        Редактировать
                      </button>
                      <button
                        type="button"
                        className="btn btn-error btn-ghost btn-sm"
                        disabled={busy}
                        onClick={() => void remove(item)}
                      >
                        {deletingId === item.id ? "Удаляем…" : "Удалить"}
                      </button>
                    </div>
                  </div>
                ))
              )}
            </div>
            <WidgetNotificationForm
              key={editing?.id ?? "new"}
              notification={editing}
              saving={saving}
              disabled={busy}
              onSave={saveNotification}
              onCancel={() => {
                setEditing(null);
                setActionError(null);
                setSavedMessage(null);
              }}
            />
          </>
        )}
      </div>
    </section>
  );
}
