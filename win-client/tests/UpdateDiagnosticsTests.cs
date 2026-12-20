using System.ComponentModel;
using System.Security.Cryptography;
using System.Text;
using System.Text.Json;
using GameClub.Client.Infrastructure.Updates;
using Xunit;

namespace GameClub.Client.Tests;

public sealed class UpdateDiagnosticsTests
{
    [Theory]
    [InlineData(UpdatePreflight.LedgerActive, 6)]
    [InlineData(UpdatePreflight.LedgerNeedsReview, 7)]
    [InlineData(UpdatePreflight.PendingFacts, 8)]
    [InlineData(UpdatePreflight.ServerAddressMissing, 9)]
    [InlineData(UpdatePreflight.DeviceUnbound, 10)]
    [InlineData(UpdatePreflight.DeviceTokenUnavailable, 11)]
    [InlineData(UpdatePreflight.DeviceNotEnrolled, 12)]
    [InlineData(UpdatePreflight.ServiceUpdatePending, 13)]
    [InlineData(UpdatePreflight.ServiceUpdateUnavailable, 14)]
    [InlineData(UpdatePreflight.GuiNotReady, 15)]
    [InlineData(UpdatePreflight.UpdateStateFault, 16)]
    [InlineData(UpdatePreflight.LegacyUpdatePending, 17)]
    [InlineData(UpdatePreflight.ReleaseUnavailable, 18)]
    [InlineData(UpdatePreflight.PreflightFailed, 19)]
    [InlineData(UpdatePreflight.ServerUnavailable, 2)]
    [InlineData(UpdatePreflight.ServerRejected, 3)]
    [InlineData(UpdatePreflight.CheckpointUnconfirmed, 4)]
    [InlineData(UpdatePreflight.LedgerUnreadable, 5)]
    public void PreflightExitCodesRoundTripNewAndLegacyReasons(string reason, int expectedCode)
    {
        Assert.Equal(expectedCode, UpdatePreflight.ToExitCode(reason));
        Assert.Equal(reason, UpdatePreflight.FromExitCode(expectedCode));
    }

    [Fact]
    public void PreflightUnknownExitCodeAndGuiCodeFallBackToConcreteReasons()
    {
        Assert.Equal(0, UpdatePreflight.ToExitCode(null));
        Assert.Null(UpdatePreflight.FromExitCode(0));
        Assert.Equal(1, UpdatePreflight.ToExitCode(UpdatePreflight.Deferred));
        Assert.Equal(1, UpdatePreflight.ToExitCode("unknown_code"));
        Assert.Equal(UpdatePreflight.PreflightFailed, UpdatePreflight.FromExitCode(1));
        Assert.Equal(UpdatePreflight.PreflightFailed, UpdatePreflight.FromExitCode(999));
        Assert.Equal(UpdatePreflight.PreflightFailed, UpdatePreflight.FromExitCode(19));
        Assert.Equal(19, UpdatePreflight.ToExitCode(UpdatePreflight.PreflightFailed));
        Assert.Equal("exit_code=999", UpdatePreflight.ExitCodeDetail(999));
        Assert.Equal("exit_code=19", UpdatePreflight.ExitCodeDetail(19));
        Assert.Null(UpdatePreflight.ExitCodeDetail(2));
        Assert.Null(UpdatePreflight.ExitCodeDetail(0));
        Assert.Equal(UpdatePreflight.GuiNotReady, UpdatePreflight.RefusalFromGui(null));
        Assert.Equal(UpdatePreflight.GuiNotReady, UpdatePreflight.RefusalFromGui(""));
        Assert.Equal(UpdatePreflight.GuiNotReady, UpdatePreflight.RefusalFromGui("unknown_code"));
        Assert.Equal(UpdatePreflight.GuiNotReady, UpdatePreflight.RefusalFromGui(UpdatePreflight.Deferred));
        Assert.Equal(UpdatePreflight.LedgerActive, UpdatePreflight.RefusalFromGui(UpdatePreflight.LedgerActive));
    }

