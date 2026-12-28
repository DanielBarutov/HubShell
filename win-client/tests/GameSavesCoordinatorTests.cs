using GameClub.Client.Application;
using GameClub.Client.Domain;
using Xunit;

namespace GameClub.Client.Tests;

public sealed class GameSavesCoordinatorTests : IDisposable
{
    private readonly string _root = Path.Combine(Path.GetTempPath(), "game-saves-tests-" + Guid.NewGuid());
    private readonly string _local;
    private readonly string _share;

    public GameSavesCoordinatorTests()
    {
        Directory.CreateDirectory(_root);
        _local = Path.Combine(_root, "local");
        _share = Path.Combine(_root, "share");
        Directory.CreateDirectory(_share);
    }

    public void Dispose() => Directory.Delete(_root, recursive: true);

    [Fact]
    public async Task EnterClearsLocalFolderAndRestoresAccountSavesWithOverwrite()
    {
        var remote = GameSavesPaths.BuildRemotePath(_share, "GTA6", "client-1");
        WriteFile(Path.Combine(_local, "old-player.bin"), "stale");
        WriteFile(Path.Combine(_local, "save.dat"), "stale");
        WriteFile(Path.Combine(remote, "save.dat"), "fresh");
        WriteFile(Path.Combine(remote, "nested", "profile.bin"), "profile");

        var coordinator = CreateCoordinator();
        Assert.True(await coordinator.EnterSessionAsync(Settings(), new GameSavesSession("client-1", false)));

        Assert.False(File.Exists(Path.Combine(_local, "old-player.bin")));
        Assert.Equal("fresh", ReadFile(Path.Combine(_local, "save.dat")));
        Assert.Equal("profile", ReadFile(Path.Combine(_local, "nested", "profile.bin")));
        Assert.Equal(GameSavesState.Idle, coordinator.Status.State);
    }

    [Fact]
    public async Task EnterLeavesLocalEmptyWhenClientFolderAbsentOnShare()
    {
        var coordinator = CreateCoordinator();
        WriteFile(Path.Combine(_local, "previous.bin"), "stale");

        Assert.True(await coordinator.EnterSessionAsync(Settings(), new GameSavesSession("new-client", false)));

        Assert.Empty(Directory.EnumerateFileSystemEntries(_local));
        Assert.Equal(GameSavesState.Idle, coordinator.Status.State);
        Assert.Contains("шаре", coordinator.Status.Message);
    }

    [Fact]
    public async Task EnterDoesNotBlockWhenSmbUnavailable()
    {
        var files = new ControllableGameSavesFileStore { FailOn = path => path.StartsWith(_share) };
        var coordinator = CreateCoordinator(files: files);

        Assert.True(await coordinator.EnterSessionAsync(Settings(), new GameSavesSession("client-1", false)));

        Assert.Equal(GameSavesState.SavesNotLoaded, coordinator.Status.State);
        Assert.Contains("Сохранения не загружены", coordinator.Status.Message);
        Assert.Empty(Directory.EnumerateFileSystemEntries(_local));
    }

    [Fact]
    public async Task EnterBlocksSessionWhenClearLeavesFilesAndThrows()
    {
        var files = new ControllableGameSavesFileStore
        {
            FailOnClear = directory =>
            {
                WriteFile(Path.Combine(directory, "locked.bin"), "locked");
                return true;
            },
        };
        var coordinator = CreateCoordinator(files: files);

        Assert.False(await coordinator.EnterSessionAsync(Settings(), new GameSavesSession("client-1", false)));

        Assert.Equal(2, files.ClearCalls);
        Assert.Equal(GameSavesState.Error, coordinator.Status.State);
        Assert.Contains("Не удалось очистить папку сохранений", coordinator.Status.Message);
    }

    [Fact]
    public async Task EnterClearsPartiallyCopiedFilesWhenSmbFails()
    {
        var files = new ControllableGameSavesFileStore
        {
            FailOn = _ => true,
            OnCopy = (_, destination) => WriteFile(Path.Combine(destination, "partial.dat"), "partial"),
        };
        var coordinator = CreateCoordinator(files: files);

        Assert.True(await coordinator.EnterSessionAsync(Settings(), new GameSavesSession("client-1", false)));

        Assert.Equal(2, files.ClearCalls);
        Assert.Empty(Directory.EnumerateFileSystemEntries(_local));
        Assert.Equal(GameSavesState.SavesNotLoaded, coordinator.Status.State);
    }

