using System.Buffers.Binary;
using System.Net;
using System.Reflection;
using GameClub.Client.Application;
using GameClub.Client.Application.Ports;
using GameClub.Client.Avalonia;
using GameClub.Client.Contracts.Events.V2;
using GameClub.Client.Domain;
using GameClub.Client.Infrastructure;
using GameClub.Client.Presentation;
using Google.Protobuf;
using Google.Protobuf.WellKnownTypes;
using Grpc.Core;
using Microsoft.AspNetCore.Builder;
using Microsoft.AspNetCore.Hosting;
using Microsoft.AspNetCore.Http;
using Microsoft.AspNetCore.Server.Kestrel.Core;
using Microsoft.Extensions.Logging;
using Xunit;

namespace GameClub.Client.Tests;

[Collection(nameof(HeadlessUi))]
public sealed class PortalTaskDisplayTests(HeadlessUi ui)
{
    private const BindingFlags Private = BindingFlags.Instance | BindingFlags.NonPublic;

    [Fact]
    public Task RepeatableTaskShowsRemainderAwardedBonusAndKeepsWalletUnchanged() => ui.Run(() =>
    {
        var vm = (MainViewModel)new MainWindow().DataContext!;
        vm.ApplyHeartbeatConnectionState(ClientConnectionState.Online);
        var wallet = new ClientBonusWallet(1234, 1100, 134, 5);
        var task = CreateTask(
            title: "Игровые часы",
            condition: "Играйте 20 часов",
            progress: 300,
            threshold: 1200,
            repeatable: true,
            reward: 10000,
            awarded: 20000,
            awardCount: 2);
        SetPortalSnapshot(vm, CreateSnapshot(tasks: [], wallet: wallet));
        var bonusAmount = vm.PortalBonusAmountSummary;
        var bonusSummary = vm.PortalBonusSummary;

        SetPortalSnapshot(vm, CreateSnapshot(tasks: [task], wallet: wallet));

        Assert.True(vm.ArePortalTasksVisible);
        var row = Assert.Single(vm.PortalTaskRows);
        Assert.Equal("Игровые часы", row.Title);
        Assert.Equal("Играйте 20 часов", row.ConditionSummary);
        Assert.Equal("Остаток: 5 ч из 20 ч", row.ProgressSummary);
        Assert.Equal("Награда: 100,00 ₽ · получено 200,00 ₽ (2×)", row.RewardSummary);
        Assert.Equal("Бонусы: 12,34 ₽", vm.PortalBonusAmountSummary);
        Assert.Equal(
            "Доступно бонусов: 11,00 ₽\nОжидает начисления: 0,05 ₽\nРезерв для игры: 1,34 ₽",
            vm.PortalBonusSummary);
        Assert.Equal(bonusAmount, vm.PortalBonusAmountSummary);
        Assert.Equal(bonusSummary, vm.PortalBonusSummary);
    });

    [Fact]
    public Task TaskRowsShowConditionAndDeadlineOrNoDeadline() => ui.Run(() =>
    {
        var vm = (MainViewModel)new MainWindow().DataContext!;
        vm.ApplyHeartbeatConnectionState(ClientConnectionState.Online);
        SetPortalSnapshot(vm, CreateSnapshot(tasks:
        [
            CreateTask(id: "no-deadline", condition: "Играйте в выходные", deadline: ""),
            CreateTask(
                id: "deadline",
                condition: "Загляните в клуб",
                deadline: "2026-12-31T21:00:00Z"),
        ]));

        var rows = vm.PortalTaskRows;
        Assert.Equal(2, rows.Count);
        Assert.Equal("Играйте в выходные", rows[0].ConditionSummary);
        Assert.Equal("Без срока", rows[0].DeadlineSummary);
        Assert.Equal("Загляните в клуб", rows[1].ConditionSummary);
        Assert.StartsWith("Срок: ", rows[1].DeadlineSummary);
    });

    [Fact]
    public Task OfflineConnectionLatchesTasksStaleUntilFreshSnapshot() => ui.Run(() =>
    {
        var vm = (MainViewModel)new MainWindow().DataContext!;
        SetPortalSnapshot(vm, CreateSnapshot(tasks: [CreateTask()]));
        vm.ApplyHeartbeatConnectionState(ClientConnectionState.Online);
        Assert.False(vm.IsTasksStale);
        Assert.Equal(string.Empty, vm.TasksStaleSummary);

        vm.ApplyHeartbeatConnectionState(ClientConnectionState.Offline);

        Assert.True(vm.ArePortalTasksVisible);
        Assert.True(vm.IsTasksStale);
        Assert.Contains("устарели", vm.TasksStaleSummary);

        vm.ApplyHeartbeatConnectionState(ClientConnectionState.Online);
        Assert.True(vm.ArePortalTasksVisible);
        Assert.True(vm.IsTasksStale);
        Assert.Contains("устарели", vm.TasksStaleSummary);

        SetPortalSnapshot(vm, CreateSnapshot(tasks: [CreateTask()]));
        Assert.False(vm.IsTasksStale);
        Assert.Equal(string.Empty, vm.TasksStaleSummary);
    });

