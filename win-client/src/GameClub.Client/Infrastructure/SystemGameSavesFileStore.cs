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

    public Task<bool> HasEntriesAsync(string directory, CancellationToken cancellationToken = default)
    {
        cancellationToken.ThrowIfCancellationRequested();
        try
        {
            return Task.FromResult(Directory.EnumerateFileSystemEntries(directory).Any());
        }
        catch (Exception error) when (error is DirectoryNotFoundException or FileNotFoundException)
        {
            return Task.FromResult(false);
        }
    }

    public Task CopyAsync(string source, string destination, CancellationToken cancellationToken = default)
    {
        try
        {
            _ = Directory.EnumerateFileSystemEntries(source).Any();
        }
        catch (Exception error) when (error is DirectoryNotFoundException)
        {
            return Task.CompletedTask;
        }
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
        return Task.CompletedTask;
    }
}
