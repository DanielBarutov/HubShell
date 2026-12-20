import { useEffect, useState } from "react";
import {
  Flag,
  Play,
  Plus,
  X,
} from "lucide-react";
import { ApiError, GameClubApi } from "../../api";
import type { Client, Workstation } from "../../types";
import type { Reservation } from "../../api";
import {
  DateTimePicker,
  parsePickerValue,
} from "../../shared/components/DateTimePicker";
import { Segmented } from "../../shared/components/Segmented";
import { localDateInputValue } from "../../shared/formatters";
import { useAppDispatch } from "../../app/hooks";
import { refreshBookings } from "../workspace/workspaceSlice";
import { reservationStatusLabels } from "./reservationStatus";

export function BookingsView({
  api,
  pcs,
  clients,
  reservations,
  bookingLoading,
  bookingError,
  zoneOptions,
  onNewBooking,
  onEditBooking,
  refreshKey,
}: {
  api?: GameClubApi;
  pcs: Workstation[];
  clients: Client[];
  reservations: Reservation[];
  bookingLoading: boolean;
  bookingError: string | null;
  zoneOptions: string[];
  onNewBooking: () => void;
  onEditBooking: (reservation: Reservation) => void;
  refreshKey: number;
}) {
  return api ? (
    <LiveBookingsView
      api={api}
      pcs={pcs.filter((place) => place.equipmentType !== "xbox")}
      clients={clients}
      reservations={reservations}
      bookingLoading={bookingLoading}
      bookingError={bookingError}
      zoneOptions={zoneOptions}
      onNewBooking={onNewBooking}
      onEditBooking={onEditBooking}
      refreshKey={refreshKey}
    />
  ) : (
    <div className="mt-7">
      <h1 className="text-3xl font-bold tracking-tight">Бронирования</h1>
      <p className="mt-3 text-sm text-muted">В тестовом режиме расписание сервера недоступно.</p>
    </div>
  );
}

