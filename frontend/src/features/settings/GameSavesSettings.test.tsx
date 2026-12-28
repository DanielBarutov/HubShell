import { act, fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { ApiError, GameClubApi } from "../../api";
import type { BackendGameSavesSettings } from "../../api";
import { GameSavesSettings } from "./GameSavesSettings";

const settings: BackendGameSavesSettings = {
  enabled: true,
  smb_folder: "GTA6",
  local_path: "C:\\Games\\GTA6\\saves",
  process_names: ["GTA6.exe", "vodka-launcher.exe"],
  revision: 3,
  updated_at: "2026-12-28T10:00:00Z",
};

function setup() {
  const api = new GameClubApi("/api/v1");
  const get = vi.spyOn(api, "getGameSavesSettings").mockResolvedValue(settings);
  const update = vi.spyOn(api, "updateGameSavesSettings").mockImplementation(async (payload) => ({
    ...payload,
    revision: settings.revision + 1,
    updated_at: "2026-12-28T11:00:00Z",
  }));
  return { api, get, update };
}

describe("Настройки игровых сохранений", () => {
  it("загружает и показывает настройки", async () => {
    const { api, get } = setup();
    render(<GameSavesSettings api={api} />);

    expect(screen.getByRole("status")).toHaveTextContent("Загружаем настройки");
    expect(await screen.findByLabelText("Папка игры на SMB")).toHaveValue("GTA6");
    expect(get).toHaveBeenCalledTimes(1);
    expect(screen.getByRole("checkbox", { name: "Включить перенос сохранений" })).toBeChecked();
    expect(screen.getByLabelText("Локальный путь сохранений")).toHaveValue("C:\\Games\\GTA6\\saves");
    expect(screen.getByLabelText("Процессы игры и лаунчера")).toHaveValue("GTA6.exe\nvodka-launcher.exe");
  });

  it("отправляет обрезанные поля и разбирает процессы по строкам", async () => {
    const { api, update } = setup();
    render(<GameSavesSettings api={api} />);
    await screen.findByLabelText("Папка игры на SMB");

    fireEvent.click(screen.getByRole("checkbox", { name: "Включить перенос сохранений" }));
    fireEvent.change(screen.getByLabelText("Папка игры на SMB"), { target: { value: "  GTA6-new  " } });
    fireEvent.change(screen.getByLabelText("Локальный путь сохранений"), { target: { value: " C:\\Games\\GTA6\\saves-new " } });
    fireEvent.change(screen.getByLabelText("Процессы игры и лаунчера"), {
      target: { value: "  GTA6.exe  \n\n   \n\tvodka-launcher.exe\t" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Сохранить настройки" }));

    expect(await screen.findByText("Настройки сохранены")).toBeInTheDocument();
    expect(update).toHaveBeenCalledWith({
      ...settings,
      enabled: false,
      smb_folder: "GTA6-new",
      local_path: "C:\\Games\\GTA6\\saves-new",
      process_names: ["GTA6.exe", "vodka-launcher.exe"],
    });
    expect(screen.getByLabelText("Процессы игры и лаунчера")).toHaveValue("GTA6.exe\nvodka-launcher.exe");
  });

  it("показывает отдельный отказ 403 при загрузке и сохранении", async () => {
    const { api, get, update } = setup();
    get.mockRejectedValueOnce(new ApiError(403, "Forbidden"));
    render(<GameSavesSettings api={api} />);

    expect(await screen.findByRole("alert")).toHaveTextContent("Нет доступа к настройкам игровых сохранений");
    expect(screen.queryByLabelText("Папка игры на SMB")).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Загрузить заново" }));
    await screen.findByLabelText("Папка игры на SMB");
    expect(get).toHaveBeenCalledTimes(2);

    update.mockRejectedValueOnce(new ApiError(403, "Forbidden"));
    fireEvent.click(screen.getByRole("button", { name: "Сохранить настройки" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Нет доступа к настройкам игровых сохранений");
    expect(screen.queryByText("Настройки сохранены")).not.toBeInTheDocument();
  });

  it("показывает текст ошибки валидации без ложного успеха", async () => {
    const { api, update } = setup();
    update.mockRejectedValueOnce(new ApiError(422, "Путь не должен быть корнем диска"));
    render(<GameSavesSettings api={api} />);
    await screen.findByLabelText("Папка игры на SMB");

    fireEvent.change(screen.getByLabelText("Локальный путь сохранений"), { target: { value: "C:\\" } });
    fireEvent.click(screen.getByRole("button", { name: "Сохранить настройки" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("Путь не должен быть корнем диска");
    expect(screen.queryByText("Настройки сохранены")).not.toBeInTheDocument();
    expect(screen.getByLabelText("Локальный путь сохранений")).toHaveValue("C:\\");
  });

  it("блокирует форму во время сохранения", async () => {
    const { api, update } = setup();
    let resolveUpdate!: (value: BackendGameSavesSettings) => void;
    update.mockImplementationOnce(() => new Promise<BackendGameSavesSettings>((resolve) => { resolveUpdate = resolve; }));
    render(<GameSavesSettings api={api} />);
    await screen.findByLabelText("Папка игры на SMB");

    fireEvent.click(screen.getByRole("button", { name: "Сохранить настройки" }));
    expect(await screen.findByRole("button", { name: "Сохраняем…" })).toBeDisabled();
    expect(screen.getByRole("checkbox", { name: "Включить перенос сохранений" })).toBeDisabled();
    expect(screen.getByLabelText("Папка игры на SMB")).toBeDisabled();
    expect(screen.getByLabelText("Локальный путь сохранений")).toBeDisabled();
    expect(screen.getByLabelText("Процессы игры и лаунчера")).toBeDisabled();

    await act(async () => {
      resolveUpdate({ ...settings, revision: 4 });
    });
    expect(await screen.findByText("Настройки сохранены")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Сохранить настройки" })).toBeEnabled();
  });

  it("отправляет пустой список процессов, когда заполнены только пустые строки", async () => {
    `
    Проверяет, что пустые строки, пробелы и табуляции в списке процессов
    отбрасываются: на сервер уходит [], а форма показывает ответ сервера.
    `
    const { api, update } = setup();
    render(<GameSavesSettings api={api} />);
    await screen.findByLabelText("Папка игры на SMB");

    fireEvent.change(screen.getByLabelText("Процессы игры и лаунчера"), {
      target: { value: "\n   \n\t\n  " },
    });
    fireEvent.click(screen.getByRole("button", { name: "Сохранить настройки" }));

    expect(await screen.findByText("Настройки сохранены")).toBeInTheDocument();
    expect(update).toHaveBeenCalledWith({ ...settings, process_names: [] });
    expect(screen.getByLabelText("Процессы игры и лаунчера")).toHaveValue("");
  });

  it("не теряет введённые значения при ошибке 400 и позволяет повторить сохранение", async () => {
    `
    Проверяет, что отказ сервера при сохранении показывает его текст,
    сохраняет все введённые значения в форме и не мешает повторной попытке.
    `
    const { api, update } = setup();
    update.mockRejectedValueOnce(new ApiError(400, "Некорректный SMB-путь"));
    render(<GameSavesSettings api={api} />);
    await screen.findByLabelText("Папка игры на SMB");

    fireEvent.change(screen.getByLabelText("Папка игры на SMB"), { target: { value: "  GTA6-new  " } });
    fireEvent.change(screen.getByLabelText("Локальный путь сохранений"), { target: { value: " C:\\Saves\\new " } });
    fireEvent.change(screen.getByLabelText("Процессы игры и лаунчера"), { target: { value: "  GTA6.exe  \n  \n Launcher.exe " } });
    fireEvent.click(screen.getByRole("button", { name: "Сохранить настройки" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("Некорректный SMB-путь");
    expect(screen.queryByText("Настройки сохранены")).not.toBeInTheDocument();
    expect(screen.getByLabelText("Папка игры на SMB")).toHaveValue("  GTA6-new  ");
    expect(screen.getByLabelText("Локальный путь сохранений")).toHaveValue(" C:\\Saves\\new ");
    expect(screen.getByLabelText("Процессы игры и лаунчера")).toHaveValue("  GTA6.exe  \n  \n Launcher.exe ");

    fireEvent.click(screen.getByRole("button", { name: "Сохранить настройки" }));

    expect(await screen.findByText("Настройки сохранены")).toBeInTheDocument();
    expect(update).toHaveBeenLastCalledWith({
      ...settings,
      smb_folder: "GTA6-new",
      local_path: "C:\\Saves\\new",
      process_names: ["GTA6.exe", "Launcher.exe"],
    });
  });

  it("показывает сохранённые значения после повторной загрузки", async () => {
    `
    Проверяет, что после успешного сохранения и повторного чтения настроек
    с сервера форма отображает именно сохранённые значения.
    `
    const { api, get, update } = setup();
    let saved!: BackendGameSavesSettings;
    update.mockImplementationOnce(async (payload) => {
      saved = { ...payload, revision: settings.revision + 1, updated_at: "2026-12-28T11:00:00Z" };
      return saved;
    });

    const view = render(<GameSavesSettings api={api} />);
    await screen.findByLabelText("Папка игры на SMB");
    fireEvent.change(screen.getByLabelText("Папка игры на SMB"), { target: { value: "GTA6-new" } });
    fireEvent.click(screen.getByRole("button", { name: "Сохранить настройки" }));
    expect(await screen.findByText("Настройки сохранены")).toBeInTheDocument();
    view.unmount();

    get.mockResolvedValueOnce(saved);
    render(<GameSavesSettings api={api} />);

    expect(await screen.findByLabelText("Папка игры на SMB")).toHaveValue("GTA6-new");
    expect(screen.getByLabelText("Локальный путь сохранений")).toHaveValue("C:\\Games\\GTA6\\saves");
    expect(screen.getByLabelText("Процессы игры и лаунчера")).toHaveValue("GTA6.exe\nvodka-launcher.exe");
  });
});
