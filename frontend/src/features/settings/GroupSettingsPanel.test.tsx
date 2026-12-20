import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { expect, it, vi } from "vitest";
import { GameClubApi, type BackendWorkstationGroup } from "../../api";
import { GroupSettingsPanel } from "./SettingsScreen";

const standard = {
  id: "standard",
  name: "Обычный зал",
  theme: "standard",
  per_minute_price_cents: 0,
  updated_at: null,
} satisfies BackendWorkstationGroup;
const vip = { ...standard, id: "vip", name: "VIP", theme: "vip" } satisfies BackendWorkstationGroup;

function openEditor(group: BackendWorkstationGroup) {
  const fetcher = vi.fn(async (_url: string, _init: RequestInit) => Response.json(group));
  vi.stubGlobal("fetch", fetcher);
  const saved = vi.fn();
  render(<GroupSettingsPanel api={new GameClubApi()} group={group}
    onClose={vi.fn()} onSaved={saved} onWallpaperChanged={vi.fn()} />);
  const save = screen.getByRole("button", { name: "Сохранить группу" });
  return {
    hex: screen.getByLabelText("Цвет акцента в формате #RRGGBB"),
    picker: screen.getByLabelText("Палитра акцента"),
    reset: screen.getByRole("button", { name: "Сбросить к теме" }),
    save,
    fetcher,
    async saveGroup() {
      fireEvent.click(save);
      await waitFor(() => expect(saved).toHaveBeenCalled());
      const request = fetcher.mock.calls.find(([url]) => url === `/api/v1/workstation-groups/${group.id}`);
      expect(request?.[1].method).toBe("PUT");
      return JSON.parse(String(request?.[1].body));
    },
  };
}

it("сохраняет оранжевый цвет обычной группы из палитры", async () => {
  const editor = openEditor(standard);
  expect(screen.getByRole("group", { name: "Акцент зоны" })).toContainElement(editor.picker);
  expect(screen.getByText("Для входа, регистрации и виджета используется цвет выбранной темы.")).toBeVisible();
  expect(editor.hex).toHaveValue("");
  expect(editor.picker).toHaveValue("#b6f35a");
  fireEvent.change(editor.picker, { target: { value: "#ff7a0b" } });
  expect(editor.hex).toHaveValue("#FF7A0B");
  expect(screen.getByText("Этот цвет используется для входа, регистрации и виджета.")).toBeVisible();
  expect(await editor.saveGroup()).toMatchObject({ accent_color: "#FF7A0B" });
});

it("блокирует отправку неверного HEX и сохраняет красный цвет VIP в верхнем регистре", async () => {
  const editor = openEditor(vip);
  fireEvent.change(editor.hex, { target: { value: "#oops" } });
  expect(editor.hex).toBeInvalid();
  expect(editor.save).toBeDisabled();
  fireEvent.click(editor.save);
  const form = editor.save.closest("form");
  if (!form) throw new Error("Не найдена форма группы");
  fireEvent.submit(form);
  expect(editor.fetcher).not.toHaveBeenCalled();

  fireEvent.change(editor.hex, { target: { value: "#f80a11" } });
  expect(editor.hex).toBeValid();
  expect(editor.picker).toHaveValue("#f80a11");
  expect(await editor.saveGroup()).toMatchObject({ accent_color: "#F80A11" });
});

it("сбрасывает сохранённый акцент к теме и отправляет явный null", async () => {
  const editor = openEditor({ ...vip, accent_color: "#F80A11" });
  expect(editor.hex).toHaveValue("#F80A11");
  fireEvent.click(editor.reset);
  expect(editor.hex).toHaveValue("");
  expect(editor.picker).toHaveValue("#c49bff");
  expect(editor.reset).toBeDisabled();
  expect(await editor.saveGroup()).toMatchObject({ accent_color: null });
});

it.each([
  { scenario: "старый ответ без поля", group: standard },
  { scenario: "свой цвет сохранён", group: { ...standard, accent_color: "#FF7A0B" } },
])(
  "не отправляет неизменённый акцент: $scenario",
  async ({ group }) => {
    const editor = openEditor(group);
    expect(await editor.saveGroup()).not.toHaveProperty("accent_color");
  },
);

it("сохраняет независимые ограничения и показывает результат применения на каждом ПК", async () => {
  const options = {
    lock_wallpaper: false,
    lock_theme: false,
    read_only_desktop: true,
    restore_shortcut_layout: false,
    block_chrome_downloads: false,
    clean_chrome_profile: false,
  };
  const version = "12345678-new";
  const group = { ...vip, windows_restrictions: options, windows_restrictions_version: version };
  const fetcher = vi.fn(async (_url: string, _init: RequestInit) => Response.json(group));
  vi.stubGlobal("fetch", fetcher);
  const refresh = vi.fn(async () => {});
  const pc = { id: "1", name: "Первый", group: "VIP", status: "online" as const };
  render(<GroupSettingsPanel api={new GameClubApi()} group={group}
    onClose={vi.fn()} onSaved={vi.fn()} onWallpaperChanged={vi.fn()}
    onRestrictionsSaved={refresh} pcs={[
      { ...pc, windowsRestrictions: { zoneId: "vip", appliedVersion: version } },
      { ...pc, id: "2", name: "Второй", windowsRestrictions: { zoneId: "vip", appliedVersion: "previous" } },
      { ...pc, id: "3", name: "Третий", windowsRestrictions: { zoneId: "vip", failedVersion: version } },
      { ...pc, id: "4", name: "Xbox", equipmentType: "xbox", windowsRestrictions: { zoneId: "vip" } },
      { ...pc, id: "5", name: "Четвёртый", windowsRestrictions: { zoneId: "vip", failedVersion: version, failedReason: "access_denied" } },
    ]} />);
  expect(screen.getByText(/^Применено/).closest("li")).toHaveTextContent("Первый");
  expect(screen.getByText(/^Ожидает применения/).closest("li")).toHaveTextContent("Второй");
  expect(screen.getByText("Ошибка").closest("li")).toHaveTextContent("Третий");
  expect(screen.getByText("Ошибка · access_denied").closest("li")).toHaveTextContent("Четвёртый");
  expect(screen.getByText("Ошибка · access_denied")).toHaveAttribute("title", "access_denied");
  expect(screen.queryByText("Xbox")).not.toBeInTheDocument();

  const controls = within(screen.getByRole("group", { name: "Ограничения Windows-клиента" }));
  expect(controls.getAllByRole("checkbox")).toHaveLength(6);
  fireEvent.click(controls.getByLabelText("Запретить загрузки в Chrome"));
  fireEvent.click(screen.getByRole("button", { name: "Сохранить ограничения" }));
  await waitFor(() => expect(refresh).toHaveBeenCalledOnce());
  const [url, request] = fetcher.mock.calls[0];
  expect(url).toBe("/api/v1/workstation-groups/vip/windows-restrictions");
  expect(request.method).toBe("PUT");
  expect(JSON.parse(String(request.body))).toEqual({ ...options, block_chrome_downloads: true });

  const lift = screen.getByLabelText("Разрешить временное снятие ограничений в обслуживании");
  expect(lift).not.toBeChecked();
  fireEvent.click(lift);
  await waitFor(() => expect(refresh).toHaveBeenCalledTimes(2));
  const [liftUrl, liftRequest] = fetcher.mock.calls[1];
  expect(liftUrl).toBe("/api/v1/workstation-groups/vip/maintenance-lift");
  expect(liftRequest.method).toBe("PUT");
  expect(JSON.parse(String(liftRequest.body))).toEqual({ enabled: true });
});
