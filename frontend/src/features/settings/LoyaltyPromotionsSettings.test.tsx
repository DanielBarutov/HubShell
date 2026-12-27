import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { ApiError, GameClubApi } from "../../api";
import type { BackendLoyaltyProcess, BackendLoyaltyPromotion } from "../../api";
import { LoyaltyPromotionsSettings } from "./LoyaltyPromotionsSettings";

const games = [{ key: "cs2", title: "CS2" }];
const startsInput = "2026-12-22T10:00";
const endsInput = "2026-12-31T10:00";
const startsIso = new Date(startsInput).toISOString();
const endsIso = new Date(endsInput).toISOString();

const saved: BackendLoyaltyPromotion = {
  id: "promo-1",
  title: "За CS2",
  starts_at: startsIso,
  ends_at: endsIso,
  condition: "game_time",
  game_key: "cs2",
  threshold: 1200,
  reward_cents: 10000,
  repeatable: true,
  active: true,
  created_at: "2026-12-22T09:00:00Z",
  updated_at: "2026-12-22T09:00:00Z",
};

const existing: BackendLoyaltyPromotion = {
  id: "promo-old",
  title: "Старое задание",
  starts_at: startsIso,
  ends_at: endsIso,
  condition: "spend",
  game_key: null,
  threshold: 30000,
  reward_cents: 1234,
  repeatable: false,
  active: false,
  created_at: "2026-12-22T09:00:00Z",
  updated_at: "2026-12-22T09:00:00Z",
};

const customProcess: BackendLoyaltyProcess = {
  id: "proc-1",
  key: "custom-0123456789abcdef",
  title: "PUBG",
  process_name: "pubg.exe",
  active: true,
  created_at: "2026-12-22T09:00:00Z",
  updated_at: "2026-12-22T09:00:00Z",
};

function setup() {
  const api = new GameClubApi("/api/v1");
  const listGames = vi.spyOn(api, "listLoyaltyGames").mockResolvedValue(games);
  const listPromotions = vi.spyOn(api, "listLoyaltyPromotions").mockResolvedValue([]);
  const listProcesses = vi.spyOn(api, "listLoyaltyProcesses").mockResolvedValue([]);
  const create = vi.spyOn(api, "createLoyaltyPromotion").mockResolvedValue(saved);
  const update = vi.spyOn(api, "updateLoyaltyPromotion").mockResolvedValue(saved);
  const createProcess = vi.spyOn(api, "createLoyaltyProcess").mockResolvedValue(customProcess);
  const updateProcess = vi.spyOn(api, "updateLoyaltyProcess").mockResolvedValue({ ...customProcess, active: false });
  return { api, listGames, listPromotions, listProcesses, create, update, createProcess, updateProcess };
}

async function openNewPromotion() {
  expect(await screen.findByText("Задания ещё не настроены")).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Новое задание" }));
}

function fillRequiredFields() {
  fireEvent.change(screen.getByLabelText("Название"), { target: { value: "За CS2" } });
  fireEvent.change(screen.getByLabelText("Начало задания"), { target: { value: startsInput } });
  fireEvent.change(screen.getByLabelText("Окончание задания"), { target: { value: endsInput } });
}

