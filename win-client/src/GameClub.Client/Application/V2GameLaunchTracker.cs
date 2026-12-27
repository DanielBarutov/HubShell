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
    private readonly GameProcessCatalog _catalog;
    private Baseline? _baseline;

    public V2GameLaunchTracker(
        V2LocalLedgerCoordinator ledger,
        IGameProcessProbe probe,
        Func<bool> isUserSession,
        Func<DateTimeOffset>? clock = null,
        TimeSpan? sampleInterval = null,
        Func<Guid>? newActionId = null,
        GameProcessCatalog? catalog = null)
    {
        _ledger = ledger;
        _probe = probe;
        _isUserSession = isUserSession;
        _clock = clock ?? (() => DateTimeOffset.UtcNow);
        _sampleInterval = sampleInterval ?? TimeSpan.FromSeconds(60);
        _newActionId = newActionId ?? Guid.NewGuid;
        _catalog = catalog ?? new GameProcessCatalog();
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

        var currentGames = ResolveGames(runningProcessNames);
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
            foreach (var (gameKey, token) in _baseline.Games
                .Where(item => currentGames.TryGetValue(item.Key, out var currentToken)
                    && currentToken == item.Value)
                .OrderBy(item => item.Key, StringComparer.Ordinal))
            {
                var transition = await _ledger.RecordGameLaunchIntervalAsync(
                    _newActionId(),
                    now,
                    gameKey,
                    _baseline.At,
                    now,
                    identity,
                    _isUserSession,
                    cancellationToken,
                    isKnownGame: _catalog.IsKnown);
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

    private Dictionary<string, long> ResolveGames(IEnumerable<string> processNames)
    {
        var games = new Dictionary<string, long>(StringComparer.Ordinal);
        foreach (var processName in processNames)
        {
            if (_catalog.TryResolveProcess(processName, out var key, out var token))
            {
                games[key] = token;
            }
        }
        return games;
    }

    private void Reset() => _baseline = null;

    private sealed record Baseline(
        DateTimeOffset At,
        long PlannedTick,
        IReadOnlyDictionary<string, long> Games,
        V2LocalLedgerIdentity Identity);
}
