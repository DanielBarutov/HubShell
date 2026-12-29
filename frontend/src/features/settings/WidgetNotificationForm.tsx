import { useState, type FormEvent } from "react";
import {
  ApiError,
  type BackendWidgetNotification,
  type GameClubApi,
  type WidgetNotificationPayload,
} from "../../api";

type Draft = WidgetNotificationPayload;

const emptyDraft: Draft = {
  enabled: true,
  audience_clients: true,
  audience_guests: false,
  duration_seconds: 20,
  text: "",
  qr_url: "",
};

function draftFromNotification(item: BackendWidgetNotification): Draft {
  return {
    enabled: item.enabled,
    audience_clients: item.audience_clients,
    audience_guests: item.audience_guests,
    duration_seconds: item.duration_seconds,
    text: item.text,
    qr_url: item.qr_url,
  };
}

function errorText(reason: unknown, fallback: string): string {
  if (reason instanceof ApiError && reason.status === 403) {
    return "Нет доступа к настройкам уведомлений слева от виджета";
  }
  return reason instanceof Error && reason.message ? reason.message : fallback;
}

export function WidgetNotificationForm({
  api,
  notification,
  busy,
  onSaved,
  onCancel,
}: {
  api: GameClubApi;
  notification: BackendWidgetNotification | null;
  busy: boolean;
  onSaved: (message: string) => Promise<void>;
  onCancel: () => void;
}) {
  const [draft, setDraft] = useState<Draft>(() =>
    notification ? draftFromNotification(notification) : emptyDraft,
  );
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const disabled = busy || saving;

  function updateDraft(patch: Partial<Draft>) {
    setDraft((current) => ({ ...current, ...patch }));
    setError(null);
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (disabled) return;
    const text = draft.text.trim();
    const qrUrl = draft.qr_url.trim();
    if (!text) {
      setError("Введите текст сообщения");
      return;
    }
    if (text.length > 512) {
      setError("Текст сообщения не должен превышать 512 символов");
      return;
    }
    if (!draft.audience_clients && !draft.audience_guests) {
      setError("Выберите хотя бы одну аудиторию");
      return;
    }
    if (!Number.isInteger(draft.duration_seconds) || draft.duration_seconds < 1 || draft.duration_seconds > 86400) {
      setError("Укажите целую длительность от 1 до 86400 секунд");
      return;
    }
    const payload: WidgetNotificationPayload = {
      enabled: draft.enabled,
      audience_clients: draft.audience_clients,
      audience_guests: draft.audience_guests,
      duration_seconds: draft.duration_seconds,
      text,
      qr_url: qrUrl,
    };
    setSaving(true);
    setError(null);
    try {
      if (notification) {
        await api.updateWidgetNotification(notification.id, payload);
      } else {
        await api.createWidgetNotification(payload);
      }
      await onSaved(notification ? "Уведомление обновлено" : "Уведомление создано");
      setDraft(emptyDraft);
    } catch (reason: unknown) {
      setError(errorText(reason, "Не удалось сохранить уведомление"));
    } finally {
      setSaving(false);
    }
  }

  return (
    <form
      className="flex flex-col gap-3 rounded-xl border border-base-300 bg-base-200/50 p-3"
      onSubmit={(event) => void submit(event)}
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h3 className="text-sm font-semibold">
          {notification ? "Редактировать уведомление" : "Новое уведомление"}
        </h3>
        {saving && (
          <p role="status" className="text-xs text-base-content/65">
            <span className="loading loading-spinner loading-xs mr-2" />Сохраняем…
          </p>
        )}
        {notification && (
          <button type="button" className="btn btn-ghost btn-sm ml-auto" disabled={disabled} onClick={onCancel}>
            Отмена
          </button>
        )}
      </div>
      <label className="flex items-center gap-3 text-sm">
        <input
          type="checkbox"
          className="toggle toggle-sm"
          checked={draft.enabled}
          disabled={disabled}
          onChange={(event) => updateDraft({ enabled: event.target.checked })}
        />
        Показывать
      </label>
      <div className="flex flex-wrap gap-4 text-sm">
        <label className="flex items-center gap-2">
          <input
            type="checkbox"
            className="checkbox checkbox-sm"
            checked={draft.audience_clients}
            disabled={disabled}
            onChange={(event) => updateDraft({ audience_clients: event.target.checked })}
          />
          Клиенты
        </label>
        <label className="flex items-center gap-2">
          <input
            type="checkbox"
            className="checkbox checkbox-sm"
            checked={draft.audience_guests}
            disabled={disabled}
            onChange={(event) => updateDraft({ audience_guests: event.target.checked })}
          />
          Гости
        </label>
      </div>
      <label className="flex flex-col gap-1 text-xs text-base-content/70">
        Длительность показа, секунд
        <input
          className="input input-sm w-full"
          type="number"
          min={1}
          max={86400}
          step={1}
          value={draft.duration_seconds}
          disabled={disabled}
          onChange={(event) => updateDraft({ duration_seconds: Number(event.target.value) })}
        />
      </label>
      <label className="flex flex-col gap-1 text-xs text-base-content/70">
        Текст сообщения
        <textarea
          className="textarea textarea-sm w-full"
          rows={3}
          value={draft.text}
          disabled={disabled}
          placeholder="Добро пожаловать!"
          onChange={(event) => updateDraft({ text: event.target.value })}
        />
      </label>
      <label className="flex flex-col gap-1 text-xs text-base-content/70">
        Ссылка для QR-кода (необязательно)
        <input
          className="input input-sm w-full"
          value={draft.qr_url}
          disabled={disabled}
          placeholder="https://example.com/bonus"
          onChange={(event) => updateDraft({ qr_url: event.target.value })}
        />
      </label>
      {error && (
        <div role="alert" className="alert alert-error alert-soft text-sm">
          <span>{error}</span>
        </div>
      )}
      <div className="card-actions justify-end">
        <button type="submit" className="btn btn-primary btn-sm" disabled={disabled}>
          {saving ? "Сохраняем…" : notification ? "Сохранить изменения" : "Добавить уведомление"}
        </button>
      </div>
    </form>
  );
}
