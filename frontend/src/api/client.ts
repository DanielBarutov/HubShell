import { normalizePhoneQuery } from "./normalizers";
import type {
  BackendClientUpdateStatus,
  BackendBonusReport,
  BackendBonusProgram,
  BackendBonusWallet,
  BackendBonusOperation,
  BackendBonusGameQuote,
  BonusPurchaseConfirmation,
  BackendWorkstation,
  RelaySettings,
  BackendLockdownPolicy,
  BackendWorkstationGroup,
  WindowsRestrictions,
  WorkstationGroupPayload,
  BackendZoneWallpaper,
  BackendClient,
  BackendGuest,
  BackendBalanceOperation,
  ClientHistoryCursor,
  ClientHistoryKind,
  ClientHistoryPage,
  BackendPaymentPart,
  BackendV2Deposit,
  BackendEntitlement,
  BackendGuestSessionPayment,
  BackendGuestV2Access,
  BackendSession,
  BackendAuditEvent,
  BackendCommand,
  BackendDeviceCommand,
  BackendTariff,
  BackendDiscountRule,
  BackendQuote,
  BackendCatalogSnapshot,
  BackendProduct,
  BackendProductSale,
  BackendAnalyticsOverview,
  BackendAnalyticsFinanceResponse,
  BackendAnalyticsFinanceFilters,
  BackendFinanceJournal,
  FinanceJournalMetric,
  BackendAnalyticsV2Dashboard,
  BackendAnalyticsDrillDown,
  BackendClientAnalytics,
  BackendProductCategory,
  BackendPaymentMethod,
  BackendClientGroup,
  BackendNotificationRule,
  Reservation,
  ReservationWritePayload,
  ReservationAvailability,
  TokenResponse,
  BackendTransferOffer,
  BackendTransferResult,
  BackendRevenueSummary,
  BackendCashShift,
  BackendCashMovement,
  BackendCashApproval,
  BackendCashShiftSchedule,
  BackendLoyaltyGame,
  BackendLoyaltyProcess,
  BackendLoyaltyPromotion,
  LoyaltyProcessActivePayload,
  LoyaltyProcessPayload,
  LoyaltyPromotionPayload,
  BackendClientLoyalty,
  BackendGameSavesSettings,
  BackendWidgetNotification,
  WidgetNotificationPayload,
} from "./types";

export class ApiError extends Error {
  readonly status: number;
  readonly code?: string;

  constructor(status: number, message: string, code?: string) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.code = code;
  }
}

export class GameClubApi {
  private readonly baseUrl: string;
  private readonly analyticsBaseUrl: string;
  private accessToken: string | null = null;
  private refreshToken: string | null = null;
  private refreshInFlight: Promise<boolean> | null = null;
  private readonly sessionExpiredListeners = new Set<() => void>();
  private static readonly refreshStorageKey = "gameshell.refresh-token";

  constructor(baseUrl = import.meta.env.VITE_API_URL ?? "/api/v1") {
    this.baseUrl = baseUrl.replace(/\/$/, "");
    this.analyticsBaseUrl = `${this.baseUrl.replace(/\/api\/v1$/, "")}/api`;
  }

  async login(username: string, password: string): Promise<void> {
    this.clearSession();
    const token = await this.request<TokenResponse>("/auth/token", {
      method: "POST",
      body: JSON.stringify({ username, password }),
    });
    this.accessToken = token.access_token;
    this.refreshToken = token.refresh_token ?? null;
    this.persistRefreshToken();
  }

  async logout(): Promise<void> {
    // Revoke the replacement token if a refresh was already rotating it.
    await this.refreshInFlight;
    const refreshToken = this.refreshToken;
    this.clearSession();
    if (!refreshToken) return;
    await this.request<void>("/auth/logout", {
      method: "POST",
      body: JSON.stringify({ refresh_token: refreshToken }),
      signal: AbortSignal.timeout(8_000),
    }, false);
  }

  async restoreSession(): Promise<boolean> {
    if (!this.refreshToken) {
      try {
        this.refreshToken = window.localStorage.getItem(GameClubApi.refreshStorageKey);
      } catch {
        this.refreshToken = null;
      }
    }
    return this.refreshAccessToken();
  }

  onSessionExpired(listener: () => void): () => void {
    this.sessionExpiredListeners.add(listener);
    return () => this.sessionExpiredListeners.delete(listener);
  }

  clearSession(notify = false): void {
    this.accessToken = null;
    this.refreshToken = null;
    try {
      window.localStorage.removeItem(GameClubApi.refreshStorageKey);
    } catch {
      // Браузер может отключить хранилище настройками приватности.
    }
    if (notify) {
      for (const listener of this.sessionExpiredListeners) {
        listener();
      }
    }
  }

  private persistRefreshToken(): void {
    try {
      if (this.refreshToken) {
        window.localStorage.setItem(GameClubApi.refreshStorageKey, this.refreshToken);
      }
    } catch {
      // Сессия в памяти продолжает работать, если постоянное хранилище недоступно.
    }
  }

  get isAuthenticated(): boolean {
    return this.accessToken !== null;
  }

  async listWorkstations(): Promise<BackendWorkstation[]> {
    return this.request<BackendWorkstation[]>("/workstations");
  }

  async registerWorkstation(payload: {
    relay_settings?: RelaySettings | null;
    equipment_type?: "pc" | "xbox";
    device_id?: string;
    mac_address?: string;
    name: string;
    group_id: string | null;
    position: number | null;
    capabilities: string[];
  }): Promise<BackendWorkstation> {
    return this.request<BackendWorkstation>("/workstations", {
      method: "POST",
      body: JSON.stringify(payload),
    });
  }

  async disableWorkstation(workstationId: string, reason: string): Promise<BackendWorkstation> {
    return this.request<BackendWorkstation>(`/workstations/${workstationId}/disable`, {
      method: "POST",
      body: JSON.stringify({ reason }),
    });
  }

  async updateWorkstation(workstationId: string, payload: {
    relay_settings?: RelaySettings | null;
    name: string;
    mac_address: string | null;
    group_id: string | null;
    position: number | null;
  }): Promise<BackendWorkstation> {
    return this.request<BackendWorkstation>(`/workstations/${workstationId}`, {
      method: "PUT",
      body: JSON.stringify(payload),
    });
  }

