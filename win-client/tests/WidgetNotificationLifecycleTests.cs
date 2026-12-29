using System.Reflection;
using GameClub.Client.Application;
using GameClub.Client.Application.Ports;
using GameClub.Client.Domain;
using GameClub.Client.Presentation;
using Xunit;

namespace GameClub.Client.Tests;

public sealed class WidgetNotificationLifecycleTests
{
    private static readonly BindingFlags Flags = BindingFlags.Instance | BindingFlags.NonPublic;

    [Fact]
    /// <summary>
    /// Проверяет, что повторный вход сбрасывает показанный набор и отменяет таймеры
    /// предыдущего входа, чтобы старый таймер не скрыл новое уведомление с тем же id.
    /// </summary>
    public async Task ReentryResetsActiveSetAndOldTimers()
    {
        await using var vm = WidgetNotificationFixtures.CreateViewModel();
        WidgetNotificationFixtures.SetSnapshot(vm,
        [
            WidgetNotificationFixtures.Note("shared", duration: 1),
            WidgetNotificationFixtures.Note("stale", duration: 60),
        ]);
        WidgetNotificationFixtures.OpenSession(vm);
        Assert.Equal(new[] { "shared", "stale" }, WidgetNotificationFixtures.Ids(vm));

        WidgetNotificationFixtures.SetSnapshot(vm, [WidgetNotificationFixtures.Note("shared", duration: 60)]);
        WidgetNotificationFixtures.OpenSession(vm);

        Assert.Equal(new[] { "shared" }, WidgetNotificationFixtures.Ids(vm));
        Assert.Equal(60u, vm.ActiveWidgetNotifications[0].DurationSeconds);
        await Task.Delay(TimeSpan.FromMilliseconds(1500));
        Assert.Equal(new[] { "shared" }, WidgetNotificationFixtures.Ids(vm));
    }

    [Fact]
    /// <summary>
    /// Проверяет, что восстановление активной сессии после перезапуска открывает доступ,
    /// но не показывает уведомления из снимка heartbeat.
    /// </summary>
    public async Task RestoredSessionDoesNotShowNotifications()
    {
        await using var vm = WidgetNotificationFixtures.CreateViewModel();
        WidgetNotificationFixtures.SetSnapshot(vm,
            [WidgetNotificationFixtures.Note("restore", clients: true, guests: true)]);
        var session = new SessionSnapshot("session-1", "workstation-1", null, "Гость", "active",
            "2026-01-01T12:00:00Z", null, "device", string.Empty,
            DeviceId: WidgetNotificationFixtures.Device);

        vm.ApplySessionSnapshotFromHeartbeat(session);

        Assert.False(vm.IsAccessLocked);
        Assert.Empty(vm.ActiveWidgetNotifications);
        Assert.False(vm.HasActiveWidgetNotifications);
    }

    [Fact]
    /// <summary>
    /// Проверяет, что блокировка, выход и режим обслуживания скрывают и очищают
    /// все активные уведомления.
    /// </summary>
    public async Task LockLogoutAndMaintenanceClearActiveNotifications()
    {
        await using var vm = WidgetNotificationFixtures.CreateViewModel();
        WidgetNotificationFixtures.SetSnapshot(vm,
            [WidgetNotificationFixtures.Note("first"), WidgetNotificationFixtures.Note("second")]);

        WidgetNotificationFixtures.OpenSession(vm);
        Assert.True(vm.HasActiveWidgetNotifications);
        vm.LockClient("Экран заблокирован");
        Assert.Empty(vm.ActiveWidgetNotifications);
        Assert.False(vm.HasActiveWidgetNotifications);
        Assert.True(vm.IsAccessLocked);

        WidgetNotificationFixtures.OpenSession(vm);
        Assert.True(vm.HasActiveWidgetNotifications);
        typeof(MainViewModel).GetField("_activeV2Ledger", Flags)!.SetValue(vm, null);
        Assert.True(await vm.LogoutAsync());
        Assert.Empty(vm.ActiveWidgetNotifications);
        Assert.False(vm.HasActiveWidgetNotifications);
        Assert.True(vm.IsAccessLocked);

        WidgetNotificationFixtures.OpenSession(vm);
        vm.ShowManagerLogin();
        vm.ManagerPassword = "manager-secret";
        Assert.True(vm.TryEnterMaintenance());
        Assert.Empty(vm.ActiveWidgetNotifications);
        Assert.False(vm.HasActiveWidgetNotifications);
        Assert.True(vm.IsMaintenanceMode);
    }

