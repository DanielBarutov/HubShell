import { act, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ApiError, GameClubApi } from "../../api";
import type { BackendClientLoyalty } from "../../api";
import { ClientLoyalty } from "./ClientLoyalty";

const baseLoyalty: BackendClientLoyalty = {
  games: [{ game_key: "cs2", title: "CS2", minutes: 2700 }],
  promotions: [
    {
      id: "promo-cs2",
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
      awarded_count: 0,
      rewarded_cents: 0,
      status: "active",
    },
  ],
  rewards: [],
};

function withProgress(progress: number): BackendClientLoyalty {
  return {
    ...baseLoyalty,
    promotions: [{ ...baseLoyalty.promotions[0], progress }],
  };
}

describe("Live-обновление панели «Задания и акции»", () => {
  afterEach(() => {
    vi.useRealTimers();
    vi.restoreAllMocks();
    Reflect.deleteProperty(document, "visibilityState");
  });

  it("обновляет прогресс по таймеру 5 секунд без перевода панели в загрузку", async () => {
    vi.useFakeTimers();
    const api = new GameClubApi("/api/v1");
    const read = vi.spyOn(api, "getClientLoyalty")
      .mockResolvedValueOnce(baseLoyalty)
      .mockResolvedValueOnce(withProgress(900));
    render(<ClientLoyalty api={api} clientId="client-1" />);
    await act(async () => {});
    expect(screen.getByText("Прогресс: 5 ч из 20 ч")).toBeInTheDocument();

    await act(async () => {
      await vi.advanceTimersByTimeAsync(4999);
    });
    expect(read).toHaveBeenCalledTimes(1);

    await act(async () => {
      await vi.advanceTimersByTimeAsync(1);
    });
    expect(read).toHaveBeenCalledTimes(2);
    expect(screen.getByText("Прогресс: 15 ч из 20 ч")).toBeInTheDocument();
    expect(screen.queryByText("Прогресс: 5 ч из 20 ч")).not.toBeInTheDocument();
    expect(screen.queryByRole("status")).not.toBeInTheDocument();
    expect(read).toHaveBeenLastCalledWith("client-1");
  });

  it("отсчитывает интервал 5 секунд от старта запроса, а не от ответа", async () => {
    vi.useFakeTimers();
    let resolveFirst!: (value: BackendClientLoyalty) => void;
    const api = new GameClubApi("/api/v1");
    const read = vi.spyOn(api, "getClientLoyalty")
      .mockImplementationOnce(
        () => new Promise<BackendClientLoyalty>((resolve) => { resolveFirst = resolve; }),
      )
      .mockResolvedValueOnce(withProgress(900));
    render(<ClientLoyalty api={api} clientId="client-1" />);
    expect(read).toHaveBeenCalledTimes(1);

    await act(async () => {
      await vi.advanceTimersByTimeAsync(4000);
    });
    expect(read).toHaveBeenCalledTimes(1);

    await act(async () => {
      resolveFirst(baseLoyalty);
    });
    await act(async () => {});
    expect(screen.getByText("Прогресс: 5 ч из 20 ч")).toBeInTheDocument();

    await act(async () => {
      await vi.advanceTimersByTimeAsync(999);
    });
    expect(read).toHaveBeenCalledTimes(1);

    await act(async () => {
      await vi.advanceTimersByTimeAsync(1);
    });
    expect(read).toHaveBeenCalledTimes(2);
    expect(screen.getByText("Прогресс: 15 ч из 20 ч")).toBeInTheDocument();
  });

  it("не запускает параллельный опрос, если запрос дольше 5 секунд, и сразу запускает следующий после ответа", async () => {
    vi.useFakeTimers();
    let resolveFirst!: (value: BackendClientLoyalty) => void;
    let resolveSecond!: (value: BackendClientLoyalty) => void;
    const api = new GameClubApi("/api/v1");
    const read = vi.spyOn(api, "getClientLoyalty")
      .mockImplementationOnce(
        () => new Promise<BackendClientLoyalty>((resolve) => { resolveFirst = resolve; }),
      )
      .mockImplementationOnce(
        () => new Promise<BackendClientLoyalty>((resolve) => { resolveSecond = resolve; }),
      )
      .mockResolvedValueOnce(withProgress(1200));
    render(<ClientLoyalty api={api} clientId="client-1" />);
    expect(read).toHaveBeenCalledTimes(1);
    expect(screen.getByRole("status")).toBeInTheDocument();

    await act(async () => {
      await vi.advanceTimersByTimeAsync(20000);
    });
    expect(read).toHaveBeenCalledTimes(1);
    expect(screen.getByRole("status")).toBeInTheDocument();

    await act(async () => {
      resolveFirst(baseLoyalty);
    });
    await act(async () => {});
    expect(read).toHaveBeenCalledTimes(2);
    expect(screen.getByText("Прогресс: 5 ч из 20 ч")).toBeInTheDocument();

    await act(async () => {
      await vi.advanceTimersByTimeAsync(20000);
    });
    expect(read).toHaveBeenCalledTimes(2);
    expect(screen.getByText("Прогресс: 5 ч из 20 ч")).toBeInTheDocument();

    await act(async () => {
      resolveSecond(withProgress(900));
    });
    await act(async () => {});
    expect(read).toHaveBeenCalledTimes(3);
    expect(read).toHaveBeenLastCalledWith("client-1");
    expect(screen.getByText("Прогресс: 20 ч из 20 ч")).toBeInTheDocument();
    expect(screen.queryByRole("status")).not.toBeInTheDocument();
  });

  it("не опрашивает скрытую вкладку и сразу запрашивает данные при возврате видимости", async () => {
    vi.useFakeTimers();
    let visibility: DocumentVisibilityState = "hidden";
    Object.defineProperty(document, "visibilityState", {
      configurable: true,
      get: () => visibility,
    });
    const api = new GameClubApi("/api/v1");
    const read = vi.spyOn(api, "getClientLoyalty")
      .mockResolvedValueOnce(baseLoyalty)
      .mockResolvedValueOnce(withProgress(900));
    render(<ClientLoyalty api={api} clientId="client-1" />);
    await act(async () => {});
    expect(read).toHaveBeenCalledTimes(1);

    await act(async () => {
      await vi.advanceTimersByTimeAsync(20000);
    });
    expect(read).toHaveBeenCalledTimes(1);
    expect(screen.getByText("Прогресс: 5 ч из 20 ч")).toBeInTheDocument();

    visibility = "visible";
    await act(async () => {
      document.dispatchEvent(new Event("visibilitychange"));
    });
    expect(read).toHaveBeenCalledTimes(2);
    expect(screen.getByText("Прогресс: 15 ч из 20 ч")).toBeInTheDocument();

    visibility = "hidden";
    await act(async () => {
      document.dispatchEvent(new Event("visibilitychange"));
    });
    await act(async () => {
      await vi.advanceTimersByTimeAsync(20000);
    });
    expect(read).toHaveBeenCalledTimes(2);
  });

  it("сохраняет данные при ошибке фонового опроса и восстанавливается по «Повторить»", async () => {
    vi.useFakeTimers();
    const api = new GameClubApi("/api/v1");
    const read = vi.spyOn(api, "getClientLoyalty")
      .mockResolvedValueOnce(baseLoyalty)
      .mockRejectedValueOnce(new Error("Сервер недоступен"))
      .mockResolvedValueOnce(withProgress(900));
    const onLoaded = vi.fn();
    render(<ClientLoyalty api={api} clientId="client-1" onLoaded={onLoaded} />);
    await act(async () => {});
    expect(screen.getByText("Прогресс: 5 ч из 20 ч")).toBeInTheDocument();
    expect(onLoaded).toHaveBeenCalledTimes(1);

    await act(async () => {
      await vi.advanceTimersByTimeAsync(5000);
    });
    expect(read).toHaveBeenCalledTimes(2);
    expect(screen.getByRole("alert")).toHaveTextContent("Сервер недоступен");
    expect(screen.getByText("Прогресс: 5 ч из 20 ч")).toBeInTheDocument();
    expect(screen.queryByRole("status")).not.toBeInTheDocument();
    expect(onLoaded).toHaveBeenCalledTimes(1);

    fireEvent.click(screen.getByRole("button", { name: "Повторить" }));
    await act(async () => {});
    expect(read).toHaveBeenCalledTimes(3);
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    expect(screen.getByText("Прогресс: 15 ч из 20 ч")).toBeInTheDocument();
    expect(onLoaded).toHaveBeenCalledTimes(2);
  });

  it("снимает ошибку и вызывает onLoaded после успешного следующего опроса", async () => {
    vi.useFakeTimers();
    const api = new GameClubApi("/api/v1");
    const read = vi.spyOn(api, "getClientLoyalty")
      .mockResolvedValueOnce(baseLoyalty)
      .mockRejectedValueOnce(new Error("Таймаут"))
      .mockResolvedValueOnce(withProgress(900));
    const onLoaded = vi.fn();
    render(<ClientLoyalty api={api} clientId="client-1" onLoaded={onLoaded} />);
    await act(async () => {});
    expect(onLoaded).toHaveBeenCalledTimes(1);

    await act(async () => {
      await vi.advanceTimersByTimeAsync(5000);
    });
    expect(screen.getByRole("alert")).toHaveTextContent("Таймаут");
    expect(onLoaded).toHaveBeenCalledTimes(1);

    await act(async () => {
      await vi.advanceTimersByTimeAsync(5000);
    });
    expect(read).toHaveBeenCalledTimes(3);
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    expect(screen.getByText("Прогресс: 15 ч из 20 ч")).toBeInTheDocument();
    expect(onLoaded).toHaveBeenCalledTimes(2);
  });

  it("не начинает запрос нового clientId до завершения прежнего и игнорирует устаревший ответ", async () => {
    const oldClientData: BackendClientLoyalty = {
      ...baseLoyalty,
      rewards: [
        {
          id: "reward-old",
          promotion_id: "promo-cs2",
          promotion_title: "Старая награда",
          achievement_number: 1,
          reward_cents: 5000,
          issued_at: "2026-12-22T10:00:00Z",
          bonus_operation_id: "op-old",
        },
      ],
    };
    let resolveOld!: (value: BackendClientLoyalty) => void;
    let resolveNew!: (value: BackendClientLoyalty) => void;
    const api = new GameClubApi("/api/v1");
    const read = vi.spyOn(api, "getClientLoyalty")
      .mockImplementationOnce(
        () => new Promise<BackendClientLoyalty>((resolve) => { resolveOld = resolve; }),
      )
      .mockImplementationOnce(
        () => new Promise<BackendClientLoyalty>((resolve) => { resolveNew = resolve; }),
      );
    const onLoaded = vi.fn();
    const { rerender } = render(
      <ClientLoyalty api={api} clientId="client-1" onLoaded={onLoaded} />,
    );
    expect(read).toHaveBeenCalledTimes(1);
    rerender(<ClientLoyalty api={api} clientId="client-2" onLoaded={onLoaded} />);
    expect(read).toHaveBeenCalledTimes(1);
    expect(screen.getByRole("status")).toHaveTextContent("Загружаем задания и акции");

    await act(async () => {
      resolveOld(oldClientData);
    });
    expect(read).toHaveBeenCalledTimes(2);
    expect(read).toHaveBeenNthCalledWith(2, "client-2");
    expect(screen.getByRole("status")).toHaveTextContent("Загружаем задания и акции");
    expect(screen.queryByText("Прогресс: 5 ч из 20 ч")).not.toBeInTheDocument();
    expect(screen.queryByText("Старая награда")).not.toBeInTheDocument();
    expect(onLoaded).not.toHaveBeenCalled();

    await act(async () => {
      resolveNew(withProgress(900));
    });
    expect(await screen.findByText("Прогресс: 15 ч из 20 ч")).toBeInTheDocument();
    expect(screen.queryByText("Прогресс: 5 ч из 20 ч")).not.toBeInTheDocument();
    expect(screen.queryByText("Старая награда")).not.toBeInTheDocument();
    expect(screen.queryByRole("status")).not.toBeInTheDocument();
    expect(onLoaded).toHaveBeenCalledTimes(1);
    expect(read).toHaveBeenNthCalledWith(1, "client-1");
  });

  it("не запускает параллельный запрос и обновляет сразу после возврата видимости", async () => {
    vi.useFakeTimers();
    let visibility: DocumentVisibilityState = "visible";
    Object.defineProperty(document, "visibilityState", {
      configurable: true,
      get: () => visibility,
    });
    let resolvePoll!: (value: BackendClientLoyalty) => void;
    const api = new GameClubApi("/api/v1");
    const read = vi.spyOn(api, "getClientLoyalty")
      .mockResolvedValueOnce(baseLoyalty)
      .mockImplementationOnce(
        () => new Promise<BackendClientLoyalty>((resolve) => { resolvePoll = resolve; }),
      )
      .mockResolvedValueOnce(withProgress(1200));
    render(<ClientLoyalty api={api} clientId="client-1" />);
    await act(async () => {});
    expect(read).toHaveBeenCalledTimes(1);

    await act(async () => {
      await vi.advanceTimersByTimeAsync(5000);
    });
    expect(read).toHaveBeenCalledTimes(2);

    await act(async () => {
      await vi.advanceTimersByTimeAsync(15000);
    });
    expect(read).toHaveBeenCalledTimes(2);

    visibility = "hidden";
    await act(async () => {
      document.dispatchEvent(new Event("visibilitychange"));
    });
    visibility = "visible";
    await act(async () => {
      document.dispatchEvent(new Event("visibilitychange"));
      document.dispatchEvent(new Event("visibilitychange"));
    });
    expect(read).toHaveBeenCalledTimes(2);

    await act(async () => {
      resolvePoll(withProgress(900));
    });
    await act(async () => {});
    expect(read).toHaveBeenCalledTimes(3);
    expect(read).toHaveBeenLastCalledWith("client-1");
    expect(screen.queryByText("Прогресс: 15 ч из 20 ч")).not.toBeInTheDocument();
    expect(screen.getByText("Прогресс: 20 ч из 20 ч")).toBeInTheDocument();
  });

  it("сбрасывает отложенное обновление, если вкладка снова скрыта до завершения запроса", async () => {
    vi.useFakeTimers();
    let visibility: DocumentVisibilityState = "visible";
    Object.defineProperty(document, "visibilityState", {
      configurable: true,
      get: () => visibility,
    });
    let resolvePoll!: (value: BackendClientLoyalty) => void;
    const api = new GameClubApi("/api/v1");
    const read = vi.spyOn(api, "getClientLoyalty")
      .mockResolvedValueOnce(baseLoyalty)
      .mockImplementationOnce(
        () => new Promise<BackendClientLoyalty>((resolve) => { resolvePoll = resolve; }),
      )
      .mockResolvedValueOnce(withProgress(1200));
    render(<ClientLoyalty api={api} clientId="client-1" />);
    await act(async () => {});
    await act(async () => {
      await vi.advanceTimersByTimeAsync(5000);
    });
    expect(read).toHaveBeenCalledTimes(2);

    await act(async () => {
      document.dispatchEvent(new Event("visibilitychange"));
    });
    visibility = "hidden";
    await act(async () => {
      document.dispatchEvent(new Event("visibilitychange"));
    });
    await act(async () => {
      resolvePoll(withProgress(900));
    });
    await act(async () => {});
    expect(read).toHaveBeenCalledTimes(2);
    expect(screen.getByText("Прогресс: 15 ч из 20 ч")).toBeInTheDocument();

    await act(async () => {
      await vi.advanceTimersByTimeAsync(20000);
    });
    expect(read).toHaveBeenCalledTimes(2);

    visibility = "visible";
    await act(async () => {
      document.dispatchEvent(new Event("visibilitychange"));
    });
    await act(async () => {});
    expect(read).toHaveBeenCalledTimes(3);
    expect(screen.getByText("Прогресс: 20 ч из 20 ч")).toBeInTheDocument();
  });

  it("сохраняет начальные состояния загрузки, 403 и пустого списка", async () => {
    const api = new GameClubApi("/api/v1");
    const read = vi.spyOn(api, "getClientLoyalty")
      .mockRejectedValueOnce(new ApiError(403, "Forbidden"))
      .mockResolvedValueOnce({ games: [], promotions: [], rewards: [] });
    render(<ClientLoyalty api={api} clientId="client-1" />);

    expect(screen.getByRole("status")).toHaveTextContent("Загружаем задания и акции");
    expect(await screen.findByRole("alert")).toHaveTextContent("Нет доступа к заданиям и акциям");
    expect(screen.queryByRole("status")).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Повторить" }));
    expect(await screen.findByText("Акции и задания пока не настроены")).toBeInTheDocument();
    expect(screen.getByText("Игровая активность ещё не зафиксирована")).toBeInTheDocument();
    expect(screen.getByText("Наград пока нет")).toBeInTheDocument();
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    expect(read).toHaveBeenCalledTimes(2);
  });
});
