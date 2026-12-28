using GameClub.Client.Application.Ports;

namespace GameClub.Client.Infrastructure;

public sealed class SystemGameSavesClock : IGameSavesClock
{
    public DateTimeOffset UtcNow => DateTimeOffset.UtcNow;

    public Task DelayAsync(TimeSpan duration, CancellationToken cancellationToken = default) =>
        Task.Delay(duration, cancellationToken);
}
