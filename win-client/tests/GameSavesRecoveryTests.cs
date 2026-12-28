using System.Text.Json.Nodes;
using GameClub.Client.Application;
using GameClub.Client.Application.Ports;
using GameClub.Client.Domain;
using GameClub.Client.Infrastructure;
using Xunit;

namespace GameClub.Client.Tests;

public sealed class GameSavesRecoveryTests : IDisposable
{
    private readonly string _root = Path.Combine(Path.GetTempPath(), "game-saves-recovery-" + Guid.NewGuid());
    private readonly string _local;
    private readonly string _share;
    private readonly string _pendingFile;

    public GameSavesRecoveryTests()
    {
        Directory.CreateDirectory(_root);
        _local = Path.Combine(_root, "local");
        _share = Path.Combine(_root, "share");
        _pendingFile = Path.Combine(_root, "game-saves-pending.json");
        Directory.CreateDirectory(_share);
    }

    public void Dispose() => Directory.Delete(_root, recursive: true);

    [Fact]
    public async Task CountdownRunsInParallelWithUploadAndRebootWaitsForBoth()
    {
        var clock = new VirtualGameSavesClock();
        var files = new ControllableGameSavesFileStore
        {
            OnCopy = (_, _) => clock.Advance(TimeSpan.FromSeconds(10)),
        };
        var power = new FakeGameSavesPowerController();
        var statuses = new List<GameSavesStatus>();
        var pending = new InMemoryPendingGameSavesStore();
        var coordinator = CreateCoordinator(files, clock, power, pending, statuses);
        Assert.True(await coordinator.EnterSessionAsync(Settings(), new GameSavesSession("client-1", false)));
        File.WriteAllText(Path.Combine(_local, "save.dat"), "progress");
        var start = clock.UtcNow;

        await coordinator.ExitSessionAsync(restartAfterSession: true);

        Assert.Equal(start + GameSavesCoordinator.RestartCountdown, clock.UtcNow);
        Assert.Equal(1, power.RestartNowCalls);
        Assert.Null(pending.Stored);
        Assert.Equal("progress", ReadFile(Path.Combine(Remote(), "save.dat")));
        Assert.Contains(statuses, s => s.State == GameSavesState.Uploading
            && s.CountdownSeconds == 30 && s.WaitingForSaves);
        Assert.Contains(statuses, s => s.CountdownSeconds == 20 && !s.WaitingForSaves);
        Assert.Contains(statuses, s => s.CountdownSeconds == 0 && !s.WaitingForSaves);
    }

    [Fact]
    public async Task FailedUploadWithoutDeadlineRetriesAfterFiveSeconds()
    {
        var clock = new VirtualGameSavesClock();
        var files = new ControllableGameSavesFileStore();
        var attempts = 0;
        var power = new FakeGameSavesPowerController();
        var statuses = new List<GameSavesStatus>();
        var pending = new InMemoryPendingGameSavesStore();
        var coordinator = CreateCoordinator(files, clock, power, pending, statuses);
        Assert.True(await coordinator.EnterSessionAsync(Settings(), new GameSavesSession("client-1", false)));
        File.WriteAllText(Path.Combine(_local, "save.dat"), "progress");
        files.FailOn = path => path == Remote() && ++attempts == 1;

        await coordinator.ExitSessionAsync(restartAfterSession: false);

        Assert.Equal(2, attempts);
        Assert.Contains(GameSavesCoordinator.UploadRetryDelay, clock.Delays);
        Assert.Contains(statuses, s => s.State == GameSavesState.WaitingForSaves && s.WaitingForSaves);
        Assert.Equal(GameSavesState.Uploaded, coordinator.Status.State);
        Assert.Equal(0, power.RestartNowCalls);
        Assert.Null(pending.Stored);
        Assert.Equal("progress", ReadFile(Path.Combine(Remote(), "save.dat")));
    }

