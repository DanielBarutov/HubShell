export type RelaySettings = { ip: string; port: number; deviceid: string };

export type MapPosition = { x: number; y: number };

export type WorkstationMapChange = MapPosition & { workstationId: string };

export type BackendWorkstation = {
  relay_off_pending?: boolean;
  transfer_reserved?: boolean;
  relay_settings?: RelaySettings | null;
  id: string;
  device_id: string | null;
  equipment_type?: "pc" | "xbox";
  mac_address: string | null;
  installation_bound: boolean;
  name: string;
  group_id: string | null;
  position: number | null;
  map_position?: MapPosition | null;
  status: "unknown" | "online" | "stale" | "offline" | "disabled";
  last_seen_at: string | null;
  client_version: string | null;
  disabled_reason: string | null;
  capabilities?: string[];
  theme: "standard" | "vip" | "neon" | "minimal";
  archived_at?: string | null;
  active_session_id?: string | null;
  active_session_status?: string | null;
  session_server_time?: string | null;
  session_snapshot?: BackendSessionSnapshot | null;
  windows_restrictions_applied_version?: string | null;
  windows_restrictions_failed_version?: string | null;
  windows_restrictions_failed_reason?: string | null;
};

export type WindowsRestrictions = {
  lock_wallpaper: boolean;
  lock_theme: boolean;
  read_only_desktop: boolean;
  restore_shortcut_layout: boolean;
  block_chrome_downloads: boolean;
  clean_chrome_profile: boolean;
};

export type BackendLockdownPolicy = {
  deployment_mode: "app_gate" | "assigned_access" | "shell_launcher";
  shell_enabled: boolean;
  user_self_login_enabled: boolean;
  lock_after_session: boolean;
  restart_after_session: boolean;
  hidden_drives: string[];
  block_external_storage: boolean;
  disable_start_menu: boolean;
  disable_desktop_switching: boolean;
  blocked_window_rules: string[];
  allowed_application_ids: string[];
  version: number;
};

export type BackendZoneWallpaper = {
  id: string;
  sha256: string;
  media_type: "image/jpeg" | "image/png";
};

export type BackendWorkstationGroup = {
  id: string;
  name: string;
  theme: "standard" | "vip" | "neon" | "minimal";
  accent_color?: string | null;
  per_minute_price_cents: number;
  updated_at: string | null;
  lockdown_policy?: BackendLockdownPolicy;
  wallpaper?: BackendZoneWallpaper | null;
  windows_restrictions?: WindowsRestrictions;
  windows_restrictions_version?: string;
  maintenance_lift_enabled?: boolean;
};

export type WorkstationGroupPayload = Pick<
  BackendWorkstationGroup,
  "name" | "theme" | "per_minute_price_cents" | "accent_color"
>;

export type BackendClient = {
  id: string;
  nickname: string;
  phone: string | null;
  discount_category: string | null;
  balance_cents: number;
  balance_bonus: number;
  created_at: string;
  updated_at: string;
  client_group_id?: string | null;
};

export type BackendGuest = {
  id: string;
  nickname: string;
  phone: string | null;
  discount_category: string | null;
  created_at: string;
  updated_at: string;
};

export type BackendBalanceOperation = {
  id: string;
  client_id: string;
  operation_type: "top_up" | "debit";
  amount_cents: number;
  bonus_amount: number;
  reason: string;
  actor_id: string;
  idempotency_key: string;
  created_at: string;
  payment_parts: BackendPaymentPart[];
};

export type ClientHistoryKind = "top_up" | "debit" | "minutes" | "session" | "product_sale" | "package_purchase";

export type ClientHistoryCursor = { occurred_at: string; id: string };

export type ClientHistoryEntry = ClientHistoryCursor & {
  kind: ClientHistoryKind;
  amount_cents: number | null;
  session_id: string | null;
  operation_count: number;
  reason: string | null;
  actor_id: string | null;
  payment_parts: BackendPaymentPart[];
  session_started_at: string | null;
  session_ended_at: string | null;
  session_status: string | null;
  workstation_id: string | null;
  tariff_id: string | null;
  product_name: string | null;
  quantity: number | null;
  duration_minutes: number | null;
  bonus_amount_cents: number | null;
};