    [Fact]
    public Task DelayedRefreshForPreviousClientIsDiscardedAfterClientChangeAndLogout() => ui.Run(async () =>
    {
        var portal = new RefreshProxy();
        await using var vm = new MainViewModel(
            new ClientSessionCoordinator(portal.Proxy),
            new Credentials(),
            deviceId: "device-01");
        vm.ApplyHeartbeatConnectionState(ClientConnectionState.Online);
        vm.UserAccessCode = "4826";
        Assert.True(vm.TryUnlockUser());
        SetPortalSnapshot(vm, CreateSnapshot(clientId: "client-a", tasks: [CreateTask(title: "A")]));

        var pendingForA = new TaskCompletionSource<ClientPortalSnapshot>();
        portal.Pending = pendingForA;
        var refreshA = vm.RefreshPortalAsync();
        SetPortalSnapshot(vm, CreateSnapshot(clientId: "client-b", tasks: [CreateTask(title: "B")]));
        pendingForA.SetResult(CreateSnapshot(clientId: "client-a", tasks: [CreateTask(title: "A delayed")]));
        await refreshA;
        var row = Assert.Single(vm.PortalTaskRows);
        Assert.Equal("B", row.Title);

        var pendingForB = new TaskCompletionSource<ClientPortalSnapshot>();
        portal.Pending = pendingForB;
        var refreshB = vm.RefreshPortalAsync();
        vm.LockClient();
        pendingForB.SetResult(CreateSnapshot(clientId: "client-b", tasks: [CreateTask(title: "B delayed")]));
        await refreshB;
        Assert.False(vm.ArePortalTasksVisible);
        Assert.Empty(vm.PortalTaskRows);
    });

    [Fact]
    public Task DelayedActivationForPreviousClientDoesNotReplaceNewClientTasks() => ui.Run(async () =>
    {
        var ledger = new V2LocalLedgerCoordinator(new ThrowingLedgerStore());
        var portal = new V2PortalGateway();
        await using var vm = new MainViewModel(
            new ClientSessionCoordinator(new RefreshProxy().Proxy),
            new Credentials(),
            deviceId: "device-01",
            v2OfflineLogin: new V2OfflineLoginCoordinator(new OfflineGatewayStub(), ledger),
            v2Ledger: ledger,
            v2MinuteRunner: new V2MinuteLedgerRunner(ledger),
            v2SignatureVerifier: new AcceptingVerifier(),
            v2ClientPortal: portal);
        vm.ApplyHeartbeatConnectionState(ClientConnectionState.Online);
        SetPortalSnapshot(vm, CreateSnapshot(
            clientId: "client-a",
            tasks: [CreateTask(title: "A")],
            entitlements: [CreateQueuedEntitlement()]));
        var pendingActivation = new TaskCompletionSource<ClientPortalSnapshot>();
        portal.PendingActivation = pendingActivation;
        var activation = vm.ActivateFirstPortalEntitlementAsync();

        vm.LockClient();
        SetPortalSnapshot(vm, CreateSnapshot(clientId: "client-b", tasks: [CreateTask(title: "B")]));
        pendingActivation.SetResult(CreateSnapshot(
            clientId: "client-a",
            tasks: [CreateTask(title: "A activated")],
            activePackage: CreateLedger("00000000-0000-0000-0000-000000000001")));
        await activation;

        Assert.True(vm.ArePortalTasksVisible);
        Assert.Equal("B", Assert.Single(vm.PortalTaskRows).Title);
    });

    [Fact]
    public Task DelayedV2ResumeForPreviousClientIsDiscardedAndRefreshKeepsNewClientTasks() => ui.Run(async () =>
    {
        var portal = new V2PortalGateway();
        var ledger = new V2LocalLedgerCoordinator(new ThrowingLedgerStore());
        await using var vm = new MainViewModel(
            new ClientSessionCoordinator(new RefreshProxy().Proxy),
            new Credentials(),
            deviceId: "device-01",
            v2OfflineLogin: new V2OfflineLoginCoordinator(new OfflineGatewayStub(), ledger),
            v2Ledger: ledger,
            v2MinuteRunner: new V2MinuteLedgerRunner(ledger),
            v2SignatureVerifier: new AcceptingVerifier(),
            v2ClientPortal: portal);
        vm.ApplyHeartbeatConnectionState(ClientConnectionState.Online);
        OpenV2Session(vm, CreateLedger("00000000-0000-0000-0000-000000000001"));
        var pendingResume = new TaskCompletionSource<ClientPortalSnapshot>();
        portal.PendingResume = pendingResume;
        var resume = vm.RefreshPortalAsync();

        vm.LockClient();
        OpenV2Session(vm, CreateLedger("00000000-0000-0000-0000-000000000002"));
        SetPortalSnapshot(vm, CreateSnapshot(clientId: "client-b", tasks: [CreateTask(title: "B")]));
        pendingResume.SetResult(CreateSnapshot(clientId: "client-a", tasks: [CreateTask(title: "A")]));
        await resume;
        Assert.Equal("B", Assert.Single(vm.PortalTaskRows).Title);

        portal.Snapshot = CreateSnapshot(clientId: "wrong-client", tasks: [CreateTask(title: "Wrong")]);
        await vm.RefreshPortalAsync();
        Assert.Equal("B", Assert.Single(vm.PortalTaskRows).Title);

        portal.Snapshot = CreateSnapshot(clientId: "client-b", tasks: [CreateTask(title: "B refreshed")]);
        await vm.RefreshPortalAsync();
        Assert.Equal("B refreshed", Assert.Single(vm.PortalTaskRows).Title);
    });

