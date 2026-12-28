using System.ComponentModel;
using System.Diagnostics;
using System.Security;
using System.Security.Cryptography;
using System.Text.Json;

namespace GameClub.Client.Windows;

// Pure ACL failure classification/backoff shared by the GUI and the LocalSystem service: no Windows API here.
internal enum DesktopAclFailureContext
{
    Service,
    PipeConnect,
    Channel,
}

internal readonly record struct DesktopAclFailure(string Reason, int HResult, int? Win32)
{
    internal static DesktopAclFailure Create(string reason, int hResult = 0, int? win32 = null)
    {
        if (!WindowsDesktopAclDiagnostics.IsKnownReason(reason))
            throw new ArgumentOutOfRangeException(nameof(reason));
        return new(reason, hResult, win32);
    }
}

internal sealed record DesktopAclFailureRecord(string Outcome, DesktopAclFailure Failure, int Attempts,
    long ElapsedMs, bool Exhausted);

internal sealed record DesktopAclSuccessRecord(string Outcome, DesktopAclFailure? LastFailure, int Attempts,
    long ElapsedMs);

internal static class WindowsDesktopAclDiagnostics
{
    internal static readonly IReadOnlySet<string> KnownReasons = new HashSet<string>(StringComparer.Ordinal)
    {
        "pipe_not_ready", "service_starting", "access_denied", "acl_changed", "desktop_writable",
        "redirected_path", "timeout", "io_error", "protected_state_error", "invalid_state",
        "windows_error", "operation_failed", "policy_conflict", "layout_missing",
    };

    internal static bool IsKnownReason(string? reason) => reason is not null && KnownReasons.Contains(reason);

    internal static bool IsExpectedStartupRace(string reason) =>
        reason is "pipe_not_ready" or "service_starting";

    internal static DesktopAclFailure Classify(Exception error,
        DesktopAclFailureContext context = DesktopAclFailureContext.Service,
        bool serviceStarting = false)
    {
        ArgumentNullException.ThrowIfNull(error);
        var failure = ClassifyCore(error, context);
        if (context != DesktopAclFailureContext.Service && serviceStarting
            && failure.Reason is "pipe_not_ready" or "timeout" or "io_error" or "windows_error" or "operation_failed")
            failure = failure with { Reason = "service_starting" };
        return failure;
    }

    internal static bool TryClassify(Exception error, CancellationToken token, out DesktopAclFailure failure,
        DesktopAclFailureContext context = DesktopAclFailureContext.Service, bool serviceStarting = false)
    {
        ArgumentNullException.ThrowIfNull(error);
        if (error is OperationCanceledException && token.IsCancellationRequested)
        {
            failure = default;
            return false;
        }
        failure = Classify(error, context, serviceStarting);
        return true;
    }

    internal static DesktopAclFailure Classify(Exception error, CancellationToken token,
        DesktopAclFailureContext context = DesktopAclFailureContext.Service, bool serviceStarting = false)
    {
        if (!TryClassify(error, token, out var failure, context, serviceStarting))
            throw new OperationCanceledException("Desktop ACL operation was cancelled", error, token);
        return failure;
    }

    internal static string FormatFailure(DesktopAclFailure failure) =>
        $"reason={failure.Reason} {FormatCodes(failure.HResult, failure.Win32)}";

    // Operator-facing copy only; logs and heartbeats keep using FormatFailure (safe codes).
    internal static string DescribeFailure(string reason) => reason switch
    {
        "acl_changed" =>
            "Права рабочего стола изменены вне HubShell: Desktop заперт внешним ACL. " +
            "В обслуживании (PowerShell от администратора, с подтверждением менеджера и записью в журнал): " +
            "остановите HubShell.Watchdog и HubShell, сбросьте права " +
            "icacls \"$env:USERPROFILE\\Desktop\" /reset и icacls \"$env:PUBLIC\\Desktop\" /reset, " +
            "удалите C:\\ProgramData\\HubShell\\desktop-acl.json, затем запустите HubShell.Watchdog. " +
            "%LOCALAPPDATA%\\HubShell\\windows-restrictions.dat не удалять.",
        _ => reason,
    };

