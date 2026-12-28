namespace GameClub.Client.Application.Ports;

public interface IGameSavesClock
{
    DateTimeOffset UtcNow { get; }

    Task DelayAsync(TimeSpan duration, CancellationToken cancellationToken = default);
}