export type ClientHistoryPage = {
  items: ClientHistoryEntry[];
  next_cursor: ClientHistoryCursor | null;
};

export type BackendPaymentPart = {
  method: string;
  amount_cents: number;
  reference?: string | null;
};

/** Результат server-side пополнения активной автономной сессии. */
export type BackendV2Deposit = {
  payment_operation_id: string;
  balance_operation_id: string;
  client_delivery_event_id: string;
  confirmed_domain_event_id: string;
  amount_delta_cents: number;
  currency: string;
  accepted_at: string;
  delivery_status: "pending_delivery";
  is_duplicate: boolean;
};

export type BackendEntitlement = {
  bonus_amount_cents?: number;
  bonus_requested?: boolean;
  id: string;
  client_id: string;
  tariff_id: string;
  zone_id: string | null;
  duration_minutes: number;
  remaining_minutes: number;
  price_cents: number;
  queue_position: number;
  status: "queued" | "active" | "exhausted" | "burned";
  idempotency_key: string;
  purchased_at: string;
  activated_at: string | null;
  ended_at: string | null;
  burn_reason: string | null;
  payment_parts: BackendPaymentPart[];
  cash_shift_id: string | null;
  settlement_status?: "pending" | "settled" | "needs_review";
  settlement_error?: string | null;
  settlement_attempts?: number;
  next_settlement_attempt_at?: string | null;
  time_restricted?: boolean;
  sale_window_start_minute?: number | null;
  sale_window_end_minute?: number | null;
  usage_window_start_minute?: number | null;
  usage_window_end_minute?: number | null;
  window_timezone?: string | null;
  audience?: "all" | "guest" | "registered";
};

export type BackendGuestSessionPayment = {
  session_id: string | null;
  id: string;
  workstation_id: string;
  tariff_id: string;
  tariff_quantity: number;
  guest_id: string | null;
  guest_name: string;
  total_price_cents: number;
  payment_parts: BackendPaymentPart[];
  cash_shift_id: string;
  status: "pending" | "confirmed" | "needs_review";
  idempotency_key: string;
  created_at: string;
  attempts: number;
  next_attempt_at: string;
  settlement_error: string | null;
};

export type BackendGuestV2Access = {
  payment_id: string;
  grant_id: string;
  status: "pending" | "redeemed";
  expires_at: string;
};

export type BackendAuditEvent = {
  id: string;
  actor_id: string | null;
  action: string;
  resource_path: string;
  outcome: "success" | "failure" | "retryable" | "needs_review" | "cancelled" | "pending";
  status_code: number;
  request_id: string | null;
  created_at: string;
};

export type BackendCommand = {
  id: string;
  workstation_id: string;
  command_type: string;
  payload: Record<string, unknown>;
  idempotency_key: string;
  status: "queued" | "acknowledged" | "failed" | "expired";
  created_at: string;
  expires_at: string;
  acknowledged_at: string | null;
  acknowledgement_message: string | null;
};

export type BackendDeviceCommand = {
  id: string;
  workstation_id: string;
  command_type: "display.lock" | "system.restart";
  status: "queued" | "acknowledged" | "failed" | "expired";
  expires_at: string;
};

export type BackendTariff = {
  equipment_type?: "pc" | "xbox";
  id: string;
  name: string;
  group_id: string | null;
  duration_minutes: number;
  price_cents: number;
  valid_from: string;
  valid_to: string | null;
  active: boolean;
  tariff_key: string;
  version: number;
  lifecycle: "draft" | "published" | "archived";
  billing_mode: "block" | "per_minute";
  price_per_minute_cents: number;
  free_minutes: number;
  time_restricted?: boolean;
  sale_window_start_minute?: number | null;
  sale_window_end_minute?: number | null;
  usage_window_start_minute?: number | null;
  usage_window_end_minute?: number | null;
  window_timezone?: string | null;
  audience?: "all" | "guest" | "registered";
  sale_channel?: "operator" | "self_service" | "both";
};