  async saveWorkstationMap(positions: import("./types").WorkstationMapChange[]): Promise<void> {
    return this.request<void>("/workstations/map-layout", {
      method: "PUT",
      body: JSON.stringify({
        positions: positions.map(({ workstationId, x, y }) => ({ workstation_id: workstationId, x, y })),
      }),
    });
  }

  async enableWorkstation(workstationId: string): Promise<BackendWorkstation> {
    return this.request<BackendWorkstation>(`/workstations/${workstationId}/enable`, { method: "POST" });
  }

  async testWorkstationRelay(workstationId: string, state: "on" | "off"): Promise<{ state: "on" | "off" }> {
    return this.request(`/workstations/${workstationId}/relay/${state}`, { method: "POST" });
  }

  async deleteWorkstation(workstationId: string): Promise<void> {
    await this.request<void>(`/workstations/${workstationId}`, { method: "DELETE" });
  }

  async listWorkstationGroups(): Promise<BackendWorkstationGroup[]> {
    return this.request<BackendWorkstationGroup[]>("/workstation-groups");
  }

  async saveWorkstationGroup(
    groupId: string,
    payload: WorkstationGroupPayload,
  ): Promise<BackendWorkstationGroup> {
    return this.request<BackendWorkstationGroup>(`/workstation-groups/${encodeURIComponent(groupId)}`, {
      method: "PUT",
      body: JSON.stringify(payload),
    });
  }

  async createWorkstationGroup(payload: WorkstationGroupPayload): Promise<BackendWorkstationGroup> {
    return this.request<BackendWorkstationGroup>("/workstation-groups", {
      method: "POST",
      body: JSON.stringify(payload),
    });
  }

  async deleteWorkstationGroup(groupId: string): Promise<void> {
    await this.request<void>(`/workstation-groups/${encodeURIComponent(groupId)}`, { method: "DELETE" });
  }

  async uploadZoneWallpaper(groupId: string, file: File): Promise<BackendZoneWallpaper> {
    return this.request(`/workstation-groups/${encodeURIComponent(groupId)}/wallpaper`, {
      method: "PUT",
      headers: { "Content-Type": file.type },
      body: file,
    });
  }

  async getZoneWallpaper(groupId: string, wallpaperId: string): Promise<Blob> {
    return this.requestBlob(`/workstation-groups/${encodeURIComponent(groupId)}/wallpaper/${encodeURIComponent(wallpaperId)}`);
  }

  async clearZoneWallpaper(groupId: string): Promise<void> {
    return this.request(`/workstation-groups/${encodeURIComponent(groupId)}/wallpaper`, {
      method: "DELETE",
    });
  }

  async setWorkstationGroupManagerPassword(groupId: string, password: string): Promise<void> {
    await this.request<void>(`/workstation-groups/${encodeURIComponent(groupId)}/manager-password`, {
      method: "PUT",
      body: JSON.stringify({ password }),
    });
  }

  async setWorkstationGroupLockdownPolicy(groupId: string, policy: BackendLockdownPolicy): Promise<BackendWorkstationGroup> {
    return this.request<BackendWorkstationGroup>(`/workstation-groups/${encodeURIComponent(groupId)}/lockdown-policy`, {
      method: "PUT",
      body: JSON.stringify(policy),
    });
  }

  async setWindowsRestrictions(groupId: string, restrictions: WindowsRestrictions): Promise<BackendWorkstationGroup> {
    return this.request(`/workstation-groups/${encodeURIComponent(groupId)}/windows-restrictions`, {
      method: "PUT",
      body: JSON.stringify(restrictions),
    });
  }

  async setMaintenanceLift(groupId: string, enabled: boolean): Promise<BackendWorkstationGroup> {
    return this.request(`/workstation-groups/${encodeURIComponent(groupId)}/maintenance-lift`, {
      method: "PUT",
      body: JSON.stringify({ enabled }),
    });
  }

  async createTransferOffer(
    sessionId: string,
    targetWorkstationId: string,
    idempotencyKey: string,
  ): Promise<BackendTransferOffer> {
    return this.request<BackendTransferOffer>("/session-transfers/offers", {
      method: "POST",
      headers: { "Idempotency-Key": idempotencyKey },
      body: JSON.stringify({
        session_id: sessionId,
        target_workstation_id: targetWorkstationId,
      }),
    });
  }

  async interruptSession(
    sessionId: string,
    reason: string,
    idempotencyKey: string,
  ): Promise<BackendSession> {
    return this.request<BackendSession>(`/sessions/${sessionId}/interrupt`, {
      method: "POST",
      headers: { "Idempotency-Key": idempotencyKey },
      body: JSON.stringify({ reason }),
    });
  }

  async getTransferOffer(offerId: string): Promise<BackendTransferOffer> {
    return this.request<BackendTransferOffer>(`/session-transfers/offers/${offerId}`);
  }

  async confirmTransfer(offerId: string, idempotencyKey: string): Promise<BackendTransferResult> {
    return this.request<BackendTransferResult>(`/session-transfers/offers/${offerId}/confirm`, {
      method: "POST",
      headers: { "Idempotency-Key": idempotencyKey },
    });
  }

  async getTransferRestartStatus(offerId: string): Promise<BackendCommand> {
    return this.request<BackendCommand>(`/session-transfers/offers/${offerId}/restart`);
  }

  async getRevenue(startAt: string, endAt: string): Promise<BackendRevenueSummary> {
    const params = new URLSearchParams({ start_at: startAt, end_at: endAt });
    return this.request<BackendRevenueSummary>(`/billing/revenue?${params}`);
  }

  async listCashShifts(limit = 50): Promise<BackendCashShift[]> {
    const params = new URLSearchParams({ limit: String(limit) });
    return this.request<BackendCashShift[]>(`/cash-shifts?${params}`);
  }

  async openCashShift(
    payload: { register_id: string; opening_balance_cents: number },
    idempotencyKey: string,
  ): Promise<BackendCashShift> {
    return this.request<BackendCashShift>("/cash-shifts", {
      method: "POST",
      headers: { "Idempotency-Key": idempotencyKey },
      body: JSON.stringify(payload),
    });
  }