    [Fact]
    public async Task MissingLocalFolderDuringUploadRetriesWithoutSkippedEmptyOrRestart()
    {
        var clock = new VirtualGameSavesClock { CancelAfterDelays = 40 };
        var power = new FakeGameSavesPowerController();
        var statuses = new List<GameSavesStatus>();
        var pending = new InMemoryPendingGameSavesStore();
        var files = new ControllableGameSavesFileStore
        {
            CopyOverride = (source, destination, _) =>
            {
                if (destination == Remote())
                {
                    // Источник исчез между проверкой и копированием и не восстанавливается.
                    Directory.Delete(_local, recursive: true);
                    throw new DirectoryNotFoundException($"Источник исчез: {source}");
                }
                return Task.CompletedTask;
            },
        };
        var coordinator = CreateCoordinator(files, clock, power, pending, statuses);
        Assert.True(await coordinator.EnterSessionAsync(Settings(), new GameSavesSession("client-1", false)));
        files.Copies.Clear();
        File.WriteAllText(Path.Combine(_local, "save.dat"), "progress");
        var start = clock.UtcNow;

        await Assert.ThrowsAsync<OperationCanceledException>(() => coordinator.ExitSessionAsync(restartAfterSession: true));

        Assert.Single(files.Copies);
        Assert.Contains(GameSavesCoordinator.UploadRetryDelay, clock.Delays);
        Assert.True(clock.UtcNow >= start + GameSavesCoordinator.RestartCountdown);
        Assert.DoesNotContain(statuses, s => s.State is GameSavesState.SkippedEmpty or GameSavesState.Uploaded);
        Assert.Equal(GameSavesState.WaitingForSaves, coordinator.Status.State);
        Assert.True(coordinator.Status.WaitingForSaves);
        Assert.Equal(0, power.RestartNowCalls);
        Assert.NotNull(pending.Stored);
        Assert.False(pending.Stored.UploadCompleted);
        Assert.False(pending.Stored.UploadSkipped);
        Assert.False(Directory.Exists(_local));
    }

    [Fact]
    public async Task LocalFolderDisappearingDuringInspectionWaitsWithoutSkippedEmptyOrRestart()
    {
        var clock = new VirtualGameSavesClock { CancelAfterDelays = 40 };
        var power = new FakeGameSavesPowerController();
        var statuses = new List<GameSavesStatus>();
        var pending = new InMemoryPendingGameSavesStore();
        var inspects = 0;
        var files = new ControllableGameSavesFileStore
        {
            InspectOverride = directory =>
            {
                if (directory == _local)
                {
                    inspects++;
                    // Источник исчезает в момент единственной проверки состояния.
                    if (Directory.Exists(_local))
                    {
                        Directory.Delete(_local, recursive: true);
                    }
                }
                return null;
            },
        };
        var coordinator = CreateCoordinator(files, clock, power, pending, statuses);
        Assert.True(await coordinator.EnterSessionAsync(Settings(), new GameSavesSession("client-1", false)));
        files.Copies.Clear();
        File.WriteAllText(Path.Combine(_local, "save.dat"), "progress");
        var start = clock.UtcNow;

        await Assert.ThrowsAsync<OperationCanceledException>(() => coordinator.ExitSessionAsync(restartAfterSession: true));

        Assert.True(inspects >= 1);
        Assert.Empty(files.Copies);
        Assert.Contains(GameSavesCoordinator.UploadRetryDelay, clock.Delays);
        Assert.True(clock.UtcNow >= start + GameSavesCoordinator.RestartCountdown);
        Assert.DoesNotContain(statuses, s => s.State is GameSavesState.SkippedEmpty or GameSavesState.Uploaded);
        Assert.Equal(GameSavesState.WaitingForSaves, coordinator.Status.State);
        Assert.True(coordinator.Status.WaitingForSaves);
        Assert.Equal(0, power.RestartNowCalls);
        Assert.NotNull(pending.Stored);
        Assert.False(pending.Stored.UploadCompleted);
        Assert.False(pending.Stored.UploadSkipped);
        Assert.False(Directory.Exists(_local));
    }

    [Fact]
    public async Task CancellationDuringSlowCopyStopsTickLoop()
    {
        using var cts = new CancellationTokenSource();
        var delayStarted = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        var delayGate = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        var copyGate = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        var clock = new VirtualGameSavesClock
        {
            DelayOverride = (_, token) =>
            {
                delayStarted.TrySetResult();
                return delayGate.Task.WaitAsync(token);
            },
        };
        var files = new ControllableGameSavesFileStore
        {
            CopyOverride = (_, destination, token) => destination == Remote()
                ? copyGate.Task.WaitAsync(token)
                : Task.CompletedTask,
        };
        var power = new FakeGameSavesPowerController();
        var statuses = new List<GameSavesStatus>();
        var coordinator = CreateCoordinator(files, clock, power, statuses: statuses);
        Assert.True(await coordinator.EnterSessionAsync(Settings(), new GameSavesSession("client-1", false)));
        File.WriteAllText(Path.Combine(_local, "save.dat"), "progress");

        var exit = coordinator.ExitSessionAsync(restartAfterSession: true, cts.Token);

        Assert.Same(delayStarted.Task, await Task.WhenAny(delayStarted.Task, exit));
        Assert.False(exit.IsCompleted);
        var statusesBeforeCancel = statuses.Count;
        Assert.Contains(statuses, s => s.State == GameSavesState.Uploading && s.WaitingForSaves);

        cts.Cancel();

        await Assert.ThrowsAnyAsync<OperationCanceledException>(() => exit);
        await Task.Yield();
        Assert.Equal(statusesBeforeCancel, statuses.Count);
        Assert.Equal(0, power.RestartNowCalls);
        Assert.False(copyGate.Task.IsCompleted);
    }

