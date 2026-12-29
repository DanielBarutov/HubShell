using System.Collections.Specialized;
using System.Reflection;
using GameClub.Client.Application;
using GameClub.Client.Application.Ports;
using GameClub.Client.Domain;
using GameClub.Client.Presentation;
using Xunit;

namespace GameClub.Client.Tests;

public sealed class WidgetNotificationTests
{
    [Fact]
    /// <summary>
    /// Проверяет, что клиенту показываются только уведомления для клиентов,
    /// гостю — только для гостей, общие флаги — обоим, а пустой текст пропускается.
    /// </summary>
    public async Task AudienceSelectionFiltersClientsGuestsAndBlankText()
    {
        await using var vm = WidgetNotificationFixtures.CreateViewModel();
        WidgetNotificationFixtures.SetSnapshot(vm,
        [
            WidgetNotificationFixtures.Note("client", clients: true, guests: false, text: "Клиентам"),
            WidgetNotificationFixtures.Note("guest", clients: false, guests: true, text: "Гостям"),
            WidgetNotificationFixtures.Note("both", clients: true, guests: true, text: "Всем"),
            WidgetNotificationFixtures.Note("blank", clients: true, guests: true, text: "   "),
        ]);

        WidgetNotificationFixtures.OpenSession(vm, guest: false);
        Assert.Equal(new[] { "client", "both" }, WidgetNotificationFixtures.Ids(vm));
        Assert.True(vm.HasActiveWidgetNotifications);

        WidgetNotificationFixtures.OpenSession(vm, guest: true);
        Assert.Equal(new[] { "guest", "both" }, WidgetNotificationFixtures.Ids(vm));
    }

    [Fact]
    /// <summary>
    /// Проверяет, что несколько уведомлений показываются одновременно в порядке снимка
    /// и сохраняют свои данные, включая признак QR и длительность.
    /// </summary>
    public async Task MultipleNotificationsAppearSimultaneouslyInSnapshotOrder()
    {
        await using var vm = WidgetNotificationFixtures.CreateViewModel();
        var qr = new byte[] { 0x89, 0x50, 0x4E, 0x47 };
        WidgetNotificationFixtures.SetSnapshot(vm,
        [
            WidgetNotificationFixtures.Note("first", text: "Первое", duration: 30, qr: qr),
            WidgetNotificationFixtures.Note("second", text: "Второе", duration: 45),
            WidgetNotificationFixtures.Note("third", text: "Третье", duration: 60),
        ]);

        WidgetNotificationFixtures.OpenSession(vm);

        Assert.Equal(new[] { "first", "second", "third" }, WidgetNotificationFixtures.Ids(vm));
        Assert.Equal(new[] { "Первое", "Второе", "Третье" },
            vm.ActiveWidgetNotifications.Select(item => item.Text));
        Assert.True(vm.ActiveWidgetNotifications[0].HasQr);
        Assert.False(vm.ActiveWidgetNotifications[1].HasQr);
        Assert.Equal(new uint[] { 30, 45, 60 },
            vm.ActiveWidgetNotifications.Select(item => item.DurationSeconds));
    }

    [Fact]
    /// <summary>
    /// Проверяет, что каждое уведомление скрывается по собственному таймеру
    /// в соответствии с DurationSeconds, не затрагивая соседние.
    /// </summary>
    public async Task EachNotificationAutoHidesAfterItsOwnDuration()
    {
        await using var vm = WidgetNotificationFixtures.CreateViewModel();
        WidgetNotificationFixtures.SetSnapshot(vm,
        [
            WidgetNotificationFixtures.Note("short", duration: 1),
            WidgetNotificationFixtures.Note("long", duration: 2),
        ]);
        WidgetNotificationFixtures.OpenSession(vm);

        await WidgetNotificationFixtures.WaitForRemovalAsync(vm, "short");
        Assert.Equal(new[] { "long" }, WidgetNotificationFixtures.Ids(vm));
        Assert.True(vm.HasActiveWidgetNotifications);

        await WidgetNotificationFixtures.WaitForRemovalAsync(vm, "long");
        Assert.Empty(vm.ActiveWidgetNotifications);
        Assert.False(vm.HasActiveWidgetNotifications);
    }

    [Fact]
    /// <summary>
    /// Проверяет, что крестик скрывает только выбранное уведомление,
    /// а остальные продолжают отображаться.
    /// </summary>
    public async Task DismissRemovesOnlyTargetedNotification()
    {
        await using var vm = WidgetNotificationFixtures.CreateViewModel();
        WidgetNotificationFixtures.SetSnapshot(vm,
        [
            WidgetNotificationFixtures.Note("first"),
            WidgetNotificationFixtures.Note("second"),
        ]);
        WidgetNotificationFixtures.OpenSession(vm);

        vm.DismissWidgetNotification("first");

        Assert.Equal(new[] { "second" }, WidgetNotificationFixtures.Ids(vm));
        Assert.True(vm.HasActiveWidgetNotifications);
        vm.DismissWidgetNotification("unknown");
        Assert.Equal(new[] { "second" }, WidgetNotificationFixtures.Ids(vm));
        vm.DismissWidgetNotification("second");
        Assert.Empty(vm.ActiveWidgetNotifications);
        Assert.False(vm.HasActiveWidgetNotifications);
    }

