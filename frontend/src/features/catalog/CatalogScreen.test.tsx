import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { ApiError } from "../../api";
import type { BackendTariff, BackendWorkstationGroup, GameClubApi } from "../../api";
import { CatalogView } from "./CatalogScreen";

const groups: BackendWorkstationGroup[] = [
  {
    id: "vip",
    name: "VIP-зона",
    theme: "vip",
    per_minute_price_cents: 0,
    updated_at: null,
  },
];

const baseTariff: BackendTariff = {
  id: "regular",
  name: "Дневной час",
  group_id: "vip",
  duration_minutes: 60,
  price_cents: 30_000,
  valid_from: "2026-08-27T12:00:00Z",
  valid_to: null,
  active: true,
  tariff_key: "day-hour",
  version: 3,
  lifecycle: "published",
  billing_mode: "block",
  price_per_minute_cents: 0,
  free_minutes: 0,
  time_restricted: false,
  sale_window_start_minute: null,
  sale_window_end_minute: null,
  usage_window_start_minute: null,
  usage_window_end_minute: null,
  window_timezone: null,
  audience: "all",
  sale_channel: "both",
};

function renderCatalog(
  tariffs: BackendTariff[],
  api: Partial<GameClubApi> = {},
  onRefresh = vi.fn(),
) {
  render(
    <CatalogView
      api={api as unknown as GameClubApi}
      groups={groups}
      tariffs={tariffs}
      discountRules={[]}
      products={[]}
      categories={[]}
      onRefresh={onRefresh}
    />,
  );
  return { onRefresh };
}

function openDetails(tariff: BackendTariff): HTMLElement {
  const card = screen.getByText(tariff.name).closest("article");
  expect(card).not.toBeNull();
  fireEvent.click(within(card!).getByRole("button", { name: "Подробнее" }));
  return screen.getByRole("dialog", {
    name: `Параметры тарифа ${tariff.name}`,
  });
}

function detailValue(dialog: HTMLElement, label: string): HTMLElement {
  const term = within(dialog).getByText(label);
  return term.nextElementSibling as HTMLElement;
}

