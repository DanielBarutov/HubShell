using System.Text.Json;
using GameClub.Client.Application;
using GameClub.Client.Application.Ports;
using GameClub.Client.Avalonia.Development;
using GameClub.Client.Contracts.Events.V2;
using GameClub.Client.Domain;
using GameClub.Client.Infrastructure;
using Xunit;

namespace GameClub.Client.Tests;

public sealed class V2GameLaunchTrackerTests
{
    private static readonly DateTimeOffset T0 = DateTimeOffset.Parse("2026-12-22T10:00:00Z");
    private static readonly DateTimeOffset T1 = T0.AddSeconds(60);
    private static readonly DateTimeOffset T2 = T1.AddSeconds(60);

    [Fact]
    public async Task ParallelGamesRecordSeparateIntervalsAndSnapshotBoundPayloads()
    {
        var (_, coordinator) = await CreateCoordinatorAsync();
        var tracker = new V2GameLaunchTracker(coordinator, new FixedProbe(), () => true, () => T0);

        Assert.Empty(await tracker.SampleAsync(["cs2.exe", "dota2.exe"], T0, 0));
        var transitions = await tracker.SampleAsync(["cs2.exe", "dota2.exe"], T1, 1);

        Assert.All(transitions, item => Assert.False(item.LockWorkstation));
        var facts = transitions.SelectMany(item => item.OutboxFacts).ToList();
        Assert.Equal(2, facts.Count);
        var ledgerAfter = transitions[^1].Ledger;
        var cs2 = facts.Single(fact => Payload(fact, "game_key") == "cs2");
        var dota = facts.Single(fact => Payload(fact, "game_key") == "dota2");
        foreach (var (fact, expectedKey) in new[] { (cs2, "cs2"), (dota, "dota2") })
        {
            Assert.Equal("game_launch_interval", fact.EventType);
            Assert.Equal(expectedKey, Payload(fact, "game_key"));
            Assert.Equal(T0.ToString("O"), Payload(fact, "started_at"));
            Assert.Equal(T1.ToString("O"), Payload(fact, "ended_at"));
            Assert.Equal(T1, fact.OccurredAt);
            Assert.Equal(ledgerAfter.SnapshotId.ToString(), Payload(fact, "snapshot_id"));
            Assert.Equal(1, JsonDocument.Parse(fact.PayloadJson).RootElement.GetProperty("snapshot_version").GetInt32());
            Assert.Equal(fact.PayloadHash, V2LocalLedgerEngineHash(fact));
        }
        Assert.Equal(new long[] { 1L, 2L }, facts.Select(fact => fact.Sequence).ToArray());
        Assert.Null(facts[0].PreviousHash);
        Assert.Equal(facts[0].PayloadHash, facts[1].PreviousHash);
        Assert.Equal(V2EventType.GameLaunchInterval, V2EventProtobufSerializer.Serialize(cs2).EventType);

        var persisted = await coordinator.ReadPendingOutboxAsync();
        Assert.Equal(2, persisted.Count);
        var ledger = await coordinator.ReadLedgerAsync();
        Assert.Equal(1_000, ledger.BalanceCents);
        Assert.Equal(0, ledger.LoginGrantRemainingMinutes);
        Assert.Equal(3, ledger.NextSequence);
        Assert.Equal(Guid.Parse("00000000-0000-0000-0000-000000000003"), ledger.SnapshotId);
    }

    [Fact]
    public async Task TwoProcessesOfSameGameRecordOneInterval()
    {
        var (_, coordinator) = await CreateCoordinatorAsync();
        var tracker = new V2GameLaunchTracker(coordinator, new FixedProbe(), () => true, () => T0);

        await tracker.SampleAsync(["cs2.exe", "CS2.EXE", "steam.exe"], T0, 0);
        var transition = await tracker.SampleAsync(["cs2.exe", "cs2"], T1, 1);

        Assert.Single(transition[0].OutboxFacts);
        Assert.Equal("cs2", Payload(transition[0].OutboxFacts[0], "game_key"));
    }

