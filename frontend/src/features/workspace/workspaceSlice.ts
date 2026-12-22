import { createAsyncThunk, createSlice } from "@reduxjs/toolkit";
import { api } from "../../app/api";
import { LIVE_MODE } from "../../app/config";
import { toUiClient, toUiWorkstation } from "../../adapters";
import { clients as demoClients, workstations as demoWorkstations } from "../../data";
import { ApiError } from "../../api";
import type {
  BackendAuditEvent,
  BackendCashMovement,
  BackendCashShift,
  BackendCashShiftSchedule,
  BackendDiscountRule,
  BackendPaymentMethod,
  BackendClientGroup,
  BackendNotificationRule,
  BackendProduct,
  BackendProductCategory,
  BackendProductSale,
  BackendTariff,
  BackendWorkstationGroup,
  Reservation,
  WorkstationMapChange,
} from "../../api";
import type { Client, Workstation } from "../../types";
import type { RootState } from "../../app/store";
import { getAnalyticsDateInputValue, getAnalyticsPeriodBounds } from "../dashboard/analytics";

export type WorkspaceState = {
  workstations: Workstation[];
  groups: BackendWorkstationGroup[];
  clients: Client[];
  reservations: Reservation[];
  auditEvents: BackendAuditEvent[];
  revenueCents: number | null;
  revenueChargeCount: number | null;
  cashShifts: BackendCashShift[];
  cashShiftSchedules: BackendCashShiftSchedule[];
  cashMovements: BackendCashMovement[];
  reviewSales: BackendProductSale[];
  tariffs: BackendTariff[];
  products: BackendProduct[];
  productCategories: BackendProductCategory[];
  discountRules: BackendDiscountRule[];
  paymentMethods: BackendPaymentMethod[];
  clientGroups: BackendClientGroup[];
  notificationRules: BackendNotificationRule[];
  bookingReservations: Reservation[];
  bookingLoading: boolean;
  bookingError: string | null;
  loading: boolean;
  error: string | null;
  lastUpdatedAt: string | null;
  refreshRequestId: string | null;
  mapRefreshRequestId: string | null;
  mapRequestSequence: number;
  mapRequestRevisions: Record<string, number>;
  mapAppliedRevision: number;
  bookingRequestId: string | null;
};

type WorkspaceSnapshot = Omit<WorkspaceState, "loading" | "error" | "lastUpdatedAt" | "refreshRequestId" | "mapRefreshRequestId" | "mapRequestSequence" | "mapRequestRevisions" | "mapAppliedRevision" | "bookingRequestId" | "bookingReservations" | "bookingLoading" | "bookingError">;
type MapSnapshot = Pick<WorkspaceSnapshot, "workstations" | "reservations">;

const initialState: WorkspaceState = {
  workstations: LIVE_MODE ? [] : demoWorkstations.map((pc, index) => ({ ...pc, position: index + 1 })),
  groups: [],
  clients: LIVE_MODE ? [] : demoClients,
  reservations: [],
  auditEvents: [],
  revenueCents: null,
  revenueChargeCount: null,
  cashShifts: [],
  cashShiftSchedules: [],
  cashMovements: [],
  reviewSales: [],
  tariffs: [],
  products: [],
  productCategories: [],
  discountRules: [],
  paymentMethods: [],
  clientGroups: [],
  notificationRules: [],
  bookingReservations: [],
  bookingLoading: false,
  bookingError: null,
  loading: LIVE_MODE,
  error: null,
  lastUpdatedAt: null,
  refreshRequestId: null,
  mapRefreshRequestId: null,
  mapRequestSequence: 0,
  mapRequestRevisions: {},
  mapAppliedRevision: 0,
  bookingRequestId: null,
};

