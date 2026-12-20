using System.Security.Cryptography;
using System.Text;
using System.Text.Json;
using System.Text.Json.Nodes;
using GameClub.Client.Infrastructure.Updates;
using Xunit;

namespace GameClub.Client.Tests;

public sealed class ServiceUpdateWorkerTests
{
    private const string Release = "v2.5.0";
    private const string OldRelease = "v2.4.0";
    private static readonly JsonSerializerOptions RawJsonOptions = new()
    {
        PropertyNamingPolicy = JsonNamingPolicy.CamelCase,
    };

    [Fact]
    public async Task ApplyBacksUpReplacesStartsConfirmsAndCleansUp()
    {
        using var h = new Harness();
        var oldGui = Bytes("old gui");
        var oldWatchdog = Bytes("old watchdog");
        h.WriteOld("HubShell.exe", oldGui);
        h.WriteOld("HubShell.Watchdog.exe", oldWatchdog);
        await File.WriteAllTextAsync(Path.Combine(h.InstallDirectory, "server.ini"), "existing configuration");
        var newGui = Bytes("new gui");
        var newWatchdog = Bytes("new watchdog");
        var gui = h.Stage("gui", newGui);
        var watchdog = h.Stage("watchdog", newWatchdog);
        var installed = new InstalledComponentsState(
            new InstalledComponentState(Sha(oldGui), 1, 1, 1),
            new InstalledComponentState(Sha(oldWatchdog), 1, 1, 1));
        var request = h.Request(new[] { gui, watchdog }, installed: installed, closeClient: true);
        h.Service.OnStart = () => h.WriteReady(request);

        var result = await h.Worker.ApplyAsync(h.OperationId, CancellationToken.None);

        Assert.Equal("updated", result);
        Assert.Equal(newGui, await File.ReadAllBytesAsync(h.TargetPath("HubShell.exe")));
        Assert.Equal(newWatchdog, await File.ReadAllBytesAsync(h.TargetPath("HubShell.Watchdog.exe")));
        Assert.Equal("existing configuration", await File.ReadAllTextAsync(Path.Combine(h.InstallDirectory, "server.ini")));
        Assert.Equal(1, h.Service.StopCalls);
        Assert.Equal(1, h.Service.StartCalls);
        Assert.Equal(ServiceUpdateServiceStatus.Running, h.Service.Status);
        Assert.Equal(ServiceUpdateJournalStages.Completed, h.ReadJournal().Stage);
        Assert.False(File.Exists(h.Paths.RequestPath(h.OperationId)));
        Assert.False(Directory.Exists(h.Paths.BackupDirectory(h.OperationId)));
        Assert.False(File.Exists(h.StagedPath("HubShell.exe")));
        Assert.False(File.Exists(h.StagedPath("HubShell.Watchdog.exe")));
        Assert.False(Directory.Exists(h.StagingDirectory));
        var installedAfter = ServiceUpdateFiles.ReadInstalled(h.Paths)!;
        Assert.Equal(new InstalledComponentState(gui.Sha256, 1, 1, 1), installedAfter.Gui);
        Assert.Equal(new InstalledComponentState(watchdog.Sha256, 1, 1, 1), installedAfter.Watchdog);
        Assert.Equal("updated", h.ReadStartupResult());
        var detailRecord = h.ReadStartupDetail()!;
        Assert.Equal(UpdatePreflight.Updated, detailRecord.Result);
        Assert.Equal(ServiceUpdateReasons.ServiceReady, detailRecord.Reason);
        Assert.Equal(h.OperationId.ToString("N"), detailRecord.AttemptId);
        var progress = h.ReadProgress()!;
        Assert.Equal(h.OperationId, progress.OperationId);
        Assert.Equal(ServiceUpdateProgressStages.Completed, progress.Stage);
        Assert.Equal("updated", progress.Result);
        Assert.Equal(ServiceUpdateReasons.ServiceReady, progress.Reason);
        Assert.Equal(Release, progress.Release);
        Assert.True(progress.ServiceUpdate);
        Assert.True(progress.CloseClient);
        Assert.True(File.Exists(h.Paths.ReadyPath));
        var log = Assert.Single(h.ResultLogs);
        Assert.Contains(
            $"update_result attempt_id={h.OperationId:N} watchdog={OldRelease} old=unknown target={Release} source=startup stage=completed result=updated reason=service_ready elapsed_ms=",
            log);
        Assert.Contains(h.Logs, line => line.StartsWith("update_stage ", StringComparison.Ordinal)
            && line.Contains("stage=completed result=started reason=none elapsed_ms=", StringComparison.Ordinal));
    }

