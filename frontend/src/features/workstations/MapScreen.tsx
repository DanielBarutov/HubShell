import {
  useEffect,
  useRef,
  useState,
  type CSSProperties,
} from "react";
import {
  CalendarDays,
  Gamepad2,
  Edit3,
  MoreHorizontal,
  PanelRightClose,
  Plus,
  Receipt,
  Settings,
  ShoppingCart,
} from "lucide-react";
import { createPortal } from "react-dom";
import { ApiError, type MapPosition, type Reservation, type WorkstationMapChange } from "../../api";
import { formatMinutes, formatClock } from "../../shared/formatters";
import { statusMeta } from "../../shared/constants";
import type { Workstation } from "../../types";
import { SessionHoverCard } from "./SessionHoverCard";
import {
  getSessionTooltipDetails,
  SessionEndingProjection,
} from "./sessionTooltip";

// Three points span one legacy cell, including its 10 px gap.
const pointSize = 122 / 3;
const seatUnits = 3;
const maxCoordinate = 4096;

const overlaps = (a: MapPosition, b: MapPosition) =>
  Math.abs(a.x - b.x) < seatUnits && Math.abs(a.y - b.y) < seatUnits;

const samePosition = (a: MapPosition, b: MapPosition) => a.x === b.x && a.y === b.y;
const enabledMenuItem = 'button[role="menuitem"]:not(:disabled)';

function placeWorkstations(pcs: Workstation[], columns: number) {
  const placed = pcs.flatMap((pc) => pc.mapPosition ? [{ pc, point: pc.mapPosition }] : []);
  const legacy = pcs.filter((pc) => !pc.mapPosition)
    .sort((a, b) => (a.position ?? Infinity) - (b.position ?? Infinity));
  const pointFor = (slot: number) => ({
    x: (slot % columns) * seatUnits,
    y: Math.floor(slot / columns) * seatUnits,
  });
  for (const pc of legacy) {
    let point = pointFor(Math.max(0, (pc.position ?? 1) - 1));
    if (placed.some((seat) => overlaps(point, seat.point))) {
      let slot = 0;
      do {
        point = pointFor(slot++);
      } while (placed.some((seat) => overlaps(point, seat.point)));
    }
    placed.push({ pc, point });
  }
  return placed;
}

const gridSetting = (key: string, fallback: number, max: number) => {
  try {
    const value = Number(window.localStorage.getItem(key));
    return Number.isInteger(value) && value > 0 && value <= max
      ? value
      : fallback;
  } catch {
    return fallback;
  }
};

const saveGridSetting = (key: string, value: number) => {
  try {
    window.localStorage.setItem(key, String(value));
  } catch {
    // Сетка продолжает работать, если браузер запретил постоянное хранилище.
  }
};