    internal static string FormatCodes(int hResult, int? win32)
    {
        var line = FormattableString.Invariant($"hresult=0x{(uint)hResult:X8}");
        if (win32 is { } code)
            line += FormattableString.Invariant($" win32={code}");
        return line;
    }

    internal static string FormatAttempts(int attempts, long elapsedMs) =>
        FormattableString.Invariant($"attempts={attempts} elapsed_ms={Math.Max(0, elapsedMs)}");

    private static DesktopAclFailure ClassifyCore(Exception error, DesktopAclFailureContext context)
    {
        switch (error)
        {
            case UnauthorizedAccessException or SecurityException:
                return Make("access_denied", error);
            case Win32Exception windows:
                return ClassifyWin32(windows, context);
            case TimeoutException or OperationCanceledException:
                return context switch
                {
                    DesktopAclFailureContext.PipeConnect => Make("pipe_not_ready", error),
                    DesktopAclFailureContext.Channel => Make("timeout", error),
                    _ => Make("operation_failed", error),
                };
            case CryptographicException:
                return Make("protected_state_error", error);
            case JsonException or InvalidDataException:
                return Make("invalid_state", error);
            case InvalidOperationException when error.Message == "Desktop permissions were changed outside HubShell":
                return Make("acl_changed", error);
            case InvalidOperationException when error.Message == "The desktop still permits changes":
                return Make("desktop_writable", error);
        }

        if (error is IOException io)
        {
            if (io.Message.EndsWith(" is redirected", StringComparison.Ordinal))
                return Make("redirected_path", io);
            if (io.InnerException is { } inner)
            {
                var innerFailure = ClassifyCore(inner, context);
                if (innerFailure.Reason != "operation_failed")
                    return innerFailure;
            }
            return ClassifyIo(io, context);
        }

        return Make("operation_failed", error);
    }

    private static DesktopAclFailure ClassifyWin32(Win32Exception error, DesktopAclFailureContext context)
    {
        if (error.NativeErrorCode == 5)
            return Make("access_denied", error);
        if (context == DesktopAclFailureContext.PipeConnect
            && (IsPipeNotReadyWin32(error.NativeErrorCode) || error.NativeErrorCode is 121 or 1460))
            return Make("pipe_not_ready", error);
        if (context == DesktopAclFailureContext.Channel)
        {
            if (IsPipeNotReadyWin32(error.NativeErrorCode))
                return Make("pipe_not_ready", error);
            if (error.NativeErrorCode is 121 or 1460)
                return Make("timeout", error);
        }
        return Make("windows_error", error);
    }

    private static DesktopAclFailure ClassifyIo(IOException error, DesktopAclFailureContext context)
    {
        var win32 = Win32Of(error);
        if (context == DesktopAclFailureContext.Service)
            return new DesktopAclFailure("io_error", error.HResult, win32);
        if (win32 == 5)
            return new DesktopAclFailure("access_denied", error.HResult, win32);
        if (win32 is { } code && IsPipeNotReadyWin32(code))
            return new DesktopAclFailure("pipe_not_ready", error.HResult, win32);
        if (win32 is 121 or 1460)
            return new DesktopAclFailure(
                context == DesktopAclFailureContext.PipeConnect ? "pipe_not_ready" : "timeout",
                error.HResult, win32);
        if (LooksLikePipeNotReady(error.Message))
            return new DesktopAclFailure("pipe_not_ready", error.HResult, win32);
        if (context == DesktopAclFailureContext.PipeConnect)
            return new DesktopAclFailure("pipe_not_ready", error.HResult, win32);
        return new DesktopAclFailure("io_error", error.HResult, win32);
    }

    private static bool IsPipeNotReadyWin32(int code) => code is 2 or 3 or 109 or 230 or 231 or 232 or 233;

    private static bool LooksLikePipeNotReady(string message) =>
        message.Contains("pipe", StringComparison.OrdinalIgnoreCase)
        && (message.Contains("busy", StringComparison.OrdinalIgnoreCase)
            || message.Contains("not found", StringComparison.OrdinalIgnoreCase)
            || message.Contains("cannot find", StringComparison.OrdinalIgnoreCase)
            || message.Contains("not connected", StringComparison.OrdinalIgnoreCase)
            || message.Contains("has been ended", StringComparison.OrdinalIgnoreCase)
            || message.Contains("closed", StringComparison.OrdinalIgnoreCase)
            || message.Contains("no process", StringComparison.OrdinalIgnoreCase)
            || message.Contains("broken", StringComparison.OrdinalIgnoreCase)
            || message.Contains("timed out", StringComparison.OrdinalIgnoreCase)
            || message.Contains("not ready", StringComparison.OrdinalIgnoreCase)
            || message.Contains("unavailable", StringComparison.OrdinalIgnoreCase));

