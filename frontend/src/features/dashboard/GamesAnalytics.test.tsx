import { fireEvent, render, screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import type { BackendAnalyticsOverview, GameClubApi } from "../../api";
import { formatGamePlayedTime } from "../../shared/gameUsage";
import { AnalyticsView } from "./DashboardScreen";

const baseOverview: BackendAnalyticsOverview = {
  start_at: "2026-12-01T00:00:00.000Z",
  end_at: "2026-12-02T00:00:00.000Z",
  session_revenue_cents: 0,
  product_revenue_cents: 0,
  total_revenue_cents: 0,
  session_count: 1,
  product_sale_count: 0,
  product_units: 0,
  played_minutes: 60,
  average_session_minutes: 60,
  guest_session_count: 0,
  client_count: 1,
  top_products: [],
  top_clients: [],
  product_cost_cents: 0,
  gross_profit_cents: 0,
  discount_cents: 0,
  active_client_count: 1,
  new_client_count: 0,
  returning_client_count: 0,
  unique_visitor_count: 1,
  workstation_count: 1,
  occupancy_percent: 10,
  peak_usage_hour: "20:00",
  daily_activity: [],
  hourly_activity: [],
  zones: [],
  workstations: [],
  tariffs: [],
  payment_methods: [],
  product_categories: [],
  games: [],
};

function makeApi(overview: BackendAnalyticsOverview): GameClubApi {
  return {
    getAnalyticsOverview: vi.fn().mockResolvedValue(overview),
  } as unknown as GameClubApi;
}

describe("Форматирование часов запуска игр", () => {
  it.each([
    [0, "0 с"],
    [30, "30 с"],
    [60, "1 мин"],
    [179, "3 мин"],
    [180, "0,1 ч"],
    [5400, "1,5 ч"],
  ])("%i секунд → %s", (seconds, expected) => {
    expect(formatGamePlayedTime(seconds)).toBe(expected);
  });
});

describe("Популярность игр в аналитике", () => {
  it("показывает часы запуска и уникальных игроков, а также подпись о параллельных играх", async () => {
    const api = makeApi({
      ...baseOverview,
      games: [
        {
          game_key: "cs2",
          game_name: "CS2",
          played_seconds: 5400,
          unique_player_count: 3,
        },
        {
          game_key: "dota2",
          game_name: "Dota 2",
          played_seconds: 3600,
          unique_player_count: 2,
        },
        {
          game_key: "wow",
          game_name: "World of Warcraft",
          played_seconds: 60,
          unique_player_count: 1,
        },
      ],
    });
    render(<AnalyticsView api={api} clients={[]} onClient={vi.fn()} />);

    const cs2 = await screen.findByRole("row", { name: /CS2/ });
    expect(within(cs2).getByText("1,5 ч")).toBeVisible();
    expect(within(cs2).getByText("3")).toBeVisible();
    const dota = screen.getByRole("row", { name: /Dota 2/ });
    expect(within(dota).getByText("1 ч")).toBeVisible();
    expect(within(dota).getByText("2")).toBeVisible();
    const wow = screen.getByRole("row", { name: /World of Warcraft/ });
    expect(within(wow).getByText("1 мин")).toBeVisible();
    expect(
      screen.getByText(
        /при параллельном запуске сумма часов разных игр может превышать длительность сессий/,
      ),
    ).toBeVisible();

    const blockInfo = screen.getByRole("button", {
      name: "Описание метрики: Популярность игр",
    });
    fireEvent.focus(blockInfo);
    const blockTooltip = screen.getByRole("tooltip");
    expect(blockTooltip).toHaveTextContent(
      "Подтверждённые сервером интервалы запуска игр",
    );
    expect(blockTooltip).toHaveTextContent("Формула:");
    expect(blockTooltip).toHaveTextContent("объединения пересечений");
    expect(blockTooltip).toHaveTextContent("Если данных нет:");
    fireEvent.blur(blockInfo);

    const hoursInfo = screen.getByRole("button", {
      name: "Описание метрики: Часы запуска игр",
    });
    fireEvent.focus(hoursInfo);
    expect(screen.getByRole("tooltip")).toHaveTextContent(
      "Сумма подтверждённых интервалов работы процесса игры",
    );
    expect(screen.getByRole("tooltip")).toHaveTextContent("Формула:");
    fireEvent.blur(hoursInfo);

    const playersInfo = screen.getByRole("button", {
      name: "Описание метрики: Уникальные игроки",
    });
    fireEvent.focus(playersInfo);
    expect(screen.getByRole("tooltip")).toHaveTextContent(
      "Число клиентов с ненулевым временем игры за период.",
    );
    expect(screen.getByRole("tooltip")).toHaveTextContent("Если данных нет:");
  }, 15000);

  it("не показывает баннер пустого периода, если есть только запуски игр", async () => {
    const api = makeApi({
      ...baseOverview,
      session_count: 0,
      product_sale_count: 0,
      total_revenue_cents: 0,
      played_minutes: 0,
      average_session_minutes: 0,
      occupancy_percent: 0,
      active_client_count: 0,
      client_count: 0,
      unique_visitor_count: 0,
      workstation_count: 0,
      peak_usage_hour: null,
      games: [
        {
          game_key: "cs2",
          game_name: "CS2",
          played_seconds: 3600,
          unique_player_count: 1,
        },
      ],
    });
    render(<AnalyticsView api={api} clients={[]} onClient={vi.fn()} />);

    expect(await screen.findByRole("row", { name: /CS2/ })).toBeVisible();
    expect(screen.getByRole("heading", { name: "Популярность игр" })).toBeVisible();
    expect(
      screen.queryByText("За выбранный период данных нет"),
    ).not.toBeInTheDocument();
  });

  it("показывает пустое состояние вместо нулей", async () => {
    render(
      <AnalyticsView
        api={makeApi(baseOverview)}
        clients={[]}
        onClient={vi.fn()}
      />,
    );

    expect(
      await screen.findByText("Нет подтверждённых запусков игр за период"),
    ).toBeVisible();
    expect(screen.queryByText("0 ч")).not.toBeInTheDocument();
  });

  it("не показывает блок игр при ошибке загрузки обзора", async () => {
    const api = {
      getAnalyticsOverview: vi.fn().mockRejectedValue(new Error("Нет связи")),
    } as unknown as GameClubApi;
    render(<AnalyticsView api={api} clients={[]} onClient={vi.fn()} />);

    expect(await screen.findByText("Ошибка загрузки")).toBeVisible();
    expect(
      screen.queryByText("Нет подтверждённых запусков игр за период"),
    ).not.toBeInTheDocument();
    expect(screen.queryByText("0 ч")).not.toBeInTheDocument();
  });
});
