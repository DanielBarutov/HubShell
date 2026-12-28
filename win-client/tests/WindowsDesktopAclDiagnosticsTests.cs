using System.ComponentModel;
using System.IO;
using System.Runtime.InteropServices;
using System.Security;
using System.Security.Cryptography;
using System.Text.Json;
using GameClub.Client.Windows;
using Xunit;

namespace GameClub.Client.Tests;

public sealed class WindowsDesktopAclDiagnosticsTests
{
    private static readonly DateTimeOffset Start = new(2026, 12, 20, 10, 0, 0, TimeSpan.Zero);

    private static DesktopAclFailure Failure(string reason = "access_denied",
        int hResult = unchecked((int)0x80070005), int? win32 = 5) => new(reason, hResult, win32);

    [Fact]
    public void ServiceErrorsKeepExistingClassification()
    {
        var denied = new UnauthorizedAccessException("secret");
        var failure = WindowsDesktopAclDiagnostics.Classify(denied);
        Assert.Equal("access_denied", failure.Reason);
        Assert.Equal(denied.HResult, failure.HResult);
        Assert.Null(failure.Win32);

        Assert.Equal("access_denied",
            WindowsDesktopAclDiagnostics.Classify(new SecurityException("secret")).Reason);

        var win32Denied = new Win32Exception(5);
        failure = WindowsDesktopAclDiagnostics.Classify(win32Denied);
        Assert.Equal("access_denied", failure.Reason);
        Assert.Equal<int?>(5, failure.Win32);
        Assert.Equal(win32Denied.HResult, failure.HResult);

        var win32Other = new Win32Exception(1008);
        failure = WindowsDesktopAclDiagnostics.Classify(win32Other);
        Assert.Equal("windows_error", failure.Reason);
        Assert.Equal<int?>(1008, failure.Win32);

        Assert.Equal("protected_state_error",
            WindowsDesktopAclDiagnostics.Classify(new CryptographicException("secret")).Reason);
        Assert.Equal("invalid_state",
            WindowsDesktopAclDiagnostics.Classify(new JsonException("secret")).Reason);
        Assert.Equal("invalid_state",
            WindowsDesktopAclDiagnostics.Classify(new InvalidDataException("secret")).Reason);
        Assert.Equal("acl_changed", WindowsDesktopAclDiagnostics.Classify(
            new InvalidOperationException("Desktop permissions were changed outside HubShell")).Reason);
        Assert.Equal("desktop_writable", WindowsDesktopAclDiagnostics.Classify(
            new InvalidOperationException("The desktop still permits changes")).Reason);
        Assert.Equal("redirected_path", WindowsDesktopAclDiagnostics.Classify(
            new IOException("Windows desktop is redirected")).Reason);
        Assert.Equal("io_error", WindowsDesktopAclDiagnostics.Classify(new IOException("secret")).Reason);
        Assert.Equal("operation_failed", WindowsDesktopAclDiagnostics.Classify(
            new InvalidOperationException("secret")).Reason);
    }