export const refreshWorkspace = createAsyncThunk<WorkspaceSnapshot | void, void, { rejectValue: string }>(
  "workspace/refresh",
  async (_, { rejectWithValue }) => {
    if (!LIVE_MODE) {
      return;
    }
    try {
      const today = new Date();
      const moscowDate = getAnalyticsDateInputValue(today);
      const financePeriod = getAnalyticsPeriodBounds(moscowDate, moscowDate);
      today.setHours(0, 0, 0, 0);
      const tomorrow = new Date(today);
      tomorrow.setDate(tomorrow.getDate() + 1);
      const [backendPcs, backendClients, todayReservations, auditEvents, finance, cashShifts, groups, sales, tariffs, products, productCategories, discountRules, paymentMethods, cashShiftSchedules, clientGroups, notificationRules] = await Promise.all([
        api.listWorkstations(),
        api.listClients(),
        api.listReservations(today.toISOString(), tomorrow.toISOString()),
        api.listAuditEvents(),
        api.getAnalyticsFinance(financePeriod).catch(() => null),
        api.listCashShifts(),
        api.listWorkstationGroups(),
        api.listSales({ limit: 100 }),
        api.listTariffs(),
        api.listProducts(),
        api.listProductCategories(),
        api.listDiscountRules(),
        api.listPaymentMethods(),
        api.listCashShiftSchedules(),
        api.listClientGroups(),
        api.listNotificationRules(),
      ]);
      const openShift = cashShifts.find((shift) => shift.status === "open");
      const cashMovements = openShift ? await api.listCashMovements(openShift.id) : [];
      const groupNames = new Map(groups.map((group) => [group.id, group.name]));
      const clientNames = new Map(backendClients.map((client) => [client.id, client.nickname]));
      const tariffNames = new Map(tariffs.map((tariff) => [tariff.id, tariff.name]));
      const revenueCents = finance?.metrics.recognized_revenue_cents?.value_cents ?? null;
      return {
        workstations: backendPcs.map((pc) => {
          const session = pc.session_snapshot?.session;
          return toUiWorkstation(
            pc,
            pc.group_id ? groupNames.get(pc.group_id) : undefined,
            session?.client_id ? clientNames.get(session.client_id) : undefined,
            session?.tariff_id ? tariffNames.get(session.tariff_id) : undefined,
          );
        }),
        groups,
        clients: backendClients.map(toUiClient),
        reservations: todayReservations,
        auditEvents,
        revenueCents,
        revenueChargeCount: finance && revenueCents !== null
          ? finance.payment_methods.reduce(
              (count, method) => count + method.operation_count,
              0,
            )
          : null,
        cashShifts,
        cashShiftSchedules,
        cashMovements,
        reviewSales: sales.filter((sale) => sale.status === "needs_review"),
        tariffs,
        products,
        productCategories,
        discountRules,
        paymentMethods,
        clientGroups,
        notificationRules,
      } satisfies WorkspaceSnapshot;
    } catch (error) {
      return rejectWithValue(error instanceof ApiError ? error.message : "Не удалось обновить рабочие данные");
    }
  },
);

export const refreshMapWorkspace = createAsyncThunk<MapSnapshot | void, void, { rejectValue: string; state: RootState }>(
  "workspace/refreshMap",
  async (_, { getState, rejectWithValue }) => {
    if (!LIVE_MODE) {
      return;
    }
    try {
      const today = new Date();
      today.setHours(0, 0, 0, 0);
      const tomorrow = new Date(today);
      tomorrow.setDate(tomorrow.getDate() + 1);
      const [backendPcs, todayReservations] = await Promise.all([
        api.listWorkstations(),
        api.listReservations(today.toISOString(), tomorrow.toISOString()),
      ]);
      const state = getState().workspace;
      const groupNames = new Map(state.groups.map((group) => [group.id, group.name]));
      const clientNames = new Map(state.clients.map((client) => [client.id, client.nickname]));
      const tariffNames = new Map(state.tariffs.map((tariff) => [tariff.id, tariff.name]));
      return {
        workstations: backendPcs.map((pc) => {
          const session = pc.session_snapshot?.session;
          return toUiWorkstation(
            pc,
            pc.group_id ? groupNames.get(pc.group_id) : undefined,
            session?.client_id ? clientNames.get(session.client_id) : undefined,
            session?.tariff_id ? tariffNames.get(session.tariff_id) : undefined,
          );
        }),
        reservations: todayReservations,
      } satisfies MapSnapshot;
    } catch (error) {
      return rejectWithValue(error instanceof ApiError ? error.message : "Не удалось обновить рабочие данные");
    }
  },
);

export const refreshBookings = createAsyncThunk<
  Reservation[],
  { startAt: string; endAt: string },
  { rejectValue: string }
>(
  "workspace/refreshBookings",
  async ({ startAt, endAt }, { rejectWithValue }) => {
    try {
      return await api.listReservations(startAt, endAt);
    } catch (error) {
      return rejectWithValue(error instanceof ApiError ? error.message : "Не удалось обновить бронирования");
    }
  },
);

export const persistWorkstationPositions = createAsyncThunk<void, WorkstationMapChange[], { rejectValue: string }>(
  "workspace/persistWorkstationPositions",
  async (changes, { rejectWithValue }) => {
    try {
      await api.saveWorkstationMap(changes);
    } catch (error) {
      return rejectWithValue(error instanceof ApiError ? error.message : "Не удалось сохранить расстановку мест");
    }
  },
);