    [Theory]
    [InlineData(false)]
    [InlineData(true)]
    public async Task StopFailureLeavesFilesAndServiceUntouchedAndReportsUnavailable(bool stuck)
    {
        using var h = new Harness();
        var oldWatchdog = Bytes("old watchdog");
        h.WriteOld("HubShell.Watchdog.exe", oldWatchdog);
        var watchdog = h.Stage("watchdog", Bytes("new watchdog"));
        h.Request(new[] { watchdog }, closeClient: true);
        h.Service.FailStop = !stuck;
        h.Service.StopStuck = stuck;

        var result = await h.Worker.ApplyAsync(h.OperationId, CancellationToken.None);

        Assert.Equal("unavailable", result);
        Assert.Equal(oldWatchdog, await File.ReadAllBytesAsync(h.TargetPath("HubShell.Watchdog.exe")));
        Assert.Equal(0, h.Service.StartCalls);
        Assert.Equal(ServiceUpdateServiceStatus.Running, h.Service.Status);
        Assert.Equal("unavailable", h.ReadStartupResult());
        var progress = h.ReadProgress()!;
        Assert.Equal(ServiceUpdateProgressStages.StopService, progress.Stage);
        Assert.Equal("unavailable", progress.Result);
        Assert.True(progress.ServiceUpdate);
        Assert.True(progress.CloseClient);
        var expectedReason = stuck ? ServiceUpdateReasons.StopTimeout : ServiceUpdateReasons.StopFailed;
        var log = Assert.Single(h.ResultLogs);
        Assert.Contains($"source=startup stage=stop_service result=unavailable reason={expectedReason}", log);
        Assert.Contains("detail=", log);
        Assert.Equal(expectedReason, progress.Reason);
        Assert.NotNull(progress.Detail);
        if (stuck) Assert.Equal(UpdateDetail.Timeout, progress.Detail);
        Assert.Contains(stuck ? "detail=timeout=true" : "detail=error=InvalidOperationException", log);
        Assert.Equal(expectedReason, h.ReadStartupDetail()!.Reason);
        Assert.Equal(ServiceUpdateJournalStages.RolledBack, h.ReadJournal().Stage);
        Assert.True(File.Exists(h.Paths.RequestPath(h.OperationId)));
        Assert.True(File.Exists(h.StagedPath("HubShell.Watchdog.exe")));
    }

    [Theory]
    [InlineData("start")]
    [InlineData("ack")]
    public async Task StartOrConfirmationFailureRollsBackAndRestartsOldService(string mode)
    {
        using var h = new Harness();
        var oldWatchdog = Bytes("old watchdog");
        h.WriteOld("HubShell.Watchdog.exe", oldWatchdog);
        var watchdog = h.Stage("watchdog", Bytes("new watchdog"));
        h.Request(new[] { watchdog }, closeClient: false);
        if (mode == "start") h.Service.FailStartCall = 1;

        var result = await h.Worker.ApplyAsync(h.OperationId, CancellationToken.None);

        Assert.Equal("rolled_back", result);
        Assert.Equal(oldWatchdog, await File.ReadAllBytesAsync(h.TargetPath("HubShell.Watchdog.exe")));
        Assert.Equal(ServiceUpdateServiceStatus.Running, h.Service.Status);
        Assert.Equal(mode == "start" ? 1 : 2, h.Service.StopCalls);
        Assert.Equal(2, h.Service.StartCalls);
        Assert.Equal("rolled_back", h.ReadStartupResult());
        var progress = h.ReadProgress()!;
        Assert.Equal(ServiceUpdateProgressStages.RolledBack, progress.Stage);
        Assert.Equal("rolled_back", progress.Result);
        Assert.True(progress.ServiceUpdate);
        Assert.False(progress.CloseClient);
        Assert.Equal(ServiceUpdateJournalStages.RolledBack, h.ReadJournal().Stage);
        Assert.False(Directory.Exists(h.Paths.BackupDirectory(h.OperationId)));
        var log = Assert.Single(h.ResultLogs);
        Assert.Contains("old=unknown", log);
        Assert.Contains("result=rolled_back", log);
        Assert.Contains(mode == "start" ? "reason=start_failed" : "reason=ready_timeout", log);
        Assert.Equal(mode == "start" ? "start_failed" : "ready_timeout", progress.Reason);
        Assert.Contains(mode == "start" ? "detail=error=InvalidOperationException" : "detail=timeout=true", log);
        Assert.Equal(mode == "start" ? "start_failed" : "ready_timeout", h.ReadStartupDetail()!.Reason);
    }

    [Fact]
    public async Task RollbackDeletesComponentThatDidNotExistBefore()
    {
        using var h = new Harness();
        var watchdog = h.Stage("watchdog", Bytes("new watchdog"));
        h.Request(new[] { watchdog }, closeClient: true);

        var result = await h.Worker.ApplyAsync(h.OperationId, CancellationToken.None);

        Assert.Equal("rolled_back", result);
        Assert.False(File.Exists(h.TargetPath("HubShell.Watchdog.exe")));
        Assert.Equal(ServiceUpdateServiceStatus.Running, h.Service.Status);
        Assert.Equal(2, h.Service.StopCalls);
        Assert.Equal(2, h.Service.StartCalls);
        Assert.Equal("rolled_back", h.ReadStartupResult());
        Assert.Equal(ServiceUpdateJournalStages.RolledBack, h.ReadJournal().Stage);
    }

