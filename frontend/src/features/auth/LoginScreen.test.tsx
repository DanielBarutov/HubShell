import { act, fireEvent, render, screen } from "@testing-library/react";
import { configureStore } from "@reduxjs/toolkit";
import { Provider } from "react-redux";
import { describe, expect, it, vi } from "vitest";
import { api } from "../../app/api";
import uiReducer, { openClient, setSearch } from "../workspace/uiSlice";
import authReducer, { logout, sessionExpired } from "./authSlice";
import { LoginScreen } from "./LoginScreen";

function renderLogin() {
  const store = configureStore({ reducer: { auth: authReducer, ui: uiReducer } });
  return { store, ...render(<Provider store={store}><LoginScreen /></Provider>) };
}

describe("Экран входа оператора", () => {
  it("показывает доступные поля и блокирует отправку во время восстановления сессии", () => {
    renderLogin();

    expect(screen.getByRole("heading", { name: "Вход оператора" })).toBeVisible();
    expect(screen.getByRole("textbox", { name: "Логин" })).toBeVisible();
    expect(screen.getByLabelText("Пароль")).toBeVisible();
    expect(screen.getByRole("button", { name: "Войти" })).toBeDisabled();
    expect(screen.getByRole("status")).toHaveTextContent("Проверяем сессию…");
  });

  it("показывает ошибку истёкшей сессии как alert и разрешает повторный вход", () => {
    const { store } = renderLogin();
    act(() => {
      store.dispatch(sessionExpired());
    });

    expect(screen.getByRole("alert")).toHaveTextContent("Сессия оператора истекла");
    expect(screen.getByRole("button", { name: "Войти" })).toBeEnabled();
    fireEvent.change(screen.getByRole("textbox", { name: "Логин" }), { target: { value: "operator" } });
    expect(screen.getByRole("textbox", { name: "Логин" })).toHaveValue("operator");
  });

  it("очищает поиск и карточку клиента даже при сбое серверного выхода", async () => {
    // Следующий оператор не видит данные прошлого, а форма сообщает о сбое отзыва.
    const revoke = vi.spyOn(api, "logout").mockRejectedValue(new Error("Сервер недоступен"));
    try {
      const { store } = renderLogin();
      await act(async () => {
        store.dispatch(openClient("previous-client"));
        store.dispatch(setSearch("предыдущий клиент"));
        await store.dispatch(logout());
      });

      expect(store.getState().ui).toMatchObject({ panel: null, selectedClientId: null, search: "" });
      expect(screen.getByRole("alert")).toHaveTextContent("Сервер не подтвердил завершение сессии");
    } finally {
      revoke.mockRestore();
    }
  });
});