describe("Настройка заданий", () => {
  it("загружает пустой список и игры, создаёт CS2-задание на 1200 минут с наградой 100 ₽", async () => {
    const { api, listGames, listPromotions, create } = setup();
    render(<LoyaltyPromotionsSettings api={api} />);
    expect(screen.getByRole("status")).toHaveTextContent("Загружаем задания");
    expect(screen.getByRole("button", { name: "Новое задание" })).toBeDisabled();
    expect(await screen.findByText("Задания ещё не настроены")).toBeInTheDocument();
    expect(listPromotions).toHaveBeenCalledTimes(1);
    expect(listGames).toHaveBeenCalledTimes(1);

    fireEvent.click(screen.getByRole("button", { name: "Новое задание" }));
    expect(screen.getByRole("combobox", { name: "Условие" })).toHaveValue("game_time");
    expect(screen.getByLabelText("Игра")).toHaveValue("cs2");
    expect(screen.getByRole("checkbox", { name: "Активна" })).toBeChecked();
    expect(screen.getByRole("checkbox", { name: "Повторяемо" })).not.toBeChecked();

    fillRequiredFields();
    fireEvent.change(screen.getByLabelText("Порог, минут"), { target: { value: "1200" } });
    fireEvent.change(screen.getByLabelText("Сумма бонусов, ₽"), { target: { value: "100" } });
    fireEvent.click(screen.getByRole("checkbox", { name: "Повторяемо" }));
    fireEvent.click(screen.getByRole("button", { name: "Сохранить задание" }));

    expect(await screen.findByText("Задание сохранено")).toBeInTheDocument();
    expect(create).toHaveBeenCalledWith({
      title: "За CS2",
      starts_at: startsIso,
      ends_at: endsIso,
      condition: "game_time",
      game_key: "cs2",
      threshold: 1200,
      reward_cents: 10000,
      repeatable: true,
      active: true,
    });
    expect(screen.getByText("За CS2")).toBeInTheDocument();
    expect(screen.getByText(/Время в игре · CS2 · порог 1\s200 мин/)).toBeInTheDocument();
    expect(screen.getByText(/Бонус: 100,00 ₽ · Повторяемо · Активна/)).toBeInTheDocument();
  });

  it("отправляет game_key null для неигрового условия", async () => {
    const visits: BackendLoyaltyPromotion = {
      ...saved,
      id: "promo-visits",
      title: "За визиты",
      condition: "visits",
      game_key: null,
      threshold: 5,
      reward_cents: 5000,
      repeatable: false,
      active: true,
    };
    const { api, create } = setup();
    create.mockResolvedValueOnce(visits);
    render(<LoyaltyPromotionsSettings api={api} />);
    await openNewPromotion();
    fillRequiredFields();
    fireEvent.change(screen.getByLabelText("Название"), { target: { value: "За визиты" } });
    fireEvent.change(screen.getByRole("combobox", { name: "Условие" }), { target: { value: "visits" } });
    expect(screen.queryByLabelText("Игра")).not.toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("Порог, визитов"), { target: { value: "5" } });
    fireEvent.change(screen.getByLabelText("Сумма бонусов, ₽"), { target: { value: "50" } });
    fireEvent.click(screen.getByRole("button", { name: "Сохранить задание" }));

    expect(await screen.findByText("Задание сохранено")).toBeInTheDocument();
    expect(create).toHaveBeenCalledWith({
      title: "За визиты",
      starts_at: startsIso,
      ends_at: endsIso,
      condition: "visits",
      game_key: null,
      threshold: 5,
      reward_cents: 5000,
      repeatable: false,
      active: true,
    });
    expect(screen.getByText(/Визиты · порог 5 визитов/)).toBeInTheDocument();
  });

  it("редактирует существующее задание: префилл, update с её id и блокировка формы при сохранении", async () => {
    const updated: BackendLoyaltyPromotion = {
      ...existing,
      title: "Обновлённое задание",
      threshold: 50050,
      reward_cents: 10000,
      active: true,
    };
    let resolveUpdate!: (value: BackendLoyaltyPromotion) => void;
    const { api, listPromotions, update } = setup();
    listPromotions.mockResolvedValue([existing]);
    update.mockImplementationOnce(() => new Promise<BackendLoyaltyPromotion>((resolve) => { resolveUpdate = resolve; }));
    render(<LoyaltyPromotionsSettings api={api} />);

    expect(await screen.findByText("Старое задание")).toBeInTheDocument();
    expect(screen.getByText(/Расходы · порог 300,00 ₽/)).toBeInTheDocument();
    expect(screen.getByText(/Бонус: 12,34 ₽ · Разово · Остановлена/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Изменить" }));

    expect(screen.getByRole("heading", { name: "Изменение задания" })).toBeInTheDocument();
    expect(screen.getByLabelText("Название")).toHaveValue("Старое задание");
    expect(screen.getByLabelText("Начало задания")).toHaveValue(startsInput);
    expect(screen.getByLabelText("Окончание задания")).toHaveValue(endsInput);
    expect(screen.getByRole("combobox", { name: "Условие" })).toHaveValue("spend");
    expect(screen.queryByLabelText("Игра")).not.toBeInTheDocument();
    expect(screen.getByLabelText("Порог, ₽")).toHaveValue("300");
    expect(screen.getByLabelText("Сумма бонусов, ₽")).toHaveValue("12.34");
    expect(screen.getByRole("checkbox", { name: "Повторяемо" })).not.toBeChecked();
    expect(screen.getByRole("checkbox", { name: "Активна" })).not.toBeChecked();

    fireEvent.change(screen.getByLabelText("Название"), { target: { value: "Обновлённое задание" } });
    fireEvent.change(screen.getByLabelText("Порог, ₽"), { target: { value: "500.50" } });
    fireEvent.change(screen.getByLabelText("Сумма бонусов, ₽"), { target: { value: "100" } });
    fireEvent.click(screen.getByRole("checkbox", { name: "Активна" }));
    fireEvent.click(screen.getByRole("button", { name: "Сохранить задание" }));

    expect(await screen.findByRole("button", { name: "Сохраняем…" })).toBeDisabled();
    expect(screen.getByLabelText("Название")).toBeDisabled();
    expect(screen.getByLabelText("Порог, ₽")).toBeDisabled();
    expect(screen.getByRole("button", { name: "Отмена" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Изменить" })).toBeDisabled();
    expect(update).toHaveBeenCalledWith("promo-old", {
      title: "Обновлённое задание",
      starts_at: startsIso,
      ends_at: endsIso,
      condition: "spend",
      game_key: null,
      threshold: 50050,
      reward_cents: 10000,
      repeatable: false,
      active: true,
    });

    await act(async () => { resolveUpdate(updated); });
    expect(await screen.findByText("Задание сохранено")).toBeInTheDocument();
    expect(screen.queryByLabelText("Название")).not.toBeInTheDocument();
    expect(screen.getByText("Обновлённое задание")).toBeInTheDocument();
    expect(screen.queryByText("Старое задание")).not.toBeInTheDocument();
  });

  it("не сдвигает неизменённые границы с секундами и пересчитывает только изменённую дату", async () => {
    const precise: BackendLoyaltyPromotion = {
      ...existing,
      id: "promo-precise",
      title: "Точное задание",
      starts_at: "2026-12-22T10:00:45.123Z",
      ends_at: "2026-12-31T10:00:45.999Z",
      condition: "spend",
      game_key: null,
      threshold: 50000,
      reward_cents: 10000,
      repeatable: false,
      active: true,
    };
    const { api, listPromotions, update } = setup();
    listPromotions.mockResolvedValue([precise]);
    update.mockResolvedValue(precise);
    render(<LoyaltyPromotionsSettings api={api} />);

    expect(await screen.findByText("Точное задание")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Изменить" }));
    fireEvent.change(screen.getByLabelText("Название"), { target: { value: "Новое название" } });
    fireEvent.click(screen.getByRole("button", { name: "Сохранить задание" }));

    expect(await screen.findByText("Задание сохранено")).toBeInTheDocument();
    expect(update).toHaveBeenLastCalledWith("promo-precise", {
      title: "Новое название",
      starts_at: precise.starts_at,
      ends_at: precise.ends_at,
      condition: "spend",
      game_key: null,
      threshold: 50000,
      reward_cents: 10000,
      repeatable: false,
      active: true,
    });

    fireEvent.click(screen.getByRole("button", { name: "Изменить" }));
    const nextStart = "2026-12-23T09:15";
    fireEvent.change(screen.getByLabelText("Начало задания"), { target: { value: nextStart } });
    fireEvent.click(screen.getByRole("button", { name: "Сохранить задание" }));

    await waitFor(() => expect(update).toHaveBeenCalledTimes(2));
    expect(update).toHaveBeenLastCalledWith("promo-precise", expect.objectContaining({
      starts_at: new Date(nextStart).toISOString(),
      ends_at: precise.ends_at,
    }));
  });

  it("блокирует отправку при невалидных названии, сроках, пороге и сумме", async () => {
    const { api, create } = setup();
    render(<LoyaltyPromotionsSettings api={api} />);
    await openNewPromotion();

    expect(screen.getByRole("alert")).toHaveTextContent("Укажите название задания.");
    expect(screen.getByRole("button", { name: "Сохранить задание" })).toBeDisabled();
    fireEvent.click(screen.getByRole("button", { name: "Сохранить задание" }));
    expect(create).not.toHaveBeenCalled();

    fillRequiredFields();
    expect(screen.getByRole("alert")).toHaveTextContent("Укажите положительный целый порог.");
    expect(screen.getByRole("button", { name: "Сохранить задание" })).toBeDisabled();

    fireEvent.change(screen.getByLabelText("Порог, минут"), { target: { value: "0" } });
    expect(screen.getByRole("alert")).toHaveTextContent("Укажите положительный целый порог.");
    expect(screen.getByRole("button", { name: "Сохранить задание" })).toBeDisabled();

    fireEvent.change(screen.getByLabelText("Порог, минут"), { target: { value: "12.5" } });
    expect(screen.getByRole("alert")).toHaveTextContent("Укажите положительный целый порог.");
    expect(screen.getByRole("button", { name: "Сохранить задание" })).toBeDisabled();

    fireEvent.change(screen.getByLabelText("Порог, минут"), { target: { value: "90" } });
    fireEvent.change(screen.getByLabelText("Сумма бонусов, ₽"), { target: { value: "12,345" } });
    expect(screen.getByRole("alert")).toHaveTextContent("точностью до 0,01");
    expect(screen.getByRole("button", { name: "Сохранить задание" })).toBeDisabled();

    fireEvent.change(screen.getByLabelText("Сумма бонусов, ₽"), { target: { value: "100" } });
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("Окончание задания"), { target: { value: "2026-12-21T10:00" } });
    expect(screen.getByRole("alert")).toHaveTextContent("Начало задания должно быть раньше окончания.");
    expect(screen.getByRole("button", { name: "Сохранить задание" })).toBeDisabled();

    fireEvent.change(screen.getByLabelText("Окончание задания"), { target: { value: endsInput } });
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Сохранить задание" })).toBeEnabled();
    expect(create).not.toHaveBeenCalled();
    expect(screen.queryByText("Задание сохранено")).not.toBeInTheDocument();
  });

  it("показывает ошибку сервера без ложного успеха и позволяет сохранить после повтора", async () => {
    const { api, create } = setup();
    create.mockRejectedValueOnce(new ApiError(422, "Некорректный порог")).mockResolvedValueOnce(saved);
    render(<LoyaltyPromotionsSettings api={api} />);
    await openNewPromotion();
    fillRequiredFields();
    fireEvent.change(screen.getByLabelText("Порог, минут"), { target: { value: "1200" } });
    fireEvent.change(screen.getByLabelText("Сумма бонусов, ₽"), { target: { value: "100" } });
    fireEvent.click(screen.getByRole("button", { name: "Сохранить задание" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("Некорректный порог");
    expect(screen.queryByText("Задание сохранено")).not.toBeInTheDocument();
    expect(screen.getByLabelText("Название")).toHaveValue("За CS2");
    expect(create).toHaveBeenCalledTimes(1);

    fireEvent.click(screen.getByRole("button", { name: "Сохранить задание" }));
    expect(await screen.findByText("Задание сохранено")).toBeInTheDocument();
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    expect(create).toHaveBeenCalledTimes(2);
    expect(screen.getByText("За CS2")).toBeInTheDocument();
  });

  it("показывает отказ 403 при загрузке и загружает заново", async () => {
    const { api, listGames, listPromotions } = setup();
    listGames.mockRejectedValueOnce(new ApiError(403, "Forbidden"));
    render(<LoyaltyPromotionsSettings api={api} />);

    expect(await screen.findByRole("alert")).toHaveTextContent("Нет доступа к настройке заданий");
    expect(screen.getByRole("heading", { name: "Задания" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Новое задание" })).toBeDisabled();
    expect(screen.queryByText("Задания ещё не настроены")).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Загрузить заново" }));
    expect(await screen.findByText("Задания ещё не настроены")).toBeInTheDocument();
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Новое задание" })).toBeEnabled();
    expect(listGames).toHaveBeenCalledTimes(2);
    expect(listPromotions).toHaveBeenCalledTimes(2);
  });

  it("показывает свои процессы и блокирует повторное переключение во время запроса", async () => {
    const { api, listProcesses, updateProcess } = setup();
    listProcesses.mockResolvedValue([customProcess]);
    let resolveUpdate!: (value: BackendLoyaltyProcess) => void;
    updateProcess.mockImplementationOnce(() => new Promise<BackendLoyaltyProcess>((resolve) => { resolveUpdate = resolve; }));
    render(<LoyaltyPromotionsSettings api={api} />);

    expect(await screen.findByText(/pubg.exe · Включён/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Отключить" })).toBeEnabled();
    fireEvent.click(screen.getByRole("button", { name: "Отключить" }));

    expect(updateProcess).toHaveBeenCalledWith("proc-1", { active: false });
    expect(screen.getByRole("button", { name: "Обновляем…" })).toBeDisabled();
    await act(async () => { resolveUpdate({ ...customProcess, active: false }); });
    expect(await screen.findByText(/pubg.exe · Отключён/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Включить" })).toBeEnabled();
  });

  it("добавляет свой процесс, очищает форму и сразу предлагает его в условии «Время в игре»", async () => {
    const { api, createProcess } = setup();
    render(<LoyaltyPromotionsSettings api={api} />);
    expect(await screen.findByText("Свои процессы пока не добавлены")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Добавить процесс" }));
    expect(screen.getByRole("alert")).toHaveTextContent("Укажите название и процесс Windows.");
    expect(createProcess).not.toHaveBeenCalled();

    fireEvent.change(screen.getByLabelText("Название процесса"), { target: { value: "PUBG" } });
    fireEvent.change(screen.getByLabelText("Процесс Windows"), { target: { value: "pubg.exe" } });
    fireEvent.click(screen.getByRole("button", { name: "Добавить процесс" }));

    expect(await screen.findByText(/pubg.exe · Включён/)).toBeInTheDocument();
    expect(createProcess).toHaveBeenCalledWith({ title: "PUBG", process_name: "pubg.exe" });
    expect(screen.getByLabelText("Название процесса")).toHaveValue("");
    expect(screen.getByLabelText("Процесс Windows")).toHaveValue("");
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Новое задание" }));
    expect(screen.getByRole("combobox", { name: "Игра" })).toHaveTextContent("PUBG");
  });

  it("ошибка 503 процессов не скрывает задания, их редактор и восстанавливается по своему повтору", async () => {
    const { api, listPromotions, listGames, listProcesses } = setup();
    listPromotions.mockResolvedValue([saved]);
    listGames.mockResolvedValue([...games, { key: customProcess.key, title: customProcess.title }]);
    listProcesses
      .mockRejectedValueOnce(new ApiError(503, "Сбой списка процессов"))
      .mockResolvedValue([customProcess]);
    render(<LoyaltyPromotionsSettings api={api} />);

    expect(await screen.findByText("За CS2")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Новое задание" })).toBeEnabled();
    const region = screen.getByRole("region", { name: "Свои процессы" });
    expect(within(region).getByRole("alert")).toHaveTextContent("Сбой списка процессов");
    expect(within(region).queryByText("Свои процессы пока не добавлены")).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Изменить" }));
    expect(screen.getByRole("heading", { name: "Изменение задания" })).toBeInTheDocument();
    fireEvent.click(within(region).getByRole("button", { name: "Загрузить заново" }));

    expect(await within(region).findByText(/pubg.exe · Включён/)).toBeInTheDocument();
    expect(within(region).queryByRole("alert")).not.toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Изменение задания" })).toBeInTheDocument();
    expect(screen.getByLabelText("Название")).toHaveValue("За CS2");
    expect(listProcesses).toHaveBeenCalledTimes(2);
  });

  it("показывает отказ 403 загрузки процессов в своём блоке, не блокируя задания", async () => {
    const { api, listPromotions, listProcesses } = setup();
    listPromotions.mockResolvedValue([saved]);
    listProcesses.mockRejectedValueOnce(new ApiError(403, "Forbidden"));
    render(<LoyaltyPromotionsSettings api={api} />);

    expect(await screen.findByText("За CS2")).toBeInTheDocument();
    const region = screen.getByRole("region", { name: "Свои процессы" });
    expect(await within(region).findByRole("alert")).toHaveTextContent("Нет доступа к настройке заданий");
    expect(screen.getByRole("button", { name: "Новое задание" })).toBeEnabled();
    fireEvent.click(within(region).getByRole("button", { name: "Загрузить заново" }));
    expect(await within(region).findByText("Свои процессы пока не добавлены")).toBeInTheDocument();
  });

  it("показывает ошибку добавления процесса без ложного успеха", async () => {
    const { api, createProcess } = setup();
    createProcess.mockRejectedValueOnce(new ApiError(409, "Процесс уже добавлен"));
    render(<LoyaltyPromotionsSettings api={api} />);
    expect(await screen.findByText("Свои процессы пока не добавлены")).toBeInTheDocument();

    fireEvent.change(screen.getByLabelText("Название процесса"), { target: { value: "PUBG" } });
    fireEvent.change(screen.getByLabelText("Процесс Windows"), { target: { value: "pubg.exe" } });
    fireEvent.click(screen.getByRole("button", { name: "Добавить процесс" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("Процесс уже добавлен");
    expect(screen.queryByText(/pubg.exe · Включён/)).not.toBeInTheDocument();
    expect(screen.getByLabelText("Название процесса")).toHaveValue("PUBG");
  });

  it("сохраняет процесс, созданный до загрузки заданий, в списке игр при устаревшем /loyalty/games", async () => {
    let resolvePromotions!: (value: BackendLoyaltyPromotion[]) => void;
    const { api, listPromotions, listGames } = setup();
    listPromotions.mockImplementationOnce(() => new Promise<BackendLoyaltyPromotion[]>((resolve) => {
      resolvePromotions = resolve;
    }));
    listGames.mockResolvedValue(games);
    render(<LoyaltyPromotionsSettings api={api} />);

    expect(await screen.findByText("Свои процессы пока не добавлены")).toBeInTheDocument();
    expect(screen.getByRole("status")).toHaveTextContent("Загружаем задания");
    fireEvent.change(screen.getByLabelText("Название процесса"), { target: { value: "PUBG" } });
    fireEvent.change(screen.getByLabelText("Процесс Windows"), { target: { value: "pubg.exe" } });
    fireEvent.click(screen.getByRole("button", { name: "Добавить процесс" }));
    expect(await screen.findByText(/pubg.exe · Включён/)).toBeInTheDocument();

    await act(async () => { resolvePromotions([]); });
    expect(await screen.findByText("Задания ещё не настроены")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Новое задание" }));
    const gameSelect = screen.getByRole("combobox", { name: "Игра" });
    expect(within(gameSelect).getAllByRole("option", { name: "PUBG" })).toHaveLength(1);
    expect(within(gameSelect).getByRole("option", { name: "PUBG" })).toHaveValue(customProcess.key);
    fireEvent.change(gameSelect, { target: { value: customProcess.key } });
    expect(gameSelect).toHaveValue(customProcess.key);
  });
});