    [Fact]
    public async Task ExitTerminatesProcessesWaitsForDisappearanceAndUploads()
    {
        var processes = new FakeGameProcessController("GTA6.exe") { TicksUntilExit = 2 };
        var clock = new VirtualGameSavesClock();
        var coordinator = CreateCoordinator(processes: processes, clock: clock);
        Assert.True(await coordinator.EnterSessionAsync(Settings(), new GameSavesSession("client-1", false)));
        WriteFile(Path.Combine(_local, "save.dat"), "progress");

        await coordinator.ExitSessionAsync(restartAfterSession: false);

        Assert.Equal(["GTA6.exe"], processes.Terminated);
        Assert.Equal(2, clock.Delays.Count(d => d == TimeSpan.FromSeconds(1)));
        var remote = GameSavesPaths.BuildRemotePath(_share, "GTA6", "client-1");
        Assert.Equal("progress", ReadFile(Path.Combine(remote, "save.dat")));
    }

    [Fact]
    public async Task ExitSkipsMissingProcess()
    {
        var processes = new FakeGameProcessController("GTA6.exe");
        var coordinator = CreateCoordinator(processes: processes);
        Assert.True(await coordinator.EnterSessionAsync(Settings(processes: ["GTA6.exe", "vodka-launcher.exe"]),
            new GameSavesSession("client-1", false)));
        WriteFile(Path.Combine(_local, "save.dat"), "progress");

        await coordinator.ExitSessionAsync(restartAfterSession: false);

        Assert.Equal(["GTA6.exe"], processes.Terminated);
        Assert.True(File.Exists(Path.Combine(GameSavesPaths.BuildRemotePath(_share, "GTA6", "client-1"), "save.dat")));
    }

    [Fact]
    public async Task ExitFailsWhenProcessDoesNotDisappearWithoutUploadOrReboot()
    {
        var processes = new FakeGameProcessController("GTA6.exe") { NeverExit = true };
        var power = new FakeGameSavesPowerController();
        var coordinator = CreateCoordinator(processes: processes, power: power);
        Assert.True(await coordinator.EnterSessionAsync(Settings(), new GameSavesSession("client-1", false)));
        WriteFile(Path.Combine(_local, "save.dat"), "progress");

        await coordinator.ExitSessionAsync(restartAfterSession: true);

        Assert.Equal(GameSavesState.Error, coordinator.Status.State);
        Assert.False(File.Exists(Path.Combine(GameSavesPaths.BuildRemotePath(_share, "GTA6", "client-1"), "save.dat")));
        Assert.Equal(0, power.RestartNowCalls);
    }

    [Fact]
    public async Task ExitRetriesUnavailableSmbEveryFiveSecondsWithoutReboot()
    {
        var files = new ControllableGameSavesFileStore();
        var clock = new VirtualGameSavesClock();
        var power = new FakeGameSavesPowerController();
        var coordinator = CreateCoordinator(files: files, clock: clock, power: power);
        Assert.True(await coordinator.EnterSessionAsync(Settings(), new GameSavesSession("client-1", false)));
        WriteFile(Path.Combine(_local, "save.dat"), "progress");
        files.FailOn = path => path.StartsWith(_share);
        clock.CancelAfterDelays = 34;

        await Assert.ThrowsAsync<OperationCanceledException>(
            () => coordinator.ExitSessionAsync(restartAfterSession: true));

        Assert.Equal(GameSavesState.WaitingForSaves, coordinator.Status.State);
        Assert.True(coordinator.Status.WaitingForSaves);
        Assert.Equal(0, coordinator.Status.CountdownSeconds);
        Assert.Equal(0, power.RestartNowCalls);
        Assert.True(files.Copies.Count >= 7);
        Assert.All(clock.Delays.Skip(30), delay => Assert.Equal(TimeSpan.FromSeconds(5), delay));
    }