    [Fact]
    public async Task FirstSampleRestartAndDisappearedGameDoNotCreatePartialIntervals()
    {
        var (_, coordinator) = await CreateCoordinatorAsync();
        var tracker = new V2GameLaunchTracker(coordinator, new FixedProbe(), () => true, () => T0);

        Assert.Empty(await tracker.SampleAsync(["cs2.exe"], T0, 0));
        Assert.Empty(await tracker.SampleAsync(["steam.exe"], T1, 1));
        Assert.Empty(await tracker.SampleAsync(["cs2.exe"], T2, 2));

        var restarted = new V2GameLaunchTracker(coordinator, new FixedProbe(), () => true, () => T0);
        Assert.Empty(await restarted.SampleAsync(["cs2.exe"], T0, 0));
        var transition = await restarted.SampleAsync(["cs2.exe"], T1, 1);
        var fact = Assert.Single(transition[0].OutboxFacts);
        Assert.Equal(T0.ToString("O"), Payload(fact, "started_at"));
        Assert.Equal(T1.ToString("O"), Payload(fact, "ended_at"));
        Assert.Single(await coordinator.ReadPendingOutboxAsync());
    }

    [Fact]
    public async Task ContinuousSamplesRecordOneIntervalPerSample()
    {
        var (_, coordinator) = await CreateCoordinatorAsync();
        var tracker = new V2GameLaunchTracker(coordinator, new FixedProbe(), () => true, () => T0);

        await tracker.SampleAsync(["Wow.exe"], T0, 0);
        var first = await tracker.SampleAsync(["Wow.exe"], T1, 1);
        var second = await tracker.SampleAsync(["Wow.exe"], T2, 2);

        Assert.Single(first[0].OutboxFacts);
        Assert.Single(second[0].OutboxFacts);
        Assert.Equal(T0.ToString("O"), Payload(first[0].OutboxFacts[0], "started_at"));
        Assert.Equal(T1.ToString("O"), Payload(first[0].OutboxFacts[0], "ended_at"));
        Assert.Equal(T1.ToString("O"), Payload(second[0].OutboxFacts[0], "started_at"));
        Assert.Equal(T2.ToString("O"), Payload(second[0].OutboxFacts[0], "ended_at"));
        Assert.Equal(first[0].OutboxFacts[0].PayloadHash, second[0].OutboxFacts[0].PreviousHash);
    }

    [Fact]
    public async Task SessionOrSnapshotChangeResetsBaseline()
    {
        var (store, coordinator) = await CreateCoordinatorAsync();
        var tracker = new V2GameLaunchTracker(coordinator, new FixedProbe(), () => true, () => T0);
        await tracker.SampleAsync(["cs2.exe"], T0, 0);
        await coordinator.StopEarlyAsync(Guid.NewGuid(), T1);
        var next = CreateLedger(
            sessionId: Guid.Parse("00000000-0000-0000-0000-000000000022"),
            clientId: Guid.Parse("00000000-0000-0000-0000-000000000011"),
            snapshotId: Guid.Parse("00000000-0000-0000-0000-000000000033"));
        await coordinator.InitializeNextSessionAsync(next);

        Assert.Empty(await tracker.SampleAsync(["cs2.exe"], T1, 1));
        var interval = await tracker.SampleAsync(["cs2.exe"], T2, 2);
        var fact = Assert.Single(
            interval[0].OutboxFacts,
            item => item.EventType == "game_launch_interval");
        Assert.Equal(next.SessionId, fact.SessionId);
        Assert.Equal(next.ClientId, fact.ClientId);
        Assert.Equal(T1.ToString("O"), Payload(fact, "started_at"));

        await store.WriteAsync((await store.ReadAsync())! with { Ledger = next with { SnapshotId = Guid.NewGuid(), SnapshotVersion = 2 } });
        Assert.Empty(await tracker.SampleAsync(["cs2.exe"], T2.AddSeconds(60), 3));
        Assert.Single((await tracker.SampleAsync(["cs2.exe"], T2.AddSeconds(120), 4))[0].OutboxFacts);
    }

