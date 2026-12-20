import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { toUiWorkstation } from "../../adapters";
import { MapView } from "./MapScreen";
import type { Workstation } from "../../types";

const workstations: Workstation[] = [
  { id: "pc-online", name: "VIP-01", group: "VIP", groupId: "vip", status: "online", position: 1 },
  { id: "pc-offline", name: "Main-02", group: "Основной зал", groupId: "main", status: "offline", position: 2 },
];

afterEach(() => window.localStorage.clear());

describe("Карта игровых мест", () => {
  it("маршрутизирует закреплённую цель в карточку и блокирует продажу", () => {
    const onPc = vi.fn();
    const onSalePc = vi.fn();
    const target = { ...workstations[0], transferReserved: true };
    render(<MapView onPc={onPc} onSalePc={onSalePc} onBookPc={vi.fn()}
      onEditPc={vi.fn()} pcs={[target]} />);

    const seat = screen.getByRole("button", { name: "VIP-01: Цель переноса" });
    fireEvent.click(seat);
    expect(onPc).toHaveBeenCalledWith(target);
    expect(onSalePc).not.toHaveBeenCalled();
    fireEvent.contextMenu(seat);
    expect(screen.getByRole("menuitem", { name: "Оформить продажу" })).toBeDisabled();
  });

  it("маршрутизирует к продаже свободное место, а недоступное — в карточку ПК", () => {
    const onSalePc = vi.fn();
    const onPc = vi.fn();

    render(
      <MapView
        onPc={onPc}
        onSalePc={onSalePc}
        onBookPc={vi.fn()}
        onEditPc={vi.fn()}
        pcs={workstations}
      />,
    );

    expect(screen.getByLabelText("Карта игровых мест")).toBeVisible();
    fireEvent.click(screen.getByRole("button", { name: "VIP-01: Свободен" }));
    fireEvent.click(screen.getByRole("button", { name: "Main-02: Не в сети" }));

    expect(onSalePc).toHaveBeenCalledWith(workstations[0]);
    expect(onPc).toHaveBeenCalledWith(workstations[1]);
  });

  it("открывает контекстное меню с доступными действиями для места", () => {
    const onSalePc = vi.fn();

    render(
      <MapView
        onPc={vi.fn()}
        onSalePc={onSalePc}
        onBookPc={vi.fn()}
        onEditPc={vi.fn()}
        pcs={workstations}
      />,
    );

    fireEvent.contextMenu(screen.getByRole("button", { name: "VIP-01: Свободен" }));
    expect(screen.getByRole("menu")).toBeVisible();
    fireEvent.click(screen.getByRole("menuitem", { name: "Оформить продажу" }));

    expect(onSalePc).toHaveBeenCalledWith(workstations[0]);
  });

  it.each(["outside", "Escape"])("закрывает меню без выбора действия: %s", (dismiss) => {
    const onSalePc = vi.fn();
    render(<MapView onPc={vi.fn()} onSalePc={onSalePc} onBookPc={vi.fn()} onEditPc={vi.fn()} pcs={workstations} />);
    fireEvent.contextMenu(screen.getByRole("button", { name: "VIP-01: Свободен" }));
    fireEvent.pointerDown(screen.getByRole("menu"));
    expect(screen.getByRole("menu")).toBeVisible();
    if (dismiss === "Escape") fireEvent.keyDown(document, { key: "Escape" });
    else fireEvent.pointerDown(document.body);
    expect(screen.queryByRole("menu")).not.toBeInTheDocument();
    expect(onSalePc).not.toHaveBeenCalled();
  });

  it("переводит фокус в меню, пропускает недоступные действия и возвращает фокус по Escape", () => {
    render(<MapView onPc={vi.fn()} onSalePc={vi.fn()} onBookPc={vi.fn()} onEditPc={vi.fn()} pcs={workstations} />);
    const trigger = screen.getByRole("button", { name: "Действия: Main-02" });
    trigger.focus();
    fireEvent.click(trigger);

    const details = screen.getByRole("menuitem", { name: "Открыть карточку" });
    const settings = screen.getByRole("menuitem", { name: "Настройки места" });
    expect(details).toHaveFocus();
    fireEvent.keyDown(details, { key: "ArrowDown" });
    expect(settings).toHaveFocus();
    fireEvent.keyDown(settings, { key: "ArrowUp" });
    expect(details).toHaveFocus();
    fireEvent.keyDown(details, { key: "Escape" });
    expect(screen.queryByRole("menu")).not.toBeInTheDocument();
    expect(trigger).toHaveFocus();
  });

  it("открывает продажу товара верхней кнопкой карты", () => {
    const onSellProduct = vi.fn();

    render(
      <MapView
        onPc={vi.fn()}
        onSalePc={vi.fn()}
        onSellProduct={onSellProduct}
        onBookPc={vi.fn()}
        onEditPc={vi.fn()}
        pcs={workstations}
      />,
    );

    fireEvent.click(screen.getByRole("button", { name: "Продать товар" }));

    expect(onSellProduct).toHaveBeenCalledTimes(1);
  });

  it("перемещает на одну точку и при первом сохранении фиксирует прежние места", async () => {
    const onPositionsChange = vi.fn().mockResolvedValue(undefined);
    render(<MapView onPc={vi.fn()} onSalePc={vi.fn()} onBookPc={vi.fn()} onEditPc={vi.fn()}
      onPositionsChange={onPositionsChange} pcs={workstations} />);

    fireEvent.click(screen.getByRole("button", { name: "Редактировать карту" }));
    const seat = screen.getByRole("button", { name: "Main-02: Не в сети" });
    fireEvent.keyDown(seat, { key: "ArrowRight" });
    fireEvent.keyDown(seat, { key: "ArrowDown" });
    expect(parseFloat((seat.parentElement as HTMLElement).style.top)).toBeCloseTo(122 / 3);
    expect(onPositionsChange).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Сохранить схему" }));

    await waitFor(() => expect(onPositionsChange).toHaveBeenCalledWith([
      { workstationId: "pc-online", x: 0, y: 0 },
      { workstationId: "pc-offline", x: 4, y: 1 },
    ]));
  });

  it("не даёт наложить плитки и отменяет черновик", () => {
    const onPositionsChange = vi.fn();
    render(<MapView onPc={vi.fn()} onSalePc={vi.fn()} onBookPc={vi.fn()} onEditPc={vi.fn()}
      onPositionsChange={onPositionsChange} pcs={workstations} />);

    fireEvent.click(screen.getByRole("button", { name: "Редактировать карту" }));
    const seat = screen.getByRole("button", { name: "VIP-01: Свободен" });
    fireEvent.keyDown(seat, { key: "ArrowRight" });
    expect(screen.getByRole("alert")).toHaveTextContent("Места на карте не должны перекрываться");
    expect(seat.parentElement).toHaveStyle({ left: "0px", top: "0px" });
    fireEvent.keyDown(seat, { key: "ArrowDown" });
    expect(seat.parentElement).not.toHaveStyle({ top: "0px" });
    fireEvent.click(screen.getByRole("button", { name: "Отмена" }));
    expect(onPositionsChange).not.toHaveBeenCalled();
    expect(seat.parentElement).toHaveStyle({ left: "0px", top: "0px" });
  });

  it("объединяет зоны в одну настраиваемую сетку", () => {
    render(
      <MapView
        onPc={vi.fn()}
        onSalePc={vi.fn()}
        onBookPc={vi.fn()}
        onEditPc={vi.fn()}
        onPositionsChange={vi.fn()}
        pcs={workstations}
      />,
    );

    fireEvent.click(screen.getByRole("button", { name: "Редактировать карту" }));
    expect(screen.queryByText("Обычный зал")).not.toBeInTheDocument();
    expect(screen.getByLabelText("Столбцы карты")).toHaveValue("10");
    expect(screen.getByLabelText("Ряды карты")).toHaveValue("4");
    fireEvent.change(screen.getByLabelText("Столбцы карты"), {
      target: { value: "4" },
    });
    fireEvent.change(screen.getByLabelText("Ряды карты"), {
      target: { value: "2" },
    });

    expect(window.localStorage.getItem("gameshell.map-grid-columns")).toBe("4");
    expect(window.localStorage.getItem("gameshell.map-grid-rows")).toBe("2");
  });

  it("показывает hover-карточку server snapshot для занятого места", () => {
    const busyPc = toUiWorkstation({
      id: "pc-busy",
      name: "VIP-02",
      status: "online",
      group_id: "vip",
      session_snapshot: {
        session: { id: "session", client_id: "client", tariff_id: "per-minute", started_at: "2026-09-17T18:48:00Z" },
        server_time: "2026-09-17T20:00:00Z",
        balance_cents: 35000,
        balance_remaining_minutes: 150,
        entitlements: [{ status: "active", tariff_name: "Ночной VIP", remaining_minutes: 48, duration_minutes: 120 }],
        active_entitlement: null,
        active_tariff: { name: "VIP · Поминутно", remaining_minutes: 0 },
      },
    } as Parameters<typeof toUiWorkstation>[0], "VIP", "NightFox", "VIP · Поминутно");

    render(
      <MapView
        onPc={vi.fn()}
        onSalePc={vi.fn()}
        onBookPc={vi.fn()}
        onEditPc={vi.fn()}
        pcs={[busyPc]}
      />,
    );

    const workstation = screen.getByRole("button", { name: "VIP-02: Занят" });
    expect(workstation).toHaveTextContent("Ночной VIP");
    expect(workstation).toHaveTextContent("Осталось48 мин");
    expect(workstation).toHaveTextContent("Сыграно");
    expect(workstation).not.toHaveTextContent("Поминутно");
    fireEvent.mouseEnter(workstation);

    const tooltip = screen.getByRole("tooltip");
    expect(tooltip).toHaveTextContent("NightFox");
    expect(tooltip).toHaveTextContent("Ночной VIP · 2 ч");
    expect(tooltip).toHaveTextContent("осталось 48 мин");
    expect(tooltip).toHaveTextContent("Использовано 1 ч 12 мин");
    expect(tooltip).toHaveTextContent("350");
    expect(tooltip).toHaveTextContent("Всего по пакетам");
    expect(tooltip).toHaveTextContent("Общее время");
    expect(tooltip).toHaveTextContent("3 ч 18 мин");
    expect(tooltip).not.toHaveTextContent("pc-busy");

    fireEvent.mouseLeave(workstation);
    expect(screen.queryByRole("tooltip")).not.toBeInTheDocument();
  });

  it("различает бронь и потерю связи и скрывает отсутствующий остаток", () => {
    const busy = { ...busyWorkstationSnapshot("2026-09-17T12:05:00Z", 3), sessionSnapshot: null };
    const { container } = render(
      <MapView
        onPc={vi.fn()} onSalePc={vi.fn()} onBookPc={vi.fn()} onEditPc={vi.fn()}
        pcs={[...workstations, busy]}
        reservations={[{
          id: "booking", workstation_ids: ["pc-online"], status: "confirmed",
          start_at: new Date(Date.now() + 60_000).toISOString(),
          end_at: new Date(Date.now() + 3_600_000).toISOString(),
          client_id: null, guest_id: null, guest_name: "Гость", notes: null,
          tariff_id: null, created_by: "operator", created_at: new Date().toISOString(),
          cancelled_at: null, idempotency_key: null,
        }]}
      />,
    );

    expect(container.querySelector('.map-slot[data-state="booked"]')).toHaveTextContent("Бронь");
    expect(container.querySelector('.map-slot[data-state="offline"]')).toHaveTextContent("Не в сети");
    expect(screen.getByRole("button", { name: "VIP-06: Занят" })).not.toHaveTextContent("Осталось");
  });

  it("не отодвигает окончание, когда задержавшийся снимок приходит до списания пакета", () => {
    const pcAtMinuteFive = busyWorkstationSnapshot("2026-09-17T12:05:00Z", 3);
    const { rerender } = render(
      <MapView
        onPc={vi.fn()}
        onSalePc={vi.fn()}
        onBookPc={vi.fn()}
        onEditPc={vi.fn()}
        pcs={[pcAtMinuteFive]}
      />,
    );

    rerender(
      <MapView
        onPc={vi.fn()}
        onSalePc={vi.fn()}
        onBookPc={vi.fn()}
        onEditPc={vi.fn()}
        pcs={[busyWorkstationSnapshot("2026-09-17T12:06:00Z", 3)]}
      />,
    );

    fireEvent.mouseEnter(screen.getByRole("button", { name: "VIP-06: Занят" }));

    expect(screen.getByRole("tooltip")).toHaveTextContent("Окончание15:17");
    expect(screen.getByRole("button", { name: "VIP-06: Занят" })).toHaveTextContent("До 15:17");
  });
});

function busyWorkstationSnapshot(serverTime: string, packageMinutes: number): Workstation {
  return {
    id: "pc-server-delay",
    name: "VIP-06",
    group: "VIP",
    groupId: "vip",
    status: "busy",
    client: "MinuteFox",
    sessionSnapshot: {
      server_time: serverTime,
      session: { id: "session-server-delay" },
      balance_cents: 15_000,
      balance_remaining_minutes: 9,
      login_grant_remaining_minutes: 0,
      active_entitlement: { id: "three-minutes", duration_minutes: 3, remaining_minutes: packageMinutes, status: "active" },
      entitlements: [{ id: "three-minutes", duration_minutes: 3, remaining_minutes: packageMinutes, status: "active" }],
      active_tariff: null,
    } as never,
  };
}