export function LiveBookingsView({
  api,
  pcs,
  clients,
  reservations,
  bookingLoading,
  bookingError,
  zoneOptions,
  onNewBooking,
  onEditBooking,
  refreshKey,
}: {
  api: GameClubApi;
  pcs: Workstation[];
  clients: Client[];
  reservations: Reservation[];
  bookingLoading: boolean;
  bookingError: string | null;
  zoneOptions: string[];
  onNewBooking: () => void;
  onEditBooking: (reservation: Reservation) => void;
  refreshKey: number;
}) {
  const dispatch = useAppDispatch();
  const [actionError, setActionError] = useState<string | null>(null);
  const error = actionError ?? bookingError;
  const [transitioningId, setTransitioningId] = useState<string | null>(null);
  const [transitionRefreshKey, setTransitionRefreshKey] = useState(0);
  const [bookingGroup, setBookingGroup] = useState("Все зоны");
  const [selectedDate, setSelectedDate] = useState(() => new Date());
  const hours = Array.from(
    { length: 24 },
    (_, hour) => `${String(hour).padStart(2, "0")}:00`,
  );
  const reservationRange = (date: Date) => {
    const start = new Date(date);
    start.setHours(0, 0, 0, 0);
    const end = new Date(start);
    end.setDate(end.getDate() + 1);
    return { startAt: start.toISOString(), endAt: end.toISOString() };
  };

  useEffect(() => {
    void dispatch(refreshBookings(reservationRange(selectedDate)));
    return undefined;
  }, [dispatch, refreshKey, selectedDate, transitionRefreshKey]);

  const resources = pcs.filter(
    (pc) => bookingGroup === "Все зоны" || pc.group === bookingGroup,
  );
  const timelineStart = new Date(selectedDate);
  timelineStart.setHours(0, 0, 0, 0);
  const timelineEnd = new Date(timelineStart);
  timelineEnd.setDate(timelineEnd.getDate() + 1);
  const totalMinutes =
    (timelineEnd.getTime() - timelineStart.getTime()) / 60000;
  const blockStyle = (reservation: Reservation) => {
    const start = new Date(reservation.start_at).getTime();
    const end = new Date(reservation.end_at).getTime();
    const left = Math.max(
      0,
      Math.min(
        100,
        ((start - timelineStart.getTime()) / 60000 / totalMinutes) * 100,
      ),
    );
    const right = Math.max(
      left + 4,
      Math.min(
        100,
        ((end - timelineStart.getTime()) / 60000 / totalMinutes) * 100,
      ),
    );
    return { left: `${left}%`, width: `${right - left}%` };
  };
  const statusClass = (status: string) =>
    status === "active"
      ? "active border-success/70! bg-success/25! text-success-content!"
      : status === "confirmed"
        ? "confirmed border-primary/70! bg-primary/25! text-primary-content!"
        : status === "completed"
          ? "completed border-accent/70! bg-accent/20! text-accent-content!"
          : status === "no_show"
            ? "no-show border-error/70! bg-error/20! text-error-content!"
            : "border-base-300! bg-base-200!";
  const clientNames = new Map(
    clients.map((client) => [client.id, client.nickname]),
  );
  const clientLabel = (reservation: Reservation) =>
    reservation.guest_name ||
    (reservation.client_id
      ? clientNames.get(reservation.client_id) || "Клиент"
      : "Гость");
  const transition = async (
    reservation: Reservation,
    action: "activate" | "complete" | "cancel",
  ) => {
    const actionLabels = {
      activate: "активировать",
      complete: "завершить",
      cancel: "отменить",
    } as const;
    if (action === "cancel") {
      if (
        !window.confirm(
          `${actionLabels[action].replace(/^./, (value) => value.toUpperCase())} бронь ${clientLabel(reservation)}?`,
        )
      ) {
        return;
      }
    }
    setTransitioningId(reservation.id);
    setActionError(null);
    try {
      await (action === "activate"
        ? api.activateReservation(reservation.id)
        : action === "complete"
          ? api.completeReservation(reservation.id)
          : api.cancelReservation(reservation.id));
      setTransitionRefreshKey((key) => key + 1);
    } catch (requestError) {
      setActionError(
        requestError instanceof ApiError
          ? requestError.message
          : `Не удалось ${actionLabels[action]} бронь`,
      );
    } finally {
      setTransitioningId(null);
    }
  };

  const cancel = async (reservation: Reservation) => {
    await transition(reservation, "cancel");
  };

  const resourceIds = new Set(resources.map((resource) => resource.id));
  const selectedReservations = reservations.filter((reservation) =>
    Date.parse(reservation.start_at) < timelineEnd.getTime() &&
    Date.parse(reservation.end_at) > timelineStart.getTime() &&
    reservation.workstation_ids.some((id) => resourceIds.has(id)),
  );
  const visibleReservations = selectedReservations.filter((reservation) => reservation.status !== "cancelled");
  const cancelledReservations = selectedReservations.filter((reservation) => reservation.status === "cancelled");
  const visibleStatuses = new Set(visibleReservations.map((reservation) => reservation.status));
  return (
    <>
      <div className="mt-7 mb-6 flex flex-wrap items-start justify-between gap-4">
        <div>
          <h1 className="text-3xl font-bold tracking-tight">Бронирования</h1>
          <p className="mt-1 text-sm text-base-content/65!">
            Мест в расписании: {resources.length}
          </p>
        </div>
        <div className="heading-actions booking-heading-actions flex flex-wrap items-center gap-2">
          <DateTimePicker
            value={localDateInputValue(selectedDate)}
            onChange={(value) => {
              const next = parsePickerValue(value, "date");
              if (Number.isFinite(next.getTime())) setSelectedDate(next);
            }}
            mode="date"
            label="Дата расписания"
            className="booking-date-picker"
          />
          <button
            className="primary-button btn btn-primary btn-sm"
            onClick={onNewBooking}
          >
            <Plus size={17} /> Новая бронь
          </button>
        </div>
      </div>
      <div className="booking-toolbar mb-4 flex flex-wrap items-center gap-2">
        <Segmented
          value={bookingGroup}
          onChange={setBookingGroup}
          options={zoneOptions}
        />
        {bookingLoading && <p className="text-xs text-muted" role="status">Обновляем расписание…</p>}
      </div>
      {error && (
        <div className="search-hint error mb-3 rounded-lg border border-error/40! bg-error/10! p-3 text-sm text-error-content!" role="alert">
          {error}
        </div>
      )}
      <div className="timeline flex flex-col overflow-auto rounded-xl border border-primary/35! bg-base-100/55! pt-4 text-base-content! backdrop-blur-md">
        <div className="timeline-hours grid min-w-[980px] grid-cols-[120px_repeat(24,minmax(36px,1fr))] border-b border-primary/20! bg-base-200/70! text-xs text-base-content/70!">
          <div className="resource-head flex items-center px-3 py-3">Место</div>
          {hours.map((hour) => (
            <span className="px-1 py-3 text-center" key={hour}>
              {hour}
            </span>
          ))}
        </div>
        {resources.map((resource) => (
          <div
            className="timeline-row relative grid min-h-[70px] min-w-[980px] grid-cols-[120px_repeat(24,minmax(36px,1fr))] border-b border-primary/15! last:border-b-0"
            key={resource.id}
          >
            <div className="resource-name z-10 flex items-center gap-1 bg-base-200/70! px-3 text-xs font-semibold">
              <span
                className={`pc-status-dot h-2 w-2 rounded-full ${resource.status === "online" ? "bg-success" : resource.status === "busy" ? "bg-secondary" : "bg-warning"}`}
              />
              {resource.name}
            </div>
            {hours.map((hour) => (
              <div
                className="timeline-cell border-l border-primary/10!"
                key={hour}
              />
            ))}
            {visibleReservations
              .filter((reservation) => reservation.workstation_ids.includes(resource.id))
              .map((reservation) => (
                <div
                  className={`booking-block absolute top-1 bottom-1 z-20 flex min-w-16 flex-col justify-center overflow-hidden rounded-lg border border-primary/30! bg-primary/20! px-2 py-1 text-xs text-base-content! shadow-sm ${statusClass(reservation.status)}`}
                  style={blockStyle(reservation)}
                  key={reservation.id}
                  role="button"
                  tabIndex={0}
                  aria-label={`Открыть бронь ${clientLabel(reservation)}`}
                  onClick={() => onEditBooking(reservation)}
                  onKeyDown={(event) => {
                    if (event.target === event.currentTarget && (event.key === "Enter" || event.key === " ")) {
                      event.preventDefault();
                      onEditBooking(reservation);
                    }
                  }}
                >
                  <strong className="truncate">
                    {clientLabel(reservation)}
                  </strong>
                  <span className="truncate text-[10px]">
                    {new Date(reservation.start_at).toLocaleTimeString(
                      "ru-RU",
                      { hour: "2-digit", minute: "2-digit" },
                    )}{" "}
                    —{" "}
                    {new Date(reservation.end_at).toLocaleTimeString("ru-RU", {
                      hour: "2-digit",
                      minute: "2-digit",
                    })}
                  </span>
                  <div className="booking-actions mt-1 flex gap-1">
                    {reservation.status === "confirmed" && (
                        <button
                          className="booking-action btn btn-ghost btn-xs"
                          aria-label={`Активировать бронь ${clientLabel(reservation)}`}
                          title="Активировать"
                          disabled={transitioningId === reservation.id}
                          onClick={(event) => {
                            event.stopPropagation();
                            void transition(reservation, "activate");
                          }}
                        >
                          <Play size={10} />
                        </button>
                    )}
                    {reservation.status === "active" && (
                      <button
                        className="booking-action btn btn-ghost btn-xs"
                        aria-label={`Завершить бронь ${clientLabel(reservation)}`}
                        title="Завершить"
                        disabled={transitioningId === reservation.id}
                        onClick={(event) => {
                          event.stopPropagation();
                          void transition(reservation, "complete");
                        }}
                      >
                        <Flag size={10} />
                      </button>
                    )}
                    {(reservation.status === "confirmed" ||
                      reservation.status === "active") && (
                      <button
                        className="booking-action danger btn btn-ghost btn-xs"
                        aria-label={`Отменить бронь ${clientLabel(reservation)}`}
                        title="Отменить бронь"
                        disabled={transitioningId === reservation.id}
                        onClick={(event) => {
                          event.stopPropagation();
                          void cancel(reservation);
                        }}
                      >
                        <X size={11} />
                      </button>
                    )}
                  </div>
                </div>
              ))}
          </div>
        ))}
        {!resources.length && (
          <div className="flex min-h-40 flex-col items-center justify-center gap-3 text-center before:grid before:size-14 before:place-items-center before:rounded-2xl before:border-2 before:border-primary/25 before:bg-base-200/60 before:text-3xl before:font-light before:leading-none before:text-base-content/35 before:content-['×'] p-6 text-sm text-base-content/60!">
            Нет зарегистрированных мест
          </div>
        )}
      </div>
      {resources.length > 0 && !visibleReservations.length && !bookingLoading && !error && (
        <p className="mt-3 text-sm text-muted">На выбранную дату и зону броней нет.</p>
      )}
      {cancelledReservations.length > 0 && (
        <details className="mt-3">
          <summary className="cursor-pointer text-sm">Отменённые брони</summary>
          <ul className="mt-2 flex flex-wrap gap-2">
            {cancelledReservations.map((reservation) => (
              <li key={reservation.id}>
                <button type="button" className="btn btn-ghost btn-sm" onClick={() => onEditBooking(reservation)}>
                  {clientLabel(reservation)} · {new Date(reservation.start_at).toLocaleTimeString("ru-RU", { hour: "2-digit", minute: "2-digit" })}
                </button>
              </li>
            ))}
          </ul>
        </details>
      )}
      <div className="mt-3 flex flex-wrap gap-2 text-xs" aria-label="Статусы броней">
        {[...reservationStatusLabels].filter(([status]) => visibleStatuses.has(status)).map(([status, label]) => (
          <span key={status} className={`badge border ${statusClass(status)}`}>{label}</span>
        ))}
      </div>
    </>
  );
}
