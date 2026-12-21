using System.Diagnostics;

namespace GameClub.Client.Windows;

// Pure entry-gate decision shared with Linux tests: no Windows API or DPAPI here.
internal enum WindowsRestrictionsEntryDecision
{
    Allow,
    Wait,
    HardBlock,
    AllowAfterThreshold,
}

internal readonly record struct WindowsRestrictionsEntryStatus(
    bool Pending,
    bool LiftActive,
    bool NeedsRestoreReport,
    bool ChromeCleanupPending);

internal static class WindowsRestrictionsEntryPolicy
{
    internal static readonly TimeSpan Threshold = TimeSpan.FromSeconds(30);
    internal const string BlockMessage = "Ожидаем применения ограничений Windows и завершения очистки.";
}

internal sealed class WindowsRestrictionsEntryGate
{
    private readonly Func<DateTimeOffset> _now;
    private DateTimeOffset? _pendingSince;

    internal WindowsRestrictionsEntryGate(Func<DateTimeOffset>? now = null) =>
        _now = now ?? MonotonicNow;

    internal DateTimeOffset? PendingSince => _pendingSince;

    internal WindowsRestrictionsEntryDecision Evaluate(WindowsRestrictionsEntryStatus status) =>
        Evaluate(status, _now());

    internal WindowsRestrictionsEntryDecision Evaluate(WindowsRestrictionsEntryStatus status, DateTimeOffset now)
    {
        if (status.Pending)
            _pendingSince ??= now;
        else
            _pendingSince = null;

        if (status.LiftActive || status.NeedsRestoreReport || status.ChromeCleanupPending)
            return WindowsRestrictionsEntryDecision.HardBlock;
        if (!status.Pending)
            return WindowsRestrictionsEntryDecision.Allow;
        var pendingSince = _pendingSince.GetValueOrDefault(now);
        return now - pendingSince >= WindowsRestrictionsEntryPolicy.Threshold
            ? WindowsRestrictionsEntryDecision.AllowAfterThreshold
            : WindowsRestrictionsEntryDecision.Wait;
    }

    private static DateTimeOffset MonotonicNow() =>
        DateTimeOffset.UnixEpoch + Stopwatch.GetElapsedTime(ClockBase);

    private static readonly long ClockBase = Stopwatch.GetTimestamp();
}
