import { useEffect } from "react";
import {
  LogOut,
  Plus,
  Search,
  Settings,
} from "lucide-react";
import { useAppDispatch, useAppSelector } from "./hooks";
import { useReduxApi } from "./reduxApi";
import { LIVE_MODE } from "./config";
import { logout, selectAuth } from "../features/auth/authSlice";
import {
  refreshMapWorkspace,
  refreshWorkspace,
  applyWorkstationPositions,
  persistWorkstationPositions,
  selectWorkspace,
} from "../features/workspace/workspaceSlice";
import {
  openBooking,
  openBookingEdit,
  openCashClose,
  openCashMovement,
  openClient,
  openDeposit,
  openNewClient,
  openNewWorkstation,
  openPanel,
  openPc,
  openSale,
  openWorkstationEditor,
  closePanel,
  selectGroup,
  selectPaymentMethod,
  selectProduct,
  setGroup,
  setSearch,
  setSection,
  selectUi,
} from "../features/workspace/uiSlice";
import { navItems } from "../shared/constants";
import {
  AnalyticsView,
  Dashboard,
} from "../features/dashboard/DashboardScreen";
import { BookingsView } from "../features/bookings/BookingsScreen";
import { ClientsView } from "../features/clients/ClientsScreen";
import { CatalogView } from "../features/catalog/CatalogScreen";
import { CashView } from "../features/cash/CashScreen";
import { SettingsView } from "../features/settings/SettingsScreen";
import { MapView } from "../features/workstations/MapScreen";
import { PanelHost } from "./PanelHost";
import type { Client, Section, Workstation } from "../types";
import type { BackendProduct } from "../api";
import { LoginScreen } from "../features/auth/LoginScreen";