  async listCashMovements(shiftId: string, limit = 50): Promise<BackendCashMovement[]> {
    const params = new URLSearchParams({ limit: String(limit) });
    return this.request<BackendCashMovement[]>(`/cash-shifts/${shiftId}/movements?${params}`);
  }

  async recordCashMovement(
    shiftId: string,
    payload: {
      direction: BackendCashMovement["direction"];
      amount_cents: number;
      reason: string;
      reference_type?: string;
      reference_id?: string;
      approval_id?: string;
    },
    idempotencyKey: string,
  ): Promise<BackendCashMovement> {
    return this.request<BackendCashMovement>(`/cash-shifts/${shiftId}/movements`, {
      method: "POST",
      headers: { "Idempotency-Key": idempotencyKey },
      body: JSON.stringify(payload),
    });
  }

  async closeCashShift(
    shiftId: string,
    actualCloseCents: number,
    idempotencyKey: string,
    approvalId?: string,
  ): Promise<BackendCashShift> {
    return this.request<BackendCashShift>(`/cash-shifts/${shiftId}/close`, {
      method: "POST",
      headers: { "Idempotency-Key": idempotencyKey },
      body: JSON.stringify({ actual_close_cents: actualCloseCents, approval_id: approvalId }),
    });
  }

  async createCashApproval(
    shiftId: string,
    payload: { kind: BackendCashApproval["kind"]; target_key: string; reason: string },
    idempotencyKey: string,
  ): Promise<BackendCashApproval> {
    return this.request<BackendCashApproval>(`/cash-shifts/${shiftId}/approvals`, {
      method: "POST",
      headers: { "Idempotency-Key": idempotencyKey },
      body: JSON.stringify(payload),
    });
  }

  async dispatchWorkstationCommand(
    workstationId: string,
    commandType: string,
    payload: Record<string, unknown>,
    idempotencyKey: string,
  ): Promise<BackendCommand> {
    return this.request<BackendCommand>(`/workstations/${workstationId}/commands`, {
      method: "POST",
      headers: { "Idempotency-Key": idempotencyKey },
      body: JSON.stringify({ command_type: commandType, payload }),
    });
  }

  async getWorkstationCommand(workstationId: string, commandId: string): Promise<BackendCommand> {
    return this.request<BackendCommand>(`/workstations/${workstationId}/commands/${commandId}`);
  }

  async dispatchDeviceCommand(
    workstationId: string,
    commandType: BackendDeviceCommand["command_type"],
    idempotencyKey: string,
  ): Promise<BackendDeviceCommand> {
    return this.request<BackendDeviceCommand>(
      `/workstations/${workstationId}/device-commands`,
      {
        method: "POST",
        headers: { "Idempotency-Key": idempotencyKey },
        body: JSON.stringify({ command_type: commandType, payload: {} }),
      },
      true,
      `${this.baseUrl.replace(/\/api\/v1$/, "")}/api`,
    );
  }

  async searchClients(query: string, field: "nickname" | "phone"): Promise<BackendClient[]> {
    const normalizedQuery = field === "phone" ? normalizePhoneQuery(query) : query.trim();
    const params = new URLSearchParams({ q: normalizedQuery, field });
    return this.request<BackendClient[]>(`/clients/search?${params}`);
  }

  async listClients(): Promise<BackendClient[]> {
    return this.request<BackendClient[]>("/clients");
  }

  async createClient(payload: {
    nickname: string;
    phone?: string;
    discount_category?: string;
    client_group_id?: string;
  }): Promise<BackendClient> {
    return this.request<BackendClient>("/clients", {
      method: "POST",
      body: JSON.stringify(payload),
    });
  }

  async updateClient(
    clientId: string,
    payload: { nickname: string; phone?: string; discount_category?: string; client_group_id?: string },
  ): Promise<BackendClient> {
    return this.request<BackendClient>(`/clients/${clientId}`, {
      method: "PUT",
      body: JSON.stringify(payload),
    });
  }

  async deleteClient(clientId: string): Promise<void> {
    await this.request<void>(`/clients/${clientId}`, { method: "DELETE" });
  }

  async resetClientPassword(clientId: string): Promise<{ password_reset_required: boolean }> {
    return this.request<{ password_reset_required: boolean }>(`/clients/${clientId}/reset-password`, {
      method: "POST",
    });
  }

  async searchGuests(query: string, field: "nickname" | "phone"): Promise<BackendGuest[]> {
    const normalizedQuery = field === "phone" ? normalizePhoneQuery(query) : query.trim();
    const params = new URLSearchParams({ q: normalizedQuery, field });
    return this.request<BackendGuest[]>(`/guests/search?${params}`);
  }

  async listGuests(): Promise<BackendGuest[]> {
    return this.request<BackendGuest[]>("/guests");
  }

  async createGuest(payload: {
    nickname: string;
    phone?: string;
    discount_category?: string;
  }): Promise<BackendGuest> {
    return this.request<BackendGuest>("/guests", {
      method: "POST",
      body: JSON.stringify(payload),
    });
  }

  async getGuest(guestId: string): Promise<BackendGuest> {
    return this.request<BackendGuest>(`/guests/${guestId}`);
  }

  async listClientOperations(clientId: string, limit = 20): Promise<BackendBalanceOperation[]> {
    const params = new URLSearchParams({ limit: String(limit) });
    return this.request<BackendBalanceOperation[]>(`/clients/${clientId}/balance-operations?${params}`);
  }

  async listClientHistory(
    clientId: string,
    filters: {
      startAt: string;
      endAt: string;
      kind?: ClientHistoryKind;
      sessionId?: string;
      before?: ClientHistoryCursor;
    },
    signal?: AbortSignal,
  ): Promise<ClientHistoryPage> {
    const query = new URLSearchParams({ start_at: filters.startAt, end_at: filters.endAt });
    if (filters.kind) query.set("kind", filters.kind);
    if (filters.sessionId) query.set("session_id", filters.sessionId);
    if (filters.before) {
      query.set("before_at", filters.before.occurred_at);
      query.set("before_id", filters.before.id);
    }
    return this.request<ClientHistoryPage>(`/clients/${encodeURIComponent(clientId)}/history?${query}`, { signal });
  }