    [Fact]
    public async Task DelayedResumeForPreviousClientDoesNotOverwritePortalToken()
    {
        const string service = "/gameclub.events.v2.OfflineSessionService";
        var clientA = Guid.NewGuid().ToString();
        var sessionA = Guid.NewGuid().ToString();
        var clientB = Guid.NewGuid().ToString();
        var resumeStarted = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        var releaseResume = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        var refreshTokens = new List<string>();
        var loginSnapshot = new SignedOfflineSessionSnapshot
        {
            Payload = new OfflineSessionSnapshotPayload
            {
                SnapshotId = Guid.NewGuid().ToString(),
                SchemaVersion = 1,
                SnapshotVersion = 1,
                IssuedAt = Timestamp.FromDateTime(DateTime.UtcNow),
                ClientId = clientB,
                SessionId = Guid.NewGuid().ToString(),
                DeviceId = "device-01",
            },
            SigningKeyId = "club-key",
            Signature = ByteString.CopyFrom([1]),
            PortalAccessToken = "token-b",
        };
        await using var app = CreateLoopbackServer();
        app.MapPost($"{service}/Login", async context =>
        {
            var request = await ReadGrpcRequestAsync(context, LoginOfflineSessionRequest.Parser);
            Assert.Equal("login-b", request.IdempotencyKey);
            await WriteGrpcResponseAsync(context, loginSnapshot);
        });
        app.MapPost($"{service}/ResumePortal", async context =>
        {
            var request = await ReadGrpcRequestAsync(context, ResumeOfflinePortalRequest.Parser);
            Assert.Equal(clientA, request.ClientId);
            resumeStarted.TrySetResult();
            await releaseResume.Task.WaitAsync(context.RequestAborted);
            await WriteGrpcResponseAsync(context, new ResumeOfflinePortalResponse
            {
                ClientId = request.ClientId,
                PortalAccessToken = "token-a",
                PortalAccessExpiresIn = 60,
            });
        });
        app.MapPost($"{service}/GetPortalSnapshot", async context =>
        {
            await ReadGrpcRequestAsync(context, GetOfflinePortalSnapshotRequest.Parser);
            var authorization = context.Request.Headers.Authorization.ToString();
            lock (refreshTokens)
            {
                refreshTokens.Add(authorization);
            }
            var isClientB = authorization == "Bearer token-b";
            var response = new OfflinePortalSnapshot
            {
                ClientId = isClientB ? clientB : clientA,
                Nickname = isClientB ? "B" : "A",
                Phone = "",
            };
            response.Tasks.Add(new OfflinePortalTask
            {
                Id = isClientB ? "task-b" : "task-a",
                Title = isClientB ? "B" : "A",
                ConditionSummary = "Условие",
                ProgressUnit = "minutes",
                ProgressValue = 0,
                ThresholdValue = 60,
                Repeatable = false,
                DeadlineAt = "",
                RewardBonusCents = 10000,
                AwardedBonusCents = 0,
                AwardCount = 0,
            });
            await WriteGrpcResponseAsync(context, response);
        });
        await app.StartAsync();
        await using var client = new V2GrpcBackendClient(
            new Uri(Assert.Single(app.Urls)),
            new TestTokenProvider());

        var resume = client.ResumePortalAsync(
            "device-01",
            sessionA,
            clientA,
            signatureVerifier: new AcceptingVerifier());
        await resumeStarted.Task.WaitAsync(TimeSpan.FromSeconds(10));
        var login = await client.LoginAsync(
            "B",
            "password",
            "device-01",
            "login-b",
            new AcceptingVerifier());
        Assert.NotNull(login.Ledger);

        releaseResume.TrySetResult();
        await Assert.ThrowsAsync<OperationCanceledException>(() => resume);
        lock (refreshTokens)
        {
            Assert.Empty(refreshTokens);
        }
        var refreshed = await client.RefreshAsync("device-01");
        Assert.Equal("B", Assert.Single(refreshed.Tasks!).Title);
        lock (refreshTokens)
        {
            Assert.Equal("Bearer token-b", Assert.Single(refreshTokens));
        }
    }