    [Fact]
    public async Task WatchdogOnlyApplyPreservesInstalledGuiState()
    {
        using var h = new Harness();
        var oldWatchdog = Bytes("old watchdog");
        h.WriteOld("HubShell.Watchdog.exe", oldWatchdog);
        var watchdog = h.Stage("watchdog", Bytes("new watchdog"));
        var oldGui = new InstalledComponentState(Sha(Bytes("old gui")), 1, 1, 1);
        var installed = new InstalledComponentsState(oldGui,
            new InstalledComponentState(Sha(oldWatchdog), 1, 1, 1));
        var request = h.Request(new[] { watchdog }, installed: installed, closeClient: false);
        h.Service.OnStart = () => h.WriteReady(request);

        var result = await h.Worker.ApplyAsync(h.OperationId, CancellationToken.None);

        Assert.Equal("updated", result);
        var installedAfter = ServiceUpdateFiles.ReadInstalled(h.Paths)!;
        Assert.Equal(oldGui, installedAfter.Gui);
        Assert.Equal(new InstalledComponentState(watchdog.Sha256, 1, 1, 1), installedAfter.Watchdog);
        var progress = h.ReadProgress()!;
        Assert.Equal(ServiceUpdateProgressStages.Completed, progress.Stage);
        Assert.Equal("updated", progress.Result);
        Assert.True(progress.ServiceUpdate);
        Assert.False(progress.CloseClient);
    }

    [Fact]
    public async Task TamperedStagedFileIsRejectedBeforeServiceOrFileChanges()
    {
        using var h = new Harness();
        var oldWatchdog = Bytes("old watchdog");
        h.WriteOld("HubShell.Watchdog.exe", oldWatchdog);
        var watchdog = h.Stage("watchdog", Bytes("new watchdog"));
        await File.WriteAllTextAsync(h.StagedPath("HubShell.Watchdog.exe"), "tampered staged content");
        h.Request(new[] { watchdog });

        await Assert.ThrowsAsync<InvalidDataException>(() =>
            h.Worker.ApplyAsync(h.OperationId, CancellationToken.None));

        Assert.Equal(0, h.Service.StopCalls);
        Assert.Equal(0, h.Service.StartCalls);
        Assert.Equal(oldWatchdog, await File.ReadAllBytesAsync(h.TargetPath("HubShell.Watchdog.exe")));
        Assert.False(File.Exists(h.Paths.JournalPath));
        Assert.Null(h.ReadProgress());
    }

    [Fact]
    public async Task ApplyRejectsStagedReparsePoint()
    {
        using var h = new Harness();
        var oldWatchdog = Bytes("old watchdog");
        h.WriteOld("HubShell.Watchdog.exe", oldWatchdog);
        var newWatchdog = Bytes("new watchdog");
        var watchdog = Component("watchdog", newWatchdog);
        var realStaged = Path.Combine(h.Root, "real-staged");
        await File.WriteAllBytesAsync(realStaged, newWatchdog);
        File.CreateSymbolicLink(h.StagedPath("HubShell.Watchdog.exe"), realStaged);
        h.Request(new[] { watchdog });

        await Assert.ThrowsAsync<InvalidDataException>(() =>
            h.Worker.ApplyAsync(h.OperationId, CancellationToken.None));

        Assert.Equal(0, h.Service.StopCalls);
        Assert.Equal(0, h.Service.StartCalls);
        Assert.Equal(oldWatchdog, await File.ReadAllBytesAsync(h.TargetPath("HubShell.Watchdog.exe")));
        Assert.False(File.Exists(h.Paths.JournalPath));
    }

    [Fact]
    public async Task LogSanitizesUnsafeReleaseIds()
    {
        using var h = new Harness();
        h.WriteOld("HubShell.Watchdog.exe", Bytes("old watchdog"));
        var watchdog = h.Stage("watchdog", Bytes("new watchdog"));
        var request = h.Request(new[] { watchdog }, releaseId: "custom-release-token",
            oldReleaseId: "another-secret-release");
        h.Service.OnStart = () => h.WriteReady(request);

        var result = await h.Worker.ApplyAsync(h.OperationId, CancellationToken.None);

        Assert.Equal("updated", result);
        var log = Assert.Single(h.ResultLogs);
        Assert.Contains("watchdog=unknown old=unknown target=unknown", log);
        Assert.DoesNotContain(h.Logs, line => line.Contains("custom-release-token", StringComparison.Ordinal));
        Assert.DoesNotContain(h.Logs, line => line.Contains("another-secret-release", StringComparison.Ordinal));
    }

