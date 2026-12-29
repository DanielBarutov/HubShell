import { useEffect, useState } from "react";
import {
  Plus,
} from "lucide-react";
import { ApiError, GameClubApi } from "../../api";
import type {
  BackendClientGroup,
  BackendLockdownPolicy,
  BackendNotificationRule,
  BackendPaymentMethod,
  BackendWorkstationGroup,
} from "../../api";
import { themeLabels } from "../../shared/constants";
import { PanelHeader } from "../../shared/components/PanelHeader";
import type { Workstation } from "../../types";
import { BonusProgramSettings } from "./BonusProgramSettings";
import { ClientUpdateStatus } from "./ClientUpdateStatus";
import { GameSavesSettings } from "./GameSavesSettings";
import { LoyaltyPromotionsSettings } from "./LoyaltyPromotionsSettings";
import { WidgetNotificationsSettings } from "./WidgetNotificationsSettings";
import { RightPanel } from "../../shared/components/RightPanel";
import { ClientGroupEditor, NotificationRuleEditor } from "./SettingsResourceEditors";
import { ZoneWallpaperSettings } from "./ZoneWallpaperSettings";
import { ZoneWindowsRestrictions } from "./ZoneWindowsRestrictions";

export function SettingsView({
  api,
  pcs,
  groups,
  paymentMethods,
  clientGroups = [],
  notificationRules = [],
  error,
  onNewGroup,
  onEditGroup,
  onNewPaymentMethod,
  onEditPaymentMethod,
  onRefresh,
}: {
  api?: GameClubApi;
  pcs: Workstation[];
  groups: BackendWorkstationGroup[];
  paymentMethods: BackendPaymentMethod[];
  clientGroups?: BackendClientGroup[];
  notificationRules?: BackendNotificationRule[];
  error?: string | null;
  onNewGroup?: () => void;
  onEditGroup?: (group: BackendWorkstationGroup) => void;
  onNewPaymentMethod?: () => void;
  onEditPaymentMethod?: (method: BackendPaymentMethod) => void;
  onRefresh?: () => void;
}) {
  const [demoPaymentMethods, setDemoPaymentMethods] = useState<BackendPaymentMethod[]>([
    { id: "balance", key: "balance", name: "Баланс клиента", active: true, sort_order: 0, created_at: "", updated_at: "" },
    { id: "cash", key: "cash", name: "Наличные", active: true, sort_order: 1, created_at: "", updated_at: "" },
    { id: "transfer", key: "transfer", name: "Перевод", active: true, sort_order: 2, created_at: "", updated_at: "" },
  ]);
  const [demoPaymentMethodEditor, setDemoPaymentMethodEditor] = useState<BackendPaymentMethod | null | undefined>(undefined);
  const knownGroupIds = new Set(groups.map((group) => group.id));
  const legacyGroups = pcs.reduce<BackendWorkstationGroup[]>((items, pc) => {
    if (
      !pc.groupId ||
      knownGroupIds.has(pc.groupId) ||
      items.some((group) => group.id === pc.groupId)
    ) {
      return items;
    }
    items.push({
      id: pc.groupId,
      name: pc.group,
      theme: pc.groupId.toLowerCase().includes("vip") ? "vip" : "standard",
      per_minute_price_cents: 0,
      updated_at: null,
    });
    return items;
  }, []);
  const visibleGroups = [...groups, ...legacyGroups];

  if (!api) {
    return (
      <>
        <LiveSettingsLayout
        groups={[
          {
            id: "standard",
            name: "Обычный зал",
            theme: "standard",
            per_minute_price_cents: 100,
            updated_at: null,
          },
          {
            id: "vip",
            name: "VIP-зона",
            theme: "vip",
            per_minute_price_cents: 200,
            updated_at: null,
          },
        ]}
        paymentMethods={demoPaymentMethods}
        clientGroups={[
          {
            id: "debt",
            name: "Долг",
            allow_negative_balance: true,
            negative_balance_limit_cents: 1000000,
            active: true,
            is_default: false,
            updated_at: null,
          },
          {
            id: "regular",
            name: "Обычные клиенты",
            allow_negative_balance: false,
            negative_balance_limit_cents: 0,
            active: true,
            is_default: true,
            updated_at: null,
          },
        ]}
        notificationRules={[]}
        onNewPaymentMethod={() => setDemoPaymentMethodEditor(null)}
        onEditPaymentMethod={setDemoPaymentMethodEditor}
        />
        {demoPaymentMethodEditor !== undefined && (
          <RightPanel label="Редактор способа оплаты" onClose={() => setDemoPaymentMethodEditor(undefined)}>
              <PaymentMethodPanel
                method={demoPaymentMethodEditor ?? undefined}
                onClose={() => setDemoPaymentMethodEditor(undefined)}
                onSaved={() => setDemoPaymentMethodEditor(undefined)}
                onDemoSaved={(savedMethod) => {
                  setDemoPaymentMethods((current) => current.some((item) => item.id === savedMethod.id)
                    ? current.map((item) => item.id === savedMethod.id ? savedMethod : item)
                    : [...current, savedMethod].sort((left, right) => left.sort_order - right.sort_order));
                }}
                onDemoDeleted={(methodId) => {
                  setDemoPaymentMethods((current) => current.filter((item) => item.id !== methodId));
                }}
              />
          </RightPanel>
        )}
      </>
    );
  }

  return (
    <LiveSettingsLayout
      api={api}
      pcs={pcs}
      groups={visibleGroups}
      paymentMethods={paymentMethods}
      clientGroups={clientGroups}
      notificationRules={notificationRules}
      error={error}
      onNewGroup={onNewGroup}
      onEditGroup={onEditGroup}
      onNewPaymentMethod={onNewPaymentMethod}
      onEditPaymentMethod={onEditPaymentMethod}
      onRefresh={onRefresh}
    />
  );
}

