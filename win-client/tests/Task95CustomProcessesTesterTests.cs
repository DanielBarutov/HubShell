using System.Reflection;
using System.Security.Cryptography;
using System.Text;
using System.Text.Json;
using GameClub.Client.Application;
using GameClub.Client.Application.Ports;
using GameClub.Client.Contracts.Events.V2;
using GameClub.Client.Domain;
using GameClub.Client.Infrastructure;
using GameClub.Client.Presentation;
using Xunit;

namespace GameClub.Client.Tests;

/// <summary>
/// Независимые проверки каталога своих процессов и тракера V2 на границах контракта TASK-95.
/// </summary>
public sealed class Task95CustomProcessesTesterTests
{
    private const string CustomKey = "custom-0123456789abcdef";
    private const string OtherKey = "custom-fedcba9876543210";
    private static readonly DateTimeOffset T0 = DateTimeOffset.Parse("2026-12-24T10:00:00Z");
    private static readonly DateTimeOffset T1 = T0.AddSeconds(60);
    private static readonly DateTimeOffset T2 = T1.AddSeconds(60);
    private static readonly DateTimeOffset T3 = T2.AddSeconds(60);
    private static readonly DateTimeOffset T4 = T3.AddSeconds(60);
    private static readonly DateTimeOffset T5 = T4.AddSeconds(60);

    /// <summary>
    /// Проверяет нормализацию имён процессов (.exe, регистр, пробелы) и обрезку ключа правила.
    /// </summary>
    [Fact]
    public void CatalogNormalizesProcessNamesAndTrimsGameKey()
    {
        var catalog = new GameProcessCatalog();
        catalog.UpdateCustom([
            new CustomGameProcessSnapshot($"  {CustomKey}  ", "  PUBG  "),
            new CustomGameProcessSnapshot(OtherKey, "my-custom"),
        ]);

        Assert.Equal(CustomKey, catalog.GameKeyForProcess("pubg"));
        Assert.Equal(CustomKey, catalog.GameKeyForProcess("PUBG.EXE"));
        Assert.Equal(CustomKey, catalog.GameKeyForProcess("  pubg.exe  "));
        Assert.Equal(OtherKey, catalog.GameKeyForProcess("my-custom.exe"));
        Assert.Equal(OtherKey, catalog.GameKeyForProcess("MY-CUSTOM"));
        Assert.True(catalog.IsKnown(CustomKey));
        Assert.True(catalog.IsKnown(OtherKey));
        Assert.False(catalog.IsKnown("custom-0000000000000000"));
    }

    /// <summary>
    /// Проверяет, что встроенные игры имеют приоритет над правилами с тем же именем процесса.
    /// </summary>
    [Fact]
    public void KnownGamesWinOverCustomRulesForTheSameProcess()
    {
        var catalog = new GameProcessCatalog();
        catalog.UpdateCustom([
            new CustomGameProcessSnapshot(CustomKey, "TslGame.exe"),
            new CustomGameProcessSnapshot(OtherKey, "tslgame"),
            new CustomGameProcessSnapshot("custom-1111111111111111", "cs2.exe"),
        ]);

        Assert.Equal("pubg", catalog.GameKeyForProcess("TslGame.exe"));
        Assert.Equal("pubg", catalog.GameKeyForProcess("TSLGAME"));
        Assert.Equal("cs2", catalog.GameKeyForProcess("CS2.EXE"));
        Assert.True(catalog.IsKnown("pubg"));
        Assert.True(catalog.IsKnown("cs2"));
    }

    /// <summary>
    /// Проверяет, что полная замена пустым списком снимает свои правила, но не встроенные игры.
    /// </summary>
    [Fact]
    public void EmptyReplacementClearsCustomRulesAndKeepsBuiltIns()
    {
        var catalog = new GameProcessCatalog();
        catalog.UpdateCustom([new CustomGameProcessSnapshot(CustomKey, "pubg.exe")]);
        Assert.Equal(CustomKey, catalog.GameKeyForProcess("pubg.exe"));

        catalog.UpdateCustom([]);

        Assert.False(catalog.IsKnown(CustomKey));
        Assert.Null(catalog.GameKeyForProcess("pubg.exe"));
        Assert.Equal("pubg", catalog.GameKeyForProcess("TslGame.exe"));
        Assert.Equal("cs2", catalog.GameKeyForProcess("cs2.exe"));
    }

