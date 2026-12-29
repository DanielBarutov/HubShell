import { act, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ApiError } from "../../api";
import { SettingsView } from "./SettingsScreen";
import { WidgetNotificationsSettings } from "./WidgetNotificationsSettings";
import { fillValidForm, makeNotification, setupWidgetNotificationsApi, textField } from "../../test/widgetNotificationTestUtils";

afterEach(() => {
  vi.restoreAllMocks();
});

describe("Настройки уведомлений слева от виджета", () => {
  it("загружает и показывает уведомление с текстом, аудиториями, длительностью и флагом показа", async () => {
    `
    Проверяет, что после загрузки список отображает сохранённые данные
    уведомления, а форма готова к созданию нового.
    `
    const { api, get } = setupWidgetNotificationsApi([
      makeNotification({ audience_clients: false, audience_guests: true, enabled: false, duration_seconds: 45 }),
    ]);
    render(<WidgetNotificationsSettings api={api} />);

    expect(screen.getByRole("status")).toHaveTextContent("Загружаем уведомления");
    const title = await screen.findByText("Добро пожаловать!");
    const details = title.parentElement!;
    expect(within(details).getByText("Скрыто")).toBeInTheDocument();
    expect(within(details).getByText("Гости")).toBeInTheDocument();
    expect(within(details).queryByText("Клиенты")).not.toBeInTheDocument();
    expect(within(details).getByText("45 сек.")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Редактировать" })).toBeEnabled();
    expect(screen.getByRole("button", { name: "Удалить" })).toBeEnabled();
    expect(get).toHaveBeenCalledTimes(1);
  });

  it("показывает пустой список и форму создания, когда уведомлений нет", async () => {
    `
    Проверяет, что пустой ответ сервера отображается отдельным сообщением
    и не скрывает форму добавления уведомления.
    `
    const { api } = setupWidgetNotificationsApi([]);
    render(<WidgetNotificationsSettings api={api} />);

    expect(await screen.findByText("Уведомлений пока нет")).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Новое уведомление" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Добавить уведомление" })).toBeEnabled();
  });

  it("удаляет уведомление после подтверждения и обновляет список", async () => {
    `
    Проверяет, что подтверждённое удаление вызывает DELETE с нужным id
    и убирает запись из списка без перезагрузки страницы.
    `
    const confirm = vi.spyOn(window, "confirm").mockReturnValue(true);
    const { api, get, remove } = setupWidgetNotificationsApi();
    render(<WidgetNotificationsSettings api={api} />);
    await screen.findByText("Добро пожаловать!");

    fireEvent.click(screen.getByRole("button", { name: "Удалить" }));

    expect(confirm).toHaveBeenCalledWith("Удалить уведомление?");
    expect(await screen.findByText("Уведомление удалено")).toBeInTheDocument();
    expect(remove).toHaveBeenCalledWith("notif-1");
    expect(screen.queryByText("Добро пожаловать!")).not.toBeInTheDocument();
    expect(screen.getByText("Уведомлений пока нет")).toBeInTheDocument();
    expect(get).toHaveBeenCalledTimes(1);
  });

  it("блокирует действия во время удаления", async () => {
    `
    Проверяет, что пока DELETE не завершён, кнопки списка и формы недоступны,
    а после ответа интерфейс возвращается в обычное состояние.
    `
    vi.spyOn(window, "confirm").mockReturnValue(true);
    const { api, remove } = setupWidgetNotificationsApi();
    let resolveRemove!: () => void;
    remove.mockImplementationOnce(() => new Promise<void>((resolve) => { resolveRemove = resolve; }));
    render(<WidgetNotificationsSettings api={api} />);
    await screen.findByText("Добро пожаловать!");

    fireEvent.click(screen.getByRole("button", { name: "Удалить" }));

    expect(await screen.findByRole("button", { name: "Удаляем…" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Редактировать" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Добавить уведомление" })).toBeDisabled();

    await act(async () => {
      resolveRemove();
    });

    expect(await screen.findByText("Уведомление удалено")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Добавить уведомление" })).toBeEnabled();
  });

  it("не удаляет уведомление при отказе от подтверждения", async () => {
    `
    Проверяет, что отказ в диалоге подтверждения не вызывает DELETE
    и оставляет уведомление в списке.
    `
    const confirm = vi.spyOn(window, "confirm").mockReturnValue(false);
    const { api, get, remove } = setupWidgetNotificationsApi();
    render(<WidgetNotificationsSettings api={api} />);
    await screen.findByText("Добро пожаловать!");

    fireEvent.click(screen.getByRole("button", { name: "Удалить" }));

    expect(confirm).toHaveBeenCalledTimes(1);
    expect(remove).not.toHaveBeenCalled();
    expect(get).toHaveBeenCalledTimes(1);
    expect(screen.getByText("Добро пожаловать!")).toBeInTheDocument();
    expect(screen.queryByText("Уведомление удалено")).not.toBeInTheDocument();
  });

  it("показывает ошибку удаления и сохраняет уведомление в списке", async () => {
    `
    Проверяет, что отказ сервера при удалении показывает сообщение об ошибке
    и не убирает запись из списка.
    `
    vi.spyOn(window, "confirm").mockReturnValue(true);
    const { api, remove } = setupWidgetNotificationsApi();
    remove.mockRejectedValueOnce(new Error("Не удалось удалить уведомление"));
    render(<WidgetNotificationsSettings api={api} />);
    await screen.findByText("Добро пожаловать!");

    fireEvent.click(screen.getByRole("button", { name: "Удалить" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("Не удалось удалить уведомление");
    expect(screen.getByText("Добро пожаловать!")).toBeInTheDocument();
    expect(screen.queryByText("Уведомление удалено")).not.toBeInTheDocument();
  });

  it("показывает ошибку загрузки с повтором и загружает список после повторной попытки", async () => {
    `
    Проверяет, что сбой чтения списка отображает ошибку с кнопкой повтора
    и повторный запрос восстанавливает интерфейс.
    `
    const { api, get } = setupWidgetNotificationsApi();
    get.mockRejectedValueOnce(new Error("Сервер недоступен"));
    render(<WidgetNotificationsSettings api={api} />);

    expect(await screen.findByRole("alert")).toHaveTextContent("Сервер недоступен");
    expect(screen.queryByText("Добро пожаловать!")).not.toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "Новое уведомление" })).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Загрузить заново" }));

    expect(await screen.findByText("Добро пожаловать!")).toBeInTheDocument();
    expect(get).toHaveBeenCalledTimes(2);
  });

  it("показывает отдельный текст при 403 на загрузке и позволяет повторить загрузку", async () => {
    `
    Проверяет, что отказ доступа при чтении списка отображается отдельным
    сообщением о правах и не путается с обычной ошибкой сети.
    `
    const { api, get } = setupWidgetNotificationsApi();
    get.mockRejectedValueOnce(new ApiError(403, "Forbidden"));
    render(<WidgetNotificationsSettings api={api} />);

    expect(await screen.findByRole("alert")).toHaveTextContent("Нет доступа к настройкам уведомлений слева от виджета");

    fireEvent.click(screen.getByRole("button", { name: "Загрузить заново" }));

    expect(await screen.findByText("Добро пожаловать!")).toBeInTheDocument();
    expect(get).toHaveBeenCalledTimes(2);
  });

  it("показывает отдельный текст при 403 на сохранении и удалении", async () => {
    `
    Проверяет, что отказ доступа при создании и удалении показывает
    сообщение о правах без ложного успеха и сохраняет введённый текст.
    `
    vi.spyOn(window, "confirm").mockReturnValue(true);
    const { api, create, remove } = setupWidgetNotificationsApi();
    create.mockRejectedValueOnce(new ApiError(403, "Forbidden"));
    remove.mockRejectedValueOnce(new ApiError(403, "Forbidden"));
    render(<WidgetNotificationsSettings api={api} />);
    await screen.findByText("Добро пожаловать!");

    fillValidForm("Секретное уведомление");
    fireEvent.click(screen.getByRole("button", { name: "Добавить уведомление" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("Нет доступа к настройкам уведомлений слева от виджета");
    expect(textField()).toHaveValue("Секретное уведомление");

    fireEvent.click(screen.getByRole("button", { name: "Удалить" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("Нет доступа к настройкам уведомлений слева от виджета");
    expect(screen.getByText("Добро пожаловать!")).toBeInTheDocument();
  });

  it("показывает вкладку уведомлений слева от виджета только с API и открывает её панель", async () => {
    `
    Проверяет, что live-вкладка с контрактным id и подписью появляется
    при наличии API, а её панель содержит настройки уведомлений.
    `
    const { api } = setupWidgetNotificationsApi([]);
    const withoutApi = render(
      <SettingsView pcs={[]} groups={[]} paymentMethods={[]} />,
    );
    expect(screen.queryByRole("tab", { name: "Уведомления слева от виджета" })).not.toBeInTheDocument();
    withoutApi.unmount();

    render(<SettingsView api={api} pcs={[]} groups={[]} paymentMethods={[]} />);
    const tab = screen.getByRole("tab", { name: "Уведомления слева от виджета" });
    expect(tab).toHaveAttribute("id", "settings-tab-widget-notifications");
    expect(document.getElementById("settings-panel-widget-notifications")).toHaveAttribute("hidden");

    fireEvent.click(tab);

    expect(document.getElementById("settings-panel-widget-notifications")).not.toHaveAttribute("hidden");
    expect(await screen.findByText("Уведомлений пока нет")).toBeInTheDocument();
  });
});
