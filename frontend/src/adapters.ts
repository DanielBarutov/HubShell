import { formatMinutes } from "./shared/formatters";
import type { BackendClient, BackendSession, BackendWorkstation } from "./api";
import type { Client, Workstation } from "./types";

const clientUpdateBaseResults: Record<string, string> = {
  current: "Установлена актуальная версия",
  updated: "Обновление установлено",
  deferred: "Установка отложена",
  rolled_back: "Восстановлена предыдущая версия",
  unavailable: "Выпуск недоступен или не прошёл проверку",
  failed: "Обновление не выполнено",
};

const clientUpdateReasons: Record<string, { text: string; action: string }> = {
  current: { text: "установлена актуальная версия", action: "" },
  client_ready: { text: "клиент обновлён и готов к работе", action: "" },
  service_ready: { text: "служба обновления обновлена", action: "" },
  ledger_active: {
    text: "активна локальная смена",
    action: "Дождитесь завершения смены и повторите обновление.",
  },
  ledger_needs_review: {
    text: "локальный журнал операций требует проверки",
    action: "Проверьте журнал на ПК и повторите обновление.",
  },
  pending_facts: {
    text: "есть неотправленные локальные операции",
    action: "Дождитесь синхронизации с сервером и повторите обновление.",
  },
  service_update_pending: {
    text: "служба обновления ещё не завершила обновление",
    action: "Дождитесь завершения обновления службы.",
  },
  service_update_unavailable: {
    text: "состояние службы обновления недоступно",
    action: "Проверьте службу Watchdog на ПК и повторите обновление.",
  },
  preflight_unavailable: {
    text: "не удалось проверить готовность к обновлению",
    action: "Проверьте связь и сервер обновлений, затем повторите.",
  },
  preflight_rejected: {
    text: "предпроверка обновления отклонена",
    action: "Проверьте доступность выпуска и повторите обновление.",
  },
  preflight_failed: {
    text: "проверка готовности ПК завершилась ошибкой",
    action: "Повторите проверку; если ошибка сохранится, обратитесь к администратору.",
  },
  checkpoint_unconfirmed: {
    text: "не подтверждена контрольная точка обновления",
    action: "Повторите обновление.",
  },
  ledger_unreadable: {
    text: "не удалось прочитать локальный журнал операций",
    action: "Проверьте данные клиента на ПК.",
  },
  gui_not_ready: {
    text: "клиент ещё не готов к обновлению",
    action: "Дождитесь запуска клиента и повторите обновление.",
  },
  update_state_fault: {
    text: "ошибка локального состояния обновления",
    action: "Проверьте журнал обновления на ПК и повторите.",
  },
  server_address_missing: {
    text: "не указан адрес сервера обновлений",
    action: "Проверьте настройки подключения клиента.",
  },
  device_unbound: {
    text: "устройство не привязано к ПК",
    action: "Привяжите устройство в настройках.",
  },
  device_token_unavailable: {
    text: "недоступен токен устройства",
    action: "Проверьте регистрацию устройства.",
  },
  device_not_enrolled: {
    text: "устройство не зарегистрировано",
    action: "Зарегистрируйте устройство.",
  },
  legacy_update_pending: {
    text: "не завершено прежнее обновление",
    action: "Дождитесь завершения или проверьте журнал обновления.",
  },
  release_unavailable: {
    text: "выпуск недоступен или не прошёл проверку",
    action: "Проверьте доступность выпуска и повторите.",
  },
  probe_timeout: {
    text: "клиент не ответил на проверку",
    action: "Проверьте, что клиент запущен, и повторите.",
  },
  process_start_failed: {
    text: "не удалось запустить клиент",
    action: "Проверьте клиент на ПК и повторите обновление.",
  },
  pipe_unavailable: {
    text: "недоступен канал связи с клиентом",
    action: "Проверьте, что клиент запущен.",
  },
  close_failed: {
    text: "не удалось закрыть клиент",
    action: "Закройте клиент вручную и повторите.",
  },
  gui_exited: {
    text: "клиент завершил работу во время обновления",
    action: "Запустите клиент и повторите обновление.",
  },
  version_mismatch: {
    text: "версия клиента не совпала с ожидаемой",
    action: "Повторите обновление.",
  },
  confirmation_failed: {
    text: "не удалось подтвердить запуск новой версии",
    action: "Проверьте версию клиента на ПК и повторите.",
  },
  interrupted_update: {
    text: "обновление было прервано",
    action: "Повторите обновление.",
  },
  restore_failed: {
    text: "не удалось восстановить файлы клиента",
    action: "Проверьте установку клиента на ПК.",
  },
  replace_failed: {
    text: "не удалось заменить файл клиента",
    action: "Проверьте файлы клиента на ПК и повторите.",
  },
  stop_failed: {
    text: "не удалось остановить службу",
    action: "Проверьте службу Watchdog на ПК.",
  },
  stop_timeout: {
    text: "превышено время остановки службы",
    action: "Проверьте службу Watchdog на ПК.",
  },
  backup_failed: {
    text: "не удалось создать резервную копию",
    action: "Проверьте место на диске и права доступа.",
  },
  start_failed: {
    text: "не удалось запустить службу",
    action: "Проверьте службу Watchdog на ПК.",
  },
  start_timeout: {
    text: "превышено время запуска службы",
    action: "Проверьте службу Watchdog на ПК.",
  },
  ready_timeout: {
    text: "служба не подтвердила готовность вовремя",
    action: "Проверьте журнал обновления на ПК.",
  },
  finalize_failed: {
    text: "не удалось завершить обновление",
    action: "Проверьте журнал обновления на ПК.",
  },
  target_mismatch: {
    text: "цель обновления не совпала с ожидаемой",
    action: "Повторите обновление.",
  },
  rollback_failed: {
    text: "не удалось выполнить откат",
    action: "Проверьте установку клиента на ПК вручную.",
  },
  unexpected_error: {
    text: "непредвиденная ошибка обновления",
    action: "Проверьте журнал обновления на ПК.",
  },
};

export function describeClientUpdateReason(reason: string): { text: string; action: string } | undefined {
  return Object.hasOwn(clientUpdateReasons, reason) ? clientUpdateReasons[reason] : undefined;
}

function formatClientUpdateResult(result: string, reason?: string): string {
  const base = clientUpdateBaseResults[result];
  if (!reason || reason === "current") return base;
  const info = describeClientUpdateReason(reason);
  if (!info) return `${base} (код: ${reason})`;
  const action = info.action ? ` ${info.action}` : "";
  return `${base} — ${info.text}. Код: ${reason}.${action}`;
}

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

  const capabilities = workstation.capabilities ?? [];
  const resultValue = capabilities.find((value) => value.startsWith("startup-update.result="))
    ?.slice("startup-update.result=".length);
  const reasonValue = capabilities.find((value) => value.startsWith("startup-update.reason="))
    ?.slice("startup-update.reason=".length);
  const clientUpdateResult = resultValue && Object.hasOwn(clientUpdateBaseResults, resultValue)
    ? formatClientUpdateResult(resultValue, reasonValue || undefined)
    : undefined;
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
    clientUpdateResult,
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
      failedReason: workstation.windows_restrictions_failed_reason,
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