    /// <summary>
    /// Проверяет, что пустые и некорректные записи игнорируются без потери корректных правил.
    /// </summary>
    [Fact]
    public void MalformedRulesAreIgnoredWithoutDiscardingValidRules()
    {
        var catalog = new GameProcessCatalog();
        catalog.UpdateCustom([
            new CustomGameProcessSnapshot("  ", "bad1.exe"),
            new CustomGameProcessSnapshot("", "bad2.exe"),
            new CustomGameProcessSnapshot(CustomKey, "   "),
            new CustomGameProcessSnapshot(OtherKey, ""),
            new CustomGameProcessSnapshot(CustomKey, "pubg.exe"),
        ]);

        Assert.True(catalog.IsKnown(CustomKey));
        Assert.Equal(CustomKey, catalog.GameKeyForProcess("pubg.exe"));
        Assert.Null(catalog.GameKeyForProcess("bad1.exe"));
        Assert.Null(catalog.GameKeyForProcess("bad2.exe"));
        Assert.False(catalog.IsKnown(""));
        Assert.False(catalog.IsKnown(null));
    }

    /// <summary>
    /// Проверяет, что перезаписанное правило не оставляет отключённый ключ известным.
    /// </summary>
    [Fact]
    public void ReplacedProcessNameDoesNotLeaveStaleCustomKeyKnown()
    {
        var catalog = new GameProcessCatalog();
        catalog.UpdateCustom([
            new CustomGameProcessSnapshot(CustomKey, "pubg.exe"),
            new CustomGameProcessSnapshot(OtherKey, "PUBG.EXE"),
        ]);

        Assert.Equal(OtherKey, catalog.GameKeyForProcess("pubg.exe"));
        Assert.True(catalog.IsKnown(OtherKey));
        // Дефект: UpdateCustom добавляет ключ перезаписанного правила в _customKeys.
        Assert.False(catalog.IsKnown(CustomKey));
    }

    /// <summary>
    /// Проверяет потокобезопасность parallel UpdateCustom и чтения: не бывает разорванного набора правил.
    /// </summary>
    [Fact]
    public async Task ConcurrentUpdateCustomAndReadsNeverExposeTornRules()
    {
        var catalog = new GameProcessCatalog();
        var sets = Enumerable.Range(0, 4)
            .Select(index => new[] { new CustomGameProcessSnapshot($"custom-{index:x16}", $"game{index}.exe") })
            .ToArray();
        var expectedByProcess = sets.ToDictionary(set => set[0].ProcessName, set => set[0].GameKey);
        using var start = new ManualResetEventSlim(false);

        var workers = new List<Task>();
        foreach (var set in sets)
        {
            workers.Add(Task.Run(() =>
            {
                start.Wait();
                for (var iteration = 0; iteration < 150; iteration++)
                {
                    catalog.UpdateCustom(set);
                }
            }));
        }
        for (var reader = 0; reader < 4; reader++)
        {
            workers.Add(Task.Run(() =>
            {
                start.Wait();
                for (var iteration = 0; iteration < 150; iteration++)
                {
                    var process = $"game{iteration % sets.Length}.exe";
                    if (catalog.GameKeyForProcess(process) is { } key)
                    {
                        Assert.Equal(expectedByProcess[process], key);
                    }
                    foreach (var allowedKey in expectedByProcess.Values)
                    {
                        _ = catalog.IsKnown(allowedKey);
                    }
                    Assert.False(catalog.IsKnown("custom-ffffffffffffffff"));
                }
            }));
        }

        start.Set();
        await Task.WhenAll(workers);

        catalog.UpdateCustom(sets[^1]);
        Assert.Equal(sets[^1][0].GameKey, catalog.GameKeyForProcess(sets[^1][0].ProcessName));
        Assert.False(catalog.IsKnown(sets[0][0].GameKey));
    }