export type BackendDiscountRule = {
  id: string;
  category: string;
  percent_bps: number;
  priority: number;
  valid_from: string;
  valid_to: string | null;
  active: boolean;
};

export type BackendQuote = {
  tariff_id: string;
  duration_minutes: number;
  price_cents: number;
  price_before_discount_cents: number;
  discount_amount_cents: number;
  discount_percent_bps: number;
  discount_category: string | null;
};

export type BackendCatalogSnapshot = {
  tariffs: BackendTariff[];
  discount_rules: BackendDiscountRule[];
};

export type BackendProduct = {
  id: string;
  name: string;
  category: string;
  price_cents: number;
  active: boolean;
  cost_price_cents: number;
  stock_quantity: number;
};

export type BackendProductSale = {
  id: string;
  product_id: string;
  product_name: string;
  product_category: string;
  client_id: string | null;
  guest_name: string | null;
  quantity: number;
  unit_price_cents: number;
  unit_cost_price_cents: number;
  total_price_cents: number;
  total_cost_price_cents: number;
  payment_method: "balance" | "cash" | "transfer" | "mixed";
  cash_shift_id: string | null;
  status: "pending" | "completed" | "cancelled" | "needs_review";
  sold_by: string;
  idempotency_key: string;
  created_at: string;
  completed_at: string | null;
  payment_parts: BackendPaymentPart[];
  settlement_error: string | null;
  attempts: number;
  next_attempt_at: string;
};

export type BackendTopProduct = {
  product_id: string;
  product_name: string;
  units: number;
  revenue_cents: number;
  gross_profit_cents: number;
};

export type BackendTopClient = {
  client_id: string;
  nickname: string;
  session_count: number;
  played_minutes: number;
  session_spend_cents: number;
  product_spend_cents: number;
  product_units: number;
  total_spend_cents: number;
};

export type BackendAnalyticsBucket = {
  key: string;
  label: string;
  session_revenue_cents: number;
  product_revenue_cents: number;
  total_revenue_cents: number;
  session_count: number;
  product_sale_count: number;
  product_units: number;
  played_minutes: number;
  guest_session_count: number;
};

export type BackendAnalyticsBreakdown = {
  key: string;
  label: string;
  session_revenue_cents: number;
  product_revenue_cents: number;
  revenue_cents: number;
  product_cost_cents: number;
  gross_profit_cents: number;
  session_count: number;
  product_sale_count: number;
  product_units: number;
  played_minutes: number;
  share_bps: number;
  discount_cents: number;
};

export type BackendAnalyticsPayment = {
  key: string;
  label: string;
  revenue_cents: number;
  operation_count: number;
  share_bps: number;
};

export type BackendAnalyticsDataState =
  | "available"
  | "ready"
  | "loading"
  | "empty"
  | "partial"
  | "not_available"
  | "not_calculated"
  | "permission_denied"
  | "error";

export type BackendAnalyticsFilter = {
  zone_id?: string;
  workstation_id?: string;
  tariff_id?: string;
  client_group_id?: string;
  payment_method?: string;
  operation_type?: string;
  product_id?: string;
  operator_id?: string;
};

export type BackendAnalyticsComparison = {
  mode: "previous_equal_period";
  start_at: string;
  end_at: string;
  is_partial: boolean;
};

/** Общая расширяемая форма чтения; ниже описан конкретный финансовый ответ. */
export type BackendAnalyticsReadQueryV2 = {
  start_at: string;
  end_at: string;
  limit?: number;
  filters?: BackendAnalyticsFilter;
  comparison?: "previous_equal_period" | "none";
};