  async listAuditEvents(limit = 8): Promise<BackendAuditEvent[]> {
    const params = new URLSearchParams({ limit: String(limit) });
    return this.request<BackendAuditEvent[]>(`/audit/events?${params}`);
  }

  async topUp(
    clientId: string,
    payload: {
      amount_cents: number;
      bonus_amount: number;
      reason: string;
      payment_parts?: BackendPaymentPart[];
    },
    idempotencyKey: string,
    signal?: AbortSignal,
  ): Promise<BackendClient> {
    const response = await this.request<{ client: BackendClient }>(`/clients/${clientId}/top-up`, {
      method: "POST",
      signal,
      headers: { "Idempotency-Key": idempotencyKey },
      body: JSON.stringify(payload),
    });
    return response.client;
  }

  async createV2Deposit(
    clientId: string,
    payload: {
      session_id: string;
      device_id: string;
      amount_cents: number;
      currency: string;
      reason: string;
      payment_parts: BackendPaymentPart[];
      cash_shift_id?: string;
    },
    idempotencyKey: string,
    signal?: AbortSignal,
  ): Promise<BackendV2Deposit> {
    return this.request<BackendV2Deposit>(`/clients/${clientId}/v2-deposits`, {
      method: "POST",
      signal,
      headers: { "Idempotency-Key": idempotencyKey },
      body: JSON.stringify(payload),
    });
  }

  async getV2DepositDelivery(clientId: string, operationId: string, signal: AbortSignal): Promise<{ acknowledged: boolean }> {
    return this.request(`/clients/${clientId}/v2-deposits/${operationId}/delivery`, { signal });
  }

  async getClientUpdateStatus(signal?: AbortSignal): Promise<BackendClientUpdateStatus> {
    return this.request<BackendClientUpdateStatus>("/client-updates/current", { signal });
  }

  async retryClientUpdateCurrent(deploymentId: string, operationId: string, signal?: AbortSignal): Promise<void> {
    await this.request(`/client-updates/${encodeURIComponent(deploymentId)}/retry-current`, {
      method: "POST", body: JSON.stringify({ operation_id: operationId }), signal,
    });
  }

  async getBonusProgram(): Promise<BackendBonusProgram> {
    return this.request<BackendBonusProgram>("/bonus-program");
  }

  async updateBonusProgram(body: BackendBonusProgram, key: string): Promise<BackendBonusProgram> {
    return this.request<BackendBonusProgram>("/bonus-program", {
      method: "PUT", headers: { "Idempotency-Key": key }, body: JSON.stringify(body),
    });
  }

  async getBonusWallet(clientId: string): Promise<BackendBonusWallet> {
    return this.request<BackendBonusWallet>(`/clients/${clientId}/bonuses`);
  }

  async adjustBonus(clientId: string, amountCents: number, reason: string, key: string): Promise<BackendBonusOperation> {
    return this.request<BackendBonusOperation>(`/clients/${clientId}/bonus-adjustments`, {
      method: "POST", headers: { "Idempotency-Key": key }, body: JSON.stringify({ amount_cents: amountCents, reason }),
    });
  }

  async listBonusOperations(clientId: string, limit = 20): Promise<BackendBonusOperation[]> {
    return this.request<BackendBonusOperation[]>(`/clients/${clientId}/bonus-operations?limit=${limit}`);
  }

  async quoteEntitlement(clientId: string, tariffId: string, useBonus: boolean): Promise<BackendBonusGameQuote> {
    return this.request<BackendBonusGameQuote>(`/clients/${clientId}/entitlements/quote`, {
      method: "POST", body: JSON.stringify({ tariff_id: tariffId, use_bonus: useBonus }),
    });
  }

  async listClientEntitlements(clientId: string): Promise<BackendEntitlement[]> {
    return this.request<BackendEntitlement[]>(`/clients/${clientId}/entitlements`);
  }

  async purchaseEntitlement(
    clientId: string,
    tariffId: string,
    idempotencyKey: string,
    paymentParts: BackendPaymentPart[] = [],
    cashShiftId?: string,
    bonusConfirmation?: BonusPurchaseConfirmation,
    workstationId?: string,
  ): Promise<BackendEntitlement> {
    return this.request<BackendEntitlement>(`/clients/${clientId}/entitlements`, {
      method: "POST",
      headers: { "Idempotency-Key": idempotencyKey },
      body: JSON.stringify({ tariff_id: tariffId, payment_parts: paymentParts, cash_shift_id: cashShiftId, workstation_id: workstationId, ...bonusConfirmation }),
    });
  }

  async removeQueuedEntitlement(clientId: string, entitlementId: string, reason: string): Promise<BackendEntitlement> {
    return this.request(`/clients/${clientId}/entitlements/${entitlementId}/remove`, {
      method: "POST",
      body: JSON.stringify({ reason }),
    });
  }

  async activateEntitlement(clientId: string, entitlementId: string): Promise<BackendEntitlement> {
    return this.request<BackendEntitlement>(
      `/clients/${clientId}/entitlements/${entitlementId}/activate`,
      { method: "POST" },
    );
  }

  async reconcileEntitlement(clientId: string, entitlementId: string): Promise<BackendEntitlement> {
    return this.request<BackendEntitlement>(
      `/clients/${clientId}/entitlements/${entitlementId}/reconcile`,
      { method: "POST" },
    );
  }

  async confirmGuestSessionPayment(
    payload: {
      session_id?: string;
      reservation_id?: string;
      workstation_id: string;
      tariff_id: string;
      tariff_quantity?: number;
      guest_id?: string;
      guest_name?: string;
      cash_shift_id?: string;
      payment_parts: BackendPaymentPart[];
    },
    idempotencyKey: string,
  ): Promise<BackendGuestSessionPayment> {
    return this.request<BackendGuestSessionPayment>("/guest-payments", {
      method: "POST",
      headers: { "Idempotency-Key": idempotencyKey },
      body: JSON.stringify(payload),
    });
  }

