import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import type { BackendClientLoyalty, GameClubApi } from "../../api";
import type { BackendClientGroup } from "../../api";
import type { Client } from "../../types";
import { ClientPanel, NewClientPanel } from "./ClientsScreen";

const groups: BackendClientGroup[] = [
  { id: "regular", name: "Обычные клиенты", allow_negative_balance: false, negative_balance_limit_cents: 0, active: true, is_default: true, updated_at: null },
  { id: "vip", name: "VIP-клиенты", allow_negative_balance: true, negative_balance_limit_cents: 5_000, active: true, is_default: false, updated_at: null },
];

const client: Client = {
  id: "client-1",
  nickname: "NightFox",
  phone: "+79990000000",
  balance: 500,
  bonus: 0,
  category: "Без категории",
  clientGroupId: "regular",
};

function clientApi(updateClient = vi.fn().mockResolvedValue({})): GameClubApi {
  return {
    updateClient,
    getBonusWallet: vi.fn().mockResolvedValue({ total_cents: 0, reserved_cents: 0, available_cents: 0, pending_cents: 0 }),
    listClientEntitlements: vi.fn().mockResolvedValue([
      { id: "queued", tariff_id: "hour", status: "queued", queue_position: 1, remaining_minutes: 60 },
      { id: "pending", tariff_id: "hour", status: "queued", queue_position: 2, remaining_minutes: 90, settlement_status: "pending" },
    ]),
    listClientHistory: vi.fn().mockResolvedValue({ items: [], next_cursor: null }),
    listDiscountRules: vi.fn().mockResolvedValue([]),
    getClientAnalytics: vi.fn().mockResolvedValue(null),
    getClientLoyalty: vi.fn().mockResolvedValue({ games: [], promotions: [], rewards: [] }),
  } as unknown as GameClubApi;
}