    [Fact]
    public void PipeErrorsAreClassifiedWithoutLosingCodes()
    {
        var missing = new Win32Exception(2);
        var failure = WindowsDesktopAclDiagnostics.Classify(missing, DesktopAclFailureContext.PipeConnect);
        Assert.Equal("pipe_not_ready", failure.Reason);
        Assert.Equal<int?>(2, failure.Win32);
        Assert.Equal(missing.HResult, failure.HResult);

        failure = WindowsDesktopAclDiagnostics.Classify(new Win32Exception(231), DesktopAclFailureContext.PipeConnect);
        Assert.Equal("pipe_not_ready", failure.Reason);
        Assert.Equal<int?>(231, failure.Win32);

        failure = WindowsDesktopAclDiagnostics.Classify(new TimeoutException("secret"),
            DesktopAclFailureContext.PipeConnect);
        Assert.Equal("pipe_not_ready", failure.Reason);
        Assert.Equal("pipe_not_ready", WindowsDesktopAclDiagnostics.Classify(
            new OperationCanceledException(), DesktopAclFailureContext.PipeConnect).Reason);

        failure = WindowsDesktopAclDiagnostics.Classify(new TimeoutException("secret"),
            DesktopAclFailureContext.Channel);
        Assert.Equal("timeout", failure.Reason);

        failure = WindowsDesktopAclDiagnostics.Classify(new IOException("All pipe instances are busy."),
            DesktopAclFailureContext.PipeConnect);
        Assert.Equal("pipe_not_ready", failure.Reason);

        failure = WindowsDesktopAclDiagnostics.Classify(new IOException("All pipe instances are busy."),
            DesktopAclFailureContext.Channel);
        Assert.Equal("pipe_not_ready", failure.Reason);

        var nativeBusy = new IOException("failed", unchecked((int)0x800700E7));
        failure = WindowsDesktopAclDiagnostics.Classify(nativeBusy, DesktopAclFailureContext.Channel);
        Assert.Equal("pipe_not_ready", failure.Reason);
        Assert.Equal<int?>(231, failure.Win32);
        Assert.Equal(nativeBusy.HResult, failure.HResult);

        Assert.Equal("io_error", WindowsDesktopAclDiagnostics.Classify(new IOException("broken"),
            DesktopAclFailureContext.Channel).Reason);
        Assert.Equal("access_denied", WindowsDesktopAclDiagnostics.Classify(
            new UnauthorizedAccessException("secret"), DesktopAclFailureContext.Channel).Reason);

        failure = WindowsDesktopAclDiagnostics.Classify(new Win32Exception(5), DesktopAclFailureContext.Channel);
        Assert.Equal("access_denied", failure.Reason);
        Assert.Equal<int?>(5, failure.Win32);

        Assert.Equal("windows_error", WindowsDesktopAclDiagnostics.Classify(
            new Win32Exception(1008), DesktopAclFailureContext.Channel).Reason);
        Assert.Equal("pipe_not_ready", WindowsDesktopAclDiagnostics.Classify(
            new Win32Exception(121), DesktopAclFailureContext.PipeConnect).Reason);
        Assert.Equal("timeout", WindowsDesktopAclDiagnostics.Classify(
            new Win32Exception(121), DesktopAclFailureContext.Channel).Reason);
        Assert.Equal("windows_error", WindowsDesktopAclDiagnostics.Classify(
            new Win32Exception(2), DesktopAclFailureContext.Service).Reason);
    }

    [Fact]
    public void WrapperIOExceptionIsUnwrappedThroughInnerException()
    {
        var inner = new Win32Exception(2);
        var wrapper = new IOException("Desktop ACL service is unavailable", inner);
        var failure = WindowsDesktopAclDiagnostics.Classify(wrapper, DesktopAclFailureContext.PipeConnect);
        Assert.Equal("pipe_not_ready", failure.Reason);
        Assert.Equal(inner.HResult, failure.HResult);
        Assert.Equal<int?>(2, failure.Win32);

        var redirected = new IOException("Desktop ACL service is unavailable",
            new IOException("Windows desktop is redirected"));
        Assert.Equal("redirected_path", WindowsDesktopAclDiagnostics.Classify(
            redirected, DesktopAclFailureContext.Channel).Reason);

        var wrappedDenied = new IOException("Desktop ACL service is unavailable",
            new UnauthorizedAccessException("secret"));
        failure = WindowsDesktopAclDiagnostics.Classify(wrappedDenied, DesktopAclFailureContext.Channel);
        Assert.Equal("access_denied", failure.Reason);
        Assert.Equal(wrappedDenied.InnerException!.HResult, failure.HResult);

        var comFailure = new IOException("Windows desktop path is unavailable",
            new COMException("secret", unchecked((int)0x80070002)));
        failure = WindowsDesktopAclDiagnostics.Classify(comFailure);
        Assert.Equal("io_error", failure.Reason);
        Assert.Equal(comFailure.HResult, failure.HResult);
    }