  async confirmXboxSale(payload: Parameters<GameClubApi["confirmGuestSessionPayment"]>[0], idempotencyKey: string): Promise<BackendGuestSessionPayment> {
    return this.request<BackendGuestSessionPayment>("/xbox/sales", {
      method: "POST", headers: { "Idempotency-Key": idempotencyKey },
      body: JSON.stringify({workstation_id: payload.workstation_id, tariff_id: payload.tariff_id, tariff_quantity: payload.tariff_quantity, session_id: payload.session_id, cash_shift_id: payload.cash_shift_id, payment_parts: payload.payment_parts}),
    });
  }

  async stopXboxSession(sessionId: string): Promise<BackendSession & {relay_off_pending?: boolean}> {
    return this.request<BackendSession & {relay_off_pending?: boolean}>(`/xbox/sessions/${sessionId}/stop`, {method: "POST"});
  }

  async prepareGuestSessionAccess(paymentId: string): Promise<BackendGuestV2Access> {
    return this.request<BackendGuestV2Access>(`/guest-payments/${paymentId}/v2-access`, {
      method: "POST",
    });
  }


  async listReservations(startAt: string, endAt: string): Promise<Reservation[]> {
    const params = new URLSearchParams({ start_at: startAt, end_at: endAt });
    return this.request<Reservation[]>(`/reservations?${params}`);
  }

  async listTariffs(groupId?: string | null): Promise<BackendTariff[]> {
    const query = groupId === undefined
      ? ""
      : `?group_id=${encodeURIComponent(groupId ?? "")}`;
    return this.request<BackendTariff[]>(`/catalog/tariffs${query}`);
  }

  async listAvailableTariffs(
    groupId: string | null,
    audience: "all" | "guest" | "registered",
    options?: {
      equipmentType?: "pc" | "xbox";
      saleChannel?: "operator" | "self_service" | "both";
    },
  ): Promise<BackendTariff[]> {
    const params = new URLSearchParams({ audience });
    if (groupId) params.set("group_id", groupId);
    if (options?.equipmentType) params.set("equipment_type", options.equipmentType);
    if (options?.saleChannel) params.set("sale_channel", options.saleChannel);
    return this.request<BackendTariff[]>(`/catalog/available-tariffs?${params.toString()}`);
  }

  async createTariff(payload: {
    equipment_type?: "pc" | "xbox";
    name: string;
    group_id: string | null;
    duration_minutes: number;
    price_cents: number;
    valid_from: string;
    lifecycle: "draft" | "published";
    billing_mode?: "block" | "per_minute";
    price_per_minute_cents?: number;
    free_minutes?: number;
    time_restricted?: boolean;
    sale_window_start_minute?: number;
    sale_window_end_minute?: number;
    usage_window_start_minute?: number;
    usage_window_end_minute?: number;
    window_timezone?: string;
    audience?: "all" | "guest" | "registered";
  }): Promise<BackendTariff> {
    return this.request<BackendTariff>("/catalog/tariffs", {
      method: "POST",
      body: JSON.stringify(payload),
    });
  }

  async listProducts(): Promise<BackendProduct[]> {
    return this.request<BackendProduct[]>("/catalog/products");
  }

  async createProduct(payload: {
    name: string;
    category: string;
    price_cents: number;
    cost_price_cents?: number;
    stock_quantity?: number;
    active?: boolean;
  }): Promise<BackendProduct> {
    return this.request<BackendProduct>("/catalog/products", {
      method: "POST",
      body: JSON.stringify(payload),
    });
  }

  async updateProduct(
    productId: string,
    payload: { name: string; category: string; price_cents: number; cost_price_cents: number; stock_quantity: number; active: boolean },
  ): Promise<BackendProduct> {
    return this.request<BackendProduct>(`/catalog/products/${productId}`, {
      method: "PUT",
      body: JSON.stringify(payload),
    });
  }

  async deleteProduct(productId: string): Promise<void> {
    await this.request<void>(`/catalog/products/${productId}`, { method: "DELETE" });
  }

  async sellProduct(
    payload: {
      product_id: string;
      quantity: number;
      client_id?: string;
      payment_method: "balance" | "cash" | "transfer" | "mixed";
      cash_shift_id?: string;
      payment_parts?: BackendPaymentPart[];
    },
    idempotencyKey: string,
  ): Promise<BackendProductSale> {
    return this.request<BackendProductSale>("/sales", {
      method: "POST",
      headers: { "Idempotency-Key": idempotencyKey },
      body: JSON.stringify(payload),
    });
  }

  async reconcileSale(saleId: string): Promise<BackendProductSale> {
    return this.request<BackendProductSale>(`/sales/${saleId}/reconcile`, { method: "POST" });
  }

  async retryGuestPayment(paymentId: string): Promise<BackendGuestSessionPayment> {
    return this.request<BackendGuestSessionPayment>(`/guest-payments/${paymentId}/retry`, {
      method: "POST",
    });
  }

  async listSales(params: { startAt?: string; endAt?: string; clientId?: string; limit?: number } = {}): Promise<BackendProductSale[]> {
    const query = new URLSearchParams();
    if (params.startAt) query.set("start_at", params.startAt);
    if (params.endAt) query.set("end_at", params.endAt);
    if (params.clientId) query.set("client_id", params.clientId);
    query.set("limit", String(params.limit ?? 100));
    return this.request<BackendProductSale[]>(`/sales?${query}`);
  }

  async getAnalyticsOverview(startAt: string, endAt: string, limit = 10): Promise<BackendAnalyticsOverview> {
    const query = new URLSearchParams({ start_at: startAt, end_at: endAt, limit: String(limit) });
    return this.request<BackendAnalyticsOverview>(`/analytics/overview?${query}`);
  }

  async getBonusReport(startAt: string, endAt: string): Promise<BackendBonusReport> {
    const query = new URLSearchParams({ start_at: startAt, end_at: endAt });
    return this.request<BackendBonusReport>(`/analytics/bonuses?${query}`, undefined, true, this.analyticsBaseUrl);
  }