    [Fact]
    public void MessageIncludesHumanTextReasonCodeAndAction()
    {
        var active = UpdatePreflight.Message(UpdatePreflight.Deferred, UpdatePreflight.LedgerActive,
            "ledger_status=Active");
        Assert.NotNull(active);
        Assert.Contains("Завершите игру", active);
        Assert.Contains("Код: ledger_active", active);
        Assert.Contains("ledger_status=Active", active);

        var disabled = UpdatePreflight.Message(UpdatePreflight.Deferred, UpdatePreflight.DeviceNotEnrolled,
            "enrollment=Disabled");
        Assert.Contains("отключён", disabled);
        Assert.Contains("Код: device_not_enrolled", disabled);

        var legacy = UpdatePreflight.Message("preflight_rejected");
        Assert.NotNull(legacy);
        Assert.Contains("Код: preflight_rejected", legacy);

        var failed = UpdatePreflight.Message(UpdatePreflight.Deferred, UpdatePreflight.PreflightFailed);
        Assert.NotNull(failed);
        Assert.Contains("проверку готовности", failed);
        Assert.Contains("Код: preflight_failed", failed);

        var blindDeferred = UpdatePreflight.Message(UpdatePreflight.Deferred);
        Assert.NotNull(blindDeferred);
        Assert.Contains("отложено", blindDeferred);

        Assert.Equal("Установлена актуальная версия. Код: current.",
            UpdatePreflight.Message("current", "current"));
    }

    [Fact]
    public void DetailValidationRejectsUnsafeValues()
    {
        Assert.Equal("ledger_status=Active", UpdatePreflight.NormalizeDetail("ledger_status=Active"));
        Assert.Equal("error=IOException,hresult=0x80070020,win32=32",
            UpdatePreflight.NormalizeDetail("error=IOException,hresult=0x80070020,win32=32"));
        Assert.Null(UpdatePreflight.NormalizeDetail("with space"));
        Assert.Null(UpdatePreflight.NormalizeDetail("secret/path?x=1&y=2"));
        Assert.Null(UpdatePreflight.NormalizeDetail(new string('a', 201)));
        Assert.Null(UpdatePreflight.NormalizeDetail(""));
        Assert.Equal(UpdatePreflight.LedgerActive, UpdatePreflight.NormalizeReason(UpdatePreflight.LedgerActive));
        Assert.Equal(UpdatePreflight.PreflightFailed, UpdatePreflight.NormalizeReason(UpdatePreflight.PreflightFailed));
        Assert.Null(UpdatePreflight.NormalizeReason(UpdatePreflight.Deferred));
        Assert.False(UpdatePreflight.IsKnownReason(UpdatePreflight.Deferred));
        Assert.True(UpdatePreflight.IsValidResult(UpdatePreflight.Deferred));
        Assert.Null(UpdatePreflight.NormalizeReason("Unknown"));
        Assert.Null(UpdatePreflight.NormalizeReason("bad reason"));
    }

    [Fact]
    public void DetailBuildersEmitSafeDiagnostics()
    {
        var error = new IOException("secret path C:\\users\\player");
        var detail = UpdateDetail.Error(error);
        Assert.Contains("error=IOException", detail);
        Assert.Contains("hresult=0x", detail);
        Assert.DoesNotContain("secret", detail);

        var win32 = UpdateDetail.Error(new Win32Exception(5));
        Assert.Contains("error=Win32Exception", win32);
        Assert.Contains("hresult=0x", win32);
        Assert.Contains("win32=5", win32);

        var timeout = UpdateDetail.FromException(new OperationCanceledException());
        Assert.Equal("timeout=true", timeout);

        var http = UpdateDetail.FromException(new HttpRequestException("secret",
            null, System.Net.HttpStatusCode.ServiceUnavailable));
        Assert.Contains("error=HttpRequestException", http);
        Assert.Contains("http_status=503", http);
        Assert.DoesNotContain("secret", http);

        Assert.Equal("outbox=1,portal=2,transfer=3,minute=1,server_events=4",
            UpdateDetail.Pending(1, 2, 3, 1, 4));
        Assert.Equal("active=true,pending=2,ledger_status=NeedsReview",
            UpdateDetail.GuiNotReady(true, 2, "NeedsReview"));
        Assert.Equal("active=false,pending=0,ledger_status=none",
            UpdateDetail.GuiNotReady(false, 0, null));
    }

