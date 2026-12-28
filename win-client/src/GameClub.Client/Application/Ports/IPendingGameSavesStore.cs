using GameClub.Client.Domain;

namespace GameClub.Client.Application.Ports;

public interface IPendingGameSavesStore
{
    Task<GameSavesPendingUpload?> LoadAsync(CancellationToken cancellationToken = default);

    Task SaveAsync(GameSavesPendingUpload pending, CancellationToken cancellationToken = default);

    Task ClearAsync(CancellationToken cancellationToken = default);
}