    /// <summary>
    /// Проверяет, что два процесса одного своего ключа дают один интервал, и payload не раскрывает имена процессов.
    /// </summary>
    [Fact]
    public async Task TwoProcessesOfOneCustomKeyProduceSingleContractPayload()
    {
        var (_, coordinator) = await CreateCoordinatorAsync();
        var catalog = new GameProcessCatalog();
        catalog.UpdateCustom([
            new CustomGameProcessSnapshot(CustomKey, "pubg.exe"),
            new CustomGameProcessSnapshot(OtherKey, "my-custom"),
        ]);
        var tracker = new V2GameLaunchTracker(coordinator, new FixedProbe(), () => true, () => T0, catalog: catalog);

        string[] running = ["pubg.exe", "PUBG", "PUBG.EXE", "my-custom.exe", "steam.exe"];
        Assert.Empty(await tracker.SampleAsync(running, T0, 0));
        var transitions = await tracker.SampleAsync(running, T1, 1);
        var facts = transitions.SelectMany(item => item.OutboxFacts).ToArray();

        Assert.Equal([CustomKey, OtherKey],
            facts.Select(fact => Payload(fact, "game_key")).OrderBy(key => key, StringComparer.Ordinal).ToArray());
        var ledgerAfter = transitions[^1].Ledger;
        foreach (var fact in facts)
        {
            Assert.Equal("game_launch_interval", fact.EventType);
            Assert.Equal(T0.ToString("O"), Payload(fact, "started_at"));
            Assert.Equal(T1.ToString("O"), Payload(fact, "ended_at"));
            Assert.Equal(T1, fact.OccurredAt);
            Assert.Equal(ledgerAfter.SnapshotId.ToString(), Payload(fact, "snapshot_id"));
            Assert.Equal(1, JsonDocument.Parse(fact.PayloadJson).RootElement.GetProperty("snapshot_version").GetInt32());
            Assert.Equal(Hash(fact.PayloadJson), fact.PayloadHash);
            Assert.Equal(V2EventType.GameLaunchInterval, V2EventProtobufSerializer.Serialize(fact).EventType);
            using var document = JsonDocument.Parse(fact.PayloadJson);
            Assert.Equal(
                ["ended_at", "game_key", "snapshot_id", "snapshot_version", "started_at"],
                document.RootElement.EnumerateObject().Select(property => property.Name)
                    .OrderBy(name => name, StringComparer.Ordinal).ToArray());
            Assert.DoesNotContain("pubg.exe", fact.PayloadJson, StringComparison.OrdinalIgnoreCase);
            Assert.DoesNotContain("my-custom", fact.PayloadJson, StringComparison.OrdinalIgnoreCase);
        }
        Assert.Equal(2, facts.Length);
        Assert.Null(facts[0].PreviousHash);
        Assert.Equal(facts[0].PayloadHash, facts[1].PreviousHash);
        Assert.Equal(2, (await coordinator.ReadPendingOutboxAsync()).Count);
        Assert.Equal(1_000, (await coordinator.ReadLedgerAsync()).BalanceCents);
    }

    /// <summary>
    /// Проверяет применение новых правил без перезапуска трекера при непрерывной работе известных игр.
    /// </summary>
    [Fact]
    public async Task CatalogUpdateAppliesToRunningTrackerWithoutInterruptingKnownGames()
    {
        var (_, coordinator) = await CreateCoordinatorAsync();
        var catalog = new GameProcessCatalog();
        var tracker = new V2GameLaunchTracker(coordinator, new FixedProbe(), () => true, () => T0, catalog: catalog);
        string[] running = ["cs2.exe", "pubg.exe"];

        Assert.Empty(await tracker.SampleAsync(running, T0, 0));
        var beforeUpdate = (await tracker.SampleAsync(running, T1, 1)).SelectMany(item => item.OutboxFacts).ToArray();
        Assert.Equal(["cs2"], beforeUpdate.Select(fact => Payload(fact, "game_key")).ToArray());

        catalog.UpdateCustom([new CustomGameProcessSnapshot(CustomKey, "pubg.exe")]);
        var onUpdate = (await tracker.SampleAsync(running, T2, 2)).SelectMany(item => item.OutboxFacts).ToArray();
        Assert.Equal(["cs2"], onUpdate.Select(fact => Payload(fact, "game_key")).ToArray());
        Assert.Equal(T1.ToString("O"), Payload(onUpdate[0], "started_at"));
        Assert.Equal(T2.ToString("O"), Payload(onUpdate[0], "ended_at"));

        var afterUpdate = (await tracker.SampleAsync(running, T3, 3)).SelectMany(item => item.OutboxFacts).ToArray();
        Assert.Equal(["cs2", CustomKey],
            afterUpdate.Select(fact => Payload(fact, "game_key")).OrderBy(key => key, StringComparer.Ordinal).ToArray());
        var custom = afterUpdate.Single(fact => Payload(fact, "game_key") == CustomKey);
        Assert.Equal(T2.ToString("O"), Payload(custom, "started_at"));
        Assert.Equal(T3.ToString("O"), Payload(custom, "ended_at"));
    }