const workspaceSlice = createSlice({
  name: "workspace",
  initialState,
  reducers: {
    clearWorkspace(state) {
      state.workstations = [];
      state.groups = [];
      state.clients = [];
      state.reservations = [];
      state.auditEvents = [];
      state.cashShifts = [];
      state.cashShiftSchedules = [];
      state.cashMovements = [];
      state.reviewSales = [];
      state.tariffs = [];
      state.products = [];
      state.productCategories = [];
      state.discountRules = [];
      state.paymentMethods = [];
      state.clientGroups = [];
      state.notificationRules = [];
      state.bookingReservations = [];
      state.bookingLoading = false;
      state.bookingError = null;
      state.revenueCents = null;
      state.revenueChargeCount = null;
      state.error = null;
      state.loading = true;
      state.lastUpdatedAt = null;
      state.refreshRequestId = null;
      state.mapRefreshRequestId = null;
      state.mapRequestSequence = 0;
      state.mapRequestRevisions = {};
      state.mapAppliedRevision = 0;
      state.bookingRequestId = null;
    },
    applyWorkstationPositions(state, action: { payload: WorkstationMapChange[] }) {
      const positions = new Map(action.payload.map(({ workstationId, x, y }) => [workstationId, { x, y }]));
      for (const pc of state.workstations) {
        const position = positions.get(pc.id);
        if (position) pc.mapPosition = position;
      }
    },
    replaceWorkstations(state, action: { payload: Workstation[] }) {
      state.workstations = action.payload;
    },
  },
  extraReducers: (builder) => {
    builder
      .addCase(refreshWorkspace.pending, (state, action) => {
        state.refreshRequestId = action.meta.requestId;
        state.mapRefreshRequestId = action.meta.requestId;
        state.mapRequestSequence += 1;
        state.mapRequestRevisions[action.meta.requestId] = state.mapRequestSequence;
        state.loading = true;
      })
      .addCase(refreshWorkspace.fulfilled, (state, action) => {
        const revision = state.mapRequestRevisions[action.meta.requestId];
        delete state.mapRequestRevisions[action.meta.requestId];
        if (action.payload && revision !== undefined && revision > state.mapAppliedRevision) {
          state.workstations = action.payload.workstations;
          state.reservations = action.payload.reservations;
          state.mapAppliedRevision = revision;
        }
        if (state.refreshRequestId !== action.meta.requestId) return;
        if (action.payload) {
          state.groups = action.payload.groups;
          state.clients = action.payload.clients;
          state.auditEvents = action.payload.auditEvents;
          state.revenueCents = action.payload.revenueCents;
          state.revenueChargeCount = action.payload.revenueChargeCount;
          state.cashShifts = action.payload.cashShifts;
          state.cashShiftSchedules = action.payload.cashShiftSchedules;
          state.cashMovements = action.payload.cashMovements;
          state.reviewSales = action.payload.reviewSales;
          state.tariffs = action.payload.tariffs;
          state.products = action.payload.products;
          state.productCategories = action.payload.productCategories;
          state.discountRules = action.payload.discountRules;
          state.paymentMethods = action.payload.paymentMethods;
          state.clientGroups = action.payload.clientGroups;
          state.notificationRules = action.payload.notificationRules;
          state.lastUpdatedAt = new Date().toISOString();
        }
        state.loading = false;
        state.error = null;
      })
      .addCase(refreshWorkspace.rejected, (state, action) => {
        delete state.mapRequestRevisions[action.meta.requestId];
        if (state.refreshRequestId !== action.meta.requestId) return;
        state.loading = false;
        state.revenueCents = null;
        state.revenueChargeCount = null;
        state.error = action.payload ?? "Не удалось обновить рабочие данные";
      })
      .addCase(refreshMapWorkspace.pending, (state, action) => {
        state.mapRefreshRequestId = action.meta.requestId;
        state.mapRequestSequence += 1;
        state.mapRequestRevisions[action.meta.requestId] = state.mapRequestSequence;
      })
      .addCase(refreshMapWorkspace.fulfilled, (state, action) => {
        const revision = state.mapRequestRevisions[action.meta.requestId];
        delete state.mapRequestRevisions[action.meta.requestId];
        // Более ранний ответ применяет карту, пока более поздний запрос ещё в полёте;
        // после применения более нового ответа запоздавшие ответы игнорируются.
        if (revision === undefined || revision <= state.mapAppliedRevision) return;
        if (action.payload) {
          state.workstations = action.payload.workstations;
          state.reservations = action.payload.reservations;
          state.mapAppliedRevision = revision;
        }
        if (state.mapRefreshRequestId === action.meta.requestId) state.error = null;
      })
      .addCase(refreshMapWorkspace.rejected, (state, action) => {
        delete state.mapRequestRevisions[action.meta.requestId];
        if (state.mapRefreshRequestId !== action.meta.requestId) return;
        state.error = action.payload ?? "Не удалось обновить рабочие данные";
      })
      .addCase(refreshBookings.pending, (state, action) => {
        state.bookingRequestId = action.meta.requestId;
        state.bookingLoading = true;
        state.bookingError = null;
      })
      .addCase(refreshBookings.fulfilled, (state, action) => {
        if (state.bookingRequestId !== action.meta.requestId) return;
        state.bookingReservations = action.payload;
        state.bookingLoading = false;
        state.bookingError = null;
      })
      .addCase(refreshBookings.rejected, (state, action) => {
        if (state.bookingRequestId !== action.meta.requestId) return;
        state.bookingLoading = false;
        state.bookingError = action.payload ?? "Не удалось обновить бронирования";
      });
  },
});

export const { applyWorkstationPositions, clearWorkspace, replaceWorkstations } = workspaceSlice.actions;
export const selectWorkspace = (state: RootState) => state.workspace;
export default workspaceSlice.reducer;
