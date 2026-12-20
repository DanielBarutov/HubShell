import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { configureStore } from "@reduxjs/toolkit";
import { Provider, useSelector } from "react-redux";
import { describe, expect, it, vi } from "vitest";
import { BookingEditPanel, BookingPanel } from "./BookingPanels";
import { LiveBookingsView } from "./BookingsScreen";
import { api as workspaceApi } from "../../app/api";
import workspaceReducer, { type WorkspaceState } from "../workspace/workspaceSlice";
import type { GameClubApi, Reservation } from "../../api";
import type { Workstation } from "../../types";

const workstation: Workstation = {
  id: "pc-main-01",
  name: "Main-01",
  group: "Основной зал",
  groupId: "main",
  status: "online",
};

const client = { id: "client-1", nickname: "Данил", phone: "+79990000000", balance: 0, bonus: 0, category: "standard" };

const reservation: Reservation = {
  id: "reservation-1",
  workstation_ids: [workstation.id],
  client_id: null,
  guest_id: null,
  guest_name: "Гость",
  start_at: new Date(2026, 8, 16, 12).toISOString(),
  end_at: new Date(2026, 8, 16, 14).toISOString(),
  status: "active",
  notes: null,
  tariff_id: null,
  created_by: "operator-1",
  created_at: "2026-09-16T10:00:00Z",
  cancelled_at: null,
  idempotency_key: "reservation-key",
};

function renderBookingPanel(api?: GameClubApi) {
  return render(
    <BookingPanel
      api={api}
      pcs={[workstation]}
      clients={[]}
      onClose={vi.fn()}
      onCreated={vi.fn()}
    />,
  );
}