    /// <summary>
    /// Проверяет, что снятие правила останавливает интервалы своего ключа без перезапуска трекера.
    /// </summary>
    [Fact]
    public async Task RuleRemovalStopsCustomIntervalsWithoutRestartingTracker()
    {
        var (_, coordinator) = await CreateCoordinatorAsync();
        var catalog = new GameProcessCatalog();
        catalog.UpdateCustom([new CustomGameProcessSnapshot(CustomKey, "pubg.exe")]);
        var tracker = new V2GameLaunchTracker(coordinator, new FixedProbe(), () => true, () => T0, catalog: catalog);
        string[] running = ["cs2.exe", "pubg.exe"];

        Assert.Empty(await tracker.SampleAsync(running, T0, 0));
        var withCustom = (await tracker.SampleAsync(running, T1, 1)).SelectMany(item => item.OutboxFacts).ToArray();
        Assert.Equal(["cs2", CustomKey],
            withCustom.Select(fact => Payload(fact, "game_key")).OrderBy(key => key, StringComparer.Ordinal).ToArray());

        catalog.UpdateCustom([]);
        var afterRemoval = (await tracker.SampleAsync(running, T2, 2)).SelectMany(item => item.OutboxFacts).ToArray();
        var next = (await tracker.SampleAsync(running, T3, 3)).SelectMany(item => item.OutboxFacts).ToArray();

        Assert.Equal(["cs2"], afterRemoval.Select(fact => Payload(fact, "game_key")).ToArray());
        Assert.Equal(["cs2"], next.Select(fact => Payload(fact, "game_key")).ToArray());
        Assert.Single(await coordinator.ReadPendingOutboxAsync(), fact => Payload(fact, "game_key") == CustomKey);
    }

    /// <summary>
    /// Проверяет, что рестарт, сбой чтения процессов и повтор actionId не удваивают время своего процесса.
    /// </summary>
    [Fact]
    public async Task RestartProbeFailureAndDuplicateActionIdDoNotDoubleCustomInterval()
    {
        var (_, coordinator) = await CreateCoordinatorAsync();
        var catalog = new GameProcessCatalog();
        catalog.UpdateCustom([new CustomGameProcessSnapshot(CustomKey, "pubg.exe")]);
        var actionId = Guid.Parse("00000000-0000-0000-0000-0000000000aa");
        var probe = new FlakyProbe { Names = ["pubg.exe"] };
        var first = new V2GameLaunchTracker(
            coordinator, probe, () => true, () => T0, newActionId: () => actionId, catalog: catalog);

        Assert.Empty(await first.SampleAsync(probe.Names, T0, 0));
        var recorded = await first.SampleAsync(probe.Names, T1, 1);
        Assert.Equal(CustomKey, Payload(Assert.Single(recorded[0].OutboxFacts), "game_key"));
        Assert.Empty(await first.SampleAsync(probe.Names, T2, 2));
        var identity = V2LocalLedgerIdentity.From(await coordinator.ReadLedgerAsync());
        var duplicate = await coordinator.RecordGameLaunchIntervalAsync(
            actionId, T2, CustomKey, T1, T2, identity, () => true, isKnownGame: catalog.IsKnown);
        Assert.True(duplicate.IsDuplicate);
        Assert.Empty(duplicate.OutboxFacts);
        probe.Fail = true;
        Assert.Empty(await first.SampleWithProbeAsync(T3, 3));
        probe.Fail = false;

        var restartActionId = Guid.Parse("00000000-0000-0000-0000-0000000000bb");
        var restarted = new V2GameLaunchTracker(
            coordinator, probe, () => true, () => T0, newActionId: () => restartActionId, catalog: catalog);
        Assert.Empty(await restarted.SampleWithProbeAsync(T4, 4));
        var afterRestart = await restarted.SampleWithProbeAsync(T5, 5);
        var restartedFact = Assert.Single(afterRestart[0].OutboxFacts);

        Assert.Equal(T4.ToString("O"), Payload(restartedFact, "started_at"));
        Assert.Equal(T5.ToString("O"), Payload(restartedFact, "ended_at"));
        var facts = await coordinator.ReadPendingOutboxAsync();
        Assert.Equal(2, facts.Count);
        Assert.Equal(TimeSpan.FromMinutes(2), facts
            .Aggregate(TimeSpan.Zero, (total, fact) => total
                + (DateTimeOffset.Parse(Payload(fact, "ended_at")) - DateTimeOffset.Parse(Payload(fact, "started_at")))));
        Assert.Equal([actionId, restartActionId], (await coordinator.ReadLedgerAsync()).AppliedClientActionIds);
    }