    [Fact]
    public async Task DelayedResumeAfterV2ExitDoesNotWriteTokenOrRequestSnapshot()
    {
        const string service = "/gameclub.events.v2.OfflineSessionService";
        var clientA = Guid.NewGuid().ToString();
        var sessionA = Guid.NewGuid().ToString();
        var resumeStarted = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        var releaseResume = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        var refreshTokens = new List<string>();
        await using var app = CreateLoopbackServer();
        app.MapPost($"{service}/ResumePortal", async context =>
        {
            var request = await ReadGrpcRequestAsync(context, ResumeOfflinePortalRequest.Parser);
            Assert.Equal(clientA, request.ClientId);
            resumeStarted.TrySetResult();
            await releaseResume.Task.WaitAsync(context.RequestAborted);
            await WriteGrpcResponseAsync(context, new ResumeOfflinePortalResponse
            {
                ClientId = request.ClientId,
                PortalAccessToken = "token-a",
                PortalAccessExpiresIn = 60,
            });
        });
        app.MapPost($"{service}/StopSession", async context =>
        {
            await ReadGrpcRequestAsync(context, StopOfflineSessionRequest.Parser);
            await WriteGrpcResponseAsync(context, new Empty());
        });
        app.MapPost($"{service}/GetPortalSnapshot", async context =>
        {
            await ReadGrpcRequestAsync(context, GetOfflinePortalSnapshotRequest.Parser);
            lock (refreshTokens)
            {
                refreshTokens.Add(context.Request.Headers.Authorization.ToString());
            }
            await WriteGrpcResponseAsync(context, new OfflinePortalSnapshot
            {
                ClientId = clientA,
                Nickname = "A",
                Phone = "",
            });
        });
        await app.StartAsync();
        await using var client = new V2GrpcBackendClient(
            new Uri(Assert.Single(app.Urls)),
            new TestTokenProvider());
        var store = new InMemoryLedgerStore();
        var ledger = new V2LocalLedgerCoordinator(store);
        var saved = V2LocalSessionLedger.Create(
            1,
            Guid.Parse(clientA),
            Guid.Parse(sessionA),
            "device-01",
            null,
            0,
            0,
            5,
            [],
            []);
        await ledger.InitializeAsync(saved);
        await using var vm = new MainViewModel(
            new ClientSessionCoordinator(client),
            new Credentials(),
            deviceId: "device-01",
            v2OfflineLogin: new V2OfflineLoginCoordinator(client, ledger),
            v2Ledger: ledger,
            v2MinuteRunner: new V2MinuteLedgerRunner(ledger),
            v2SignatureVerifier: new AcceptingVerifier());
        OpenV2Session(vm, saved);

        var resume = client.ResumePortalAsync(
            "device-01",
            sessionA,
            clientA,
            signatureVerifier: new AcceptingVerifier());
        await resumeStarted.Task.WaitAsync(TimeSpan.FromSeconds(10));
        Assert.True(await vm.StopActiveSessionAsync());

        releaseResume.TrySetResult();
        await Assert.ThrowsAsync<OperationCanceledException>(() => resume);
        lock (refreshTokens)
        {
            Assert.Empty(refreshTokens);
        }
        await Assert.ThrowsAsync<DeviceAuthenticationRequiredException>(
            () => client.RefreshAsync("device-01"));
    }