export type BackendAnalyticsReadMetric<T> = {
  value: T | null;
  state: BackendAnalyticsDataState;
  unit?: string;
  coverage?: number;
};

/** Общая расширяемая форма DTO; финансовый раздел использует тип ниже. */
export type BackendAnalyticsReadV2 = {
  version: "v2";
  start_at: string;
  end_at: string;
  timezone: "Europe/Moscow";
  comparison: BackendAnalyticsComparison | null;
  filters: BackendAnalyticsFilter;
  metrics: Record<string, BackendAnalyticsReadMetric<number>>;
};

export type BackendAnalyticsFinanceFilters = {
  start_at: string;
  end_at: string;
  zone_key: string | null;
  workstation_key: string | null;
  tariff_key: string | null;
  client_group_key: string | null;
  payment_method_key: string | null;
  operation_type: string | null;
  product_key: string | null;
  operator_key: string | null;
};

export type BackendAnalyticsMetricInfo = {
  key: string;
  label: string;
  description: string;
  formula: string;
  source: string;
};

export type BackendAnalyticsMetricComparison = {
  current: number | null;
  previous: number | null;
  delta: number | null;
  change_percent: number | null;
  change_percentage_points: number | null;
  state: BackendAnalyticsDataState;
};

export type BackendAnalyticsFinanceMetric = {
  value_cents: number | null;
  state: BackendAnalyticsDataState;
  metric_info: BackendAnalyticsMetricInfo;
  comparison: BackendAnalyticsMetricComparison | null;
};

export type BackendAnalyticsPeriodComparison = {
  current_start_at: string;
  current_end_at: string;
  previous_start_at: string;
  previous_end_at: string;
  current_state: BackendAnalyticsDataState;
};

export type BackendAnalyticsFinanceFlow = {
  payment_received_cents: number | null;
  direct_payment_cents: number | null;
  deposit_top_up_revenue_cents: number | null;
  wallet_debit_cents: number | null;
  recognized_revenue_cents: number | null;
  refunds_cents: number | null;
  adjustments_cents: number | null;
  net_cash_received_cents: number | null;
};

export type BackendAnalyticsPaymentMethodAggregate = {
  key: string;
  amount_cents: number;
  operation_count: number;
  share_bps: number;
  average_amount_cents: number;
  counter: number;
  refunds_cents: number;
};

export type BackendAnalyticsFinanceDailyBucket = {
  key: string;
  label: string;
  recognized_revenue_cents: number;
};

export type BackendAnalyticsFinanceResponse = {
  api_version: "v2";
  period: BackendAnalyticsFinanceFilters;
  comparison: BackendAnalyticsPeriodComparison;
  flow: BackendAnalyticsFinanceFlow;
  metrics: Record<string, BackendAnalyticsFinanceMetric>;
  sources: Record<string, { state: BackendAnalyticsDataState }>;
  payment_methods: BackendAnalyticsPaymentMethodAggregate[];
  daily: BackendAnalyticsFinanceDailyBucket[];
};

export type FinanceJournalMetric =
  | "recognized_revenue_cents"
  | "cash_received_cents"
  | "deposit_top_up_revenue_cents"
  | "wallet_debit_cents"
  | "refunds_cents";

export type BackendFinanceJournal = {
  total_cents: number | null;
  total_count: number;
  refunds_available: boolean;
  items: {
    source_id: string;
    operation_reference: string;
    occurred_at: string;
    kind: "payment" | "refund" | "top_up" | "debit";
    operation_type: string | null;
    amount_cents: number;
    payment_method_key: string | null;
    equipment_type: "pc" | "xbox" | null;
    workstation_key: string | null;
    tariff_key: string | null;
    tariff_name: string | null;
    operator_key: string | null;
  }[];
};

export type BackendAnalyticsV2Filter = {
  start_at: string;
  end_at: string;
  zone_key: string | null;
  workstation_key: string | null;
  tariff_key: string | null;
  client_group_key: string | null;
  payment_method_key: string | null;
  operation_type: string | null;
  category_key: string | null;
  product_key: string | null;
  operator_key: string | null;
};

