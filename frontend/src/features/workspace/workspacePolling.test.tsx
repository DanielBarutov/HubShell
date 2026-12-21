import { act, render } from "@testing-library/react";
import { configureStore } from "@reduxjs/toolkit";
import { Provider } from "react-redux";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { AppShell } from "../../app/AppShell";
import { api } from "../../app/api";
import type { BackendWorkstation, Reservation } from "../../api";
import authReducer from "../auth/authSlice";
import uiReducer, { setSection } from "./uiSlice";
import workspaceReducer, { refreshMapWorkspace, refreshWorkspace } from "./workspaceSlice";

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
  const promise = new Promise<T>((res) => {
    resolve = res;
  });
  return { promise, resolve };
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
});