    [Fact]
    public Task RefreshPortalAsyncUpdatesLiveProgressAndAwardWithoutLocalAccrual() => ui.Run(async () =>
    {
        var activeLedger = V2LocalSessionLedger.Create(
            1,
            Guid.Parse("00000000-0000-0000-0000-000000000001"),
            Guid.NewGuid(),
            "device-01",
            null,
            0,
            0,
            5,
            [],
            []);
        var ledger = new V2LocalLedgerCoordinator(new ThrowingLedgerStore());
        var portal = new V2PortalGateway();
        await using var vm = new MainViewModel(
            new ClientSessionCoordinator(new RefreshProxy().Proxy),
            new Credentials(),
            deviceId: "device-01",
            v2OfflineLogin: new V2OfflineLoginCoordinator(new OfflineGatewayStub(), ledger),
            v2Ledger: ledger,
            v2MinuteRunner: new V2MinuteLedgerRunner(ledger),
            v2SignatureVerifier: new AcceptingVerifier(),
            v2ClientPortal: portal);
        vm.ApplyHeartbeatConnectionState(ClientConnectionState.Online);
        OpenV2Session(vm, activeLedger);

        var initialWallet = new ClientBonusWallet(1000, 1000, 0, 0);
        var task = CreateTask(
            title: "Игровые часы",
            condition: "Играйте 20 часов",
            progress: 300,
            threshold: 1200,
            repeatable: true,
            reward: 10000);
        SetPortalSnapshot(vm, CreateSnapshot(
            clientId: "client-1",
            tasks: [task],
            wallet: initialWallet));
        Assert.Equal("Остаток: 5 ч из 20 ч", Assert.Single(vm.PortalTaskRows).ProgressSummary);
        Assert.Equal("Бонусы: 10,00 ₽", vm.PortalBonusAmountSummary);

        portal.Snapshot = CreateSnapshot(
            clientId: "client-1",
            tasks: [task with { ProgressValue = 600 }],
            wallet: initialWallet,
            activePackage: activeLedger);
        await vm.RefreshPortalAsync();

        Assert.False(vm.IsTasksStale);
        var liveRow = Assert.Single(vm.PortalTaskRows);
        Assert.Equal("Остаток: 10 ч из 20 ч", liveRow.ProgressSummary);
        Assert.Equal("Награда: 100,00 ₽", liveRow.RewardSummary);
        Assert.Equal("Бонусы: 10,00 ₽", vm.PortalBonusAmountSummary);

        portal.Snapshot = CreateSnapshot(
            clientId: "client-1",
            tasks: [task with { ProgressValue = 1200 }],
            wallet: initialWallet,
            activePackage: activeLedger);
        await vm.RefreshPortalAsync();

        var thresholdRow = Assert.Single(vm.PortalTaskRows);
        Assert.Equal("Остаток: 20 ч из 20 ч", thresholdRow.ProgressSummary);
        Assert.Equal("Награда: 100,00 ₽", thresholdRow.RewardSummary);
        Assert.Equal("Бонусы: 10,00 ₽", vm.PortalBonusAmountSummary);

        var completedWallet = new ClientBonusWallet(11000, 11000, 0, 0);
        portal.Snapshot = CreateSnapshot(
            clientId: "client-1",
            tasks: [task with { ProgressValue = 300, AwardedBonusCents = 10000, AwardCount = 1 }],
            wallet: completedWallet,
            activePackage: activeLedger);
        await vm.RefreshPortalAsync();

        var completedRow = Assert.Single(vm.PortalTaskRows);
        Assert.Equal("Остаток: 5 ч из 20 ч", completedRow.ProgressSummary);
        Assert.Equal("Награда: 100,00 ₽ · получено 100,00 ₽", completedRow.RewardSummary);
        Assert.Equal("Бонусы: 110,00 ₽", vm.PortalBonusAmountSummary);
        Assert.Equal(
            "Доступно бонусов: 110,00 ₽\nОжидает начисления: 0,00 ₽\nРезерв для игры: 0,00 ₽",
            vm.PortalBonusSummary);
    });

    [Fact]
    public Task LedgerFailureAfterFreshSnapshotKeepsTasksVisibleAndFresh() => ui.Run(async () =>
    {
        var activeLedger = V2LocalSessionLedger.Create(
            1,
            Guid.Parse("00000000-0000-0000-0000-000000000001"),
            Guid.NewGuid(),
            "device-01",
            null,
            0,
            0,
            5,
            [],
            []);
        var ledger = new V2LocalLedgerCoordinator(new ThrowingLedgerStore());
        var portal = new V2PortalGateway
        {
            Snapshot = CreateSnapshot(
                clientId: "client-1",
                tasks: [CreateTask(id: "fresh", title: "Новое задание")],
                activePackage: activeLedger),
        };
        await using var vm = new MainViewModel(
            new ClientSessionCoordinator(new RefreshProxy().Proxy),
            new Credentials(),
            deviceId: "device-01",
            v2OfflineLogin: new V2OfflineLoginCoordinator(new OfflineGatewayStub(), ledger),
            v2Ledger: ledger,
            v2MinuteRunner: new V2MinuteLedgerRunner(ledger),
            v2SignatureVerifier: new AcceptingVerifier(),
            v2ClientPortal: portal);
        vm.ApplyHeartbeatConnectionState(ClientConnectionState.Online);
        typeof(MainViewModel).GetMethod("OpenV2Session", Private)!
            .Invoke(vm, [activeLedger, "Сессия открыта"]);
        SetPortalSnapshot(vm, CreateSnapshot(clientId: "client-1", tasks: [CreateTask(title: "Старое")]));

        await vm.RefreshPortalAsync();

        Assert.True(vm.ArePortalTasksVisible);
        var row = Assert.Single(vm.PortalTaskRows);
        Assert.Equal("Новое задание", row.Title);
        Assert.False(vm.IsTasksStale);
        Assert.Equal(string.Empty, vm.TasksStaleSummary);
    });

