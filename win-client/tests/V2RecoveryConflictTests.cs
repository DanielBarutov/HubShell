using GameClub.Client.Avalonia.Development;
using System.Reflection;
using Grpc.Core;
using GameClub.Client.Application;
using GameClub.Client.Application.Ports;
using GameClub.Client.Domain;
using GameClub.Client.Presentation;
using Xunit;

namespace GameClub.Client.Tests;

public sealed class V2RecoveryConflictTests
{
    private const string ExactConflictDetail = "V2 session is completed or missing for this device and account";
    private const string ReconciliationConflictDetail = "Active V2 session requires reconciliation";

    /// <summary>
    /// Проверяет, что при конфликте возобновления портала и отсутствии активной серверной
    /// сессии (или её завершении) локальный ledger останавливается, доступ блокируется,
    /// а повторный вход открывает новую сессию без сброса хранилища.
    /// </summary>
    [Theory]
    [InlineData(true)]
    [InlineData(false)]
    public async Task MissingOrCompletedServerSessionStopsLedgerAndAllowsFreshLogin(bool missingSession)
    {
        var saved = CreateLedger();
        var sessions = missingSession
            ? Array.Empty<ClientPortalSession>()
            : [CreateSession(saved.SessionId, "completed")];
        var portal = new ConflictPortal(() => CreateSnapshot(saved, sessions));
        var (vm, ledger, nextLedger, gateway) = await CreateHarnessAsync(saved, portal);
        await using var disposable = vm;

        await vm.RecoverV2SessionAsync(new V2LocalLedgerRecoveryCoordinator(ledger));

        Assert.True(vm.IsAccessLocked);
        var stopped = await ledger.ReadLedgerAsync();
        Assert.Equal(V2LocalSessionStatus.Stopped, stopped!.Status);
        Assert.Equal(V2LocalPackageStatus.Burned, stopped.Packages.Single(item => item.Id == "active-package").Status);
        Assert.Equal(V2LocalPackageStatus.Queued, stopped.Packages.Single(item => item.Id == "queued-package").Status);

        Assert.Empty(gateway.StoppedSessions);

        Assert.True(await vm.LoginPortalAsync());
        Assert.False(vm.IsAccessLocked);
        Assert.True(vm.HasActiveGameSession);
        Assert.Equal(
            [(saved.DeviceId, saved.SessionId.ToString(), saved.ClientId.ToString())],
            gateway.StoppedSessions);
        var reopened = await ledger.ReadLedgerAsync();
        Assert.Equal(nextLedger.SessionId, reopened!.SessionId);
        Assert.Equal(V2LocalSessionStatus.Active, reopened.Status);
    }

    /// <summary>
    /// Проверяет, что при конфликте возобновления портала и наличии незавершённой
    /// серверной сессии локальный ledger остаётся Active, а доступ заблокирован
    /// до проверки расхождения.
    /// </summary>
    [Theory]
    [InlineData("active")]
    [InlineData("authorizing")]
    public async Task ActiveServerSessionKeepsLedgerActiveAndLocked(string serverStatus)
    {
        var saved = CreateLedger();
        var portal = new ConflictPortal(() => CreateSnapshot(saved, [CreateSession(saved.SessionId, serverStatus)]));
        var (vm, ledger, _, gateway) = await CreateHarnessAsync(saved, portal);
        await using var disposable = vm;

        await vm.RecoverV2SessionAsync(new V2LocalLedgerRecoveryCoordinator(ledger));

        Assert.True(vm.IsAccessLocked);
        Assert.Contains("требует проверки", vm.AccessMessage);
        Assert.Equal(saved, await ledger.ReadLedgerAsync());
        Assert.Empty(gateway.StoppedSessions);
        Assert.False(await vm.LoginPortalAsync());
        Assert.True(vm.IsAccessLocked);
        Assert.Empty(gateway.StoppedSessions);
    }