    [Fact]
    public async Task NonUserGuestAndStoppedSessionsDoNotRecord()
    {
        var (store, coordinator) = await CreateCoordinatorAsync();
        var guest = CreateLedger(guestName: "Гость", guestPaymentId: Guid.NewGuid());
        await store.WriteAsync((await store.ReadAsync())! with { Ledger = guest });
        var guestTracker = new V2GameLaunchTracker(coordinator, new FixedProbe(), () => true, () => T0);
        await guestTracker.SampleAsync(["cs2.exe"], T0, 0);
        Assert.Empty(await guestTracker.SampleAsync(["cs2.exe"], T1, 1));

        var active = CreateLedger();
        await store.WriteAsync((await store.ReadAsync())! with { Ledger = active });
        var lockedTracker = new V2GameLaunchTracker(coordinator, new FixedProbe(), () => false, () => T0);
        await lockedTracker.SampleAsync(["cs2.exe"], T0, 0);
        Assert.Empty(await lockedTracker.SampleAsync(["cs2.exe"], T1, 1));

        await store.WriteAsync((await store.ReadAsync())! with
        {
            Ledger = active with { Status = V2LocalSessionStatus.Stopped },
        });
        var stoppedTracker = new V2GameLaunchTracker(coordinator, new FixedProbe(), () => true, () => T0);
        await stoppedTracker.SampleAsync(["cs2.exe"], T0, 0);
        Assert.Empty(await stoppedTracker.SampleAsync(["cs2.exe"], T1, 1));
        Assert.DoesNotContain(await coordinator.ReadPendingOutboxAsync(), fact => fact.EventType == "game_launch_interval");
    }

    [Fact]
    public async Task ProbeFailureResetsBaselineWithoutCreatingGapInterval()
    {
        var (_, coordinator) = await CreateCoordinatorAsync();
        var probe = new FlakyProbe();
        var tracker = new V2GameLaunchTracker(coordinator, probe, () => true, () => T0);

        Assert.Empty(await tracker.SampleWithProbeAsync(T0, 0));
        probe.Fail = false;
        probe.Names = ["cs2.exe"];
        Assert.Empty(await tracker.SampleWithProbeAsync(T1, 1));
        var transition = await tracker.SampleWithProbeAsync(T2, 2);

        var fact = Assert.Single(transition[0].OutboxFacts);
        Assert.Equal(T1.ToString("O"), Payload(fact, "started_at"));
        Assert.Equal(T2.ToString("O"), Payload(fact, "ended_at"));
    }

    [Fact]
    public async Task LedgerWriteFailureResetsBaselineWithoutOvercounting()
    {
        var (store, coordinator) = await CreateCoordinatorAsync();
        var tracker = new V2GameLaunchTracker(coordinator, new FixedProbe(), () => true, () => T0);
        await tracker.SampleAsync(["cs2.exe"], T0, 0);
        store.FailWrites = true;
        Assert.Empty(await tracker.SampleAsync(["cs2.exe"], T1, 1));
        store.FailWrites = false;
        Assert.Empty(await tracker.SampleAsync(["cs2.exe"], T2, 2));
        var transition = await tracker.SampleAsync(["cs2.exe"], T2.AddSeconds(60), 3);
        var fact = Assert.Single(transition[0].OutboxFacts);
        Assert.Equal(T2.ToString("O"), Payload(fact, "started_at"));
        Assert.Equal(T2.AddSeconds(60).ToString("O"), Payload(fact, "ended_at"));
    }

    [Fact]
    public async Task StaleLedgerIdentityIsRejectedWithoutWritingToNewSession()
    {
        var (store, coordinator) = await CreateCoordinatorAsync();
        var old = await coordinator.ReadLedgerAsync();
        await coordinator.StopEarlyAsync(Guid.NewGuid(), T1);
        var next = CreateLedger(
            sessionId: Guid.Parse("00000000-0000-0000-0000-000000000022"),
            clientId: Guid.Parse("00000000-0000-0000-0000-000000000011"),
            snapshotId: Guid.Parse("00000000-0000-0000-0000-000000000033"));
        await coordinator.InitializeNextSessionAsync(next);

        var rejected = await coordinator.RecordGameLaunchIntervalAsync(
            Guid.NewGuid(),
            T1,
            "cs2",
            T0,
            T1,
            V2LocalLedgerIdentity.From(old),
            () => true);

        Assert.True(rejected.IsDuplicate);
        Assert.Empty(rejected.OutboxFacts);
        Assert.Equal(next, await coordinator.ReadLedgerAsync());
        Assert.DoesNotContain(
            await coordinator.ReadPendingOutboxAsync(),
            fact => fact.EventType == "game_launch_interval");
        Assert.Equal(Guid.Parse("00000000-0000-0000-0000-000000000022"), (await store.ReadAsync())!.Ledger.SessionId);
    }