    [Fact]
    public async Task ReadyWithWrongHashDoesNotConfirm()
    {
        using var h = new Harness();
        var oldWatchdog = Bytes("old watchdog");
        h.WriteOld("HubShell.Watchdog.exe", oldWatchdog);
        var watchdog = h.Stage("watchdog", Bytes("new watchdog"));
        var request = h.Request(new[] { watchdog });
        h.Service.OnStart = () => WriteReady(h, Release, new[]
        {
            new ServiceUpdateReadyComponent("watchdog", Sha(Bytes("wrong watchdog"))),
        });

        var result = await h.Worker.ApplyAsync(h.OperationId, CancellationToken.None);

        Assert.Equal("rolled_back", result);
        Assert.Equal(oldWatchdog, await File.ReadAllBytesAsync(h.TargetPath("HubShell.Watchdog.exe")));
        var log = Assert.Single(h.ResultLogs);
        Assert.Contains("result=rolled_back reason=ready_timeout", log);
    }

    [Fact]
    public async Task MissingUnknownFieldsAndMalformedRequestsAreRejected()
    {
        using var h = new Harness();
        var oldWatchdog = Bytes("old watchdog");
        h.WriteOld("HubShell.Watchdog.exe", oldWatchdog);
        var watchdog = Component("watchdog", Bytes("new watchdog"));
        var baseRequest = new ServiceUpdateRequest(h.OperationId, Release, "startup", OldRelease,
            h.InstallDirectory, h.StagingDirectory, new[] { watchdog }, null, true);
        var json = JsonSerializer.Serialize(baseRequest, RawJsonOptions);

        var missing = JsonNode.Parse(json)!.AsObject();
        missing.Remove("closeClient");
        WriteRawText(h, h.OperationId, missing.ToJsonString());
        await Assert.ThrowsAsync<JsonException>(() =>
            h.Worker.ApplyAsync(h.OperationId, CancellationToken.None));

        var extra = JsonNode.Parse(json)!.AsObject();
        extra["unexpected"] = 1;
        WriteRawText(h, h.OperationId, extra.ToJsonString());
        await Assert.ThrowsAsync<JsonException>(() =>
            h.Worker.ApplyAsync(h.OperationId, CancellationToken.None));

        WriteRawText(h, h.OperationId, "{not-json");
        await Assert.ThrowsAsync<JsonException>(() =>
            h.Worker.ApplyAsync(h.OperationId, CancellationToken.None));

        Assert.Equal(0, h.Service.StopCalls);
        Assert.Equal(0, h.Service.StartCalls);
        Assert.Equal(oldWatchdog, await File.ReadAllBytesAsync(h.TargetPath("HubShell.Watchdog.exe")));
        Assert.False(File.Exists(h.Paths.JournalPath));
    }

    [Fact]
    public async Task InvalidRequestsAndOutsidePathsAreRejectedBeforeServiceChanges()
    {
        using var h = new Harness();
        var oldWatchdog = Bytes("old watchdog");
        h.WriteOld("HubShell.Watchdog.exe", oldWatchdog);
        var watchdog = Component("watchdog", Bytes("new watchdog"));
        var gui = new ClientReleaseComponent("gui", "HubShell.exe", Sha(Bytes("gui")), 3, 2, 2, 2);
        var baseRequest = new ServiceUpdateRequest(h.OperationId, Release, "startup", OldRelease,
            h.InstallDirectory, h.StagingDirectory, new[] { watchdog }, null, true);

        await Assert.ThrowsAsync<InvalidDataException>(() =>
            h.Worker.ApplyAsync(Guid.Empty, CancellationToken.None));
        await Assert.ThrowsAsync<InvalidDataException>(() =>
            h.Worker.ApplyAsync(h.OperationId, CancellationToken.None));

        var cases = new[]
        {
            baseRequest with { OperationId = Guid.NewGuid() },
            baseRequest with { InstallDirectory = "relative/install" },
            baseRequest with { StagingDirectory = Path.Combine(h.Root, "outside-staging") },
            baseRequest with { Components = new[] { watchdog, watchdog } },
            baseRequest with { Components = new[] { gui, watchdog } },
            baseRequest with { Source = "other" },
            baseRequest with { ReleaseId = "../bad" },
            baseRequest with { OldWatchdogReleaseId = "bad release" },
        };
        foreach (var request in cases)
        {
            WriteRawRequest(h, h.OperationId, request);
            await Assert.ThrowsAsync<InvalidDataException>(() =>
                h.Worker.ApplyAsync(h.OperationId, CancellationToken.None));
        }

        var badComponent = new ClientReleaseComponent("watchdog", "HubShell.exe", watchdog.Sha256,
            watchdog.Bytes, 1, 1, 1);
        WriteRawRequest(h, h.OperationId, baseRequest with { Components = new[] { badComponent } });
        await Assert.ThrowsAsync<InvalidDataException>(() =>
            h.Worker.ApplyAsync(h.OperationId, CancellationToken.None));

        WriteRawRequest(h, h.OperationId, baseRequest with { OperationId = Guid.NewGuid() });
        await Assert.ThrowsAsync<InvalidDataException>(() =>
            h.Worker.ApplyAsync(h.OperationId, CancellationToken.None));

        Assert.Equal(0, h.Service.StopCalls);
        Assert.Equal(0, h.Service.StartCalls);
        Assert.Equal(oldWatchdog, await File.ReadAllBytesAsync(h.TargetPath("HubShell.Watchdog.exe")));
        Assert.False(File.Exists(h.Paths.JournalPath));
    }

