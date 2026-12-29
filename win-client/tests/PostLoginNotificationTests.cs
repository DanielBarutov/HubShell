using System.Reflection;
using GameClub.Client.Application;
using GameClub.Client.Application.Ports;
using GameClub.Client.Domain;
using GameClub.Client.Presentation;
using Xunit;

namespace GameClub.Client.Tests;

public sealed class PostLoginNotificationTests
{
    [Theory]
    [InlineData(false)]
    [InlineData(true)]
    public async Task DisabledAndLegacyHeartbeatsNeverShowNotification(bool legacy)
    {
        // Отсутствие поля 17 на старом сервере маппится в Disabled.
        var settings = legacy
            ? PostLoginNotificationSettingsSnapshot.Disabled
            : PostLoginNotificationFixtures.Enabled with { Enabled = false };
        var (vm, _) = PostLoginNotificationFixtures.CreateViewModel(settings);
        await PostLoginNotificationFixtures.DeliverHeartbeatAsync(vm);
        PostLoginNotificationFixtures.OpenV2Session(vm);
        Assert.False(vm.IsPostLoginNotificationVisible);
        Assert.Equal(string.Empty, vm.PostLoginNotificationText);
        Assert.False(vm.HasPostLoginNotificationQr);
    }

    [Fact]
    public async Task DisabledTextForAudienceDoesNotShowNotification()
    {
        var (vm, _) = PostLoginNotificationFixtures.CreateViewModel(
            PostLoginNotificationFixtures.Enabled with { GuestText = "  " });
        await PostLoginNotificationFixtures.DeliverHeartbeatAsync(vm);

        PostLoginNotificationFixtures.OpenV2Session(vm, isGuest: true);

        Assert.False(vm.IsPostLoginNotificationVisible);
    }

    [Fact]
    public async Task NotificationHidesAfterDuration()
    {
        var (vm, _) = PostLoginNotificationFixtures.CreateViewModel(
            PostLoginNotificationFixtures.Enabled, TimeSpan.FromMilliseconds(150));
        await PostLoginNotificationFixtures.DeliverHeartbeatAsync(vm);
        PostLoginNotificationFixtures.OpenV2Session(vm);
        Assert.True(vm.IsPostLoginNotificationVisible);
        Assert.True(await PostLoginNotificationFixtures.WaitUntilAsync(
            () => !vm.IsPostLoginNotificationVisible, TimeSpan.FromSeconds(3)));
        Assert.Null(vm.PostLoginNotificationQrPng);
    }

    [Fact]
    public async Task RepeatedLoginReplacesContentAndRestartsCountdown()
    {
        var (vm, _) = PostLoginNotificationFixtures.CreateViewModel(
            PostLoginNotificationFixtures.Enabled, TimeSpan.FromMilliseconds(400));
        await PostLoginNotificationFixtures.DeliverHeartbeatAsync(vm);
        PostLoginNotificationFixtures.OpenV2Session(vm);
        await Task.Delay(150);
        PostLoginNotificationFixtures.OpenV2Session(vm, isGuest: true);
        Assert.Equal("Гостю доступны бонусы после входа", vm.PostLoginNotificationText);
        Assert.False(vm.HasPostLoginNotificationQr);
        await Task.Delay(300);
        Assert.True(vm.IsPostLoginNotificationVisible);
        Assert.True(await PostLoginNotificationFixtures.WaitUntilAsync(
            () => !vm.IsPostLoginNotificationVisible, TimeSpan.FromSeconds(3)));
    }

    [Fact]
    public async Task RecoveryDoesNotShowNotification()
    {
        var ledger = PostLoginNotificationFixtures.CreateLedger();
        var ledgerCoordinator = new V2LocalLedgerCoordinator(new PostLoginNotificationFixtures.InMemoryLedgerStore());
        await ledgerCoordinator.InitializeAsync(ledger);
        var (vm, _) = PostLoginNotificationFixtures.CreateViewModel(
            PostLoginNotificationFixtures.Enabled, deviceId: ledger.DeviceId, ledger: ledgerCoordinator);
        await PostLoginNotificationFixtures.DeliverHeartbeatAsync(vm);
        await vm.RecoverV2SessionAsync(new V2LocalLedgerRecoveryCoordinator(ledgerCoordinator));
        Assert.True(vm.HasActiveGameSession);
        Assert.False(vm.IsPostLoginNotificationVisible);
        Assert.Equal(string.Empty, vm.PostLoginNotificationText);
    }

    [Fact]
    public async Task LockHidesNotification()
    {
        var (vm, _) = PostLoginNotificationFixtures.CreateViewModel(PostLoginNotificationFixtures.Enabled);
        await PostLoginNotificationFixtures.DeliverHeartbeatAsync(vm);
        PostLoginNotificationFixtures.OpenV2Session(vm);
        vm.LockClient("Заблокировано");
        Assert.False(vm.IsPostLoginNotificationVisible);
        Assert.Null(vm.PostLoginNotificationQrPng);
    }

    [Fact]
    public async Task LogoutHidesNotification()
    {
        var saved = PostLoginNotificationFixtures.CreateLedger();
        var ledger = new V2LocalLedgerCoordinator(new PostLoginNotificationFixtures.InMemoryLedgerStore());
        await ledger.InitializeAsync(saved);
        var (vm, _) = PostLoginNotificationFixtures.CreateViewModel(
            PostLoginNotificationFixtures.Enabled, ledger: ledger);
        await PostLoginNotificationFixtures.DeliverHeartbeatAsync(vm);
        PostLoginNotificationFixtures.OpenV2Session(vm, ledger: saved);
        Assert.True(vm.IsPostLoginNotificationVisible);
        Assert.True(await vm.LogoutAsync());
        Assert.False(vm.IsPostLoginNotificationVisible);
    }
}