  async getAnalyticsFinance(params: {
    startAt: string;
    endAt: string;
    equipmentType?: "pc" | "xbox";
    zoneKey?: string;
    workstationKey?: string;
    tariffKey?: string;
    clientGroupKey?: string;
    paymentMethodKey?: string;
    operationType?: string;
    productKey?: string;
    operatorKey?: string;
  }): Promise<BackendAnalyticsFinanceResponse> {
    const query = new URLSearchParams({ start_at: params.startAt, end_at: params.endAt });
    const filters: Array<[string, string | undefined]> = [
      ["equipment_type", params.equipmentType],
      ["zone_key", params.zoneKey],
      ["workstation_key", params.workstationKey],
      ["tariff_key", params.tariffKey],
      ["client_group_key", params.clientGroupKey],
      ["payment_method_key", params.paymentMethodKey],
      ["operation_type", params.operationType],
      ["product_key", params.productKey],
      ["operator_key", params.operatorKey],
    ];
    for (const [key, value] of filters) {
      if (value) query.set(key, value);
    }
    return this.request<BackendAnalyticsFinanceResponse>(
      `/analytics/finance?${query}`,
      {},
      true,
      this.analyticsBaseUrl,
    );
  }

  async getFinanceJournal(
    period: BackendAnalyticsFinanceFilters,
    metric: FinanceJournalMetric,
    offset: number,
    limit: number,
  ): Promise<BackendFinanceJournal> {
    const query = new URLSearchParams({ metric, offset: String(offset), limit: String(limit) });
    for (const [key, value] of Object.entries(period)) {
      if (value) query.set(key, value);
    }
    return this.request<BackendFinanceJournal>(
      `/analytics/finance/journal?${query}`, undefined, true, this.analyticsBaseUrl,
    );
  }

  async getAnalyticsDashboard(params: {
    startAt: string;
    endAt: string;
    equipmentType?: "pc" | "xbox";
    zoneKey?: string;
    workstationKey?: string;
    tariffKey?: string;
    clientGroupKey?: string;
    paymentMethodKey?: string;
    operationType?: string;
    categoryKey?: string;
    productKey?: string;
    operatorKey?: string;
    comparison?: boolean;
  }): Promise<BackendAnalyticsV2Dashboard> {
    const query = this.analyticsQuery(params);
    if (params.comparison !== false) query.set("comparison", "previous_equal_period");
    return this.request<BackendAnalyticsV2Dashboard>(
      `/analytics/dashboard?${query}`,
      {},
      true,
      this.analyticsBaseUrl,
    );
  }

  async getAnalyticsDrillDown(params: {
    startAt: string;
    endAt: string;
    equipmentType?: "pc" | "xbox";
    zoneKey?: string;
    workstationKey?: string;
    tariffKey?: string;
    clientGroupKey?: string;
    paymentMethodKey?: string;
    operationType?: string;
    categoryKey?: string;
    productKey?: string;
    operatorKey?: string;
    limit?: number;
  }): Promise<BackendAnalyticsDrillDown> {
    const query = this.analyticsQuery(params);
    if (params.limit !== undefined) query.set("limit", String(params.limit));
    return this.request<BackendAnalyticsDrillDown>(
      `/analytics/drill-down?${query}`,
      {},
      true,
      this.analyticsBaseUrl,
    );
  }

  private analyticsQuery(params: {
    startAt: string;
    endAt: string;
    equipmentType?: "pc" | "xbox";
    zoneKey?: string;
    workstationKey?: string;
    tariffKey?: string;
    clientGroupKey?: string;
    paymentMethodKey?: string;
    operationType?: string;
    categoryKey?: string;
    productKey?: string;
    operatorKey?: string;
  }): URLSearchParams {
    const query = new URLSearchParams({ start_at: params.startAt, end_at: params.endAt });
    const filters: Array<[string, string | undefined]> = [
      ["equipment_type", params.equipmentType],
      ["zone_key", params.zoneKey],
      ["workstation_key", params.workstationKey],
      ["tariff_key", params.tariffKey],
      ["client_group_key", params.clientGroupKey],
      ["payment_method_key", params.paymentMethodKey],
      ["operation_type", params.operationType],
      ["category_key", params.categoryKey],
      ["product_key", params.productKey],
      ["operator_key", params.operatorKey],
    ];
    for (const [key, value] of filters) if (value) query.set(key, value);
    return query;
  }

  async downloadAnalyticsCsv(startAt: string, endAt: string, limit = 10): Promise<Blob> {
    const query = new URLSearchParams({ start_at: startAt, end_at: endAt, limit: String(limit) });
    return this.requestBlob(`/analytics/overview.csv?${query}`);
  }

  async getClientAnalytics(clientId: string, startAt: string, endAt: string, limit = 10): Promise<BackendClientAnalytics> {
    const query = new URLSearchParams({ start_at: startAt, end_at: endAt, limit: String(limit) });
    return this.request<BackendClientAnalytics>(`/analytics/clients/${clientId}?${query}`);
  }

  async listProductCategories(): Promise<BackendProductCategory[]> {
    return this.request<BackendProductCategory[]>("/catalog/categories");
  }

  async listPaymentMethods(): Promise<BackendPaymentMethod[]> {
    return this.request<BackendPaymentMethod[]>("/payment-methods");
  }

  async listClientGroups(): Promise<BackendClientGroup[]> {
    return this.request<BackendClientGroup[]>("/client-groups");
  }

  async createClientGroup(payload: Omit<BackendClientGroup, "updated_at" | "is_default"> & { is_default?: boolean }): Promise<BackendClientGroup> {
    return this.request<BackendClientGroup>("/client-groups", { method: "POST", body: JSON.stringify(payload) });
  }

  async updateClientGroup(groupId: string, payload: Omit<BackendClientGroup, "id" | "updated_at" | "is_default"> & { is_default?: boolean }): Promise<BackendClientGroup> {
    return this.request<BackendClientGroup>(`/client-groups/${encodeURIComponent(groupId)}`, { method: "PUT", body: JSON.stringify({ id: groupId, ...payload }) });
  }

  async deleteClientGroup(groupId: string): Promise<void> {
    await this.request<void>(`/client-groups/${encodeURIComponent(groupId)}`, { method: "DELETE" });
  }

  async listNotificationRules(): Promise<BackendNotificationRule[]> {
    return this.request<BackendNotificationRule[]>("/notification-rules");
  }

  async createNotificationRule(payload: Omit<BackendNotificationRule, "id" | "created_at" | "updated_at">): Promise<BackendNotificationRule> {
    return this.request<BackendNotificationRule>("/notification-rules", { method: "POST", body: JSON.stringify(payload) });
  }