    [Fact]
    public async Task CountdownTicksWhileCopyBlocksSynchronouslyOnWorkerThread()
    {
        using var blocker = new ManualResetEventSlim(false);
        var clock = new VirtualGameSavesClock();
        var realStore = new SystemGameSavesFileStore();
        var files = new ControllableGameSavesFileStore
        {
            CopyOverride = (source, destination, token) => Task.Run(() =>
            {
                if (destination == Remote())
                {
                    blocker.Wait();
                }
                return realStore.CopyAsync(source, destination, token);
            }, token),
        };
        var power = new FakeGameSavesPowerController();
        var statuses = new List<GameSavesStatus>();
        var coordinator = CreateCoordinator(files, clock, power, statuses: statuses);
        Assert.True(await coordinator.EnterSessionAsync(Settings(), new GameSavesSession("client-1", false)));
        File.WriteAllText(Path.Combine(_local, "save.dat"), "progress");
        var start = clock.UtcNow;

        var exit = coordinator.ExitSessionAsync(restartAfterSession: true);

        Assert.False(exit.IsCompleted);
        Assert.Equal(start + GameSavesCoordinator.RestartCountdown, clock.UtcNow);
        Assert.Equal(0, power.RestartNowCalls);
        Assert.Contains(statuses, s => s.State == GameSavesState.WaitingForSaves
            && s.CountdownSeconds == 0 && s.WaitingForSaves);

        blocker.Set();

        await exit;
        Assert.Equal(1, power.RestartNowCalls);
        Assert.Equal("progress", ReadFile(Path.Combine(Remote(), "save.dat")));
    }

    [Fact]
    public async Task CountdownHoldsWhenUploadFailsAndResumesOnSuccess()
    {
        var clock = new VirtualGameSavesClock();
        var files = new ControllableGameSavesFileStore();
        var attempts = 0;
        var remote = Remote();
        var power = new FakeGameSavesPowerController();
        var statuses = new List<GameSavesStatus>();
        var coordinator = CreateCoordinator(files, clock, power, new InMemoryPendingGameSavesStore(), statuses);
        Assert.True(await coordinator.EnterSessionAsync(Settings(), new GameSavesSession("client-1", false)));
        File.WriteAllText(Path.Combine(_local, "save.dat"), "progress");
        files.FailOn = path => path == remote && ++attempts <= 7;
        var start = clock.UtcNow;

        await coordinator.ExitSessionAsync(restartAfterSession: true);

        Assert.Equal(8, attempts);
        Assert.Equal(start + GameSavesCoordinator.RestartCountdown + GameSavesCoordinator.UploadRetryDelay,
            clock.UtcNow);
        Assert.Equal(1, power.RestartNowCalls);
        Assert.Equal("progress", ReadFile(Path.Combine(Remote(), "save.dat")));
        Assert.Contains(statuses, s => s.State == GameSavesState.WaitingForSaves
            && s.CountdownSeconds == 0 && s.WaitingForSaves);
        Assert.Contains(statuses, s => s.State == GameSavesState.Uploaded && !s.WaitingForSaves);
    }

    [Fact]
    public async Task UploadOutlivingCountdownTicksDownAndRebootsWhenCopyFinishes()
    {
        var gate = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        var clock = new VirtualGameSavesClock();
        var files = new ControllableGameSavesFileStore
        {
            CopyOverride = async (_, destination, _) =>
            {
                if (destination == Remote())
                {
                    await gate.Task;
                }
            },
        };
        var pending = new InMemoryPendingGameSavesStore();
        var power = new FakeGameSavesPowerController();
        var statuses = new List<GameSavesStatus>();
        var coordinator = CreateCoordinator(files, clock, power, pending, statuses);
        Assert.True(await coordinator.EnterSessionAsync(Settings(), new GameSavesSession("client-1", false)));
        files.Copies.Clear();
        File.WriteAllText(Path.Combine(_local, "save.dat"), "progress");
        var start = clock.UtcNow;

        var exit = coordinator.ExitSessionAsync(restartAfterSession: true);

        Assert.False(exit.IsCompleted);
        Assert.Equal(start + GameSavesCoordinator.RestartCountdown, clock.UtcNow);
        Assert.Equal(0, power.RestartNowCalls);
        Assert.False(pending.Stored?.UploadCompleted ?? false);
        Assert.Contains(statuses, s => s.State == GameSavesState.Uploading
            && s.CountdownSeconds == 30 && s.WaitingForSaves);
        Assert.Contains(statuses, s => s.State == GameSavesState.Uploading
            && s.CountdownSeconds == 15 && s.WaitingForSaves);
        Assert.Contains(statuses, s => s.State == GameSavesState.WaitingForSaves
            && s.CountdownSeconds == 0 && s.WaitingForSaves);
        Assert.Single(statuses, s => s.State == GameSavesState.WaitingForSaves && s.CountdownSeconds == 0);

        gate.SetResult();

        await exit;
        Assert.Equal(1, power.RestartNowCalls);
        Assert.Null(pending.Stored);
        Assert.Single(files.Copies);
        Assert.Contains(statuses, s => s.State == GameSavesState.Uploaded && !s.WaitingForSaves);
    }

