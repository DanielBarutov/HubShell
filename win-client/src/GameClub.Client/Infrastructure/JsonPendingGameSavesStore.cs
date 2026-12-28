using System.Text.Json;
using GameClub.Client.Application.Ports;
using GameClub.Client.Domain;

namespace GameClub.Client.Infrastructure;

public sealed class JsonPendingGameSavesStore : IPendingGameSavesStore
{
    public static string DefaultPath => Path.Combine(
        Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),
        "HubShell",
        "game-saves-pending.json");

    private static readonly JsonSerializerOptions Options = new()
    {
        PropertyNameCaseInsensitive = true,
        WriteIndented = true,
    };

    private readonly string _path;
    private readonly string _activePath;

    public JsonPendingGameSavesStore(string? path = null)
    {
        _path = path ?? DefaultPath;
        _activePath = Path.Combine(Path.GetDirectoryName(_path) ?? string.Empty, "game-saves-active.json");
    }

    public Task<GameSavesPendingUpload?> LoadAsync(CancellationToken cancellationToken = default) =>
        ReadJsonAsync<GameSavesPendingUpload>(_path, cancellationToken);

    public Task SaveAsync(GameSavesPendingUpload pending, CancellationToken cancellationToken = default) =>
        WriteJsonAsync(_path, pending, cancellationToken);

    public Task ClearAsync(CancellationToken cancellationToken = default) => Delete(_path);

    public Task<GameSavesActiveSession?> LoadActiveAsync(CancellationToken cancellationToken = default) =>
        ReadJsonAsync<GameSavesActiveSession>(_activePath, cancellationToken);

    public Task SaveActiveAsync(GameSavesActiveSession active, CancellationToken cancellationToken = default) =>
        WriteJsonAsync(_activePath, active, cancellationToken);

    public Task ClearActiveAsync(CancellationToken cancellationToken = default) => Delete(_activePath);

    private static async Task<T?> ReadJsonAsync<T>(string path, CancellationToken cancellationToken) where T : class
    {
        if (!File.Exists(path))
        {
            return null;
        }
        try
        {
            var json = await File.ReadAllTextAsync(path, cancellationToken);
            return JsonSerializer.Deserialize<T>(json, Options);
        }
        catch (JsonException)
        {
            // A torn state file is unrecoverable; clear it so restart is not blocked.
            await Delete(path);
            return null;
        }
        catch (Exception error) when (error is IOException or UnauthorizedAccessException)
        {
            return null;
        }
    }

    private static async Task WriteJsonAsync<T>(string path, T value, CancellationToken cancellationToken)
    {
        var directory = Path.GetDirectoryName(path);
        if (!string.IsNullOrEmpty(directory))
        {
            Directory.CreateDirectory(directory);
        }
        var temporary = path + ".tmp";
        await File.WriteAllTextAsync(temporary, JsonSerializer.Serialize(value, Options), cancellationToken);
        File.Move(temporary, path, overwrite: true);
    }

    private static Task Delete(string path)
    {
        if (File.Exists(path))
        {
            File.Delete(path);
        }
        return Task.CompletedTask;
    }
}
