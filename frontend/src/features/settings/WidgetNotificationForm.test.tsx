import { act, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ApiError } from "../../api";
import type { BackendWidgetNotification, WidgetNotificationPayload } from "../../api";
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

describe("Форма уведомлений слева от виджета", () => {
  it("создаёт уведомление с обрезанными полями и обновляет список без перезагрузки", async () => {
    `
    Проверяет, что перед отправкой текст и QR-ссылка обрезаются,
    созданное уведомление появляется в списке, а форма сбрасывается.
    `
    const { api, get, create } = setupWidgetNotificationsApi([]);
    render(<WidgetNotificationsSettings api={api} />);
    await screen.findByText("Уведомлений пока нет");

    fireEvent.change(textField(), { target: { value: "  Привет гостям  " } });
    fireEvent.click(guestsCheckbox());
    fireEvent.change(durationField(), { target: { value: "45" } });
    fireEvent.change(qrField(), { target: { value: "  https://example.com/qr  " } });
    fireEvent.click(screen.getByRole("button", { name: "Добавить уведомление" }));

    expect(await screen.findByText("Уведомление создано")).toBeInTheDocument();
    expect(create).toHaveBeenCalledWith({
      enabled: true,
      audience_clients: true,
      audience_guests: true,
      duration_seconds: 45,
      text: "Привет гостям",
      qr_url: "https://example.com/qr",
    } satisfies WidgetNotificationPayload);
    expect(screen.getByText("Привет гостям")).toBeInTheDocument();
    expect(screen.queryByText("Уведомлений пока нет")).not.toBeInTheDocument();
    expect(get).toHaveBeenCalledTimes(1);
    expect(textField()).toHaveValue("");
    expect(qrField()).toHaveValue("");
  });

  it.each(["", "   "])("не отправляет форму при пустом тексте (%j)", async (text) => {
    `
    Проверяет, что пустой или состоящий только из пробелов текст
    не доходит до сервера и сопровождается ошибкой валидации.
    `
    const { api, create } = setupWidgetNotificationsApi([]);
    render(<WidgetNotificationsSettings api={api} />);
    await screen.findByText("Уведомлений пока нет");

    fireEvent.change(textField(), { target: { value: text } });
    fireEvent.click(screen.getByRole("button", { name: "Добавить уведомление" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("Введите текст сообщения");
    expect(create).not.toHaveBeenCalled();
  });

  it("не отправляет форму без выбранной аудитории", async () => {
    `
    Проверяет, что снятие последней аудитории блокирует сохранение
    и показывает сообщение о обязательном выборе аудитории.
    `
    const { api, create } = setupWidgetNotificationsApi([]);
    render(<WidgetNotificationsSettings api={api} />);
    await screen.findByText("Уведомлений пока нет");

    fillValidForm();
    fireEvent.click(clientsCheckbox());
    fireEvent.click(screen.getByRole("button", { name: "Добавить уведомление" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("Выберите хотя бы одну аудиторию");
    expect(create).not.toHaveBeenCalled();
  });

  it.each([0, 86401, 20.5])("не отправляет форму при длительности %s вне допустимых целых 1..86400", async (duration) => {
    `
    Проверяет, что нулевая, дробная и превышающая максимум длительность
    отклоняются валидацией поля до обращения к серверу.
    `
    const { api, create } = setupWidgetNotificationsApi([]);
    render(<WidgetNotificationsSettings api={api} />);
    await screen.findByText("Уведомлений пока нет");

    fillValidForm();
    fireEvent.change(durationField(), { target: { value: String(duration) } });
    fireEvent.click(screen.getByRole("button", { name: "Добавить уведомление" }));

    expect(durationField()).toBeInvalid();
    expect(create).not.toHaveBeenCalled();
    expect(screen.queryByText("Уведомление создано")).not.toBeInTheDocument();
  });

  it.each([1, 86400])("принимает граничную длительность %i секунд", async (duration) => {
    `
    Проверяет, что обе границы допустимого диапазона длительности
    отправляются на сервер без клиентской ошибки.
    `
    const { api, create } = setupWidgetNotificationsApi([]);
    render(<WidgetNotificationsSettings api={api} />);
    await screen.findByText("Уведомлений пока нет");

    fillValidForm();
    fireEvent.change(durationField(), { target: { value: String(duration) } });
    fireEvent.click(screen.getByRole("button", { name: "Добавить уведомление" }));

    expect(await screen.findByText("Уведомление создано")).toBeInTheDocument();
    expect(create).toHaveBeenCalledWith(expect.objectContaining({ duration_seconds: duration }));
  });

  it("не отправляет форму при тексте длиннее 512 символов", async () => {
    `
    Проверяет, что сообщение свыше 512 символов отклоняется на клиенте
    и не приводит к запросу создания.
    `
    const { api, create } = setupWidgetNotificationsApi([]);
    render(<WidgetNotificationsSettings api={api} />);
    await screen.findByText("Уведомлений пока нет");

    fireEvent.change(textField(), { target: { value: "а".repeat(513) } });
    fireEvent.click(screen.getByRole("button", { name: "Добавить уведомление" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("Текст сообщения не должен превышать 512 символов");
    expect(create).not.toHaveBeenCalled();
  });

  it("показывает ошибку валидации сервера, сохраняет ввод и позволяет повторить отправку", async () => {
    `
    Проверяет, что отказ сервера с 400 показывает его текст, не сбрасывает
    введённые поля и после повторной отправки обновляет список.
    `
    const { api, create } = setupWidgetNotificationsApi([]);
    create.mockRejectedValueOnce(new ApiError(400, "Некорректная ссылка QR"));
    render(<WidgetNotificationsSettings api={api} />);
    await screen.findByText("Уведомлений пока нет");

    fireEvent.change(textField(), { target: { value: "  Важное сообщение  " } });
    fireEvent.change(qrField(), { target: { value: "  not-a-url  " } });
    fireEvent.click(screen.getByRole("button", { name: "Добавить уведомление" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("Некорректная ссылка QR");
    expect(screen.queryByText("Уведомление создано")).not.toBeInTheDocument();
    expect(textField()).toHaveValue("  Важное сообщение  ");
    expect(qrField()).toHaveValue("  not-a-url  ");

    fireEvent.click(screen.getByRole("button", { name: "Добавить уведомление" }));

    expect(await screen.findByText("Уведомление создано")).toBeInTheDocument();
    expect(create).toHaveBeenLastCalledWith(expect.objectContaining({
      text: "Важное сообщение",
      qr_url: "not-a-url",
    }));
    expect(screen.getByText("Важное сообщение")).toBeInTheDocument();
  });

  it("блокирует поля и кнопки формы во время сохранения", async () => {
    `
    Проверяет, что пока запрос создания не завершён, все поля и кнопка
    отправки недоступны, а после ответа форма снова разблокируется.
    `
    const { api, create } = setupWidgetNotificationsApi([]);
    let resolveCreate!: (value: BackendWidgetNotification) => void;
    create.mockImplementationOnce(() => new Promise<BackendWidgetNotification>((resolve) => {
      resolveCreate = resolve;
    }));
    render(<WidgetNotificationsSettings api={api} />);
    await screen.findByText("Уведомлений пока нет");

    fillValidForm();
    fireEvent.click(screen.getByRole("button", { name: "Добавить уведомление" }));

    expect(await screen.findByRole("button", { name: "Сохраняем…" })).toBeDisabled();
    expect(screen.getByRole("status")).toHaveTextContent("Сохраняем…");
    expect(showCheckbox()).toBeDisabled();
    expect(clientsCheckbox()).toBeDisabled();
    expect(guestsCheckbox()).toBeDisabled();
    expect(durationField()).toBeDisabled();
    expect(textField()).toBeDisabled();
    expect(qrField()).toBeDisabled();

    await act(async () => {
      resolveCreate(makeNotification({ id: "notif-2", text: "Новое уведомление" }));
    });

    expect(await screen.findByText("Уведомление создано")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Добавить уведомление" })).toBeEnabled();
  });

  it("заполняет форму при редактировании, сохраняет изменения и обновляет список", async () => {
    `
    Проверяет, что редактирование загружает текущие значения уведомления,
    отправляет PUT с обрезанным текстом и отражает новые данные в списке.
    `
    const { api, get, update } = setupWidgetNotificationsApi([
      makeNotification({
        enabled: false,
        audience_clients: false,
        audience_guests: true,
        duration_seconds: 60,
        text: "Старый текст",
        qr_url: "",
      }),
    ]);
    render(<WidgetNotificationsSettings api={api} />);
    await screen.findByText("Старый текст");

    fireEvent.click(screen.getByRole("button", { name: "Редактировать" }));

    expect(screen.getByRole("heading", { name: "Редактировать уведомление" })).toBeInTheDocument();
    expect(showCheckbox()).not.toBeChecked();
    expect(clientsCheckbox()).not.toBeChecked();
    expect(guestsCheckbox()).toBeChecked();
    expect(durationField()).toHaveValue(60);
    expect(textField()).toHaveValue("Старый текст");
    expect(qrField()).toHaveValue("");

    fireEvent.click(showCheckbox());
    fireEvent.change(textField(), { target: { value: "  Обновлённый текст  " } });
    fireEvent.click(screen.getByRole("button", { name: "Сохранить изменения" }));

    expect(await screen.findByText("Уведомление обновлено")).toBeInTheDocument();
    expect(update).toHaveBeenCalledWith("notif-1", {
      enabled: true,
      audience_clients: false,
      audience_guests: true,
      duration_seconds: 60,
      text: "Обновлённый текст",
      qr_url: "",
    } satisfies WidgetNotificationPayload);
    const details = screen.getByText("Обновлённый текст").parentElement!;
    expect(within(details).getByText("Показывать")).toBeInTheDocument();
    expect(get).toHaveBeenCalledTimes(1);
    expect(screen.getByRole("heading", { name: "Новое уведомление" })).toBeInTheDocument();
  });

  it("отменяет редактирование без запроса на обновление", async () => {
    `
    Проверяет, что кнопка отмены возвращает форму создания
    и не отправляет изменение на сервер.
    `
    const { api, update } = setupWidgetNotificationsApi();
    render(<WidgetNotificationsSettings api={api} />);
    await screen.findByText("Добро пожаловать!");

    fireEvent.click(screen.getByRole("button", { name: "Редактировать" }));
    fireEvent.click(screen.getByRole("button", { name: "Отмена" }));

    expect(screen.getByRole("heading", { name: "Новое уведомление" })).toBeInTheDocument();
    expect(update).not.toHaveBeenCalled();
  });
});