    [Fact]
    public async Task ExitSkipsEmptyLocalFolderAboveNonEmptySmbFolder()
    {
        var remote = GameSavesPaths.BuildRemotePath(_share, "GTA6", "client-1");
        WriteFile(Path.Combine(remote, "save.dat"), "existing");
        var files = new ControllableGameSavesFileStore();
        var coordinator = CreateCoordinator(files: files);
        Assert.True(await coordinator.EnterSessionAsync(Settings(), new GameSavesSession("client-1", false)));
        Directory.Delete(_local, recursive: true);
        Directory.CreateDirectory(_local);
        files.Copies.Clear();

        await coordinator.ExitSessionAsync(restartAfterSession: false);

        Assert.Equal(GameSavesState.SkippedEmpty, coordinator.Status.State);
        Assert.Equal("existing", ReadFile(Path.Combine(remote, "save.dat")));
        Assert.Empty(files.Copies);
    }

    [Fact]
    public async Task ExitUsesSettingsSnapshotCapturedAtEnter()
    {
        var mutableProcesses = new List<string> { "GTA6.exe" };
        var entered = Settings(processes: mutableProcesses);
        var processes = new FakeGameProcessController("GTA6.exe", "new-game.exe");
        var files = new ControllableGameSavesFileStore();
        var coordinator = CreateCoordinator(processes: processes, files: files);
        Assert.True(await coordinator.EnterSessionAsync(entered, new GameSavesSession("client-1", false)));
        mutableProcesses.Add("new-game.exe");
        var newerSettings = Settings(revision: 7, localPath: Path.Combine(_root, "new-local"));
        Assert.NotEqual(entered.Revision, newerSettings.Revision);

        await coordinator.ExitSessionAsync(restartAfterSession: false);

        Assert.Equal(["GTA6.exe"], processes.Terminated);
        Assert.Single(files.Copies);
        Assert.Contains(_local, files.Copies[0]);
    }

    [Fact]
    public async Task GuestClearsLocalWithoutRestoreOrUpload()
    {
        var remote = GameSavesPaths.BuildRemotePath(_share, "GTA6", "client-1");
        WriteFile(Path.Combine(_local, "previous.bin"), "stale");
        WriteFile(Path.Combine(remote, "save.dat"), "someone");
        var files = new ControllableGameSavesFileStore();
        var coordinator = CreateCoordinator(files: files);

        Assert.True(await coordinator.EnterSessionAsync(Settings(), new GameSavesSession(null, true)));
        Assert.Empty(Directory.EnumerateFileSystemEntries(_local));
        Assert.Empty(files.Copies);

        WriteFile(Path.Combine(_local, "guest.bin"), "guest");
        await coordinator.ExitSessionAsync(restartAfterSession: false);

        Assert.Empty(files.Copies);
        Assert.False(File.Exists(Path.Combine(remote, "guest.bin")));
    }

    private GameSavesCoordinator CreateCoordinator(
        ControllableGameSavesFileStore? files = null,
        FakeGameProcessController? processes = null,
        VirtualGameSavesClock? clock = null,
        FakeGameSavesPowerController? power = null,
        InMemoryPendingGameSavesStore? pending = null,
        Action<GameSavesStatus>? onStatus = null) =>
        new(files ?? new ControllableGameSavesFileStore(),
            processes ?? new FakeGameProcessController(),
            pending ?? new InMemoryPendingGameSavesStore(),
            clock ?? new VirtualGameSavesClock(),
            power ?? new FakeGameSavesPowerController(),
            _share,
            onStatus);

    private GameSavesSettingsSnapshot Settings(
        int revision = 1,
        string? localPath = null,
        IReadOnlyList<string>? processes = null) =>
        new(true, "GTA6", localPath ?? _local, processes ?? ["GTA6.exe"], revision);

    private static void WriteFile(string path, string content)
    {
        Directory.CreateDirectory(Path.GetDirectoryName(path)!);
        File.WriteAllText(path, content);
    }

    private static string ReadFile(string path) => File.ReadAllText(path);
}