    [Fact]
    public void ServiceStartingIsExpectedRaceAndPreservesAccessDenied()
    {
        var failure = WindowsDesktopAclDiagnostics.Classify(new IOException("The pipe is busy"),
            DesktopAclFailureContext.PipeConnect, serviceStarting: true);
        Assert.Equal("service_starting", failure.Reason);

        failure = WindowsDesktopAclDiagnostics.Classify(new TimeoutException("secret"),
            DesktopAclFailureContext.Channel, serviceStarting: true);
        Assert.Equal("service_starting", failure.Reason);

        failure = WindowsDesktopAclDiagnostics.Classify(new UnauthorizedAccessException("secret"),
            DesktopAclFailureContext.Channel, serviceStarting: true);
        Assert.Equal("access_denied", failure.Reason);

        Assert.True(WindowsDesktopAclDiagnostics.IsExpectedStartupRace("pipe_not_ready"));
        Assert.True(WindowsDesktopAclDiagnostics.IsExpectedStartupRace("service_starting"));
        Assert.False(WindowsDesktopAclDiagnostics.IsExpectedStartupRace("timeout"));
        Assert.True(WindowsDesktopAclDiagnostics.IsKnownReason("policy_conflict"));
        Assert.True(WindowsDesktopAclDiagnostics.IsKnownReason("layout_missing"));
        Assert.False(WindowsDesktopAclDiagnostics.IsKnownReason("raw_secret"));
        Assert.Equal("layout_missing", DesktopAclFailure.Create("layout_missing").Reason);
        Assert.Throws<ArgumentOutOfRangeException>(() => DesktopAclFailure.Create("raw_secret"));
    }

    [Fact]
    public void ExternalCancellationIsNotClassifiedAsFailure()
    {
        using var cts = new CancellationTokenSource();
        cts.Cancel();
        var error = new OperationCanceledException(cts.Token);
        Assert.False(WindowsDesktopAclDiagnostics.TryClassify(error, cts.Token, out var failure,
            DesktopAclFailureContext.PipeConnect));
        Assert.Equal(default(DesktopAclFailure), failure);

        var thrown = Assert.Throws<OperationCanceledException>(() =>
            WindowsDesktopAclDiagnostics.Classify(error, cts.Token, DesktopAclFailureContext.PipeConnect));
        Assert.Equal(cts.Token, thrown.CancellationToken);

        Assert.True(WindowsDesktopAclDiagnostics.TryClassify(new OperationCanceledException(),
            CancellationToken.None, out failure, DesktopAclFailureContext.PipeConnect));
        Assert.Equal("pipe_not_ready", failure.Reason);
    }

    [Fact]
    public void FormattingContainsSafeCodesOnly()
    {
        var error = new InvalidOperationException(@"secret C:\Users\alice token=abc");
        var failure = WindowsDesktopAclDiagnostics.Classify(error, DesktopAclFailureContext.Channel);
        var line = WindowsDesktopAclDiagnostics.FormatFailure(failure);
        Assert.Equal("operation_failed", failure.Reason);
        Assert.Equal($"reason=operation_failed hresult=0x{(uint)error.HResult:X8}", line);
        Assert.DoesNotContain("secret", line);
        Assert.DoesNotContain("alice", line);
        Assert.DoesNotContain("token", line);

        var withWin32 = new DesktopAclFailure("access_denied", unchecked((int)0x80070005), 5);
        Assert.Equal("reason=access_denied hresult=0x80070005 win32=5",
            WindowsDesktopAclDiagnostics.FormatFailure(withWin32));
        Assert.Equal("hresult=0x80070005 win32=5",
            WindowsDesktopAclDiagnostics.FormatCodes(withWin32.HResult, withWin32.Win32));
        Assert.Equal("hresult=0x80070005",
            WindowsDesktopAclDiagnostics.FormatCodes(withWin32.HResult, null));
        Assert.Equal("attempts=3 elapsed_ms=1250", WindowsDesktopAclDiagnostics.FormatAttempts(3, 1250));
    }

