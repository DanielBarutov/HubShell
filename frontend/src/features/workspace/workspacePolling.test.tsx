import { act, render } from "@testing-library/react";
import { configureStore } from "@reduxjs/toolkit";
import { Provider } from "react-redux";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { AppShell } from "../../app/AppShell";
import { api } from "../../app/api";
import type {
  BackendTariff,
  BackendWorkstation,
  BackendWorkstationGroup,
  Reservation,
} from "../../api";
import authReducer from "../auth/authSlice";
import uiReducer, { setSection } from "./uiSlice";
import workspaceReducer, { clearWorkspace, refreshMapWorkspace, refreshWorkspace } from "./workspaceSlice";

vi.mock("../../app/config", () => ({ LIVE_MODE: true }));

vi.mock("../../app/api", () => {
  const emptyList = () => Promise.resolve([]);
  return {
    api: {
      listWorkstations: vi.fn(emptyList),
      listClients: vi.fn(emptyList),
      listReservations: vi.fn(emptyList),
      listAuditEvents: vi.fn(emptyList),
      getAnalyticsFinance: vi.fn(() => Promise.resolve(undefined)),
      getRevenue: vi.fn(),
      listCashShifts: vi.fn(emptyList),
      listWorkstationGroups: vi.fn(emptyList),
      listSales: vi.fn(emptyList),
      listTariffs: vi.fn(emptyList),
      listProducts: vi.fn(emptyList),
      listProductCategories: vi.fn(emptyList),
      listDiscountRules: vi.fn(emptyList),
      listPaymentMethods: vi.fn(emptyList),
      listCashShiftSchedules: vi.fn(emptyList),
      listClientGroups: vi.fn(emptyList),
      listNotificationRules: vi.fn(emptyList),
      listCashMovements: vi.fn(emptyList),
    },
  };
});

const referenceMethods = [
  "listClients",
  "listAuditEvents",
  "getAnalyticsFinance",
  "listCashShifts",
  "listWorkstationGroups",
  "listSales",
  "listTariffs",
  "listProducts",
  "listProductCategories",
  "listDiscountRules",
  "listPaymentMethods",
  "listCashShiftSchedules",
  "listClientGroups",
  "listNotificationRules",
] as const;

const mockedApi = api as unknown as Record<string, ReturnType<typeof vi.fn>>;

function usePollingTimers() {
  vi.useFakeTimers({
    toFake: ["setInterval", "clearInterval", "setTimeout", "clearTimeout"],
  });
}

const originalVisibility = {
  hidden: Object.getOwnPropertyDescriptor(document, "hidden"),
  visibilityState: Object.getOwnPropertyDescriptor(document, "visibilityState"),
};

function setVisibility(hidden: boolean) {
  Object.defineProperty(document, "hidden", { configurable: true, get: () => hidden });
  Object.defineProperty(document, "visibilityState", {
    configurable: true,
    get: () => (hidden ? "hidden" : "visible"),
  });
}

function resetVisibility() {
  for (const [key, descriptor] of Object.entries(originalVisibility)) {
    if (descriptor) Object.defineProperty(document, key, descriptor);
    else delete (document as unknown as Record<string, unknown>)[key];
  }
}

beforeEach(() => {
  for (const method of Object.values(mockedApi)) {
    method.mockReset();
    method.mockImplementation(() => Promise.resolve([]));
  }
  mockedApi.getAnalyticsFinance.mockImplementation(() => Promise.resolve(undefined));
  vi.stubGlobal("scrollTo", vi.fn());
});

afterEach(() => {
  vi.useRealTimers();
  resetVisibility();
});

function createStore() {
  const store = configureStore({
    reducer: { auth: authReducer, workspace: workspaceReducer, ui: uiReducer },
    preloadedState: {
      auth: {
        isAuthenticated: true,
        isRestoring: false,
        isSubmitting: false,
        isLoggingOut: false,
        error: null,
      },
    },
  });
  store.dispatch(setSection("map"));
  return store;
}