    /// <summary>
    /// Проверяет, что временная недоступность портала при уточнении конфликта
    /// не завершает локальный ledger и оставляет доступ заблокированным.
    /// </summary>
    [Theory]
    [InlineData(StatusCode.Unavailable)]
    [InlineData(StatusCode.DeadlineExceeded)]
    public async Task RefreshTransportFailureKeepsLedgerActiveAndLocked(StatusCode status)
    {
        var saved = CreateLedger();
        var portal = new ConflictPortal(refreshError: new RpcException(new Status(status, "temporarily unavailable")));
        var (vm, ledger, _, gateway) = await CreateHarnessAsync(saved, portal);
        await using var disposable = vm;

        await vm.RecoverV2SessionAsync(new V2LocalLedgerRecoveryCoordinator(ledger));

        Assert.True(vm.IsAccessLocked);
        Assert.Contains("требует проверки", vm.AccessMessage);
        Assert.Equal(saved, await ledger.ReadLedgerAsync());
        Assert.Empty(gateway.StoppedSessions);
        Assert.False(await vm.LoginPortalAsync());
        Assert.True(vm.IsAccessLocked);
        Assert.Empty(gateway.StoppedSessions);
    }

    /// <summary>
    /// Проверяет, что при отсутствии портального токена после рестарта точный detail
    /// «сессия завершена или отсутствует» подтверждает завершение ledger и сжигает активные пакеты.
    /// </summary>
    [Fact]
    public async Task ExactConflictWithMissingDeviceTokenStopsLedger()
    {
        var saved = CreateLedger();
        var portal = new ConflictPortal(
            refresh: () => CreateSnapshot(saved, []),
            refreshError: new DeviceAuthenticationRequiredException(
                new InvalidOperationException("V2 portal access token is not available.")));
        var (vm, ledger, nextLedger, gateway) = await CreateHarnessAsync(saved, portal);
        await using var disposable = vm;

        await vm.RecoverV2SessionAsync(new V2LocalLedgerRecoveryCoordinator(ledger));

        Assert.True(vm.IsAccessLocked);
        Assert.Empty(gateway.StoppedSessions);
        var stopped = await ledger.ReadLedgerAsync();
        Assert.Equal(V2LocalSessionStatus.Stopped, stopped!.Status);
        Assert.Equal(V2LocalPackageStatus.Burned, stopped.Packages.Single(item => item.Id == "active-package").Status);

        portal.ActiveRefreshError = null;
        Assert.True(await vm.LoginPortalAsync());
        Assert.False(vm.IsAccessLocked);
        Assert.Equal(
            [(saved.DeviceId, saved.SessionId.ToString(), saved.ClientId.ToString())],
            gateway.StoppedSessions);
        var reopened = await ledger.ReadLedgerAsync();
        Assert.Equal(nextLedger.SessionId, reopened!.SessionId);
        Assert.Equal(V2LocalSessionStatus.Active, reopened.Status);
    }

    /// <summary>
    /// Проверяет, что другой конфликт возобновления портала не маскируется под
    /// отсутствие активной сессии: ledger остаётся Active, доступ заблокирован.
    /// </summary>
    [Fact]
    public async Task DifferentConflictWithMissingDeviceTokenKeepsLedgerActive()
    {
        var saved = CreateLedger();
        var portal = new ConflictPortal(
            resumeDetail: "Different resume conflict",
            refreshError: new DeviceAuthenticationRequiredException(
                new InvalidOperationException("V2 portal access token is not available.")));
        var (vm, ledger, _, gateway) = await CreateHarnessAsync(saved, portal);
        await using var disposable = vm;

        await vm.RecoverV2SessionAsync(new V2LocalLedgerRecoveryCoordinator(ledger));

        Assert.True(vm.IsAccessLocked);
        Assert.Contains("требует проверки", vm.AccessMessage);
        Assert.Equal(saved, await ledger.ReadLedgerAsync());
        Assert.Empty(gateway.StoppedSessions);
        Assert.False(await vm.LoginPortalAsync());
        Assert.True(vm.IsAccessLocked);
    }