    [Fact]
    public Task LargeAwardCountIsDisplayedWithoutOverflow() => ui.Run(() =>
    {
        var vm = (MainViewModel)new MainWindow().DataContext!;
        vm.ApplyHeartbeatConnectionState(ClientConnectionState.Online);
        SetPortalSnapshot(vm, CreateSnapshot(tasks:
        [
            CreateTask(awarded: 20000, awardCount: 2_147_483_648),
        ]));

        var row = Assert.Single(vm.PortalTaskRows);
        Assert.Contains("(2147483648×)", row.RewardSummary);
        Assert.DoesNotContain("-", row.RewardSummary);
    });

    [Fact]
    public Task RefreshErrorMarksTasksStaleAndSuccessfulSnapshotClearsIt() => ui.Run(async () =>
    {
        var portal = new RefreshProxy();
        await using var vm = new MainViewModel(
            new ClientSessionCoordinator(portal.Proxy),
            new Credentials(),
            deviceId: "device-01");
        vm.ApplyHeartbeatConnectionState(ClientConnectionState.Online);
        vm.UserAccessCode = "4826";
        Assert.True(vm.TryUnlockUser());
        var task = CreateTask();
        SetPortalSnapshot(vm, CreateSnapshot(tasks: [task]));
        Assert.False(vm.IsTasksStale);

        portal.Failure = new RpcException(new Status(StatusCode.Unavailable, "portal unavailable"));
        await vm.RefreshPortalAsync();
        Assert.True(vm.ArePortalTasksVisible);
        Assert.True(vm.IsTasksStale);
        Assert.Contains("устарели", vm.TasksStaleSummary);

        portal.Failure = null;
        portal.Snapshot = CreateSnapshot(tasks: [task]);
        await vm.RefreshPortalAsync();
        Assert.True(vm.ArePortalTasksVisible);
        Assert.False(vm.IsTasksStale);
        Assert.Equal(string.Empty, vm.TasksStaleSummary);
    });

    [Fact]
    public Task ClientChangeAndLockHidePreviousClientTasks() => ui.Run(() =>
    {
        var vm = (MainViewModel)new MainWindow().DataContext!;
        vm.ApplyHeartbeatConnectionState(ClientConnectionState.Online);
        SetPortalSnapshot(vm, CreateSnapshot(clientId: "first", tasks: [CreateTask()]));
        Assert.True(vm.ArePortalTasksVisible);

        SetPortalSnapshot(vm, CreateSnapshot(clientId: "second", tasks: null));
        Assert.False(vm.ArePortalTasksVisible);
        Assert.Empty(vm.PortalTaskRows);

        SetPortalSnapshot(vm, CreateSnapshot(clientId: "second", tasks: [CreateTask()]));
        Assert.True(vm.ArePortalTasksVisible);
        vm.LockClient();
        Assert.False(vm.ArePortalTasksVisible);
        Assert.Empty(vm.PortalTaskRows);
    });

    [Theory]
    [InlineData(false)]
    [InlineData(true)]
    public Task MissingOrEmptyTasksHideBlock(bool emptyList) => ui.Run(() =>
    {
        var vm = (MainViewModel)new MainWindow().DataContext!;
        vm.ApplyHeartbeatConnectionState(ClientConnectionState.Online);
        IReadOnlyList<ClientPortalTask>? tasks = emptyList
            ? Array.Empty<ClientPortalTask>()
            : null;
        SetPortalSnapshot(vm, CreateSnapshot(tasks: tasks));

        Assert.False(vm.ArePortalTasksVisible);
        Assert.Empty(vm.PortalTaskRows);
        Assert.False(vm.IsTasksStale);
        Assert.Equal(string.Empty, vm.TasksStaleSummary);
    });

    [Fact]
    public Task GuestSessionHidesPortalTasks() => ui.Run(() =>
    {
        var vm = (MainViewModel)new MainWindow().DataContext!;
        vm.ApplyHeartbeatConnectionState(ClientConnectionState.Online);
        SetPortalSnapshot(vm, CreateSnapshot(tasks: [CreateTask()]));
        Assert.True(vm.ArePortalTasksVisible);

        var guestLedger = V2LocalSessionLedger.Create(
            1,
            Guid.Empty,
            Guid.NewGuid(),
            "device-01",
            null,
            0,
            0,
            5,
            [],
            [],
            guestName: "Гость",
            guestPaymentId: Guid.NewGuid());
        typeof(MainViewModel).GetMethod("OpenV2Session", Private)!
            .Invoke(vm, [guestLedger, "Гостевая сессия открыта"]);

        Assert.True(vm.IsGuestWidgetVisible);
        Assert.False(vm.ArePortalTasksVisible);
    });

    private static ClientPortalTask CreateTask(
        string id = "task-1",
        string title = "Задание",
        string condition = "Условие",
        string unit = "minutes",
        long progress = 0,
        long threshold = 60,
        bool repeatable = false,
        string deadline = "",
        long reward = 10000,
        long awarded = 0,
        long awardCount = 0) =>
        new(id, title, condition, unit, progress, threshold, repeatable, deadline,
            reward, awarded, awardCount);

