import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ApiError, GameClubApi } from "../../api";
import type { BackendLoyaltyProcess, BackendLoyaltyPromotion } from "../../api";
import { LoyaltyPromotionsSettings } from "./LoyaltyPromotionsSettings";

const startsInput = "2026-12-22T10:00";
const endsInput = "2026-12-31T10:00";
const startsIso = new Date(startsInput).toISOString();
const endsIso = new Date(endsInput).toISOString();

const knownGames = [{ key: "cs2", title: "CS2" }];

const customProcess: BackendLoyaltyProcess = {
  id: "proc-pubg",
  key: "custom-pubg-key",
  title: "PUBG",
  process_name: "pubg.exe",
  active: true,
  created_at: "2026-12-22T09:00:00Z",
  updated_at: "2026-12-22T09:00:00Z",
};

const dotaProcess: BackendLoyaltyProcess = {
  id: "proc-dota",
  key: "custom-dota-key",
  title: "Dota 2",
  process_name: "dota2.exe",
  active: false,
  created_at: "2026-12-22T09:00:00Z",
  updated_at: "2026-12-22T09:00:00Z",
};

const customPromotion: BackendLoyaltyPromotion = {
  id: "promo-pubg",
  title: "За PUBG",
  starts_at: startsIso,
  ends_at: endsIso,
  condition: "game_time",
  game_key: customProcess.key,
  threshold: 60,
  reward_cents: 5000,
  repeatable: false,
  active: true,
  created_at: "2026-12-22T09:00:00Z",
  updated_at: "2026-12-22T09:00:00Z",
};

function setup() {
  const listPromotions = vi.spyOn(GameClubApi.prototype, "listLoyaltyPromotions").mockResolvedValue([]);
  const listGames = vi.spyOn(GameClubApi.prototype, "listLoyaltyGames").mockResolvedValue(knownGames);
  const listProcesses = vi.spyOn(GameClubApi.prototype, "listLoyaltyProcesses").mockResolvedValue([]);
  const createProcess = vi.spyOn(GameClubApi.prototype, "createLoyaltyProcess").mockResolvedValue(customProcess);
  const updateProcess = vi.spyOn(GameClubApi.prototype, "updateLoyaltyProcess")
    .mockResolvedValue({ ...customProcess, active: false });
  const createPromotion = vi.spyOn(GameClubApi.prototype, "createLoyaltyPromotion").mockResolvedValue(customPromotion);
  const updatePromotion = vi.spyOn(GameClubApi.prototype, "updateLoyaltyPromotion")
    .mockResolvedValue({ ...customPromotion, title: "За PUBG (обновлено)" });
  return { listPromotions, listGames, listProcesses, createProcess, updateProcess, createPromotion, updatePromotion };
}

function processSection() {
  return within(screen.getByRole("region", { name: "Свои процессы" }));
}

function fillProcessForm(title: string, processName: string) {
  const section = processSection();
  fireEvent.change(section.getByLabelText("Название процесса"), { target: { value: title } });
  fireEvent.change(section.getByLabelText("Процесс Windows"), { target: { value: processName } });
}

function submitProcessForm() {
  fireEvent.click(processSection().getByRole("button", { name: "Добавить процесс" }));
}

function processRow(processName: string) {
  const row = processSection().getByText(new RegExp(processName)).closest("li");
  expect(row).not.toBeNull();
  return within(row!);
}

function fillPromotionForm() {
  fireEvent.change(screen.getByLabelText("Название"), { target: { value: "За PUBG" } });
  fireEvent.change(screen.getByLabelText("Начало задания"), { target: { value: startsInput } });
  fireEvent.change(screen.getByLabelText("Окончание задания"), { target: { value: endsInput } });
  fireEvent.change(screen.getByLabelText("Порог, минут"), { target: { value: "60" } });
  fireEvent.change(screen.getByLabelText("Сумма бонусов, ₽"), { target: { value: "50" } });
}

