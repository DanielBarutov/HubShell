import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { expect, it, vi } from "vitest";
import type { ClientHistoryEntry, ClientHistoryPage, GameClubApi } from "../../api";
import { ClientHistory } from "./ClientHistory";

const topUp: ClientHistoryEntry = {
  id: "deposit", occurred_at: "2026-12-17T22:00:00Z", kind: "top_up", amount_cents: 20_000,
  operation_count: 1, session_id: null, reason: null, actor_id: null, payment_parts: [],
  session_started_at: null, session_ended_at: null, session_status: null,
  workstation_id: null, tariff_id: null, product_name: null, quantity: null,
  duration_minutes: null, bonus_amount_cents: null,
};
const page = (...items: ClientHistoryEntry[]): ClientHistoryPage => ({ items, next_cursor: null });
const lists = { workstations: [], tariffs: [], paymentMethods: [] };

it("показывает пополнение, раскрывает поминутку и загружает следующую страницу", async () => {
  const minutes: ClientHistoryEntry = {
    ...topUp, id: "minutes", kind: "minutes", amount_cents: -2_500, session_id: "game",
    operation_count: 25,
  };
  const cursor = { occurred_at: topUp.occurred_at, id: topUp.id };
  const read = vi.fn<GameClubApi["listClientHistory"]>()
    .mockResolvedValueOnce({ items: [minutes, topUp], next_cursor: cursor })
    .mockResolvedValueOnce(page({ ...minutes, id: "minute-1", amount_cents: -100, operation_count: 1 }))
    .mockResolvedValueOnce(page({ ...topUp, id: "other", kind: "debit", amount_cents: -50 }));
  vi.useFakeTimers({ toFake: ["Date"] });
  vi.setSystemTime(new Date("2026-12-17T21:00:00Z"));
  try {
    render(<ClientHistory {...lists} clientId="client" api={{ listClientHistory: read } as unknown as GameClubApi} />);
    expect(await screen.findByText("+200 ₽")).toBeInTheDocument();
    expect(read).toHaveBeenCalledWith("client", expect.objectContaining({
      startAt: "2026-12-17T21:00:00.000Z", endAt: "2026-12-18T21:00:00.000Z",
    }), expect.any(AbortSignal));
    const expand = screen.getByRole("button", { name: "Показать списания (25)" });
    const row = expand.closest("li")!;
    fireEvent.click(expand);
    expect(await within(row).findByText("-1 ₽")).toBeInTheDocument();
    expect(read).toHaveBeenNthCalledWith(2, "client", expect.objectContaining({ sessionId: "game", kind: "minutes" }), expect.any(AbortSignal));
    fireEvent.click(screen.getByRole("button", { name: "Показать ещё" }));
    expect(await screen.findByText("-0,5 ₽")).toBeInTheDocument();
    expect(screen.getByText("+200 ₽")).toBeInTheDocument();
    expect(read).toHaveBeenNthCalledWith(3, "client", expect.objectContaining({ before: cursor }), expect.any(AbortSignal));
  } finally {
    vi.useRealTimers();
  }
});

it("игнорирует ответ старого клиента и повторяет запрос после ошибки", async () => {
  let resolve!: (value: ClientHistoryPage) => void;
  const read = vi.fn<GameClubApi["listClientHistory"]>()
    .mockImplementationOnce(() => new Promise((done) => { resolve = done; }))
    .mockRejectedValueOnce(new Error("network"))
    .mockResolvedValueOnce(page())
    .mockResolvedValueOnce(page(topUp));
  const api = { listClientHistory: read } as unknown as GameClubApi;
  const { rerender } = render(<ClientHistory {...lists} clientId="first" api={api} />);
  rerender(<ClientHistory {...lists} clientId="second" api={api} />);
  expect(await screen.findByRole("alert")).toHaveTextContent("Не удалось загрузить историю.");
  expect(read.mock.calls[0][2]?.aborted).toBe(true);
  resolve(page(topUp));
  fireEvent.click(screen.getByRole("button", { name: "Повторить" }));
  expect(await screen.findByText("За этот период операций нет.")).toBeInTheDocument();
  expect(screen.queryByText("+200 ₽")).not.toBeInTheDocument();
  fireEvent.change(screen.getByLabelText("Тип операции"), { target: { value: "top_up" } });
  await waitFor(() => expect(read).toHaveBeenLastCalledWith("second", expect.objectContaining({ kind: "top_up" }), expect.any(AbortSignal)));
  expect(await screen.findByText("+200 ₽")).toBeInTheDocument();
});