    [Fact]
    public async Task RecoveryCompletesVerifiedOperationWhenServiceAndAckMatch()
    {
        using var h = new Harness();
        var oldWatchdog = Bytes("old watchdog");
        var newWatchdog = Bytes("new watchdog");
        h.Service.Status = ServiceUpdateServiceStatus.Running;
        var (component, journal) = CreateInterrupted(h, oldWatchdog, newWatchdog,
            targetFileBytes: newWatchdog, backupBytes: oldWatchdog);
        h.WriteJournalRaw(journal);
        WriteReady(h, Release, new[] { new ServiceUpdateReadyComponent(component.Name, component.Sha256) });

        var result = await h.Worker.RecoverAsync(CancellationToken.None);

        Assert.Equal("updated", result);
        Assert.Equal(newWatchdog, await File.ReadAllBytesAsync(h.TargetPath("HubShell.Watchdog.exe")));
        Assert.Equal(0, h.Service.StopCalls);
        Assert.Equal(0, h.Service.StartCalls);
        Assert.Equal(ServiceUpdateJournalStages.Completed, h.ReadJournal().Stage);
        var installedAfter = ServiceUpdateFiles.ReadInstalled(h.Paths)!;
        Assert.Equal(new InstalledComponentState(component.Sha256, 1, 1, 1), installedAfter.Watchdog);
        Assert.Equal("updated", h.ReadStartupResult());
        var progress = h.ReadProgress()!;
        Assert.Equal(h.OperationId, progress.OperationId);
        Assert.Equal(ServiceUpdateProgressStages.Completed, progress.Stage);
        Assert.Equal("updated", progress.Result);
        Assert.True(progress.ServiceUpdate);
        Assert.True(progress.CloseClient);
        Assert.False(File.Exists(h.Paths.RequestPath(h.OperationId)));
        Assert.False(Directory.Exists(h.Paths.BackupDirectory(h.OperationId)));
        Assert.False(File.Exists(h.StagedPath("HubShell.Watchdog.exe")));
        var log = Assert.Single(h.ResultLogs);
        Assert.Contains("source=recovery stage=completed result=updated reason=service_ready", log);
    }

    [Fact]
    public async Task RecoveryStartsServiceAndWaitsForAckWhenStopped()
    {
        using var h = new Harness();
        var oldWatchdog = Bytes("old watchdog");
        var newWatchdog = Bytes("new watchdog");
        h.Service.Status = ServiceUpdateServiceStatus.Stopped;
        var (component, journal) = CreateInterrupted(h, oldWatchdog, newWatchdog,
            targetFileBytes: newWatchdog, backupBytes: oldWatchdog);
        h.WriteJournalRaw(journal);
        h.Service.OnStart = () => WriteReady(h, Release,
            new[] { new ServiceUpdateReadyComponent(component.Name, component.Sha256) });

        var result = await h.Worker.RecoverAsync(CancellationToken.None);

        Assert.Equal("updated", result);
        Assert.Equal(1, h.Service.StartCalls);
        Assert.Equal(0, h.Service.StopCalls);
        Assert.Equal(ServiceUpdateServiceStatus.Running, h.Service.Status);
        Assert.Equal(ServiceUpdateJournalStages.Completed, h.ReadJournal().Stage);
        Assert.Equal("updated", h.ReadStartupResult());
        Assert.Contains("source=recovery", Assert.Single(h.ResultLogs));
    }

    [Fact]
    public async Task RecoveryRollsBackWhenConfirmationIsMissing()
    {
        using var h = new Harness();
        var oldWatchdog = Bytes("old watchdog");
        var newWatchdog = Bytes("new watchdog");
        h.Service.Status = ServiceUpdateServiceStatus.Running;
        var (_, journal) = CreateInterrupted(h, oldWatchdog, newWatchdog,
            targetFileBytes: newWatchdog, backupBytes: oldWatchdog);
        h.WriteJournalRaw(journal);

        var result = await h.Worker.RecoverAsync(CancellationToken.None);

        Assert.Equal("rolled_back", result);
        Assert.Equal(oldWatchdog, await File.ReadAllBytesAsync(h.TargetPath("HubShell.Watchdog.exe")));
        Assert.Equal(1, h.Service.StopCalls);
        Assert.Equal(1, h.Service.StartCalls);
        Assert.Equal(ServiceUpdateServiceStatus.Running, h.Service.Status);
        Assert.Equal("rolled_back", h.ReadStartupResult());
        var progress = h.ReadProgress()!;
        Assert.Equal(ServiceUpdateProgressStages.RolledBack, progress.Stage);
        Assert.Equal("rolled_back", progress.Result);
        Assert.True(progress.ServiceUpdate);
        Assert.Equal(ServiceUpdateJournalStages.RolledBack, h.ReadJournal().Stage);
        Assert.False(Directory.Exists(h.Paths.BackupDirectory(h.OperationId)));
        var log = Assert.Single(h.ResultLogs);
        Assert.Contains("source=recovery stage=rolled_back result=rolled_back reason=ready_timeout", log);
    }