    /// <summary>
    /// Проверяет, что гость, не пользовательский режим и остановленная сессия не пишут свой процесс.
    /// </summary>
    [Fact]
    public async Task GuestNonUserAndStoppedSessionsDoNotRecordCustomIntervals()
    {
        var (store, coordinator) = await CreateCoordinatorAsync();
        var catalog = new GameProcessCatalog();
        catalog.UpdateCustom([new CustomGameProcessSnapshot(CustomKey, "pubg.exe")]);
        string[] running = ["pubg.exe"];

        var guest = CreateLedger(guestName: "Гость", guestPaymentId: Guid.NewGuid());
        await store.WriteAsync((await store.ReadAsync())! with { Ledger = guest });
        var guestTracker = new V2GameLaunchTracker(coordinator, new FixedProbe(), () => true, () => T0, catalog: catalog);
        Assert.Empty(await guestTracker.SampleAsync(running, T0, 0));
        Assert.Empty(await guestTracker.SampleAsync(running, T1, 1));

        var active = CreateLedger();
        await store.WriteAsync((await store.ReadAsync())! with { Ledger = active });
        var lockedTracker = new V2GameLaunchTracker(coordinator, new FixedProbe(), () => false, () => T0, catalog: catalog);
        Assert.Empty(await lockedTracker.SampleAsync(running, T0, 0));
        Assert.Empty(await lockedTracker.SampleAsync(running, T1, 1));

        await store.WriteAsync((await store.ReadAsync())! with
        {
            Ledger = active with { Status = V2LocalSessionStatus.Stopped },
        });
        var stoppedTracker = new V2GameLaunchTracker(coordinator, new FixedProbe(), () => true, () => T0, catalog: catalog);
        Assert.Empty(await stoppedTracker.SampleAsync(running, T0, 0));
        Assert.Empty(await stoppedTracker.SampleAsync(running, T1, 1));
        Assert.Empty(await coordinator.ReadPendingOutboxAsync());
    }

    /// <summary>
    /// Проверяет, что координатор отклоняет неизвестный и снятый ключ, но принимает активный ключ из каталога.
    /// </summary>
    [Fact]
    public async Task CoordinatorRejectsUnknownAndDisabledKeysButAcceptsCatalogKey()
    {
        var (_, coordinator) = await CreateCoordinatorAsync();
        var catalog = new GameProcessCatalog();
        var identity = V2LocalLedgerIdentity.From(await coordinator.ReadLedgerAsync());
        var ledgerBefore = await coordinator.ReadLedgerAsync();

        await Assert.ThrowsAsync<ArgumentException>(() => coordinator.RecordGameLaunchIntervalAsync(
            Guid.NewGuid(), T1, "unknown-key", T0, T1, identity, () => true, isKnownGame: catalog.IsKnown));
        Assert.Empty(await coordinator.ReadPendingOutboxAsync());

        catalog.UpdateCustom([new CustomGameProcessSnapshot(CustomKey, "pubg.exe")]);
        var accepted = await coordinator.RecordGameLaunchIntervalAsync(
            Guid.NewGuid(), T1, CustomKey, T0, T1, identity, () => true, isKnownGame: catalog.IsKnown);
        Assert.Equal(CustomKey, Payload(Assert.Single(accepted.OutboxFacts), "game_key"));

        catalog.UpdateCustom([]);
        await Assert.ThrowsAsync<ArgumentException>(() => coordinator.RecordGameLaunchIntervalAsync(
            Guid.NewGuid(), T2, CustomKey, T1, T2, identity, () => true, isKnownGame: catalog.IsKnown));
        Assert.Single(await coordinator.ReadPendingOutboxAsync());
        Assert.Equal(ledgerBefore.SnapshotId, (await coordinator.ReadLedgerAsync()).SnapshotId);
        Assert.Equal(ledgerBefore.BalanceCents, (await coordinator.ReadLedgerAsync()).BalanceCents);
    }

