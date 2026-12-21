import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import type { BackendCashShift, GameClubApi } from "../../api";
import { CashScheduleEditor, CashView } from "./CashScreen";

describe("Настройка автоматической смены", () => {
  it("открывает выбор времени автозакрытия вверх", () => {
    const api = { saveCashShiftSchedule: vi.fn() } as unknown as GameClubApi;

    render(<CashScheduleEditor api={api} onSaved={vi.fn()} />);

    fireEvent.click(screen.getByRole("checkbox", { name: /Автозакрытие/ }));
    fireEvent.click(screen.getByRole("button", { name: "Время автозакрытия" }));

    expect(
      screen.getByRole("dialog", { name: /Время автозакрытия/ }),
    ).toHaveClass("bottom-full");
  });

  it("позволяет выбрать время автооткрытия, не выключая правило", async () => {
    const saveCashShiftSchedule = vi.fn().mockResolvedValue({
      register_id: "front-desk",
      timezone: "Europe/Moscow",
      auto_open: true,
      auto_open_at: "08:30:00",
      auto_close: false,
      auto_close_at: null,
      opening_balance_cents: 0,
    });
    const api = { saveCashShiftSchedule } as unknown as GameClubApi;

    render(<CashScheduleEditor api={api} onSaved={vi.fn()} />);

    fireEvent.click(screen.getByRole("checkbox", { name: /Автооткрытие/ }));
    fireEvent.click(screen.getByRole("button", { name: "Время автооткрытия" }));
    fireEvent.change(screen.getByRole("combobox", { name: "Время автооткрытия: часы" }), { target: { value: "8" } });
    await waitFor(() => expect(screen.getByRole("combobox", { name: "Время автооткрытия: часы" })).toHaveValue("8"));
    fireEvent.change(screen.getByRole("combobox", { name: "Время автооткрытия: минуты" }), { target: { value: "30" } });
    fireEvent.click(screen.getByRole("button", { name: "Готово" }));
    fireEvent.click(screen.getByRole("button", { name: "Сохранить расписание" }));

    await waitFor(() => expect(saveCashShiftSchedule).toHaveBeenCalledWith(
      "front-desk",
      expect.objectContaining({ auto_open: true, auto_open_at: "08:30" }),
    ));
  });
});

describe("История закрытых смен в live-режиме", () => {
  const api = { saveCashShiftSchedule: vi.fn() } as unknown as GameClubApi;

  function closedShift(overrides: Partial<BackendCashShift> = {}): BackendCashShift {
    return {
      id: "shift-1",
      register_id: "front-desk",
      opened_by: "operator",
      opened_at: "2026-10-01T18:04:30",
      opening_balance_cents: 0,
      expected_close_cents: 500000,
      status: "closed",
      closed_by: "operator",
      closed_at: "2026-10-01T20:15:00",
      actual_close_cents: 500000,
      difference_cents: 0,
      ...overrides,
    };
  }

  function renderHistory(shifts: BackendCashShift[]) {
    return render(
      <CashView
        api={api}
        shifts={shifts}
        cashShiftSchedules={[]}
        cashMovements={[]}
        onRefresh={vi.fn()}
      />,
    );
  }

  it("показывает нулевую разницу как «Без расхождений» без «+0,00 ₽»", () => {
    /**
     * Проверяет, что для закрытой смены с фактическим остатком, равным
     * ожидаемому, видны оба остатка и подпись «Без расхождений», а ложного
     * «+0,00 ₽» на экране нет.
     */
    renderHistory([closedShift()]);

    expect(screen.getByText(/Ожидаемый остаток: 5\s000,00\s₽/)).toBeInTheDocument();
    expect(screen.getByText(/Фактический остаток: 5\s000,00\s₽/)).toBeInTheDocument();
    expect(screen.getByText("Без расхождений")).toBeInTheDocument();
    expect(screen.queryByText(/\+0,00/)).not.toBeInTheDocument();
    expect(screen.getByText("Открыта: 01.10.2026 18:04")).toBeInTheDocument();
    expect(screen.getByText("Закрыта: 01.10.2026 20:15")).toBeInTheDocument();
  });

  it("показывает ненулевую разницу со знаком и не подменяет её нулём", () => {
    /**
     * Проверяет, что для закрытой смены с расхождением видны ожидаемый и
     * фактический остаток, а расхождение выводится со знаком и суммой, а не
     * как «Без расхождений», в том числе при отрицательной разнице.
     */
    const positive = renderHistory([
      closedShift({
        expected_close_cents: 500000,
        actual_close_cents: 515000,
        difference_cents: 15000,
      }),
    ]);

    expect(screen.getByText(/Ожидаемый остаток: 5\s000,00\s₽/)).toBeInTheDocument();
    expect(screen.getByText(/Фактический остаток: 5\s150,00\s₽/)).toBeInTheDocument();
    expect(screen.getByText(/Расхождение: \+150,00\s₽/)).toBeInTheDocument();
    expect(screen.queryByText("Без расхождений")).not.toBeInTheDocument();
    positive.unmount();

    renderHistory([
      closedShift({
        expected_close_cents: 515000,
        actual_close_cents: 500000,
        difference_cents: -15000,
      }),
    ]);

    expect(screen.getByText(/Ожидаемый остаток: 5\s150,00\s₽/)).toBeInTheDocument();
    expect(screen.getByText(/Фактический остаток: 5\s000,00\s₽/)).toBeInTheDocument();
    expect(screen.getByText(/Расхождение: -150,00\s₽/)).toBeInTheDocument();
    expect(screen.queryByText(/\+150,00/)).not.toBeInTheDocument();
    expect(screen.queryByText("Без расхождений")).not.toBeInTheDocument();
  });
});