    [Fact]
    public void OperatorMessageExplainsAclChangedAndKeepsOtherCodesMinimal()
    {
        var message = WindowsDesktopAclDiagnostics.DescribeFailure("acl_changed");
        Assert.NotEqual("acl_changed", message);
        Assert.Contains("вне HubShell", message, StringComparison.Ordinal);
        Assert.Contains("внешним ACL", message, StringComparison.Ordinal);
        Assert.Contains("icacls \"$env:USERPROFILE\\Desktop\" /reset", message, StringComparison.Ordinal);
        Assert.Contains("icacls \"$env:PUBLIC\\Desktop\" /reset", message, StringComparison.Ordinal);
        Assert.Contains("подтверждением менеджера", message, StringComparison.Ordinal);
        Assert.Contains("записью в журнал", message, StringComparison.Ordinal);
        Assert.Contains("остановите HubShell.Watchdog и HubShell", message, StringComparison.Ordinal);
        Assert.Contains("desktop-acl.json", message, StringComparison.Ordinal);
        Assert.Contains("запустите HubShell.Watchdog", message, StringComparison.Ordinal);
        Assert.Contains("windows-restrictions.dat не удалять", message, StringComparison.Ordinal);

        Assert.Equal("access_denied", WindowsDesktopAclDiagnostics.DescribeFailure("access_denied"));

        var safeLine = WindowsDesktopAclDiagnostics.FormatFailure(Failure("acl_changed"));
        Assert.Equal("reason=acl_changed hresult=0x80070005 win32=5", safeLine);
        Assert.DoesNotContain("icacls", safeLine, StringComparison.Ordinal);
        Assert.DoesNotContain("внешним ACL", safeLine, StringComparison.Ordinal);
    }

    [Fact]
    public void BackoffFollowsFastAttemptsThenCapsAtThirtySeconds()
    {
        var now = Start;
        var tracker = new WindowsDesktopAclFailureTracker(() => now);
        Assert.Equal(TimeSpan.Zero, tracker.RetryDelay);
        var expected = new[] { 1, 2, 4, 8, 30, 30 };
        for (var i = 0; i < expected.Length; i++)
        {
            now = now.AddSeconds(1);
            tracker.RecordFailure("restore", "desktop_acl", Failure(hResult: unchecked((int)0x80070005) + i));
            Assert.Equal(TimeSpan.FromSeconds(expected[i]), tracker.RetryDelay);
            Assert.Equal(i + 1, tracker.Failures);
        }
    }

    [Fact]
    public void TrackerLogsEachUniqueReasonOnceAndNewReasonWithNextAttempt()
    {
        var now = Start;
        var tracker = new WindowsDesktopAclFailureTracker(() => now);
        var denied = Failure();
        var first = tracker.RecordFailure("apply", "desktop_acl", denied);
        Assert.NotNull(first);
        Assert.Equal("failed", first.Outcome);
        Assert.Equal(1, first.Attempts);
        Assert.Equal(0, first.ElapsedMs);
        Assert.False(first.Exhausted);

        now = now.AddSeconds(1);
        Assert.Null(tracker.RecordFailure("apply", "desktop_acl", denied));
        Assert.Equal(2, tracker.Failures);

        now = now.AddSeconds(1);
        var changedStage = tracker.RecordFailure("apply", "user_desktop_acl", denied);
        Assert.NotNull(changedStage);
        Assert.Equal(3, changedStage.Attempts);
        Assert.Equal(2000, changedStage.ElapsedMs);

        now = now.AddSeconds(1);
        var io = Failure("io_error", unchecked((int)0x80131620), null);
        var changedReason = tracker.RecordFailure("apply", "user_desktop_acl", io);
        Assert.NotNull(changedReason);
        Assert.Equal(4, changedReason.Attempts);
        Assert.Equal("io_error", changedReason.Failure.Reason);
        Assert.Null(changedReason.Failure.Win32);
        Assert.Equal(3000, changedReason.ElapsedMs);

        var differentOperation = tracker.RecordFailure("restore", "desktop_acl", denied);
        Assert.NotNull(differentOperation);
        Assert.Equal(5, differentOperation.Attempts);
        Assert.Equal("failed", differentOperation.Outcome);
        Assert.True(differentOperation.Exhausted);
    }

