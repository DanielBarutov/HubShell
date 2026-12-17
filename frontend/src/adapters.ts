import { formatMinutes } from "./shared/formatters";
import type { BackendClient, BackendSession, BackendWorkstation } from "./api";
import type { Client, Workstation } from "./types";

const startupUpdateResults: Record<string, string> = {
  "startup-update.result=current": "Установлена актуальная версия",
  "startup-update.result=updated": "Обновление установлено",
  "startup-update.result=deferred": "Установка отложена",
  "startup-update.result=rolled_back": "Восстановлена предыдущая версия",
  "startup-update.result=unavailable": "Выпуск недоступен или не прошёл проверку",
};

export function toUiWorkstation(
  workstation: BackendWorkstation,
  groupName?: string,
  clientName?: string,
  tariffName?: string,
): Workstation {
  const activeSession: BackendSession | undefined = workstation.session_snapshot?.session;
  const snapshot = workstation.session_snapshot;
  const activePackage = snapshot?.active_entitlement
    ?? snapshot?.entitlements.find((item) => item.status === "active")
    ?? snapshot?.guest_packages?.find((item) => item.status === "active");
  const technicalStatus = {
    online: "online",
    stale: "stale",
    offline: "offline",
    disabled: "maintenance",
    unknown: "offline",
  }[workstation.status] as Workstation["status"];
  const sessionAge = activeSession && Number.isFinite(Date.parse(activeSession.started_at))
    ? formatMinutes(Math.floor((Date.now() - Date.parse(activeSession.started_at)) / 60_000))
    : undefined;
  const effectiveGroupId = workstation.group_id?.trim()
    || (groupName?.toLowerCase().includes("vip") ? "vip" : "main");

  const startupUpdateResult = workstation.capabilities?.find((value) => Object.hasOwn(startupUpdateResults, value));
  return {
    id: workstation.id,
    name: workstation.name,
    equipmentType: workstation.equipment_type ?? "pc",
    relaySettings: workstation.relay_settings ?? null,
    relayOffPending: workstation.relay_off_pending ?? false,
    transferReserved: workstation.transfer_reserved ?? false,
    group: groupName ?? (effectiveGroupId === "vip" ? "VIP-зона" : "Обычный зал"),
    status: activeSession ? "busy" : technicalStatus,
    client: activeSession?.guest_name ?? clientName ?? (activeSession?.client_id ? "Клиент" : undefined),
    clientId: activeSession?.client_id ?? undefined,
    tariff: activePackage
      ? activePackage.tariff_name ?? "Пакетный тариф"
      : snapshot?.active_tariff?.name ?? tariffName ?? activeSession?.tariff_id ?? undefined,
    session: workstation.equipment_type === "xbox" && activeSession
      ? `Осталось ${workstation.session_snapshot?.active_tariff?.remaining_minutes ?? 0} мин`
      : sessionAge,
    sessionId: activeSession?.id,
    lastSeen: workstation.last_seen_at ?? undefined,
    clientVersion: workstation.client_version?.trim() || undefined,
    clientUpdateResult: startupUpdateResult ? startupUpdateResults[startupUpdateResult] : undefined,
    position: workstation.position,
    mapPosition: workstation.map_position,
    groupId: effectiveGroupId,
    deviceId: workstation.device_id ?? undefined,
    macAddress: workstation.mac_address,
    installationBound: workstation.installation_bound,
    windowsRestrictions: {
      zoneId: workstation.group_id,
      appliedVersion: workstation.windows_restrictions_applied_version,
      failedVersion: workstation.windows_restrictions_failed_version,
    },
    sessionSnapshot: workstation.session_snapshot ?? null,
  };
}

export function toUiClient(client: BackendClient): Client {
  return {
    id: client.id,
    nickname: client.nickname,
    phone: client.phone ?? "—",
    balance: client.balance_cents / 100,
    bonus: client.balance_bonus,
    category: client.discount_category ?? "Без категории",
    clientGroupId: client.client_group_id ?? null,
  };
}