    [Fact]
    public async Task TrackerResetsBaselineWhenLedgerChangesBetweenReadAndWrite()
    {
        var (store, coordinator) = await CreateCoordinatorAsync();
        var tracker = new V2GameLaunchTracker(coordinator, new FixedProbe(), () => true, () => T0);
        var next = CreateLedger(
            sessionId: Guid.Parse("00000000-0000-0000-0000-000000000022"),
            clientId: Guid.Parse("00000000-0000-0000-0000-000000000011"),
            snapshotId: Guid.Parse("00000000-0000-0000-0000-000000000033"));

        await tracker.SampleAsync(["cs2.exe"], T0, 0);
        store.ReplaceWith = next;
        Assert.Empty(await tracker.SampleAsync(["cs2.exe"], T1, 1));
        Assert.DoesNotContain(
            await coordinator.ReadPendingOutboxAsync(),
            fact => fact.EventType == "game_launch_interval");

        Assert.Empty(await tracker.SampleAsync(["cs2.exe"], T2, 2));
        var transition = await tracker.SampleAsync(["cs2.exe"], T2.AddSeconds(60), 3);
        var fact = Assert.Single(transition[0].OutboxFacts);
        Assert.Equal(next.SessionId, fact.SessionId);
        Assert.Equal(next.ClientId, fact.ClientId);
        Assert.Equal(T2.ToString("O"), Payload(fact, "started_at"));
        Assert.Equal(T2.AddSeconds(60).ToString("O"), Payload(fact, "ended_at"));
    }

    [Fact]
    public async Task ExactlyOneSkippedSampleResetsBaselineWithoutWritingGap()
    {
        var (_, coordinator) = await CreateCoordinatorAsync();
        var tracker = new V2GameLaunchTracker(coordinator, new FixedProbe(), () => true, () => T0);
        var t2 = T0.AddMinutes(2);
        var t3 = t2.AddMinutes(1);

        await tracker.SampleAsync(["cs2.exe"], T0, 0);
        Assert.Empty(await tracker.SampleAsync(["cs2.exe"], t2, 2));
        var transition = await tracker.SampleAsync(["cs2.exe"], t3, 3);

        var fact = Assert.Single(transition[0].OutboxFacts);
        Assert.Equal(t2.ToString("O"), Payload(fact, "started_at"));
        Assert.Equal(t3.ToString("O"), Payload(fact, "ended_at"));
        Assert.Single(await coordinator.ReadPendingOutboxAsync());
    }

    [Fact]
    public async Task ModeChangeDuringLedgerReadRejectsWriteAndResetsBaseline()
    {
        var (store, coordinator) = await CreateCoordinatorAsync();
        var isUser = true;
        var tracker = new V2GameLaunchTracker(coordinator, new FixedProbe(), () => isUser, () => T0);
        var resumed = T2;
        var next = T2.AddSeconds(60);

        await tracker.SampleAsync(["cs2.exe"], T0, 0);
        store.OnRead = () =>
        {
            isUser = false;
            store.OnRead = null;
        };
        Assert.Empty(await tracker.SampleAsync(["cs2.exe"], T1, 1));
        Assert.Empty(await coordinator.ReadPendingOutboxAsync());

        isUser = true;
        Assert.Empty(await tracker.SampleAsync(["cs2.exe"], resumed, 2));
        var transition = await tracker.SampleAsync(["cs2.exe"], next, 3);
        var fact = Assert.Single(transition[0].OutboxFacts);
        Assert.Equal(resumed.ToString("O"), Payload(fact, "started_at"));
        Assert.Equal(next.ToString("O"), Payload(fact, "ended_at"));
    }

    [Fact]
    public async Task PlannedTickGapResetsEvenWhenActualUtcGapIsBelowTwoIntervals()
    {
        var (_, coordinator) = await CreateCoordinatorAsync();
        var tracker = new V2GameLaunchTracker(coordinator, new FixedProbe(), () => true, () => T0);
        var first = T0.AddSeconds(1);
        var second = T0.AddMinutes(2);
        var third = T0.AddMinutes(3);

        Assert.Empty(await tracker.SampleAsync(["cs2.exe"], first, 0));
        Assert.Empty(await tracker.SampleAsync(["cs2.exe"], second, 2));
        var transition = await tracker.SampleAsync(["cs2.exe"], third, 3);

        var fact = Assert.Single(transition[0].OutboxFacts);
        Assert.Equal(second.ToString("O"), Payload(fact, "started_at"));
        Assert.Equal(third.ToString("O"), Payload(fact, "ended_at"));
        Assert.Single(await coordinator.ReadPendingOutboxAsync());
    }