    /// <summary>
    /// Проверяет, что heartbeat с правилами обновляет каталог, пустой список снимает их, а отсутствие поля (null) не стирает.
    /// </summary>
    [Fact]
    public async Task HeartbeatCallbackAppliesRulesAndLegacyNullDoesNotEraseThem()
    {
        var catalog = new GameProcessCatalog();
        var rules = new[] { new CustomGameProcessSnapshot(CustomKey, "pubg.exe") };
        using var cancellation = new CancellationTokenSource();
        var callbackCalls = 0;
        var backend = CreateHeartbeatBackend(call => call switch
        {
            1 => new WorkstationHeartbeatSnapshot("device-1", "group-1", "theme", CustomGameProcesses: rules),
            2 => new WorkstationHeartbeatSnapshot("device-1", "group-1", "theme"),
            3 => new WorkstationHeartbeatSnapshot("device-1", "group-1", "theme", CustomGameProcesses: []),
            _ => null,
        });
        await using var coordinator = new ClientSessionCoordinator(backend);

        await Assert.ThrowsAnyAsync<OperationCanceledException>(() =>
            coordinator.RunWorkstationHeartbeatLoopAsync(
                "device-1",
                "v2",
                [],
                onCustomGameProcessesReceived: received =>
                {
                    callbackCalls++;
                    if (callbackCalls == 1)
                    {
                        Assert.Equal("cs2", catalog.GameKeyForProcess("cs2.exe"));
                        catalog.UpdateCustom(received);
                        Assert.Equal(CustomKey, catalog.GameKeyForProcess("PUBG"));
                    }
                    else
                    {
                        // Состояние после heartbeat с CustomGameProcesses == null: правила не стёрты.
                        Assert.True(catalog.IsKnown(CustomKey));
                        Assert.Equal(CustomKey, catalog.GameKeyForProcess("pubg.exe"));
                        catalog.UpdateCustom(received);
                        Assert.False(catalog.IsKnown(CustomKey));
                        Assert.Null(catalog.GameKeyForProcess("pubg.exe"));
                        Assert.Equal("cs2", catalog.GameKeyForProcess("cs2.exe"));
                        cancellation.Cancel();
                    }
                },
                cancellationToken: cancellation.Token));

        Assert.Equal(2, callbackCalls);
    }

    /// <summary>
    /// Проверяет, что MainViewModel передаёт правила из heartbeat в callback обновления каталога.
    /// </summary>
    [Fact]
    public async Task MainViewModelForwardsCustomGameProcessesCallback()
    {
        var catalog = new GameProcessCatalog();
        var rules = new[] { new CustomGameProcessSnapshot(CustomKey, "pubg.exe") };
        var backend = CreateHeartbeatBackend(call => call == 1
            ? new WorkstationHeartbeatSnapshot("device-1", "group-1", "theme", CustomGameProcesses: rules)
            : throw new DeviceEnrollmentDisabledException());
        await using var viewModel = new MainViewModel(
            new ClientSessionCoordinator(backend),
            new StubCredentials(),
            deviceId: "device-1");

        await viewModel.RunWorkstationHeartbeatLoopAsync(
            onCustomGameProcessesReceived: catalog.UpdateCustom);

        Assert.Equal(CustomKey, catalog.GameKeyForProcess("PUBG"));
        Assert.True(catalog.IsKnown(CustomKey));
    }

