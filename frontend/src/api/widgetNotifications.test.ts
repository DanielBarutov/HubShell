import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ApiError, GameClubApi } from "./index";
import type { BackendWidgetNotification, WidgetNotificationPayload } from "./types";

const jsonResponse = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });

const payload: WidgetNotificationPayload = {
  enabled: true,
  audience_clients: true,
  audience_guests: false,
  duration_seconds: 20,
  text: "Добро пожаловать!",
  qr_url: "https://example.com/bonus",
};

const notification: BackendWidgetNotification = {
  ...payload,
  id: "notif-1",
  revision: 1,
  created_at: "2026-12-29T10:00:00Z",
  updated_at: "2026-12-29T10:00:00Z",
};

describe("GameClubApi: уведомления слева от виджета", () => {
  beforeEach(() => {
    vi.stubGlobal("fetch", vi.fn());
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  it("загружает список уведомлений через GET /widget-notifications", async () => {
    `
    Проверяет, что чтение списка идёт по контрактному пути
    и возвращает разобранный массив уведомлений с служебными полями.
    `
    vi.mocked(fetch).mockResolvedValueOnce(jsonResponse([notification]));

    const result = await new GameClubApi("/api/v1").getWidgetNotifications();

    expect(result).toEqual([notification]);
    expect(fetch).toHaveBeenCalledWith("/api/v1/widget-notifications", expect.anything());
  });

  it("создаёт уведомление через POST /widget-notifications с шестью контрактными полями", async () => {
    `
    Проверяет, что создание отправляет только допустимое тело payload
    и возвращает созданную запись от сервера.
    `
    const fetchMock = vi.mocked(fetch);
    fetchMock.mockResolvedValueOnce(jsonResponse(notification, 201));

    const result = await new GameClubApi("/api/v1").createWidgetNotification(payload);

    expect(result).toEqual(notification);
    expect(fetchMock).toHaveBeenCalledWith(
      "/api/v1/widget-notifications",
      expect.objectContaining({ method: "POST" }),
    );
    expect(JSON.parse(fetchMock.mock.calls[0]?.[1]?.body as string)).toEqual(payload);
  });

  it("обновляет уведомление через PUT /widget-notifications/{id} с кодированием идентификатора", async () => {
    `
    Проверяет, что полное обновление адресуется по идентификатору,
    кодирует специальные символы в пути и передаёт полное тело payload.
    `
    const fetchMock = vi.mocked(fetch);
    const updated: BackendWidgetNotification = { ...notification, revision: 2, text: "Новый текст" };
    fetchMock.mockResolvedValueOnce(jsonResponse(updated));

    const result = await new GameClubApi("/api/v1").updateWidgetNotification("notif/1 2", {
      ...payload,
      text: "Новый текст",
    });

    expect(result).toEqual(updated);
    expect(fetchMock).toHaveBeenCalledWith(
      "/api/v1/widget-notifications/notif%2F1%202",
      expect.objectContaining({ method: "PUT" }),
    );
    expect(JSON.parse(fetchMock.mock.calls[0]?.[1]?.body as string)).toEqual({
      ...payload,
      text: "Новый текст",
    });
  });

  it("удаляет уведомление через DELETE /widget-notifications/{id} без тела", async () => {
    `
    Проверяет, что удаление вызывает DELETE по адресу записи
    без тела запроса и не возвращает данных при ответе 204.
    `
    const fetchMock = vi.mocked(fetch);
    fetchMock.mockResolvedValueOnce(new Response(null, { status: 204 }));

    await expect(new GameClubApi("/api/v1").deleteWidgetNotification("notif-1")).resolves.toBeUndefined();

    expect(fetchMock).toHaveBeenCalledWith(
      "/api/v1/widget-notifications/notif-1",
      expect.objectContaining({ method: "DELETE" }),
    );
    expect(fetchMock.mock.calls[0]?.[1]?.body).toBeUndefined();
  });

  it.each([
    [400, "Текст сообщения обязателен", "invalid_argument"],
    [403, "Forbidden", "permission_denied"],
    [404, "Уведомление не найдено", "not_found"],
  ])("преобразует ошибку %i в ApiError с кодом и текстом сервера", async (status, message, code) => {
    `
    Проверяет, что отказы 400/403/404 на всех операциях с уведомлениями
    превращаются в ApiError со статусом, кодом и сообщением сервера.
    `
    const api = new GameClubApi("/api/v1");
    vi.mocked(fetch)
      .mockResolvedValueOnce(jsonResponse({ message, code }, status))
      .mockResolvedValueOnce(jsonResponse({ message, code }, status))
      .mockResolvedValueOnce(jsonResponse({ message, code }, status))
      .mockResolvedValueOnce(jsonResponse({ message, code }, status));

    await expect(api.getWidgetNotifications()).rejects.toMatchObject({
      name: "ApiError", status, code, message,
    });
    await expect(api.createWidgetNotification(payload)).rejects.toMatchObject({
      name: "ApiError", status, code, message,
    });
    await expect(api.updateWidgetNotification("notif-1", payload)).rejects.toMatchObject({
      name: "ApiError", status, code, message,
    });
    await expect(api.deleteWidgetNotification("notif-1")).rejects.toBeInstanceOf(ApiError);
  });
});
