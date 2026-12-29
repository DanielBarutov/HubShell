import { fireEvent, screen } from "@testing-library/react";
import { vi } from "vitest";
import { GameClubApi } from "../api";
import type { BackendWidgetNotification } from "../api";

const timestamps = {
  created_at: "2026-12-29T10:00:00Z",
  updated_at: "2026-12-29T10:00:00Z",
};

export function makeNotification(overrides: Partial<BackendWidgetNotification> = {}): BackendWidgetNotification {
  return {
    id: "notif-1",
    enabled: true,
    audience_clients: true,
    audience_guests: false,
    duration_seconds: 20,
    text: "Добро пожаловать!",
    qr_url: "https://example.com/bonus",
    revision: 1,
    ...timestamps,
    ...overrides,
  };
}

export function setupWidgetNotificationsApi(initialItems: BackendWidgetNotification[] = [makeNotification()]) {
  let items = [...initialItems];
  const api = new GameClubApi("/api/v1");
  const get = vi.spyOn(api, "getWidgetNotifications").mockImplementation(async () => [...items]);
  const create = vi.spyOn(api, "createWidgetNotification").mockImplementation(async (body) => {
    const created = makeNotification({ ...body, id: `notif-${items.length + 1}`, revision: 1 });
    items = [...items, created];
    return created;
  });
  const update = vi.spyOn(api, "updateWidgetNotification").mockImplementation(async (id, body) => {
    const existing = items.find((item) => item.id === id);
    const updated = makeNotification({
      ...body,
      id,
      revision: (existing?.revision ?? 1) + 1,
      created_at: existing?.created_at ?? timestamps.created_at,
    });
    items = items.map((item) => (item.id === id ? updated : item));
    return updated;
  });
  const remove = vi.spyOn(api, "deleteWidgetNotification").mockImplementation(async (id) => {
    items = items.filter((item) => item.id !== id);
  });
  return { api, get, create, update, remove };
}

export const textField = () => screen.getByLabelText("Текст сообщения");
export const qrField = () => screen.getByLabelText("Ссылка для QR-кода (необязательно)");
export const durationField = () => screen.getByLabelText("Длительность показа, секунд");
export const showCheckbox = () => screen.getByRole("checkbox", { name: "Показывать" });
export const clientsCheckbox = () => screen.getByRole("checkbox", { name: "Клиенты" });
export const guestsCheckbox = () => screen.getByRole("checkbox", { name: "Гости" });

export function fillValidForm(text = "Новое уведомление") {
  fireEvent.change(textField(), { target: { value: text } });
}
