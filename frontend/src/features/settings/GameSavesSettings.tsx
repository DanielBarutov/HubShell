import { useEffect, useState, type FormEvent } from "react";
import { ApiError, type BackendGameSavesSettings, type GameClubApi } from "../../api";

type Draft = {
  enabled: boolean;
  smb_folder: string;
  local_path: string;
  process_names: string;
};

function draftFromSettings(settings: BackendGameSavesSettings): Draft {
  return {
    enabled: settings.enabled,
    smb_folder: settings.smb_folder,
    local_path: settings.local_path,
    process_names: settings.process_names.join("\n"),
  };
}

function errorText(reason: unknown, fallback: string): string {
  if (reason instanceof ApiError && reason.status === 403) {
    return "Нет доступа к настройкам игровых сохранений";
  }
  return reason instanceof Error && reason.message ? reason.message : fallback;
}

export function GameSavesSettings({ api }: { api: GameClubApi }) {
  const [settings, setSettings] = useState<BackendGameSavesSettings | null>(null);
  const [draft, setDraft] = useState<Draft>({
    enabled: false,
    smb_folder: "",
    local_path: "",
    process_names: "",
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
    void api.getGameSavesSettings()
      .then((result) => {
        if (!active) return;
        setSettings(result);
        setDraft(draftFromSettings(result));
      })
      .catch((reason: unknown) => {
        if (active) setError(errorText(reason, "Не удалось загрузить настройки сохранений"));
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
      const result = await api.updateGameSavesSettings({
        ...settings,
        enabled: draft.enabled,
        smb_folder: draft.smb_folder.trim(),
        local_path: draft.local_path.trim(),
        process_names: draft.process_names
          .split("\n")
          .map((line) => line.trim())
          .filter(Boolean),
      });
      setSettings(result);
      setDraft(draftFromSettings(result));
      setSaved(true);
    } catch (reason: unknown) {
      setError(errorText(reason, "Не удалось сохранить настройки сохранений"));
    } finally {
      setSaving(false);
    }
  }

  return (
    <section className="card card-border mb-4 border-primary/15 bg-base-100/70" aria-label="Игровые сохранения">
      <div className="card-body gap-4 p-4 sm:p-5">
        <h2 className="card-title text-base">Игровые сохранения</h2>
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
              Включить перенос сохранений
            </label>
            <label className="flex flex-col gap-1 text-xs text-base-content/70">
              Папка игры на SMB
              <input
                className="input input-sm w-full"
                value={draft.smb_folder}
                disabled={saving}
                placeholder="GTA6"
                onChange={(event) => {
                  setDraft((current) => ({ ...current, smb_folder: event.target.value }));
                  setSaved(false);
                }}
              />
            </label>
            <label className="flex flex-col gap-1 text-xs text-base-content/70">
              Локальный путь сохранений
              <input
                className="input input-sm w-full"
                value={draft.local_path}
                disabled={saving}
                placeholder="C:\Games\GTA6\saves"
                onChange={(event) => {
                  setDraft((current) => ({ ...current, local_path: event.target.value }));
                  setSaved(false);
                }}
              />
            </label>
            <label className="flex flex-col gap-1 text-xs text-base-content/70">
              Процессы игры и лаунчера
              <textarea
                className="textarea textarea-sm w-full"
                rows={4}
                value={draft.process_names}
                disabled={saving}
                placeholder={"GTA6.exe\nvodka-launcher.exe"}
                onChange={(event) => {
                  setDraft((current) => ({ ...current, process_names: event.target.value }));
                  setSaved(false);
                }}
              />
            </label>
            <p className="text-xs text-base-content/60">По одному процессу в строке.</p>
            <div className="card-actions items-center justify-between">
              {saved && !error ? (
                <span role="status" className="text-sm text-success">Настройки сохранены</span>
              ) : (
                <span className="text-xs text-base-content/60">Применятся со следующей сессии</span>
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
