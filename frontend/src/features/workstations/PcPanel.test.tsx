import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { PcPanel } from "./PcPanel";
import { toUiWorkstation } from "../../adapters";
import type { GameClubApi } from "../../api";
import type { Workstation } from "../../types";

const interruptSession = vi.fn();
const api = { interruptSession } as unknown as GameClubApi;
const activePc: Workstation = {
  id: "pc-01",
  name: "Avalonia Linux smoke",
  group: "Обычный зал",
  status: "busy",
  client: "DanielBarutov",
  clientId: "client-01",
  session: "18 мин",
  sessionId: "session-01",
  deviceId: "device-01",
};

function renderPcPanel(pc = activePc) {
  return render(
    <PcPanel
      pc={pc}
      client={{
        id: "client-01",
        nickname: "DanielBarutov",
        phone: "—",
        balance: 0,
        bonus: 0,
        category: "Без категории",
      }}
      onClose={vi.fn()}
      onEdit={vi.fn()}
      onBook={vi.fn()}
      onDeposit={vi.fn()}
      onOpenSale={vi.fn()}
      onSessionChanged={vi.fn()}
      api={api}
    />,
  );
}

describe("панель игрового ПК", () => {
  it("показывает закреплённую цель переноса и скрывает продажу", () => {
    renderPcPanel({
      id: "reserved-pc",
      name: "Целевой ПК",
      group: "Обычный зал",
      status: "online",
      transferReserved: true,
    });

    expect(screen.getByText("Цель переноса")).toBeInTheDocument();
    expect(screen.getByText("Место закреплено")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /оформить продажу/i })).not.toBeInTheDocument();
  });

  it.each([
    ["pc", "commit-c9af891dc4f8cc1fa0d277b02072d22559e8d10f", "c9af891"],
    ["pc", "v2.4.0", "v2.4.0"],
    ["pc", null, "нет данных"],
    ["xbox", null, null],
  ] as const)("показывает версию для %s с версией %s", (equipmentType, version, expected) => {
    const pc = toUiWorkstation({
      id: "pc-01",
      name: "ПК 01",
      device_id: "device-01",
      equipment_type: equipmentType,
      mac_address: null,
      installation_bound: true,
      group_id: null,
      position: 1,
      status: "online",
      last_seen_at: null,
      client_version: version,
      capabilities: ["v2.local-ledger", "startup-update.result=rolled_back"],
      disabled_reason: null,
      theme: "standard",
    });

    renderPcPanel(pc);

    if (expected === null) {
      expect(screen.queryByText(/Версия клиента/)).not.toBeInTheDocument();
      expect(screen.queryByText(/Последняя проверка/)).not.toBeInTheDocument();
    } else {
      const label = screen.getByText(`Версия клиента: ${expected}`);
      expect(screen.getByText("Последняя проверка: Восстановлена предыдущая версия")).toBeInTheDocument();
      if (version) expect(label).toHaveAttribute("title", version);
    }
  });

  it("показывает действия новой локальной сессии", () => {
    const view = renderPcPanel();

    expect(screen.getAllByText("Оформить продажу")).toHaveLength(1);
    expect(screen.queryByRole("button", { name: "Заблокировать клиент" })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Прервать сессию" })).toBeInTheDocument();

    view.rerender(
      <PcPanel
        pc={{ ...activePc }}
        onClose={vi.fn()}
        onEdit={vi.fn()}
        onBook={vi.fn()}
        onDeposit={vi.fn()}
        onOpenSale={vi.fn()}
        onSessionChanged={vi.fn()}
        api={api}
      />,
    );

    expect(screen.queryByRole("button", { name: "Заблокировать клиент" })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Прервать сессию" })).toBeInTheDocument();
  });

  it("прерывает активную сессию через сервер", async () => {
    interruptSession.mockResolvedValueOnce({});
    const onSessionChanged = vi.fn();
    vi.stubGlobal("confirm", vi.fn(() => true));
    render(
      <PcPanel
        pc={activePc}
        client={{ id: "client-01", nickname: "DanielBarutov", phone: "—", balance: 0, bonus: 0, category: "Без категории" }}
        onClose={vi.fn()}
        onEdit={vi.fn()}
        onBook={vi.fn()}
        onDeposit={vi.fn()}
        onOpenSale={vi.fn()}
        onSessionChanged={onSessionChanged}
        api={api}
      />,
    );

    fireEvent.click(screen.getByRole("button", { name: "Прервать сессию" }));

    await waitFor(() => expect(interruptSession).toHaveBeenCalledWith(
      "session-01",
      "Оператор прервал сессию из панели ПК",
      expect.any(String),
    ));
    expect(onSessionChanged).toHaveBeenCalledOnce();
    vi.unstubAllGlobals();
  });

  it.each([
    ["deferred", "ledger_active", "Установка отложена — активна локальная смена. Код: ledger_active. Дождитесь завершения смены и повторите обновление."],
    ["deferred", "preflight_failed", "Установка отложена — проверка готовности ПК завершилась ошибкой. Код: preflight_failed. Повторите проверку; если ошибка сохранится, обратитесь к администратору."],
    ["updated", "client_ready", "Обновление установлено — клиент обновлён и готов к работе. Код: client_ready."],
    ["deferred", "future_reason", "Установка отложена (код: future_reason)"],
    ["rolled_back", undefined, "Восстановлена предыдущая версия"],
    ["current", "current", "Установлена актуальная версия"],
  ] as const)("сопоставляет результат обновления %s с причиной %s", (result, reason, expected) => {
    const pc = toUiWorkstation({
      id: "pc-01",
      name: "ПК 01",
      device_id: "device-01",
      equipment_type: "pc",
      mac_address: null,
      installation_bound: true,
      group_id: null,
      position: 1,
      status: "online",
      last_seen_at: null,
      client_version: "v2.4.0",
      capabilities: [
        `startup-update.result=${result}`,
        ...(reason ? [`startup-update.reason=${reason}`] : []),
      ],
      disabled_reason: null,
      theme: "standard",
    });

    expect(pc.clientUpdateResult).toBe(expected);
  });

  it("показывает причину и действие для отложенного обновления", () => {
    const pc = toUiWorkstation({
      id: "pc-01",
      name: "ПК 01",
      device_id: "device-01",
      equipment_type: "pc",
      mac_address: null,
      installation_bound: true,
      group_id: null,
      position: 1,
      status: "online",
      last_seen_at: null,
      client_version: "v2.4.0",
      capabilities: [
        "startup-update.result=deferred",
        "startup-update.reason=ledger_active",
      ],
      disabled_reason: null,
      theme: "standard",
    });

    renderPcPanel(pc);

    expect(screen.getByText(
      "Последняя проверка: Установка отложена — активна локальная смена. Код: ledger_active. Дождитесь завершения смены и повторите обновление.",
    )).toBeInTheDocument();
  });

});
