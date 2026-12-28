using GameClub.Client.Application.Ports;
using GameClub.Client.Domain;
using GameClub.Client.Infrastructure;

namespace GameClub.Client.Tests;

internal sealed class VirtualGameSavesClock : IGameSavesClock
{
    public VirtualGameSavesClock(string startUtc = "2026-12-28T10:00:00Z") =>
        UtcNow = DateTimeOffset.Parse(startUtc);

    public DateTimeOffset UtcNow { get; private set; }

    public List<TimeSpan> Delays { get; } = [];

    public int? CancelAfterDelays { get; set; }

    public Func<TimeSpan, CancellationToken, Task>? DelayOverride { get; set; }

    public void Advance(TimeSpan duration) => UtcNow += duration;

    public Task DelayAsync(TimeSpan duration, CancellationToken cancellationToken = default)
    {
        if (DelayOverride is { } overrideDelay)
        {
            return overrideDelay(duration, cancellationToken);
        }
        cancellationToken.ThrowIfCancellationRequested();
        if (CancelAfterDelays is { } limit && Delays.Count >= limit)
        {
            throw new OperationCanceledException();
        }
        Delays.Add(duration);
        UtcNow += duration;
        return Task.CompletedTask;
    }
}

internal sealed class FakeGameProcessController : IGameProcessController
{
    private readonly HashSet<string> _running = new(StringComparer.OrdinalIgnoreCase);

    public List<string> Terminated { get; } = [];

    public bool TerminateThrows { get; set; }

    public bool NeverExit { get; set; }

    public int TicksUntilExit { get; set; }

    public FakeGameProcessController(params string[] running)
    {
        foreach (var name in running) _running.Add(name);
    }

    public Task TerminateAsync(string processName, CancellationToken cancellationToken = default)
    {
        cancellationToken.ThrowIfCancellationRequested();
        if (TerminateThrows)
        {
            throw new InvalidOperationException("Access denied");
        }
        if (_running.Remove(processName))
        {
            Terminated.Add(processName);
        }
        return Task.CompletedTask;
    }

    public Task<bool> AnyRunningAsync(IReadOnlyList<string> processNames, CancellationToken cancellationToken = default)
    {
        if (TicksUntilExit > 0)
        {
            TicksUntilExit--;
            return Task.FromResult(true);
        }
        return Task.FromResult(NeverExit || processNames.Any(_running.Contains));
    }
}

internal sealed class ControllableGameSavesFileStore : IGameSavesFileStore
{
    private readonly SystemGameSavesFileStore _inner = new();

    public List<string> Copies { get; } = [];

    public int ClearCalls { get; private set; }

    public Func<string, bool>? FailOn { get; set; }

    public Func<string, bool>? FailOnClear { get; set; }

    public Action<string, string>? OnCopy { get; set; }

    public Func<string, GameSavesDirectoryState?>? InspectOverride { get; set; }

    public Func<string, string, CancellationToken, Task>? CopyOverride { get; set; }

    public Task CreateOrClearAsync(string directory, CancellationToken cancellationToken = default)
    {
        ClearCalls++;
        if (FailOnClear?.Invoke(directory) == true)
        {
            throw new IOException($"Не удалось очистить: {directory}");
        }
        return _inner.CreateOrClearAsync(directory, cancellationToken);
    }

    // Виртуальные часы не должны тикать, пока тест ждёт поток пула на мгновенной проверке папки.
    public Task<bool> HasEntriesAsync(string directory, CancellationToken cancellationToken = default) =>
        Task.FromResult(_inner.HasEntriesAsync(directory, cancellationToken).GetAwaiter().GetResult());

    public Task<bool> DirectoryExistsAsync(string directory, CancellationToken cancellationToken = default) =>
        Task.FromResult(_inner.DirectoryExistsAsync(directory, cancellationToken).GetAwaiter().GetResult());

    public Task<GameSavesDirectoryState> InspectAsync(string directory, CancellationToken cancellationToken = default)
    {
        cancellationToken.ThrowIfCancellationRequested();
        if (InspectOverride?.Invoke(directory) is { } state)
        {
            return Task.FromResult(state);
        }
        // Виртуальные часы не должны тикать, пока тест ждёт поток пула на мгновенной проверке папки.
        return Task.FromResult(_inner.InspectAsync(directory, cancellationToken).GetAwaiter().GetResult());
    }

    public async Task CopyAsync(string source, string destination, CancellationToken cancellationToken = default)
    {
        Copies.Add($"{source} -> {destination}");
        OnCopy?.Invoke(source, destination);
        if (CopyOverride is not null)
        {
            await CopyOverride(source, destination, cancellationToken);
            return;
        }
        if (FailOn?.Invoke(source) == true || FailOn?.Invoke(destination) == true)
        {
            throw new IOException($"SMB недоступен: {source} -> {destination}");
        }
        // Виртуальные часы тикают синхронно; реальная асинхронность адаптера проверяется отдельно.
        _inner.CopyAsync(source, destination, cancellationToken).GetAwaiter().GetResult();
    }
}

internal sealed class InMemoryPendingGameSavesStore : IPendingGameSavesStore
{
    public GameSavesPendingUpload? Stored { get; private set; }

    public GameSavesActiveSession? Active { get; private set; }

    public int SaveCalls { get; private set; }

    public int ActiveStored { get; private set; }

    public Task<GameSavesPendingUpload?> LoadAsync(CancellationToken cancellationToken = default) =>
        Task.FromResult(Stored);

    public Task SaveAsync(GameSavesPendingUpload pending, CancellationToken cancellationToken = default)
    {
        SaveCalls++;
        Stored = pending;
        return Task.CompletedTask;
    }

    public Task ClearAsync(CancellationToken cancellationToken = default)
    {
        Stored = null;
        return Task.CompletedTask;
    }

    public Task<GameSavesActiveSession?> LoadActiveAsync(CancellationToken cancellationToken = default) =>
        Task.FromResult(Active);

    public Task SaveActiveAsync(GameSavesActiveSession active, CancellationToken cancellationToken = default)
    {
        ActiveStored++;
        Active = active;
        return Task.CompletedTask;
    }

    public Task ClearActiveAsync(CancellationToken cancellationToken = default)
    {
        Active = null;
        return Task.CompletedTask;
    }
}

internal sealed class FakeGameSavesPowerController : IWorkstationPowerController
{
    public int ScheduleCalls { get; private set; }

    public int RestartNowCalls { get; private set; }

    public bool Success { get; set; } = true;

    public CommandExecutionResult ScheduleRestart()
    {
        ScheduleCalls++;
        return new CommandExecutionResult(Success, "restart scheduled");
    }

    public CommandExecutionResult RestartNow()
    {
        RestartNowCalls++;
        return new CommandExecutionResult(Success, "restart failed");
    }
}