describe("Карточки тарифов в каталоге", () => {
  it("показывает в модальном окне все поля обычного тарифа без ложных null-значений", () => {
    renderCatalog([baseTariff]);

    const dialog = openDetails(baseTariff);

    expect(detailValue(dialog, "Зона/группа")).toHaveTextContent("VIP-зона");
    expect(detailValue(dialog, "Тип оборудования")).toHaveTextContent("ПК");
    expect(detailValue(dialog, "Длительность")).toHaveTextContent("60 мин");
    expect(detailValue(dialog, "Цена")).toHaveTextContent("300 ₽");
    expect(detailValue(dialog, "Режим оплаты")).toHaveTextContent("Блок");
    expect(detailValue(dialog, "Окна продажи и использования")).toHaveTextContent(
      "Без ограничений",
    );
    expect(detailValue(dialog, "Аудитория")).toHaveTextContent("Все");
    expect(detailValue(dialog, "Период действия")).toHaveTextContent("бессрочно");
    expect(detailValue(dialog, "Период действия")).toHaveTextContent("2026");
    expect(detailValue(dialog, "Версия")).toHaveTextContent("v3");
    expect(detailValue(dialog, "Статус")).toHaveTextContent("Опубликован");
    expect(dialog).not.toHaveTextContent(/\bnull\b|\bundefined\b/);
  });

  it("показывает окна продажи и использования, аудиторию и период time_restricted тарифа", () => {
    const restricted: BackendTariff = {
      ...baseTariff,
      id: "night",
      name: "Ночной пакет",
      group_id: null,
      duration_minutes: 660,
      price_cents: 50_000,
      valid_from: "2026-08-27T12:00:00Z",
      valid_to: "2027-01-01T12:00:00Z",
      tariff_key: "night",
      version: 2,
      time_restricted: true,
      sale_window_start_minute: 22 * 60,
      sale_window_end_minute: 6 * 60,
      usage_window_start_minute: 22 * 60,
      usage_window_end_minute: 8 * 60,
      window_timezone: "Europe/Moscow",
      audience: "guest",
    };
    renderCatalog([restricted]);

    const dialog = openDetails(restricted);

    expect(detailValue(dialog, "Зона/группа")).toHaveTextContent("Все зоны");
    expect(detailValue(dialog, "Длительность")).toHaveTextContent("660 мин");
    expect(detailValue(dialog, "Цена")).toHaveTextContent("500 ₽");
    expect(detailValue(dialog, "Окна продажи и использования")).toHaveTextContent(
      "22:00–06:00 / 22:00–08:00 (Europe/Moscow)",
    );
    expect(detailValue(dialog, "Аудитория")).toHaveTextContent("Гости");
    expect(detailValue(dialog, "Период действия")).toHaveTextContent("2026");
    expect(detailValue(dialog, "Период действия")).toHaveTextContent("2027");
    expect(detailValue(dialog, "Период действия")).not.toHaveTextContent("бессрочно");
    expect(detailValue(dialog, "Версия")).toHaveTextContent("v2");
    expect(dialog).not.toHaveTextContent(/\bnull\b|\bundefined\b/);
  });

  it("показывает зону VIP-зона для валидного блочного Xbox-тарифа", () => {
    const xbox: BackendTariff = {
      ...baseTariff,
      id: "xbox-vip",
      name: "Xbox VIP час",
      group_id: "vip",
      equipment_type: "xbox",
      duration_minutes: 60,
      price_cents: 30_000,
      tariff_key: "xbox-vip",
      version: 1,
      lifecycle: "published",
      active: true,
      billing_mode: "block",
      price_per_minute_cents: 0,
      free_minutes: 0,
      audience: "guest",
      sale_channel: "operator",
    };
    renderCatalog([xbox]);

    const dialog = openDetails(xbox);

    expect(detailValue(dialog, "Зона/группа")).toHaveTextContent("VIP-зона");
    expect(detailValue(dialog, "Тип оборудования")).toHaveTextContent("Xbox");
    expect(detailValue(dialog, "Длительность")).toHaveTextContent("60 мин");
    expect(detailValue(dialog, "Цена")).toHaveTextContent("300 ₽");
    expect(detailValue(dialog, "Режим оплаты")).toHaveTextContent("Блок");
    expect(detailValue(dialog, "Аудитория")).toHaveTextContent("Гости");
    expect(detailValue(dialog, "Статус")).toHaveTextContent("Опубликован");
    expect(dialog).not.toHaveTextContent(/\bnull\b|\bundefined\b/);
  });

  it("показывает все зоны для валидного блочного Xbox-тарифа без группы", () => {
    const xbox: BackendTariff = {
      ...baseTariff,
      id: "xbox-global",
      name: "Xbox общий час",
      group_id: null,
      equipment_type: "xbox",
      duration_minutes: 60,
      price_cents: 30_000,
      tariff_key: "xbox-global",
      version: 1,
      lifecycle: "draft",
      active: false,
      billing_mode: "block",
      price_per_minute_cents: 0,
      free_minutes: 0,
      audience: "guest",
      sale_channel: "operator",
    };
    renderCatalog([xbox]);

    const dialog = openDetails(xbox);

    expect(detailValue(dialog, "Зона/группа")).toHaveTextContent("Все зоны");
    expect(detailValue(dialog, "Тип оборудования")).toHaveTextContent("Xbox");
    expect(detailValue(dialog, "Режим оплаты")).toHaveTextContent("Блок");
    expect(detailValue(dialog, "Аудитория")).toHaveTextContent("Гости");
    expect(detailValue(dialog, "Статус")).toHaveTextContent("Черновик");
    expect(dialog).not.toHaveTextContent(/\bnull\b|\bundefined\b/);
  });

  it("восстанавливает архивный тариф, блокирует кнопку на время запроса и обновляет каталог", async () => {
    const archived: BackendTariff = {
      ...baseTariff,
      id: "archived",
      name: "Архивный час",
      lifecycle: "archived",
      active: false,
    };
    let resolveRestore!: (value: BackendTariff) => void;
    const restoreTariff = vi.fn(
      () =>
        new Promise<BackendTariff>((resolve) => {
          resolveRestore = resolve;
        }),
    );
    const { onRefresh } = renderCatalog([archived], { restoreTariff });

    fireEvent.click(
      screen.getByRole("checkbox", { name: "Показать архивные" }),
    );
    const card = screen.getByText(archived.name).closest("article")!;
    const restoreButton = within(card).getByRole("button", {
      name: /Восстановить/,
    });
    fireEvent.click(restoreButton);

    expect(restoreTariff).toHaveBeenCalledWith("archived");
    expect(restoreButton).toBeDisabled();
    expect(onRefresh).not.toHaveBeenCalled();

    await act(async () => {
      resolveRestore({ ...archived, lifecycle: "draft", active: false });
    });

    await waitFor(() => expect(onRefresh).toHaveBeenCalledTimes(1));
    await waitFor(() => expect(restoreButton).toBeEnabled());
  });

  it("показывает ошибку API при восстановлении и не обновляет каталог", async () => {
    const archived: BackendTariff = {
      ...baseTariff,
      id: "archived-error",
      name: "Недоступный архив",
      lifecycle: "archived",
      active: false,
    };
    const restoreTariff = vi
      .fn()
      .mockRejectedValue(new ApiError(409, "Тариф уже восстановлен"));
    const { onRefresh } = renderCatalog([archived], { restoreTariff });

    fireEvent.click(
      screen.getByRole("checkbox", { name: "Показать архивные" }),
    );
    const card = screen.getByText(archived.name).closest("article")!;
    const restoreButton = within(card).getByRole("button", {
      name: /Восстановить/,
    });
    fireEvent.click(restoreButton);

    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Тариф уже восстановлен",
    );
    expect(onRefresh).not.toHaveBeenCalled();
    expect(restoreButton).toBeEnabled();

    fireEvent.click(restoreButton);
    await waitFor(() => expect(restoreTariff).toHaveBeenCalledTimes(2));
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Тариф уже восстановлен",
    );
    expect(onRefresh).not.toHaveBeenCalled();
  });

  it("блокирует кнопку каждого тарифа до завершения его собственного запроса", async () => {
    const first: BackendTariff = {
      ...baseTariff,
      id: "archived-first",
      name: "Первый архив",
      lifecycle: "archived",
      active: false,
    };
    const second: BackendTariff = {
      ...baseTariff,
      id: "archived-second",
      name: "Второй архив",
      lifecycle: "archived",
      active: false,
    };
    let resolveFirst!: (value: BackendTariff) => void;
    let resolveSecond!: (value: BackendTariff) => void;
    const restoreTariff = vi.fn(
      (tariffId: string) =>
        new Promise<BackendTariff>((resolve) => {
          if (tariffId === first.id) {
            resolveFirst = resolve;
          } else {
            resolveSecond = resolve;
          }
        }),
    );
    const { onRefresh } = renderCatalog([first, second], { restoreTariff });

    fireEvent.click(
      screen.getByRole("checkbox", { name: "Показать архивные" }),
    );
    const firstCard = screen.getByText(first.name).closest("article")!;
    const secondCard = screen.getByText(second.name).closest("article")!;
    const firstButton = within(firstCard).getByRole("button", {
      name: /Восстановить/,
    });
    const secondButton = within(secondCard).getByRole("button", {
      name: /Восстановить/,
    });

    fireEvent.click(firstButton);
    fireEvent.click(secondButton);
    expect(restoreTariff).toHaveBeenCalledWith(first.id);
    expect(restoreTariff).toHaveBeenCalledWith(second.id);
    expect(firstButton).toBeDisabled();
    expect(secondButton).toBeDisabled();

    await act(async () => {
      resolveSecond({ ...second, lifecycle: "draft", active: false });
    });
    await waitFor(() => expect(onRefresh).toHaveBeenCalledTimes(1));
    await waitFor(() => expect(secondButton).toBeEnabled());
    expect(firstButton).toBeDisabled();

    await act(async () => {
      resolveFirst({ ...first, lifecycle: "draft", active: false });
    });
    await waitFor(() => expect(onRefresh).toHaveBeenCalledTimes(2));
    await waitFor(() => expect(firstButton).toBeEnabled());
  });

  it("сохраняет действия публикации черновика и архивации опубликованного тарифа", async () => {
    const draft: BackendTariff = {
      ...baseTariff,
      id: "draft",
      name: "Черновой час",
      lifecycle: "draft",
      active: false,
    };
    const published: BackendTariff = {
      ...baseTariff,
      id: "published",
      name: "Действующий час",
      lifecycle: "published",
      active: true,
    };
    const publishTariff = vi
      .fn()
      .mockResolvedValue({ ...draft, lifecycle: "published", active: true });
    const archiveTariff = vi
      .fn()
      .mockResolvedValue({ ...published, lifecycle: "archived", active: false });
    const { onRefresh } = renderCatalog([draft, published], {
      publishTariff,
      archiveTariff,
    });

    const draftCard = screen.getByText(draft.name).closest("article")!;
    fireEvent.click(
      within(draftCard).getByRole("button", { name: /Опубликовать/ }),
    );
    await waitFor(() => expect(publishTariff).toHaveBeenCalledWith("draft"));
    await waitFor(() => expect(onRefresh).toHaveBeenCalledTimes(1));

    const publishedCard = screen.getByText(published.name).closest("article")!;
    fireEvent.click(
      within(publishedCard).getByRole("button", { name: /Архивировать/ }),
    );
    await waitFor(() => expect(archiveTariff).toHaveBeenCalledWith("published"));
    await waitFor(() => expect(onRefresh).toHaveBeenCalledTimes(2));
  });
});