export type BackendAnalyticsV2Metric = {
  key: string;
  value: number | null;
  state: BackendAnalyticsDataState;
  metric_info: BackendAnalyticsMetricInfo;
  comparison: BackendAnalyticsMetricComparison | null;
  coverage: number | null;
};

export type BackendAnalyticsV2Block = {
  key: string;
  state: BackendAnalyticsDataState;
  metrics: Record<string, BackendAnalyticsV2Metric>;
  rows: Array<{
    key: string;
    label: string;
    units: number;
    revenue_cents: number;
    cost_cents: number;
    gross_profit_cents: number;
    margin_bps: number | null;
    share_bps: number;
  }>;
};

export type BackendAnalyticsV2Dashboard = {
  api_version: "v2";
  timezone: "Europe/Moscow";
  period: BackendAnalyticsV2Filter;
  filters: BackendAnalyticsV2Filter;
  comparison: { start_at: string; end_at: string; is_partial: boolean };
  blocks: Record<string, BackendAnalyticsV2Block>;
};

export type BackendAnalyticsDrillDownItem = {
  source_id: string;
  kind: "sale" | "return" | "adjustment";
  occurred_at: string;
  amount_cents: number;
  quantity: number;
  product_id: string | null;
  product_name: string | null;
  operator_key: string | null;
  reason: string | null;
  source_reference: string | null;
  client_id: string | null;
};

export type BackendAnalyticsDrillDown = {
  state: BackendAnalyticsDataState;
  items: BackendAnalyticsDrillDownItem[];
};

export type BackendGameUsage = {
  game_key: string;
  game_name: string;
  played_seconds: number;
  unique_player_count: number;
};

export type BackendAnalyticsOverview = {
  start_at: string;
  end_at: string;
  session_revenue_cents: number;
  product_revenue_cents: number;
  total_revenue_cents: number;
  session_count: number;
  product_sale_count: number;
  product_units: number;
  played_minutes: number;
  average_session_minutes: number;
  guest_session_count: number;
  client_count: number;
  top_products: BackendTopProduct[];
  top_clients: BackendTopClient[];
  product_cost_cents: number;
  gross_profit_cents: number;
  discount_cents: number;
  active_client_count: number;
  new_client_count: number;
  returning_client_count: number;
  unique_visitor_count: number;
  workstation_count: number;
  occupancy_percent: number;
  peak_usage_hour: string | null;
  daily_activity: BackendAnalyticsBucket[];
  hourly_activity: BackendAnalyticsBucket[];
  zones: BackendAnalyticsBreakdown[];
  workstations: BackendAnalyticsBreakdown[];
  tariffs: BackendAnalyticsBreakdown[];
  payment_methods: BackendAnalyticsPayment[];
  product_categories: BackendAnalyticsBreakdown[];
  games: BackendGameUsage[];
  data_state?: BackendAnalyticsDataState;
  data_message?: string | null;
};

export type BackendClientAnalytics = {
  client_id: string;
  nickname: string;
  phone: string | null;
  start_at: string;
  end_at: string;
  played_minutes: number;
  played_hours: number;
  session_count: number;
  average_session_minutes: number;
  session_spend_cents: number;
  product_spend_cents: number;
  total_spend_cents: number;
  product_units: number;
  product_cost_cents: number;
  first_session_at: string | null;
  last_session_at: string | null;
  last_purchase_at: string | null;
  favorite_products: BackendTopProduct[];
  daily_activity: BackendAnalyticsBucket[];
  payment_methods: BackendAnalyticsPayment[];
  games: BackendGameUsage[];
};

export type BackendProductCategory = {
  id: string;
  name: string;
  kind: "product" | "drink";
  active: boolean;
};

export type BackendPaymentMethod = {
  id: string;
  key: string;
  name: string;
  active: boolean;
  sort_order: number;
  created_at: string;
  updated_at: string;
};

