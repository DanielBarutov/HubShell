import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ApiError, GameClubApi } from "../../api";
import type {
  BackendBonusProgram,
  BackendClientLoyalty,
  BackendLoyaltyPromotion,
} from "../../api";
import { ClientLoyalty } from "../clients/ClientLoyalty";
import { LoyaltyPromotionsSettings } from "./LoyaltyPromotionsSettings";
import { SettingsView } from "./SettingsScreen";

const games = [{ key: "cs2", title: "CS2" }];
const startsIso = new Date("2026-12-22T10:00").toISOString();
const endsIso = new Date("2026-12-31T10:00").toISOString();

const bonusProgram: BackendBonusProgram = {
  enabled: false,
  game_rate_bps: 0,
  product_rate_bps: 0,
  payment_limit_bps: 0,
};

const promotion: BackendLoyaltyPromotion = {
  id: "promo-1",
  title: "Задание за CS2",
  starts_at: startsIso,
  ends_at: endsIso,
  condition: "game_time",
  game_key: "cs2",
  threshold: 1200,
  reward_cents: 10000,
  repeatable: false,
  active: true,
  created_at: "2026-12-22T09:00:00Z",
  updated_at: "2026-12-22T09:00:00Z",
};

const loyaltyWithReward: BackendClientLoyalty = {
  games: [],
  promotions: [],
  rewards: [
    {
      id: "reward-1",
      promotion_id: "promo-1",
      promotion_title: "Историческое название задания",
      achievement_number: 1,
      reward_cents: 10000,
      issued_at: "2026-12-10T10:00:00Z",
      bonus_operation_id: "op-1",
    },
  ],
};

const emptyLoyalty: BackendClientLoyalty = { games: [], promotions: [], rewards: [] };

function expectNoOldNaming(container: HTMLElement) {
  expect(container.textContent ?? "").not.toMatch(/акци/i);
}

function pending<T>() {
  return new Promise<T>(() => {});
}

describe("Названия заданий вместо акций", () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("называет вкладку настроек лояльности «Задания», а не «Акции»", async () => {
    const api = new GameClubApi("/api/v1");
    vi.spyOn(api, "getBonusProgram").mockResolvedValue(bonusProgram);
    vi.spyOn(api, "listLoyaltyGames").mockResolvedValue(games);
    vi.spyOn(api, "listLoyaltyPromotions").mockResolvedValue([]);
    vi.spyOn(api, "listLoyaltyProcesses").mockResolvedValue([]);
    const { container } = render(
      <SettingsView api={api} pcs={[]} groups={[]} paymentMethods={[]} />,
    );

    expect(await screen.findByText("Задания ещё не настроены")).toBeInTheDocument();
    const tab = screen.getByRole("tab", { name: "Задания" });
    expect(tab).toHaveAttribute("id", "settings-tab-loyalty");
    expect(screen.queryByRole("tab", { name: /Акци/i })).not.toBeInTheDocument();
    for (const item of screen.getAllByRole("tab")) {
      expect(item.textContent).not.toMatch(/акци/i);
    }
    expectNoOldNaming(container);
  });

  it("показывает настройки заданий в данных, форме, загрузке и пустом состоянии без старого слова", async () => {
    const api = new GameClubApi("/api/v1");
    vi.spyOn(api, "listLoyaltyGames").mockResolvedValue(games);
    vi.spyOn(api, "listLoyaltyProcesses").mockResolvedValue([]);
    const listPromotions = vi
      .spyOn(api, "listLoyaltyPromotions")
      .mockResolvedValueOnce([promotion]);
    const { container } = render(<LoyaltyPromotionsSettings api={api} />);

    expect(await screen.findByText("Задание за CS2")).toBeInTheDocument();
    expectNoOldNaming(container);

    fireEvent.click(screen.getByRole("button", { name: "Новое задание" }));
    expect(screen.getByLabelText("Название")).toBeInTheDocument();
    expect(screen.getByLabelText("Сумма бонусов, ₽")).toBeInTheDocument();
    expectNoOldNaming(container);

    listPromotions.mockResolvedValueOnce([]);
    const { container: emptyContainer } = render(<LoyaltyPromotionsSettings api={api} />);
    expect(await screen.findByText("Задания ещё не настроены")).toBeInTheDocument();
    expectNoOldNaming(emptyContainer);

    listPromotions.mockImplementationOnce(() => pending());
    const { container: loadingContainer } = render(<LoyaltyPromotionsSettings api={api} />);
    expect(screen.getByRole("status")).toHaveTextContent("Загружаем задания");
    expectNoOldNaming(loadingContainer);
  });

  it("показывает отказ 403 в настройках заданий без старого слова", async () => {
    const api = new GameClubApi("/api/v1");
    vi.spyOn(api, "listLoyaltyGames").mockRejectedValueOnce(new ApiError(403, "Forbidden"));
    vi.spyOn(api, "listLoyaltyPromotions").mockResolvedValue([]);
    vi.spyOn(api, "listLoyaltyProcesses").mockResolvedValue([]);
    const { container } = render(<LoyaltyPromotionsSettings api={api} />);

    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Нет доступа к настройке заданий",
    );
    expect(screen.getByRole("heading", { name: "Задания" })).toBeInTheDocument();
    expectNoOldNaming(container);
  });

  it("показывает promotion_title награды в карточке клиента и не использует старое слово", async () => {
    const api = new GameClubApi("/api/v1");
    const read = vi.spyOn(api, "getClientLoyalty").mockResolvedValue(loyaltyWithReward);
    const { container } = render(<ClientLoyalty api={api} clientId="client-1" />);

    expect(screen.getByRole("status")).toHaveTextContent("Загружаем задания");
    expectNoOldNaming(container);
    expect(await screen.findByText(/Историческое название задания/)).toBeInTheDocument();
    expect(read).toHaveBeenCalledWith("client-1");
    expect(screen.getByRole("heading", { name: "Задания" })).toBeInTheDocument();
    expectNoOldNaming(container);
  });

  it("показывает пустое состояние и отказ 403 карточки клиента без старого слова", async () => {
    const api = new GameClubApi("/api/v1");
    const read = vi
      .spyOn(api, "getClientLoyalty")
      .mockResolvedValueOnce(emptyLoyalty)
      .mockRejectedValueOnce(new ApiError(403, "Forbidden"));
    const { container } = render(<ClientLoyalty api={api} clientId="client-1" />);
    expect(await screen.findByText("Задания пока не настроены")).toBeInTheDocument();
    expect(screen.getByText("Наград пока нет")).toBeInTheDocument();
    expectNoOldNaming(container);

    const { container: deniedContainer } = render(<ClientLoyalty api={api} clientId="client-2" />);
    expect(await screen.findByRole("alert")).toHaveTextContent("Нет доступа к заданиям");
    expect(read).toHaveBeenCalledWith("client-2");
    expectNoOldNaming(deniedContainer);
  });
});