    [Fact]
    public void ExpectedStartupRaceRetriesUntilThresholdThenFailsOnce()
    {
        var now = Start;
        var tracker = new WindowsDesktopAclFailureTracker(() => now);
        var race = Failure("pipe_not_ready", unchecked((int)0x80070002), 2);
        var first = tracker.RecordFailure("apply", "pipe", race);
        Assert.NotNull(first);
        Assert.Equal("retry", first.Outcome);
        Assert.Equal(1, first.Attempts);
        Assert.False(first.Exhausted);

        for (var attempt = 2; attempt <= 4; attempt++)
        {
            now = now.AddSeconds(attempt);
            Assert.Null(tracker.RecordFailure("apply", "pipe", race));
        }

        now = now.AddSeconds(5);
        var exhausted = tracker.RecordFailure("apply", "pipe", race);
        Assert.NotNull(exhausted);
        Assert.Equal("failed", exhausted.Outcome);
        Assert.Equal(5, exhausted.Attempts);
        Assert.Equal(14000, exhausted.ElapsedMs);
        Assert.True(exhausted.Exhausted);

        now = now.AddSeconds(30);
        Assert.Null(tracker.RecordFailure("apply", "pipe", race));
        Assert.Equal(TimeSpan.FromSeconds(30), tracker.RetryDelay);

        now = now.AddSeconds(30);
        var other = tracker.RecordFailure("apply", "pipe",
            Failure("service_starting", unchecked((int)0x80070002), 2));
        Assert.NotNull(other);
        Assert.Equal("failed", other.Outcome);
        Assert.Equal(7, other.Attempts);
        Assert.False(other.Exhausted);
    }

    [Fact]
    public void FastSeriesExhaustionIsLoggedOnceEvenForRepeatedReason()
    {
        var now = Start;
        var tracker = new WindowsDesktopAclFailureTracker(() => now);
        var failure = Failure();
        Assert.NotNull(tracker.RecordFailure("apply", "desktop_acl", failure));
        for (var i = 2; i <= 4; i++)
        {
            now = now.AddSeconds(1);
            Assert.Null(tracker.RecordFailure("apply", "desktop_acl", failure));
        }

        now = now.AddSeconds(1);
        var exhausted = tracker.RecordFailure("apply", "desktop_acl", failure);
        Assert.NotNull(exhausted);
        Assert.Equal("failed", exhausted.Outcome);
        Assert.Equal(5, exhausted.Attempts);
        Assert.Equal(4000, exhausted.ElapsedMs);
        Assert.True(exhausted.Exhausted);

        for (var i = 6; i <= 7; i++)
        {
            now = now.AddSeconds(30);
            Assert.Null(tracker.RecordFailure("apply", "desktop_acl", failure));
        }
    }

    [Fact]
    public void SuccessAfterFailuresReportsRecoveredWithLastFailureAndTotals()
    {
        var now = Start;
        var tracker = new WindowsDesktopAclFailureTracker(() => now);
        tracker.BeginAttempt();
        now = Start.AddMilliseconds(100);
        var denied = Failure("access_denied", unchecked((int)0x80070005), 5);
        Assert.NotNull(tracker.RecordFailure("apply", "desktop_acl", denied));

        now = Start.AddMilliseconds(1100);
        var io = Failure("io_error", unchecked((int)0x80131620), null);
        Assert.NotNull(tracker.RecordFailure("apply", "desktop_acl", io));

        now = Start.AddMilliseconds(2100);
        Assert.Null(tracker.RecordFailure("apply", "desktop_acl", io));

        now = Start.AddMilliseconds(5100);
        var recovered = tracker.RecordSuccess();
        Assert.Equal("recovered", recovered.Outcome);
        Assert.NotNull(recovered.LastFailure);
        Assert.Equal(io, recovered.LastFailure.Value);
        Assert.Equal(4, recovered.Attempts);
        Assert.Equal(5000, recovered.ElapsedMs);
        Assert.Equal(0, tracker.Failures);
        Assert.Equal(TimeSpan.Zero, tracker.RetryDelay);
    }

    [Fact]
    public void NormalSuccessReportsSingleAttemptDuration()
    {
        var now = Start;
        var tracker = new WindowsDesktopAclFailureTracker(() => now);
        tracker.BeginAttempt();
        now = Start.AddMilliseconds(250);
        var record = tracker.RecordSuccess("lifted");
        Assert.Equal("lifted", record.Outcome);
        Assert.Null(record.LastFailure);
        Assert.Equal(1, record.Attempts);
        Assert.Equal(250, record.ElapsedMs);
    }