    /// <summary>
    /// Проверяет, что конфликт активной сессии без lease при отсутствии портального токена
    /// не завершает ledger и не открывает повторный вход.
    /// </summary>
    [Fact]
    public async Task ExactReconciliationConflictWithMissingDeviceTokenKeepsLedgerActive()
    {
        var saved = CreateLedger();
        var portal = new ConflictPortal(
            resumeDetail: ReconciliationConflictDetail,
            refreshError: new DeviceAuthenticationRequiredException(
                new InvalidOperationException("V2 portal access token is not available.")));
        var (vm, ledger, _, gateway) = await CreateHarnessAsync(saved, portal);
        await using var disposable = vm;

        await vm.RecoverV2SessionAsync(new V2LocalLedgerRecoveryCoordinator(ledger));

        Assert.Equal(saved, await ledger.ReadLedgerAsync());
        Assert.True(vm.IsAccessLocked);
        Assert.Empty(gateway.StoppedSessions);
        Assert.False(await vm.LoginPortalAsync());
        Assert.True(vm.IsAccessLocked);
    }

    /// <summary>
    /// Проверяет, что старый detail конфликта со смешанными версиями не завершает ledger
    /// даже при отсутствии портального токена: клиент остаётся заблокированным.
    /// </summary>
    [Fact]
    public async Task LegacyConflictDetailWithMissingDeviceTokenKeepsLedgerActive()
    {
        var saved = CreateLedger();
        var portal = new ConflictPortal(
            resumeDetail: "No active V2 session matches this device and account",
            refreshError: new DeviceAuthenticationRequiredException(
                new InvalidOperationException("V2 portal access token is not available.")));
        var (vm, ledger, _, gateway) = await CreateHarnessAsync(saved, portal);
        await using var disposable = vm;

        await vm.RecoverV2SessionAsync(new V2LocalLedgerRecoveryCoordinator(ledger));

        Assert.Equal(saved, await ledger.ReadLedgerAsync());
        Assert.True(vm.IsAccessLocked);
        Assert.Empty(gateway.StoppedSessions);
        Assert.False(await vm.LoginPortalAsync());
        Assert.True(vm.IsAccessLocked);
    }

    /// <summary>
    /// Проверяет, что конфликт активной сессии без lease не завершает ledger,
    /// даже если снимок портала не содержит записи об этой сессии.
    /// </summary>
    [Fact]
    public async Task ReconciliationConflictWithEmptySnapshotKeepsLedgerActive()
    {
        var saved = CreateLedger();
        var portal = new ConflictPortal(
            resumeDetail: ReconciliationConflictDetail,
            refresh: () => CreateSnapshot(saved, []));
        var (vm, ledger, _, gateway) = await CreateHarnessAsync(saved, portal);
        await using var disposable = vm;

        await vm.RecoverV2SessionAsync(new V2LocalLedgerRecoveryCoordinator(ledger));

        Assert.Equal(saved, await ledger.ReadLedgerAsync());
        Assert.True(vm.IsAccessLocked);
        Assert.Empty(gateway.StoppedSessions);
        Assert.False(await vm.LoginPortalAsync());
        Assert.True(vm.IsAccessLocked);
    }

    private static async Task<(MainViewModel Vm, V2LocalLedgerCoordinator Ledger, V2LocalSessionLedger NextLedger, ReloadingGateway Gateway)> CreateHarnessAsync(
        V2LocalSessionLedger saved,
        IV2ClientPortalGateway portal)
    {
        var store = new InMemoryLedgerStore();
        var ledger = new V2LocalLedgerCoordinator(store);
        await ledger.InitializeAsync(saved);
        var nextLedger = saved with
        {
            SessionId = Guid.Parse("00000000-0000-0000-0000-000000000099"),
            SnapshotId = Guid.Parse("00000000-0000-0000-0000-000000000098"),
        };
        var gateway = new ReloadingGateway(nextLedger);
        var vm = new MainViewModel(
            new ClientSessionCoordinator(CreateBackend()),
            new Credentials(),
            deviceId: saved.DeviceId,
            v2OfflineLogin: new V2OfflineLoginCoordinator(gateway, ledger),
            v2OfflineSession: gateway,
            v2Ledger: ledger,
            v2MinuteRunner: new V2MinuteLedgerRunner(ledger),
            v2SignatureVerifier: new AcceptingVerifier(),
            v2ClientPortal: portal);
        vm.ApplyHeartbeatConnectionState(ClientConnectionState.Online);
        vm.PortalIdentifier = "NightFox";
        vm.PortalPassword = "secret";
        return (vm, ledger, nextLedger, gateway);
    }