async function flush() {
  await act(async () => {
    await vi.advanceTimersByTimeAsync(0);
  });
}

async function renderShell() {
  const store = createStore();
  render(
    <Provider store={store}>
      <AppShell />
    </Provider>,
  );
  await flush();
  expect(store.getState().workspace.lastUpdatedAt).not.toBeNull();
  return store;
}

function backendWorkstation(id: string, name: string): BackendWorkstation {
  return {
    id,
    device_id: null,
    mac_address: null,
    installation_bound: false,
    name,
    group_id: null,
    position: null,
    status: "online",
    last_seen_at: null,
    client_version: null,
    disabled_reason: null,
    theme: "standard",
  };
}

function reservation(id: string): Reservation {
  const now = new Date().toISOString();
  return {
    id,
    workstation_ids: [],
    client_id: null,
    guest_id: null,
    guest_name: null,
    start_at: now,
    end_at: now,
    status: "confirmed",
    notes: null,
    tariff_id: null,
    created_by: "operator",
    created_at: now,
    cancelled_at: null,
    idempotency_key: null,
  };
}

function deferred<T>() {
  let resolve!: (value: T) => void;
  let reject!: (reason?: unknown) => void;
  const promise = new Promise<T>((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}

describe("Polling workspace in AppShell", () => {
  it("updates only map data every 5 seconds without touching loading or reference endpoints", async () => {
    // Проверяет, что пятисекундный опрос загружает только места и брони,
    // обновляет карту и не включает общую загрузку рабочих данных.
    usePollingTimers();
    const store = await renderShell();
    vi.clearAllMocks();
    const loadingStates: boolean[] = [];
    const unsubscribe = store.subscribe(() => {
      loadingStates.push(store.getState().workspace.loading);
    });
    vi.mocked(api.listWorkstations).mockResolvedValue([
      backendWorkstation("pc-map", "Map PC"),
    ]);
    vi.mocked(api.listReservations).mockResolvedValue([reservation("res-map")]);

    await act(async () => {
      await vi.advanceTimersByTimeAsync(5_000);
    });
    unsubscribe();

    expect(api.listWorkstations).toHaveBeenCalledTimes(1);
    expect(api.listReservations).toHaveBeenCalledTimes(1);
    for (const method of referenceMethods) {
      expect(api[method]).not.toHaveBeenCalled();
    }
    expect(store.getState().workspace.loading).toBe(false);
    expect(loadingStates).not.toContain(true);
    expect(store.getState().workspace.workstations).toMatchObject([
      { id: "pc-map", name: "Map PC" },
    ]);
    expect(store.getState().workspace.reservations).toMatchObject([
      { id: "res-map" },
    ]);
  });

  it("runs a full workspace refresh every 30 seconds rather than on map ticks", async () => {
    // Проверяет, что полный набор справочников и финансов запрашивается
    // по тридцатисекундному интервалу, а не на пятисекундных тиках карты.
    usePollingTimers();
    await renderShell();
    vi.clearAllMocks();

    await act(async () => {
      await vi.advanceTimersByTimeAsync(25_000);
    });
    for (const method of referenceMethods) {
      expect(api[method]).not.toHaveBeenCalled();
    }

    await act(async () => {
      await vi.advanceTimersByTimeAsync(5_000);
    });
    for (const method of referenceMethods) {
      expect(api[method]).toHaveBeenCalledTimes(1);
    }
  });

  it("pauses polling while hidden and refreshes immediately and resumes when visible", async () => {
    // Проверяет, что в скрытой вкладке таймеры не делают запросов,
    // а при возврате видимости сразу выполняется полное обновление и опрос возобновляется.
    usePollingTimers();
    const store = await renderShell();
    vi.clearAllMocks();
    setVisibility(true);
    act(() => {
      document.dispatchEvent(new Event("visibilitychange"));
    });

    await act(async () => {
      await vi.advanceTimersByTimeAsync(30_000);
    });
    for (const method of Object.values(mockedApi)) {
      expect(method).not.toHaveBeenCalled();
    }
    expect(store.getState().workspace.lastUpdatedAt).not.toBeNull();

    setVisibility(false);
    act(() => {
      document.dispatchEvent(new Event("visibilitychange"));
    });
    await flush();
    expect(api.listWorkstations).toHaveBeenCalledTimes(1);
    expect(api.listClients).toHaveBeenCalledTimes(1);
    expect(api.listWorkstationGroups).toHaveBeenCalledTimes(1);

    vi.clearAllMocks();
    await act(async () => {
      await vi.advanceTimersByTimeAsync(5_000);
    });
    expect(api.listWorkstations).toHaveBeenCalledTimes(1);
    expect(api.listReservations).toHaveBeenCalledTimes(1);
    expect(api.listClients).not.toHaveBeenCalled();
  });

  it("does not duplicate polling timers after repeated hide and show", async () => {
    // Проверяет, что многократные скрытия и возвраты вкладки не размножают таймеры
    // и после возврата опрос идёт по одному циклу за тик.
    usePollingTimers();
    await renderShell();
    for (let i = 0; i < 3; i += 1) {
      setVisibility(true);
      act(() => {
        document.dispatchEvent(new Event("visibilitychange"));
      });
      setVisibility(false);
      act(() => {
        document.dispatchEvent(new Event("visibilitychange"));
      });
      await flush();
    }
    vi.clearAllMocks();

    await act(async () => {
      await vi.advanceTimersByTimeAsync(5_000);
    });
    expect(api.listWorkstations).toHaveBeenCalledTimes(1);
    expect(api.listReservations).toHaveBeenCalledTimes(1);
    expect(api.listClients).not.toHaveBeenCalled();

    await act(async () => {
      await vi.advanceTimersByTimeAsync(25_000);
    });
    expect(api.listClients).toHaveBeenCalledTimes(1);
  });

  it("performs at most ten scheduled full refreshes in five minutes", async () => {
    // Проверяет, что за пять минут на видимой вкладке выполняется не более
    // десяти плановых полных обновлений, а пятисекундные тики обновляют только карту.
    usePollingTimers();
    await renderShell();
    vi.clearAllMocks();

    await act(async () => {
      await vi.advanceTimersByTimeAsync(5 * 60_000);
    });

    for (const method of referenceMethods) {
      expect(api[method]).toHaveBeenCalledTimes(10);
    }
    expect(api.listWorkstations).toHaveBeenCalledTimes(70);
    expect(api.listReservations).toHaveBeenCalledTimes(70);
  });
});

describe("Workspace refresh race safety", () => {
  it("keeps newer map data when an older full refresh response arrives later", async () => {
    // Проверяет, что запоздавший ответ полного обновления не перезаписывает
    // более свежие места и брони, полученные обновлением карты.
    const fullPcs = deferred<BackendWorkstation[]>();
    const fullReservations = deferred<Reservation[]>();
    const mapPcs = deferred<BackendWorkstation[]>();
    const mapReservations = deferred<Reservation[]>();
    vi.mocked(api.listWorkstations)
      .mockImplementationOnce(() => fullPcs.promise)
      .mockImplementationOnce(() => mapPcs.promise);
    vi.mocked(api.listReservations)
      .mockImplementationOnce(() => fullReservations.promise)
      .mockImplementationOnce(() => mapReservations.promise);
    const store = createStore();

    const full = store.dispatch(refreshWorkspace());
    const map = store.dispatch(refreshMapWorkspace());
    mapPcs.resolve([backendWorkstation("map-new", "New map")]);
    mapReservations.resolve([reservation("res-map-new")]);
    await map;
    fullPcs.resolve([backendWorkstation("full-old", "Old full")]);
    fullReservations.resolve([reservation("res-full-old")]);
    await full;

    expect(store.getState().workspace.workstations.map((pc) => pc.id)).toEqual([
      "map-new",
    ]);
    expect(store.getState().workspace.reservations.map((item) => item.id)).toEqual([
      "res-map-new",
    ]);
  });

  it("ignores an older map response after a newer map response was applied", async () => {
    // Проверяет, что запоздавший ответ карты не перезаписывает места и брони
    // из более нового ответа карты.
    const oldPcs = deferred<BackendWorkstation[]>();
    const oldReservations = deferred<Reservation[]>();
    const newPcs = deferred<BackendWorkstation[]>();
    const newReservations = deferred<Reservation[]>();
    vi.mocked(api.listWorkstations)
      .mockImplementationOnce(() => oldPcs.promise)
      .mockImplementationOnce(() => newPcs.promise);
    vi.mocked(api.listReservations)
      .mockImplementationOnce(() => oldReservations.promise)
      .mockImplementationOnce(() => newReservations.promise);
    const store = createStore();

    const older = store.dispatch(refreshMapWorkspace());
    const newer = store.dispatch(refreshMapWorkspace());
    newPcs.resolve([backendWorkstation("map-newer", "Newer map")]);
    newReservations.resolve([reservation("res-map-newer")]);
    await newer;
    oldPcs.resolve([backendWorkstation("map-older", "Older map")]);
    oldReservations.resolve([reservation("res-map-older")]);
    await older;

    expect(store.getState().workspace.workstations.map((pc) => pc.id)).toEqual([
      "map-newer",
    ]);
    expect(store.getState().workspace.reservations.map((item) => item.id)).toEqual([
      "res-map-newer",
    ]);
  });

  it("applies an earlier map response while a later full refresh is in flight", async () => {
    // Проверяет, что ответ карты не теряется, пока полный запрос ждёт медленные
    // справочники, а затем более новый полный ответ обновляет карту и справочники.
    const mapPcs = deferred<BackendWorkstation[]>();
    const mapReservations = deferred<Reservation[]>();
    const fullPcs = deferred<BackendWorkstation[]>();
    const fullReservations = deferred<Reservation[]>();
    const fullTariff: BackendTariff = {
      id: "tariff-full",
      name: "Full tariff",
      group_id: null,
      duration_minutes: 60,
      price_cents: 10000,
      valid_from: "2026-01-01T00:00:00Z",
      valid_to: null,
      active: true,
      tariff_key: "tariff-full",
      version: 1,
      lifecycle: "published",
      billing_mode: "block",
      price_per_minute_cents: 0,
      free_minutes: 0,
    };
    vi.mocked(api.listWorkstations)
      .mockImplementationOnce(() => mapPcs.promise)
      .mockImplementationOnce(() => fullPcs.promise);
    vi.mocked(api.listReservations)
      .mockImplementationOnce(() => mapReservations.promise)
      .mockImplementationOnce(() => fullReservations.promise);
    vi.mocked(api.listTariffs).mockResolvedValueOnce([fullTariff]);
    const store = createStore();

    const map = store.dispatch(refreshMapWorkspace());
    const full = store.dispatch(refreshWorkspace());
    mapPcs.resolve([backendWorkstation("map-fresh", "Fresh map")]);
    mapReservations.resolve([reservation("res-map-fresh")]);
    await map;

    expect(store.getState().workspace.loading).toBe(true);
    expect(store.getState().workspace.workstations.map((pc) => pc.id)).toEqual([
      "map-fresh",
    ]);
    expect(store.getState().workspace.reservations.map((item) => item.id)).toEqual([
      "res-map-fresh",
    ]);

    fullPcs.resolve([backendWorkstation("full-newer", "Newer full")]);
    fullReservations.resolve([reservation("res-full-newer")]);
    await full;

    expect(store.getState().workspace.loading).toBe(false);
    expect(store.getState().workspace.workstations.map((pc) => pc.id)).toEqual([
      "full-newer",
    ]);
    expect(store.getState().workspace.reservations.map((item) => item.id)).toEqual([
      "res-full-newer",
    ]);
    expect(store.getState().workspace.tariffs.map((tariff) => tariff.id)).toEqual([
      "tariff-full",
    ]);
  });

  it("ignores an older map response after a newer full refresh was applied", async () => {
    // Проверяет, что запоздавший ответ карты не перезаписывает карту
    // из уже применённого более нового полного ответа.
    const mapPcs = deferred<BackendWorkstation[]>();
    const mapReservations = deferred<Reservation[]>();
    const fullPcs = deferred<BackendWorkstation[]>();
    const fullReservations = deferred<Reservation[]>();
    vi.mocked(api.listWorkstations)
      .mockImplementationOnce(() => mapPcs.promise)
      .mockImplementationOnce(() => fullPcs.promise);
    vi.mocked(api.listReservations)
      .mockImplementationOnce(() => mapReservations.promise)
      .mockImplementationOnce(() => fullReservations.promise);
    const store = createStore();

    const map = store.dispatch(refreshMapWorkspace());
    const full = store.dispatch(refreshWorkspace());
    fullPcs.resolve([backendWorkstation("full-newer", "Newer full")]);
    fullReservations.resolve([reservation("res-full-newer")]);
    await full;
    mapPcs.resolve([backendWorkstation("map-older", "Older map")]);
    mapReservations.resolve([reservation("res-map-older")]);
    await map;

    expect(store.getState().workspace.workstations.map((pc) => pc.id)).toEqual([
      "full-newer",
    ]);
    expect(store.getState().workspace.reservations.map((item) => item.id)).toEqual([
      "res-full-newer",
    ]);
  });

  it("applies an earlier full refresh map data while a later full refresh is pending", async () => {
    // Проверяет, что ответ раннего полного обновления обновляет карту и брони,
    // пока более поздний полный запрос ещё в полёте, но не трогает справочники,
    // loading и error; отказ позднего запроса не стирает применённую карту.
    const initialGroup: BackendWorkstationGroup = {
      id: "initial-group",
      name: "Initial group",
      theme: "standard",
      per_minute_price_cents: 1000,
      updated_at: null,
    };
    const r1Group: BackendWorkstationGroup = {
      ...initialGroup,
      id: "r1-group",
      name: "R1 group",
    };
    const initialTariff: BackendTariff = {
      id: "initial-tariff",
      name: "Initial tariff",
      group_id: null,
      duration_minutes: 60,
      price_cents: 10000,
      valid_from: "2026-01-01T00:00:00Z",
      valid_to: null,
      active: true,
      tariff_key: "initial-tariff",
      version: 1,
      lifecycle: "published",
      billing_mode: "block",
      price_per_minute_cents: 0,
      free_minutes: 0,
    };
    const store = createStore();
    vi.mocked(api.listWorkstationGroups).mockResolvedValue([initialGroup]);
    vi.mocked(api.listTariffs).mockResolvedValue([initialTariff]);
    await store.dispatch(refreshWorkspace()).unwrap();

    const r1Pcs = deferred<BackendWorkstation[]>();
    const r1Reservations = deferred<Reservation[]>();
    const r2Pcs = deferred<BackendWorkstation[]>();
    const r2Reservations = deferred<Reservation[]>();
    vi.mocked(api.listWorkstations)
      .mockImplementationOnce(() => r1Pcs.promise)
      .mockImplementationOnce(() => r2Pcs.promise);
    vi.mocked(api.listReservations)
      .mockImplementationOnce(() => r1Reservations.promise)
      .mockImplementationOnce(() => r2Reservations.promise);
    vi.mocked(api.listWorkstationGroups).mockResolvedValue([r1Group]);
    vi.mocked(api.listTariffs).mockResolvedValue([{ ...initialTariff, id: "r1-tariff" }]);

    const r1 = store.dispatch(refreshWorkspace());
    const r2 = store.dispatch(refreshWorkspace());
    r1Pcs.resolve([backendWorkstation("r1-pc", "R1 PC")]);
    r1Reservations.resolve([reservation("r1-res")]);
    await r1;

    expect(store.getState().workspace.workstations.map((pc) => pc.id)).toEqual([
      "r1-pc",
    ]);
    expect(store.getState().workspace.reservations.map((item) => item.id)).toEqual([
      "r1-res",
    ]);
    expect(store.getState().workspace.groups.map((group) => group.id)).toEqual([
      "initial-group",
    ]);
    expect(store.getState().workspace.tariffs.map((tariff) => tariff.id)).toEqual([
      "initial-tariff",
    ]);
    expect(store.getState().workspace.loading).toBe(true);

    r2Pcs.reject(new Error("late full refresh failed"));
    await r2;

    expect(store.getState().workspace.loading).toBe(false);
    expect(store.getState().workspace.error).toBe("Не удалось обновить рабочие данные");
    expect(store.getState().workspace.workstations.map((pc) => pc.id)).toEqual([
      "r1-pc",
    ]);
    expect(store.getState().workspace.reservations.map((item) => item.id)).toEqual([
      "r1-res",
    ]);
    expect(store.getState().workspace.groups.map((group) => group.id)).toEqual([
      "initial-group",
    ]);
    expect(store.getState().workspace.tariffs.map((tariff) => tariff.id)).toEqual([
      "initial-tariff",
    ]);
  });

  it("ignores an in-flight full response after clearWorkspace and applies later revisions", async () => {
    // Проверяет, что ответ полного обновления, начатый до clearWorkspace, не возвращает
    // в очищенное состояние карту, брони и справочники, а следующий запрос после сброса ревизий применяется.
    const staleGroup: BackendWorkstationGroup = {
      id: "stale-group",
      name: "Stale group",
      theme: "standard",
      per_minute_price_cents: 1000,
      updated_at: null,
    };
    const staleTariff: BackendTariff = {
      id: "stale-tariff",
      name: "Stale tariff",
      group_id: null,
      duration_minutes: 60,
      price_cents: 10000,
      valid_from: "2026-01-01T00:00:00Z",
      valid_to: null,
      active: true,
      tariff_key: "stale-tariff",
      version: 1,
      lifecycle: "published",
      billing_mode: "block",
      price_per_minute_cents: 0,
      free_minutes: 0,
    };
    vi.mocked(api.listWorkstations).mockResolvedValueOnce([
      backendWorkstation("map-initial", "Initial map"),
    ]);
    vi.mocked(api.listReservations).mockResolvedValueOnce([
      reservation("res-initial"),
    ]);
    const store = createStore();
    await store.dispatch(refreshMapWorkspace());
    expect(store.getState().workspace.mapAppliedRevision).toBeGreaterThan(0);

    const stalePcs = deferred<BackendWorkstation[]>();
    const staleReservations = deferred<Reservation[]>();
    vi.mocked(api.listWorkstations).mockImplementationOnce(() => stalePcs.promise);
    vi.mocked(api.listReservations).mockImplementationOnce(
      () => staleReservations.promise,
    );
    vi.mocked(api.listWorkstationGroups).mockResolvedValueOnce([staleGroup]);
    vi.mocked(api.listTariffs).mockResolvedValueOnce([staleTariff]);
    const staleFull = store.dispatch(refreshWorkspace());
    store.dispatch(clearWorkspace());
    stalePcs.resolve([backendWorkstation("map-stale", "Stale map")]);
    staleReservations.resolve([reservation("res-stale")]);
    await staleFull;

    expect(store.getState().workspace.workstations).toEqual([]);
    expect(store.getState().workspace.reservations).toEqual([]);
    expect(store.getState().workspace.groups).toEqual([]);
    expect(store.getState().workspace.tariffs).toEqual([]);
    expect(store.getState().workspace.lastUpdatedAt).toBeNull();

    vi.mocked(api.listWorkstations).mockResolvedValueOnce([
      backendWorkstation("map-after-clear", "After clear"),
    ]);
    vi.mocked(api.listReservations).mockResolvedValueOnce([
      reservation("res-after-clear"),
    ]);
    await store.dispatch(refreshMapWorkspace());

    expect(store.getState().workspace.workstations.map((pc) => pc.id)).toEqual([
      "map-after-clear",
    ]);
    expect(store.getState().workspace.reservations.map((item) => item.id)).toEqual([
      "res-after-clear",
    ]);
  });

  it("applies the newer full refresh when two successful full refreshes finish in order", async () => {
    // Проверяет, что при двух последовательных полных обновлениях ранний ответ
    // применяет только карту и брони, а поздний обновляет карту, справочники,
    // loading, error и lastUpdatedAt.
    const r1Group: BackendWorkstationGroup = {
      id: "r1-group",
      name: "R1 group",
      theme: "standard",
      per_minute_price_cents: 1000,
      updated_at: null,
    };
    const r2Group: BackendWorkstationGroup = {
      ...r1Group,
      id: "r2-group",
      name: "R2 group",
    };
    const r1Tariff: BackendTariff = {
      id: "r1-tariff",
      name: "R1 tariff",
      group_id: null,
      duration_minutes: 60,
      price_cents: 10000,
      valid_from: "2026-01-01T00:00:00Z",
      valid_to: null,
      active: true,
      tariff_key: "r1-tariff",
      version: 1,
      lifecycle: "published",
      billing_mode: "block",
      price_per_minute_cents: 0,
      free_minutes: 0,
    };
    const r2Tariff: BackendTariff = {
      ...r1Tariff,
      id: "r2-tariff",
      name: "R2 tariff",
      tariff_key: "r2-tariff",
    };
    const r1Pcs = deferred<BackendWorkstation[]>();
    const r1Reservations = deferred<Reservation[]>();
    const r2Pcs = deferred<BackendWorkstation[]>();
    const r2Reservations = deferred<Reservation[]>();
    vi.mocked(api.listWorkstations)
      .mockRejectedValueOnce(new Error("initial map failure"))
      .mockImplementationOnce(() => r1Pcs.promise)
      .mockImplementationOnce(() => r2Pcs.promise);
    vi.mocked(api.listReservations)
      .mockResolvedValueOnce([])
      .mockImplementationOnce(() => r1Reservations.promise)
      .mockImplementationOnce(() => r2Reservations.promise);
    vi.mocked(api.listWorkstationGroups)
      .mockResolvedValueOnce([r1Group])
      .mockResolvedValueOnce([r2Group]);
    vi.mocked(api.listTariffs)
      .mockResolvedValueOnce([r1Tariff])
      .mockResolvedValueOnce([r2Tariff]);
    const store = createStore();
    await store.dispatch(refreshMapWorkspace());
    expect(store.getState().workspace.error).not.toBeNull();

    const r1 = store.dispatch(refreshWorkspace());
    const r2 = store.dispatch(refreshWorkspace());
    r1Pcs.resolve([backendWorkstation("r1-pc", "R1 PC")]);
    r1Reservations.resolve([reservation("r1-res")]);
    await r1;

    expect(store.getState().workspace.workstations.map((pc) => pc.id)).toEqual([
      "r1-pc",
    ]);
    expect(store.getState().workspace.reservations.map((item) => item.id)).toEqual([
      "r1-res",
    ]);
    expect(store.getState().workspace.groups).toEqual([]);
    expect(store.getState().workspace.tariffs).toEqual([]);
    expect(store.getState().workspace.loading).toBe(true);
    expect(store.getState().workspace.error).not.toBeNull();
    expect(store.getState().workspace.lastUpdatedAt).toBeNull();

    r2Pcs.resolve([backendWorkstation("r2-pc", "R2 PC")]);
    r2Reservations.resolve([reservation("r2-res")]);
    await r2;

    expect(store.getState().workspace.workstations.map((pc) => pc.id)).toEqual([
      "r2-pc",
    ]);
    expect(store.getState().workspace.reservations.map((item) => item.id)).toEqual([
      "r2-res",
    ]);
    expect(store.getState().workspace.groups.map((group) => group.id)).toEqual([
      "r2-group",
    ]);
    expect(store.getState().workspace.tariffs.map((tariff) => tariff.id)).toEqual([
      "r2-tariff",
    ]);
    expect(store.getState().workspace.loading).toBe(false);
    expect(store.getState().workspace.error).toBeNull();
    expect(store.getState().workspace.lastUpdatedAt).not.toBeNull();
  });
});
