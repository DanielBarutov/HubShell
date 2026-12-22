using System.Diagnostics;
using GameClub.Client.Domain;

namespace GameClub.Client.Application;

public interface IGameProcessProbe
{
    IReadOnlyCollection<string> GetRunningProcessNames();
}

/// <summary>
/// Читает только имена процессов через штатный API ОС, без глобальных хуков.
/// Пути, окна и заголовки наружу не выходят.
/// </summary>
public sealed class ProcessGameProbe : IGameProcessProbe
{
    public IReadOnlyCollection<string> GetRunningProcessNames()
    {
        var names = new List<string>();
        foreach (var process in Process.GetProcesses())
        {
            try
            {
                names.Add(process.ProcessName);
            }
            catch (Exception error) when (error is InvalidOperationException or System.ComponentModel.Win32Exception or NotSupportedException)
            {
                // Процесс мог завершиться между перечислением и чтением имени.
            }
            finally
            {
                process.Dispose();
            }
        }
        return names;
    }
}

/// <summary>
/// Периодически записывает в активный зарегистрированный V2 ledger интервалы
/// запуска известных игр. Интервал подтверждается только следующим замером,
/// поэтому обрыв, перезапуск и смена сессии не завышают время.
/// </summary>
public sealed class V2GameLaunchTracker
{
    private readonly V2LocalLedgerCoordinator _ledger;
    private readonly IGameProcessProbe _probe;
    private readonly Func<bool> _isUserSession;
    private readonly Func<DateTimeOffset> _clock;
    private readonly TimeSpan _sampleInterval;
    private readonly Func<Guid> _newActionId;
    private Baseline? _baseline;

    public V2GameLaunchTracker(
        V2LocalLedgerCoordinator ledger,
        IGameProcessProbe probe,
        Func<bool> isUserSession,
        Func<DateTimeOffset>? clock = null,
        TimeSpan? sampleInterval = null,
        Func<Guid>? newActionId = null)
    {
        _ledger = ledger;
        _probe = probe;
        _isUserSession = isUserSession;
        _clock = clock ?? (() => DateTimeOffset.UtcNow);
        _sampleInterval = sampleInterval ?? TimeSpan.FromSeconds(60);
        _newActionId = newActionId ?? Guid.NewGuid;
    }

    public async Task RunAsync(CancellationToken cancellationToken = default)
    {
        using var timer = new PeriodicTimer(_sampleInterval);
        var startedAt = Stopwatch.GetTimestamp();
        try
        {
            while (await timer.WaitForNextTickAsync(cancellationToken))
            {
                try
                {
                    var elapsed = Stopwatch.GetElapsedTime(startedAt);
                    var plannedTick = (long)Math.Round(
                        elapsed.TotalSeconds / _sampleInterval.TotalSeconds,
                        MidpointRounding.AwayFromZero);
                    await SampleWithProbeAsync(_clock(), plannedTick, cancellationToken);
                }
                catch (OperationCanceledException) when (cancellationToken.IsCancellationRequested)
                {
                    break;
                }
                catch (Exception error)
                {
                    Reset();
                    ClientLog.Warning("v2.games", $"game launch sample skipped: {error.GetType().Name}");
                }
            }
        }
        catch (OperationCanceledException) when (cancellationToken.IsCancellationRequested)
        {
        }
    }

    public async Task<IReadOnlyList<V2LocalLedgerTransition>> SampleWithProbeAsync(
        DateTimeOffset now,
        long plannedTick,
        CancellationToken cancellationToken = default)
    {
        IReadOnlyCollection<string> processNames;
        try
        {
            processNames = _probe.GetRunningProcessNames();
        }
        catch (Exception error) when (error is not OperationCanceledException || !cancellationToken.IsCancellationRequested)
        {
            Reset();
            ClientLog.Warning("v2.games", $"game process probe failed: {error.GetType().Name}");
            return Array.Empty<V2LocalLedgerTransition>();
        }
        return await SampleAsync(processNames, now, plannedTick, cancellationToken);
    }

    public async Task<IReadOnlyList<V2LocalLedgerTransition>> SampleAsync(
        IReadOnlyCollection<string> runningProcessNames,
        DateTimeOffset now,
        long plannedTick,
        CancellationToken cancellationToken = default)
    {
        if (!_isUserSession())
        {
            Reset();
            return Array.Empty<V2LocalLedgerTransition>();
        }
        var snapshot = await _ledger.ReadSnapshotAsync(cancellationToken);
        if (snapshot is null || !CanTrack(snapshot))
        {
            Reset();
            return Array.Empty<V2LocalLedgerTransition>();
        }

        var currentGames = GameKeys(runningProcessNames);
        var identity = V2LocalLedgerIdentity.From(snapshot.Ledger);
        if (_baseline is null
            || _baseline.Identity != identity
            || now <= _baseline.At
            || plannedTick - _baseline.PlannedTick != 1)
        {
            _baseline = new Baseline(now, plannedTick, currentGames, identity);
            return Array.Empty<V2LocalLedgerTransition>();
        }

        var transitions = new List<V2LocalLedgerTransition>();
        try
        {
            foreach (var gameKey in _baseline.Games.Where(currentGames.Contains).OrderBy(key => key, StringComparer.Ordinal))
            {
                var transition = await _ledger.RecordGameLaunchIntervalAsync(
                    _newActionId(),
                    now,
                    gameKey,
                    _baseline.At,
                    now,
                    identity,
                    _isUserSession,
                    cancellationToken);
                if (transition.IsDuplicate)
                {
                    Reset();
                    return transitions;
                }
                transitions.Add(transition);
            }
        }
        catch (OperationCanceledException) when (cancellationToken.IsCancellationRequested)
        {
            throw;
        }
        catch (Exception error)
        {
            Reset();
            ClientLog.Warning("v2.games", $"game launch interval skipped: {error.GetType().Name}");
            return transitions;
        }

        _baseline = new Baseline(now, plannedTick, currentGames, identity);
        return transitions;
    }

    private static bool CanTrack(V2LocalLedgerStorageSnapshot snapshot) =>
        snapshot.PendingSourceTransfer is null
        && !snapshot.Ledger.IsGuest
        && snapshot.Ledger.Status == V2LocalSessionStatus.Active;

    private static HashSet<string> GameKeys(IEnumerable<string> processNames)
    {
        var keys = new HashSet<string>(StringComparer.Ordinal);
        foreach (var processName in processNames)
        {
            if (KnownGames.GameKeyForProcess(processName) is { } key)
            {
                keys.Add(key);
            }
        }
        return keys;
    }

    private void Reset() => _baseline = null;

    private sealed record Baseline(
        DateTimeOffset At,
        long PlannedTick,
        IReadOnlySet<string> Games,
        V2LocalLedgerIdentity Identity);
}