    [Fact]
    public async Task RecoveryRollsBackIncompleteTargetFilesEvenWithAck()
    {
        using var h = new Harness();
        var oldWatchdog = Bytes("old watchdog");
        var newWatchdog = Bytes("new watchdog");
        h.Service.Status = ServiceUpdateServiceStatus.Running;
        var (component, journal) = CreateInterrupted(h, oldWatchdog, newWatchdog,
            targetFileBytes: Bytes("partial watchdog"), backupBytes: oldWatchdog);
        h.WriteJournalRaw(journal);
        WriteReady(h, Release, new[] { new ServiceUpdateReadyComponent(component.Name, component.Sha256) });

        var result = await h.Worker.RecoverAsync(CancellationToken.None);

        Assert.Equal("rolled_back", result);
        Assert.Equal(oldWatchdog, await File.ReadAllBytesAsync(h.TargetPath("HubShell.Watchdog.exe")));
        Assert.Equal(1, h.Service.StopCalls);
        Assert.Equal(1, h.Service.StartCalls);
        var log = Assert.Single(h.ResultLogs);
        Assert.Contains("source=recovery stage=rolled_back result=rolled_back reason=target_mismatch", log);
    }

    [Fact]
    public async Task RecoveryKeepsBackupAndReportsFailedWhenBackupHashIsWrong()
    {
        using var h = new Harness();
        var oldWatchdog = Bytes("old watchdog");
        var newWatchdog = Bytes("new watchdog");
        h.Service.Status = ServiceUpdateServiceStatus.Running;
        var (_, journal) = CreateInterrupted(h, oldWatchdog, newWatchdog,
            targetFileBytes: newWatchdog, backupBytes: Bytes("corrupt backup"));
        h.WriteJournalRaw(journal);

        var result = await h.Worker.RecoverAsync(CancellationToken.None);

        Assert.Equal("failed", result);
        Assert.Equal(newWatchdog, await File.ReadAllBytesAsync(h.TargetPath("HubShell.Watchdog.exe")));
        Assert.Equal(0, h.Service.StartCalls);
        Assert.Equal(ServiceUpdateServiceStatus.Stopped, h.Service.Status);
        Assert.Equal(ServiceUpdateJournalStages.Failed, h.ReadJournal().Stage);
        Assert.True(Directory.Exists(h.Paths.BackupDirectory(h.OperationId)));
        Assert.True(File.Exists(h.Paths.BackupPath(h.OperationId, "HubShell.Watchdog.exe")));
        Assert.Null(h.ReadStartupResult());
        var progress = h.ReadProgress()!;
        Assert.Equal(ServiceUpdateProgressStages.Rollback, progress.Stage);
        Assert.Equal("failed", progress.Result);
        Assert.True(progress.ServiceUpdate);
        var log = Assert.Single(h.ResultLogs);
        Assert.Contains("source=recovery stage=failed result=failed reason=rollback_failed", log);
        Assert.Contains("detail=", log);
    }

    [Theory]
    [InlineData("none")]
    [InlineData("completed")]
    [InlineData("rolled_back")]
    public async Task RecoveryDoesNothingWithoutUnfinishedJournal(string stage)
    {
        using var h = new Harness();
        var oldWatchdog = Bytes("old watchdog");
        h.WriteOld("HubShell.Watchdog.exe", oldWatchdog);
        h.Service.Status = ServiceUpdateServiceStatus.Stopped;
        if (stage != "none")
        {
            var newWatchdog = Bytes("new watchdog");
            var (_, journal) = CreateInterrupted(h, oldWatchdog, newWatchdog,
                targetFileBytes: oldWatchdog, backupBytes: oldWatchdog);
            h.WriteJournalRaw(journal with { Stage = stage });
        }

        var result = await h.Worker.RecoverAsync(CancellationToken.None);

        Assert.Equal(ServiceUpdateOutcomes.Current, result);
        Assert.Equal(oldWatchdog, await File.ReadAllBytesAsync(h.TargetPath("HubShell.Watchdog.exe")));
        Assert.Equal(0, h.Service.StopCalls);
        Assert.Equal(0, h.Service.StartCalls);
        Assert.Empty(h.Logs);
        Assert.Null(h.ReadProgress());
        Assert.Null(h.ReadStartupResult());
    }