const settingsTabs = [
  { id: "stations", label: "Игровые места" },
  { id: "payments", label: "Оплата" },
  { id: "clients", label: "Группы клиентов" },
  { id: "notifications", label: "Уведомления" },
  { id: "bonus", label: "Бонусы", liveOnly: true },
  { id: "loyalty", label: "Задания", liveOnly: true },
  { id: "updates", label: "Обновления", liveOnly: true },
  { id: "game-saves", label: "Игровые сохранения", liveOnly: true },
  { id: "widget-notifications", label: "Уведомления слева от виджета", liveOnly: true },
] as const;

function LiveSettingsLayout({
  api,
  pcs = [],
  groups,
  paymentMethods,
  clientGroups,
  notificationRules,
  error,
  onNewGroup,
  onEditGroup,
  onNewPaymentMethod,
  onEditPaymentMethod,
  onRefresh,
}: {
  api?: GameClubApi;
  pcs?: Workstation[];
  groups: BackendWorkstationGroup[];
  paymentMethods: BackendPaymentMethod[];
  clientGroups: BackendClientGroup[];
  notificationRules: BackendNotificationRule[];
  error?: string | null;
  onNewGroup?: () => void;
  onEditGroup?: (group: BackendWorkstationGroup) => void;
  onNewPaymentMethod?: () => void;
  onEditPaymentMethod?: (method: BackendPaymentMethod) => void;
  onRefresh?: () => void;
}) {
  const [activeTab, setActiveTab] = useState<(typeof settingsTabs)[number]["id"]>("stations");
  const tabs = settingsTabs.filter((tab) => !("liveOnly" in tab) || api);
  return (
    <>
      <h1 className="mb-5 mt-7 text-3xl font-bold tracking-tight">Настройки</h1>
      <div className="tabs tabs-border mb-5 gap-x-2 gap-y-1 border-b border-base-300" role="tablist" aria-label="Разделы настроек">
        {tabs.map(({ id, label }, index) => (
          <button
            key={id}
            type="button"
            id={`settings-tab-${id}`}
            role="tab"
            aria-selected={activeTab === id}
            aria-controls={`settings-panel-${id}`}
            tabIndex={activeTab === id ? 0 : -1}
            className={`tab ${activeTab === id ? "tab-active text-primary" : "text-muted"}`}
            onClick={() => setActiveTab(id)}
            onKeyDown={(event) => {
              const next = {
                ArrowLeft: (index + tabs.length - 1) % tabs.length,
                ArrowRight: (index + 1) % tabs.length,
                Home: 0,
                End: tabs.length - 1,
              }[event.key];
              if (next == null) return;
              event.preventDefault();
              const nextId = tabs[next].id;
              setActiveTab(nextId);
              document.getElementById(`settings-tab-${nextId}`)?.focus();
            }}
          >{label}</button>
        ))}
      </div>
      {error && (
        <div
          className="search-hint error mb-4 rounded-lg border border-error/40! bg-error/10! p-3 text-sm text-error-content!"
          role="alert"
        >
          {error}
        </div>
      )}
      <div id="settings-panel-stations" role="tabpanel" aria-labelledby="settings-tab-stations" hidden={activeTab !== "stations"} tabIndex={0}>
        <section className="card gap-3 border border-base-300 bg-base-200 p-4">
          <div className="card-heading flex items-start justify-between gap-3">
            <div className="min-w-0 grow">
              <h2 className="font-semibold">Группы игровых мест</h2>
            </div>
            {onNewGroup && <button className="btn btn-primary btn-sm" onClick={onNewGroup}><Plus size={16} /> Добавить группу</button>}
          </div>
          {groups.length ? (
            groups.map((group) => (
              <div
                className="settings-row grid grid-cols-[minmax(0,1fr)_auto] items-center gap-2 rounded-xl border border-base-300 bg-base-100 px-3 py-2"
                key={group.id}
              >
                <div className="min-w-0 grow flex flex-col gap-1">
                  <strong>{group.name}</strong>
                  <span className="text-sm text-base-content/65!">
                    Поминутка:{" "}
                    {group.per_minute_price_cents > 0
                      ? `${(group.per_minute_price_cents / 100).toLocaleString("ru-RU")} ₽/мин`
                      : "выключена"}
                  </span>
                </div>
                <div className="flex items-center gap-2">
                  <span className="active-chip badge badge-success badge-soft whitespace-nowrap">
                    {themeLabels[group.theme]}
                  </span>
                  {onEditGroup && <button
                    className="text-button btn btn-ghost btn-sm"
                    onClick={() => onEditGroup?.(group)}
                  >
                    Изменить
                  </button>}
                </div>
              </div>
            ))
          ) : (
            <div className="p-3 text-sm text-muted">
              Группы ещё не настроены
            </div>
          )}
        </section>
      </div>
      <div id="settings-panel-payments" role="tabpanel" aria-labelledby="settings-tab-payments" hidden={activeTab !== "payments"} tabIndex={0}>
        <section className="card gap-3 border border-base-300 bg-base-200 p-4">
          <div className="card-heading flex items-start justify-between gap-3">
            <div className="min-w-0 grow">
              <h2 className="font-semibold">Способы оплаты</h2>
            </div>
            <button
              className="secondary-button btn btn-outline btn-sm"
              onClick={onNewPaymentMethod}
            >
              <Plus size={16} /> Добавить
            </button>
          </div>
          {paymentMethods.length ? (
            paymentMethods.map((method) => (
              <div
                className="settings-row grid grid-cols-[minmax(0,1fr)_auto] items-center gap-2 rounded-xl border border-base-300 bg-base-100 px-3 py-2"
                key={method.id}
              >
                <div className="min-w-0 grow flex flex-col gap-1">
                  <strong>{method.name}</strong>
                  <span className="text-sm text-base-content/65!">
                    {method.sort_order === 0
                      ? "Основной способ"
                      : "Дополнительный способ"}
                  </span>
                </div>
                <div className="flex items-center gap-2">
                  <span
                    className={`whitespace-nowrap ${method.active ? "active-chip badge badge-success badge-soft" : "inactive-chip badge badge-neutral badge-soft"}`}
                  >
                    {method.active ? "Включён" : "Выключен"}
                  </span>
                  <button
                    className="text-button btn btn-ghost btn-sm"
                    onClick={() => onEditPaymentMethod?.(method)}
                  >
                    Изменить
                  </button>
                </div>
              </div>
            ))
          ) : (
            <div className="p-3 text-sm text-muted">
              Способы оплаты ещё не настроены
            </div>
          )}
        </section>
      </div>
      <div id="settings-panel-clients" role="tabpanel" aria-labelledby="settings-tab-clients" hidden={activeTab !== "clients"} tabIndex={0}>
        {api ? <ClientGroupEditor api={api} groups={clientGroups} onSaved={() => onRefresh?.()} /> : (
        <section className="card gap-3 border border-base-300 bg-base-200 p-4">
          <div className="card-heading flex items-start justify-between gap-3">
            <div className="min-w-0 grow">
              <h2 className="font-semibold">Группы клиентов</h2>
            </div>
          </div>
          {clientGroups.length ? (
            clientGroups.map((group) => (
              <div
                className="settings-row grid grid-cols-[minmax(0,1fr)_auto] items-center gap-2 rounded-xl border border-base-300 bg-base-100 px-3 py-2"
                key={group.id}
              >
                <div className="min-w-0 grow flex flex-col gap-1">
                  <strong>{group.name}</strong>
                  <span className="text-sm text-base-content/65!">
                    {group.allow_negative_balance
                      ? `Допустимый долг ${(group.negative_balance_limit_cents / 100).toLocaleString("ru-RU")} ₽ только для поминутной сессии`
                      : "Отрицательный баланс запрещён"}
                  </span>
                </div>
                <span
                  className={
                    group.active
                      ? "active-chip badge badge-success badge-soft"
                      : "inactive-chip badge badge-neutral badge-soft"
                  }
                >
                  {group.is_default
                    ? "По умолчанию"
                    : group.active
                      ? "Включена"
                      : "Выключена"}
                </span>
              </div>
            ))
          ) : (
            <div className="p-3 text-sm text-muted">
              Группы клиентов ещё не настроены
            </div>
          )}
        </section>
        )}
      </div>
      <div id="settings-panel-notifications" role="tabpanel" aria-labelledby="settings-tab-notifications" hidden={activeTab !== "notifications"} tabIndex={0}>
        {api ? <NotificationRuleEditor api={api} rules={notificationRules} onSaved={() => onRefresh?.()} /> : (
        <section className="card gap-3 border border-base-300 bg-base-200 p-4">
          <div className="card-heading flex items-start justify-between gap-3">
            <div className="min-w-0 grow">
              <h2 className="font-semibold">Уведомления по времени</h2>
            </div>
          </div>
          {notificationRules.length ? (
            notificationRules.map((rule) => (
              <div
                className="settings-row grid grid-cols-[minmax(0,1fr)_auto] items-center gap-2 rounded-xl border border-base-300 bg-base-100 px-3 py-2"
                key={rule.id}
              >
                <div className="min-w-0 grow flex flex-col gap-1">
                  <strong>
                    {rule.threshold_minutes} мин — {rule.message}
                  </strong>
                  <span className="text-sm text-base-content/65!">
                    {rule.sound === "custom"
                      ? `Свой звук: ${rule.custom_sound_path}`
                      : "Стандартный звук"}
                  </span>
                </div>
                <span
                  className={
                    rule.enabled
                      ? "active-chip badge badge-success badge-soft"
                      : "inactive-chip badge badge-neutral badge-soft"
                  }
                >
                  {rule.enabled ? "Включено" : "Выключено"}
                </span>
              </div>
            ))
          ) : (
            <div className="p-3 text-sm text-muted">
              Правила уведомлений ещё не настроены
            </div>
          )}
        </section>
        )}
      </div>
      {api && <>
      <div id="settings-panel-bonus" role="tabpanel" aria-labelledby="settings-tab-bonus" hidden={activeTab !== "bonus"} tabIndex={0}>
        {api && <BonusProgramSettings api={api} />}
      </div>
      <div id="settings-panel-loyalty" role="tabpanel" aria-labelledby="settings-tab-loyalty" hidden={activeTab !== "loyalty"} tabIndex={0}>
        {api && <LoyaltyPromotionsSettings api={api} />}
      </div>
      <div id="settings-panel-updates" role="tabpanel" aria-labelledby="settings-tab-updates" hidden={activeTab !== "updates"} tabIndex={0}>
        {api && activeTab === "updates" && <ClientUpdateStatus api={api} pcs={pcs} />}
      </div>
      <div id="settings-panel-game-saves" role="tabpanel" aria-labelledby="settings-tab-game-saves" hidden={activeTab !== "game-saves"} tabIndex={0}>
        {api && activeTab === "game-saves" && <GameSavesSettings api={api} />}
      </div>
      <div id="settings-panel-widget-notifications" role="tabpanel" aria-labelledby="settings-tab-widget-notifications" hidden={activeTab !== "widget-notifications"} tabIndex={0}>
        {api && activeTab === "widget-notifications" && <WidgetNotificationsSettings api={api} />}
      </div>
      </>}
    </>
  );
}

