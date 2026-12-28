using System.Reflection;
using GameClub.Client.Application;
using GameClub.Client.Application.Ports;
using GameClub.Client.Domain;
using GameClub.Client.Infrastructure;
using GameClub.Client.Presentation;
using Xunit;

namespace GameClub.Client.Tests;

public sealed class GameSavesIntegrationTests
{
    [Fact]
    /// <summary>
    /// Проверяет, что статус переноса сохранений управляет видимостью индикатора,
    /// показывает обратный отсчёт до перезагрузки и уведомляет об изменении свойств.
    /// </summary>
    public async Task ApplyGameSavesStatusControlsVisibilityCountdownAndNotifications()
    {
        await using var vm = new MainViewModel(new ClientSessionCoordinator(CreateBackend()), new StubCredentials());
        var changed = new List<string>();
        vm.PropertyChanged += (_, e) => changed.Add(e.PropertyName ?? string.Empty);

        vm.ApplyGameSavesStatus(new GameSavesStatus(GameSavesState.Error, "Ошибка переноса сохранений"));
        Assert.True(vm.IsGameSavesStatusVisible);
        Assert.False(string.IsNullOrWhiteSpace(vm.GameSavesStatus));
        Assert.Contains(nameof(vm.GameSavesStatus), changed);
        Assert.Contains(nameof(vm.IsGameSavesStatusVisible), changed);

        changed.Clear();
        vm.ApplyGameSavesStatus(new GameSavesStatus(GameSavesState.Idle, "Перенос сохранений не активен"));
        Assert.False(vm.IsGameSavesStatusVisible);
        Assert.Equal(string.Empty, vm.GameSavesStatus);
        Assert.Contains(nameof(vm.GameSavesStatus), changed);
        Assert.Contains(nameof(vm.IsGameSavesStatusVisible), changed);

        changed.Clear();
        vm.ApplyGameSavesStatus(new GameSavesStatus(GameSavesState.WaitingForSaves, "Ожидание выгрузки сохранений"));
        Assert.True(vm.IsGameSavesStatusVisible);
        Assert.False(string.IsNullOrWhiteSpace(vm.GameSavesStatus));
        Assert.Contains(nameof(vm.GameSavesStatus), changed);
        Assert.Contains(nameof(vm.IsGameSavesStatusVisible), changed);

        changed.Clear();
        vm.ApplyGameSavesStatus(new GameSavesStatus(GameSavesState.Uploaded, "Сохранения выгружены", CountdownSeconds: 30));
        Assert.True(vm.IsGameSavesStatusVisible);
        Assert.Contains("30", vm.GameSavesStatus);
        Assert.Contains(nameof(vm.GameSavesStatus), changed);
        Assert.Contains(nameof(vm.IsGameSavesStatusVisible), changed);
    }

    [Fact]
    /// <summary>
    /// Проверяет, что без координатора сохранений политика остановки сессии
    /// планирует перезапуск ПК напрямую через контроллер питания.
    /// </summary>
    public async Task StopPolicySchedulesRestartWithoutGameSavesCoordinator()
    {
        var power = new FakeGameSavesPowerController();
        await using var vm = new MainViewModel(
            new ClientSessionCoordinator(CreateBackend()),
            new StubCredentials(),
            powerController: power);

        InvokeStopPolicy(vm);

        Assert.Equal(1, power.ScheduleCalls);
        Assert.Equal(0, power.RestartNowCalls);
    }

    [Fact]
    /// <summary>
    /// Проверяет, что при выключенных сохранениях координатор не перехватывает
    /// перезапуск после сессии и работает старый путь планирования.
    /// </summary>
    public async Task StopPolicySchedulesRestartWhenGameSavesDisabled()
    {
        var power = new FakeGameSavesPowerController();
        var coordinator = new GameSavesCoordinator(
            new ControllableGameSavesFileStore(),
            new FakeGameProcessController(),
            new InMemoryPendingGameSavesStore(),
            new VirtualGameSavesClock(),
            power);
        Assert.True(await coordinator.EnterSessionAsync(
            new GameSavesSettingsSnapshot(false, "saves", "local", Array.Empty<string>(), 1),
            new GameSavesSession("42", false)));

        var vmPower = new FakeGameSavesPowerController();
        await using var vm = new MainViewModel(
            new ClientSessionCoordinator(CreateBackend()),
            new StubCredentials(),
            powerController: vmPower,
            gameSavesCoordinator: coordinator);

        InvokeStopPolicy(vm);
        await WaitForBackgroundTasksAsync(vm);

        Assert.Equal(1, vmPower.ScheduleCalls);
        Assert.Equal(0, power.RestartNowCalls);
    }