    [Fact]
    /// <summary>
    /// Проверяет, что «Интересно» отменяет автоскрытие только этого уведомления,
    /// тогда как остальные уведомления скрываются по своим таймерам.
    /// </summary>
    public async Task InterestedCancelsAutoHideOnlyForThatNotification()
    {
        await using var vm = WidgetNotificationFixtures.CreateViewModel();
        WidgetNotificationFixtures.SetSnapshot(vm,
        [
            WidgetNotificationFixtures.Note("keep", duration: 1),
            WidgetNotificationFixtures.Note("drop", duration: 1),
        ]);
        WidgetNotificationFixtures.OpenSession(vm);

        vm.MarkWidgetNotificationInterested("keep");
        await WidgetNotificationFixtures.WaitForRemovalAsync(vm, "drop");

        Assert.Equal(new[] { "keep" }, WidgetNotificationFixtures.Ids(vm));
        Assert.True(vm.HasActiveWidgetNotifications);
        await Task.Delay(TimeSpan.FromMilliseconds(1200));
        Assert.Equal(new[] { "keep" }, WidgetNotificationFixtures.Ids(vm));
    }
}

internal static class WidgetNotificationFixtures
{
    internal const string Device = "device-01";
    internal static readonly TimeSpan WaitLimit = TimeSpan.FromSeconds(5);
    private static readonly BindingFlags Flags = BindingFlags.Instance | BindingFlags.NonPublic;

    internal static WidgetNotificationSnapshot Note(
        string id,
        bool clients = true,
        bool guests = false,
        uint duration = 60,
        string text = "Текст уведомления",
        byte[]? qr = null) =>
        new(id, 1, clients, guests, duration, text, qr ?? []);

    internal static MainViewModel CreateViewModel(IBackendClient? backend = null)
    {
        var previous = SynchronizationContext.Current;
        SynchronizationContext.SetSynchronizationContext(null);
        try
        {
            return new MainViewModel(
                new ClientSessionCoordinator(backend ?? DispatchProxy.Create<IBackendClient, UnconfiguredBackendProxy>()),
                new StubCredentials(),
                deviceId: Device);
        }
        finally
        {
            SynchronizationContext.SetSynchronizationContext(previous);
        }
    }

    internal static void SetSnapshot(MainViewModel vm, IReadOnlyList<WidgetNotificationSnapshot> notifications) =>
        typeof(MainViewModel).GetField("_widgetNotificationSnapshot", Flags)!.SetValue(vm, notifications);

    internal static void OpenSession(MainViewModel vm, bool guest = false)
    {
        var ledger = V2LocalSessionLedger.Create(1, guest ? Guid.Empty : Guid.NewGuid(),
            Guid.NewGuid(), Device, null, 0, 0, 0, [], [],
            guestName: guest ? "Гость" : null,
            guestPaymentId: guest ? Guid.NewGuid() : null);
        typeof(MainViewModel).GetMethod("OpenV2Session", Flags)!.Invoke(vm, [ledger, "Сессия открыта"]);
    }

    internal static string[] Ids(MainViewModel vm) =>
        vm.ActiveWidgetNotifications.Select(item => item.Id).ToArray();

    internal static async Task WaitForRemovalAsync(MainViewModel vm, string id)
    {
        var removed = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        void Changed(object? sender, NotifyCollectionChangedEventArgs args)
        {
            if (args.OldItems is not null &&
                args.OldItems.Cast<WidgetNotificationItem>().Any(item => item.Id == id))
            {
                removed.TrySetResult();
            }
        }
        vm.ActiveWidgetNotifications.CollectionChanged += Changed;
        try
        {
            if (vm.ActiveWidgetNotifications.All(item => item.Id != id))
                return;
            await removed.Task.WaitAsync(WaitLimit);
        }
        finally
        {
            vm.ActiveWidgetNotifications.CollectionChanged -= Changed;
        }
    }

    internal class UnconfiguredBackendProxy : DispatchProxy
    {
        protected override object? Invoke(MethodInfo? targetMethod, object?[]? args)
        {
            if (targetMethod?.Name == nameof(IWorkstationSessionGateway.StopSessionAsync))
            {
                return Task.FromResult(new SessionSnapshot("session-1", "workstation-1", null, null,
                    "completed", "2026-01-01T12:00:00Z", "2026-01-01T12:01:00Z", "device", string.Empty));
            }
            if (targetMethod?.Name == nameof(IClientPortalGateway.Logout))
                return null;
            if (targetMethod?.ReturnType == typeof(ValueTask))
                return ValueTask.CompletedTask;
            throw new NotSupportedException($"Unexpected backend call: {targetMethod?.Name}");
        }
    }

    internal sealed class StubCredentials : IAccessCredentialVerifier
    {
        public bool IsUserAccessConfigured => true;
        public bool IsManagerAccessConfigured => true;
        public bool VerifyUserAccess(string accessCode) => accessCode == "4826";
        public bool VerifyManagerPassword(string password) => password == "manager-secret";
        public void UpdateManagerPasswordVerifier(string verifier) { }
    }
}