    [Fact]
    public void StartupOutcomeWritesCoarseAndDetailedFilesWithValidation()
    {
        var directory = TempDirectory();
        try
        {
            var attempt = Guid.NewGuid();
            UpdateIpcProtocol.WriteStartupOutcome(directory, UpdatePreflight.Deferred,
                UpdatePreflight.LedgerActive, "ledger_status=Active", attempt);
            Assert.Equal(UpdatePreflight.Deferred, UpdateIpcProtocol.ReadStartupResult(directory));
            var detail = UpdateIpcProtocol.ReadStartupDetail(directory)!;
            Assert.Equal(UpdatePreflight.Deferred, detail.Result);
            Assert.Equal(UpdatePreflight.LedgerActive, detail.Reason);
            Assert.Equal("ledger_status=Active", detail.Detail);
            Assert.Equal(attempt.ToString("N"), detail.AttemptId);
            Assert.Equal(UpdatePreflight.LedgerActive,
                UpdateIpcProtocol.ReadStartupReason(directory, UpdatePreflight.Deferred));
            Assert.Null(UpdateIpcProtocol.ReadStartupReason(directory, UpdatePreflight.Updated));

            File.WriteAllText(Path.Combine(directory, UpdateIpcProtocol.StartupDetailFile),
                JsonSerializer.Serialize(new StartupUpdateDetail(UpdatePreflight.Deferred, "unknown_reason", null)));
            Assert.Null(UpdateIpcProtocol.ReadStartupDetail(directory));
            Assert.Equal(UpdatePreflight.Deferred, UpdateIpcProtocol.ReadStartupResult(directory));

            File.WriteAllText(Path.Combine(directory, UpdateIpcProtocol.StartupDetailFile),
                JsonSerializer.Serialize(new StartupUpdateDetail(UpdatePreflight.Deferred,
                    UpdatePreflight.LedgerActive, "detail with space")));
            Assert.Null(UpdateIpcProtocol.ReadStartupDetail(directory));

            File.WriteAllBytes(Path.Combine(directory, UpdateIpcProtocol.StartupDetailFile),
                new byte[UpdateIpcProtocol.MaxStartupDetailBytes + 1]);
            Assert.Null(UpdateIpcProtocol.ReadStartupDetail(directory));
        }
        finally
        {
            Directory.Delete(directory, recursive: true);
        }
    }

    [Fact]
    public void PreflightFileRequiresMatchingAttemptIdAndValidFields()
    {
        var directory = TempDirectory();
        try
        {
            var attempt = Guid.NewGuid();
            UpdateIpcProtocol.WritePreflight(directory,
                new PreflightDiagnostics(attempt.ToString("N"), UpdatePreflight.Deferred,
                    UpdatePreflight.PendingFacts, "outbox=1,portal=0,transfer=0,minute=0,server_events=0"));
            var read = UpdateIpcProtocol.ReadPreflight(directory, attempt)!;
            Assert.Equal(attempt.ToString("N"), read.AttemptId);
            Assert.Equal(UpdatePreflight.PendingFacts, read.Reason);
            Assert.Equal("outbox=1,portal=0,transfer=0,minute=0,server_events=0", read.Detail);
            Assert.Null(UpdateIpcProtocol.ReadPreflight(directory, Guid.NewGuid()));

            var path = Path.Combine(directory, UpdateIpcProtocol.PreflightFile);
            File.WriteAllText(path, "{\"attempt_id\":\"" + attempt.ToString("N")
                + "\",\"result\":\"deferred\",\"reason\":\"bad_reason\",\"detail\":null}");
            Assert.Null(UpdateIpcProtocol.ReadPreflight(directory, attempt));

            File.WriteAllText(path, "not-json");
            Assert.Null(UpdateIpcProtocol.ReadPreflight(directory, attempt));

            Assert.Throws<InvalidDataException>(() => UpdateIpcProtocol.WritePreflight(directory,
                new PreflightDiagnostics(attempt.ToString("N"), UpdatePreflight.Deferred,
                    UpdatePreflight.LedgerActive, "detail with space")));
        }
        finally
        {
            Directory.Delete(directory, recursive: true);
        }
    }

    [Fact]
    public void ProgressReadsAndValidatesOptionalReasonAndDetail()
    {
        var directory = TempDirectory();
        try
        {
            var operation = Guid.NewGuid();
            var progress = new UpdateProgress(operation, "completed", "v2.5.0", Result: "deferred",
                Reason: UpdatePreflight.PendingFacts, Detail: "outbox=1,portal=0,transfer=0,minute=0,server_events=0");
            progress.Write(directory);
            Assert.Equal(progress, UpdateProgress.Read(directory));

            File.WriteAllText(Path.Combine(directory, UpdateProgress.FileName), JsonSerializer.Serialize(new
            {
                OperationId = operation,
                Stage = "completed",
                Result = "deferred",
                Reason = "unknown_reason",
                Detail = "bad detail",
            }));
            var read = UpdateProgress.Read(directory)!;
            Assert.Null(read.Reason);
            Assert.Null(read.Detail);
        }
        finally
        {
            Directory.Delete(directory, recursive: true);
        }
    }