    [Fact]
    /// <summary>
    /// Проверяет, что при активном включённом снимке сохранений остановка сессии
    /// выгружает сохранения и перезапускает ПК через координатор, а не напрямую.
    /// </summary>
    public async Task StopPolicyDelegatesRestartToActiveGameSavesCoordinator()
    {
        var root = Path.Combine(Path.GetTempPath(), Guid.NewGuid().ToString("N"));
        var local = Path.Combine(root, "local");
        var share = Path.Combine(root, "share");
        Directory.CreateDirectory(local);
        Directory.CreateDirectory(share);

        try
        {
            var coordinatorPower = new FakeGameSavesPowerController();
            var pendingStore = new InMemoryPendingGameSavesStore();
            var coordinator = new GameSavesCoordinator(
                new ControllableGameSavesFileStore(),
                new FakeGameProcessController(),
                pendingStore,
                new VirtualGameSavesClock(),
                coordinatorPower,
                share);
            Assert.True(await coordinator.EnterSessionAsync(
                new GameSavesSettingsSnapshot(true, "saves", local, Array.Empty<string>(), 1),
                new GameSavesSession("42", false)));
            Assert.NotNull(coordinator.ActiveSettings);
            Assert.NotNull(coordinator.ActiveSession);
            File.WriteAllText(Path.Combine(local, "save.dat"), "progress");

            var vmPower = new FakeGameSavesPowerController();
            await using var vm = new MainViewModel(
                new ClientSessionCoordinator(CreateBackend()),
                new StubCredentials(),
                powerController: vmPower,
                gameSavesCoordinator: coordinator);

            InvokeStopPolicy(vm);
            await WaitForBackgroundTasksAsync(vm);

            Assert.Equal(0, vmPower.ScheduleCalls);
            Assert.Equal(0, vmPower.RestartNowCalls);
            Assert.Equal(1, coordinatorPower.RestartNowCalls);
            Assert.Equal(2, pendingStore.SaveCalls);
            Assert.Equal(GameSavesState.Uploaded, coordinator.Status.State);
            Assert.Equal("progress", File.ReadAllText(Path.Combine(share, "saves", "42", "save.dat")));
            Assert.True(vm.IsGameSavesStatusVisible);
        }
        finally
        {
            Directory.Delete(root, recursive: true);
        }
    }

    [Fact]
    /// <summary>
    /// Проверяет, что без политики перезапуска после сессии активные сохранения
    /// всё равно выгружаются, но ни контроллер питания ПК, ни координатор не перезапускают ПК.
    /// </summary>
    public async Task StopPolicyUploadsActiveGameSavesWithoutRestartAfterSession()
    {
        var root = Path.Combine(Path.GetTempPath(), Guid.NewGuid().ToString("N"));
        var local = Path.Combine(root, "local");
        var share = Path.Combine(root, "share");
        Directory.CreateDirectory(local);
        Directory.CreateDirectory(share);

        try
        {
            var coordinatorPower = new FakeGameSavesPowerController();
            var pendingStore = new InMemoryPendingGameSavesStore();
            var coordinator = new GameSavesCoordinator(
                new ControllableGameSavesFileStore(),
                new FakeGameProcessController(),
                pendingStore,
                new VirtualGameSavesClock(),
                coordinatorPower,
                share);
            Assert.True(await coordinator.EnterSessionAsync(
                new GameSavesSettingsSnapshot(true, "saves", local, Array.Empty<string>(), 1),
                new GameSavesSession("42", false)));
            Assert.NotNull(coordinator.ActiveSettings);
            Assert.NotNull(coordinator.ActiveSession);
            File.WriteAllText(Path.Combine(local, "save.dat"), "progress");

            var vmPower = new FakeGameSavesPowerController();
            await using var vm = new MainViewModel(
                new ClientSessionCoordinator(CreateBackend()),
                new StubCredentials(),
                powerController: vmPower,
                gameSavesCoordinator: coordinator);
            vm.ApplyLockdownPolicy(WorkstationLockdownPolicySnapshot.SafeDefault with
            {
                LockAfterSession = false,
                RestartAfterSession = false,
            });

            InvokeStopPolicy(vm);
            await WaitForBackgroundTasksAsync(vm);

            Assert.Equal(0, vmPower.ScheduleCalls);
            Assert.Equal(0, vmPower.RestartNowCalls);
            Assert.Equal(0, coordinatorPower.ScheduleCalls);
            Assert.Equal(0, coordinatorPower.RestartNowCalls);
            Assert.Equal(1, pendingStore.SaveCalls);
            Assert.Equal(GameSavesState.Uploaded, coordinator.Status.State);
            Assert.Equal("progress", File.ReadAllText(Path.Combine(share, "saves", "42", "save.dat")));
            Assert.True(vm.IsGameSavesStatusVisible);
        }
        finally
        {
            Directory.Delete(root, recursive: true);
        }
    }