describe("Регрессии блока «Свои процессы» (TASK-95)", () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("не создаёт процесс при пустых и пробельных полях формы", async () => {
    `
    Проверяет, что пустое название, пустое имя процесса Windows и одни пробелы
    блокируют отправку, показывают понятное сообщение и не очищают введённые данные.
    `;
    const { createProcess } = setup();
    render(<LoyaltyPromotionsSettings api={new GameClubApi("/api/v1")} />);
    expect(await screen.findByText("Свои процессы пока не добавлены")).toBeInTheDocument();

    for (const [title, processName] of [
      ["", ""],
      ["   ", "pubg.exe"],
      ["PUBG", "   "],
      ["  ", "  "],
    ]) {
      fillProcessForm(title, processName);
      submitProcessForm();

      expect(processSection().getByRole("alert")).toHaveTextContent("Укажите название и процесс Windows.");
      expect(createProcess).not.toHaveBeenCalled();
      expect(processSection().getByLabelText("Название процесса")).toHaveValue(title);
      expect(processSection().getByLabelText("Процесс Windows")).toHaveValue(processName);
      expect(processSection().getByRole("button", { name: "Добавить процесс" })).toBeEnabled();
    }
  });

  it("обрезает пробелы и отправляет имя процесса без .exe без дополнительной валидации", async () => {
    `
    Проверяет фактическую валидацию формы: значение полей обрезается,
    имя процесса без расширения .exe принимается и передаётся в API как есть.
    `;
    const { createProcess } = setup();
    createProcess.mockResolvedValueOnce({ ...customProcess, process_name: "pubg" });
    render(<LoyaltyPromotionsSettings api={new GameClubApi("/api/v1")} />);
    expect(await screen.findByText("Свои процессы пока не добавлены")).toBeInTheDocument();

    fillProcessForm("  PUBG  ", "  pubg  ");
    submitProcessForm();

    expect(await screen.findByText(/pubg · Включён/)).toBeInTheDocument();
    expect(createProcess).toHaveBeenCalledWith({ title: "PUBG", process_name: "pubg" });
    expect(processSection().queryByRole("alert")).not.toBeInTheDocument();
  });

  it.each([
    { status: 400, message: "Некорректное имя процесса", expected: "Некорректное имя процесса" },
    { status: 409, message: "Процесс уже добавлен", expected: "Процесс уже добавлен" },
    { status: 403, message: "Forbidden", expected: "Нет доступа к настройке заданий" },
  ])("показывает ошибку $status при добавлении и сохраняет работоспособность формы", async ({ status, message, expected }) => {
    `
    Проверяет, что отказ API при добавлении отображается в role="alert",
    не добавляет строку в список, сохраняет введённые поля и позволяет повторить отправку.
    `;
    const { createProcess } = setup();
    createProcess.mockRejectedValueOnce(new ApiError(status, message));
    render(<LoyaltyPromotionsSettings api={new GameClubApi("/api/v1")} />);
    expect(await screen.findByText("Свои процессы пока не добавлены")).toBeInTheDocument();

    fillProcessForm("PUBG", "pubg.exe");
    submitProcessForm();

    expect(await processSection().findByRole("alert")).toHaveTextContent(expected);
    expect(screen.getByText("Свои процессы пока не добавлены")).toBeInTheDocument();
    expect(processSection().getByLabelText("Название процесса")).toHaveValue("PUBG");
    expect(processSection().getByLabelText("Процесс Windows")).toHaveValue("pubg.exe");
    expect(processSection().getByRole("button", { name: "Добавить процесс" })).toBeEnabled();
    expect(createProcess).toHaveBeenCalledTimes(1);

    submitProcessForm();
    expect(await screen.findByText(/pubg.exe · Включён/)).toBeInTheDocument();
    expect(processSection().queryByRole("alert")).not.toBeInTheDocument();
    expect(processSection().getByLabelText("Название процесса")).toHaveValue("");
    expect(processSection().getByLabelText("Процесс Windows")).toHaveValue("");
    expect(createProcess).toHaveBeenCalledTimes(2);
  });

  it("блокирует повторную отправку во время запроса и не создаёт дубликат", async () => {
    `
    Проверяет, что пока добавление процесса в запросе, форма и переключатели
    заблокированы, а повторная отправка не вызывает второй запрос на создание.
    `;
    const { listProcesses, createProcess } = setup();
    listProcesses.mockResolvedValue([customProcess]);
    let resolveCreate!: (value: BackendLoyaltyProcess) => void;
    createProcess.mockImplementationOnce(() => new Promise<BackendLoyaltyProcess>((resolve) => {
      resolveCreate = resolve;
    }));
    render(<LoyaltyPromotionsSettings api={new GameClubApi("/api/v1")} />);
    expect(await screen.findByText(/pubg.exe · Включён/)).toBeInTheDocument();

    fillProcessForm("Dota 2", "dota2.exe");
    const form = processSection().getByRole("button", { name: "Добавить процесс" }).closest("form");
    expect(form).not.toBeNull();
    fireEvent.submit(form!);

    expect(await processSection().findByRole("button", { name: "Добавляем…" })).toBeDisabled();
    expect(processSection().getByLabelText("Название процесса")).toBeDisabled();
    expect(processSection().getByLabelText("Процесс Windows")).toBeDisabled();
    expect(screen.getByRole("button", { name: "Отключить" })).toBeDisabled();

    fireEvent.submit(form!);
    fireEvent.click(processSection().getByRole("button", { name: "Добавляем…" }));
    expect(createProcess).toHaveBeenCalledTimes(1);

    await act(async () => { resolveCreate(dotaProcess); });
    expect(await screen.findByText(/dota2.exe · Отключён/)).toBeInTheDocument();
    expect(createProcess).toHaveBeenCalledTimes(1);
    expect(processSection().getByRole("button", { name: "Добавить процесс" })).toBeEnabled();
  });

  it("переключает active точным payload и обновляет статус только выбранной строки", async () => {
    `
    Проверяет, что отключение и повторное включение процесса отправляет
    { active } с его id, меняет статус и подпись кнопки, не затрагивая другие строки.
    `;
    const { listProcesses, updateProcess } = setup();
    listProcesses.mockResolvedValue([customProcess, dotaProcess]);
    updateProcess
      .mockResolvedValueOnce({ ...customProcess, active: false })
      .mockResolvedValueOnce(customProcess);
    render(<LoyaltyPromotionsSettings api={new GameClubApi("/api/v1")} />);
    expect(await screen.findByText(/pubg.exe · Включён/)).toBeInTheDocument();
    expect(screen.getByText(/dota2.exe · Отключён/)).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Отключить" }));
    expect(updateProcess).toHaveBeenCalledWith("proc-pubg", { active: false });
    expect(screen.getByRole("button", { name: "Обновляем…" })).toBeDisabled();
    expect(processSection().getByRole("button", { name: "Добавить процесс" })).toBeDisabled();

    expect(await screen.findByText(/pubg.exe · Отключён/)).toBeInTheDocument();
    expect(processRow("pubg.exe").getByRole("button", { name: "Включить" })).toBeEnabled();
    expect(screen.getByText(/dota2.exe · Отключён/)).toBeInTheDocument();

    fireEvent.click(processRow("pubg.exe").getByRole("button", { name: "Включить" }));
    expect(updateProcess).toHaveBeenLastCalledWith("proc-pubg", { active: true });
    expect(await screen.findByText(/pubg.exe · Включён/)).toBeInTheDocument();
    expect(updateProcess).toHaveBeenCalledTimes(2);
  });

  it.each([
    { status: 403, message: "Forbidden", expected: "Нет доступа к настройке заданий" },
    { status: 500, message: "Сбой обновления процесса", expected: "Сбой обновления процесса" },
  ])("показывает ошибку $status при переключении и сохраняет прежний статус", async ({ status, message, expected }) => {
    `
    Проверяет, что отказ API при смене active показывает понятную ошибку,
    не меняет статус строки, разблокирует кнопку и позволяет повторить переключение.
    `;
    const { listProcesses, updateProcess } = setup();
    listProcesses.mockResolvedValue([customProcess]);
    updateProcess
      .mockRejectedValueOnce(new ApiError(status, message))
      .mockResolvedValueOnce({ ...customProcess, active: false });
    render(<LoyaltyPromotionsSettings api={new GameClubApi("/api/v1")} />);
    expect(await screen.findByText(/pubg.exe · Включён/)).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Отключить" }));
    expect(await processSection().findByRole("alert")).toHaveTextContent(expected);
    expect(screen.getByText(/pubg.exe · Включён/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Отключить" })).toBeEnabled();
    expect(processSection().getByRole("button", { name: "Добавить процесс" })).toBeEnabled();

    fireEvent.click(screen.getByRole("button", { name: "Отключить" }));
    expect(await screen.findByText(/pubg.exe · Отключён/)).toBeInTheDocument();
    expect(processSection().queryByRole("alert")).not.toBeInTheDocument();
    expect(updateProcess).toHaveBeenCalledTimes(2);
  });

  it("добавляет новый процесс в select игры и позволяет выбрать его при создании задания", async () => {
    `
    Проверяет сквозной сценарий: созданный свой процесс сразу появляется
    в условии «Время в игре» и отправляется как game_key нового задания.
    `;
    const { createPromotion } = setup();
    render(<LoyaltyPromotionsSettings api={new GameClubApi("/api/v1")} />);
    expect(await screen.findByText("Свои процессы пока не добавлены")).toBeInTheDocument();

    fillProcessForm("PUBG", "pubg.exe");
    submitProcessForm();
    expect(await screen.findByText(/pubg.exe · Включён/)).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Новое задание" }));
    const gameSelect = screen.getByRole("combobox", { name: "Игра" });
    expect(within(gameSelect).getByRole("option", { name: "PUBG" })).toHaveValue(customProcess.key);
    fireEvent.change(gameSelect, { target: { value: customProcess.key } });
    fillPromotionForm();
    fireEvent.click(screen.getByRole("button", { name: "Сохранить задание" }));

    expect(await screen.findByText("Задание сохранено")).toBeInTheDocument();
    expect(createPromotion).toHaveBeenCalledWith({
      title: "За PUBG",
      starts_at: startsIso,
      ends_at: endsIso,
      condition: "game_time",
      game_key: customProcess.key,
      threshold: 60,
      reward_cents: 5000,
      repeatable: false,
      active: true,
    });
    expect(screen.getByText(/Время в игре · PUBG · порог 60 мин/)).toBeInTheDocument();
  });

  it("оставляет отключённый процесс в списке и в выборе игры существующего задания", async () => {
    `
    Проверяет, что отключение своего процесса не удаляет его из списка,
    из выбора игры и не ломает отображение и редактирование существующего задания.
    `;
    const { listPromotions, listGames, listProcesses } = setup();
    listProcesses.mockResolvedValue([customProcess]);
    listPromotions.mockResolvedValue([customPromotion]);
    listGames.mockResolvedValue([...knownGames, { key: customProcess.key, title: customProcess.title }]);
    render(<LoyaltyPromotionsSettings api={new GameClubApi("/api/v1")} />);
    expect(await screen.findByText(/Время в игре · PUBG · порог 60 мин/)).toBeInTheDocument();
    expect(await screen.findByText(/pubg.exe · Включён/)).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Отключить" }));
    expect(await screen.findByText(/pubg.exe · Отключён/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Включить" })).toBeEnabled();
    expect(screen.getByText(/Время в игре · PUBG · порог 60 мин/)).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Изменить" }));
    expect(screen.getByRole("combobox", { name: "Игра" })).toHaveValue(customProcess.key);
    fireEvent.click(screen.getByRole("button", { name: "Отмена" }));

    fireEvent.click(screen.getByRole("button", { name: "Новое задание" }));
    expect(within(screen.getByRole("combobox", { name: "Игра" }))
      .getByRole("option", { name: "PUBG" })).toBeInTheDocument();
  });

  it.each([
    {
      name: "listLoyaltyPromotions",
      expected: "Сбой списка заданий",
      fail: (spies: ReturnType<typeof setup>) => spies.listPromotions.mockRejectedValueOnce(new ApiError(500, "Сбой списка заданий")),
    },
    {
      name: "listLoyaltyGames",
      expected: "Нет доступа к настройке заданий",
      fail: (spies: ReturnType<typeof setup>) => spies.listGames.mockRejectedValueOnce(new ApiError(403, "Forbidden")),
    },
  ])("показывает ошибку основной загрузки при падении $name и повторяет только задания и игры", async ({ expected, fail }) => {
    `
    Проверяет, что отказ загрузки заданий или игр показывает общую ошибку
    с повтором, скрывает блок своих процессов и не перезапрашивает процессы.
    `;
    const spies = setup();
    fail(spies);
    spies.listPromotions.mockResolvedValue([customPromotion]);
    spies.listGames.mockResolvedValue([...knownGames, { key: customProcess.key, title: customProcess.title }]);
    spies.listProcesses.mockResolvedValue([customProcess]);
    render(<LoyaltyPromotionsSettings api={new GameClubApi("/api/v1")} />);

    expect(await screen.findByRole("alert")).toHaveTextContent(expected);
    expect(screen.getByRole("button", { name: "Новое задание" })).toBeDisabled();
    expect(screen.queryByRole("region", { name: "Свои процессы" })).not.toBeInTheDocument();
    await waitFor(() => expect(spies.listProcesses).toHaveBeenCalledTimes(1));

    fireEvent.click(screen.getByRole("button", { name: "Загрузить заново" }));
    expect(await screen.findByText(/pubg.exe · Включён/)).toBeInTheDocument();
    expect(screen.getByText(/Время в игре · PUBG · порог 60 мин/)).toBeInTheDocument();
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Новое задание" })).toBeEnabled();
    expect(spies.listPromotions).toHaveBeenCalledTimes(2);
    expect(spies.listGames).toHaveBeenCalledTimes(2);
    expect(spies.listProcesses).toHaveBeenCalledTimes(1);
  });

  it.each([
    { status: 503, message: "Сбой списка процессов", expected: "Сбой списка процессов" },
    { status: 403, message: "Forbidden", expected: "Нет доступа к настройке заданий" },
  ])("показывает ошибку $status в блоке своих процессов без скрытия заданий и повторяет только процессы", async ({ status, message, expected }) => {
    `
    Проверяет, что отказ загрузки своих процессов не ломает задания и игры,
    показывается в своём блоке и восстанавливается собственным повтором без перезапроса заданий.
    `;
    const spies = setup();
    spies.listPromotions.mockResolvedValue([customPromotion]);
    spies.listGames.mockResolvedValue([...knownGames, { key: customProcess.key, title: customProcess.title }]);
    spies.listProcesses
      .mockRejectedValueOnce(new ApiError(status, message))
      .mockResolvedValue([customProcess]);
    render(<LoyaltyPromotionsSettings api={new GameClubApi("/api/v1")} />);

    expect(await screen.findByText(/Время в игре · PUBG · порог 60 мин/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Новое задание" })).toBeEnabled();
    expect(await processSection().findByRole("alert")).toHaveTextContent(expected);
    expect(processSection().queryByText("Свои процессы пока не добавлены")).not.toBeInTheDocument();
    expect(processSection().queryByLabelText("Название процесса")).not.toBeInTheDocument();

    fireEvent.click(processSection().getByRole("button", { name: "Загрузить заново" }));
    expect(await processSection().findByText(/pubg.exe · Включён/)).toBeInTheDocument();
    expect(processSection().queryByRole("alert")).not.toBeInTheDocument();
    expect(screen.getByText(/Время в игре · PUBG · порог 60 мин/)).toBeInTheDocument();
    expect(spies.listProcesses).toHaveBeenCalledTimes(2);
    expect(spies.listPromotions).toHaveBeenCalledTimes(1);
    expect(spies.listGames).toHaveBeenCalledTimes(1);
  });

  it("сохраняет редактор существующего задания при ошибке 503 процессов и её повторе", async () => {
    `
    Проверяет, что при недоступности списка своих процессов существующее задание
    остаётся доступным для редактирования, повтор процессов не сбрасывает черновик
    и изменённое задание успешно сохраняется.
    `;
    const spies = setup();
    spies.listPromotions.mockResolvedValue([customPromotion]);
    spies.listGames.mockResolvedValue([...knownGames, { key: customProcess.key, title: customProcess.title }]);
    spies.listProcesses
      .mockRejectedValueOnce(new ApiError(503, "Сбой списка процессов"))
      .mockResolvedValue([customProcess]);
    render(<LoyaltyPromotionsSettings api={new GameClubApi("/api/v1")} />);

    expect(await screen.findByText("За PUBG")).toBeInTheDocument();
    expect(await processSection().findByRole("alert")).toHaveTextContent("Сбой списка процессов");
    fireEvent.click(screen.getByRole("button", { name: "Изменить" }));
    fireEvent.change(screen.getByLabelText("Название"), { target: { value: "За PUBG (обновлено)" } });

    fireEvent.click(processSection().getByRole("button", { name: "Загрузить заново" }));
    expect(await processSection().findByText(/pubg.exe · Включён/)).toBeInTheDocument();
    expect(processSection().queryByRole("alert")).not.toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Изменение задания" })).toBeInTheDocument();
    expect(screen.getByLabelText("Название")).toHaveValue("За PUBG (обновлено)");

    fireEvent.click(screen.getByRole("button", { name: "Сохранить задание" }));
    expect(await screen.findByText("Задание сохранено")).toBeInTheDocument();
    expect(spies.updatePromotion).toHaveBeenCalledWith("promo-pubg", {
      title: "За PUBG (обновлено)",
      starts_at: startsIso,
      ends_at: endsIso,
      condition: "game_time",
      game_key: customProcess.key,
      threshold: 60,
      reward_cents: 5000,
      repeatable: false,
      active: true,
    });
    expect(spies.listPromotions).toHaveBeenCalledTimes(1);
    expect(spies.listProcesses).toHaveBeenCalledTimes(2);
  });
});