    [Fact]
    public async Task RecoveryRejectsJournalWithPathsOutsideProtectedDirectories()
    {
        using var h = new Harness();
        var oldWatchdog = Bytes("old watchdog");
        var newWatchdog = Bytes("new watchdog");
        var component = Component("watchdog", newWatchdog);
        var journal = new ServiceUpdateJournal(h.OperationId, Release, "startup", OldRelease,
            h.InstallDirectory, h.StagingDirectory,
            new[]
            {
                new ServiceUpdateComponentJournal(component, h.StagedPath("HubShell.Watchdog.exe"),
                    Path.Combine(h.Root, "outside", "HubShell.Watchdog.exe"), true,
                    Sha(oldWatchdog), oldWatchdog.Length, BackedUp: true, Replaced: false),
            },
            null, true, ServiceUpdateJournalStages.Verifying, null);
        await File.WriteAllTextAsync(h.Paths.JournalPath,
            JsonSerializer.Serialize(journal, RawJsonOptions));

        await Assert.ThrowsAsync<InvalidDataException>(() =>
            h.Worker.RecoverAsync(CancellationToken.None));

        Assert.Equal(0, h.Service.StopCalls);
        Assert.Equal(0, h.Service.StartCalls);
    }

    private static void WriteRawRequest(Harness h, Guid operationId, ServiceUpdateRequest request) =>
        WriteRawText(h, operationId, JsonSerializer.Serialize(request, RawJsonOptions));

    private static void WriteRawText(Harness h, Guid operationId, string text)
    {
        Directory.CreateDirectory(h.Paths.RequestsDirectory);
        File.WriteAllText(h.Paths.RequestPath(operationId), text);
    }

    private static void WriteReady(Harness h, string releaseId, ServiceUpdateReadyComponent[] components)
    {
        ServiceUpdateFiles.WriteReady(h.Paths, new ServiceUpdateReady(h.OperationId, releaseId, 4321,
            components, DateTimeOffset.UtcNow));
    }

    private static (ClientReleaseComponent Component, ServiceUpdateJournal Journal) CreateInterrupted(
        Harness h, byte[] oldBytes, byte[] newBytes, byte[]? targetFileBytes = null,
        byte[]? backupBytes = null, string stage = ServiceUpdateJournalStages.Verifying)
    {
        var component = Component("watchdog", newBytes);
        var stagedPath = h.StagedPath(component.FileName);
        File.WriteAllBytes(stagedPath, newBytes);
        backupBytes ??= oldBytes;
        var backupDirectory = h.Paths.BackupDirectory(h.OperationId);
        Directory.CreateDirectory(backupDirectory);
        var backupPath = h.Paths.BackupPath(h.OperationId, component.FileName);
        File.WriteAllBytes(backupPath, backupBytes);
        File.WriteAllBytes(h.TargetPath(component.FileName), targetFileBytes ?? newBytes);
        var request = new ServiceUpdateRequest(h.OperationId, Release, "startup", OldRelease,
            h.InstallDirectory, h.StagingDirectory, new[] { component }, null, true);
        ServiceUpdateFiles.WriteRequest(h.Paths, request);
        var journal = new ServiceUpdateJournal(h.OperationId, Release, "startup", OldRelease,
            h.InstallDirectory, h.StagingDirectory,
            new[]
            {
                new ServiceUpdateComponentJournal(component, stagedPath, backupPath, ExistedBefore: true,
                    Sha(oldBytes), oldBytes.Length, BackedUp: true, Replaced: true),
            },
            null, true, stage, null);
        return (component, journal);
    }

    private static byte[] Bytes(string text) => Encoding.UTF8.GetBytes(text);

    private static string Sha(byte[] bytes) =>
        Convert.ToHexString(SHA256.HashData(bytes)).ToLowerInvariant();

    private static ClientReleaseComponent Component(string name, byte[] bytes,
        int protocol = 1, int minPeer = 1, int maxPeer = 1)
    {
        var fileName = name == "gui" ? "HubShell.exe" : "HubShell.Watchdog.exe";
        return new ClientReleaseComponent(name, fileName, Sha(bytes), bytes.Length,
            protocol, minPeer, maxPeer);
    }

    private sealed class Harness : IDisposable
    {
        public Harness()
        {
            Directory.CreateDirectory(Root);
            Paths = new ServiceUpdatePaths(Path.Combine(Root, "worker"));
            Directory.CreateDirectory(Paths.WorkerDirectory);
            InstallDirectory = Path.Combine(Root, "install");
            Directory.CreateDirectory(InstallDirectory);
            StagingDirectory = Path.Combine(InstallDirectory, ".updates", OperationId.ToString("N"));
            Directory.CreateDirectory(StagingDirectory);
            Worker = new ServiceUpdateWorker(Paths, Service, Logs.Add)
            {
                ServiceTimeout = TimeSpan.FromMilliseconds(250),
                ConfirmationTimeout = TimeSpan.FromMilliseconds(150),
                PollInterval = TimeSpan.FromMilliseconds(10),
            };
        }

