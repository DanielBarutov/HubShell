import { act, fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { ApiError, GameClubApi } from "../../api";
import type { BackendPostLoginNotificationSettings } from "../../api";
import { PostLoginNotificationSettings } from "./PostLoginNotificationSettings";

const settings: BackendPostLoginNotificationSettings = {
  enabled: true,
  account_text: "Добро пожаловать!",
  guest_text: "Бонусные рубли доступны только при входе в аккаунт.",
  qr_url: "https://example.com/bonus",
  revision: 3,
  updated_at: "2026-12-29T10:00:00Z",
};

function setup() {
  const api = new GameClubApi("/api/v1");
  const get = vi.spyOn(api, "getPostLoginNotificationSettings").mockResolvedValue(settings);
  const update = vi.spyOn(api, "updatePostLoginNotificationSettings").mockImplementation(async (payload) => ({
    ...payload,
    revision: settings.revision + 1,
    updated_at: "2026-12-29T11:00:00Z",
  }));
  return { api, get, update };
}

describe("Настройки уведомления после входа", () => {
  it("загружает и показывает настройки", async () => {
    const { api, get } = setup();
    render(<PostLoginNotificationSettings api={api} />);

    expect(screen.getByRole("status")).toHaveTextContent("Загружаем настройки");
    expect(await screen.findByLabelText("Текст для аккаунта")).toHaveValue(settings.account_text);
    expect(get).toHaveBeenCalledTimes(1);
    expect(screen.getByRole("checkbox", { name: "Показывать уведомление после входа" })).toBeChecked();
    expect(screen.getByLabelText("Текст для гостя")).toHaveValue(settings.guest_text);
    expect(screen.getByLabelText("Ссылка для QR-кода")).toHaveValue(settings.qr_url);
  });

  it("отправляет обрезанные поля и показывает успешное сохранение", async () => {
    const { api, update } = setup();
    render(<PostLoginNotificationSettings api={api} />);
    await screen.findByLabelText("Текст для аккаунта");

    fireEvent.click(screen.getByRole("checkbox", { name: "Показывать уведомление после входа" }));
    fireEvent.change(screen.getByLabelText("Текст для аккаунта"), { target: { value: "  Первая строка\nВторая строка  " } });
    fireEvent.change(screen.getByLabelText("Текст для гостя"), { target: { value: "  Только текст  " } });
    fireEvent.change(screen.getByLabelText("Ссылка для QR-кода"), { target: { value: "  https://example.com/new  " } });
    fireEvent.click(screen.getByRole("button", { name: "Сохранить настройки" }));

    expect(await screen.findByText("Настройки сохранены")).toBeInTheDocument();
    expect(update).toHaveBeenCalledWith({
      enabled: false,
      account_text: "Первая строка\nВторая строка",
      guest_text: "Только текст",
      qr_url: "https://example.com/new",
    });
    expect(screen.getByLabelText("Текст для аккаунта")).toHaveValue("Первая строка\nВторая строка");
  });

  it("показывает отдельный отказ 403 при загрузке и сохранении с повтором загрузки", async () => {
    const { api, get, update } = setup();
    get.mockRejectedValueOnce(new ApiError(403, "Forbidden"));
    render(<PostLoginNotificationSettings api={api} />);

    expect(await screen.findByRole("alert")).toHaveTextContent("Нет доступа к настройкам уведомления после входа");
    expect(screen.queryByLabelText("Текст для аккаунта")).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Загрузить заново" }));
    await screen.findByLabelText("Текст для аккаунта");
    expect(get).toHaveBeenCalledTimes(2);

    update.mockRejectedValueOnce(new ApiError(403, "Forbidden"));
    fireEvent.click(screen.getByRole("button", { name: "Сохранить настройки" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Нет доступа к настройкам уведомления после входа");
    expect(screen.queryByText("Настройки сохранены")).not.toBeInTheDocument();
  });

  it("показывает текст ошибки валидации и сохраняет введённые значения", async () => {
    const { api, update } = setup();
    update.mockRejectedValueOnce(new ApiError(400, "invalid_argument: ссылка должна быть HTTP/HTTPS"));
    render(<PostLoginNotificationSettings api={api} />);
    await screen.findByLabelText("Текст для аккаунта");

    fireEvent.change(screen.getByLabelText("Ссылка для QR-кода"), { target: { value: "  ftp://bad  " } });
    fireEvent.click(screen.getByRole("button", { name: "Сохранить настройки" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("invalid_argument: ссылка должна быть HTTP/HTTPS");
    expect(screen.queryByText("Настройки сохранены")).not.toBeInTheDocument();
    expect(screen.getByLabelText("Ссылка для QR-кода")).toHaveValue("  ftp://bad  ");

    fireEvent.click(screen.getByRole("button", { name: "Сохранить настройки" }));
    expect(await screen.findByText("Настройки сохранены")).toBeInTheDocument();
    expect(update).toHaveBeenLastCalledWith({
      enabled: settings.enabled,
      account_text: settings.account_text,
      guest_text: settings.guest_text,
      qr_url: "ftp://bad",
    });
  });

  it("блокирует форму во время сохранения", async () => {
    const { api, update } = setup();
    let resolveUpdate!: (value: BackendPostLoginNotificationSettings) => void;
    update.mockImplementationOnce(() => new Promise<BackendPostLoginNotificationSettings>((resolve) => { resolveUpdate = resolve; }));
    render(<PostLoginNotificationSettings api={api} />);
    await screen.findByLabelText("Текст для аккаунта");

    fireEvent.click(screen.getByRole("button", { name: "Сохранить настройки" }));
    expect(await screen.findByRole("button", { name: "Сохраняем…" })).toBeDisabled();
    expect(screen.getByRole("checkbox", { name: "Показывать уведомление после входа" })).toBeDisabled();
    expect(screen.getByLabelText("Текст для аккаунта")).toBeDisabled();
    expect(screen.getByLabelText("Текст для гостя")).toBeDisabled();
    expect(screen.getByLabelText("Ссылка для QR-кода")).toBeDisabled();

    await act(async () => {
      resolveUpdate({ ...settings, revision: 4 });
    });
    expect(await screen.findByText("Настройки сохранены")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Сохранить настройки" })).toBeEnabled();
  });

  it("подставляет текст гостя по умолчанию при включении с пустым полем", async () => {
    const { api, get, update } = setup();
    get.mockResolvedValueOnce({
      enabled: false,
      account_text: "",
      guest_text: "",
      qr_url: "",
      revision: 0,
      updated_at: null,
    });
    render(<PostLoginNotificationSettings api={api} />);
    await screen.findByLabelText("Текст для аккаунта");
    expect(screen.getByLabelText("Текст для гостя")).toHaveValue("");

    fireEvent.click(screen.getByRole("checkbox", { name: "Показывать уведомление после входа" }));
    fireEvent.change(screen.getByLabelText("Текст для аккаунта"), { target: { value: "Добро пожаловать!" } });
    fireEvent.click(screen.getByRole("button", { name: "Сохранить настройки" }));

    expect(await screen.findByText("Настройки сохранены")).toBeInTheDocument();
    expect(update).toHaveBeenCalledWith({
      enabled: true,
      account_text: "Добро пожаловать!",
      guest_text: "Бонусные рубли доступны только при входе в аккаунт.",
      qr_url: "",
    });
    expect(screen.getByLabelText("Текст для гостя")).toHaveValue("Бонусные рубли доступны только при входе в аккаунт.");
  });

  it("не подставляет текст по умолчанию при выключенной настройке", async () => {
    const { api, get, update } = setup();
    get.mockResolvedValueOnce({
      enabled: false,
      account_text: "",
      guest_text: "",
      qr_url: "",
      revision: 0,
      updated_at: null,
    });
    render(<PostLoginNotificationSettings api={api} />);
    await screen.findByLabelText("Текст для аккаунта");

    fireEvent.click(screen.getByRole("button", { name: "Сохранить настройки" }));

    expect(await screen.findByText("Настройки сохранены")).toBeInTheDocument();
    expect(update).toHaveBeenCalledWith({
      enabled: false,
      account_text: "",
      guest_text: "",
      qr_url: "",
    });
  });

  it("загружает настройки заново после ошибки загрузки", async () => {
    const { api, get } = setup();
    get.mockRejectedValueOnce(new Error("Сеть недоступна"));
    render(<PostLoginNotificationSettings api={api} />);

    expect(await screen.findByRole("alert")).toHaveTextContent("Сеть недоступна");
    fireEvent.click(screen.getByRole("button", { name: "Загрузить заново" }));

    expect(await screen.findByLabelText("Текст для аккаунта")).toHaveValue(settings.account_text);
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    expect(get).toHaveBeenCalledTimes(2);
  });
});