    [Fact]
    public async Task CancellationAfterDeadlineStopsWaitingForBlockedUploadAndKeepsPendingFile()
    {
        using var cts = new CancellationTokenSource();
        var copyStarted = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        var copyGate = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        var deadlineReached = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        var clock = new VirtualGameSavesClock();
        var files = new ControllableGameSavesFileStore
        {
            CopyOverride = async (_, destination, _) =>
            {
                if (destination == Remote())
                {
                    copyStarted.TrySetResult();
                    await copyGate.Task;
                }
            },
        };
        var pending = new JsonPendingGameSavesStore(_pendingFile);
        var power = new FakeGameSavesPowerController();
        var statuses = new List<GameSavesStatus>();
        var coordinator = new GameSavesCoordinator(files, new FakeGameProcessController(), pending,
            clock, power, _share, status =>
            {
                statuses.Add(status);
                if (status.State == GameSavesState.WaitingForSaves && status.CountdownSeconds == 0)
                {
                    deadlineReached.TrySetResult();
                }
            });
        Assert.True(await coordinator.EnterSessionAsync(Settings(), new GameSavesSession("client-1", false)));
        File.WriteAllText(Path.Combine(_local, "save.dat"), "progress");

        var exit = coordinator.ExitSessionAsync(restartAfterSession: true, cts.Token);

        Assert.Same(copyStarted.Task, await Task.WhenAny(copyStarted.Task, Task.Delay(TimeSpan.FromSeconds(5))));
        Assert.Same(deadlineReached.Task, await Task.WhenAny(deadlineReached.Task, Task.Delay(TimeSpan.FromSeconds(5))));
        Assert.False(exit.IsCompleted);
        Assert.Equal(0, power.RestartNowCalls);

        cts.Cancel();

        Assert.Same(exit, await Task.WhenAny(exit, Task.Delay(TimeSpan.FromSeconds(5))));
        await Assert.ThrowsAnyAsync<OperationCanceledException>(() => exit);
        Assert.Equal(0, power.RestartNowCalls);
        Assert.True(File.Exists(_pendingFile));
        Assert.False(copyGate.Task.IsCompleted);
    }

    [Fact]
    public async Task CompletedUploadSurvivesClientRestartWithoutRecopyAndKeepsRemainingCountdown()
    {
        var clock = new VirtualGameSavesClock();
        var files = new ControllableGameSavesFileStore
        {
            OnCopy = (_, _) => clock.Advance(TimeSpan.FromSeconds(10)),
        };
        var pendingStore = new JsonPendingGameSavesStore(_pendingFile);
        var firstPower = new FakeGameSavesPowerController();
        var first = CreateCoordinator(files, clock, firstPower, pendingStore);
        Assert.True(await first.EnterSessionAsync(Settings(), new GameSavesSession("client-1", false)));
        File.WriteAllText(Path.Combine(_local, "save.dat"), "progress");
        clock.CancelAfterDelays = 5;

        await Assert.ThrowsAsync<OperationCanceledException>(() => first.ExitSessionAsync(restartAfterSession: true));

        Assert.Equal(0, firstPower.RestartNowCalls);
        var saved = await pendingStore.LoadAsync();
        Assert.NotNull(saved);
        Assert.True(saved.UploadCompleted);
        Assert.False(saved.UploadSkipped);

        clock.CancelAfterDelays = null;
        files.Copies.Clear();
        var secondPower = new FakeGameSavesPowerController();
        var statuses = new List<GameSavesStatus>();
        var restarted = CreateCoordinator(files, clock, secondPower, pendingStore, statuses);
        var resumedAt = clock.UtcNow;

        Assert.True(await restarted.ResumePendingAsync());

        var expectedRemaining = (int)(saved.RestartDeadline!.Value - resumedAt).TotalSeconds;
        Assert.Equal(15, expectedRemaining);
        Assert.Equal(resumedAt + TimeSpan.FromSeconds(expectedRemaining), clock.UtcNow);
        Assert.Empty(files.Copies);
        Assert.Equal(1, secondPower.RestartNowCalls);
        Assert.False(File.Exists(_pendingFile));
        Assert.Contains(statuses, s => s.CountdownSeconds == expectedRemaining && !s.WaitingForSaves);
        Assert.Contains(statuses, s => s.CountdownSeconds == 0);
    }