    [Fact]
    public async Task SequentialPlannedTicksWithJitterUseActualUtcIntervals()
    {
        var (_, coordinator) = await CreateCoordinatorAsync();
        var tracker = new V2GameLaunchTracker(coordinator, new FixedProbe(), () => true, () => T0);
        var t0 = T0.AddSeconds(1);
        var t1 = T0.AddMinutes(1);
        var t2 = T0.AddMinutes(2).AddSeconds(5);

        Assert.Empty(await tracker.SampleAsync(["cs2.exe"], t0, 0));
        var first = await tracker.SampleAsync(["cs2.exe"], t1, 1);
        var second = await tracker.SampleAsync(["cs2.exe"], t2, 2);

        var firstFact = Assert.Single(first[0].OutboxFacts);
        Assert.Equal(t0.ToString("O"), Payload(firstFact, "started_at"));
        Assert.Equal(t1.ToString("O"), Payload(firstFact, "ended_at"));
        var secondFact = Assert.Single(second[0].OutboxFacts);
        Assert.Equal(t1.ToString("O"), Payload(secondFact, "started_at"));
        Assert.Equal(t2.ToString("O"), Payload(secondFact, "ended_at"));
    }

    [Fact]
    public async Task ModeChangeBeforeFileCommitRejectsWriteAndResetsBaseline()
    {
        var (store, coordinator) = await CreateCoordinatorAsync();
        var isUser = true;
        var tracker = new V2GameLaunchTracker(coordinator, new FixedProbe(), () => isUser, () => T0);
        await tracker.SampleAsync(["cs2.exe"], T0, 0);
        var ledgerBefore = await coordinator.ReadLedgerAsync();

        var entered = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        var release = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        store.BeforeCommit = async () =>
        {
            entered.TrySetResult();
            await release.Task;
        };
        var pending = tracker.SampleAsync(["cs2.exe"], T1, 1);
        await entered.Task;
        isUser = false;
        release.SetResult();

        Assert.Empty(await pending);
        Assert.Empty(await coordinator.ReadPendingOutboxAsync());
        Assert.Equal(ledgerBefore, await coordinator.ReadLedgerAsync());
        Assert.Equal(1, ledgerBefore.NextSequence);

        isUser = true;
        var resumed = T2;
        var next = T2.AddSeconds(60);
        Assert.Empty(await tracker.SampleAsync(["cs2.exe"], resumed, 2));
        var transition = await tracker.SampleAsync(["cs2.exe"], next, 3);
        var fact = Assert.Single(transition[0].OutboxFacts);
        Assert.Equal(resumed.ToString("O"), Payload(fact, "started_at"));
        Assert.Equal(next.ToString("O"), Payload(fact, "ended_at"));
    }

    [Fact]
    public async Task FileCommitRejectionKeepsOriginalLedgerAndRemovesTemporaryFile()
    {
        var directory = Directory.CreateTempSubdirectory("hubshell-game-commit-");
        var path = Path.Combine(directory.FullName, "ledger.json");
        try
        {
            var coordinator = new V2LocalLedgerCoordinator(new JsonV2LocalLedgerStore(path));
            await coordinator.InitializeAsync(CreateLedger());
            var ledgerBefore = await coordinator.ReadLedgerAsync();
            var fileBefore = await File.ReadAllBytesAsync(path);
            var checks = 0;
            Func<bool> mode = () => ++checks == 1;

            var rejected = await coordinator.RecordGameLaunchIntervalAsync(
                Guid.NewGuid(),
                T1,
                "cs2",
                T0,
                T1,
                V2LocalLedgerIdentity.From(ledgerBefore),
                mode);

            Assert.Equal(2, checks);
            Assert.True(rejected.IsDuplicate);
            Assert.Empty(rejected.OutboxFacts);
            var ledgerAfter = await coordinator.ReadLedgerAsync();
            Assert.Equal(ledgerBefore.SnapshotId, ledgerAfter.SnapshotId);
            Assert.Equal(ledgerBefore.NextSequence, ledgerAfter.NextSequence);
            Assert.Equal(ledgerBefore.PreviousPayloadHash, ledgerAfter.PreviousPayloadHash);
            Assert.Empty(ledgerAfter.AppliedClientActionIds);
            Assert.Equal(1, ledgerBefore.NextSequence);
            Assert.Empty(await coordinator.ReadPendingOutboxAsync());
            Assert.Equal(fileBefore, await File.ReadAllBytesAsync(path));
            Assert.False(File.Exists(path + ".tmp"));
        }
        finally
        {
            directory.Delete(recursive: true);
        }
    }