  async updateNotificationRule(ruleId: string, payload: Omit<BackendNotificationRule, "id" | "created_at" | "updated_at">): Promise<BackendNotificationRule> {
    return this.request<BackendNotificationRule>(`/notification-rules/${encodeURIComponent(ruleId)}`, { method: "PUT", body: JSON.stringify(payload) });
  }

  async deleteNotificationRule(ruleId: string): Promise<void> {
    await this.request<void>(`/notification-rules/${encodeURIComponent(ruleId)}`, { method: "DELETE" });
  }

  async createPaymentMethod(payload: {
    key: string;
    name: string;
    active: boolean;
    sort_order: number;
  }): Promise<BackendPaymentMethod> {
    return this.request<BackendPaymentMethod>("/payment-methods", {
      method: "POST",
      body: JSON.stringify(payload),
    });
  }

  async updatePaymentMethod(
    methodId: string,
    payload: { key: string; name: string; active: boolean; sort_order: number },
  ): Promise<BackendPaymentMethod> {
    return this.request<BackendPaymentMethod>(`/payment-methods/${encodeURIComponent(methodId)}`, {
      method: "PUT",
      body: JSON.stringify(payload),
    });
  }

  async deletePaymentMethod(methodId: string): Promise<void> {
    await this.request<void>(`/payment-methods/${encodeURIComponent(methodId)}`, { method: "DELETE" });
  }

  async createProductCategory(payload: { id?: string; name: string; kind: BackendProductCategory["kind"] }): Promise<BackendProductCategory> {
    return this.request<BackendProductCategory>("/catalog/categories", {
      method: "POST",
      body: JSON.stringify(payload),
    });
  }

  async updateProductCategory(categoryId: string, payload: { name: string; kind: BackendProductCategory["kind"] }): Promise<BackendProductCategory> {
    return this.request<BackendProductCategory>(`/catalog/categories/${encodeURIComponent(categoryId)}`, {
      method: "PUT",
      body: JSON.stringify(payload),
    });
  }

  async deleteProductCategory(categoryId: string): Promise<void> {
    await this.request<void>(`/catalog/categories/${encodeURIComponent(categoryId)}`, { method: "DELETE" });
  }

  async listCashShiftSchedules(): Promise<BackendCashShiftSchedule[]> {
    return this.request<BackendCashShiftSchedule[]>("/cash-shifts/schedules");
  }

  async listLoyaltyGames(): Promise<BackendLoyaltyGame[]> {
    return this.request<BackendLoyaltyGame[]>("/loyalty/games");
  }

  async listLoyaltyProcesses(): Promise<BackendLoyaltyProcess[]> {
    return this.request<BackendLoyaltyProcess[]>("/loyalty/processes");
  }

  async createLoyaltyProcess(payload: LoyaltyProcessPayload): Promise<BackendLoyaltyProcess> {
    return this.request<BackendLoyaltyProcess>("/loyalty/processes", {
      method: "POST",
      body: JSON.stringify(payload),
    });
  }

  async updateLoyaltyProcess(
    processId: string,
    payload: LoyaltyProcessActivePayload,
  ): Promise<BackendLoyaltyProcess> {
    return this.request<BackendLoyaltyProcess>(`/loyalty/processes/${encodeURIComponent(processId)}`, {
      method: "PUT",
      body: JSON.stringify(payload),
    });
  }

  async listLoyaltyPromotions(): Promise<BackendLoyaltyPromotion[]> {
    return this.request<BackendLoyaltyPromotion[]>("/loyalty/promotions");
  }

  async createLoyaltyPromotion(payload: LoyaltyPromotionPayload): Promise<BackendLoyaltyPromotion> {
    return this.request<BackendLoyaltyPromotion>("/loyalty/promotions", {
      method: "POST",
      body: JSON.stringify(payload),
    });
  }

  async updateLoyaltyPromotion(
    promotionId: string,
    payload: LoyaltyPromotionPayload,
  ): Promise<BackendLoyaltyPromotion> {
    return this.request<BackendLoyaltyPromotion>(`/loyalty/promotions/${encodeURIComponent(promotionId)}`, {
      method: "PUT",
      body: JSON.stringify(payload),
    });
  }

  async getClientLoyalty(clientId: string): Promise<BackendClientLoyalty> {
    return this.request<BackendClientLoyalty>(`/clients/${encodeURIComponent(clientId)}/loyalty`);
  }

  async getGameSavesSettings(): Promise<BackendGameSavesSettings> {
    return this.request<BackendGameSavesSettings>("/game-saves/settings");
  }

  async updateGameSavesSettings(settings: BackendGameSavesSettings): Promise<BackendGameSavesSettings> {
    return this.request<BackendGameSavesSettings>("/game-saves/settings", {
      method: "PUT",
      body: JSON.stringify(settings),
    });
  }

  async getWidgetNotifications(): Promise<BackendWidgetNotification[]> {
    return this.request<BackendWidgetNotification[]>("/widget-notifications");
  }

  async createWidgetNotification(payload: WidgetNotificationPayload): Promise<BackendWidgetNotification> {
    return this.request<BackendWidgetNotification>("/widget-notifications", {
      method: "POST",
      body: JSON.stringify(payload),
    });
  }

  async updateWidgetNotification(
    notificationId: string,
    payload: WidgetNotificationPayload,
  ): Promise<BackendWidgetNotification> {
    return this.request<BackendWidgetNotification>(`/widget-notifications/${encodeURIComponent(notificationId)}`, {
      method: "PUT",
      body: JSON.stringify(payload),
    });
  }

  async deleteWidgetNotification(notificationId: string): Promise<void> {
    await this.request<void>(`/widget-notifications/${encodeURIComponent(notificationId)}`, {
      method: "DELETE",
    });
  }

  async saveCashShiftSchedule(registerId: string, payload: Omit<BackendCashShiftSchedule, "register_id">): Promise<BackendCashShiftSchedule> {
    return this.request<BackendCashShiftSchedule>(`/cash-shifts/schedules/${encodeURIComponent(registerId)}`, {
      method: "PUT",
      body: JSON.stringify({ register_id: registerId, ...payload }),
    });
  }