    [Fact]
    public async Task PendingTaskSurvivesClientRestartAndRestoresCountdownFromDeadline()
    {
        var pendingStore = new JsonPendingGameSavesStore(_pendingFile);
        var clock = new VirtualGameSavesClock();
        var files = new ControllableGameSavesFileStore();
        files.FailOn = _ => true;
        clock.CancelAfterDelays = 3;
        var firstPower = new FakeGameSavesPowerController();
        var first = CreateCoordinator(files, clock, firstPower, pendingStore);
        Assert.True(await first.EnterSessionAsync(Settings(), new GameSavesSession("client-1", false)));
        File.WriteAllText(Path.Combine(_local, "save.dat"), "progress");

        await Assert.ThrowsAsync<OperationCanceledException>(() => first.ExitSessionAsync(restartAfterSession: true));
        Assert.True(File.Exists(_pendingFile));
        Assert.Equal(0, firstPower.RestartNowCalls);

        files.FailOn = null;
        clock.CancelAfterDelays = null;
        var secondPower = new FakeGameSavesPowerController();
        var statuses = new List<GameSavesStatus>();
        var restarted = CreateCoordinator(files, clock, secondPower, pendingStore, statuses);
        var resumedAt = clock.UtcNow;

        Assert.True(await restarted.ResumePendingAsync());

        Assert.Equal(resumedAt + TimeSpan.FromSeconds(27), clock.UtcNow);
        Assert.Equal(1, secondPower.RestartNowCalls);
        Assert.False(File.Exists(_pendingFile));
        Assert.Equal("progress", ReadFile(Path.Combine(Remote(), "save.dat")));
        Assert.Contains(statuses, s => s.CountdownSeconds == 27 && !s.WaitingForSaves);
        Assert.Contains(statuses, s => s.CountdownSeconds == 0);
    }

    [Fact]
    public async Task EnterWaitsForPendingSessionUploadBeforeClearingLocalFolder()
    {
        var uploadStarted = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        var releaseUpload = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        var realStore = new SystemGameSavesFileStore();
        var files = new ControllableGameSavesFileStore
        {
            CopyOverride = async (source, destination, _) =>
            {
                if (destination == Remote("client-1"))
                {
                    uploadStarted.SetResult();
                    await releaseUpload.Task;
                }
                await realStore.CopyAsync(source, destination);
            },
        };
        var pending = new InMemoryPendingGameSavesStore();
        var statuses = new List<GameSavesStatus>();
        var coordinator = CreateCoordinator(files, pending: pending, statuses: statuses);
        Assert.True(await coordinator.EnterSessionAsync(Settings(), new GameSavesSession("client-1", false)));
        files.Copies.Clear();
        File.WriteAllText(Path.Combine(_local, "save.dat"), "progress-A");
        var remoteB = Remote("client-2");
        Directory.CreateDirectory(remoteB);
        File.WriteAllText(Path.Combine(remoteB, "save-B.dat"), "server-B");

        var exitA = coordinator.ExitSessionAsync(restartAfterSession: false);
        Assert.Same(uploadStarted.Task, await Task.WhenAny(uploadStarted.Task, Task.Delay(TimeSpan.FromSeconds(5))));

        var enterB = coordinator.EnterSessionAsync(Settings(), new GameSavesSession("client-2", false));

        Assert.False(enterB.IsCompleted);
        Assert.Equal("progress-A", ReadFile(Path.Combine(_local, "save.dat")));
        Assert.False(File.Exists(Path.Combine(Remote("client-1"), "save.dat")));
        Assert.Single(files.Copies);
        Assert.Contains(statuses, s => s.State == GameSavesState.Uploading && s.WaitingForSaves);

        releaseUpload.SetResult();

        await exitA;
        Assert.True(await enterB);
        Assert.Equal("progress-A", ReadFile(Path.Combine(Remote("client-1"), "save.dat")));
        Assert.False(File.Exists(Path.Combine(_local, "save.dat")));
        Assert.Equal("server-B", ReadFile(Path.Combine(_local, "save-B.dat")));
        Assert.Null(pending.Stored);
    }