    private static async Task<(InMemoryLedgerStore Store, V2LocalLedgerCoordinator Coordinator)> CreateCoordinatorAsync()
    {
        var store = new InMemoryLedgerStore();
        var coordinator = new V2LocalLedgerCoordinator(store);
        await coordinator.InitializeAsync(CreateLedger());
        return (store, coordinator);
    }

    private static V2LocalSessionLedger CreateLedger(
        string? guestName = null,
        Guid? guestPaymentId = null) =>
        V2LocalSessionLedger.Create(
            snapshotVersion: 1,
            clientId: Guid.Parse("00000000-0000-0000-0000-000000000001"),
            sessionId: Guid.Parse("00000000-0000-0000-0000-000000000002"),
            deviceId: "device-01",
            zoneId: null,
            balanceCents: 1_000,
            debtLimitCents: 0,
            loginGrantRemainingMinutes: 0,
            packages: Array.Empty<V2LocalPackage>(),
            tariffs: Array.Empty<V2LocalTariff>(),
            snapshotId: Guid.Parse("00000000-0000-0000-0000-000000000003"),
            activatedAtUtc: T0,
            guestName: guestName,
            guestPaymentId: guestPaymentId);

    private static string Payload(V2LocalFact fact, string property) =>
        JsonDocument.Parse(fact.PayloadJson).RootElement.GetProperty(property).GetString()!;

    private static string Hash(string value) =>
        Convert.ToHexString(SHA256.HashData(Encoding.UTF8.GetBytes(value))).ToLowerInvariant();

    private static IBackendClient CreateHeartbeatBackend(Func<int, WorkstationHeartbeatSnapshot?> nextHeartbeat)
    {
        var proxy = DispatchProxy.Create<IBackendClient, HeartbeatBackend>();
        ((HeartbeatBackend)proxy).NextHeartbeat = nextHeartbeat;
        return proxy;
    }

    private sealed class FixedProbe : IGameProcessProbe
    {
        public IReadOnlyCollection<string> GetRunningProcessNames() => [];
    }

    private sealed class FlakyProbe : IGameProcessProbe
    {
        public bool Fail { get; set; }

        public IReadOnlyCollection<string> Names { get; set; } = [];

        public IReadOnlyCollection<string> GetRunningProcessNames() =>
            Fail ? throw new InvalidOperationException("process list unavailable") : Names;
    }

    private sealed class InMemoryLedgerStore : IV2LocalLedgerStore
    {
        public V2LocalLedgerStorageSnapshot? Snapshot { get; private set; }

        public Task<V2LocalLedgerStorageSnapshot?> ReadAsync(CancellationToken cancellationToken = default) =>
            Task.FromResult(Snapshot);

        public Task WriteAsync(
            V2LocalLedgerStorageSnapshot snapshot,
            CancellationToken cancellationToken = default,
            Func<bool>? canCommit = null)
        {
            if (canCommit is not null && !canCommit())
            {
                throw new V2LocalLedgerCommitRejectedException();
            }
            Snapshot = snapshot;
            return Task.CompletedTask;
        }
    }

    private class HeartbeatBackend : DispatchProxy
    {
        private int _calls;

        public Func<int, WorkstationHeartbeatSnapshot?>? NextHeartbeat { get; set; }

        protected override object? Invoke(MethodInfo? targetMethod, object?[]? args)
        {
            if (targetMethod?.Name == nameof(IBackendClient.SendHeartbeatAsync))
            {
                return Task.FromResult(NextHeartbeat?.Invoke(++_calls)
                    ?? new WorkstationHeartbeatSnapshot("device-1", "group-1", "theme"));
            }
            if (targetMethod?.ReturnType == typeof(ValueTask))
            {
                return ValueTask.CompletedTask;
            }
            throw new InvalidOperationException($"Неожиданный вызов бэкенда: {targetMethod?.Name}");
        }
    }

    private sealed class StubCredentials : IAccessCredentialVerifier
    {
        public bool IsUserAccessConfigured => true;
        public bool IsManagerAccessConfigured => false;
        public bool VerifyUserAccess(string accessCode) => true;
        public bool VerifyManagerPassword(string password) => false;
        public void UpdateManagerPasswordVerifier(string verifier) { }
    }
}