export function AppShell() {
  const dispatch = useAppDispatch();
  const auth = useAppSelector(selectAuth);
  const workspace = useAppSelector(selectWorkspace);
  const ui = useAppSelector(selectUi);
  const api = useReduxApi();


  useEffect(() => {
    if (!LIVE_MODE || !auth.isAuthenticated || auth.isLoggingOut) return undefined;
    let active = true;
    let fullInFlight = false;
    let mapInFlight = false;
    let mapTimer: number | null = null;
    let fullTimer: number | null = null;
    const refreshFull = () => {
      if (!active || fullInFlight) return;
      fullInFlight = true;
      void dispatch(refreshWorkspace()).finally(() => {
        fullInFlight = false;
      });
    };
    const refreshMap = () => {
      if (!active || mapInFlight) return;
      mapInFlight = true;
      void dispatch(refreshMapWorkspace()).finally(() => {
        mapInFlight = false;
      });
    };
    const stopTimers = () => {
      if (mapTimer !== null) window.clearInterval(mapTimer);
      if (fullTimer !== null) window.clearInterval(fullTimer);
      mapTimer = null;
      fullTimer = null;
    };
    const startTimers = () => {
      stopTimers();
      mapTimer = window.setInterval(() => {
        if (!document.hidden) refreshMap();
      }, 5_000);
      fullTimer = window.setInterval(() => {
        if (!document.hidden) refreshFull();
      }, 30_000);
    };
    const handleVisibility = () => {
      if (document.hidden) {
        stopTimers();
        return;
      }
      refreshFull();
      startTimers();
    };
    refreshFull();
    if (!document.hidden) startTimers();
    document.addEventListener("visibilitychange", handleVisibility);
    return () => {
      active = false;
      stopTimers();
      document.removeEventListener("visibilitychange", handleVisibility);
    };
  }, [auth.isAuthenticated, auth.isLoggingOut, dispatch]);

  useEffect(() => {
    window.scrollTo(0, 0);
  }, [ui.section]);

  if (LIVE_MODE && (!auth.isAuthenticated || auth.isRestoring))
    return <LoginScreen />;
  if (LIVE_MODE && workspace.loading && !workspace.lastUpdatedAt)
    return (
      <div className="app-shell relative min-h-screen overflow-x-hidden bg-base-100! text-base-content!">
        <main className="main-content relative z-10 min-w-0 flex-1">
          <div className="content-wrap p-6">
            <div
              className="card border border-primary/20! bg-base-200/55! p-6 text-base-content! shadow-[0_14px_38px_rgba(0,0,0,0.2)] backdrop-blur-md"
              role="status"
            >
              Загружаем игровые места…
            </div>
          </div>
        </main>
      </div>
    );

  const currentPcs = workspace.workstations;
  const currentClients = workspace.clients;
  const zoneOptions = [
    "Все зоны",
    ...Array.from(new Set(currentPcs.map((pc) => pc.group).filter(Boolean))),
  ];
  const openPcPanel = (pc: Workstation) => dispatch(openPc(pc.id));
  const openClientPanel = (client: Client) => dispatch(openClient(client.id));
  const openDepositPanel = (client?: Client, bonusOnly = false) =>
    dispatch(openDeposit({ clientId: client?.id, bonusOnly }));
  const openSalePanel = (pc?: Workstation, product?: BackendProduct | null) =>
    dispatch(openSale({ pcId: pc?.id, clientId: pc?.clientId, product }));
  const refreshAfterMutation = () => {
    void dispatch(refreshWorkspace());
  };
  const navigate = (section: Section) => {
    dispatch(closePanel());
    dispatch(setSection(section));
  };

  return (
    <div className="app-shell min-h-screen bg-base-100 text-base-content">
      <header className="app-header">
        <div className="app-navigation">
          <div className="app-brand">
            <span className="app-brand-mark" aria-hidden="true"><i /><i /><i /><i /></span>
            <strong>HUBSHELL</strong>
          </div>
          <div className="app-dock-space">
            <nav className="app-dock" aria-label="Основная навигация">
              {[...navItems, { id: "settings" as const, label: "Настройки", icon: Settings }].map(({ id, label, icon: Icon }) => (
                <button
                  key={id}
                  type="button"
                  className={`btn btn-sm btn-circle btn-ghost app-dock-button ${ui.section === id ? "btn-primary" : ""}`}
                  aria-current={ui.section === id ? "page" : undefined}
                  aria-label={label}
                  onClick={() => navigate(id)}
                >
                  <Icon size={17} aria-hidden="true" />
                  <span className="app-dock-label" aria-hidden="true"><span>{label}</span></span>
                </button>
              ))}
            </nav>
          </div>
        </div>
        <div className="app-header-actions">
          {LIVE_MODE && (
            <button
              type="button"
              className="btn btn-ghost btn-circle btn-sm"
              aria-label={auth.isLoggingOut ? "Выходим…" : "Выйти"}
              disabled={auth.isLoggingOut}
              onClick={() => void dispatch(logout())}
            >
              <LogOut size={17} />
            </button>
          )}
          <button
            className="topbar-quick-add btn btn-outline btn-square btn-sm border-primary/40! text-primary!"
            aria-label="Пополнить депозит"
            onClick={() => openDepositPanel()}
          >
            <Plus size={17} />
          </button>
          <label className="search-field input input-sm w-52 border-base-300 bg-base-200">
            <Search size={16} />
            <input
              className="grow bg-transparent text-sm outline-none"
              aria-label="Найти клиента"
              value={ui.search}
              onChange={(event) => dispatch(setSearch(event.target.value))}
              onKeyDown={(event) => {
                if (event.key === "Enter") navigate("clients");
              }}
              placeholder="Найти клиента"
            />
          </label>
          {(workspace.error || workspace.reviewSales.length > 0) && (
            <span className="badge badge-sm border-0 bg-transparent text-warning" role="status">
              {workspace.error ? "Нет связи с сервером" : `Нужна проверка: ${workspace.reviewSales.length}`}
            </span>
          )}
        </div>
        <div key={ui.section} className="app-route-progress" aria-hidden="true" />
      </header>
      <main className="min-w-0">
        <div key={ui.section} className="app-route content-wrap">
          {ui.section === "dashboard" && (
            <Dashboard
              onDeposit={() => openDepositPanel()}
              onOpenCash={() => dispatch(setSection("cash"))}
              onOpenMap={() => dispatch(setSection("map"))}
              onOpenBookings={() => dispatch(setSection("bookings"))}
              onPc={openPcPanel}
              pcs={currentPcs}
              clients={currentClients}
              reservations={workspace.reservations}
              auditEvents={workspace.auditEvents}
              liveMode={LIVE_MODE}
              revenueCents={workspace.revenueCents}
              revenueChargeCount={workspace.revenueChargeCount}
              group={ui.group}
              setGroup={(value) => dispatch(setGroup(value))}
              zoneOptions={zoneOptions}
            />
          )}
          {ui.section === "map" && (
            <MapView
              onPc={openPcPanel}
              onSalePc={(pc) => openSalePanel(pc)}
              onSellProduct={() =>
                dispatch(openSale({ initialTab: "products" }))
              }
              onBookPc={(id) => dispatch(openBooking(id))}
              onEditPc={(pc) => {
                dispatch(openPc(pc.id));
                dispatch(openWorkstationEditor());
              }}
              pcs={currentPcs}
              reservations={workspace.reservations}
              onNewWorkstation={
                LIVE_MODE ? () => dispatch(openNewWorkstation()) : undefined
              }
              onPositionsChange={async (changes) => {
                if (LIVE_MODE) await dispatch(persistWorkstationPositions(changes)).unwrap();
                dispatch(applyWorkstationPositions(changes));
                if (LIVE_MODE) refreshAfterMutation();
              }}
            />
          )}
          {ui.section === "bookings" && (
            <BookingsView
              api={LIVE_MODE ? api : undefined}
              pcs={currentPcs}
              clients={currentClients}
              zoneOptions={zoneOptions}
              reservations={workspace.bookingReservations}
              bookingLoading={workspace.bookingLoading}
              bookingError={workspace.bookingError}
              onNewBooking={() => dispatch(openBooking(undefined))}
              onEditBooking={(reservation) =>
                dispatch(openBookingEdit(reservation))
              }
              refreshKey={ui.bookingRefreshKey}
            />
          )}
          {ui.section === "clients" && (
            <ClientsView
              search={ui.search}
              setSearch={(value) => dispatch(setSearch(value))}
              onDeposit={() => openDepositPanel()}
              onNewClient={
                LIVE_MODE ? () => dispatch(openNewClient()) : undefined
              }
              onClient={openClientPanel}
              clients={currentClients}
              api={LIVE_MODE ? api : undefined}
            />
          )}
          {ui.section === "catalog" && (
            <CatalogView
              api={LIVE_MODE ? api : undefined}
              groups={workspace.groups}
              tariffs={workspace.tariffs}
              discountRules={workspace.discountRules}
              products={workspace.products}
              categories={workspace.productCategories}
              onRefresh={refreshAfterMutation}
              onNewTariff={
                LIVE_MODE ? () => dispatch(openPanel("tariff")) : undefined
              }
              onNewProduct={
                LIVE_MODE
                  ? () => {
                      dispatch(selectProduct(null));
                      dispatch(openPanel("product"));
                    }
                  : undefined
              }
              onEditProduct={
                LIVE_MODE
                  ? (product) => {
                      dispatch(selectProduct(product));
                    }
                  : undefined
              }
              onSellProduct={
                LIVE_MODE
                  ? (product) => openSalePanel(undefined, product)
                  : undefined
              }
              onNewDiscount={
                LIVE_MODE ? () => dispatch(openPanel("discount")) : undefined
              }
            />
          )}
          {ui.section === "analytics" && (
            <AnalyticsView
              api={LIVE_MODE ? api : undefined}
              clients={currentClients}
              onClient={openClientPanel}
              workstations={currentPcs}
              groups={workspace.groups}
              tariffs={workspace.tariffs}
              clientGroups={workspace.clientGroups}
              paymentMethods={workspace.paymentMethods}
              productCategories={workspace.productCategories}
              products={workspace.products}
            />
          )}
          {ui.section === "cash" && (
            <CashView
              api={LIVE_MODE ? api : undefined}
              shifts={workspace.cashShifts}
              cashShiftSchedules={workspace.cashShiftSchedules}
              cashMovements={workspace.cashMovements}
              onRefresh={refreshAfterMutation}
              onOpenShift={
                LIVE_MODE ? () => dispatch(openPanel("cash-open")) : undefined
              }
              onRecordMovement={
                LIVE_MODE
                  ? (shift) => dispatch(openCashMovement(shift))
                  : undefined
              }
              onCloseShift={
                LIVE_MODE
                  ? (shift) => dispatch(openCashClose(shift))
                  : undefined
              }
            />
          )}
          {ui.section === "settings" && (
            <SettingsView
              api={LIVE_MODE ? api : undefined}
              pcs={currentPcs}
              groups={workspace.groups}
              paymentMethods={workspace.paymentMethods}
              clientGroups={workspace.clientGroups}
              notificationRules={workspace.notificationRules}
              error={workspace.error}
              onRefresh={refreshAfterMutation}
              onNewGroup={
                LIVE_MODE ? () => dispatch(selectGroup(null)) : undefined
              }
              onEditGroup={
                LIVE_MODE ? (group) => dispatch(selectGroup(group)) : undefined
              }
              onNewPaymentMethod={
                LIVE_MODE
                  ? () => dispatch(selectPaymentMethod(null))
                  : undefined
              }
              onEditPaymentMethod={
                LIVE_MODE
                  ? (method) => dispatch(selectPaymentMethod(method))
                  : undefined
              }
            />
          )}
        </div>
      </main>
      <PanelHost />
    </div>
  );
}
