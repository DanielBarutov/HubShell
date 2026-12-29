import { act, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ApiError, GameClubApi } from "../../api";
import type {
  BackendPostLoginNotificationSettings,
  PostLoginNotificationSettingsPayload,
} from "../../api";
import { PostLoginNotificationSettings } from "./PostLoginNotificationSettings";
import { SettingsView } from "./SettingsScreen";

const initial: BackendPostLoginNotificationSettings = {
  enabled: true,
  account_text: "Привет\nИграй",
  guest_text: "Бонусы после входа",
  qr_url: "https://example.com/bonus",
  revision: 4,
  updated_at: "2026-12-29T10:00:00Z",
};
const disabled: BackendPostLoginNotificationSettings = {
  enabled: false,
  account_text: "",
  guest_text: "",
  qr_url: "",
  revision: 0,
  updated_at: null,
};

function setup(loaded: BackendPostLoginNotificationSettings = initial) {
  const api = new GameClubApi("/api/v1");
  const get = vi.spyOn(api, "getPostLoginNotificationSettings").mockResolvedValue(loaded);
  const update = vi.spyOn(api, "updatePostLoginNotificationSettings")
    .mockImplementation(async (payload: PostLoginNotificationSettingsPayload) => ({
      ...payload,
      revision: loaded.revision + 1,
      updated_at: "2026-12-29T11:00:00Z",
    }));
  return { api, get, update };
}

describe("Настройки уведомления после входа: регрессионные сценарии", () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("показывает пустые поля и выключенный переключатель для настройки по умолчанию", async () => {
    const { api } = setup(disabled);
    render(<PostLoginNotificationSettings api={api} />);

    expect(await screen.findByLabelText("Текст для аккаунта")).toHaveValue("");
    expect(screen.getByRole("checkbox", { name: "Показывать уведомление после входа" })).not.toBeChecked();
    expect(screen.getByLabelText("Текст для гостя")).toHaveValue("");
    expect(screen.getByLabelText("Ссылка для QR-кода")).toHaveValue("");
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    expect(screen.queryByText("Настройки сохранены")).not.toBeInTheDocument();
  });

  it("обрезает тексты и ссылку перед PUT и показывает сохранённые сервером значения", async () => {
    const { api, update } = setup();
    const saved: BackendPostLoginNotificationSettings = {
      enabled: true,
      account_text: "Сохранённый текст",
      guest_text: "Сохранённый гость",
      qr_url: "https://example.com/saved",
      revision: 5,
      updated_at: "2026-12-29T11:00:00Z",
    };
    update.mockResolvedValueOnce(saved);
    render(<PostLoginNotificationSettings api={api} />);
    await screen.findByLabelText("Текст для аккаунта");

    fireEvent.change(screen.getByLabelText("Текст для аккаунта"), {
      target: { value: "  Первая строка\nВторая строка  " },
    });
    fireEvent.change(screen.getByLabelText("Текст для гостя"), { target: { value: "  Гостю  " } });
    fireEvent.change(screen.getByLabelText("Ссылка для QR-кода"), {
      target: { value: "  https://example.com/new  " },
    });
    fireEvent.click(screen.getByRole("button", { name: "Сохранить настройки" }));

    expect(await screen.findByText("Настройки сохранены")).toBeInTheDocument();
    expect(update).toHaveBeenCalledWith({
      enabled: true,
      account_text: "Первая строка\nВторая строка",
      guest_text: "Гостю",
      qr_url: "https://example.com/new",
    });
    expect(screen.getByLabelText("Текст для аккаунта")).toHaveValue(saved.account_text);
    expect(screen.getByLabelText("Текст для гостя")).toHaveValue(saved.guest_text);
    expect(screen.getByLabelText("Ссылка для QR-кода")).toHaveValue(saved.qr_url);
  });

  it("показывает 403 при загрузке и сохранении без ложного успеха", async () => {
    const { api, get, update } = setup();
    get.mockRejectedValueOnce(new ApiError(403, "Forbidden"));
    render(<PostLoginNotificationSettings api={api} />);

    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Нет доступа к настройкам уведомления после входа",
    );
    fireEvent.click(screen.getByRole("button", { name: "Загрузить заново" }));
    await screen.findByLabelText("Текст для аккаунта");
    expect(get).toHaveBeenCalledTimes(2);

    update.mockRejectedValueOnce(new ApiError(403, "Forbidden"));
    fireEvent.click(screen.getByRole("button", { name: "Сохранить настройки" }));
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Нет доступа к настройкам уведомления после входа",
    );
    expect(screen.queryByText("Настройки сохранены")).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Сохранить настройки" })).toBeEnabled();
  });

  it("ошибка валидации не показывает успех и позволяет повторить сохранение", async () => {
    const { api, update } = setup();
    update.mockRejectedValueOnce(new ApiError(422, "invalid_argument: ссылка"));
    render(<PostLoginNotificationSettings api={api} />);
    await screen.findByLabelText("Текст для аккаунта");

    fireEvent.click(screen.getByRole("button", { name: "Сохранить настройки" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("invalid_argument: ссылка");
    expect(screen.queryByText("Настройки сохранены")).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Сохранить настройки" })).toBeEnabled();

    fireEvent.click(screen.getByRole("button", { name: "Сохранить настройки" }));
    expect(await screen.findByText("Настройки сохранены")).toBeInTheDocument();
    expect(update).toHaveBeenCalledTimes(2);
  });

  it("блокирует форму во время сохранения и разблокирует после отказа", async () => {
    const { api, update } = setup();
    let rejectUpdate!: (reason: Error) => void;
    update.mockImplementationOnce(() => new Promise((_, reject) => { rejectUpdate = reject; }));
    render(<PostLoginNotificationSettings api={api} />);
    await screen.findByLabelText("Текст для аккаунта");

    fireEvent.click(screen.getByRole("button", { name: "Сохранить настройки" }));
    expect(await screen.findByRole("button", { name: "Сохраняем…" })).toBeDisabled();
    expect(screen.getByRole("checkbox", { name: "Показывать уведомление после входа" })).toBeDisabled();
    expect(screen.getByLabelText("Текст для аккаунта")).toBeDisabled();
    expect(screen.getByLabelText("Текст для гостя")).toBeDisabled();
    expect(screen.getByLabelText("Ссылка для QR-кода")).toBeDisabled();

    await act(async () => { rejectUpdate(new ApiError(400, "Некорректное тело")); });
    expect(await screen.findByRole("alert")).toHaveTextContent("Некорректное тело");
    expect(screen.getByRole("button", { name: "Сохранить настройки" })).toBeEnabled();
    expect(screen.getByLabelText("Текст для аккаунта")).toBeEnabled();
  });

  it("показывает вкладку login-notification только в live-настройках и открывает форму", async () => {
    const { api, get } = setup();
    const { unmount } = render(
      <SettingsView api={api} pcs={[]} groups={[]} paymentMethods={[]} />,
    );
    const tab = screen.getByRole("tab", { name: "Уведомление после входа" });
    expect(tab.id).toBe("settings-tab-login-notification");
    fireEvent.click(tab);
    expect(await screen.findByLabelText("Текст для аккаунта")).toHaveValue(initial.account_text);
    expect(get).toHaveBeenCalledTimes(1);
    unmount();

    render(<SettingsView pcs={[]} groups={[]} paymentMethods={[]} />);
    expect(screen.queryByRole("tab", { name: "Уведомление после входа" })).not.toBeInTheDocument();
  });
});