    private static ClientPortalSnapshot CreateSnapshot(
        string clientId = "client-1",
        IReadOnlyList<ClientPortalTask>? tasks = null,
        ClientBonusWallet? wallet = null,
        V2LocalSessionLedger? activePackage = null,
        IReadOnlyList<ClientPortalEntitlement>? entitlements = null) =>
        new(clientId, "Игрок", "79990000000", 10000, 12, 0, [], [], [], [],
            entitlements ?? Array.Empty<ClientPortalEntitlement>(), [], [],
            BonusWallet: wallet, ActivePackage: activePackage, Tasks: tasks);

    private static ClientPortalEntitlement CreateQueuedEntitlement() =>
        new("entitlement-1", "tariff-1", null, "queued", 60, 0, 10000, 1, "Пакет",
            "2026-12-01T00:00:00Z", null, false, null, null, null, null, null, "registered");

    private static V2LocalSessionLedger CreateLedger(string clientId) =>
        V2LocalSessionLedger.Create(
            1,
            Guid.Parse(clientId),
            Guid.NewGuid(),
            "device-01",
            null,
            0,
            0,
            5,
            [],
            []);

    private static void OpenV2Session(MainViewModel vm, V2LocalSessionLedger ledger) =>
        typeof(MainViewModel).GetMethod("OpenV2Session", Private)!
            .Invoke(vm, [ledger, "Сессия открыта"]);

    private static WebApplication CreateLoopbackServer()
    {
        var builder = WebApplication.CreateSlimBuilder(new WebApplicationOptions
        {
            Args = [],
            EnvironmentName = "Testing",
            ContentRootPath = Path.GetTempPath(),
        });
        builder.Configuration.Sources.Clear();
        builder.Logging.ClearProviders();
        builder.WebHost.ConfigureKestrel(options =>
            options.Listen(IPAddress.Loopback, 0, listen => listen.Protocols = HttpProtocols.Http2));
        return builder.Build();
    }

    private static async Task<T> ReadGrpcRequestAsync<T>(HttpContext context, MessageParser<T> parser)
        where T : IMessage<T>
    {
        using var buffer = new MemoryStream();
        await context.Request.Body.CopyToAsync(buffer, context.RequestAborted);
        var frame = buffer.ToArray();
        Assert.Equal(0, frame[0]);
        Assert.Equal(frame.Length - 5, BinaryPrimitives.ReadInt32BigEndian(frame.AsSpan(1)));
        return parser.ParseFrom(frame, 5, frame.Length - 5);
    }

    private static async Task WriteGrpcResponseAsync(HttpContext context, IMessage message)
    {
        var body = message.ToByteArray();
        var prefix = new byte[5];
        BinaryPrimitives.WriteInt32BigEndian(prefix.AsSpan(1), body.Length);
        context.Response.ContentType = "application/grpc";
        await context.Response.Body.WriteAsync(prefix, context.RequestAborted);
        await context.Response.Body.WriteAsync(body, context.RequestAborted);
        context.Response.AppendTrailer("grpc-status", "0");
    }

    private static void SetPortalSnapshot(MainViewModel vm, ClientPortalSnapshot snapshot) =>
        typeof(MainViewModel).GetMethod("SetPortalSnapshot", Private)!.Invoke(vm, [snapshot]);

    private sealed class RefreshProxy
    {
        public RefreshProxy()
        {
            Proxy = DispatchProxy.Create<IBackendClient, RefreshDispatchProxy>();
            ((RefreshDispatchProxy)Proxy).Owner = this;
        }

        public IBackendClient Proxy { get; }
        public ClientPortalSnapshot? Snapshot { get; set; }
        public Exception? Failure { get; set; }
        public TaskCompletionSource<ClientPortalSnapshot>? Pending { get; set; }
    }

    private class RefreshDispatchProxy : DispatchProxy
    {
        public RefreshProxy Owner { get; set; } = null!;

        protected override object? Invoke(MethodInfo? targetMethod, object?[]? args)
        {
            if (targetMethod?.Name == nameof(IClientPortalGateway.Logout))
            {
                return null;
            }
            if (targetMethod?.Name == nameof(IClientPortalGateway.RefreshAsync))
            {
                if (Owner.Pending is { } pending)
                {
                    return pending.Task;
                }
                return Owner.Failure is { } failure
                    ? Task.FromException<ClientPortalSnapshot>(failure)
                    : Task.FromResult(Owner.Snapshot!);
            }
            if (targetMethod?.ReturnType == typeof(ValueTask))
            {
                return ValueTask.CompletedTask;
            }
            throw new InvalidOperationException($"Unexpected backend call: {targetMethod?.Name}");
        }
    }

    private sealed class V2PortalGateway : IV2ClientPortalGateway
    {
        public ClientPortalSnapshot? Snapshot { get; set; }
        public TaskCompletionSource<ClientPortalSnapshot>? PendingResume { get; set; }
        public TaskCompletionSource<ClientPortalSnapshot>? PendingActivation { get; set; }

