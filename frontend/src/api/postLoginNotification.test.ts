import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ApiError, GameClubApi } from "./index";
import type { BackendPostLoginNotificationSettings } from "./types";

const jsonResponse = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });

const settings: BackendPostLoginNotificationSettings = {
  enabled: true,
  account_text: "Добро пожаловать!\nСсылка ниже",
  guest_text: "Бонусные рубли доступны только при входе в аккаунт.",
  qr_url: "https://example.com/bonus",
  revision: 3,
  updated_at: "2026-12-29T10:00:00Z",
};

describe("GameClubApi: настройки уведомления после входа", () => {
  beforeEach(() => {
    vi.stubGlobal("fetch", vi.fn());
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  it("загружает настройки через GET /api/v1/post-login-notification/settings и разбирает ответ", async () => {
    vi.mocked(fetch).mockResolvedValueOnce(jsonResponse(settings));

    const result = await new GameClubApi("/api/v1").getPostLoginNotificationSettings();

    expect(result).toEqual(settings);
    expect(fetch).toHaveBeenCalledWith("/api/v1/post-login-notification/settings", expect.anything());
  });

  it("отправляет PUT с четырьмя контрактными полями и возвращает ответ сервера", async () => {
    const fetchMock = vi.mocked(fetch);
    const payload = {
      enabled: settings.enabled,
      account_text: settings.account_text,
      guest_text: settings.guest_text,
      qr_url: settings.qr_url,
    };
    const updated: BackendPostLoginNotificationSettings = { ...settings, enabled: false, revision: 4 };
    fetchMock.mockResolvedValueOnce(jsonResponse(updated));

    const result = await new GameClubApi("/api/v1").updatePostLoginNotificationSettings(payload);

    expect(result).toEqual(updated);
    expect(fetch).toHaveBeenCalledWith(
      "/api/v1/post-login-notification/settings",
      expect.objectContaining({ method: "PUT" }),
    );
    expect(JSON.parse(fetchMock.mock.calls[0]?.[1]?.body as string)).toEqual(payload);
  });

  it.each([
    [400, "Некорректное тело", "invalid_argument"],
    [403, "Forbidden", "forbidden"],
    [422, "Слишком длинный текст", "validation_error"],
  ])("преобразует ошибку %i в ApiError с сообщением сервера", async (status, message, code) => {
    const api = new GameClubApi("/api/v1");
    vi.mocked(fetch)
      .mockResolvedValueOnce(jsonResponse({ message, code }, status))
      .mockResolvedValueOnce(jsonResponse({ message, code }, status));

    await expect(api.updatePostLoginNotificationSettings({
      enabled: true,
      account_text: "а",
      guest_text: "б",
      qr_url: "",
    })).rejects.toMatchObject({ name: "ApiError", status, message, code });
    await expect(api.getPostLoginNotificationSettings()).rejects.toMatchObject({
      name: "ApiError", status, message, code,
    });
  });
});
