import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ApiError, GameClubApi } from "./index";
import type { BackendGameSavesSettings } from "./types";

const jsonResponse = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });

const settings: BackendGameSavesSettings = {
  enabled: true,
  smb_folder: "GTA6",
  local_path: "C:\\Games\\GTA6\\saves",
  process_names: ["GTA6.exe", "vodka-launcher.exe"],
  revision: 3,
  updated_at: "2026-12-28T10:00:00Z",
};

describe("GameClubApi: настройки игровых сохранений", () => {
  beforeEach(() => {
    vi.stubGlobal("fetch", vi.fn());
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  it("загружает настройки через GET /api/v1/game-saves/settings и разбирает ответ", async () => {
    `
    Проверяет, что GET-запрос идёт по контрактному пути и ответ разбирается
    в полный объект настроек, включая revision и updated_at.
    `
    vi.mocked(fetch).mockResolvedValueOnce(jsonResponse(settings));

    const result = await new GameClubApi("/api/v1").getGameSavesSettings();

    expect(result).toEqual(settings);
    expect(fetch).toHaveBeenCalledWith("/api/v1/game-saves/settings", expect.anything());
  });

  it("отправляет PUT с телом настроек и возвращает разобранный ответ", async () => {
    `
    Проверяет, что PUT отправляет ровно четыре контрактных поля
    и возвращает обновлённые настройки из ответа сервера.
    `
    const fetchMock = vi.mocked(fetch);
    const updated: BackendGameSavesSettings = { ...settings, enabled: false, revision: 4 };
    fetchMock.mockResolvedValueOnce(jsonResponse(updated));

    const result = await new GameClubApi("/api/v1").updateGameSavesSettings(settings);

    expect(result).toEqual(updated);
    expect(fetch).toHaveBeenCalledWith(
      "/api/v1/game-saves/settings",
      expect.objectContaining({ method: "PUT" }),
    );
    expect(JSON.parse(fetchMock.mock.calls[0]?.[1]?.body as string)).toMatchObject({
      enabled: settings.enabled,
      smb_folder: settings.smb_folder,
      local_path: settings.local_path,
      process_names: settings.process_names,
    });
  });

  it.each([
    [400, "Некорректный путь", "bad_request"],
    [403, "Forbidden", "forbidden"],
    [422, "Путь не должен быть корнем диска", "validation_error"],
  ])("преобразует ошибку %i в ApiError с сообщением сервера", async (status, message, code) => {
    `
    Проверяет, что ответы 400/403/422 при чтении и записи настроек
    превращаются в ApiError со статусом, кодом и текстом ошибки сервера.
    `
    const api = new GameClubApi("/api/v1");
    vi.mocked(fetch)
      .mockResolvedValueOnce(jsonResponse({ message, code }, status))
      .mockResolvedValueOnce(jsonResponse({ message, code }, status));

    await expect(api.updateGameSavesSettings(settings)).rejects.toMatchObject({
      name: "ApiError",
      status,
      message,
      code,
    });
    await expect(api.getGameSavesSettings()).rejects.toMatchObject({
      name: "ApiError",
      status,
      message,
      code,
    });
  });
});