        public Task CancelMinuteBonusAsync(
            V2MinuteBonusRequest request,
            CancellationToken cancellationToken = default) => throw new NotSupportedException();

        public Task<BonusGameQuote> QuoteMinuteBonusAsync(
            V2MinuteBonusRequest request,
            CancellationToken cancellationToken = default) => throw new NotSupportedException();

        public Task<V2MinuteBonusGrant> EnableMinuteBonusAsync(
            V2MinuteBonusRequest request,
            IOfflineSnapshotSignatureVerifier signatureVerifier,
            CancellationToken cancellationToken = default) => throw new NotSupportedException();

        public Task<ClientPortalSnapshot> ResumePortalAsync(
            string deviceId,
            string sessionId,
            string clientId,
            CancellationToken cancellationToken = default,
            IOfflineSnapshotSignatureVerifier? signatureVerifier = null) =>
            PendingResume is { } pending
                ? pending.Task
                : throw new NotSupportedException();

        public Task<ClientPortalSnapshot> RefreshAsync(
            string deviceId,
            int limit = 50,
            CancellationToken cancellationToken = default,
            IOfflineSnapshotSignatureVerifier? signatureVerifier = null) =>
            Task.FromResult(Snapshot!);

        public Task<ClientPortalSnapshot> ActivateEntitlementAsync(
            string deviceId,
            string entitlementId,
            CancellationToken cancellationToken = default,
            IOfflineSnapshotSignatureVerifier? signatureVerifier = null) =>
            PendingActivation is { } pending
                ? pending.Task
                : throw new NotSupportedException();

        public Task<ClientPortalSnapshot> PurchaseEntitlementAsync(
            string deviceId,
            string tariffId,
            string idempotencyKey,
            IOfflineSnapshotSignatureVerifier signatureVerifier,
            CancellationToken cancellationToken = default,
            BonusPurchaseConfirmation? bonusConfirmation = null) => throw new NotSupportedException();

        public Task<BonusGameQuote> QuoteEntitlementAsync(
            string deviceId,
            string tariffId,
            bool useBonus,
            CancellationToken cancellationToken = default) => throw new NotSupportedException();
    }

    private sealed class OfflineGatewayStub : IV2OfflineSessionGateway
    {
        public Task<V2OfflineLoginResult> RegisterAsync(
            string nickname,
            string phone,
            string password,
            string deviceId,
            string idempotencyKey,
            IOfflineSnapshotSignatureVerifier signatureVerifier,
            CancellationToken cancellationToken = default) => throw new NotSupportedException();

        public Task<V2OfflineLoginResult> LoginAsync(
            string identifier,
            string password,
            string deviceId,
            string idempotencyKey,
            IOfflineSnapshotSignatureVerifier signatureVerifier,
            CancellationToken cancellationToken = default) => throw new NotSupportedException();

        public Task ChangePasswordAsync(
            string newPassword,
            string deviceId,
            string resetToken,
            CancellationToken cancellationToken = default) => throw new NotSupportedException();

        public Task StopSessionAsync(
            string deviceId,
            string sessionId,
            string clientId,
            CancellationToken cancellationToken = default) => throw new NotSupportedException();
    }

    private sealed class ThrowingLedgerStore : IV2LocalLedgerStore
    {
        public Task<V2LocalLedgerStorageSnapshot?> ReadAsync(
            CancellationToken cancellationToken = default) =>
            Task.FromException<V2LocalLedgerStorageSnapshot?>(new IOException("ledger unavailable"));

        public Task WriteAsync(
            V2LocalLedgerStorageSnapshot snapshot,
            CancellationToken cancellationToken = default,
            Func<bool>? canCommit = null) =>
            Task.FromException(new IOException("ledger unavailable"));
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
            {
                throw new V2LocalLedgerCommitRejectedException();
            }
            _snapshot = snapshot;
            return Task.CompletedTask;
        }
    }

    private sealed class TestTokenProvider : ITokenProvider
    {
        public ValueTask<string?> GetAccessTokenAsync(CancellationToken cancellationToken = default) =>
            ValueTask.FromResult<string?>("device-token");
    }

    private sealed class AcceptingVerifier : IOfflineSnapshotSignatureVerifier
    {
        public bool Verify(
            string signingKeyId,
            ReadOnlyMemory<byte> payload,
            ReadOnlyMemory<byte> signature) => true;
    }

    private sealed class Credentials : IAccessCredentialVerifier
    {
        public bool IsUserAccessConfigured => true;
        public bool IsManagerAccessConfigured => true;
        public bool VerifyUserAccess(string accessCode) => true;
        public bool VerifyManagerPassword(string password) => true;
        public void UpdateManagerPasswordVerifier(string verifier) { }
    }
}