internal static class PostLoginNotificationFixtures
{
    internal static readonly byte[] QrPng =
        [0x89, 0x50, 0x4E, 0x47, 0x0D, 0x0A, 0x1A, 0x0A, 0x00, 0x00, 0x00, 0x00];

    internal static readonly PostLoginNotificationSettingsSnapshot Enabled =
        new(true, "Войдите в аккаунт", "Гостю доступны бонусы после входа", QrPng, 3);

    internal static (MainViewModel Vm, PostLoginNotificationHeartbeatBackend Backend) CreateViewModel(
        PostLoginNotificationSettingsSnapshot? settings,
        TimeSpan? duration = null,
        string deviceId = "device-01",
        V2LocalLedgerCoordinator? ledger = null)
    {
        var backend = PostLoginNotificationHeartbeatBackend.Create(settings);
        var vm = new MainViewModel(new ClientSessionCoordinator(backend.Client), new Credentials(),
            deviceId: deviceId,
            postLoginNotificationDuration: duration,
            v2Ledger: ledger,
            v2OfflineLogin: ledger is null ? null : new V2OfflineLoginCoordinator(new NoopGateway(), ledger),
            v2MinuteRunner: ledger is null ? null : new V2MinuteLedgerRunner(ledger),
            v2SignatureVerifier: ledger is null ? null : new AcceptingVerifier());
        return (vm, backend);
    }

    internal static async Task DeliverHeartbeatAsync(MainViewModel vm)
    {
        // Цикл heartbeat ждёт 10 секунд до следующего тика; отменяем его сразу после доставки.
        var lifetime = (CancellationTokenSource)typeof(MainViewModel)
            .GetField("_lifetime", BindingFlags.Instance | BindingFlags.NonPublic)!.GetValue(vm)!;
        try
        {
            await vm.RunWorkstationHeartbeatLoopAsync(
                onPostLoginNotificationReceived: _ => lifetime.Cancel());
        }
        catch (OperationCanceledException)
        {
        }
    }

    internal static void OpenV2Session(MainViewModel vm, bool isGuest = false, V2LocalSessionLedger? ledger = null) =>
        typeof(MainViewModel).GetMethod("OpenV2Session", BindingFlags.Instance | BindingFlags.NonPublic)!
            .Invoke(vm, [ledger ?? CreateLedger(isGuest), "Тест"]);

    internal static V2LocalSessionLedger CreateLedger(bool isGuest = false) =>
        V2LocalSessionLedger.Create(1,
            isGuest ? Guid.Empty : Guid.Parse("00000000-0000-0000-0000-000000000001"),
            Guid.NewGuid(), "device-01", null, 1000, 0, 5, [], [],
            guestName: isGuest ? "Гость" : null,
            guestPaymentId: isGuest ? Guid.NewGuid() : null);

    internal static async Task<bool> WaitUntilAsync(Func<bool> condition, TimeSpan timeout)
    {
        var deadline = DateTimeOffset.UtcNow + timeout;
        while (DateTimeOffset.UtcNow < deadline)
        {
            if (condition())
            {
                return true;
            }
            await Task.Delay(10);
        }
        return condition();
    }

    internal sealed class Credentials : IAccessCredentialVerifier
    {
        public bool IsUserAccessConfigured => true;
        public bool IsManagerAccessConfigured => true;
        public bool VerifyUserAccess(string accessCode) => true;
        public bool VerifyManagerPassword(string password) => true;
        public void UpdateManagerPasswordVerifier(string verifier) { }
    }

    internal sealed class AcceptingVerifier : IOfflineSnapshotSignatureVerifier
    {
        public bool Verify(string signingKeyId, ReadOnlyMemory<byte> payload, ReadOnlyMemory<byte> signature) => true;
    }

    internal sealed class NoopGateway : IV2OfflineSessionGateway
    {
        public Task<V2OfflineLoginResult> LoginAsync(string identifier, string password, string deviceId,
            string idempotencyKey, IOfflineSnapshotSignatureVerifier signatureVerifier,
            CancellationToken cancellationToken = default) => throw new NotSupportedException();
        public Task<V2OfflineLoginResult> RegisterAsync(string nickname, string phone, string password,
            string deviceId, string idempotencyKey, IOfflineSnapshotSignatureVerifier signatureVerifier,
            CancellationToken cancellationToken = default) => throw new NotSupportedException();
        public Task ChangePasswordAsync(string newPassword, string deviceId, string resetToken,
            CancellationToken cancellationToken = default) => throw new NotSupportedException();
        public Task StopSessionAsync(string deviceId, string sessionId, string clientId,
            CancellationToken cancellationToken = default) => Task.CompletedTask;
    }

    internal sealed class InMemoryLedgerStore : IV2LocalLedgerStore
    {
        private V2LocalLedgerStorageSnapshot? _snapshot;
        public Task<V2LocalLedgerStorageSnapshot?> ReadAsync(CancellationToken cancellationToken = default) =>
            Task.FromResult(_snapshot);
        public Task WriteAsync(V2LocalLedgerStorageSnapshot snapshot, CancellationToken cancellationToken = default,
            Func<bool>? canCommit = null)
        {
            _snapshot = snapshot;
            return Task.CompletedTask;
        }
    }
}