    [Fact]
    public async Task EnterWaitsForPendingUploadDuringResumeAfterRestart()
    {
        var pendingStore = new JsonPendingGameSavesStore(_pendingFile);
        var clock = new VirtualGameSavesClock();
        var setupFiles = new ControllableGameSavesFileStore { FailOn = _ => true };
        clock.CancelAfterDelays = 3;
        var first = CreateCoordinator(setupFiles, clock, pending: pendingStore);
        Assert.True(await first.EnterSessionAsync(Settings(), new GameSavesSession("client-1", false)));
        File.WriteAllText(Path.Combine(_local, "save.dat"), "progress-A");
        await Assert.ThrowsAsync<OperationCanceledException>(() => first.ExitSessionAsync(restartAfterSession: true));
        Assert.True(File.Exists(_pendingFile));

        var uploadStarted = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        var releaseUpload = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        var realStore = new SystemGameSavesFileStore();
        var files = new ControllableGameSavesFileStore
        {
            CopyOverride = async (source, destination, _) =>
            {
                if (destination == Remote("client-1"))
                {
                    uploadStarted.SetResult();
                    await releaseUpload.Task;
                }
                await realStore.CopyAsync(source, destination);
            },
        };
        clock.CancelAfterDelays = null;
        var power = new FakeGameSavesPowerController();
        var statuses = new List<GameSavesStatus>();
        var restarted = CreateCoordinator(files, clock, power, pendingStore, statuses);
        var remoteB = Remote("client-2");
        Directory.CreateDirectory(remoteB);
        File.WriteAllText(Path.Combine(remoteB, "save-B.dat"), "server-B");

        var resume = restarted.ResumePendingAsync();
        Assert.Same(uploadStarted.Task, await Task.WhenAny(uploadStarted.Task, Task.Delay(TimeSpan.FromSeconds(5))));

        var enterB = restarted.EnterSessionAsync(Settings(), new GameSavesSession("client-2", false));

        Assert.False(enterB.IsCompleted);
        Assert.Equal("progress-A", ReadFile(Path.Combine(_local, "save.dat")));
        Assert.False(File.Exists(Path.Combine(Remote("client-1"), "save.dat")));
        Assert.Single(files.Copies);

        releaseUpload.SetResult();

        await resume;
        Assert.True(await enterB);
        Assert.Equal("progress-A", ReadFile(Path.Combine(Remote("client-1"), "save.dat")));
        Assert.False(File.Exists(Path.Combine(_local, "save.dat")));
        Assert.Equal("server-B", ReadFile(Path.Combine(_local, "save-B.dat")));
        Assert.False(File.Exists(_pendingFile));
        Assert.Equal(1, power.RestartNowCalls);
    }

    [Fact]
    public async Task CorruptPendingFileIsRemovedAndDoesNotBlockStartup()
    {
        await File.WriteAllTextAsync(_pendingFile, "{broken");
        var power = new FakeGameSavesPowerController();
        var coordinator = CreateCoordinator(power: power, pending: new JsonPendingGameSavesStore(_pendingFile));

        Assert.False(await coordinator.ResumePendingAsync());

        Assert.False(File.Exists(_pendingFile));
        Assert.Equal(0, power.RestartNowCalls);
    }

    [Fact]
    public async Task WithoutRestartPolicyUploadCompletesWithoutReboot()
    {
        var clock = new VirtualGameSavesClock();
        var power = new FakeGameSavesPowerController();
        var pending = new InMemoryPendingGameSavesStore();
        var coordinator = CreateCoordinator(clock: clock, power: power, pending: pending);
        Assert.True(await coordinator.EnterSessionAsync(Settings(), new GameSavesSession("client-1", false)));
        File.WriteAllText(Path.Combine(_local, "save.dat"), "progress");

        await coordinator.ExitSessionAsync(restartAfterSession: false);

        Assert.Equal(0, power.RestartNowCalls);
        Assert.Empty(clock.Delays);
        Assert.Null(pending.Stored);
        Assert.Equal("progress", ReadFile(Path.Combine(Remote(), "save.dat")));
    }

    [Fact]
    public async Task EmptyLocalFolderKeepsSkippedEmptyThroughCountdownAndReboot()
    {
        var clock = new VirtualGameSavesClock();
        var files = new ControllableGameSavesFileStore();
        var power = new FakeGameSavesPowerController();
        var statuses = new List<GameSavesStatus>();
        var coordinator = CreateCoordinator(files, clock, power, new InMemoryPendingGameSavesStore(), statuses);
        Assert.True(await coordinator.EnterSessionAsync(Settings(), new GameSavesSession("client-1", false)));
        files.Copies.Clear();
        Directory.CreateDirectory(Remote());
        File.WriteAllText(Path.Combine(Remote(), "existing.bin"), "server");
        var start = clock.UtcNow;

        await coordinator.ExitSessionAsync(restartAfterSession: true);

        Assert.Equal(start + GameSavesCoordinator.RestartCountdown, clock.UtcNow);
        Assert.Equal(1, power.RestartNowCalls);
        Assert.Empty(files.Copies);
        Assert.Equal(GameSavesState.SkippedEmpty, coordinator.Status.State);
        Assert.DoesNotContain(statuses, s => s.State == GameSavesState.Uploaded);
        Assert.Contains(statuses, s => s.State == GameSavesState.SkippedEmpty && s.CountdownSeconds > 0);
    }