    private static V2LocalSessionLedger CreateLedger() =>
        V2LocalSessionLedger.Create(
            snapshotVersion: 1,
            clientId: Guid.Parse("00000000-0000-0000-0000-000000000001"),
            sessionId: Guid.Parse("00000000-0000-0000-0000-000000000002"),
            deviceId: "device-01",
            zoneId: null,
            balanceCents: 1_000,
            debtLimitCents: 0,
            loginGrantRemainingMinutes: 5,
            packages:
            [
                new("active-package", "tariff-1", null, 10, V2LocalPackageStatus.Active),
                new("queued-package", "tariff-1", null, 5, V2LocalPackageStatus.Queued),
            ],
            tariffs: [],
            snapshotId: Guid.Parse("00000000-0000-0000-0000-000000000003"),
            activatedAtUtc: DateTimeOffset.Parse("2026-09-28T10:00:20Z"));

    private static ClientPortalSnapshot CreateSnapshot(
        V2LocalSessionLedger ledger,
        IReadOnlyList<ClientPortalSession> sessions) => new(
        ledger.ClientId.ToString(),
        "NightFox",
        "79990000000",
        ledger.BalanceCents,
        0,
        0,
        Array.Empty<ClientPortalBalanceOperation>(),
        sessions,
        Array.Empty<ClientPortalCharge>(),
        Array.Empty<ClientPortalPurchase>(),
        Array.Empty<ClientPortalEntitlement>(),
        Array.Empty<ClientPortalTariff>(),
        Array.Empty<ClientPortalReservation>());

    private static ClientPortalSession CreateSession(Guid sessionId, string status) => new(
        sessionId.ToString(),
        "workstation-01",
        status,
        "2026-09-28T09:00:00Z",
        null,
        null,
        null,
        1);

    private static IBackendClient CreateBackend() =>
        DispatchProxy.Create<IBackendClient, V1MustNotBeCalledBackend>();

    private sealed class ConflictPortal(
        Func<ClientPortalSnapshot>? refresh = null,
        Exception? refreshError = null,
        string resumeDetail = ExactConflictDetail) : IV2ClientPortalGateway
    {
        public Exception? ActiveRefreshError { get; set; } = refreshError;

        public Task<ClientPortalSnapshot> ResumePortalAsync(
            string deviceId,
            string sessionId,
            string clientId,
            CancellationToken cancellationToken = default,
            IOfflineSnapshotSignatureVerifier? signatureVerifier = null) =>
            throw new RpcException(new Status(StatusCode.AlreadyExists, resumeDetail));

        public Task<ClientPortalSnapshot> RefreshAsync(
            string deviceId,
            int limit = 50,
            CancellationToken cancellationToken = default,
            IOfflineSnapshotSignatureVerifier? signatureVerifier = null)
        {
            if (ActiveRefreshError is not null)
                return Task.FromException<ClientPortalSnapshot>(ActiveRefreshError);
            return Task.FromResult(refresh is not null
                ? refresh()
                : throw new InvalidOperationException("Refresh result is not configured"));
        }

        public Task CancelMinuteBonusAsync(V2MinuteBonusRequest request, CancellationToken cancellationToken = default) => throw new NotSupportedException();
        public Task<BonusGameQuote> QuoteMinuteBonusAsync(V2MinuteBonusRequest request, CancellationToken cancellationToken = default) => throw new NotSupportedException();
        public Task<V2MinuteBonusGrant> EnableMinuteBonusAsync(V2MinuteBonusRequest request,
            IOfflineSnapshotSignatureVerifier signatureVerifier, CancellationToken cancellationToken = default) =>
            throw new NotSupportedException();
        public Task<ClientPortalSnapshot> ActivateEntitlementAsync(
            string deviceId, string entitlementId, CancellationToken cancellationToken = default, IOfflineSnapshotSignatureVerifier? signatureVerifier = null) =>
            throw new NotSupportedException();
        public Task<ClientPortalSnapshot> PurchaseEntitlementAsync(
            string deviceId, string tariffId, string idempotencyKey,
            IOfflineSnapshotSignatureVerifier signatureVerifier, CancellationToken cancellationToken = default,
            BonusPurchaseConfirmation? bonusConfirmation = null) =>
            throw new NotSupportedException();
        public Task<BonusGameQuote> QuoteEntitlementAsync(
            string deviceId, string tariffId, bool useBonus, CancellationToken cancellationToken = default) =>
            throw new NotSupportedException();
    }