    [Fact]
    public async Task SkippedSamplesLongGapResetBaselineWithoutWritingGap()
    {
        var (_, coordinator) = await CreateCoordinatorAsync();
        var tracker = new V2GameLaunchTracker(coordinator, new FixedProbe(), () => true, () => T0);
        var t30 = T0.AddMinutes(30);
        var t31 = t30.AddMinutes(1);

        await tracker.SampleAsync(["cs2.exe"], T0, 0);
        Assert.Empty(await tracker.SampleAsync(["cs2.exe"], t30, 30));
        var transition = await tracker.SampleAsync(["cs2.exe"], t31, 31);

        var fact = Assert.Single(transition[0].OutboxFacts);
        Assert.Equal(t30.ToString("O"), Payload(fact, "started_at"));
        Assert.Equal(t31.ToString("O"), Payload(fact, "ended_at"));
        Assert.Single(await coordinator.ReadPendingOutboxAsync());
    }

    [Fact]
    public async Task CustomCatalogRulesRecordIntervalsAndStopAfterRemoval()
    {
        var (_, coordinator) = await CreateCoordinatorAsync();
        var catalog = new GameProcessCatalog();
        var tracker = new V2GameLaunchTracker(coordinator, new FixedProbe(), () => true, () => T0, catalog: catalog);
        catalog.UpdateCustom([
            new CustomGameProcessSnapshot("custom_game", "pubg.exe"),
            new CustomGameProcessSnapshot("shadow_game", "TslGame.exe"),
            new CustomGameProcessSnapshot("", "bad.exe"),
            new CustomGameProcessSnapshot("bad", " "),
        ]);

        Assert.Equal("custom_game", catalog.GameKeyForProcess("PUBG"));
        Assert.Equal("pubg", catalog.GameKeyForProcess("TSLGAME.EXE"));
        Assert.True(catalog.IsKnown("custom_game"));
        Assert.False(catalog.IsKnown("bad"));
        Assert.False(catalog.IsKnown("unknown_game"));

        string[] running = ["pubg.exe", "PUBG", "TslGame.exe", "cs2.exe"];
        await tracker.SampleAsync(running, T0, 0);
        var first = (await tracker.SampleAsync(running, T1, 1)).SelectMany(item => item.OutboxFacts).ToArray();
        Assert.Equal(["cs2", "custom_game", "pubg"],
            first.Select(fact => Payload(fact, "game_key")).OrderBy(key => key, StringComparer.Ordinal).ToArray());
        Assert.DoesNotContain("pubg.exe",
            first.Single(fact => Payload(fact, "game_key") == "custom_game").PayloadJson,
            StringComparison.OrdinalIgnoreCase);

        catalog.UpdateCustom([]);
        Assert.False(catalog.IsKnown("custom_game"));
        Assert.Null(catalog.GameKeyForProcess("pubg.exe"));

        // После удаления правила трекер с пустой базовой точкой не пишет снятый ключ.
        var afterRemoval = new V2GameLaunchTracker(coordinator, new FixedProbe(), () => true, () => T2, catalog: catalog);
        Assert.Empty(await afterRemoval.SampleAsync(["pubg.exe", "cs2.exe"], T2, 2));
        var second = (await afterRemoval.SampleAsync(["pubg.exe", "cs2.exe"], T2.AddSeconds(60), 3))
            .SelectMany(item => item.OutboxFacts).ToArray();
        Assert.Equal(["cs2"], second.Select(fact => Payload(fact, "game_key")).ToArray());

        // До обновления каталога из heartbeat процесс не даёт своего ключа.
        var beforeUpdate = (await afterRemoval.SampleAsync(["pubg.exe", "cs2.exe"], T2.AddSeconds(120), 4))
            .SelectMany(item => item.OutboxFacts).ToArray();
        Assert.Equal(["cs2"], beforeUpdate.Select(fact => Payload(fact, "game_key")).ToArray());
        catalog.UpdateCustom([new CustomGameProcessSnapshot("custom_game", "pubg.exe")]);
        // Первый замер после обновления каталога — только базовая точка для нового ключа.
        var afterUpdate = (await afterRemoval.SampleAsync(["pubg.exe", "cs2.exe"], T2.AddSeconds(180), 5))
            .SelectMany(item => item.OutboxFacts).ToArray();
        Assert.Equal(["cs2"], afterUpdate.Select(fact => Payload(fact, "game_key")).ToArray());
        var third = (await afterRemoval.SampleAsync(["pubg.exe", "cs2.exe"], T2.AddSeconds(240), 6))
            .SelectMany(item => item.OutboxFacts).ToArray();
        Assert.Equal(["cs2", "custom_game"],
            third.Select(fact => Payload(fact, "game_key")).OrderBy(key => key, StringComparer.Ordinal).ToArray());
    }

