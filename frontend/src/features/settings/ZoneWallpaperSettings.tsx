import { useEffect, useState, type FormEvent } from "react";
import { ApiError, type BackendZoneWallpaper, type GameClubApi } from "../../api";

const WALLPAPER_MAX_MIB = 5;

function WallpaperPreview({ api, groupId, wallpaper }: {
  api: GameClubApi;
  groupId: string;
  wallpaper: BackendZoneWallpaper;
}) {
  const [url, setUrl] = useState<string>();
  const [error, setError] = useState<string>();
  const { id, media_type } = wallpaper;

  useEffect(() => {
    let active = true;
    let objectUrl: string | undefined;
    void api.getZoneWallpaper(groupId, id).then((image) => {
      if (!active) return;
      if ((media_type !== "image/jpeg" && media_type !== "image/png") || image.type !== media_type) {
        throw new Error("Unexpected preview media type");
      }
      objectUrl = URL.createObjectURL(image);
      setUrl(objectUrl);
    }).catch((failure: unknown) => {
      if (active) {
        setError(failure instanceof ApiError && failure.status === 403
          ? "Недостаточно прав для просмотра обоев."
          : "Не удалось загрузить превью. Откройте настройки зоны заново.");
      }
    });
    return () => {
      active = false;
      if (objectUrl) URL.revokeObjectURL(objectUrl);
    };
  }, [api, groupId, id, media_type]);

  if (error) return <p role="alert" className="text-sm">{error}</p>;
  if (!url) return <p role="status" className="text-sm">Загружаем превью…</p>;
  return (
    <img
      className="aspect-video w-full rounded-field bg-base-200 object-cover"
      src={url}
      alt="Назначенные обои зоны"
      onError={() => setError("Не удалось показать изображение. Откройте настройки зоны заново.")}
    />
  );
}

export function ZoneWallpaperSettings({ api, groupId, initialWallpaper, onChanged }: {
  api: GameClubApi;
  groupId: string;
  initialWallpaper: BackendZoneWallpaper | null;
  onChanged: () => void;
}) {
  const [wallpaper, setWallpaper] = useState(initialWallpaper);
  const [file, setFile] = useState<File>();
  const [busy, setBusy] = useState<"upload" | "clear">();
  const [error, setError] = useState<string>();
  const [notice, setNotice] = useState<string>();

  async function change(upload: File | null) {
    setBusy(upload ? "upload" : "clear");
    setError(undefined);
    setNotice(undefined);
    try {
      if (upload) {
        setWallpaper(await api.uploadZoneWallpaper(groupId, upload));
        setNotice("Обои назначены.");
      } else {
        await api.clearZoneWallpaper(groupId);
        setWallpaper(null);
        setNotice("Назначение обоев сброшено.");
      }
    } catch (failure) {
      if (failure instanceof ApiError && failure.status === 403) {
        setError("Недостаточно прав для изменения обоев.");
      } else if (upload && failure instanceof ApiError && [400, 413, 415, 422].includes(failure.status)) {
        setError(`Сервер отклонил файл. Выберите статичный JPEG или PNG до ${WALLPAPER_MAX_MIB} МиБ и 4096 × 4096 пикселей.`);
      } else {
        setError(upload ? "Не удалось назначить обои. Повторите попытку." : "Не удалось сбросить обои. Повторите попытку.");
      }
      return false;
    } finally {
      setBusy(undefined);
    }
    onChanged();
    return true;
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!file || busy) return;
    if ((file.type !== "image/jpeg" && file.type !== "image/png") || file.size === 0 || file.size > WALLPAPER_MAX_MIB * 1024 * 1024) {
      setError(`Выберите непустой файл JPEG или PNG размером до ${WALLPAPER_MAX_MIB} МиБ.`);
      setNotice(undefined);
      return;
    }
    const form = event.currentTarget;
    if (await change(file)) {
      form.reset();
      setFile(undefined);
    }
  }

  return (
    <form className="flex flex-col gap-2 border-b border-base-300 pb-4" onSubmit={submit} aria-label="Обои Windows">
      <h3 className="text-sm font-semibold">Обои Windows</h3>
      <p className="text-xs text-base-content/70">Фон рабочего стола Windows в этой зоне. Тема HubShell не меняется.</p>
      {wallpaper
        ? <WallpaperPreview key={wallpaper.id} api={api} groupId={groupId} wallpaper={wallpaper} />
        : <p className="text-sm">Обои не назначены.</p>}
      <label className="flex flex-col gap-1 text-sm">
        Файл обоев
        <input
          className="file-input file-input-sm w-full"
          type="file"
          accept="image/jpeg,image/png,.jpg,.jpeg,.png"
          disabled={Boolean(busy)}
          onChange={(event) => {
            setFile(event.target.files?.[0]);
            setError(undefined);
            setNotice(undefined);
          }}
        />
        <span className="text-xs text-base-content/70">JPEG или PNG без анимации, до {WALLPAPER_MAX_MIB} МиБ и 4096 × 4096 пикселей.</span>
      </label>
      <div className="flex flex-wrap gap-2">
        <button type="submit" className="btn btn-sm" disabled={!file || Boolean(busy)}>
          {busy === "upload" ? "Назначаем…" : wallpaper ? "Заменить обои" : "Назначить обои"}
        </button>
        {wallpaper && (
          <button
            type="button"
            className="btn btn-sm btn-outline btn-error"
            disabled={Boolean(busy)}
            onClick={() => {
              if (!busy && window.confirm("Сбросить назначение обоев для всей зоны?")) void change(null);
            }}
          >
            {busy === "clear" ? "Сбрасываем…" : "Сбросить обои"}
          </button>
        )}
      </div>
      {error && <p role="alert" className="text-sm">{error}</p>}
      {notice && <p role="status" className="text-sm">{notice}</p>}
    </form>
  );
}