        public string Root { get; } = Path.Combine(Path.GetTempPath(),
            "hubshell-service-update-" + Guid.NewGuid().ToString("N"));
        public ServiceUpdatePaths Paths { get; }
        public string InstallDirectory { get; }
        public string StagingDirectory { get; }
        public Guid OperationId { get; } = Guid.NewGuid();
        public FakeService Service { get; } = new();
        public List<string> Logs { get; } = new();
        public List<string> ResultLogs => Logs.Where(line =>
            line.StartsWith("update_result ", StringComparison.Ordinal)).ToList();
        public ServiceUpdateWorker Worker { get; }

        public string TargetPath(string fileName) => Path.Combine(InstallDirectory, fileName);
        public string StagedPath(string fileName) => Path.Combine(StagingDirectory, fileName + ".new");
        public void WriteOld(string fileName, byte[] bytes) => File.WriteAllBytes(TargetPath(fileName), bytes);
        public ServiceUpdateRequest Request(ClientReleaseComponent[] components, string? source = "startup",
            string releaseId = Release, string? oldReleaseId = OldRelease,
            InstalledComponentsState? installed = null, bool closeClient = true)
        {
            var request = new ServiceUpdateRequest(OperationId, releaseId, source ?? "startup", oldReleaseId,
                InstallDirectory, StagingDirectory, components, installed, closeClient);
            ServiceUpdateFiles.WriteRequest(Paths, request);
            return request;
        }
        public ClientReleaseComponent Stage(string name, byte[] bytes,
            int protocol = 1, int minPeer = 1, int maxPeer = 1)
        {
            var component = Component(name, bytes, protocol, minPeer, maxPeer);
            File.WriteAllBytes(StagedPath(component.FileName), bytes);
            return component;
        }
        public void WriteReady(ServiceUpdateRequest request)
        {
            ServiceUpdateFiles.WriteReady(Paths, new ServiceUpdateReady(request.OperationId, request.ReleaseId,
                4321, request.Components.Select(component =>
                    new ServiceUpdateReadyComponent(component.Name, component.Sha256)).ToArray(),
                DateTimeOffset.UtcNow));
        }
        public ServiceUpdateJournal ReadJournal() => ServiceUpdateFiles.ReadJournal(Paths);
        public void WriteJournalRaw(ServiceUpdateJournal journal) =>
            ServiceUpdateFiles.WriteJournal(Paths, journal);
        public UpdateProgress? ReadProgress() => UpdateProgress.Read(InstallDirectory);
        public string? ReadStartupResult() => UpdateIpcProtocol.ReadStartupResult(InstallDirectory);
        public StartupUpdateDetail? ReadStartupDetail() => UpdateIpcProtocol.ReadStartupDetail(InstallDirectory);

        public void Dispose()
        {
            try
            {
                if (Directory.Exists(Root)) Directory.Delete(Root, recursive: true);
            }
            catch (Exception error) when (error is IOException or UnauthorizedAccessException)
            {
            }
        }
    }

    private sealed class FakeService : IServiceControl
    {
        public ServiceUpdateServiceStatus Status { get; set; } = ServiceUpdateServiceStatus.Running;
        public int StopCalls { get; private set; }
        public int StartCalls { get; private set; }
        public int FailStartCall { get; set; }
        public bool FailStop { get; set; }
        public bool StopStuck { get; set; }
        public bool StartStuck { get; set; }
        public Action? OnStart { get; set; }

        public Task<ServiceUpdateServiceStatus> GetStatusAsync(CancellationToken cancellationToken)
        {
            cancellationToken.ThrowIfCancellationRequested();
            return Task.FromResult(Status);
        }

        public Task StopAsync(CancellationToken cancellationToken)
        {
            cancellationToken.ThrowIfCancellationRequested();
            StopCalls++;
            if (FailStop) throw new InvalidOperationException("stop failed");
            if (Status == ServiceUpdateServiceStatus.Stopped) return Task.CompletedTask;
            if (!StopStuck) Status = ServiceUpdateServiceStatus.Stopped;
            return Task.CompletedTask;
        }

        public Task StartAsync(CancellationToken cancellationToken)
        {
            cancellationToken.ThrowIfCancellationRequested();
            StartCalls++;
            if (FailStartCall == StartCalls)
            {
                Status = ServiceUpdateServiceStatus.Stopped;
                throw new InvalidOperationException("start failed");
            }
            if (Status == ServiceUpdateServiceStatus.Running) return Task.CompletedTask;
            OnStart?.Invoke();
            if (!StartStuck) Status = ServiceUpdateServiceStatus.Running;
            return Task.CompletedTask;
        }
    }
}
