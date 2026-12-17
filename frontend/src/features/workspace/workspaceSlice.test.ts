import { configureStore } from "@reduxjs/toolkit";
import { afterEach, expect, it, vi } from "vitest";
import { api } from "../../app/api";
import type { BackendAnalyticsFinanceResponse } from "../../api";
import workspaceReducer, { refreshWorkspace } from "./workspaceSlice";

vi.mock("../../app/config", () => ({ LIVE_MODE: true }));

vi.mock("../../app/api", () => {
  const emptyList = () => Promise.resolve([]);
  return {
    api: {
      listWorkstations: emptyList,
      listClients: emptyList,
      listReservations: emptyList,
      listAuditEvents: emptyList,
      getAnalyticsFinance: vi.fn(),
      getRevenue: vi.fn().mockResolvedValue({ amount_cents: 500, charge_count: 7 }),
      listCashShifts: emptyList,
      listWorkstationGroups: emptyList,
      listSales: emptyList,
      listTariffs: emptyList,
      listProducts: emptyList,
      listProductCategories: emptyList,
      listDiscountRules: emptyList,
      listPaymentMethods: emptyList,
      listCashShiftSchedules: emptyList,
      listClientGroups: emptyList,
      listNotificationRules: emptyList,
    },
  };
});

afterEach(() => {
  vi.useRealTimers();
  vi.clearAllMocks();
});

function financeReport(cents: number | null): BackendAnalyticsFinanceResponse {
  const start = "2026-12-16T21:00:00.000Z";
  const end = "2026-12-17T21:00:00.000Z";
  const state = cents === null ? "not_available" : "available";
  return {
    api_version: "v2",
    period: {
      start_at: start, end_at: end, zone_key: null, workstation_key: null,
      tariff_key: null, client_group_key: null, payment_method_key: null,
      operation_type: null, product_key: null, operator_key: null,
    },
    comparison: {
      current_start_at: start, current_end_at: end,
      previous_start_at: "2026-12-15T21:00:00.000Z", previous_end_at: start,
      current_state: state,
    },
    flow: {
      recognized_revenue_cents: cents, payment_received_cents: cents,
      direct_payment_cents: cents, net_cash_received_cents: cents,
      deposit_top_up_revenue_cents: null, wallet_debit_cents: null,
      refunds_cents: null, adjustments_cents: null,
    },
    metrics: {
      recognized_revenue_cents: {
        value_cents: cents,
        state,
        metric_info: {
          key: "recognized_revenue_cents", label: "Выручка",
          description: "", formula: "", source: "",
        },
        comparison: null,
      },
    },
    payment_methods: cents ? [{
      key: "cash", amount_cents: cents, operation_count: 2,
      share_bps: 10_000, average_amount_cents: cents / 2, counter: 2, refunds_cents: 0,
    }] : [],
    sources: {},
    daily: [],
  };
}

it.each([
  ["2026-12-17T20:59:59Z", "2026-12-16T21:00:00.000Z", "2026-12-17T21:00:00.000Z"],
  ["2026-12-17T21:00:00Z", "2026-12-17T21:00:00.000Z", "2026-12-18T21:00:00.000Z"],
])("loads today's financial report for the Moscow day at %s", async (now, startAt, endAt) => {
  // Проверяет, что на московской полуночи меняется период и главная показывает итог отчёта.
  vi.useFakeTimers({ toFake: ["Date"] });
  vi.setSystemTime(new Date(now));
  vi.mocked(api.getAnalyticsFinance).mockResolvedValueOnce(financeReport(50_000));
  const store = configureStore({ reducer: workspaceReducer });

  await store.dispatch(refreshWorkspace()).unwrap();

  expect(api.getAnalyticsFinance).toHaveBeenCalledWith({ startAt, endAt });
  expect(store.getState()).toMatchObject({ revenueCents: 50_000, revenueChargeCount: 2 });
  expect(api.getRevenue).not.toHaveBeenCalled();
});

it.each(["error", "missing"] as const)("does not substitute charge totals when finance is %s", async (scenario) => {
  // Нулевой итог отличим от недоступного; сбой не оставляет прежнюю сумму или счётчик.
  const finance = vi.mocked(api.getAnalyticsFinance).mockResolvedValueOnce(financeReport(0));
  if (scenario === "error") finance.mockRejectedValueOnce(new Error("finance unavailable"));
  else finance.mockResolvedValueOnce(financeReport(null));
  const store = configureStore({ reducer: workspaceReducer });

  await store.dispatch(refreshWorkspace()).unwrap();
  expect(store.getState()).toMatchObject({ revenueCents: 0, revenueChargeCount: 0 });

  await store.dispatch(refreshWorkspace()).unwrap();
  expect(store.getState()).toMatchObject({ revenueCents: null, revenueChargeCount: null, error: null });
  expect(api.getRevenue).not.toHaveBeenCalled();
});
