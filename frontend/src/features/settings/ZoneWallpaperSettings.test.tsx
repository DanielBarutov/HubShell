import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { GameClubApi } from "../../api";
import { ZoneWallpaperSettings } from "./ZoneWallpaperSettings";

afterEach(() => {
  vi.restoreAllMocks();
});

it("сохраняет текущее превью при отказе загрузки и очищает его только после подтверждённого сброса", async () => {
  const api = new GameClubApi();
  const fetcher = vi.fn()
    .mockResolvedValueOnce(new Response("image", { headers: { "Content-Type": "image/png" } }))
    .mockResolvedValueOnce(Response.json({ message: "Invalid wallpaper image" }, { status: 400 }))
    .mockResolvedValueOnce(new Response(null, { status: 204 }));
  vi.stubGlobal("fetch", fetcher);
  const confirm = vi.spyOn(window, "confirm").mockReturnValueOnce(false).mockReturnValueOnce(true);
  const createObjectURL = vi.fn(() => "blob:wallpaper");
  const revokeObjectURL = vi.fn();
  vi.stubGlobal("URL", Object.assign(class extends URL {}, { createObjectURL, revokeObjectURL }));
  const changed = vi.fn();
  render(<ZoneWallpaperSettings api={api} groupId="vip" onChanged={changed}
    initialWallpaper={{ id: "image-1", media_type: "image/png", sha256: "hash" }}
  />);

  const preview = await screen.findByRole("img", { name: "Назначенные обои зоны" });
  fireEvent.change(screen.getByLabelText(/Файл обоев/), {
    target: { files: [new File(["bad"], "bad.png", { type: "image/png" })] },
  });
  fireEvent.click(screen.getByRole("button", { name: "Заменить обои" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("Сервер отклонил файл");
  expect(preview).toBeInTheDocument();
  expect(changed).not.toHaveBeenCalled();

  const reset = screen.getByRole("button", { name: "Сбросить обои" });
  fireEvent.click(reset);
  expect(fetcher.mock.calls.some(([, init]) => init.method === "DELETE")).toBe(false);
  expect(confirm).toHaveBeenCalled();
  fireEvent.click(reset);
  expect(await screen.findByText("Назначение обоев сброшено.")).toBeInTheDocument();
  expect(fetcher).toHaveBeenCalledWith("/api/v1/workstation-groups/vip/wallpaper",
    expect.objectContaining({ method: "DELETE" }));
  expect(preview).not.toBeInTheDocument();
  expect(revokeObjectURL).toHaveBeenCalledWith("blob:wallpaper");
  expect(changed).toHaveBeenCalledTimes(1);
});

it("не передаёт серверу файл на один байт больше 5 МиБ", () => {
  const api = new GameClubApi();
  const upload = vi.spyOn(api, "uploadZoneWallpaper");
  render(<ZoneWallpaperSettings api={api} groupId="vip" initialWallpaper={null} onChanged={vi.fn()} />);

  fireEvent.change(screen.getByLabelText(/Файл обоев/), {
    target: { files: [new File([new Uint8Array(5_242_881)], "large.jpg", { type: "image/jpeg" })] },
  });
  fireEvent.click(screen.getByRole("button", { name: "Назначить обои" }));

  expect(screen.getByRole("alert")).toHaveTextContent("до 5 МиБ");
  expect(upload).not.toHaveBeenCalled();
});

it("отправляет файл ровно 5 МиБ без преобразования и показывает подтверждение", async () => {
  const api = new GameClubApi();
  const fetcher = vi.fn()
    .mockResolvedValueOnce(Response.json({ id: "image-1", media_type: "image/png", sha256: "hash" }))
    .mockResolvedValueOnce(new Response("image", { headers: { "Content-Type": "image/png" } }));
  vi.stubGlobal("fetch", fetcher);
  vi.stubGlobal("URL", Object.assign(class extends URL {}, {
    createObjectURL: () => "blob:wallpaper", revokeObjectURL: vi.fn(),
  }));
  render(<ZoneWallpaperSettings api={api} groupId="vip" initialWallpaper={null} onChanged={vi.fn()} />);

  const file = new File([new Uint8Array(5_242_880)], "wallpaper.png", { type: "image/png" });
  fireEvent.change(screen.getByLabelText(/Файл обоев/), { target: { files: [file] } });
  fireEvent.click(screen.getByRole("button", { name: "Назначить обои" }));

  expect(await screen.findByText("Обои назначены.")).toBeInTheDocument();
  expect(fetcher).toHaveBeenCalledWith(
    "/api/v1/workstation-groups/vip/wallpaper",
    expect.objectContaining({ method: "PUT" }),
  );
  expect(fetcher.mock.calls[0]?.[1].body).toBe(file);
});