describe("Группа клиента в карточке", () => {
  it("сохраняет выбранную активную группу для существующего клиента", async () => {
    const updateClient = vi.fn().mockResolvedValue({});
    const api = clientApi(updateClient);

    render(<ClientPanel client={client} clientGroups={groups} api={api} onClose={vi.fn()} onSaved={vi.fn()} onDeposit={vi.fn()} onBonusDeposit={vi.fn()} />);

    expect(await screen.findByText("В очереди · осталось 60 мин")).toBeInTheDocument();
    expect(screen.queryByText(/90 мин/)).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /Редактировать/ }));
    const groupSelector = screen.getByRole("combobox", { name: "Группа клиента" });
    expect(groupSelector).toHaveValue("regular");

    fireEvent.change(groupSelector, { target: { value: "vip" } });
    fireEvent.click(screen.getByRole("button", { name: "Сохранить клиента" }));

    await waitFor(() => expect(updateClient).toHaveBeenCalledWith("client-1", expect.objectContaining({ client_group_id: "vip" })));
  });

  it("снимает только оплаченный пакет после подтверждения и ответа сервера", async () => {
    const remove = vi.fn().mockRejectedValueOnce(new Error("session active")).mockResolvedValue({});
    const api = clientApi();
    api.removeQueuedEntitlement = remove;
    const confirm = vi.spyOn(window, "prompt").mockReturnValueOnce(null).mockReturnValue("Зависший пакет");
    render(<ClientPanel client={client} clientGroups={groups} api={api} onClose={vi.fn()} onSaved={vi.fn()} onDeposit={vi.fn()} onBonusDeposit={vi.fn()} />);
    const button = await screen.findByRole("button", { name: "Снять из очереди" });
    fireEvent.click(button);
    expect(remove).not.toHaveBeenCalled();

    fireEvent.click(button);
    expect(await screen.findByRole("alert")).toHaveTextContent("Не удалось снять тариф");
    expect(button).toBeInTheDocument();

    fireEvent.click(button);
    expect(await screen.findByText("Активных тарифов и тарифов в очереди нет")).toBeInTheDocument();
    expect(remove).toHaveBeenLastCalledWith(client.id, "queued", "Зависший пакет");
    expect(confirm).toHaveBeenCalledWith(expect.stringContaining("без возврата оплаты"));
    confirm.mockRestore();
  });

  it("показывает часы игр в статистике клиента", async () => {
    const api = clientApi();
    api.getClientAnalytics = vi.fn().mockResolvedValue({
      client_id: client.id,
      nickname: client.nickname,
      phone: client.phone,
      start_at: "2026-11-01T00:00:00.000Z",
      end_at: "2026-12-01T00:00:00.000Z",
      played_minutes: 120,
      played_hours: 2,
      session_count: 1,
      average_session_minutes: 120,
      session_spend_cents: 0,
      product_spend_cents: 0,
      total_spend_cents: 0,
      product_units: 0,
      product_cost_cents: 0,
      first_session_at: null,
      last_session_at: null,
      last_purchase_at: null,
      favorite_products: [],
      daily_activity: [],
      payment_methods: [],
      games: [
        { game_key: "cs2", game_name: "CS2", played_seconds: 5400, unique_player_count: 1 },
        { game_key: "dota2", game_name: "Dota 2", played_seconds: 60, unique_player_count: 1 },
      ],
    });
    render(
      <ClientPanel
        client={client}
        clientGroups={groups}
        api={api}
        onClose={vi.fn()}
        onSaved={vi.fn()}
        onDeposit={vi.fn()}
        onBonusDeposit={vi.fn()}
      />,
    );

    expect(await screen.findByText("CS2")).toBeVisible();
    expect(screen.getByText("1,5 ч")).toBeVisible();
    expect(screen.getByText("Dota 2")).toBeVisible();
    expect(screen.getByText("1 мин")).toBeVisible();
    expect(
      screen.getByText(
        /при параллельном запуске сумма часов разных игр может превышать длительность сессий/,
      ),
    ).toBeVisible();
    fireEvent.focus(
      screen.getByRole("button", { name: "Описание метрики: Игры за период" }),
    );
    const tooltip = await screen.findByRole("tooltip");
    expect(tooltip).toHaveTextContent("Часы запуска известных игр за период.");
    expect(tooltip).toHaveTextContent("Формула:");
    expect(tooltip).toHaveTextContent("объединения пересечений");
    expect(tooltip).toHaveTextContent("Если данных нет:");
  });

  it("показывает пустое состояние игр в статистике клиента", async () => {
    const api = clientApi();
    api.getClientAnalytics = vi.fn().mockResolvedValue({
      client_id: client.id,
      nickname: client.nickname,
      phone: client.phone,
      start_at: "2026-11-01T00:00:00.000Z",
      end_at: "2026-12-01T00:00:00.000Z",
      played_minutes: 0,
      played_hours: 0,
      session_count: 0,
      average_session_minutes: 0,
      session_spend_cents: 0,
      product_spend_cents: 0,
      total_spend_cents: 0,
      product_units: 0,
      product_cost_cents: 0,
      first_session_at: null,
      last_session_at: null,
      last_purchase_at: null,
      favorite_products: [],
      daily_activity: [],
      payment_methods: [],
      games: [],
    });
    render(
      <ClientPanel
        client={client}
        clientGroups={groups}
        api={api}
        onClose={vi.fn()}
        onSaved={vi.fn()}
        onDeposit={vi.fn()}
        onBonusDeposit={vi.fn()}
      />,
    );

    expect(
      await screen.findByText("Подтверждённых запусков игр за период нет"),
    ).toBeVisible();
  });

  it("показывает ошибку статистики клиента вместо нулевых часов игр", async () => {
    const api = clientApi();
    api.getClientAnalytics = vi.fn().mockRejectedValue(new Error("Нет связи"));
    render(
      <ClientPanel
        client={client}
        clientGroups={groups}
        api={api}
        onClose={vi.fn()}
        onSaved={vi.fn()}
        onDeposit={vi.fn()}
        onBonusDeposit={vi.fn()}
      />,
    );

    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Не удалось загрузить данные клиента",
    );
    expect(screen.queryByText("Игры за период")).not.toBeInTheDocument();
    expect(screen.queryByText("0 с")).not.toBeInTheDocument();
    expect(
      screen.queryByText("Подтверждённых запусков игр за период нет"),
    ).not.toBeInTheDocument();
  });

  it("перечитывает бонусный кошелёк после успешного ответа лояльности", async () => {
    const api = clientApi();
    const wallet = vi.fn()
      .mockResolvedValueOnce({ total_cents: 100, available_cents: 100, reserved_cents: 0, pending_cents: 0 })
      .mockResolvedValueOnce({ total_cents: 1500, available_cents: 1500, reserved_cents: 0, pending_cents: 0 });
    api.getBonusWallet = wallet;
    let resolveLoyalty!: (value: BackendClientLoyalty) => void;
    const readLoyalty = vi.fn(
      () => new Promise<BackendClientLoyalty>((resolve) => { resolveLoyalty = resolve; }),
    );
    api.getClientLoyalty = readLoyalty;
    render(
      <ClientPanel
        client={client}
        clientGroups={groups}
        api={api}
        onClose={vi.fn()}
        onSaved={vi.fn()}
        onDeposit={vi.fn()}
        onBonusDeposit={vi.fn()}
      />,
    );

    expect((await screen.findAllByText("1,00 ₽")).length).toBeGreaterThan(0);
    expect(wallet).toHaveBeenCalledTimes(1);

    await act(async () => {
      resolveLoyalty({
        games: [{ game_key: "cs2", title: "CS2", minutes: 90 }],
        promotions: [],
        rewards: [{
          id: "reward-1",
          promotion_id: "promo-1",
          promotion_title: "За CS2",
          achievement_number: 1,
          reward_cents: 10000,
          issued_at: "2026-12-22T10:00:00Z",
          bonus_operation_id: "op-1",
        }],
      });
    });

    expect(await screen.findByText(/За CS2/)).toBeInTheDocument();
    await waitFor(() => expect(wallet).toHaveBeenCalledTimes(2));
    expect((await screen.findAllByText("15,00 ₽")).length).toBeGreaterThan(0);
    expect(screen.queryByText("1,00 ₽")).not.toBeInTheDocument();
    await act(async () => {});
    expect(readLoyalty).toHaveBeenCalledTimes(1);
    expect(wallet).toHaveBeenCalledTimes(2);
  });

  it("передаёт выбранную группу при создании клиента", async () => {
    const createClient = vi.fn().mockResolvedValue({});
    const api = { createClient } as unknown as GameClubApi;

    render(<NewClientPanel api={api} clientGroups={groups} onClose={vi.fn()} onSaved={vi.fn()} />);

    fireEvent.change(screen.getByRole("textbox", { name: "Ник" }), { target: { value: "NewFox" } });
    fireEvent.change(screen.getByRole("combobox", { name: "Группа клиента" }), { target: { value: "vip" } });
    fireEvent.click(screen.getByRole("button", { name: "Создать клиента" }));

    await waitFor(() => expect(createClient).toHaveBeenCalledWith(expect.objectContaining({ client_group_id: "vip" })));
  });
});
