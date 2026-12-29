import { useEffect, useState, type FormEvent } from "react";
import {
  ApiError,
  type BackendPostLoginNotificationSettings,
  type GameClubApi,
  type PostLoginNotificationSettingsPayload,
} from "../../api";

type Draft = PostLoginNotificationSettingsPayload;

const defaultGuestText = "Бонусные рубли доступны только при входе в аккаунт.";

function draftFromSettings(settings: BackendPostLoginNotificationSettings): Draft {
  return {
    enabled: settings.enabled,
    account_text: settings.account_text,
    guest_text: settings.guest_text,
    qr_url: settings.qr_url,
  };
}

function errorText(reason: unknown, fallback: string): string {
  if (reason instanceof ApiError && reason.status === 403) {
    return "Нет доступа к настройкам уведомления после входа";
  }
  return reason instanceof Error && reason.message ? reason.message : fallback;
}

export function PostLoginNotificationSettings({ api }: { api: GameClubApi }) {
  const [settings, setSettings] = useState<BackendPostLoginNotificationSettings | null>(null);
  const [draft, setDraft] = useState<Draft>({
    enabled: false,
    account_text: "",
    guest_text: "",
    qr_url: "",
  });
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [saved, setSaved] = useState(false);
  const [reload, setReload] = useState(0);

  useEffect(() => {
    let active = true;
    setLoading(true);
    setError(null);
    void api.getPostLoginNotificationSettings()
      .then((result) => {
        if (!active) return;
        setSettings(result);
        setDraft(draftFromSettings(result));
      })
      .catch((reason: unknown) => {
        if (active) setError(errorText(reason, "Не удалось загрузить настройки уведомления после входа"));
      })
      .finally(() => { if (active) setLoading(false); });
    return () => { active = false; };
  }, [api, reload]);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!settings || saving) return;
    setSaving(true);
    setError(null);
    setSaved(false);
    try {
      const guestText = draft.guest_text.trim();
      const result = await api.updatePostLoginNotificationSettings({
        enabled: draft.enabled,
        account_text: draft.account_text.trim(),
        guest_text: draft.enabled && !guestText ? defaultGuestText : guestText,
        qr_url: draft.qr_url.trim(),
      });
      setSettings(result);
      setDraft(draftFromSettings(result));
      setSaved(true);
    } catch (reason: unknown) {
      setError(errorText(reason, "Не удалось сохранить настройки уведомления после входа"));
    } finally {
      setSaving(false);
    }
  }

  return (
    <section className="card card-border mb-4 border-primary/15 bg-base-100/70" aria-label="Уведомление после входа">
      <div className="card-body gap-4 p-4 sm:p-5">
        <h2 className="card-title text-base">Уведомление после входа</h2>
        {loading && (
          <p role="status" className="text-sm text-base-content/65">
            <span className="loading loading-spinner loading-xs mr-2" />Загружаем настройки…
          </p>
        )}
        {!loading && error && (
          <div role="alert" className="alert alert-error alert-soft text-sm">
            <span>{error}</span>
            {!settings && (
              <button type="button" className="btn btn-sm btn-ghost" onClick={() => setReload((value) => value + 1)}>
                Загрузить заново
              </button>
            )}
          </div>
        )}
        {!loading && settings && (
          <form className="flex flex-col gap-3" onSubmit={(event) => void submit(event)}>
            <label className="flex items-center gap-3 text-sm">
              <input
                type="checkbox"
                className="toggle toggle-sm"
                checked={draft.enabled}
                disabled={saving}
                onChange={(event) => {
                  setDraft((current) => ({ ...current, enabled: event.target.checked }));
                  setSaved(false);
                }}
              />
              Показывать уведомление после входа
            </label>
            <label className="flex flex-col gap-1 text-xs text-base-content/70">
              Текст для аккаунта
              <textarea
                className="textarea textarea-sm w-full"
                rows={3}
                value={draft.account_text}
                disabled={saving}
                placeholder="Добро пожаловать!"
                onChange={(event) => {
                  setDraft((current) => ({ ...current, account_text: event.target.value }));
                  setSaved(false);
                }}
              />
            </label>
            <p className="text-xs text-base-content/60">Показывается при входе в аккаунт.</p>
            <label className="flex flex-col gap-1 text-xs text-base-content/70">
              Текст для гостя
              <textarea
                className="textarea textarea-sm w-full"
                rows={3}
                value={draft.guest_text}
                disabled={saving}
                placeholder={defaultGuestText}
                onChange={(event) => {
                  setDraft((current) => ({ ...current, guest_text: event.target.value }));
                  setSaved(false);
                }}
              />
            </label>
            <p className="text-xs text-base-content/60">Показывается при гостевом входе, без QR-кода.</p>
            <label className="flex flex-col gap-1 text-xs text-base-content/70">
              Ссылка для QR-кода
              <input
                className="input input-sm w-full"
                value={draft.qr_url}
                disabled={saving}
                placeholder="https://example.com/bonus"
                onChange={(event) => {
                  setDraft((current) => ({ ...current, qr_url: event.target.value }));
                  setSaved(false);
                }}
              />
            </label>
            <p className="text-xs text-base-content/60">Необязательно. QR-код показывается только в уведомлении аккаунта.</p>
            <div className="card-actions items-center justify-between">
              {saved && !error ? (
                <span role="status" className="text-sm text-success">Настройки сохранены</span>
              ) : (
                <span className="text-xs text-base-content/60">Применяется со следующего входа</span>
              )}
              <button type="submit" className="btn btn-primary btn-sm" disabled={saving}>
                {saving ? "Сохраняем…" : "Сохранить настройки"}
              </button>
            </div>
          </form>
        )}
      </div>
    </section>
  );
}