    [Fact]
    public async Task LegacyStartupJournalDefersWithExplicitReason()
    {
        var directory = TempDirectory();
        try
        {
            var state = new ClientUpdateStateStore(directory);
            state.Write(new ClientUpdateJournal(Guid.NewGuid(), Guid.NewGuid(), "v2.4.0",
                new string('a', 64), "prepared", true, Startup: false));
            using var http = new HttpClient(new FailingHandler());
            var update = new StartupClientUpdate(directory,
                new ClientReleaseSource(http, new Uri("http://club.local"), "key"));
            var result = await update.RunAsync(_ => Task.FromResult(true),
                (_, _) => Task.FromResult(true), _ => Task.CompletedTask, CancellationToken.None);
            Assert.Equal("deferred", result);
            Assert.Equal(UpdatePreflight.LegacyUpdatePending, update.LastReason);
        }
        finally
        {
            Directory.Delete(directory, recursive: true);
        }
    }

    [Fact]
    public async Task NetworkReleaseFailureCarriesSafeDetail()
    {
        var directory = TempDirectory();
        try
        {
            using var http = new HttpClient(new FailingHandler());
            var update = new StartupClientUpdate(directory,
                new ClientReleaseSource(http, new Uri("http://club.local"), "key"));
            var result = await update.RunAsync(_ => Task.FromResult(true),
                (_, _) => Task.FromResult(true), _ => Task.CompletedTask, CancellationToken.None);
            Assert.Equal("unavailable", result);
            Assert.Equal(UpdatePreflight.ReleaseUnavailable, update.LastReason);
            Assert.NotNull(update.LastDetail);
            Assert.Contains("error=HttpRequestException", update.LastDetail);
            Assert.DoesNotContain("secret", update.LastDetail);
        }
        finally
        {
            Directory.Delete(directory, recursive: true);
        }
    }

    [Fact]
    public void ResultAndStageLogLinesFollowTheFixedFieldOrder()
    {
        var id = Guid.Parse("7b262c900b18409a91f4b39b6aa2baca");
        var stage = ServiceUpdateLog.FormatStage(id, "commit-116d8e1", "v2.4.0", "v2.5.0",
            "recovery", "stop_service", 15);
        Assert.Equal("update_stage attempt_id=7b262c900b18409a91f4b39b6aa2baca watchdog=commit-116d8e1 "
            + "old=v2.4.0 target=v2.5.0 source=recovery stage=stop_service result=started reason=none elapsed_ms=15",
            stage);

        var result = ServiceUpdateLog.FormatResult(id, "commit-116d8e1", null, "dev", "startup",
            "rolled_back", "rolled_back", UpdatePreflight.ReadyTimeout, UpdateDetail.Timeout, 42);
        Assert.Equal("update_result attempt_id=7b262c900b18409a91f4b39b6aa2baca watchdog=commit-116d8e1 "
            + "old=unknown target=unknown source=startup stage=rolled_back result=rolled_back "
            + "reason=ready_timeout detail=timeout=true elapsed_ms=42", result);

        var failed = ServiceUpdateLog.FormatResult(id, null, null, null, "weird", "failed", "failed",
            UpdatePreflight.UnexpectedError, "bad detail with space", 7, 5);
        Assert.Equal("update_result attempt_id=7b262c900b18409a91f4b39b6aa2baca watchdog=unknown "
            + "old=unknown target=unknown source=unknown stage=failed result=failed "
            + "reason=unexpected_error elapsed_ms=7 exit_code=5", failed);

        var noBlindDeferred = ServiceUpdateLog.FormatResult(id, null, null, null, "startup", "preflight",
            UpdatePreflight.Deferred, UpdatePreflight.Deferred, "exit_code=999", 3);
        Assert.DoesNotContain("reason=deferred", noBlindDeferred);
        Assert.Contains("reason=preflight_failed", noBlindDeferred);
        Assert.Contains("detail=exit_code=999", noBlindDeferred);
    }

    private static string TempDirectory()
    {
        var path = Path.Combine(Path.GetTempPath(), "hubshell-diagnostics-" + Guid.NewGuid().ToString("N"));
        Directory.CreateDirectory(path);
        return path;
    }

    private sealed class FailingHandler : HttpMessageHandler
    {
        protected override Task<HttpResponseMessage> SendAsync(HttpRequestMessage request,
            CancellationToken cancellationToken) =>
            throw new HttpRequestException("secret network failure");
    }
}
