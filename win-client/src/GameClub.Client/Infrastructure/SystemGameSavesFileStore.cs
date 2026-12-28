using GameClub.Client.Application.Ports;
using GameClub.Client.Domain;

namespace GameClub.Client.Infrastructure;

public sealed class SystemGameSavesFileStore : IGameSavesFileStore
{
    public Task CreateOrClearAsync(string directory, CancellationToken cancellationToken = default)
    {
        GameSavesPaths.ValidateLocalPath(directory);
        Directory.CreateDirectory(directory);
        foreach (var file in Directory.EnumerateFiles(directory))
        {
            cancellationToken.ThrowIfCancellationRequested();
            File.Delete(file);
        }
        foreach (var child in Directory.EnumerateDirectories(directory))
        {
            cancellationToken.ThrowIfCancellationRequested();
            Directory.Delete(child, recursive: true);
        }
        return Task.CompletedTask;
    }

    public Task<bool> HasEntriesAsync(string directory, CancellationToken cancellationToken = default) =>
        Task.Run(() =>
        {
            cancellationToken.ThrowIfCancellationRequested();
            try
            {
                return Directory.EnumerateFileSystemEntries(directory).Any();
            }
            catch (Exception error) when (error is DirectoryNotFoundException or FileNotFoundException)
            {
                return false;
            }
        }, cancellationToken);

    public Task<bool> DirectoryExistsAsync(string directory, CancellationToken cancellationToken = default) =>
        Task.Run(() =>
        {
            cancellationToken.ThrowIfCancellationRequested();
            try
            {
                // Начало перечисления открывает каталог: пустая папка существует, а ошибки доступа не маскируются.
                using var enumerator = Directory.EnumerateFileSystemEntries(directory).GetEnumerator();
                return true;
            }
            catch (Exception error) when (error is DirectoryNotFoundException or FileNotFoundException)
            {
                return false;
            }
        }, cancellationToken);

    public Task<GameSavesDirectoryState> InspectAsync(string directory, CancellationToken cancellationToken = default) =>
        Task.Run(() =>
        {
            cancellationToken.ThrowIfCancellationRequested();
            try
            {
                // Одно перечисление фиксирует существование папки и наличие записей без окна для гонки.
                using var enumerator = Directory.EnumerateFileSystemEntries(directory).GetEnumerator();
                return enumerator.MoveNext()
                    ? GameSavesDirectoryState.HasEntries
                    : GameSavesDirectoryState.Empty;
            }
            catch (Exception error) when (error is DirectoryNotFoundException or FileNotFoundException)
            {
                return GameSavesDirectoryState.Missing;
            }
        }, cancellationToken);

    public Task CopyAsync(string source, string destination, CancellationToken cancellationToken = default) =>
        Task.Run(() =>
        {
            cancellationToken.ThrowIfCancellationRequested();
            // Вызов поднимает DirectoryNotFoundException при отсутствии source, не маскируя потерю папки.
            _ = Directory.EnumerateFileSystemEntries(source).Any();
            Directory.CreateDirectory(destination);
            foreach (var child in Directory.EnumerateDirectories(source, "*", SearchOption.AllDirectories))
            {
                cancellationToken.ThrowIfCancellationRequested();
                Directory.CreateDirectory(Path.Combine(destination, Path.GetRelativePath(source, child)));
            }
            foreach (var file in Directory.EnumerateFiles(source, "*", SearchOption.AllDirectories))
            {
                cancellationToken.ThrowIfCancellationRequested();
                var target = Path.Combine(destination, Path.GetRelativePath(source, file));
                Directory.CreateDirectory(Path.GetDirectoryName(target)!);
                File.Copy(file, target, overwrite: true);
            }
        }, cancellationToken);
}