  async publishTariff(tariffId: string): Promise<BackendTariff> {
    return this.request<BackendTariff>(`/catalog/tariffs/${tariffId}/publish`, { method: "POST" });
  }

  async archiveTariff(tariffId: string): Promise<BackendTariff> {
    return this.request<BackendTariff>(`/catalog/tariffs/${tariffId}/archive`, { method: "POST" });
  }

  async restoreTariff(tariffId: string): Promise<BackendTariff> {
    return this.request<BackendTariff>(`/catalog/tariffs/${tariffId}/restore`, { method: "POST" });
  }

  async listDiscountRules(): Promise<BackendDiscountRule[]> {
    return this.request<BackendDiscountRule[]>("/catalog/discount-rules");
  }

  async createDiscountRule(payload: {
    category: string;
    percent_bps: number;
    priority: number;
    valid_from: string;
  }): Promise<BackendDiscountRule> {
    return this.request<BackendDiscountRule>("/catalog/discount-rules", {
      method: "POST",
      body: JSON.stringify(payload),
    });
  }

  async getCatalogSnapshot(): Promise<BackendCatalogSnapshot> {
    return this.request<BackendCatalogSnapshot>("/catalog/snapshot");
  }

  async quote(
    durationMinutes: number,
    groupId: string | null,
    moment: string,
    discountCategory: string | null = null,
    audience: "all" | "guest" | "registered" = "all",
  ): Promise<BackendQuote> {
    return this.request<BackendQuote>("/catalog/quote", {
      method: "POST",
      body: JSON.stringify({
        duration_minutes: durationMinutes,
        group_id: groupId,
        moment,
        discount_category: discountCategory,
        audience,
      }),
    });
  }

  async createReservation(
    payload: ReservationWritePayload,
    idempotencyKey: string,
  ): Promise<Reservation> {
    return this.request<Reservation>("/reservations", {
      method: "POST",
      headers: { "Idempotency-Key": idempotencyKey },
      body: JSON.stringify(payload),
    });
  }

  async checkReservationAvailability(
    payload: Pick<ReservationWritePayload, "workstation_ids" | "start_at" | "end_at">,
  ): Promise<ReservationAvailability> {
    return this.request<ReservationAvailability>("/reservations/check-availability", {
      method: "POST",
      body: JSON.stringify(payload),
    });
  }

  async deleteReservation(reservationId: string): Promise<void> {
    return this.request<void>(`/reservations/${reservationId}`, { method: "DELETE" });
  }

  async cancelReservation(reservationId: string): Promise<Reservation> {
    return this.request<Reservation>(`/reservations/${reservationId}/cancel`, {
      method: "POST",
    });
  }

  async getReservation(reservationId: string): Promise<Reservation> {
    return this.request<Reservation>(`/reservations/${reservationId}`);
  }

  async updateReservation(
    reservationId: string,
    payload: ReservationWritePayload,
  ): Promise<Reservation> {
    return this.request<Reservation>(`/reservations/${reservationId}`, {
      method: "PATCH",
      body: JSON.stringify(payload),
    });
  }

  async activateReservation(reservationId: string): Promise<Reservation> {
    return this.request<Reservation>(`/reservations/${reservationId}/activate`, {
      method: "POST",
    });
  }

  async completeReservation(reservationId: string): Promise<Reservation> {
    return this.request<Reservation>(`/reservations/${reservationId}/complete`, {
      method: "POST",
    });
  }

  async markNoShowReservation(reservationId: string): Promise<Reservation> {
    return this.request<Reservation>(`/reservations/${reservationId}/no-show`, {
      method: "POST",
    });
  }

  private async request<T>(path: string, init: RequestInit = {}, retry = true, baseUrl = this.baseUrl): Promise<T> {
    const headers = new Headers(init.headers);
    if (!headers.has("Content-Type")) headers.set("Content-Type", "application/json");
    const response = await this.requestResponse(path, { ...init, headers }, baseUrl, retry);
    if (response.status === 204) {
      return undefined as T;
    }
    return (await response.json()) as T;
  }

  private async requestBlob(path: string): Promise<Blob> {
    const response = await this.requestResponse(path);
    return response.blob();
  }

  private async requestResponse(path: string, init: RequestInit = {}, baseUrl = this.baseUrl, retry = true): Promise<Response> {
    const headers = new Headers(init.headers);
    if (this.accessToken) {
      headers.set("Authorization", `Bearer ${this.accessToken}`);
    }
    const response = await fetch(`${baseUrl}${path}`, { ...init, headers });
    if (response.status === 401 && retry && this.refreshToken && path !== "/auth/refresh") {
      if (await this.refreshAccessToken()) {
        return this.requestResponse(path, init, baseUrl, false);
      }
    } else if (response.status === 401 && (this.accessToken || this.refreshToken)) {
      this.clearSession(true);
    }
    if (!response.ok) {
      const body = (await response.json().catch(() => ({}))) as {
        message?: string;
        detail?: string;
        code?: string;
      };
      throw new ApiError(
        response.status,
        body.message ?? body.detail ?? "Не удалось выполнить запрос",
        body.code,
      );
    }
    return response;
  }

  private async refreshAccessToken(): Promise<boolean> {
    if (!this.refreshToken) {
      return false;
    }
    if (!this.refreshInFlight) {
      const refreshToken = this.refreshToken;
      this.refreshInFlight = (async () => {
        try {
          const response = await fetch(`${this.baseUrl}/auth/refresh`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ refresh_token: refreshToken }),
            signal: AbortSignal.timeout(8_000),
          });
          if (response.status === 401) {
            this.clearSession(true);
            return false;
          }
          if (!response.ok) {
            return false;
          }
          const token = (await response.json()) as TokenResponse;
          if (!token.access_token || !token.refresh_token) {
            return false;
          }
          this.accessToken = token.access_token;
          this.refreshToken = token.refresh_token;
          this.persistRefreshToken();
          return true;
        } catch {
          // Временный сбой сети или backend не должен завершать действующую сессию.
          return false;
        }
      })().finally(() => {
        this.refreshInFlight = null;
      });
    }
    return this.refreshInFlight;
  }
}