export type BackendClientGroup = {
  id: string;
  name: string;
  allow_negative_balance: boolean;
  negative_balance_limit_cents: number;
  active: boolean;
  is_default: boolean;
  updated_at: string | null;
};

export type BackendNotificationRule = {
  id: string;
  threshold_minutes: number;
  enabled: boolean;
  play_sound: boolean;
  sound: "standard" | "custom";
  custom_sound_path: string | null;
  show_system_notification: boolean;
  message: string;
  created_at: string;
  updated_at: string;
};

export type TokenResponse = {
  access_token: string;
  token_type: string;
  expires_in: number;
  refresh_token?: string;
};

export type Reservation = {
  id: string;
  workstation_ids: string[];
  client_id: string | null;
  guest_id: string | null;
  guest_name: string | null;
  start_at: string;
  end_at: string;
  status: string;
  notes: string | null;
  tariff_id: string | null;
  created_by: string;
  created_at: string;
  cancelled_at: string | null;
  idempotency_key: string | null;
};

export type ReservationWritePayload = Omit<
  Reservation,
  "id" | "status" | "created_by" | "created_at" | "cancelled_at" | "idempotency_key"
>;

export type ReservationAvailability = {
  available: boolean;
  conflicting_reservation_ids: string[];
  reason: "workstation_reserved" | "workstation_disabled" | null;
};

export type BackendSession = {
  expires_at?: string | null;
  id: string;
  workstation_id: string;
  client_id: string | null;
  guest_id: string | null;
  guest_name: string | null;
  status: "active" | "completed";
  started_at: string;
  ended_at: string | null;
  source: string;
  created_by: string;
  created_at: string;
  reservation_id: string | null;
  idempotency_key: string | null;
  tariff_id: string | null;
  tariff_quantity: number;
  guest_payment_id: string | null;
  login_grant_minutes: number;
  entitlement_id: string | null;
};

export type BackendSessionSnapshot = {
  schema_version: number;
  server_time: string;
  session: BackendSession;
  workstation_id: string;
  zone_id: string | null;
  client_id: string | null;
  balance_cents: number | null;
  balance_bonus: number | null;
  active_entitlement: BackendSnapshotEntitlement | null;
  entitlements: BackendSnapshotEntitlement[];
  guest_packages?: Array<{
    id: string;
    tariff_id: string;
    tariff_name: string;
    duration_minutes: number;
    remaining_minutes: number;
    status: "active" | "queued";
  }>;
  meter: BackendSessionMeter | null;
  active_tariff: BackendSessionTariff | null;
  login_grant_remaining_minutes: number;
  allowed_actions: string[];
  balance_remaining_minutes?: number | null;
  time_notifications?: BackendTimeNotification[];
  device_id?: string;
};

export type BackendTimeNotification = {
  id: string;
  threshold_minutes: number;
  message: string;
  play_sound: boolean;
  sound: "standard" | "custom";
  custom_sound_path: string | null;
  show_system_notification: boolean;
};

export type BackendSessionTariff = {
  id: string;
  name: string;
  billing_mode: string;
  duration_minutes: number;
  quantity: number;
  elapsed_minutes: number;
  remaining_minutes: number;
};

export type BackendSnapshotEntitlement = {
  id: string;
  tariff_id: string;
  tariff_name?: string | null;
  zone_id: string | null;
  duration_minutes: number;
  remaining_minutes: number;
  status: "queued" | "active" | "exhausted" | "burned";
  queue_position: number;
  time_restricted?: boolean;
  sale_window_start_minute: number | null;
  sale_window_end_minute: number | null;
  usage_window_start_minute: number | null;
  usage_window_end_minute: number | null;
  window_timezone: string | null;
  audience?: "all" | "guest" | "registered";
  sale_channel?: "operator" | "self_service" | "both";
};

export type BackendSessionMeter = {
  session_id: string;
  client_id: string;
  tariff_id: string;
  billed_minutes: number;
  billed_cents: number;
  package_minutes: number;
  active_entitlement_id: string | null;
  status: "running" | "exhausted" | "settled";
  updated_at: string;
};