    [Fact]
    public async Task CustomRuleDisableAndReenableBreaksOnlyThatKeyContinuity()
    {
        var (_, coordinator) = await CreateCoordinatorAsync();
        var catalog = new GameProcessCatalog();
        var rule = new CustomGameProcessSnapshot("custom_game", "pubg.exe");
        catalog.UpdateCustom([rule]);
        var tracker = new V2GameLaunchTracker(coordinator, new FixedProbe(), () => true, () => T0, catalog: catalog);
        string[] running = ["pubg.exe", "cs2.exe"];

        await tracker.SampleAsync(running, T0, 0);
        var first = (await tracker.SampleAsync(running, T1, 1)).SelectMany(item => item.OutboxFacts).ToArray();
        Assert.Equal(["cs2", "custom_game"],
            first.Select(fact => Payload(fact, "game_key")).OrderBy(key => key, StringComparer.Ordinal).ToArray());

        catalog.UpdateCustom([]);
        catalog.UpdateCustom([rule]);
        var second = (await tracker.SampleAsync(running, T2, 2)).SelectMany(item => item.OutboxFacts).ToArray();
        Assert.Equal(["cs2"], second.Select(fact => Payload(fact, "game_key")).ToArray());
        Assert.Equal(T1.ToString("O"), Payload(second[0], "started_at"));
        Assert.Equal(T2.ToString("O"), Payload(second[0], "ended_at"));

        var t3 = T2.AddSeconds(60);
        var third = (await tracker.SampleAsync(running, t3, 3)).SelectMany(item => item.OutboxFacts).ToArray();
        Assert.Equal(["cs2", "custom_game"],
            third.Select(fact => Payload(fact, "game_key")).OrderBy(key => key, StringComparer.Ordinal).ToArray());
        var resumed = third.Single(fact => Payload(fact, "game_key") == "custom_game");
        Assert.Equal(T2.ToString("O"), Payload(resumed, "started_at"));
        Assert.Equal(t3.ToString("O"), Payload(resumed, "ended_at"));
    }

    [Fact]
    public async Task CustomRevisionChangeBetweenHeartbeatsBreaksOnlyThatKeyContinuity()
    {
        var (_, coordinator) = await CreateCoordinatorAsync();
        var catalog = new GameProcessCatalog();
        catalog.UpdateCustom([new CustomGameProcessSnapshot("custom_game", "pubg.exe", true, 1)]);
        var tracker = new V2GameLaunchTracker(coordinator, new FixedProbe(), () => true, () => T0, catalog: catalog);
        string[] running = ["pubg.exe", "cs2.exe"];

        await tracker.SampleAsync(running, T0, 0);
        var first = (await tracker.SampleAsync(running, T1, 1)).SelectMany(item => item.OutboxFacts).ToArray();
        Assert.Equal(["cs2", "custom_game"],
            first.Select(fact => Payload(fact, "game_key")).OrderBy(key => key, StringComparer.Ordinal).ToArray());

        // Отключение и повторное включение с ростом revision между heartbeat: тот же active-процесс, новая ревизия.
        catalog.UpdateCustom([new CustomGameProcessSnapshot("custom_game", "pubg.exe", true, 3)]);
        var afterRevision = (await tracker.SampleAsync(running, T2, 2)).SelectMany(item => item.OutboxFacts).ToArray();
        Assert.Equal(["cs2"], afterRevision.Select(fact => Payload(fact, "game_key")).ToArray());
        Assert.Equal(T1.ToString("O"), Payload(afterRevision[0], "started_at"));
        Assert.Equal(T2.ToString("O"), Payload(afterRevision[0], "ended_at"));

        var t3 = T2.AddSeconds(60);
        var third = (await tracker.SampleAsync(running, t3, 3)).SelectMany(item => item.OutboxFacts).ToArray();
        Assert.Equal(["cs2", "custom_game"],
            third.Select(fact => Payload(fact, "game_key")).OrderBy(key => key, StringComparer.Ordinal).ToArray());
        var resumed = third.Single(fact => Payload(fact, "game_key") == "custom_game");
        Assert.Equal(T2.ToString("O"), Payload(resumed, "started_at"));
        Assert.Equal(t3.ToString("O"), Payload(resumed, "ended_at"));
    }