// shortcut: Mirrors Windows theme accents for the picker; use server values if themes become configurable.
const themeAccentColors = {
  standard: "#B6F35A",
  vip: "#C49BFF",
  neon: "#5BE7FF",
  minimal: "#ADB5BD",
};

export function GroupSettingsPanel({
  api,
  group,
  restrictionsGroup = group,
  pcs = [],
  onRestrictionsSaved,
  onClose,
  onSaved,
  onWallpaperChanged,
}: {
  api: GameClubApi;
  group?: BackendWorkstationGroup;
  restrictionsGroup?: BackendWorkstationGroup;
  pcs?: Workstation[];
  onRestrictionsSaved?: () => Promise<unknown>;
  onClose: () => void;
  onSaved: () => void;
  onWallpaperChanged: () => void;
}) {
  const [groupId, setGroupId] = useState(group?.id ?? "");
  const [name, setName] = useState(group?.name ?? "");
  const [theme, setTheme] = useState<BackendWorkstationGroup["theme"]>(
    group?.theme ?? "standard",
  );
  const [accentDraft, setAccentDraft] = useState<string | null>();
  const accentColor = accentDraft === undefined ? group?.accent_color ?? null : accentDraft;
  const accentInvalid = accentColor !== null && !/^#[0-9a-f]{6}$/i.test(accentColor);
  const [perMinutePrice, setPerMinutePrice] = useState(
    group ? String(group.per_minute_price_cents / 100) : "0",
  );
  const [managerPassword, setManagerPassword] = useState("");
  const [deploymentMode, setDeploymentMode] = useState<
    BackendLockdownPolicy["deployment_mode"]
  >(group?.lockdown_policy?.deployment_mode ?? "app_gate");
  const [shellEnabled, setShellEnabled] = useState(
    group?.lockdown_policy?.shell_enabled ?? true,
  );
  const [userSelfLoginEnabled, setUserSelfLoginEnabled] = useState(
    group?.lockdown_policy?.user_self_login_enabled ?? true,
  );
  const [lockAfterSession, setLockAfterSession] = useState(
    group?.lockdown_policy?.lock_after_session ?? true,
  );
  const [restartAfterSession, setRestartAfterSession] = useState(
    group?.lockdown_policy?.restart_after_session ?? true,
  );
  const [blockExternalStorage, setBlockExternalStorage] = useState(
    group?.lockdown_policy?.block_external_storage ?? false,
  );
  const [disableStartMenu, setDisableStartMenu] = useState(
    group?.lockdown_policy?.disable_start_menu ?? false,
  );
  const [disableDesktopSwitching, setDisableDesktopSwitching] = useState(
    group?.lockdown_policy?.disable_desktop_switching ?? false,
  );
  const [hiddenDrives, setHiddenDrives] = useState(
    (group?.lockdown_policy?.hidden_drives ?? []).join(", "),
  );
  const [blockedWindowRules, setBlockedWindowRules] = useState(
    (group?.lockdown_policy?.blocked_window_rules ?? []).join("\n"),
  );
  const [error, setError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  useEffect(() => {
    setGroupId(group?.id ?? "");
    setName(group?.name ?? "");
    setTheme(group?.theme ?? "standard");
    setAccentDraft(undefined);
    setPerMinutePrice(group ? String(group.per_minute_price_cents / 100) : "0");
    setManagerPassword("");
    setDeploymentMode(group?.lockdown_policy?.deployment_mode ?? "app_gate");
    setShellEnabled(group?.lockdown_policy?.shell_enabled ?? true);
    setUserSelfLoginEnabled(
      group?.lockdown_policy?.user_self_login_enabled ?? true,
    );
    setLockAfterSession(group?.lockdown_policy?.lock_after_session ?? true);
    setRestartAfterSession(
      group?.lockdown_policy?.restart_after_session ?? true,
    );
    setBlockExternalStorage(
      group?.lockdown_policy?.block_external_storage ?? false,
    );
    setDisableStartMenu(group?.lockdown_policy?.disable_start_menu ?? false);
    setDisableDesktopSwitching(
      group?.lockdown_policy?.disable_desktop_switching ?? false,
    );
    setHiddenDrives((group?.lockdown_policy?.hidden_drives ?? []).join(", "));
    setBlockedWindowRules(
      (group?.lockdown_policy?.blocked_window_rules ?? []).join("\n"),
    );
    setError(null);
  }, [group]);

  const submit = async (event: React.FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (accentInvalid) return;
    if (!groupId.trim() || !name.trim()) {
      setError("Укажите идентификатор и название группы");
      return;
    }
    const perMinutePriceRubles = Number(perMinutePrice.replace(",", "."));
    if (!Number.isFinite(perMinutePriceRubles) || perMinutePriceRubles < 0) {
      setError("Укажите корректную цену поминутки или 0, чтобы отключить её");
      return;
    }
    setSubmitting(true);
    setError(null);
    try {
      await api.saveWorkstationGroup(groupId, {
        name: name.trim(),
        theme,
        accent_color: accentDraft?.toUpperCase() ?? accentDraft,
        per_minute_price_cents: Math.round(perMinutePriceRubles * 100),
      });
      const policy: BackendLockdownPolicy = {
        deployment_mode: deploymentMode,
        shell_enabled: shellEnabled,
        user_self_login_enabled: userSelfLoginEnabled,
        lock_after_session: lockAfterSession,
        restart_after_session: restartAfterSession,
        hidden_drives: hiddenDrives
          .split(",")
          .map((item) => item.trim().toUpperCase())
          .filter(Boolean),
        block_external_storage: blockExternalStorage,
        disable_start_menu: disableStartMenu,
        disable_desktop_switching: disableDesktopSwitching,
        blocked_window_rules: blockedWindowRules
          .split("\n")
          .map((item) => item.trim())
          .filter(Boolean),
        allowed_application_ids:
          group?.lockdown_policy?.allowed_application_ids ?? [],
        version: (group?.lockdown_policy?.version ?? 0) + 1,
      };
      await api.setWorkstationGroupLockdownPolicy(groupId, policy);
      if (managerPassword) {
        await api.setWorkstationGroupManagerPassword(groupId, managerPassword);
      }
      onSaved();
    } catch (requestError) {
      setError(
        requestError instanceof ApiError
          ? requestError.message
          : "Не удалось сохранить группу",
      );
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className="panel-inner flex flex-col gap-4 p-5">
      <PanelHeader
        title="Настройки зон"
        subtitle={group ? "Изменение группы" : "Новая группа ПК"}
        onClose={onClose}
      />
      {group && group.wallpaper !== undefined && (
        <ZoneWallpaperSettings
          key={group.id}
          api={api}
          groupId={group.id}
          initialWallpaper={group.wallpaper}
          onChanged={onWallpaperChanged}
        />
      )}
      {restrictionsGroup && onRestrictionsSaved && (
        <ZoneWindowsRestrictions
          key={restrictionsGroup.id}
          api={api}
          group={restrictionsGroup}
          pcs={pcs}
          onSaved={onRestrictionsSaved}
        />
      )}
      <form className="booking-form flex flex-col gap-3" onSubmit={submit}>
        <label className="flex min-w-0 flex-col gap-2 text-sm">
          Идентификатор группы
          <input
            className="input input-sm w-full"
            value={groupId}
            onChange={(event) => setGroupId(event.target.value)}
            placeholder="vip"
            autoFocus
            disabled={Boolean(group)}
          />
        </label>
        <label className="flex min-w-0 flex-col gap-2 text-sm">
          Название группы
          <input
            className="input input-sm w-full"
            value={name}
            onChange={(event) => setName(event.target.value)}
            placeholder="VIP-зона"
          />
        </label>
        <label className="flex min-w-0 flex-col gap-2 text-sm">
          Цена поминутки, ₽
          <input
            className="input input-sm w-full"
            type="number"
            min="0"
            step="0.01"
            value={perMinutePrice}
            onChange={(event) => setPerMinutePrice(event.target.value)}
            placeholder="0"
          />
          <span className="field-hint text-xs text-base-content/60!">
            0 — поминутное списание отключено для этой зоны.
          </span>
        </label>
        <label className="flex min-w-0 flex-col gap-2 text-sm">
          Тема Windows-клиента
          <select
            className="select select-sm w-full"
            value={theme}
            onChange={(event) =>
              setTheme(event.target.value as BackendWorkstationGroup["theme"])
            }
          >
            {Object.entries(themeLabels).map(([value, label]) => (
              <option value={value} key={value}>
                {label}
              </option>
            ))}
          </select>
        </label>
        <fieldset className="flex flex-col gap-2 text-sm" disabled={submitting}>
          <legend className="mb-2">Акцент зоны</legend>
          <div className="flex flex-wrap items-center gap-2">
            <input
              aria-label="Палитра акцента"
              className="input input-sm w-10 cursor-pointer p-1"
              type="color"
              value={accentInvalid ? themeAccentColors[theme] : accentColor ?? themeAccentColors[theme]}
              onChange={(event) => setAccentDraft(event.target.value.toUpperCase())}
            />
            <input
              aria-label="Цвет акцента в формате #RRGGBB"
              aria-describedby="group-accent-hint"
              aria-invalid={accentInvalid}
              className={`input input-sm w-28 font-mono${accentInvalid ? " input-error" : ""}`}
              value={accentColor ?? ""}
              placeholder="#RRGGBB"
              spellCheck={false}
              onChange={(event) => setAccentDraft(event.target.value)}
            />
            <button
              className="btn btn-ghost btn-sm"
              type="button"
              disabled={accentColor === null}
              onClick={() => setAccentDraft(null)}
            >
              Сбросить к теме
            </button>
          </div>
          <span id="group-accent-hint" className={`text-xs ${accentInvalid ? "text-error" : "text-base-content/60"}`}>
            {accentInvalid
              ? "Введите цвет в формате #RRGGBB, например #FF6600."
              : accentColor === null
                ? "Для входа, регистрации и виджета используется цвет выбранной темы."
                : "Этот цвет используется для входа, регистрации и виджета."}
          </span>
        </fieldset>
        <label className="flex min-w-0 flex-col gap-2 text-sm">
          Режим блокировки Windows
          <select
            className="select select-sm w-full"
            value={deploymentMode}
            onChange={(event) =>
              setDeploymentMode(
                event.target.value as BackendLockdownPolicy["deployment_mode"],
              )
            }
          >
            <option value="app_gate">Только access-gate приложения</option>
            <option value="assigned_access">Assigned Access</option>
            <option value="shell_launcher">Shell Launcher</option>
          </select>
        </label>
        <div className="settings-toggle-list flex flex-col gap-2 rounded-lg border border-primary/15! bg-base-200/55! p-3">
          <label className="flex cursor-pointer items-center gap-3 text-sm">
            <input
              className="toggle toggle-primary toggle-sm"
              type="checkbox"
              checked={shellEnabled}
              onChange={(event) => setShellEnabled(event.target.checked)}
            />{" "}
            Запускать клиент HUBSHELL
          </label>
          <label className="flex cursor-pointer items-center gap-3 text-sm">
            <input
              className="toggle toggle-primary toggle-sm"
              type="checkbox"
              checked={userSelfLoginEnabled}
              onChange={(event) =>
                setUserSelfLoginEnabled(event.target.checked)
              }
            />{" "}
            Разрешить вход пользователя
          </label>
          <label className="flex cursor-pointer items-center gap-3 text-sm">
            <input
              className="toggle toggle-primary toggle-sm"
              type="checkbox"
              checked={lockAfterSession}
              onChange={(event) => setLockAfterSession(event.target.checked)}
            />{" "}
            Блокировать после сессии
          </label>
          <label className="flex cursor-pointer items-center gap-3 text-sm">
            <input
              className="toggle toggle-primary toggle-sm"
              type="checkbox"
              checked={restartAfterSession}
              onChange={(event) => setRestartAfterSession(event.target.checked)}
            />{" "}
            Перезапускать ПК после сессии
          </label>
          <label className="flex cursor-pointer items-center gap-3 text-sm">
            <input
              className="toggle toggle-primary toggle-sm"
              type="checkbox"
              checked={blockExternalStorage}
              onChange={(event) =>
                setBlockExternalStorage(event.target.checked)
              }
            />{" "}
            Запретить внешние накопители
          </label>
          <label className="flex cursor-pointer items-center gap-3 text-sm">
            <input
              className="toggle toggle-primary toggle-sm"
              type="checkbox"
              checked={disableStartMenu}
              onChange={(event) => setDisableStartMenu(event.target.checked)}
            />{" "}
            Ограничить меню «Пуск»
          </label>
          <label className="flex cursor-pointer items-center gap-3 text-sm">
            <input
              className="toggle toggle-primary toggle-sm"
              type="checkbox"
              checked={disableDesktopSwitching}
              onChange={(event) =>
                setDisableDesktopSwitching(event.target.checked)
              }
            />{" "}
            Запретить смену рабочих столов
          </label>
        </div>
        <label className="flex min-w-0 flex-col gap-2 text-sm">
          Скрытые диски
          <input
            className="input input-sm w-full"
            value={hiddenDrives}
            onChange={(event) => setHiddenDrives(event.target.value)}
            placeholder="C:, D:"
          />
        </label>
        <label className="flex min-w-0 flex-col gap-2 text-sm">
          Блокируемые окна/классы
          <textarea
            className="textarea textarea-sm w-full"
            value={blockedWindowRules}
            onChange={(event) => setBlockedWindowRules(event.target.value)}
            placeholder="CabinetWClass\n*cmd*"
            rows={3}
          />
        </label>
        <label className="flex min-w-0 flex-col gap-2 text-sm">
          Пароль менеджера Win-клиента
          <input
            className="input input-sm w-full"
            type="password"
            value={managerPassword}
            onChange={(event) => setManagerPassword(event.target.value)}
            placeholder={
              group ? "Оставьте пустым без изменений" : "Минимум 8 символов"
            }
            autoComplete="new-password"
            minLength={8}
            maxLength={128}
          />
        </label>
        <p className="mt-1 text-sm text-base-content/65!">
          Эти параметры задают режим работы игровых мест. Пароль обслуживания
          нужен только для действий администратора на Windows-клиенте.
        </p>
        {error && (
          <div
            className="form-error rounded-lg border border-error/40! bg-error/10! p-3 text-sm text-error-content!"
            role="alert"
          >
            {error}
          </div>
        )}
        <button
          className="primary-button btn btn-primary btn-block w-full bg-primary! text-primary-content!"
          disabled={submitting || accentInvalid}
        >
          {submitting ? "Сохраняем..." : "Сохранить группу"}
        </button>
        <p className="mt-1 text-sm text-base-content/65!">
          После сохранения игровые места получат новые параметры при следующем
          подключении.
        </p>
      </form>
    </div>
  );
}

export function PaymentMethodPanel({
  api,
  method,
  onClose,
  onSaved,
  onDemoSaved,
  onDemoDeleted,
}: {
  api?: GameClubApi;
  method?: BackendPaymentMethod;
  onClose: () => void;
  onSaved: () => void;
  onDemoSaved?: (method: BackendPaymentMethod) => void;
  onDemoDeleted?: (methodId: string) => void;
}) {
  const [key, setKey] = useState(method?.key ?? "");
  const [name, setName] = useState(method?.name ?? "");
  const [active, setActive] = useState(method?.active ?? true);
  const [sortOrder, setSortOrder] = useState(String(method?.sort_order ?? 0));
  const [error, setError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  useEffect(() => {
    setKey(method?.key ?? "");
    setName(method?.name ?? "");
    setActive(method?.active ?? true);
    setSortOrder(String(method?.sort_order ?? 0));
    setError(null);
  }, [method]);

  const submit = async (event: React.FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const parsedOrder = Number(sortOrder);
    if (
      !/^[a-z0-9][a-z0-9_-]{0,63}$/.test(key.trim().toLowerCase()) ||
      !name.trim() ||
      !Number.isInteger(parsedOrder) ||
      parsedOrder < 0
    ) {
      setError(
        "Укажите ключ (латиница, цифры, _ или -), название и порядок сортировки",
      );
      return;
    }
    setSubmitting(true);
    setError(null);
    try {
      const payload = {
        key: key.trim().toLowerCase(),
        name: name.trim(),
        active,
        sort_order: parsedOrder,
      };
      if (!api) {
        onDemoSaved?.({
          id: method?.id ?? `demo-payment-${Date.now()}`,
          ...payload,
          created_at: method?.created_at ?? "",
          updated_at: new Date().toISOString(),
        });
        onSaved();
      } else {
        if (method) {
          await api.updatePaymentMethod(method.id, payload);
        } else {
          await api.createPaymentMethod(payload);
        }
        onSaved();
      }
    } catch (requestError) {
      setError(
        requestError instanceof ApiError
          ? requestError.message
          : "Не удалось сохранить способ оплаты",
      );
    } finally {
      setSubmitting(false);
    }
  };

  const remove = async () => {
    if (!method || !window.confirm(`Удалить способ оплаты «${method.name}»?`)) {
      return;
    }
    setSubmitting(true);
    setError(null);
    try {
      if (!api) {
        onDemoDeleted?.(method.id);
        onSaved();
        return;
      }
      await api.deletePaymentMethod(method.id);
      onSaved();
    } catch (requestError) {
      setError(
        requestError instanceof ApiError
          ? requestError.message
          : "Не удалось удалить способ оплаты",
      );
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className="panel-inner flex flex-col gap-4 p-5">
      <PanelHeader
        title="Способ оплаты"
        subtitle={method ? "Изменение способа оплаты" : "Новый способ оплаты"}
        onClose={onClose}
      />
      <form
        className="booking-form flex flex-col gap-3"
        onSubmit={(event) => void submit(event)}
      >
        <label className="flex min-w-0 flex-col gap-2 text-sm">
          Системный ключ
          <input
            className="input input-sm w-full"
            value={key}
            onChange={(event) => setKey(event.target.value)}
            placeholder="transfer"
            autoFocus
          />
        </label>
        <label className="flex min-w-0 flex-col gap-2 text-sm">
          Название в интерфейсе
          <input
            className="input input-sm w-full"
            value={name}
            onChange={(event) => setName(event.target.value)}
            placeholder="Перевод"
          />
        </label>
        <label className="flex min-w-0 flex-col gap-2 text-sm">
          Порядок отображения
          <input
            className="input input-sm w-full"
            type="number"
            min="0"
            step="1"
            value={sortOrder}
            onChange={(event) => setSortOrder(event.target.value)}
          />
        </label>
        <label
          className={`settings-checkbox flex cursor-pointer items-center gap-3 rounded-lg border p-3 text-sm ${active ? "border-primary/35! bg-primary/10!" : "border-primary/15! bg-base-200/55!"}`}
        >
          <input
            className="toggle toggle-primary toggle-sm"
            type="checkbox"
            aria-label="Показывать как активный способ"
            checked={active}
            onChange={(event) => setActive(event.target.checked)}
          />{" "}
          <span className="min-w-0 flex-1">
            <span className="flex flex-wrap items-center gap-2">
              <strong className="block">Показывать как активный способ</strong>
              <span
                className={`badge badge-sm ${active ? "badge-success badge-soft" : "badge-neutral badge-outline"}`}
              >
                {active ? "Включён" : "Выключен"}
              </span>
            </span>
            <small className="text-base-content/60!">
              Способ будет доступен оператору при оформлении продажи.
            </small>
          </span>
        </label>
        <p className="mt-1 text-sm text-base-content/65!">
          Перевод подтверждает оператор после проверки поступления денег. Баланс
          и наличные проводят оплату сразу по выбранному способу.
        </p>
        {error && (
          <div
            className="form-error rounded-lg border border-error/40! bg-error/10! p-3 text-sm text-error-content!"
            role="alert"
          >
            {error}
          </div>
        )}
        <button
          type="submit"
          className="primary-button btn btn-primary btn-block w-full bg-primary! text-primary-content!"
          disabled={submitting}
        >
          {submitting
            ? "Сохраняем..."
            : method
              ? "Сохранить изменения"
              : "Добавить способ оплаты"}
        </button>
        {method && (
          <button
            type="button"
            className="danger-button btn btn-error btn-outline btn-block w-full"
            onClick={() => void remove()}
            disabled={submitting}
          >
            Удалить способ оплаты
          </button>
        )}
      </form>
    </div>
  );
}