    [Fact]
    /// <summary>
    /// Проверяет, что освобождение view model очищает активные уведомления и отменяет таймеры.
    /// </summary>
    public async Task DisposeClearsActiveNotifications()
    {
        var vm = WidgetNotificationFixtures.CreateViewModel();
        WidgetNotificationFixtures.SetSnapshot(vm, [WidgetNotificationFixtures.Note("dispose")]);
        WidgetNotificationFixtures.OpenSession(vm);
        Assert.True(vm.HasActiveWidgetNotifications);

        await vm.DisposeAsync();

        Assert.Empty(vm.ActiveWidgetNotifications);
        Assert.False(vm.HasActiveWidgetNotifications);
    }

    [Fact]
    /// <summary>
    /// Проверяет, что уведомления из heartbeat попадают в снимок view model
    /// и показываются при следующем входе.
    /// </summary>
    public async Task HeartbeatDeliversSnapshotForNextEntry()
    {
        var backend = DispatchProxy.Create<IBackendClient, HeartbeatBackendProxy>();
        var proxy = (HeartbeatBackendProxy)(object)backend;
        proxy.Notifications = [WidgetNotificationFixtures.Note("from-heartbeat", text: "С сервера")];
        await using var vm = WidgetNotificationFixtures.CreateViewModel(backend);
        vm.TrackBackgroundTask(vm.RunWorkstationHeartbeatLoopAsync(
            onWidgetNotificationsReceived: _ => proxy.MarkReceived()));

        await proxy.Received.WaitAsync(WidgetNotificationFixtures.WaitLimit);
        WidgetNotificationFixtures.OpenSession(vm);

        Assert.Equal(new[] { "from-heartbeat" }, WidgetNotificationFixtures.Ids(vm));
        Assert.Equal("С сервера", vm.ActiveWidgetNotifications[0].Text);
    }

    [Fact]
    /// <summary>
    /// Проверяет, что новый снимок heartbeat не меняет уже показанные уведомления
    /// и применяется только при следующем входе.
    /// </summary>
    public async Task HeartbeatSnapshotChangeDoesNotAlterActiveNotifications()
    {
        await using var vm = WidgetNotificationFixtures.CreateViewModel();
        WidgetNotificationFixtures.SetSnapshot(vm,
            [WidgetNotificationFixtures.Note("old", text: "Старое")]);
        WidgetNotificationFixtures.OpenSession(vm);

        WidgetNotificationFixtures.SetSnapshot(vm,
            [WidgetNotificationFixtures.Note("new", text: "Новое")]);

        Assert.Equal(new[] { "old" }, WidgetNotificationFixtures.Ids(vm));
        Assert.Equal("Старое", vm.ActiveWidgetNotifications[0].Text);

        WidgetNotificationFixtures.OpenSession(vm);
        Assert.Equal(new[] { "new" }, WidgetNotificationFixtures.Ids(vm));
        Assert.Equal("Новое", vm.ActiveWidgetNotifications[0].Text);
    }

    [Fact]
    /// <summary>
    /// Проверяет, что отсутствие поля уведомлений (legacy-сервер) или пустой список
    /// в heartbeat не показывают уведомлений.
    /// </summary>
    public async Task LegacyServerWithoutWidgetNotificationsShowsNothing()
    {
        Assert.Empty(new WorkstationHeartbeatSnapshot("device-01", "", "default").WidgetNotifications);

        var backend = DispatchProxy.Create<IBackendClient, HeartbeatBackendProxy>();
        var proxy = (HeartbeatBackendProxy)(object)backend;
        proxy.Notifications = null;
        await using var vm = WidgetNotificationFixtures.CreateViewModel(backend);
        vm.TrackBackgroundTask(vm.RunWorkstationHeartbeatLoopAsync(
            onWidgetNotificationsReceived: _ => proxy.MarkReceived()));

        await proxy.Received.WaitAsync(WidgetNotificationFixtures.WaitLimit);
        WidgetNotificationFixtures.OpenSession(vm);

        Assert.Empty(vm.ActiveWidgetNotifications);
        Assert.False(vm.HasActiveWidgetNotifications);
    }
}

internal class HeartbeatBackendProxy : DispatchProxy
{
    private readonly TaskCompletionSource _received =
        new(TaskCreationOptions.RunContinuationsAsynchronously);

    public IReadOnlyList<WidgetNotificationSnapshot>? Notifications { get; set; }

    public Task Received => _received.Task;

    public void MarkReceived() => _received.TrySetResult();

    protected override object? Invoke(MethodInfo? targetMethod, object?[]? args)
    {
        if (targetMethod?.Name == nameof(IBackendClient.SendHeartbeatAsync))
        {
            return Task.FromResult(new WorkstationHeartbeatSnapshot(
                WidgetNotificationFixtures.Device, "", "default", WidgetNotifications: Notifications));
        }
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