    private static async Task<(InMemoryLedgerStore Store, V2LocalLedgerCoordinator Coordinator)> CreateCoordinatorAsync()
    {
        var store = new InMemoryLedgerStore();
        var coordinator = new V2LocalLedgerCoordinator(store);
        await coordinator.InitializeAsync(CreateLedger());
        return (store, coordinator);
    }

    private static string Payload(V2LocalFact fact, string property) =>
        JsonDocument.Parse(fact.PayloadJson).RootElement.GetProperty(property).GetString()!;

    private static string V2LocalLedgerEngineHash(V2LocalFact fact)
    {
        var bytes = System.Security.Cryptography.SHA256.HashData(System.Text.Encoding.UTF8.GetBytes(fact.PayloadJson));
        return Convert.ToHexString(bytes).ToLowerInvariant();
    }

    private static V2LocalSessionLedger CreateLedger(
        Guid? sessionId = null,
        Guid? clientId = null,
        Guid? snapshotId = null,
        string? guestName = null,
        Guid? guestPaymentId = null) =>
        V2LocalSessionLedger.Create(
            snapshotVersion: 1,
            clientId: clientId ?? Guid.Parse("00000000-0000-0000-0000-000000000001"),
            sessionId: sessionId ?? Guid.Parse("00000000-0000-0000-0000-000000000002"),
            deviceId: "device-01",
            zoneId: null,
            balanceCents: 1_000,
            debtLimitCents: 0,
            loginGrantRemainingMinutes: 0,
            packages: Array.Empty<V2LocalPackage>(),
            tariffs: Array.Empty<V2LocalTariff>(),
            snapshotId: snapshotId ?? Guid.Parse("00000000-0000-0000-0000-000000000003"),
            activatedAtUtc: T0,
            guestName: guestName,
            guestPaymentId: guestPaymentId);

    private sealed class FixedProbe : IGameProcessProbe
    {
        public IReadOnlyCollection<string> GetRunningProcessNames() => [];
    }

    private sealed class FlakyProbe : IGameProcessProbe
    {
        public bool Fail { get; set; } = true;

        public IReadOnlyCollection<string> Names { get; set; } = [];

        public IReadOnlyCollection<string> GetRunningProcessNames() =>
            Fail ? throw new InvalidOperationException("process list unavailable") : Names;
    }

    private sealed class InMemoryLedgerStore : IV2LocalLedgerStore
    {
        public V2LocalLedgerStorageSnapshot? Snapshot { get; private set; }

        public bool FailWrites { get; set; }

        public V2LocalSessionLedger? ReplaceWith { get; set; }

        public Action? OnRead { get; set; }

        public Func<Task>? BeforeCommit { get; set; }

        public Task<V2LocalLedgerStorageSnapshot?> ReadAsync(CancellationToken cancellationToken = default)
        {
            var result = Snapshot;
            if (ReplaceWith is { } ledger)
            {
                Snapshot = Snapshot! with { Ledger = ledger };
                ReplaceWith = null;
            }
            OnRead?.Invoke();
            return Task.FromResult(result);
        }

        public async Task WriteAsync(
            V2LocalLedgerStorageSnapshot snapshot,
            CancellationToken cancellationToken = default,
            Func<bool>? canCommit = null)
        {
            if (FailWrites)
            {
                throw new IOException("storage unavailable");
            }
            if (canCommit is not null)
            {
                if (BeforeCommit is { } hook)
                {
                    BeforeCommit = null;
                    await hook();
                }
                if (!canCommit())
                {
                    throw new V2LocalLedgerCommitRejectedException();
                }
            }
            Snapshot = snapshot;
        }
    }
}