    private static DesktopAclFailure Make(string reason, Exception error) =>
        new(reason, error.HResult, Win32Of(error));

    private static int? Win32Of(Exception error)
    {
        if (error is Win32Exception windows)
            return windows.NativeErrorCode;
        if (error is not IOException)
            return null;
        var hResult = unchecked((uint)error.HResult);
        return (hResult & 0xFFFF0000u) == 0x80070000u ? (int)(hResult & 0xFFFFu) : null;
    }
}

internal sealed class WindowsDesktopAclFailureTracker
{
    internal const int FastAttempts = 5;
    private static readonly TimeSpan[] Backoff =
    [
        TimeSpan.FromSeconds(1),
        TimeSpan.FromSeconds(2),
        TimeSpan.FromSeconds(4),
        TimeSpan.FromSeconds(8),
        TimeSpan.FromSeconds(30),
    ];

    private static readonly long ClockBase = Stopwatch.GetTimestamp();
    private readonly Func<DateTimeOffset> _now;
    private readonly HashSet<FailureKey> _logged = [];
    private int _failures;
    private DateTimeOffset? _firstFailureAt;
    private DateTimeOffset? _attemptStartedAt;
    private DesktopAclFailure? _lastFailure;
    private bool _exhausted;

    internal WindowsDesktopAclFailureTracker(Func<DateTimeOffset>? now = null) =>
        _now = now ?? MonotonicNow;

    internal int Failures => _failures;

    internal TimeSpan RetryDelay => _failures switch
    {
        0 => TimeSpan.Zero,
        <= FastAttempts => Backoff[_failures - 1],
        _ => Backoff[^1],
    };

    internal void BeginAttempt() => _attemptStartedAt = _now();

    internal DesktopAclFailureRecord? RecordFailure(string operation, string stage, DesktopAclFailure failure,
        string? setting = null)
    {
        var now = _now();
        _failures++;
        _firstFailureAt ??= now;
        _lastFailure = failure;
        var elapsedMs = ElapsedMs(now - _firstFailureAt.Value);
        var unique = _logged.Add(new FailureKey(operation, stage, setting, failure.Reason, failure.HResult, failure.Win32));
        var exhaustedNow = _failures == FastAttempts && !_exhausted;
        if (exhaustedNow)
            _exhausted = true;
        if (!unique && !exhaustedNow)
            return null;
        var outcome = _failures >= FastAttempts || !WindowsDesktopAclDiagnostics.IsExpectedStartupRace(failure.Reason)
            ? "failed"
            : "retry";
        return new DesktopAclFailureRecord(outcome, failure, _failures, elapsedMs, exhaustedNow);
    }

    internal DesktopAclSuccessRecord RecordSuccess(string outcome = "applied")
    {
        var now = _now();
        DesktopAclSuccessRecord record;
        if (_failures > 0)
        {
            record = new DesktopAclSuccessRecord("recovered", _lastFailure, _failures + 1,
                ElapsedMs(now - _firstFailureAt!.Value));
        }
        else
        {
            record = new DesktopAclSuccessRecord(outcome, null, 1,
                _attemptStartedAt is { } start ? ElapsedMs(now - start) : 0);
        }
        _failures = 0;
        _firstFailureAt = null;
        _attemptStartedAt = null;
        _lastFailure = null;
        _exhausted = false;
        _logged.Clear();
        return record;
    }

    private static long ElapsedMs(TimeSpan elapsed) => Math.Max(0, (long)elapsed.TotalMilliseconds);

    private static DateTimeOffset MonotonicNow() =>
        DateTimeOffset.UnixEpoch + Stopwatch.GetElapsedTime(ClockBase);

    private readonly record struct FailureKey(string Operation, string Stage, string? Setting, string Reason,
        int HResult, int? Win32);
}
