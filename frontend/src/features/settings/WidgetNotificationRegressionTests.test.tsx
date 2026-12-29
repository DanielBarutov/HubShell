import { act, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { BackendWidgetNotification, WidgetNotificationPayload } from "../../api";
import { WidgetNotificationForm } from "./WidgetNotificationForm";
import { WidgetNotificationsSettings } from "./WidgetNotificationsSettings";
import {
  clientsCheckbox,
  durationField,
  fillValidForm,
  guestsCheckbox,
  makeNotification,
  qrField,
  setupWidgetNotificationsApi,
  showCheckbox,
  textField,
} from "../../test/widgetNotificationTestUtils";

afterEach(() => {
  vi.restoreAllMocks();
});

function setupWithoutRefetch(initialItems: BackendWidgetNotification[] = [makeNotification()]) {
  const state = setupWidgetNotificationsApi(initialItems);
  state.get
    .mockImplementationOnce(async () => [...initialItems])
    .mockImplementation(async () => {
      throw new Error("Повторный GET списка не должен вызываться");
    });
  return state;
}

describe("Регрессии настроек уведомлений слева от виджета", () => {
  it("применяет ответ POST к списку без повторного GET и без ошибки записи", async () => {
    `
    Проверяет, что после успешного создания запись берётся из ответа POST:
    список обновляется, повторного чтения нет и ошибка/повтор создания не предлагаются.
    `
    const { api, get, create } = setupWithoutRefetch([]);
    render(<WidgetNotificationsSettings api={api} />);
    await screen.findByText("Уведомлений пока нет");

    fillValidForm("  Без повторного GET  ");
    fireEvent.click(screen.getByRole("button", { name: "Добавить уведомление" }));

    expect(await screen.findByText("Уведомление создано")).toBeInTheDocument();
    expect(screen.getByText("Без повторного GET")).toBeInTheDocument();
    expect(create).toHaveBeenCalledTimes(1);
    expect(get).toHaveBeenCalledTimes(1);
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Загрузить заново" })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Добавить уведомление" })).toBeEnabled();
  });

  it("применяет ответ PUT к списку без повторного GET и без ошибки записи", async () => {
    `
    Проверяет, что обновлённая запись берётся из ответа PUT:
    список меняется локально, GET не повторяется и ошибок сохранения нет.
    `
    const { api, get, update } = setupWithoutRefetch();
    render(<WidgetNotificationsSettings api={api} />);
    await screen.findByText("Добро пожаловать!");

    fireEvent.click(screen.getByRole("button", { name: "Редактировать" }));
    fireEvent.change(textField(), { target: { value: "  Обновлено без GET  " } });
    fireEvent.click(screen.getByRole("button", { name: "Сохранить изменения" }));

    expect(await screen.findByText("Уведомление обновлено")).toBeInTheDocument();
    expect(screen.getByText("Обновлено без GET")).toBeInTheDocument();
    expect(update).toHaveBeenCalledTimes(1);
    expect(get).toHaveBeenCalledTimes(1);
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Загрузить заново" })).not.toBeInTheDocument();
  });

  it("удаляет строку локально при ответе DELETE 204 без повторного GET", async () => {
    `
    Проверяет, что пустой ответ 204 удаляет уведомление из списка
    без повторного чтения, ошибки и кнопки повтора загрузки.
    `
    vi.spyOn(window, "confirm").mockReturnValue(true);
    const { api, get, remove } = setupWithoutRefetch();
    remove.mockResolvedValueOnce(undefined);
    render(<WidgetNotificationsSettings api={api} />);
    await screen.findByText("Добро пожаловать!");

    fireEvent.click(screen.getByRole("button", { name: "Удалить" }));

    expect(await screen.findByText("Уведомление удалено")).toBeInTheDocument();
    expect(remove).toHaveBeenCalledWith("notif-1");
    expect(get).toHaveBeenCalledTimes(1);
    expect(screen.getByText("Уведомлений пока нет")).toBeInTheDocument();
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Загрузить заново" })).not.toBeInTheDocument();
  });

  it("блокирует все действия списка и формы во время отложенного PUT и сохраняет другие записи", async () => {
    `
    Проверяет, что пока PUT для A не завершён, нельзя редактировать, удалять,
    создавать или переключать записи, а после завершения данные B не повреждены.
    `
    const { api, update } = setupWidgetNotificationsApi([
      makeNotification({ id: "notif-a", text: "A" }),
      makeNotification({ id: "notif-b", text: "B" }),
    ]);
    let resolveUpdate!: (value: BackendWidgetNotification) => void;
    update.mockImplementationOnce(() => new Promise((resolve) => { resolveUpdate = resolve; }));
    render(<WidgetNotificationsSettings api={api} />);
    await screen.findByText("B");

    fireEvent.click(screen.getAllByRole("button", { name: "Редактировать" })[0]);
    fireEvent.change(textField(), { target: { value: "  A новая  " } });
    fireEvent.click(screen.getByRole("button", { name: "Сохранить изменения" }));

    expect(await screen.findByRole("button", { name: "Сохраняем…" })).toBeDisabled();
    for (const button of screen.getAllByRole("button", { name: "Редактировать" })) {
      expect(button).toBeDisabled();
    }
    for (const button of screen.getAllByRole("button", { name: "Удалить" })) {
      expect(button).toBeDisabled();
    }
    for (const control of [showCheckbox(), clientsCheckbox(), guestsCheckbox(), durationField(), textField(), qrField()]) {
      expect(control).toBeDisabled();
    }
    expect(screen.getByRole("button", { name: "Отмена" })).toBeDisabled();

    await act(async () => {
      resolveUpdate(makeNotification({ id: "notif-a", text: "A новая" }));
    });

    expect(await screen.findByText("Уведомление обновлено")).toBeInTheDocument();
    expect(screen.getByText("A новая")).toBeInTheDocument();
    expect(screen.getByText("B")).toBeInTheDocument();
    expect(screen.getAllByRole("button", { name: "Редактировать" })[1]).toBeEnabled();
    fireEvent.click(screen.getAllByRole("button", { name: "Редактировать" })[1]);
    expect(textField()).toHaveValue("B");
  });

  it("блокирует все действия списка и формы во время отложенного DELETE", async () => {
    `
    Проверяет, что пока удаление не завершено, все кнопки списка и поля формы
    заблокированы, а после ответа доступность восстанавливается.
    `
    vi.spyOn(window, "confirm").mockReturnValue(true);
    const { api, remove } = setupWidgetNotificationsApi([
      makeNotification({ id: "notif-a", text: "A" }),
      makeNotification({ id: "notif-b", text: "B" }),
    ]);
    let resolveRemove!: () => void;
    remove.mockImplementationOnce(() => new Promise<void>((resolve) => { resolveRemove = resolve; }));
    render(<WidgetNotificationsSettings api={api} />);
    await screen.findByText("B");

    fireEvent.click(screen.getAllByRole("button", { name: "Удалить" })[0]);

    expect(await screen.findByRole("button", { name: "Удаляем…" })).toBeDisabled();
    for (const button of screen.getAllByRole("button", { name: "Редактировать" })) {
      expect(button).toBeDisabled();
    }
    expect(screen.getByRole("button", { name: "Добавить уведомление" })).toBeDisabled();
    expect(textField()).toBeDisabled();

    await act(async () => {
      resolveRemove();
    });

    expect(await screen.findByText("Уведомление удалено")).toBeInTheDocument();
    expect(screen.getByText("B")).toBeInTheDocument();
    expect(screen.getAllByRole("button", { name: "Редактировать" })[0]).toBeEnabled();
  });

  it("завершение отложенного PUT для A не уничтожает черновик формы B", async () => {
    `
    Проверяет, что отложенное сохранение одной формы не сбрасывает
    введённый черновик другой формы при использовании общего onSave-контракта.
    `
    const a = makeNotification({ id: "notif-a", text: "A" });
    const b = makeNotification({ id: "notif-b", text: "B" });
    let resolveSaveA!: () => void;
    const onSaveA = vi.fn(() => new Promise<void>((resolve) => { resolveSaveA = resolve; }));
    const onSaveB = vi.fn(async (_payload: WidgetNotificationPayload) => {});
    const { container } = render(
      <>
        <WidgetNotificationForm notification={a} saving={false} disabled={false} onSave={onSaveA} onCancel={() => {}} />
        <WidgetNotificationForm notification={b} saving={false} disabled={false} onSave={onSaveB} onCancel={() => {}} />
      </>,
    );
    const [formA, formB] = Array.from(container.querySelectorAll("form"));
    fireEvent.change(within(formB).getByLabelText("Текст сообщения"), { target: { value: "Черновик B" } });
    fireEvent.click(within(formA).getByRole("button", { name: "Сохранить изменения" }));

    await act(async () => {
      resolveSaveA();
    });

    expect(onSaveA).toHaveBeenCalledTimes(1);
    expect(onSaveB).not.toHaveBeenCalled();
    expect(within(formB).getByLabelText("Текст сообщения")).toHaveValue("Черновик B");
    expect(within(formB).getByRole("button", { name: "Сохранить изменения" })).toBeEnabled();
  });

  it("пропускает текст из 512 эмодзи, считая длину по кодовым точкам", async () => {
    `
    Проверяет, что сообщение из 512 суррогатных пар Unicode проходит
    клиентскую проверку и отправляется на сервер без изменений.
    `
    const { api, create } = setupWidgetNotificationsApi([]);
    render(<WidgetNotificationsSettings api={api} />);
    await screen.findByText("Уведомлений пока нет");

    fireEvent.change(textField(), { target: { value: "😀".repeat(512) } });
    fireEvent.click(screen.getByRole("button", { name: "Добавить уведомление" }));

    expect(await screen.findByText("Уведомление создано")).toBeInTheDocument();
    expect(create).toHaveBeenCalledWith(expect.objectContaining({ text: "😀".repeat(512) }));
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });

  it("отклоняет текст из 513 эмодзи по числу кодовых точек", async () => {
    `
    Проверяет, что сообщение из 513 суррогатных пар Unicode отклоняется
    на клиенте до обращения к серверу.
    `
    const { api, create } = setupWidgetNotificationsApi([]);
    render(<WidgetNotificationsSettings api={api} />);
    await screen.findByText("Уведомлений пока нет");

    fireEvent.change(textField(), { target: { value: "😀".repeat(513) } });
    fireEvent.click(screen.getByRole("button", { name: "Добавить уведомление" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("Текст сообщения не должен превышать 512 символов");
    expect(create).not.toHaveBeenCalled();
  });
});