export function MapView({
  onPc,
  onSalePc,
  onSellProduct,
  onBookPc,
  onEditPc,
  pcs,
  reservations = [],
  onNewWorkstation,
  onPositionsChange,
}: {
  onPc: (pc: Workstation) => void;
  onSalePc: (pc: Workstation) => void;
  onSellProduct?: () => void;
  onBookPc: (workstationId?: string) => void;
  onEditPc: (pc: Workstation) => void;
  pcs: Workstation[];
  reservations?: Reservation[];
  onNewWorkstation?: () => void;
  onPositionsChange?: (
    changes: WorkstationMapChange[],
  ) => Promise<void>;
}) {
  const [preview, setPreview] = useState<{ pcId: string; point: MapPosition; dx: number; dy: number } | null>(null);
  const [positionError, setPositionError] = useState<string | null>(null);
  const [editMode, setEditMode] = useState(false);
  const [draftPositions, setDraftPositions] = useState<Record<string, MapPosition>>({});
  const [saving, setSaving] = useState(false);
  const boardRef = useRef<HTMLDivElement>(null);
  const drag = useRef<{ pointerId: number; offsetX: number; offsetY: number } | null>(null);
  const [gridColumns, setGridColumns] = useState(() =>
    gridSetting("gameshell.map-grid-columns", 10, 12),
  );
  const [gridRows, setGridRows] = useState(() =>
    gridSetting("gameshell.map-grid-rows", 4, 12),
  );
  const [context, setContext] = useState<{ pcId: string; left: number; top: number } | null>(null);
  const contextTriggerRef = useRef<HTMLElement | null>(null);
  const showContextAt = (pcId: string, target: HTMLElement) => {
    const rect = target.getBoundingClientRect();
    contextTriggerRef.current = target;
    setSessionTooltip(null);
    setContext({
      pcId,
      left: Math.max(8, Math.min(rect.left, window.innerWidth - 200)),
      top: Math.max(8, Math.min(rect.bottom + 4, window.innerHeight - 190)),
    });
  };
  const contextMenuRef = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (context === null) return;
    contextMenuRef.current?.querySelector<HTMLButtonElement>(enabledMenuItem)?.focus();
    const closeOutside = (event: PointerEvent) => {
      if (event.target instanceof Node
        && !contextMenuRef.current?.contains(event.target)
        && !contextTriggerRef.current?.contains(event.target)) {
        setContext(null);
      }
    };
    const closeOnEscape = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        setContext(null);
        contextTriggerRef.current?.focus();
      }
    };
    document.addEventListener("pointerdown", closeOutside, true);
    document.addEventListener("keydown", closeOnEscape);
    return () => {
      document.removeEventListener("pointerdown", closeOutside, true);
      document.removeEventListener("keydown", closeOnEscape);
    };
  }, [context]);
  const [sessionTooltip, setSessionTooltip] = useState<{
    workstationId: string;
    left: number;
    top: number;
  } | null>(null);
  const justDraggedRef = useRef(false);
  const endingProjectionsRef = useRef(
    new Map<string, SessionEndingProjection>(),
  );
  const endingProjectionFor = (workstationId: string) => {
    const existing = endingProjectionsRef.current.get(workstationId);
    if (existing) return existing;
    const created = new SessionEndingProjection();
    endingProjectionsRef.current.set(workstationId, created);
    return created;
  };

  useEffect(() => {
    const activeWorkstationIds = new Set<string>();
    for (const pc of pcs) {
      if (!pc.sessionSnapshot || pc.status !== "busy") continue;
      activeWorkstationIds.add(pc.id);
      getSessionTooltipDetails(pc, endingProjectionFor(pc.id));
    }
    for (const workstationId of endingProjectionsRef.current.keys()) {
      if (!activeWorkstationIds.has(workstationId))
        endingProjectionsRef.current.delete(workstationId);
    }
  }, [pcs]);
  const persistedPcs = placeWorkstations(pcs, gridColumns);
  const displayPcs = persistedPcs.map(({ pc, point }) => ({ pc, point: draftPositions[pc.id] ?? point }));
  const boardWidth = Math.max(gridColumns * seatUnits, ...displayPcs.map(({ point }) => point.x + seatUnits)) + seatUnits;
  const boardHeight = Math.max(gridRows * seatUnits, ...displayPcs.map(({ point }) => point.y + seatUnits)) + seatUnits;
  const now = Date.now();
  const nextBooking = new Map<string, Reservation>();
  for (const reservation of reservations) {
    if (!["confirmed", "active"].includes(reservation.status) || Date.parse(reservation.end_at) <= now) continue;
    for (const id of reservation.workstation_ids) {
      const previous = nextBooking.get(id);
      if (!previous || Date.parse(reservation.start_at) < Date.parse(previous.start_at)) {
        nextBooking.set(id, reservation);
      }
    }
  }
  const occupiedCount = pcs.filter((pc) => pc.status === "busy").length;
  const onlineCount = pcs.filter((pc) => pc.status === "online" && !pc.transferReserved).length;
  const unavailableCount = pcs.length - occupiedCount - onlineCount;
  const bookingCount = pcs.filter((pc) => nextBooking.has(pc.id)).length;

  const canPlace = (pcId: string, point: MapPosition) => !displayPcs.some(
    (seat) => seat.pc.id !== pcId && overlaps(seat.point, point),
  );

  const moveSeat = (pcId: string, point: MapPosition) => {
    if (!canPlace(pcId, point)) {
      setPositionError("Места на карте не должны перекрываться");
      return;
    }
    setPositionError(null);
    setDraftPositions((draft) => ({ ...draft, [pcId]: point }));
  };

  const clearDrag = () => {
    drag.current = null;
    setPreview(null);
  };

  const pointerPosition = (event: React.PointerEvent<HTMLButtonElement>) => {
    const rect = boardRef.current?.getBoundingClientRect();
    const start = drag.current;
    if (!rect || start?.pointerId !== event.pointerId) return null;
    const px = event.clientX - rect.left - start.offsetX;
    const py = event.clientY - rect.top - start.offsetY;
    return {
      point: {
        x: Math.max(0, Math.min(maxCoordinate, boardWidth - seatUnits, Math.round(px / pointSize))),
        y: Math.max(0, Math.min(maxCoordinate, boardHeight - seatUnits, Math.round(py / pointSize))),
      },
      px,
      py,
    };
  };

  const closeEditor = () => {
    clearDrag();
    setDraftPositions({});
    setPositionError(null);
    setEditMode(false);
  };

  const saveLayout = async () => {
    if (!onPositionsChange || saving) return;
    const moved = persistedPcs.some(({ pc, point }) => draftPositions[pc.id] && !samePosition(draftPositions[pc.id], point));
    const changes = moved ? displayPcs.flatMap(({ pc, point }) =>
      !pc.mapPosition || !samePosition(pc.mapPosition, point) ? [{ workstationId: pc.id, ...point }] : [],
    ) : [];
    setSaving(true);
    setPositionError(null);
    try {
      if (changes.length) await onPositionsChange(changes);
      closeEditor();
    } catch (error) {
      setPositionError(error instanceof ApiError ? error.message
        : typeof error === "string" ? error : "Не удалось сохранить расстановку мест");
    } finally {
      setSaving(false);
    }
  };

  const renderSeat = ({ pc, point }: (typeof displayPcs)[number]) => {
    const moving = preview?.pcId === pc.id ? preview : null;
    const booking = pc && nextBooking.get(pc.id);
    const busy = pc?.status === "busy";
    const snapshot = busy ? pc.sessionSnapshot : null;
    const activePackage = snapshot?.active_entitlement
      ?? snapshot?.entitlements.find((item) => item.status === "active")
      ?? snapshot?.guest_packages?.find((item) => item.status === "active");
    const tariff = snapshot?.active_tariff;
    const remaining = activePackage?.remaining_minutes
      ?? (tariff?.billing_mode === "block" ? tariff.remaining_minutes : snapshot?.balance_remaining_minutes);
    const xboxPlayed = pc?.equipmentType === "xbox" ? tariff?.elapsed_minutes : undefined;
    const played = pc?.equipmentType === "xbox"
      ? xboxPlayed != null ? formatMinutes(xboxPlayed) : undefined
      : pc?.session;
    const ending = snapshot && pc && getSessionTooltipDetails(pc, endingProjectionFor(pc.id))?.ending;
    const endTime = ending && Number.isFinite(ending.valueOf()) ? formatClock(ending) : null;
    const urgent = remaining != null && snapshot?.time_notifications?.some(
      (notification) => remaining <= notification.threshold_minutes,
    );
    const tileState = pc.transferReserved ? "transfer" : urgent ? "urgent" : booking && pc?.status === "online" ? "booked" : pc?.status;
    const status = pc.transferReserved ? "Цель переноса" : statusMeta[pc.status].label;
    const label = `${pc.name}: ${status}${booking ? ", бронь" : ""}${urgent ? `, осталось ${formatMinutes(remaining)}` : ""}`;
    return (
      <div
        className="map-slot"
        data-state={tileState}
        data-dragging={Boolean(moving) || undefined}
        key={pc.id}
        style={{
          left: point.x * pointSize,
          top: point.y * pointSize,
          transform: moving ? `translate(${moving.dx}px, ${moving.dy}px)` : undefined,
        }}
      >
        <button
          className="map-seat"
          onMouseEnter={(event) =>
            showSessionTooltip(pc, event.currentTarget)
          }
          onMouseLeave={() => setSessionTooltip(null)}
          onFocus={(event) =>
            showSessionTooltip(pc, event.currentTarget)
          }
          onBlur={() => setSessionTooltip(null)}
          onPointerDown={(event) => {
            if (!editMode || saving || drag.current || event.button !== 0) return;
            const rect = event.currentTarget.getBoundingClientRect();
            justDraggedRef.current = false;
            drag.current = {
              pointerId: event.pointerId,
              offsetX: event.clientX - rect.left,
              offsetY: event.clientY - rect.top,
            };
            event.currentTarget.setPointerCapture(event.pointerId);
          }}
          onPointerMove={(event) => {
            const target = pointerPosition(event);
            if (!target) return;
            const dx = target.px - point.x * pointSize;
            const dy = target.py - point.y * pointSize;
            if (!justDraggedRef.current && Math.hypot(dx, dy) < 4) return;
            justDraggedRef.current = true;
            setPreview({ pcId: pc.id, point: target.point, dx, dy });
          }}
          onPointerUp={(event) => {
            const target = pointerPosition(event);
            if (!target) return;
            if (!samePosition(target.point, point)) {
              justDraggedRef.current = true;
              moveSeat(pc.id, target.point);
            }
            clearDrag();
          }}
          onLostPointerCapture={clearDrag}
          onPointerCancel={clearDrag}
          onKeyDown={(event) => {
            if (!editMode || saving) return;
            const delta = {
              ArrowLeft: [-1, 0],
              ArrowRight: [1, 0],
              ArrowUp: [0, -1],
              ArrowDown: [0, 1],
            }[event.key];
            if (!delta) return;
            event.preventDefault();
            moveSeat(pc.id, {
              x: Math.max(0, Math.min(maxCoordinate, point.x + delta[0])),
              y: Math.max(0, Math.min(maxCoordinate, point.y + delta[1])),
            });
          }}
          onClick={(event) => {
            event.stopPropagation();
            if (justDraggedRef.current) {
              justDraggedRef.current = false;
              return;
            }
            if (editMode) onEditPc(pc);
            else if (pc.status === "online" && !pc.transferReserved) onSalePc(pc);
            else onPc(pc);
          }}
          onContextMenu={(event) => {
            event.preventDefault();
            if (!editMode) showContextAt(pc.id, event.currentTarget);
          }}
          aria-describedby={sessionTooltip?.workstationId === pc.id ? `session-tooltip-${pc.id}` : undefined}
          aria-label={label}
          title={[pc.name, status, pc.client, pc.tariff, pc.group].filter(Boolean).join(" · ")}
        >
          <strong className="map-seat-name">
            {pc.equipmentType === "xbox" && <Gamepad2 size={13} aria-label="Xbox" />}
            <span className="truncate">{pc.name}</span>
          </strong>
          {busy && <>
            <span className="truncate text-[11px] font-semibold">{pc.client ?? "Гость"}</span>
            {pc.tariff && <span className="truncate text-[11px] text-muted">{pc.tariff}</span>}
          </>}
          {tileState !== "booked" && !busy && (
            <span className="map-seat-status">{status}</span>
          )}
          {booking && <span className="map-seat-booking">Бронь {new Date(booking.start_at).toLocaleTimeString("ru-RU", { hour: "2-digit", minute: "2-digit" })}</span>}
          {pc.relayOffPending && (
            <span className="text-warning text-[10px]" title="Реле не подтвердило выключение; сервер повторит OFF. Проверьте TV.">
              OFF не подтверждён
            </span>
          )}
          {busy && (played != null || remaining != null || endTime) && (
            <span className="map-seat-times">
              {played != null && <span><small>Сыграно</small><b>{played}</b></span>}
              {remaining != null && <span className="map-seat-remaining"><small>Осталось</small><b>{formatMinutes(remaining)}</b></span>}
              {endTime && <span className="map-seat-ending">До <b>{endTime}</b></span>}
            </span>
          )}
        </button>
        {!editMode && (
          <button
            type="button"
            className="map-seat-actions btn btn-ghost btn-xs btn-square"
            aria-label={`Действия: ${pc.name}`}
            aria-haspopup="menu"
            aria-expanded={context?.pcId === pc.id}
            onClick={(event) => context?.pcId === pc.id ? setContext(null) : showContextAt(pc.id, event.currentTarget)}
          >
            <MoreHorizontal size={14} />
          </button>
        )}

        {context?.pcId === pc.id && !editMode && createPortal(
          <div
            className="map-context-menu menu menu-sm fixed z-40 w-48 rounded-box border border-base-300 bg-base-200 p-2 shadow-xl"
            style={{ left: context.left, top: context.top }}
            role="menu"
            ref={contextMenuRef}
            onClick={(event) => event.stopPropagation()}
            onKeyDown={(event) => {
              const step = event.key === "ArrowDown" ? 1 : event.key === "ArrowUp" ? -1 : 0;
              if (!step) return;
              const items = Array.from(event.currentTarget.querySelectorAll<HTMLButtonElement>(enabledMenuItem));
              if (!items.length) return;
              event.preventDefault();
              const index = items.findIndex((item) => item === document.activeElement);
              items[(index + step + items.length) % items.length]?.focus();
            }}
          >
            <strong>{pc.name}</strong>
            <button
              className="btn btn-ghost btn-sm justify-start"
              role="menuitem"
              tabIndex={-1}
              disabled={pc.transferReserved || (pc.status !== "online" && !(pc.equipmentType === "xbox" && pc.status === "busy"))}
              onClick={() => {
                setContext(null);
                onSalePc(pc);
              }}
            >
              <Receipt size={13} /> Оформить продажу
            </button>
            <button
              className="btn btn-ghost btn-sm justify-start"
              role="menuitem"
              tabIndex={-1}
              onClick={() => {
                setContext(null);
                onPc(pc);
              }}
            >
              <PanelRightClose size={13} /> Открыть карточку
            </button>
            {pc.equipmentType !== "xbox" && <button
              className="btn btn-ghost btn-sm justify-start"
              role="menuitem"
              tabIndex={-1}
              disabled={pc.transferReserved || pc.status !== "online"}
              onClick={() => {
                setContext(null);
                onBookPc(pc.id);
              }}
            >
              <CalendarDays size={13} /> Забронировать
            </button>}
            <button
              className="btn btn-ghost btn-sm justify-start"
              role="menuitem"
              tabIndex={-1}
              onClick={() => {
                setContext(null);
                onEditPc(pc);
              }}
            >
              <Settings size={13} /> Настройки места
            </button>
          </div>, document.body,
        )}
      </div>
    );
  };

  const showSessionTooltip = (pc: Workstation, target: HTMLButtonElement) => {
    if (editMode || !pc.sessionSnapshot || pc.status !== "busy") return;
    const rect = target.getBoundingClientRect();
    const tooltipWidth = Math.min(320, window.innerWidth - 24);
    const tooltipHeight = 360;
    const left =
      rect.right + tooltipWidth + 12 <= window.innerWidth
        ? rect.right + 12
        : Math.max(12, rect.left - tooltipWidth - 12);
    const top = Math.max(
      12,
      Math.min(rect.top, window.innerHeight - tooltipHeight - 12),
    );
    setSessionTooltip({ workstationId: pc.id, left, top });
  };

  return (
    <>
      <div className="map-heading">
        <h1 className="text-[clamp(2rem,4vw,2.7rem)] leading-tight font-bold tracking-tight">Карта мест</h1>
        <div className="heading-actions flex min-w-0 flex-wrap items-center gap-2">
          {editMode && <button className="btn btn-ghost btn-sm" disabled={saving} onClick={closeEditor}>Отмена</button>}
          {onPositionsChange && (
            <button
              className="btn btn-primary btn-sm"
              disabled={saving}
              onClick={editMode ? () => void saveLayout() : () => {
                setSessionTooltip(null);
                setContext(null);
                setEditMode(true);
              }}
            >
              <Edit3 size={15} />
              {saving ? "Сохраняем…" : editMode ? "Сохранить схему" : "Редактировать карту"}
            </button>
          )}
          <button
            className="secondary-button btn btn-outline btn-sm"
            onClick={onSellProduct}
          >
            <ShoppingCart size={16} /> Продать товар
          </button>
          {onNewWorkstation && <button
            className="btn btn-outline btn-sm"
            onClick={onNewWorkstation}
          >
            <Plus size={17} /> Добавить место
          </button>}
        </div>
      </div>
      <div className="map-toolbar min-h-8">
        <p className="text-sm text-muted">
          {editMode ? "Перетащите место или переместите его стрелками." : <>
            <strong className="text-base-content">{occupiedCount} занято</strong> · {onlineCount} свободно · {bookingCount} с бронью · {unavailableCount} недоступно
          </>}
        </p>
        <div className="flex flex-wrap items-center gap-2">
          <label className={`items-center gap-1 text-xs text-muted ${editMode ? "flex" : "hidden"}`}>
            Столбцы
            <select
              className="select select-bordered select-sm w-16"
              aria-label="Столбцы карты"
              disabled={saving || Object.keys(draftPositions).length > 0}
              value={gridColumns}
              onChange={(event) => {
                const value = Number(event.target.value);
                setGridColumns(value);
                saveGridSetting("gameshell.map-grid-columns", value);
              }}
            >
              {[3, 4, 5, 6, 8, 10, 12].map((value) => (
                <option key={value} value={value}>
                  {value}
                </option>
              ))}
            </select>
          </label>
          <label className={`items-center gap-1 text-xs text-muted ${editMode ? "flex" : "hidden"}`}>
            Ряды
            <select
              className="select select-bordered select-sm w-16"
              aria-label="Ряды карты"
              disabled={saving || Object.keys(draftPositions).length > 0}
              value={gridRows}
              onChange={(event) => {
                const value = Number(event.target.value);
                setGridRows(value);
                saveGridSetting("gameshell.map-grid-rows", value);
              }}
            >
              {[2, 3, 4, 5, 6, 8, 10, 12].map((value) => (
                <option key={value} value={value}>
                  {value}
                </option>
              ))}
            </select>
          </label>

        </div>
      </div>
      {positionError && (
        <div
          className="form-error map-error rounded-lg border border-error/40! bg-error/10! p-3 text-sm text-error-content!"
          role="alert"
        >
          {positionError}
        </div>
      )}
      <div
        className="map-canvas"
        aria-label="Карта игровых мест"
        tabIndex={0}
        onScroll={() => {
          setContext(null);
          setSessionTooltip(null);
        }}
      >
        {pcs.length ? (
          <div
            ref={boardRef}
            className="map-board"
            data-editing={editMode || undefined}
            style={{
              "--map-point": `${pointSize}px`,
              width: boardWidth * pointSize,
              height: boardHeight * pointSize,
            } as CSSProperties}
          >
            {preview && <div
              aria-hidden="true"
              className="map-drop-preview"
              data-invalid={!canPlace(preview.pcId, preview.point) || undefined}
              style={{ left: preview.point.x * pointSize, top: preview.point.y * pointSize }}
            />}
            {displayPcs.map(renderSeat)}
          </div>
        ) : (
          <div className="p-8 text-center text-sm text-muted">Зарегистрированных мест пока нет</div>
        )}
      </div>
      <div className="map-legend" aria-label="Обозначения">
        <span data-state="online">Свободен</span>
        <span data-state="busy">Занят</span>
        <span data-state="booked">Бронь</span>
        <span data-state="offline">Нет связи</span>
        <span data-state="stale">Связь нестабильна</span>
        <span data-state="maintenance">Сервис</span>
      </div>
      {sessionTooltip &&
        (() => {
          const tooltipPc = pcs.find(
            (pc) => pc.id === sessionTooltip.workstationId,
          );
          return tooltipPc ? createPortal(
            <SessionHoverCard
              pc={tooltipPc}
              id={`session-tooltip-${tooltipPc.id}`}
              style={{ left: sessionTooltip.left, top: sessionTooltip.top }}
              endingProjection={endingProjectionFor(tooltipPc.id)}
            />, document.body,
          ) : null;
        })()}
    </>
  );
}
