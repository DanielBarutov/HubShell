namespace GameClub.Client.Application.Ports;

public interface IGameProcessController
{
    Task TerminateAsync(string processName, CancellationToken cancellationToken = default);

    Task<bool> AnyRunningAsync(IReadOnlyList<string> processNames, CancellationToken cancellationToken = default);
}