    [Fact]
    public async Task GuestIsNotUploadedButRestartPolicyStillApplies()
    {
        var clock = new VirtualGameSavesClock();
        var files = new ControllableGameSavesFileStore();
        var pending = new InMemoryPendingGameSavesStore();
        var power = new FakeGameSavesPowerController();
        var coordinator = CreateCoordinator(files, clock, power, pending);
        Assert.True(await coordinator.EnterSessionAsync(Settings(), new GameSavesSession(null, true)));
        File.WriteAllText(Path.Combine(_local, "guest.bin"), "guest");

        var start = clock.UtcNow;
        await coordinator.ExitSessionAsync(restartAfterSession: true);

        Assert.Empty(files.Copies);
        Assert.Null(pending.Stored);
        Assert.Equal(1, power.RestartNowCalls);
        Assert.Equal(start + GameSavesCoordinator.RestartCountdown, clock.UtcNow);
    }

    [Fact]
    public async Task FileStoreCreatesClearsAndCopiesTreeWithOverwrite()
    {
        var store = new SystemGameSavesFileStore();
        Directory.CreateDirectory(Path.Combine(_local, "nested"));
        File.WriteAllText(Path.Combine(_local, "nested", "stale.bin"), "old");
        File.WriteAllText(Path.Combine(_local, "save.dat"), "old");
        await store.CreateOrClearAsync(_local);
        Assert.True(await store.DirectoryExistsAsync(_local));
        Assert.False(await store.HasEntriesAsync(_local));
        Assert.Equal(GameSavesDirectoryState.Empty, await store.InspectAsync(_local));
        File.WriteAllText(Path.Combine(_local, "save.dat"), "local");
        Assert.Equal(GameSavesDirectoryState.HasEntries, await store.InspectAsync(_local));

        var remote = Remote();
        Directory.CreateDirectory(Path.Combine(remote, "nested"));
        File.WriteAllText(Path.Combine(remote, "save.dat"), "remote");
        File.WriteAllText(Path.Combine(remote, "nested", "profile.bin"), "profile");
        await store.CopyAsync(remote, _local);
        Assert.Equal("remote", ReadFile(Path.Combine(_local, "save.dat")));
        Assert.Equal("profile", ReadFile(Path.Combine(_local, "nested", "profile.bin")));

        File.WriteAllText(Path.Combine(_local, "save.dat"), "new");
        await store.CopyAsync(_local, remote);
        Assert.Equal("new", ReadFile(Path.Combine(remote, "save.dat")));
        Assert.False(await store.HasEntriesAsync(Path.Combine(_share, "missing")));
        Assert.Equal(GameSavesDirectoryState.Missing, await store.InspectAsync(Path.Combine(_share, "missing")));
        Directory.Delete(_local, recursive: true);
        Assert.Equal(GameSavesDirectoryState.Missing, await store.InspectAsync(_local));
    }

    [Fact]
    public async Task RestartDuringActiveSessionRestoresSnapshotWithoutReclearingOrRecopying()
    {
        var store = new JsonPendingGameSavesStore(Path.Combine(_root, "restart", "game-saves-pending.json"));
        var firstFiles = new ControllableGameSavesFileStore();
        var first = CreateCoordinator(firstFiles, pending: store);
        Assert.True(await first.EnterSessionAsync(Settings(), new GameSavesSession("client-1", false)));
        File.WriteAllText(Path.Combine(_local, "save.dat"), "progress");
        firstFiles.Copies.Clear();

        var restartFiles = new ControllableGameSavesFileStore();
        var restarted = CreateCoordinator(restartFiles, pending: store);
        var heartbeatSettings = new GameSavesSettingsSnapshot(true, "OTHER", _local, ["OTHER.exe"], 2);

        Assert.True(await restarted.RestoreActiveSessionAsync(new GameSavesSession("client-1", false)));

        Assert.Equal(1, restarted.ActiveSettings!.Revision);
        Assert.NotEqual(heartbeatSettings, restarted.ActiveSettings);
        Assert.Equal(new GameSavesSession("client-1", false), restarted.ActiveSession);
        Assert.Equal("progress", ReadFile(Path.Combine(_local, "save.dat")));
        Assert.Empty(restartFiles.Copies);
        Assert.Equal(0, restartFiles.ClearCalls);

        await restarted.ExitSessionAsync(restartAfterSession: false);

        Assert.Equal("progress", ReadFile(Path.Combine(Remote("client-1"), "save.dat")));
        Assert.False(File.Exists(Path.Combine(_share, "OTHER", "client-1", "save.dat")));
        Assert.Null(await store.LoadActiveAsync());
    }