export type BackendTransferOffer = {
  id: string;
  session_id: string;
  client_id: string;
  source_workstation_id: string;
  target_workstation_id: string;
  token: string;
  status: "pending" | "confirmed" | "expired" | "rejected";
  requires_package_burn: boolean;
  warning: string | null;
  created_at: string;
  expires_at: string;
  confirmed_at: string | null;
};

export type BackendTransferResult = {
  offer: BackendTransferOffer;
  session_id: string;
  workstation_id: string;
  status: "active" | "completed";
};

export type BackendSessionCharge = {
  id: string;
  session_id: string;
  client_id: string;
  balance_operation_id: string;
  tariff_id: string;
  duration_minutes: number;
  amount_cents: number;
  amount_before_discount_cents: number;
  discount_amount_cents: number;
  discount_percent_bps: number;
  discount_category: string | null;
  charged_by: string;
  idempotency_key: string;
  created_at: string;
  client_balance_cents: number;
  client_balance_bonus: number;
};

export type BackendRevenueSummary = {
  start_at: string;
  end_at: string;
  amount_cents: number;
  charge_count: number;
};

export type BackendCashShift = {
  id: string;
  register_id: string;
  opened_by: string;
  opened_at: string;
  opening_balance_cents: number;
  expected_close_cents: number;
  status: "open" | "closed";
  closed_by: string | null;
  closed_at: string | null;
  actual_close_cents: number | null;
  difference_cents: number | null;
};

export type BackendCashMovement = {
  id: string;
  shift_id: string;
  direction: "cash_in" | "cash_out" | "correction";
  amount_cents: number;
  reason: string;
  actor_id: string;
  idempotency_key: string;
  created_at: string;
  reference_type: string | null;
  reference_id: string | null;
};

export type BackendCashApproval = {
  id: string;
  shift_id: string;
  kind: "correction" | "close_difference";
  target_key: string;
  approved_by: string;
  reason: string;
  idempotency_key: string;
  created_at: string;
};

export type BackendCashShiftSchedule = {
  register_id: string;
  timezone: string;
  auto_open: boolean;
  auto_open_at: string | null;
  auto_close: boolean;
  auto_close_at: string | null;
  opening_balance_cents: number;
};

export type StartSessionPayload = {
  workstation_id: string;
  client_id?: string;
  guest_id?: string;
  guest_name?: string;
  source?: string;
  reservation_id?: string;
  tariff_id?: string;
  tariff_quantity?: number;
  guest_payment_id?: string;
  entitlement_id?: string;
};

export type BackendEntryDecision = {
  allowed: boolean;
  reason: string;
  reservation_id: string | null;
  assigned_client_id: string | null;
  starts_at: string | null;
  ends_at: string | null;
};


export type BackendBonusProgram = {
  enabled: boolean;
  game_rate_bps: number;
  product_rate_bps: number;
  payment_limit_bps: number;
};

export type BackendBonusWallet = {
  total_cents: number;
  available_cents: number;
  reserved_cents: number;
  pending_cents: number;
};

export type BackendBonusOperation = {
  id: string; client_id: string; kind: string; amount_cents: number;
  actor_id: string; reason: string; idempotency_key: string; session_id: string | null;
  wallet_after: Omit<BackendBonusWallet, "pending_cents">;
  total_delta_cents: number; reserved_delta_cents: number; created_at: string;
};

export type BackendBonusGameQuote = {
  earning_rate_bps: number;
  price_cents: number;
  bonus_cents: number;
  money_cents: number;
  earned_bonus_cents: number;
  payment_limit_bps: number;
  available_bonus_cents: number;
  reserved_bonus_cents: number;
  bonus_allowed: boolean;
  can_pay: boolean;
};