describe("Панель бронирования", () => {
  it("не создаёт бронь, если проверка доступности возвращает конфликт", async () => {
    const checkReservationAvailability = vi.fn().mockResolvedValue({
      available: false,
      conflicting_reservation_ids: ["reservation-2"],
      reason: "workstation_reserved",
    });
    const createReservation = vi.fn();
    const api = { checkReservationAvailability, createReservation } as unknown as GameClubApi;

    renderBookingPanel(api);
    fireEvent.click(screen.getByRole("button", { name: "Создать бронь" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("Игровое место уже занято");
    expect(checkReservationAvailability).toHaveBeenCalledWith(expect.objectContaining({
      workstation_ids: [workstation.id],
    }));
    expect(createReservation).not.toHaveBeenCalled();
  });

  it("создаёт бронь после подтверждения доступности с idempotency key", async () => {
    const checkReservationAvailability = vi.fn().mockResolvedValue({
      available: true,
      conflicting_reservation_ids: [],
      reason: null,
    });
    const createReservation = vi.fn().mockResolvedValue(reservation);
    const api = { checkReservationAvailability, createReservation } as unknown as GameClubApi;
    const onCreated = vi.fn();

    render(
      <BookingPanel
        api={api}
        pcs={[workstation]}
        clients={[]}
        onClose={vi.fn()}
        onCreated={onCreated}
      />,
    );
    fireEvent.click(screen.getByRole("button", { name: "Создать бронь" }));

    await waitFor(() => expect(onCreated).toHaveBeenCalledTimes(1));
    expect(createReservation).toHaveBeenCalledWith(expect.objectContaining({
      workstation_ids: [workstation.id],
      client_id: null,
      guest_name: "Гость",
    }), expect.stringMatching(/^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/));
  });

  it("оставляет завершённую или активную бронь только для просмотра", () => {
    render(
      <BookingEditPanel
        api={undefined}
        reservation={reservation}
        clients={[]}
        pcs={[workstation]}
        onClose={vi.fn()}
        onSaved={vi.fn()}
      />,
    );

    expect(screen.getByText(/Для этой брони доступны только просмотр/)).toBeVisible();
    expect(screen.queryByRole("button", { name: "Сохранить изменения" })).not.toBeInTheDocument();
    expect(screen.getByRole("textbox", { name: "Комментарий к брони" })).toBeDisabled();
  });

  it("показывает и сохраняет имя гостя при изменении комментария", async () => {
    const updateReservation = vi.fn().mockResolvedValue(reservation);
    render(<BookingEditPanel
      api={{ updateReservation } as unknown as GameClubApi}
      reservation={{ ...reservation, status: "confirmed", guest_name: "Анна" }}
      clients={[]} pcs={[workstation]} onClose={vi.fn()} onSaved={vi.fn()}
    />);

    fireEvent.change(screen.getByRole("textbox", { name: "Комментарий к брони" }), { target: { value: "Позвонить" } });
    fireEvent.click(screen.getByRole("button", { name: "Сохранить изменения" }));

    await waitFor(() => expect(updateReservation).toHaveBeenCalledWith(
      reservation.id, expect.objectContaining({ guest_name: "Анна", notes: "Позвонить" }),
    ));
    expect(screen.getByText("Анна")).toBeVisible();
  });

  it("убирает результат предыдущего поиска сразу при изменении запроса", async () => {
    const api = {
      searchClients: vi.fn().mockResolvedValueOnce([{
        ...client, balance_cents: 0, balance_bonus: 0, discount_category: null, client_group_id: null,
      }]).mockResolvedValue([]),
    } as unknown as GameClubApi;
    renderBookingPanel(api);

    const input = screen.getByRole("textbox", { name: "Клиент" });
    fireEvent.change(input, { target: { value: "Дан" } });
    await screen.findByRole("button", { name: /Данил/ });
    fireEvent.change(input, { target: { value: "Ива" } });

    expect(screen.queryByRole("button", { name: /Данил/ })).not.toBeInTheDocument();
  });

  it("выбирает клиента и вычисляет окончание по длительности", async () => {
    const createReservation = vi.fn().mockResolvedValue(reservation);
    const api = {
      checkReservationAvailability: vi.fn().mockResolvedValue({ available: true, conflicting_reservation_ids: [], reason: null }),
      searchClients: vi.fn().mockResolvedValue([{ ...client, balance_cents: 0, balance_bonus: 0, discount_category: null, client_group_id: null }]),
      createReservation,
    } as unknown as GameClubApi;
    render(<BookingPanel api={api} pcs={[workstation]} clients={[client]} onClose={vi.fn()} onCreated={vi.fn()} />);

    fireEvent.change(screen.getByRole("textbox", { name: "Клиент" }), { target: { value: "Дан" } });
    fireEvent.click(await screen.findByRole("button", { name: /Данил/ }));
    fireEvent.change(screen.getByRole("spinbutton", { name: "Другая длительность в часах" }), { target: { value: "2" } });
    fireEvent.click(screen.getByRole("button", { name: "Создать бронь" }));

    await waitFor(() => expect(createReservation).toHaveBeenCalledTimes(1));
    const payload = createReservation.mock.calls[0][0];
    expect(payload.client_id).toBe(client.id);
    expect(new Date(payload.end_at).getTime() - new Date(payload.start_at).getTime()).toBe(120 * 60 * 1000);
    expect(screen.getByText(/До \d{2}:\d{2}/)).toBeVisible();
  });
});

function renderSchedule(activateReservation: GameClubApi["activateReservation"]) {
  const store = configureStore({ reducer: { workspace: workspaceReducer } });
  const onEditBooking = vi.fn();
  function Schedule() {
    const workspace = useSelector((state: { workspace: WorkspaceState }) => state.workspace);
    return <LiveBookingsView
      api={{ activateReservation } as GameClubApi} pcs={[workstation]} clients={[]} zoneOptions={["Все зоны"]}
      reservations={workspace.bookingReservations} bookingLoading={workspace.bookingLoading} bookingError={workspace.bookingError}
      onNewBooking={vi.fn()} onEditBooking={onEditBooking} refreshKey={0}
    />;
  }
  render(<Provider store={store}><Schedule /></Provider>);
  return onEditBooking;
}

describe("Расписание бронирований", () => {
  it("не перехватывает клавиши активации вложенной кнопки брони", async () => {
    vi.setSystemTime(new Date(2026, 8, 16, 12));
    const confirmed = { ...reservation, status: "confirmed" };
    const activate = vi.fn().mockResolvedValue({ ...confirmed, status: "active" });
    const listReservations = vi.spyOn(workspaceApi, "listReservations").mockResolvedValue([confirmed]);
    try {
      const onEdit = renderSchedule(activate);
      const button = await screen.findByRole("button", { name: "Активировать бронь Гость" });
      button.focus();

      expect(fireEvent.keyDown(button, { key: "Enter" })).toBe(true);
      expect(fireEvent.keyDown(button, { key: " " })).toBe(true);
      await act(async () => { fireEvent.click(button); });

      expect(activate).toHaveBeenCalledExactlyOnceWith(confirmed.id);
      expect(onEdit).not.toHaveBeenCalled();
    } finally {
      listReservations.mockRestore();
      vi.useRealTimers();
    }
  });

  it("оставляет расписание выбранного дня после активации брони предыдущего дня", async () => {
    vi.setSystemTime(new Date(2026, 8, 16, 12));
    const first = { ...reservation, status: "confirmed", guest_name: "Анна" };
    const second = {
      ...first, id: "reservation-next", guest_name: "Мария",
      start_at: new Date(2026, 8, 17, 12).toISOString(),
      end_at: new Date(2026, 8, 17, 14).toISOString(),
    };
    const listReservations = vi.spyOn(workspaceApi, "listReservations")
      .mockImplementation(async (start) => new Date(start).getDate() === 17 ? [second] : [first]);
    let finish!: (value: Reservation) => void;
    const pending = new Promise<Reservation>((resolve) => { finish = resolve; });
    try {
      renderSchedule(() => pending);
      fireEvent.click(await screen.findByRole("button", { name: "Активировать бронь Анна" }));
      fireEvent.click(screen.getByRole("button", { name: "Дата расписания" }));
      fireEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "17" }));
      await screen.findByRole("button", { name: "Открыть бронь Мария" });

      await act(async () => finish({ ...first, status: "active" }));

      expect(listReservations).toHaveBeenLastCalledWith(
        new Date(2026, 8, 17).toISOString(), new Date(2026, 8, 18).toISOString(),
      );
      expect(listReservations).toHaveBeenCalledTimes(3);
      expect(screen.getByRole("button", { name: "Открыть бронь Мария" })).toBeVisible();
    } finally {
      listReservations.mockRestore();
      vi.useRealTimers();
    }
  });
});