    [Fact]
    public async Task RestoreRejectsAndClearsMismatchedOrDisabledActiveSnapshot()
    {
        var store = new InMemoryPendingGameSavesStore();
        var first = CreateCoordinator(pending: store);
        Assert.True(await first.EnterSessionAsync(Settings(), new GameSavesSession("client-1", false)));
        Assert.NotNull(await store.LoadActiveAsync());

        var restarted = CreateCoordinator(pending: store);
        Assert.False(await restarted.RestoreActiveSessionAsync(new GameSavesSession("client-2", false)));
        Assert.Null(await store.LoadActiveAsync());
        Assert.Null(restarted.ActiveSettings);
        Assert.Null(restarted.ActiveSession);
        await restarted.ExitSessionAsync(restartAfterSession: false);
        Assert.Null(await store.LoadActiveAsync());

        await store.SaveActiveAsync(new GameSavesActiveSession(Settings() with { Enabled = false }, "client-1", false));
        Assert.False(await restarted.RestoreActiveSessionAsync(new GameSavesSession("client-1", false)));
        Assert.Null(await store.LoadActiveAsync());
        Assert.Null(restarted.ActiveSettings);
        await restarted.ExitSessionAsync(restartAfterSession: false);
        Assert.Null(await store.LoadActiveAsync());

        await store.SaveActiveAsync(new GameSavesActiveSession(Settings(), "client-1", false));
        Assert.False(await restarted.RestoreActiveSessionAsync(new GameSavesSession(null, true)));
        Assert.Null(await store.LoadActiveAsync());
        await restarted.ExitSessionAsync(restartAfterSession: false);
        Assert.Null(await store.LoadActiveAsync());
    }

    [Fact]
    public async Task PendingJsonStoreRoundTripsAndDeploymentSettingsReadShareRoot()
    {
        var store = new JsonPendingGameSavesStore(_pendingFile);
        var settings = Settings();
        var deadline = DateTimeOffset.Parse("2026-12-28T10:00:30Z");
        var pending = new GameSavesPendingUpload(settings, "client-1", deadline, _share, true, true);
        await store.SaveAsync(pending);
        var loaded = await store.LoadAsync();
        Assert.NotNull(loaded);
        Assert.Equal(pending.ClientId, loaded.ClientId);
        Assert.Equal(pending.RestartDeadline, loaded.RestartDeadline);
        Assert.Equal(pending.ShareRoot, loaded.ShareRoot);
        Assert.True(loaded.UploadCompleted);
        Assert.True(loaded.UploadSkipped);
        Assert.Equal(settings, loaded.Settings with { ProcessNames = settings.ProcessNames });

        var legacy = JsonNode.Parse(await File.ReadAllTextAsync(_pendingFile))!.AsObject();
        legacy.Remove("UploadCompleted");
        legacy.Remove("UploadSkipped");
        await File.WriteAllTextAsync(_pendingFile, legacy.ToJsonString());
        var loadedLegacy = await store.LoadAsync();
        Assert.False(loadedLegacy!.UploadCompleted);
        Assert.False(loadedLegacy.UploadSkipped);

        await store.ClearAsync();
        Assert.Null(await store.LoadAsync());

        var activePath = Path.Combine(_root, "game-saves-active.json");
        var active = new GameSavesActiveSession(settings, "client-1", false);
        await store.SaveActiveAsync(active);
        var loadedActive = await store.LoadActiveAsync();
        Assert.NotNull(loadedActive);
        Assert.Equal(settings, loadedActive.Settings with { ProcessNames = settings.ProcessNames });
        Assert.Equal("client-1", loadedActive.ClientId);
        Assert.False(loadedActive.IsGuest);
        Assert.False(File.Exists(activePath + ".tmp"));
        await File.WriteAllTextAsync(activePath, "{broken");
        Assert.Null(await store.LoadActiveAsync());
        await store.ClearActiveAsync();

        Assert.EndsWith(Path.Combine("HubShell", "game-saves-pending.json"),
            JsonPendingGameSavesStore.DefaultPath.Replace('\\', Path.DirectorySeparatorChar));
        var ini = Path.Combine(_root, "server.ini");
        await File.WriteAllTextAsync(ini, "ServerAddress=http://192.168.1.10:8100\nGameSavesShare=\\\\nas\\custom-saves\n");
        Assert.Equal(@"\\nas\custom-saves", DeploymentSettings.LoadConfiguration(ini)["GameSavesShare"]);
    }

    private GameSavesCoordinator CreateCoordinator(
        ControllableGameSavesFileStore? files = null,
        VirtualGameSavesClock? clock = null,
        FakeGameSavesPowerController? power = null,
        IPendingGameSavesStore? pending = null,
        List<GameSavesStatus>? statuses = null) =>
        new(files ?? new ControllableGameSavesFileStore(),
            new FakeGameProcessController(),
            pending ?? new InMemoryPendingGameSavesStore(),
            clock ?? new VirtualGameSavesClock(),
            power ?? new FakeGameSavesPowerController(),
            _share,
            statuses is null ? null : statuses.Add);

    private GameSavesSettingsSnapshot Settings() => new(true, "GTA6", _local, ["GTA6.exe"], 1);

    private string Remote(string clientId = "client-1") =>
        GameSavesPaths.BuildRemotePath(_share, "GTA6", clientId);

    private static string ReadFile(string path) => File.ReadAllText(path);
}
