import { useState } from "react";
import { ApiError, GameClubApi } from "../../api";
import type { BackendWorkstationGroup, WindowsRestrictions } from "../../api";
import type { Workstation } from "../../types";

const labels = {
  lock_wallpaper: "Закрепить назначенные обои зоны",
  lock_theme: "Запретить смену темы Windows",
  read_only_desktop: "Рабочий стол только для чтения",
  restore_shortcut_layout: "Восстанавливать раскладку ярлыков",
  block_chrome_downloads: "Запретить загрузки в Chrome",
  clean_chrome_profile: "Очищать временный профиль Chrome после игры",
} satisfies Record<keyof WindowsRestrictions, string>;
const fields = Object.keys(labels) as Array<keyof WindowsRestrictions>;

export function ZoneWindowsRestrictions({ api, group, pcs, onSaved }: {
  api: GameClubApi;
  group: BackendWorkstationGroup;
  pcs: Workstation[];
  onSaved: () => Promise<unknown>;
}) {
  const [draft, setDraft] = useState<WindowsRestrictions>();
  const [saving, setSaving] = useState(false);
  const [liftSaving, setLiftSaving] = useState(false);
  const [error, setError] = useState<string>();
  const version = group.windows_restrictions_version;
  const saved = group.windows_restrictions;
  if (!saved || !version) return null;

  const save = async (event: React.FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (!draft || saving || liftSaving) return;
    setSaving(true);
    setError(undefined);
    try {
      await api.setWindowsRestrictions(group.id, draft);
      await onSaved();
      setDraft(undefined);
    } catch (requestError) {
      setError(requestError instanceof ApiError ? requestError.message : "Не удалось сохранить ограничения");
    } finally {
      setSaving(false);
    }
  };

  const saveLift = async (enabled: boolean) => {
    if (liftSaving || saving) return;
    setLiftSaving(true);
    setError(undefined);
    try {
      await api.setMaintenanceLift(group.id, enabled);
      await onSaved();
    } catch (requestError) {
      setError(requestError instanceof ApiError ? requestError.message : "Не удалось сохранить право обслуживания");
    } finally {
      setLiftSaving(false);
    }
  };

  const zonePcs = pcs.filter((pc) => pc.equipmentType !== "xbox" && pc.windowsRestrictions?.zoneId === group.id);
  return (
    <form onSubmit={save} className="settings-toggle-list flex flex-col gap-3 rounded-lg border border-primary/15! bg-base-200/55! p-3">
      <fieldset disabled={saving} className="flex flex-col gap-2">
        <legend className="mb-2 text-sm font-medium">Ограничения Windows-клиента</legend>
        {fields.map((field) => (
          <label key={field} className="flex cursor-pointer items-center gap-3 text-sm">
            <input
              type="checkbox"
              className="toggle toggle-sm toggle-primary"
              checked={(draft ?? saved)[field]}
              onChange={(event) => setDraft({ ...(draft ?? saved), [field]: event.target.checked })}
            />
            {labels[field]}
          </label>
        ))}
      </fieldset>
      <button type="submit" className="btn btn-sm" disabled={!draft || saving || liftSaving}>
        {saving ? "Сохранение…" : "Сохранить ограничения"}
      </button>
      <label className="flex cursor-pointer items-center gap-3 text-sm">
        <input
          type="checkbox"
          className="toggle toggle-sm toggle-primary"
          checked={group.maintenance_lift_enabled ?? false}
          disabled={liftSaving || saving}
          onChange={(event) => void saveLift(event.target.checked)}
        />
        Разрешить временное снятие ограничений в обслуживании
      </label>
      <p className="text-xs text-base-content/70">
        Отдельное право зоны: без него клиент не снимает ограничения в обслуживании, даже с паролем менеджера.
      </p>
      {error && <p role="alert" className="text-sm text-error">{error}</p>}
      <div className="text-xs text-base-content/70" title={version}>Сохранённая версия: {version.slice(0, 8)}</div>
      {zonePcs.length === 0 ? <p className="text-sm">В зоне нет назначенных ПК.</p> : (
        <ul className="flex flex-col gap-1 text-sm">
          {zonePcs.map((pc) => {
            const applied = pc.windowsRestrictions?.appliedVersion;
            const reason = pc.windowsRestrictions?.failedVersion === version
              ? pc.windowsRestrictions.failedReason : null;
            const status = pc.windowsRestrictions?.failedVersion === version
              ? `Ошибка${reason ? ` · ${reason}` : ""}`
              : applied === version ? "Применено" : "Ожидает применения";
            return (
              <li key={pc.id} className="flex flex-wrap justify-between gap-2">
                <span>{pc.name}</span>
                <span title={reason ?? applied ?? undefined}>{status}{applied ? ` · ${applied.slice(0, 8)}` : ""}</span>
              </li>
            );
          })}
        </ul>
      )}
    </form>
  );
}