    [Fact]
    public void SuccessResetsSeriesSoNewFailureIsLoggedAgain()
    {
        var now = Start;
        var tracker = new WindowsDesktopAclFailureTracker(() => now);
        var failure = Failure("desktop_writable", unchecked((int)0x80131509), null);
        Assert.NotNull(tracker.RecordFailure("apply", "desktop_acl", failure));
        now = now.AddSeconds(1);
        Assert.Null(tracker.RecordFailure("apply", "desktop_acl", failure));
        now = now.AddSeconds(1);
        var recovered = tracker.RecordSuccess();
        Assert.Equal("recovered", recovered.Outcome);
        Assert.Equal(3, recovered.Attempts);

        now = now.AddSeconds(1);
        var again = tracker.RecordFailure("apply", "desktop_acl", failure);
        Assert.NotNull(again);
        Assert.Equal("failed", again.Outcome);
        Assert.Equal(1, again.Attempts);
        Assert.Equal(0, again.ElapsedMs);

        now = now.AddSeconds(1);
        var recoveredAgain = tracker.RecordSuccess();
        Assert.Equal("recovered", recoveredAgain.Outcome);
        Assert.Equal(2, recoveredAgain.Attempts);
        Assert.Equal(1000, recoveredAgain.ElapsedMs);
    }

    [Fact]
    /// <summary>
    /// Проверяет, что при одинаковом сочетании operation/stage/reason/hresult/win32
    /// разные setting логируются отдельно, а повтор той же комбинации подавляется.
    /// </summary>
    public void TrackerLogsSameFailureSeparatelyForDifferentSettings()
    {
        var now = Start;
        var tracker = new WindowsDesktopAclFailureTracker(() => now);
        var failure = Failure();

        var first = tracker.RecordFailure(
            "apply", "wallpaper_policy", failure, "no_changing_wallpaper");
        Assert.NotNull(first);
        Assert.Equal(1, first.Attempts);

        now = now.AddSeconds(1);
        Assert.Null(tracker.RecordFailure(
            "apply", "wallpaper_policy", failure, "no_changing_wallpaper"));

        now = now.AddSeconds(1);
        var otherSetting = tracker.RecordFailure(
            "apply", "wallpaper_policy", failure, "no_disp_background_page");
        Assert.NotNull(otherSetting);
        Assert.Equal(3, otherSetting.Attempts);
        Assert.Equal(2000, otherSetting.ElapsedMs);

        now = now.AddSeconds(1);
        var withoutSetting = tracker.RecordFailure("apply", "wallpaper_policy", failure);
        Assert.NotNull(withoutSetting);
        Assert.Equal(4, withoutSetting.Attempts);
    }

    [Fact]
    /// <summary>
    /// Проверяет, что успех сбрасывает журнал ошибок с setting
    /// и повторная ошибка той же комбинации снова логируется как новая серия.
    /// </summary>
    public void SuccessResetsSettingSeriesSoSameFailureIsLoggedAgain()
    {
        var now = Start;
        var tracker = new WindowsDesktopAclFailureTracker(() => now);
        var failure = Failure("desktop_writable", unchecked((int)0x80131509), null);
        const string setting = "chrome_download_restrictions";

        Assert.NotNull(tracker.RecordFailure("apply", "theme_policy", failure, setting));
        now = now.AddSeconds(1);
        Assert.Null(tracker.RecordFailure("apply", "theme_policy", failure, setting));

        now = now.AddSeconds(1);
        var recovered = tracker.RecordSuccess();
        Assert.Equal("recovered", recovered.Outcome);
        Assert.Equal(3, recovered.Attempts);

        now = now.AddSeconds(1);
        var again = tracker.RecordFailure("apply", "theme_policy", failure, setting);
        Assert.NotNull(again);
        Assert.Equal("failed", again.Outcome);
        Assert.Equal(1, again.Attempts);
        Assert.Equal(0, again.ElapsedMs);
    }
}
