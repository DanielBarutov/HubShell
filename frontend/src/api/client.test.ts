import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { GameClubApi } from "./index";

const jsonResponse = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });

describe("GameClubApi", () => {
  it("читает статус доставки через HTTP BFF", async () => {
    vi.mocked(fetch).mockResolvedValueOnce(jsonResponse({ deployment: null }));
    expect(await new GameClubApi("http://backend/api/v1").getClientUpdateStatus()).toEqual({ deployment: null });
    expect(fetch).toHaveBeenCalledWith("http://backend/api/v1/client-updates/current", expect.anything());
  });
  it("передаёт ключ повтора на текущий выпуск через защищённый API", async () => {
    vi.mocked(fetch).mockResolvedValueOnce(jsonResponse({ phase: "preparing" }));
    await new GameClubApi("http://backend/api/v1").retryClientUpdateCurrent("job-1", "operation-1");
    expect(fetch).toHaveBeenCalledWith("http://backend/api/v1/client-updates/job-1/retry-current",
      expect.objectContaining({ method: "POST", body: JSON.stringify({ operation_id: "operation-1" }) }));
  });
  beforeEach(() => {
    vi.stubGlobal("fetch", vi.fn());
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  it("отправляет idempotency key и сериализует запрос переноса", async () => {
    const fetchMock = vi.mocked(fetch);
    fetchMock.mockResolvedValueOnce(
      jsonResponse({
        id: "offer-1",
        session_id: "session-1",
        target_workstation_id: "pc-2",
      }),
    );

    const result = await new GameClubApi("http://backend/api/v1").createTransferOffer(
      "session-1",
      "pc-2",
      "transfer-key-1",
    );

    expect(result.id).toBe("offer-1");
    expect(fetchMock).toHaveBeenCalledWith(
      "http://backend/api/v1/session-transfers/offers",
      expect.objectContaining({
        method: "POST",
        body: JSON.stringify({ session_id: "session-1", target_workstation_id: "pc-2" }),
      }),
    );
    expect(new Headers(fetchMock.mock.calls[0]?.[1]?.headers).get("Idempotency-Key")).toBe(
      "transfer-key-1",
    );
  });

  it("загружает сырые байты обоев, читает защищённое превью и принимает пустой ответ сброса", async () => {
    const fetchMock = vi.mocked(fetch);
    const wallpaper = { id: "image-1", sha256: "hash", media_type: "image/png" };
    const image = new Uint8Array([137, 80, 78, 71]);
    fetchMock
      .mockResolvedValueOnce(jsonResponse({ access_token: "access-1", refresh_token: "refresh-1" }))
      .mockResolvedValueOnce(jsonResponse(wallpaper))
      .mockResolvedValueOnce(new Response(image, { headers: { "Content-Type": "image/png" } }))
      .mockResolvedValueOnce(new Response(null, { status: 204 }));
    const api = new GameClubApi();
    await api.login("operator", "secret");
    const file = new File([image], "wallpaper.png", { type: "image/png" });

    expect(await api.uploadZoneWallpaper("vip hall", file)).toEqual(wallpaper);
    const preview = await api.getZoneWallpaper("vip hall", wallpaper.id);
    expect(preview.type).toBe("image/png");
    // Node's Blob supports arrayBuffer(); jsdom's Blob needs its own FileReader.
    const previewBytes = typeof preview.arrayBuffer === "function"
      ? await preview.arrayBuffer()
      : await new Promise<ArrayBuffer>((resolve, reject) => {
        const reader = new FileReader();
        reader.onload = () => resolve(reader.result as ArrayBuffer);
        reader.onerror = reject;
        reader.readAsArrayBuffer(preview);
      });
    expect(new Uint8Array(previewBytes)).toEqual(image);
    await expect(api.clearZoneWallpaper("vip hall")).resolves.toBeUndefined();

    const path = "/api/v1/workstation-groups/vip%20hall/wallpaper";
    expect(fetchMock).toHaveBeenNthCalledWith(2, path, expect.objectContaining({ method: "PUT", body: file }));
    expect(fetchMock).toHaveBeenNthCalledWith(3, `${path}/image-1`, expect.anything());
    expect(fetchMock).toHaveBeenNthCalledWith(4, path, expect.objectContaining({ method: "DELETE" }));
    const [upload, read, clear] = fetchMock.mock.calls.slice(1).map(([, init]) => new Headers(init?.headers));
    expect(upload.get("Content-Type")).toBe("image/png");
    for (const headers of [upload, read, clear]) {
      expect(headers.get("Authorization")).toBe("Bearer access-1");
    }
  });

  it("оставляет оператора в системе при отказе в доступе к превью обоев", async () => {
    const fetchMock = vi.mocked(fetch);
    fetchMock
      .mockResolvedValueOnce(jsonResponse({ access_token: "access-1", refresh_token: "refresh-1" }))
      .mockResolvedValueOnce(jsonResponse({ detail: "Forbidden" }, 403));
    const api = new GameClubApi();
    await api.login("operator", "secret");

    await expect(api.getZoneWallpaper("vip", "image-1")).rejects.toMatchObject({ status: 403 });
    expect(api.isAuthenticated).toBe(true);
    expect(fetchMock).toHaveBeenCalledTimes(2);
  });

  it("повторяет защищённый запрос после успешного refresh токена", async () => {
    const fetchMock = vi.mocked(fetch);
    fetchMock
      .mockResolvedValueOnce(jsonResponse({ access_token: "access-1", refresh_token: "refresh-1" }))
      .mockResolvedValueOnce(jsonResponse({ detail: "expired" }, 401))
      .mockResolvedValueOnce(jsonResponse({ access_token: "access-2", refresh_token: "refresh-2" }))
      .mockResolvedValueOnce(jsonResponse([{ id: "pc-1" }]));

    const api = new GameClubApi("http://backend/api/v1");
    await api.login("operator", "secret");
    const workstations = await api.listWorkstations();

    expect(workstations).toEqual([{ id: "pc-1" }]);
    expect(new Headers(fetchMock.mock.calls[1]?.[1]?.headers).get("Authorization")).toBe(
      "Bearer access-1",
    );
    expect(fetchMock.mock.calls[2]?.[0]).toBe("http://backend/api/v1/auth/refresh");
    expect(new Headers(fetchMock.mock.calls[3]?.[1]?.headers).get("Authorization")).toBe(
      "Bearer access-2",
    );
  });

  it("при выходе отзывает токен, который обновлялся параллельно", async () => {
    const fetchMock = vi.mocked(fetch);
    fetchMock.mockResolvedValueOnce(jsonResponse({ access_token: "access-1", refresh_token: "refresh-1" }));
    const api = new GameClubApi("http://backend/api/v1");
    await api.login("operator", "secret");

    let finishRefresh!: (response: Response) => void;
    fetchMock.mockImplementationOnce(() => new Promise((resolve) => { finishRefresh = resolve; }));
    fetchMock.mockResolvedValueOnce(new Response(null, { status: 204 }));
    const refresh = api.restoreSession();
    const logout = api.logout();
    finishRefresh(jsonResponse({ access_token: "access-2", refresh_token: "refresh-2" }));
    await refresh;
    await logout;

    expect(fetchMock).toHaveBeenLastCalledWith("http://backend/api/v1/auth/logout",
      expect.objectContaining({ method: "POST", body: JSON.stringify({ refresh_token: "refresh-2" }) }));
    expect(api.isAuthenticated).toBe(false);
    expect(await new GameClubApi("http://backend/api/v1").restoreSession()).toBe(false);
  });

  it("преобразует публичную ошибку API в ApiError с кодом сервера", async () => {
    const fetchMock = vi.mocked(fetch);
    fetchMock.mockResolvedValueOnce(
      jsonResponse({ message: "Недостаточно прав", code: "permission_denied" }, 403),
    );

    const request = new GameClubApi("http://backend/api/v1").listWorkstations();

    await expect(request).rejects.toMatchObject({
      name: "ApiError",
      status: 403,
      code: "permission_denied",
      message: "Недостаточно прав",
    });
  });

  it("вызывает отдельный analytics v2 finance endpoint с фильтрами и не подменяет v1", async () => {
    const fetchMock = vi.mocked(fetch);
    fetchMock.mockResolvedValueOnce(jsonResponse({ api_version: "v2" }));

    const result = await new GameClubApi("http://backend/api/v1").getAnalyticsFinance({
      startAt: "2026-09-20T21:00:00.000Z",
      endAt: "2026-09-21T21:00:00.000Z",
      zoneKey: "vip",
      paymentMethodKey: "cash",
    });

    expect(result.api_version).toBe("v2");
    expect(fetchMock.mock.calls[0]?.[0]).toBe(
      "http://backend/api/analytics/finance?start_at=2026-09-20T21%3A00%3A00.000Z&end_at=2026-09-21T21%3A00%3A00.000Z&zone_key=vip&payment_method_key=cash",
    );
  });

  it("отправляет только V2 device command на versioned endpoint", async () => {
    const fetchMock = vi.mocked(fetch);
    fetchMock.mockResolvedValueOnce(jsonResponse({
      id: "command-1",
      workstation_id: "pc-1",
      command_type: "display.lock",
      status: "queued",
      expires_at: "2026-09-28T12:00:00Z",
    }, 202));

    await new GameClubApi("http://backend/api/v1").dispatchDeviceCommand(
      "pc-1",
      "display.lock",
      "v2-command-key",
    );

    expect(fetchMock).toHaveBeenCalledWith(
      "http://backend/api/workstations/pc-1/device-commands",
      expect.objectContaining({
        method: "POST",
        body: JSON.stringify({ command_type: "display.lock", payload: {} }),
      }),
    );
    expect(new Headers(fetchMock.mock.calls[0]?.[1]?.headers).get("Idempotency-Key")).toBe(
      "v2-command-key",
    );
  });

  it("сохраняет v1 CSV flow и передаёт исходный период без смены endpoint", async () => {
    const fetchMock = vi.mocked(fetch);
    fetchMock.mockResolvedValueOnce(new Response("section,key", { status: 200 }));

    await new GameClubApi("http://backend/api/v1").downloadAnalyticsCsv(
      "2026-09-20T21:00:00.000Z",
      "2026-09-21T21:00:00.000Z",
      50,
    );

    expect(fetchMock).toHaveBeenCalledWith(
      "http://backend/api/v1/analytics/overview.csv?start_at=2026-09-20T21%3A00%3A00.000Z&end_at=2026-09-21T21%3A00%3A00.000Z&limit=50",
      expect.objectContaining({ headers: expect.any(Headers) }),
    );
  });

  it("передаёт группу клиента при создании и изменении профиля", async () => {
    const fetchMock = vi.mocked(fetch);
    fetchMock
      .mockResolvedValueOnce(jsonResponse({ id: "client-1" }, 201))
      .mockResolvedValueOnce(jsonResponse({ id: "client-1" }));
    const api = new GameClubApi("http://backend/api/v1");

    await api.createClient({ nickname: "NewFox", client_group_id: "vip" });
    await api.updateClient("client-1", { nickname: "NewFox", client_group_id: "regular" });

    expect(fetchMock.mock.calls[0]?.[0]).toBe("http://backend/api/v1/clients");
    expect(fetchMock.mock.calls[0]?.[1]).toMatchObject({ body: JSON.stringify({ nickname: "NewFox", client_group_id: "vip" }) });
    expect(fetchMock.mock.calls[1]?.[0]).toBe("http://backend/api/v1/clients/client-1");
    expect(fetchMock.mock.calls[1]?.[1]).toMatchObject({ body: JSON.stringify({ nickname: "NewFox", client_group_id: "regular" }) });
  });

  it("передаёт количество Xbox-тарифа в теле продажи Xbox", async () => {
    const fetchMock = vi.mocked(fetch);
    fetchMock.mockResolvedValueOnce(jsonResponse({ id: "payment-1", status: "confirmed" }));
    const api = new GameClubApi("http://backend/api/v1");

    await api.confirmXboxSale({
      workstation_id: "xbox-1",
      session_id: "session-1",
      tariff_id: "xbox-hour",
      tariff_quantity: 2,
      cash_shift_id: "shift-1",
      payment_parts: [{ method: "transfer", amount_cents: 20000 }],
    }, "xbox-key-1");

    expect(fetchMock).toHaveBeenCalledWith(
      "http://backend/api/v1/xbox/sales",
      expect.objectContaining({
        method: "POST",
        body: JSON.stringify({
          workstation_id: "xbox-1",
          tariff_id: "xbox-hour",
          tariff_quantity: 2,
          session_id: "session-1",
          cash_shift_id: "shift-1",
          payment_parts: [{ method: "transfer", amount_cents: 20000 }],
        }),
      }),
    );
    expect(new Headers(fetchMock.mock.calls[0]?.[1]?.headers).get("Idempotency-Key")).toBe("xbox-key-1");
  });

  it("передаёт фильтры доступных тарифов в query строку только при наличии опций", async () => {
    const fetchMock = vi.mocked(fetch);
    fetchMock
      .mockResolvedValueOnce(jsonResponse([]))
      .mockResolvedValueOnce(jsonResponse([]));
    const api = new GameClubApi("http://backend/api/v1");

    await api.listAvailableTariffs("main", "registered");
    await api.listAvailableTariffs(null, "guest", { equipmentType: "xbox", saleChannel: "operator" });

    expect(fetchMock.mock.calls[0]?.[0]).toBe(
      "http://backend/api/v1/catalog/available-tariffs?audience=registered&group_id=main",
    );
    expect(fetchMock.mock.calls[1]?.[0]).toBe(
      "http://backend/api/v1/catalog/available-tariffs?audience=guest&equipment_type=xbox&sale_channel=operator",
    );
  });
});
