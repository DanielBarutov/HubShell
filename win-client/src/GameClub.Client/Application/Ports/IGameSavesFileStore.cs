using GameClub.Client.Domain;

namespace GameClub.Client.Application.Ports;

public interface IGameSavesFileStore
{
    Task CreateOrClearAsync(string directory, CancellationToken cancellationToken = default);

    Task<bool> HasEntriesAsync(string directory, CancellationToken cancellationToken = default);

    Task<bool> DirectoryExistsAsync(string directory, CancellationToken cancellationToken = default);

    Task<GameSavesDirectoryState> InspectAsync(string directory, CancellationToken cancellationToken = default);

    Task CopyAsync(string source, string destination, CancellationToken cancellationToken = default);
}
