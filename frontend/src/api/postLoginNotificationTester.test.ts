import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ApiError, GameClubApi } from "./index";
import type {
  BackendPostLoginNotificationSettings,
  PostLoginNotificationSettingsPayload,
} from "./types";

const PATH = "/api/v1/post-login-notification/settings";
const jsonResponse = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });

const payload: PostLoginNotificationSettingsPayload = {
  enabled: true,
  account_text: "Добро пожаловать!\nПриятной игры",
  guest_text: "Бонусы доступны только при входе",
  qr_url: "https://example.com/bonus",
};
const settings: BackendPostLoginNotificationSettings = {
  ...payload,
  revision: 7,
  updated_at: "2026-12-29T10:00:00+00:00",
};

describe("GameClubApi: контракт настроек уведомления после входа", () => {
  beforeEach(() => {
    vi.stubGlobal("fetch", vi.fn());
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  it("загружает настройки строго по GET /api/v1/post-login-notification/settings", async () => {
    vi.mocked(fetch).mockResolvedValueOnce(jsonResponse(settings));

    const result = await new GameClubApi("/api/v1").getPostLoginNotificationSettings();

    expect(result).toEqual(settings);
    const [url, init] = vi.mocked(fetch).mock.calls[0];
    expect(url).toBe(PATH);
    expect(init?.method ?? "GET").toBe("GET");
    expect(init?.body).toBeUndefined();
  });

  it("отправляет PUT ровно с четырьмя контрактными полями на тот же путь", async () => {
    vi.mocked(fetch).mockResolvedValueOnce(jsonResponse({ ...settings, revision: 8 }));

    const result = await new GameClubApi("/api/v1").updatePostLoginNotificationSettings(payload);

    expect(result.revision).toBe(8);
    const [url, init] = vi.mocked(fetch).mock.calls[0];
    expect(url).toBe(PATH);
    expect(init?.method).toBe("PUT");
    const body = JSON.parse(init?.body as string) as Record<string, unknown>;
    expect(Object.keys(body).sort()).toEqual(["account_text", "enabled", "guest_text", "qr_url"]);
    expect(body).toEqual(payload);
  });

  it.each([
    [400, "invalid_argument", "Текст слишком длинный"],
    [403, "forbidden", "Forbidden"],
    [422, "validation_error", "Слишком длинная ссылка"],
  ])("преобразует ошибку %i GET и PUT в ApiError с кодом и сообщением", async (status, code, message) => {
    const api = new GameClubApi("/api/v1");
    vi.mocked(fetch)
      .mockResolvedValueOnce(jsonResponse({ message, code }, status))
      .mockResolvedValueOnce(jsonResponse({ detail: message }, status));

    const getError: unknown = await api.getPostLoginNotificationSettings().catch((error) => error);
    expect(getError).toBeInstanceOf(ApiError);
    expect(getError).toMatchObject({ status, message, code });

    const putError: unknown = await api.updatePostLoginNotificationSettings(payload)
      .catch((error) => error);
    expect(putError).toBeInstanceOf(ApiError);
    expect(putError).toMatchObject({ status, message });
  });

  it("сохраняет сообщение по умолчанию при не-JSON ответе об ошибке", async () => {
    vi.mocked(fetch).mockResolvedValueOnce(new Response("bad gateway", { status: 502 }));

    const error: unknown = await new GameClubApi("/api/v1")
      .getPostLoginNotificationSettings()
      .catch((reason) => reason);

    expect(error).toBeInstanceOf(ApiError);
    expect(error).toMatchObject({ status: 502, message: "Не удалось выполнить запрос" });
  });
});
