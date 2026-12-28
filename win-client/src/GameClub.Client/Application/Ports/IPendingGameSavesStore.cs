using GameClub.Client.Domain;

namespace GameClub.Client.Application.Ports;

public interface IPendingGameSavesStore
{
    Task<GameSavesPendingUpload?> LoadAsync(CancellationToken cancellationToken = default);

    Task SaveAsync(GameSavesPendingUpload pending, CancellationToken cancellationToken = default);

    Task ClearAsync(CancellationToken cancellationToken = default);

    Task<GameSavesActiveSession?> LoadActiveAsync(CancellationToken cancellationToken = default);

    Task SaveActiveAsync(GameSavesActiveSession active, CancellationToken cancellationToken = default);

    Task ClearActiveAsync(CancellationToken cancellationToken = default);
}
