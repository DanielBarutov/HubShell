import { act, fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { ApiError, GameClubApi } from "../../api";
import type { BackendClientLoyalty } from "../../api";
import { ClientLoyalty } from "./ClientLoyalty";

const cs2Loyalty: BackendClientLoyalty = {
  games: [{ game_key: "cs2", title: "CS2", minutes: 2700 }],
  promotions: [{
    id: "promo-1",
    title: "20 часов в CS2",
    starts_at: "2026-12-01T00:00:00Z",
    ends_at: "2026-12-31T23:59:00Z",
    condition: "game_time",
    game_key: "cs2",
    threshold: 1200,
    reward_cents: 10000,
    repeatable: true,
    active: true,
    progress: 300,
    awarded_count: 2,
    rewarded_cents: 20000,
    status: "active",
  }],
  rewards: [
    {
      id: "reward-1",
      promotion_id: "promo-1",
      promotion_title: "20 часов в CS2",
      achievement_number: 1,
      reward_cents: 10000,
      issued_at: "2026-12-10T10:00:00Z",
      bonus_operation_id: "op-1",
    },
    {
      id: "reward-2",
      promotion_id: "promo-1",
      promotion_title: "20 часов в CS2",
      achievement_number: 2,
      reward_cents: 10000,
      issued_at: "2026-12-20T10:00:00Z",
      bonus_operation_id: "op-2",
    },
  ],
};

const mixedConditions: BackendClientLoyalty = {
  games: [],
  promotions: [
    {
      id: "promo-visits",
      title: "Пять визитов",
      starts_at: "2026-12-01T00:00:00Z",
      ends_at: "2026-12-31T23:59:00Z",
      condition: "visits",
      game_key: null,
      threshold: 5,
      reward_cents: 5000,
      repeatable: false,
      active: true,
      progress: 3,
      awarded_count: 0,
      rewarded_cents: 0,
      status: "active",
    },
    {
      id: "promo-streak",
      title: "Неделя подряд",
      starts_at: "2026-12-25T00:00:00Z",
      ends_at: "2026-12-31T23:59:00Z",
      condition: "streak",
      game_key: null,
      threshold: 7,
      reward_cents: 5000,
      repeatable: false,
      active: true,
      progress: 2,
      awarded_count: 0,
      rewarded_cents: 0,
      status: "upcoming",
    },
    {
      id: "promo-spend",
      title: "Крупные траты",
      starts_at: "2026-11-01T00:00:00Z",
      ends_at: "2026-11-30T23:59:00Z",
      condition: "spend",
      game_key: null,
      threshold: 50000,
      reward_cents: 5000,
      repeatable: false,
      active: true,
      progress: 12500,
      awarded_count: 0,
      rewarded_cents: 0,
      status: "ended",
    },
  ],
  rewards: [],
};

const empty: BackendClientLoyalty = { games: [], promotions: [], rewards: [] };

describe("Задания и акции в карточке клиента", () => {
  it("показывает 45 часов CS2, остаток 5 ч из 20 ч и две выдачи по 100 ₽", async () => {
    const api = new GameClubApi("/api/v1");
    const read = vi.spyOn(api, "getClientLoyalty").mockResolvedValue(cs2Loyalty);
    render(<ClientLoyalty api={api} clientId="client-1" />);
    expect(screen.getByRole("status")).toHaveTextContent("Загружаем задания и акции");

    expect(await screen.findByText("45 ч")).toBeInTheDocument();
    expect(read).toHaveBeenCalledWith("client-1");
    expect(screen.getByText("CS2")).toBeInTheDocument();
    expect(screen.getByText(/Время в игре · CS2/)).toBeInTheDocument();
    expect(screen.getByText("Прогресс: 5 ч из 20 ч")).toBeInTheDocument();
    expect(screen.getByText("Выдано наград: 2 · сумма: 200,00 ₽")).toBeInTheDocument();
    expect(screen.getByText("Активна")).toBeInTheDocument();
    expect(screen.getByText(/Достижение №1/)).toBeInTheDocument();
    expect(screen.getByText(/Достижение №2/)).toBeInTheDocument();
    expect(screen.getAllByText(/100,00 ₽/)).toHaveLength(2);
  });

  it("показывает прогресс и порог для визитов, серии дней и расходов", async () => {
    const api = new GameClubApi("/api/v1");
    vi.spyOn(api, "getClientLoyalty").mockResolvedValue(mixedConditions);
    render(<ClientLoyalty api={api} clientId="client-1" />);

    expect(await screen.findByText("Прогресс: 3 из 5 визитов")).toBeInTheDocument();
    expect(screen.getByText("Прогресс: 2 из 7 дней")).toBeInTheDocument();
    expect(screen.getByText("Прогресс: 125,00 ₽ из 500,00 ₽")).toBeInTheDocument();
    expect(screen.getByText("Визиты")).toBeInTheDocument();
    expect(screen.getByText("Серия дней подряд")).toBeInTheDocument();
    expect(screen.getByText("Расходы")).toBeInTheDocument();
    expect(screen.getByText("Активна")).toBeInTheDocument();
    expect(screen.getByText("Ожидается")).toBeInTheDocument();
    expect(screen.getByText("Завершена")).toBeInTheDocument();
  });

  it("показывает отдельные пустые состояния для игр, акций и наград", async () => {
    const api = new GameClubApi("/api/v1");
    vi.spyOn(api, "getClientLoyalty").mockResolvedValue(empty);
    render(<ClientLoyalty api={api} clientId="client-1" />);

    expect(await screen.findByText("Игровая активность ещё не зафиксирована")).toBeInTheDocument();
    expect(screen.getByText("Акции и задания пока не настроены")).toBeInTheDocument();
    expect(screen.getByText("Наград пока нет")).toBeInTheDocument();
  });

  it("показывает ошибку сети только в блоке акций и повторяет загрузку", async () => {
    const api = new GameClubApi("/api/v1");
    const read = vi.spyOn(api, "getClientLoyalty")
      .mockRejectedValueOnce(new Error("Сервер недоступен"))
      .mockResolvedValueOnce(empty);
    render(
      <div>
        <p>Остальная карточка клиента</p>
        <ClientLoyalty api={api} clientId="client-1" />
      </div>,
    );

    expect(await screen.findByRole("alert")).toHaveTextContent("Сервер недоступен");
    expect(screen.getByRole("heading", { name: "Задания и акции" })).toBeInTheDocument();
    expect(screen.getByText("Остальная карточка клиента")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Повторить" }));
    expect(await screen.findByText("Акции и задания пока не настроены")).toBeInTheDocument();
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    expect(read).toHaveBeenCalledTimes(2);
  });

  it("показывает отказ 403 и повторяет загрузку", async () => {
    const api = new GameClubApi("/api/v1");
    vi.spyOn(api, "getClientLoyalty")
      .mockRejectedValueOnce(new ApiError(403, "Forbidden"))
      .mockResolvedValue(empty);
    render(<ClientLoyalty api={api} clientId="client-1" />);

    expect(await screen.findByRole("alert")).toHaveTextContent("Нет доступа к заданиям и акциям");
    expect(screen.getByRole("heading", { name: "Задания и акции" })).toBeInTheDocument();
    expect(screen.queryByText("Не удалось загрузить задания и акции")).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Повторить" }));
    expect(await screen.findByText("Акции и задания пока не настроены")).toBeInTheDocument();
  });

  it("сбрасывает данные прежнего клиента при смене clientId", async () => {
    const first: BackendClientLoyalty = {
      games: [{ game_key: "cs2", title: "CS2", minutes: 60 }],
      promotions: [],
      rewards: [{
        id: "reward-old",
        promotion_id: "old",
        promotion_title: "Старая акция",
        achievement_number: 1,
        reward_cents: 5000,
        issued_at: "2026-12-22T10:00:00Z",
        bonus_operation_id: "op-old",
      }],
    };
    const second: BackendClientLoyalty = {
      games: [],
      promotions: [],
      rewards: [{
        id: "reward-new",
        promotion_id: "new",
        promotion_title: "Новая акция",
        achievement_number: 1,
        reward_cents: 7000,
        issued_at: "2026-12-22T11:00:00Z",
        bonus_operation_id: "op-new",
      }],
    };
    let resolveSecond!: (value: BackendClientLoyalty) => void;
    const api = new GameClubApi("/api/v1");
    const read = vi.spyOn(api, "getClientLoyalty")
      .mockResolvedValueOnce(first)
      .mockImplementationOnce(() => new Promise<BackendClientLoyalty>((resolve) => { resolveSecond = resolve; }));
    const { rerender } = render(<ClientLoyalty api={api} clientId="client-1" />);
    expect(await screen.findByText(/Старая акция/)).toBeInTheDocument();

    rerender(<ClientLoyalty api={api} clientId="client-2" />);
    expect(screen.getByRole("status")).toHaveTextContent("Загружаем задания и акции");
    expect(screen.queryByText(/Старая акция/)).not.toBeInTheDocument();
    expect(screen.queryByText("CS2")).not.toBeInTheDocument();

    await act(async () => { resolveSecond(second); });
    expect(await screen.findByText(/Новая акция/)).toBeInTheDocument();
    expect(screen.queryByText(/Старая акция/)).not.toBeInTheDocument();
    expect(read).toHaveBeenNthCalledWith(2, "client-2");
  });
});