    private sealed class ReloadingGateway(V2LocalSessionLedger ledger) : IV2OfflineSessionGateway
    {
        public List<(string DeviceId, string SessionId, string ClientId)> StoppedSessions { get; } = [];

        public Task<V2OfflineLoginResult> LoginAsync(
            string identifier, string password, string deviceId, string idempotencyKey,
            IOfflineSnapshotSignatureVerifier signatureVerifier, CancellationToken cancellationToken = default) =>
            Task.FromResult(new V2OfflineLoginResult(ledger, false, null));

        public Task<V2OfflineLoginResult> RegisterAsync(
            string nickname, string phone, string password, string deviceId, string idempotencyKey,
            IOfflineSnapshotSignatureVerifier signatureVerifier, CancellationToken cancellationToken = default) =>
            Task.FromResult(new V2OfflineLoginResult(ledger, false, null));

        public Task ChangePasswordAsync(
            string newPassword, string deviceId, string resetToken, CancellationToken cancellationToken = default) =>
            Task.CompletedTask;

        public Task StopSessionAsync(
            string deviceId, string sessionId, string clientId, CancellationToken cancellationToken = default)
        {
            StoppedSessions.Add((deviceId, sessionId, clientId));
            return Task.CompletedTask;
        }
    }

    private sealed class InMemoryLedgerStore : IV2LocalLedgerStore
    {
        private V2LocalLedgerStorageSnapshot? _snapshot;

        public Task<V2LocalLedgerStorageSnapshot?> ReadAsync(
            CancellationToken cancellationToken = default) => Task.FromResult(_snapshot);

        public Task WriteAsync(
            V2LocalLedgerStorageSnapshot snapshot,
            CancellationToken cancellationToken = default,
            Func<bool>? canCommit = null)
        {
            if (canCommit is not null && !canCommit())
                throw new V2LocalLedgerCommitRejectedException();
            _snapshot = snapshot;
            return Task.CompletedTask;
        }
    }

    private sealed class AcceptingVerifier : IOfflineSnapshotSignatureVerifier
    {
        public bool Verify(string signingKeyId, ReadOnlyMemory<byte> payload, ReadOnlyMemory<byte> signature) => true;
    }

    private sealed class Credentials : IAccessCredentialVerifier
    {
        public bool IsUserAccessConfigured => true;
        public bool IsManagerAccessConfigured => true;
        public bool VerifyUserAccess(string accessCode) => true;
        public bool VerifyManagerPassword(string password) => true;
        public void UpdateManagerPasswordVerifier(string verifier) { }
    }

    private class V1MustNotBeCalledBackend : DispatchProxy
    {
        public WorkstationHeartbeatSnapshot? Heartbeat { get; set; }

        protected override object? Invoke(MethodInfo? targetMethod, object?[]? args)
        {
            if (targetMethod?.Name == nameof(IClientPortalGateway.Logout))
                return null;
            if (targetMethod?.Name == nameof(IBackendClient.SendHeartbeatAsync) && Heartbeat is { } heartbeat)
                return Task.FromResult(heartbeat);
            if (targetMethod?.ReturnType == typeof(ValueTask))
                return ValueTask.CompletedTask;
            throw new InvalidOperationException($"V1 backend must not be called: {targetMethod?.Name}");
        }
    }
}