export type ClientUpdateDeviceStatus = "confirmed" | "unreachable" | "failed" | "rolled_back"
  | "active_session" | "pending_facts" | "not_ready" | "waiting_gui" | "ready" | "installing" | "verifying"
  | "awaiting_agent" | "disabled";

export interface BackendClientUpdateStatus {
  deployment: null | {
    id: string;
    mode?: "independent";
    release_id: string;
    phase: "polling" | "preparing" | "authorized" | "failed" | "completed";
    created_at: string;
    observed_at: string;
    confirmed: number;
    total: number;
    devices: Array<{
      device_id: string;
      workstation_id: string;
      status: ClientUpdateDeviceStatus;
      old_release_id: string | null;
      running_release_id: string | null;
      received_at: string | null;
      error_code: string | null;
      assigned_release_id?: string;
      deployment_id?: string | null;
      round_id?: string | null;
    }>;
  };
}

export type BonusPurchaseConfirmation = {
  use_bonus: boolean;
  expected_price_cents: number;
  expected_bonus_cents: number;
  expected_money_cents: number;
  expected_earned_bonus_cents: number;
};

export interface BackendBonusReport {
  start_at: string;
  end_at: string;
  observed_at: string;
  period: {
    credited_cents: number;
    spent_cents: number;
    adjustments_cents: number;
    opening_cents: number;
    reserved_in_cents: number;
    released_cents: number;
  };
  total_cents: number;
  available_cents: number;
  reserved_cents: number;
  pending_cents: number;
}

export type BackendLoyaltyGame = {
  key: string;
  title: string;
};

export type BackendLoyaltyProcess = {
  id: string;
  key: string;
  title: string;
  process_name: string;
  active: boolean;
  created_at: string;
  updated_at: string;
};

export type LoyaltyProcessPayload = Pick<BackendLoyaltyProcess, "title" | "process_name">;

export type LoyaltyProcessActivePayload = Pick<BackendLoyaltyProcess, "active">;

export type LoyaltyCondition = "game_time" | "total_time" | "visits" | "streak" | "spend";

export type BackendLoyaltyPromotion = {
  id: string;
  title: string;
  starts_at: string;
  ends_at: string;
  condition: LoyaltyCondition;
  game_key: string | null;
  threshold: number;
  reward_cents: number;
  repeatable: boolean;
  active: boolean;
  created_at: string;
  updated_at: string;
};

export type LoyaltyPromotionPayload = Omit<
  BackendLoyaltyPromotion,
  "id" | "created_at" | "updated_at"
>;

export type BackendClientLoyaltyPromotion = {
  id: string;
  title: string;
  starts_at: string;
  ends_at: string;
  condition: LoyaltyCondition;
  game_key: string | null;
  threshold: number;
  reward_cents: number;
  repeatable: boolean;
  active: boolean;
  progress: number;
  awarded_count: number;
  rewarded_cents: number;
  status: "active" | "upcoming" | "ended";
};

export type BackendClientLoyaltyReward = {
  id: string;
  promotion_id: string;
  promotion_title: string;
  achievement_number: number;
  reward_cents: number;
  issued_at: string;
  bonus_operation_id: string;
};

export type BackendClientLoyalty = {
  games: Array<{
    game_key: string;
    title: string;
    minutes: number;
  }>;
  promotions: BackendClientLoyaltyPromotion[];
  rewards: BackendClientLoyaltyReward[];
};

export type BackendGameSavesSettings = {
  enabled: boolean;
  smb_folder: string;
  local_path: string;
  process_names: string[];
  revision: number;
  updated_at: string;
};

export type BackendWidgetNotification = {
  id: string;
  enabled: boolean;
  audience_clients: boolean;
  audience_guests: boolean;
  duration_seconds: number;
  text: string;
  qr_url: string;
  revision: number;
  created_at: string;
  updated_at: string;
};

export type WidgetNotificationPayload = Pick<
  BackendWidgetNotification,
  "enabled" | "audience_clients" | "audience_guests" | "duration_seconds" | "text" | "qr_url"
>;
