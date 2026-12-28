using GameClub.Client.Application.Ports;

namespace GameClub.Client.Infrastructure;

public sealed class SystemGameSavesFileStore : IGameSavesFileStore
{
    public Task CreateOrClearAsync(string directory, CancellationToken cancellationToken = default)
    {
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
        return Task.FromResult(Directory.Exists(directory)
            && Directory.EnumerateFileSystemEntries(directory).Any());
    }

    public Task CopyAsync(string source, string destination, CancellationToken cancellationToken = default)
    {
        if (!Directory.Exists(source))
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