    [Fact]
    /// <summary>
    /// Проверяет, что при выключенных настройках подготовка входа всё равно ждёт
    /// завершения выгрузки предыдущей сессии в координаторе.
    /// </summary>
    public async Task PrepareForSessionWaitsForPendingUploadWhenGameSavesDisabled()
    {
        var root = Path.Combine(Path.GetTempPath(), Guid.NewGuid().ToString("N"));
        var local = Path.Combine(root, "local");
        var share = Path.Combine(root, "share");
        Directory.CreateDirectory(local);
        Directory.CreateDirectory(share);
        var uploadStarted = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        var releaseUpload = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        var realStore = new SystemGameSavesFileStore();
        var files = new ControllableGameSavesFileStore
        {
            CopyOverride = async (source, destination, token) =>
            {
                if (destination == GameSavesPaths.BuildRemotePath(share, "GTA6", "42"))
                {
                    uploadStarted.SetResult();
                    await releaseUpload.Task;
                }
                await realStore.CopyAsync(source, destination, token);
            },
        };
        var coordinator = new GameSavesCoordinator(
            files,
            new FakeGameProcessController(),
            new InMemoryPendingGameSavesStore(),
            new VirtualGameSavesClock(),
            new FakeGameSavesPowerController(),
            share);
        var ledger = V2LocalSessionLedger.Create(1, Guid.NewGuid(), Guid.NewGuid(),
            "device-01", null, 0, 0, 0, [], []);
        Assert.True(await coordinator.EnterSessionAsync(
            new GameSavesSettingsSnapshot(true, "GTA6", local, [], 1),
            new GameSavesSession("42", false)));
        File.WriteAllText(Path.Combine(local, "save.dat"), "progress");

        try
        {
            var exit = coordinator.ExitSessionAsync(restartAfterSession: false);
            Assert.Same(uploadStarted.Task, await Task.WhenAny(uploadStarted.Task, Task.Delay(TimeSpan.FromSeconds(5))));

            await using var vm = new MainViewModel(
                new ClientSessionCoordinator(CreateBackend()),
                new StubCredentials(),
                gameSavesCoordinator: coordinator);
            var prepare = (Task<bool>)typeof(MainViewModel)
                .GetMethod("PrepareGameSavesForSessionAsync", BindingFlags.Instance | BindingFlags.NonPublic)!
                .Invoke(vm, [ledger, CancellationToken.None])!;

            Assert.False(prepare.IsCompleted);
            Assert.Equal("progress", File.ReadAllText(Path.Combine(local, "save.dat")));

            releaseUpload.SetResult();
            await exit;
            Assert.True(await prepare);
            Assert.Equal("progress", File.ReadAllText(
                Path.Combine(GameSavesPaths.BuildRemotePath(share, "GTA6", "42"), "save.dat")));
        }
        finally
        {
            releaseUpload.TrySetResult();
            Directory.Delete(root, recursive: true);
        }
    }

    private static void InvokeStopPolicy(MainViewModel vm) =>
        typeof(MainViewModel)
            .GetMethod("ApplySessionStopPolicy", BindingFlags.Instance | BindingFlags.NonPublic)!
            .Invoke(vm, [false]);

    private static async Task WaitForBackgroundTasksAsync(MainViewModel vm)
    {
        var tasks = (IEnumerable<Task>)typeof(MainViewModel)
            .GetField("_backgroundTasks", BindingFlags.Instance | BindingFlags.NonPublic)!
            .GetValue(vm)!;
        await Task.WhenAll(tasks.ToArray());
    }

    private static IBackendClient CreateBackend() =>
        DispatchProxy.Create<IBackendClient, StubBackendProxy>();

    private sealed class StubCredentials : IAccessCredentialVerifier
    {
        public bool IsUserAccessConfigured => true;
        public bool IsManagerAccessConfigured => true;
        public bool VerifyUserAccess(string accessCode) => accessCode == "4826";
        public bool VerifyManagerPassword(string password) => password == "manager-secret";
        public void UpdateManagerPasswordVerifier(string verifier) { }
    }

    private class StubBackendProxy : DispatchProxy
    {
        protected override object? Invoke(MethodInfo? targetMethod, object?[]? args)
        {
            if (targetMethod?.Name == nameof(IClientPortalGateway.Logout))
            {
                return null;
            }
            if (targetMethod?.ReturnType == typeof(ValueTask))
            {
                return ValueTask.CompletedTask;
            }
            throw new NotSupportedException($"Unexpected backend call: {targetMethod?.Name}");
        }
    }
}
