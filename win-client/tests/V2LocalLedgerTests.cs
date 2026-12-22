using GameClub.Client.Domain;
using GameClub.Client.Application;
using GameClub.Client.Application.Ports;
using GameClub.Client.Contracts.Events.V2;
using GameClub.Client.Infrastructure;
using Google.Protobuf;
using Google.Protobuf.WellKnownTypes;
using Xunit;

namespace GameClub.Client.Tests;

public sealed class V2LocalLedgerTests
{
    [Fact]
    public void SignedTransferResumesTheSameChainOnlyOnItsTarget()
    {
        var source = CreateLedger();
        var operationId = Guid.NewGuid();
        var payload = new OfflineSessionSnapshotPayload
        {
            SnapshotId = Guid.NewGuid().ToString(),
            SchemaVersion = 1,
            SnapshotVersion = 2,
            IssuedAt = Timestamp.FromDateTimeOffset(DateTimeOffset.UtcNow),
            ClientId = source.ClientId.ToString(),
            SessionId = source.SessionId.ToString(),
            DeviceId = "target",
            TransferHandoff = new OfflineTransferHandoff
            {
                OperationId = operationId.ToString(),
                LastSequence = 4,
                LastPayloadHash = new string('a', 64),
                MinuteBonus = new OfflineTransferMinuteBonus
                {
                    GrantId = Guid.NewGuid().ToString(),
                    Version = 2,
                    RemainingCents = 680,
                    PaymentLimitBps = 5000,
                },
            },
        };
        var signed = new SignedOfflineSessionSnapshot
        {
            Payload = payload,
            SigningKeyId = "club-key",
            Signature = ByteString.CopyFrom([1]),
        };
        var verifier = new SnapshotVerifier(
            V2OfflineSessionSnapshotReader.SerializeDeterministic(payload), accepts: true);

        var resumed = V2OfflineSessionSnapshotReader.VerifyAndCreateTransferredLedger(
            signed, verifier, operationId, source.SessionId, "target");
        Assert.Equal(operationId, resumed.TransferOperationId);
        Assert.Equal(5, resumed.NextSequence);
        Assert.Equal(payload.TransferHandoff.LastPayloadHash, resumed.PreviousPayloadHash);
        Assert.Equal(new V2MinuteBonusBudget(Guid.Parse(payload.TransferHandoff.MinuteBonus.GrantId),
            2, 680, 5000), resumed.MinuteBonus);
        Assert.Throws<InvalidOperationException>(() =>
            V2OfflineSessionSnapshotReader.VerifyAndCreateLedger(signed, verifier));
        Assert.Throws<InvalidOperationException>(() =>
            V2OfflineSessionSnapshotReader.VerifyAndCreateTransferredLedger(
                signed, verifier, operationId, source.SessionId, "other-device"));
        Assert.Throws<InvalidOperationException>(() =>
            V2OfflineSessionSnapshotReader.VerifyAndCreateTransferredLedger(
                signed, verifier, Guid.NewGuid(), source.SessionId, "target"));

        payload.TransferHandoff.LastSequence++;
        Assert.Throws<InvalidOperationException>(() =>
            V2OfflineSessionSnapshotReader.VerifyAndCreateTransferredLedger(
                signed, verifier, operationId, source.SessionId, "target"));
    }

    [Fact]
    public void SignedGuestTransferKeepsPaidQueueWithoutRepeatingGrantedTime()
    {
        var operationId = Guid.NewGuid();
        var sessionId = Guid.NewGuid();
        var paymentId = Guid.NewGuid();
        var spentGrantId = Guid.NewGuid();
        var queuedGrantId = Guid.NewGuid();
        var payload = new OfflineSessionSnapshotPayload
        {
            SnapshotId = Guid.NewGuid().ToString(),
            SchemaVersion = 1,
            SnapshotVersion = 2,
            IssuedAt = Timestamp.FromDateTimeOffset(DateTimeOffset.UtcNow),
            ClientId = Guid.Empty.ToString(),
            SessionId = sessionId.ToString(),
            DeviceId = "target",
            WorkstationZoneId = "standard",
            LoginGrantRemainingMinutes = 1,
            TransferHandoff = new OfflineTransferHandoff
            {
                OperationId = operationId.ToString(),
                Guest = new OfflineTransferGuest { PaymentId = paymentId.ToString(), Name = "Гость" },
            },
        };
        payload.TransferHandoff.Guest.AppliedGrantIds.Add([spentGrantId.ToString(), queuedGrantId.ToString()]);
        payload.Packages.Add(new OfflinePackageSnapshot
        {
            PackageId = queuedGrantId.ToString(),
            TariffId = "vip",
            ZoneId = "vip",
            RemainingMinutes = 20,
            Status = OfflinePackageStatus.Queued,
        });
        var signed = new SignedOfflineSessionSnapshot
        {
            Payload = payload, SigningKeyId = "club-key", Signature = ByteString.CopyFrom([1]),
        };
        var verifier = new SnapshotVerifier(
            V2OfflineSessionSnapshotReader.SerializeDeterministic(payload), accepts: true);

        var ledger = V2OfflineSessionSnapshotReader.VerifyAndCreateTransferredLedger(
            signed, verifier, operationId, sessionId, "target");
        Assert.True(ledger.IsGuest);
        Assert.Equal(paymentId, ledger.GuestPaymentId);
        Assert.Equal(new[] { spentGrantId, queuedGrantId }, ledger.AppliedServerOperationIds);
        Assert.Equal(queuedGrantId.ToString(), Assert.Single(ledger.Packages).Id);
        var now = DateTimeOffset.UtcNow;
        var grantUsed = V2LocalLedgerEngine.ConsumeOneMinute(ledger, Guid.NewGuid(), now).Ledger;
        Assert.Equal(0, grantUsed.LoginGrantRemainingMinutes);
        var exhausted = V2LocalLedgerEngine.ConsumeOneMinute(grantUsed, Guid.NewGuid(), now.AddMinutes(1));
        Assert.True(exhausted.LockWorkstation);
        Assert.Equal(20, Assert.Single(exhausted.Ledger.Packages).RemainingMinutes);
    }

    [Theory]
    [InlineData(V2TransferStatus.Committed, V2LocalSessionStatus.Stopped)]
    [InlineData(V2TransferStatus.Cancelled, V2LocalSessionStatus.Active)]
    [InlineData(V2TransferStatus.Expired, V2LocalSessionStatus.Active)]
    public async Task SourceTransferRecoveryKeepsTheAgreedCheckpoint(
        V2TransferStatus outcome, V2LocalSessionStatus expected)
    {
        var now = DateTimeOffset.Parse("2026-11-16T21:20:00Z");
        var ledger = CreateLedger(loginGrantMinutes: 5) with { ActivatedAtUtc = now };
        var store = new InMemoryLedgerStore();
        var coordinator = new V2LocalLedgerCoordinator(store);
        await coordinator.InitializeAsync(ledger);
        var request = new V2PendingSourceTransfer(Guid.NewGuid(), Guid.NewGuid(), "signed-terms");

        await coordinator.BeginSourceTransferAsync(ledger.SessionId, request);
        await Assert.ThrowsAsync<InvalidOperationException>(() =>
            coordinator.ResolveSourceTransferAsync(request.OperationId, V2TransferStatus.Preparing));
        var nextMinute = now.AddMinutes(1);
        Assert.Null(await coordinator.FreezeSourceTransferAsync(request.OperationId, nextMinute));
        var minute = await coordinator.ConsumeMinuteBoundaryAsync(Guid.NewGuid(), nextMinute);
        var fact = Assert.Single(minute.OutboxFacts);
        Assert.Null(await coordinator.FreezeSourceTransferAsync(request.OperationId, nextMinute));
        await coordinator.AcknowledgeOutboxAsync([fact.EventId]);
        var checkpoint = await coordinator.FreezeSourceTransferAsync(request.OperationId, nextMinute);
        Assert.Equal(new V2TransferCheckpoint(1, fact.PayloadHash), checkpoint);

        var restarted = new V2LocalLedgerCoordinator(store);
        var recovery = await new V2LocalLedgerRecoveryCoordinator(restarted).RecoverAsync(ledger.DeviceId);
        Assert.Equal(V2LedgerRecoveryState.TransferPending, recovery.State);
        Assert.Equal(request with { Frozen = true }, recovery.PendingSourceTransfer);
        Assert.Equal(checkpoint, await restarted.FreezeSourceTransferAsync(request.OperationId, nextMinute.AddMinutes(2)));
        Assert.Empty(await new V2MinuteLedgerRunner(restarted).ConsumeDueMinutesAsync(nextMinute.AddMinutes(2)));
        await Assert.ThrowsAsync<InvalidOperationException>(() =>
            restarted.PurchasePackageAsync(Guid.NewGuid(), "package", nextMinute));
        await Assert.ThrowsAsync<InvalidOperationException>(() =>
            restarted.ResolveSourceTransferAsync(Guid.NewGuid(), outcome));

        var resolved = await restarted.ResolveSourceTransferAsync(request.OperationId, outcome);
        Assert.Equal(expected, resolved.Status);
        Assert.Equal(4, resolved.LoginGrantRemainingMinutes);
        Assert.Empty(await restarted.ReadPendingOutboxAsync());
        Assert.Null((await restarted.ReadSnapshotAsync())!.PendingSourceTransfer);
    }

    [Theory]
    [InlineData(480)]
    [InlineData(0)]
    public void SignedNightPackageCarriesWindowAndRejectsTampering(int endMinute)
    {
        var ledger = CreateLedger();
        var closesAt = DateTimeOffset.Parse("2026-10-20T00:00:00Z").AddMinutes(endMinute);
        var payload = new OfflineSessionSnapshotPayload
        {
            SnapshotId = Guid.NewGuid().ToString(), SchemaVersion = 1, SnapshotVersion = 1,
            IssuedAt = Timestamp.FromDateTime(DateTime.Parse("2026-10-19T23:00:00Z").ToUniversalTime()),
            ClientId = ledger.ClientId.ToString(), SessionId = ledger.SessionId.ToString(), DeviceId = ledger.DeviceId,
        };
        payload.Packages.Add(new OfflinePackageSnapshot
        {
            PackageId = "night", TariffId = "package", RemainingMinutes = 660, Status = OfflinePackageStatus.Active,
            UsageWindowStartMinute = 1320, UsageWindowEndMinute = (uint)endMinute,
            WindowTimezone = "Etc/UTC", UsageWindowClosesAt = Timestamp.FromDateTimeOffset(closesAt),
        });
        var verifier = new SnapshotVerifier(V2OfflineSessionSnapshotReader.SerializeDeterministic(payload), accepts: true);
        var signed = new SignedOfflineSessionSnapshot { Payload = payload, SigningKeyId = "club-key", Signature = ByteString.CopyFrom([1]) };
        var decoded = V2OfflineSessionSnapshotReader.VerifyAndCreateLedger(signed, verifier);
        var package = Assert.Single(decoded.Packages);
        Assert.Equal(1320, package.UsageWindowStartMinute);
        Assert.Equal(endMinute, package.UsageWindowEndMinute);
        Assert.Equal(closesAt, package.UsageWindowClosesAt);
        payload.Packages[0].UsageWindowEndMinute = 1;
        Assert.Throws<InvalidOperationException>(() => V2OfflineSessionSnapshotReader.VerifyAndCreateLedger(signed, verifier));
        payload.Packages[0].ClearUsageWindowEndMinute();
        var resigned = new SnapshotVerifier(V2OfflineSessionSnapshotReader.SerializeDeterministic(payload), accepts: true);
        Assert.Throws<InvalidOperationException>(() => V2OfflineSessionSnapshotReader.VerifyAndCreateLedger(signed, resigned));
    }

    [Fact]
    public async Task SignedNightPurchaseChargesOnceAndStartsPackageWithItsServerDeadline()
    {
        var now = DateTimeOffset.Parse("2026-10-19T23:00:00Z");
        var ledger = CreateLedger();
        var coordinator = new V2LocalLedgerCoordinator(new InMemoryLedgerStore());
        await coordinator.InitializeAsync(ledger);
        await coordinator.BeginPortalPackagePurchaseAsync("night");
        var receipt = ledger with
        {
            SnapshotId = Guid.NewGuid(),
            Packages = [new("night-package", "night", null, 660, V2LocalPackageStatus.Active,
                1320, 480, "Etc/UTC", now.AddHours(9))],
            Tariffs = [new("night", "Night", null, 660, 500, 0, true, false, 1320, 480, "Etc/UTC")],
        };
        var purchase = await coordinator.CompletePortalPackagePurchaseAsync("night", now, purchasedPackage: receipt);
        Assert.Equal(500, purchase.Ledger.BalanceCents);
        Assert.Equal(now.AddHours(9), purchase.Ledger.Packages[0].UsageWindowClosesAt);
        var consumed = await coordinator.ConsumeOneMinuteAsync(Guid.NewGuid(), now.AddMinutes(1));
        Assert.Equal("package_consumed", Assert.Single(consumed.OutboxFacts).EventType);
        Assert.Equal(659, consumed.Ledger.Packages[0].RemainingMinutes);
        Assert.Equal(500, consumed.Ledger.BalanceCents);
        Assert.True((await coordinator.ApplyActivePackageAsync(receipt)).IsDuplicate);
        Assert.Equal(659, (await coordinator.ReadLedgerAsync()).Packages[0].RemainingMinutes);
    }

    [Theory]
    [InlineData("2026-10-19T21:59:00Z", "per_minute_debit")]
    [InlineData("2026-10-19T22:00:00Z", "package_consumed")]
    [InlineData("2026-10-20T07:59:00Z", "package_consumed")]
    [InlineData("2026-10-20T08:00:00Z", "per_minute_debit")]
    public void QueuedNightPackageConsumesOnlyInsideItsWindow(string timestamp, string eventType)
    {
        var package = new V2LocalPackage("night", "package", null, 660,
            V2LocalPackageStatus.Queued, 1320, 480, "Etc/UTC");
        var ledger = CreateLedger(packages: [package]);
        var transition = V2LocalLedgerEngine.ConsumeOneMinute(ledger, Guid.NewGuid(), DateTimeOffset.Parse(timestamp));
        Assert.Equal(eventType, Assert.Single(transition.OutboxFacts).EventType);
        Assert.Equal(eventType == "package_consumed" ? 659 : 660, transition.Ledger.Packages[0].RemainingMinutes);
        Assert.Equal(eventType == "package_consumed" ? 1000 : 940, transition.Ledger.BalanceCents);
    }

    [Fact]
    public async Task ActiveNightWindowClosesAfterRestartAndBurnsWithoutMinuteDebit()
    {
        var closesAt = DateTimeOffset.Parse("2026-10-20T08:00:00Z");
        var ledger = CreateLedger(packages: [new("night", "package", null, 660,
            V2LocalPackageStatus.Active, 1320, 480, "Etc/UTC", closesAt)]) with
        { ActivatedAtUtc = closesAt.AddHours(-2) };
        Assert.Equal(120, V2LocalLedgerEngine.RemainingMinutes(ledger));
        var path = Path.Combine(Path.GetTempPath(), $"hubshell-night-{Guid.NewGuid():N}.json");
        try
        {
            var store = new GameClub.Client.Avalonia.Development.JsonV2LocalLedgerStore(path);
            var coordinator = new V2LocalLedgerCoordinator(store);
            await coordinator.InitializeAsync(ledger);
            await coordinator.ConsumeMinuteBoundaryAsync(Guid.NewGuid(), closesAt.AddMinutes(-1));
            coordinator = new V2LocalLedgerCoordinator(new GameClub.Client.Avalonia.Development.JsonV2LocalLedgerStore(path));
            var transition = await coordinator.ConsumeMinuteBoundaryAsync(Guid.NewGuid(), closesAt);
            Assert.True(transition.LockWorkstation);
            Assert.Equal(V2LocalSessionStatus.Stopped, transition.Ledger.Status);
            Assert.Equal(1000, transition.Ledger.BalanceCents);
            Assert.Equal(V2LocalPackageStatus.Burned, transition.Ledger.Packages[0].Status);
            Assert.Equal(0, transition.Ledger.Packages[0].RemainingMinutes);
            Assert.Equal(new[] { "package_burned", "session_stopped" }, transition.OutboxFacts.Select(item => item.EventType));
            Assert.True((await coordinator.ConsumeMinuteBoundaryAsync(Guid.NewGuid(), closesAt)).IsDuplicate);
        }
        finally
        {
            File.Delete(path);
        }
    }

    [Fact]
    public async Task ConfirmedActivationPreservesMoneyPendingFactsAndSpentMinutes()
    {
        var now = DateTimeOffset.Parse("2026-10-19T23:00:00Z");
        var ledger = CreateLedger();
        var store = new InMemoryLedgerStore();
        var coordinator = new V2LocalLedgerCoordinator(store);
        await coordinator.InitializeAsync(ledger);
        var debit = await coordinator.ConsumeOneMinuteAsync(Guid.NewGuid(), now.AddMinutes(-1));
        var receipt = ledger with { SnapshotId = Guid.NewGuid(), Packages = [new("night", "package", null,
            2, V2LocalPackageStatus.Active, 1320, 480, "Etc/UTC", now.AddHours(9))] };
        await coordinator.ApplyActivePackageAsync(receipt);
        var consumed = await coordinator.ConsumeOneMinuteAsync(Guid.NewGuid(), now);
        coordinator = new V2LocalLedgerCoordinator(store);
        Assert.True((await coordinator.ApplyActivePackageAsync(receipt)).IsDuplicate);
        Assert.Equal(1, (await coordinator.ReadLedgerAsync()).Packages[0].RemainingMinutes);
        Assert.Equal(debit.Ledger.BalanceCents, consumed.Ledger.BalanceCents);
        Assert.Equal(ledger.SnapshotId, consumed.Ledger.SnapshotId);
        var exhausted = await coordinator.ConsumeOneMinuteAsync(Guid.NewGuid(), now.AddMinutes(1));
        Assert.True((await coordinator.ApplyActivePackageAsync(receipt with { SnapshotId = Guid.NewGuid() })).IsDuplicate);
        Assert.Equal(0, (await coordinator.ReadLedgerAsync()).Packages[0].RemainingMinutes);
        Assert.Equal(3, (await coordinator.ReadSnapshotAsync())!.PendingOutbox.Count);
        await Assert.ThrowsAsync<InvalidOperationException>(() => coordinator.ApplyActivePackageAsync(
            receipt with { SessionId = Guid.NewGuid() }));
    }

    [Fact]
    public void NightForecastExcludesClosedQueueAndUsesLocalTimezoneIncludingMidnight()
    {
        var now = DateTimeOffset.Parse("2026-10-19T18:00:00Z"); // 21:00 Moscow
        var package = new V2LocalPackage("night", "package", null, 660,
            V2LocalPackageStatus.Queued, 1320, 0, "Europe/Moscow");
        var ledger = CreateLedger(balanceCents: 60, packages: [package]);
        Assert.Equal(1, V2LocalLedgerEngine.RemainingMinutes(ledger, now));
        var started = V2LocalLedgerEngine.ConsumeOneMinute(ledger, Guid.NewGuid(), now.AddHours(1));
        Assert.Equal(DateTimeOffset.Parse("2026-10-19T21:00:00Z"), started.Ledger.Packages[0].UsageWindowClosesAt);
        Assert.Equal(120, V2LocalLedgerEngine.RemainingMinutes(started.Ledger, now.AddHours(1)));
        Assert.Equal(0, V2LocalLedgerEngine.RemainingMinutes(started.Ledger, now.AddHours(3)));
    }

    [Fact]
    public async Task MinuteBonusCanReenableAfterDisabledMinuteWithoutDebitingMoney()
    {
        var ledger = CreateLedger(balanceCents: 1000, loginGrantMinutes: 0) with {
            Packages = [], Tariffs = [new("minute", "Minute", null, 0, 0, 100, false, true)],
        };
        var coordinator = new V2LocalLedgerCoordinator(new InMemoryLedgerStore());
        await coordinator.InitializeAsync(ledger);
        await coordinator.EnableMinuteBonusAsync((request, _) => Task.FromResult(
            new V2MinuteBonusGrant(Guid.NewGuid(), 1, request, 5000, 10000)));
        var paidWithBonus = await coordinator.ConsumeOneMinuteAsync(Guid.NewGuid(), DateTimeOffset.UtcNow);
        Assert.Equal(1000, paidWithBonus.Ledger.BalanceCents);
        await coordinator.DisableMinuteBonusAsync(Guid.NewGuid(), DateTimeOffset.UtcNow);
        var paidWithMoney = await coordinator.ConsumeOneMinuteAsync(Guid.NewGuid(), DateTimeOffset.UtcNow);
        Assert.Equal(900, paidWithMoney.Ledger.BalanceCents);
        var enabledAgain = await coordinator.EnableMinuteBonusAsync((request, _) => Task.FromResult(
            new V2MinuteBonusGrant(Guid.NewGuid(), 2, request, 4900, 10000)));
        Assert.True(enabledAgain.MinuteBonus!.Enabled);
        var next = await coordinator.ConsumeOneMinuteAsync(Guid.NewGuid(), DateTimeOffset.UtcNow);
        Assert.Equal(900, next.Ledger.BalanceCents);
        Assert.Equal(4800, next.Ledger.MinuteBonus!.RemainingCents);
    }

    [Fact]
    public async Task CancelledLostMinuteBonusRequestNeverEnablesAfterRestart()
    {
        var ledger = CreateLedger(balanceCents: 1000, loginGrantMinutes: 0) with {
            Packages = [], Tariffs = [new("minute", "Minute", null, 0, 0, 100, false, true)],
        };
        var store = new InMemoryLedgerStore();
        var coordinator = new V2LocalLedgerCoordinator(store);
        await coordinator.InitializeAsync(ledger);
        V2MinuteBonusRequest? original = null;
        await Assert.ThrowsAsync<IOException>(() => coordinator.EnableMinuteBonusAsync((request, _) => {
            original = request; return Task.FromException<V2MinuteBonusGrant>(new IOException("lost"));
        }));
        await coordinator.ConsumeOneMinuteAsync(Guid.NewGuid(), DateTimeOffset.UtcNow);
        await coordinator.DisableMinuteBonusAsync(Guid.NewGuid(), DateTimeOffset.UtcNow);
        var restarted = new V2LocalLedgerCoordinator(store);
        Assert.True((await restarted.ReadPendingMinuteBonusAsync()).CancellationPending);
        await Assert.ThrowsAsync<InvalidOperationException>(() => restarted.EnableMinuteBonusAsync((_, _) => throw new Exception("must not issue")));
        await Assert.ThrowsAsync<IOException>(() => restarted.SynchronizeMinuteBonusCancellationAsync((_, _) => throw new IOException("offline")));
        Assert.True((await restarted.ReadPendingMinuteBonusAsync()).CancellationPending);
        await restarted.SynchronizeMinuteBonusCancellationAsync((request, _) => {
            Assert.Equal(original!.IdempotencyKey, request.IdempotencyKey);
            Assert.Equal(1, request.LastSequence);
            return Task.CompletedTask;
        });
        Assert.Null((await restarted.ReadPendingMinuteBonusAsync()).Request);
        Assert.Null((await restarted.ReadLedgerAsync())!.MinuteBonus);
        var enabled = await restarted.EnableMinuteBonusAsync((request, _) => {
            Assert.NotEqual(original!.IdempotencyKey, request.IdempotencyKey);
            return Task.FromResult(new V2MinuteBonusGrant(Guid.NewGuid(), 2, request, 100, 10000));
        });
        Assert.True(enabled.MinuteBonus!.Enabled);
        Assert.Equal(900, enabled.BalanceCents);
    }

    [Theory]
    [InlineData(2000, 20, 80)]
    [InlineData(10000, 100, 0)]
    public void MinuteBonusConsumesSignedBudgetAndDisablesWithoutConnection(int cap, long bonus, long money)
    {
        var ledger = CreateLedger(balanceCents: 1000, loginGrantMinutes: 0) with {
            Packages = [], Tariffs = [new("minute", "Minute", null, 0, 0, 100, false, true)],
        };
        var request = new V2MinuteBonusRequest(ledger.ClientId, ledger.SessionId, ledger.DeviceId, ledger.SnapshotId,
            ledger.SnapshotVersion, 0, null, "enable");
        var grant = new V2MinuteBonusGrant(Guid.NewGuid(), 1, request, 200, cap);
        ledger = V2LocalLedgerEngine.ApplyMinuteBonusGrant(ledger, grant);
        Assert.True(V2LocalLedgerEngine.RemainingMinutes(ledger) > 10);
        var action = Guid.NewGuid();
        var minute = V2LocalLedgerEngine.ConsumeOneMinute(ledger, action, DateTimeOffset.UtcNow);
        Assert.Equal(1000 - money, minute.Ledger.BalanceCents);
        Assert.Equal(200 - bonus, minute.Ledger.MinuteBonus!.RemainingCents);
        using var payload = System.Text.Json.JsonDocument.Parse(Assert.Single(minute.OutboxFacts).PayloadJson);
        Assert.Equal(money, payload.RootElement.GetProperty("amount_cents").GetInt64());
        Assert.Equal(bonus, payload.RootElement.GetProperty("bonus_amount_cents").GetInt64());
        Assert.Equal(minute.Ledger, V2LocalLedgerEngine.ApplyMinuteBonusGrant(minute.Ledger, grant));
        Assert.True(V2LocalLedgerEngine.ConsumeOneMinute(minute.Ledger, action, DateTimeOffset.UtcNow).IsDuplicate);
        var disabled = V2LocalLedgerEngine.DisableMinuteBonus(minute.Ledger, Guid.NewGuid(), DateTimeOffset.UtcNow);
        Assert.Equal("bonus_payment_disabled", Assert.Single(disabled.OutboxFacts).EventType);
        Assert.False(disabled.Ledger.MinuteBonus!.Enabled);
        var next = V2LocalLedgerEngine.ConsumeOneMinute(disabled.Ledger, Guid.NewGuid(), DateTimeOffset.UtcNow);
        Assert.Equal(900 - money, next.Ledger.BalanceCents);
        Assert.Equal(200 - bonus, next.Ledger.MinuteBonus!.RemainingCents);
        Assert.Throws<InvalidOperationException>(() => V2LocalLedgerEngine.ApplyMinuteBonusGrant(next.Ledger, grant with { Version = 2 }));
    }

    [Fact]
    public async Task MinuteBonusRequestSurvivesLostResponseAndRestartWithoutResettingLedger()
    {
        var ledger = CreateLedger(balanceCents: 0, loginGrantMinutes: 0) with {
            Packages = [], Tariffs = [new("minute", "Minute", null, 0, 0, 100, false, true)],
        };
        var store = new InMemoryLedgerStore();
        var coordinator = new V2LocalLedgerCoordinator(store);
        await coordinator.InitializeAsync(ledger);
        V2MinuteBonusRequest? original = null;
        await Assert.ThrowsAsync<IOException>(() => coordinator.EnableMinuteBonusAsync((request, _) => {
            original = request;
            return Task.FromException<V2MinuteBonusGrant>(new IOException("response lost"));
        }));
        Assert.Equal(ledger, await coordinator.ReadLedgerAsync());
        var restarted = new V2LocalLedgerCoordinator(store);
        var enabled = await restarted.EnableMinuteBonusAsync((request, _) => {
            Assert.Equal(original, request);
            return Task.FromResult(new V2MinuteBonusGrant(Guid.NewGuid(), 1, request, 100, 10000));
        });
        Assert.Equal(ledger.SnapshotId, enabled.SnapshotId);
        Assert.Equal(1, V2LocalLedgerEngine.RemainingMinutes(enabled));
        var minute = await restarted.ConsumeOneMinuteAsync(Guid.NewGuid(), DateTimeOffset.UtcNow);
        Assert.Equal(0, minute.Ledger.BalanceCents);
        Assert.Equal(0, minute.Ledger.MinuteBonus!.RemainingCents);
        Assert.Equal(V2LocalSessionStatus.Active, minute.Ledger.Status);
        Assert.Equal(V2LocalSessionStatus.Exhausted, (await restarted.ConsumeOneMinuteAsync(Guid.NewGuid(), DateTimeOffset.UtcNow)).Ledger.Status);
    }

    [Fact]
    public void MinuteBonusSignatureCoversBudgetAndCheckpoint()
    {
        var payload = new MinuteBonusBudgetPayload { GrantId = Guid.NewGuid().ToString(), SchemaVersion = 1, GrantVersion = 1,
            ClientId = Guid.NewGuid().ToString(), SessionId = Guid.NewGuid().ToString(), DeviceId = "device",
            SnapshotId = Guid.NewGuid().ToString(), SnapshotVersion = 1, CheckpointSequence = 0,
            BudgetCents = 1234, PaymentLimitBps = 10000, IssuedAt = Timestamp.FromDateTime(DateTime.UtcNow), IdempotencyKey = "enable" };
        var signed = new SignedMinuteBonusBudget { Payload = payload, SigningKeyId = "club", Signature = ByteString.CopyFrom([1]) };
        var verifier = new SnapshotVerifier(payload.ToByteArray(), accepts: true);
        var grant = V2OfflineSessionSnapshotReader.VerifyMinuteBonusBudget(signed, verifier);
        Assert.Equal(1234, grant.BudgetCents);
        payload.BudgetCents++;
        Assert.Throws<InvalidOperationException>(() => V2OfflineSessionSnapshotReader.VerifyMinuteBonusBudget(signed, verifier));
    }

    [Theory]
    [InlineData(0, 100, true)]
    [InlineData(80, 20, true)]
    [InlineData(-1, 101, false)]
    [InlineData(100, 1, false)]
    public void SignedPackagePaymentIsValidatedBeforeLocalUse(long money, long bonus, bool valid)
    {
        var payload = new OfflineSessionSnapshotPayload {
            SnapshotId = Guid.NewGuid().ToString(), SchemaVersion = 1, SnapshotVersion = 1,
            IssuedAt = Timestamp.FromDateTime(DateTime.UtcNow), ClientId = Guid.NewGuid().ToString(),
            SessionId = Guid.NewGuid().ToString(), DeviceId = "device-01", PolicyVersion = "policy",
            PurchaseIdempotencyKey = "purchase", PurchaseMoneyCents = money, PurchaseBonusCents = bonus,
        };
        payload.Packages.Add(new OfflinePackageSnapshot { PackageId = Guid.NewGuid().ToString(), TariffId = "tariff", RemainingMinutes = 2, Status = OfflinePackageStatus.Queued });
        payload.Tariffs.Add(new OfflineTariffSnapshot { TariffId = "tariff", PackageMinutes = 2, PackagePriceCents = 100, IsPurchasable = true });
        var bytes = V2OfflineSessionSnapshotReader.SerializeDeterministic(payload);
        var signed = new SignedOfflineSessionSnapshot { Payload = payload, SigningKeyId = "club-key", Signature = ByteString.CopyFrom([1]) };
        var verifier = new SnapshotVerifier(bytes, accepts: true);
        if (!valid)
        {
            Assert.Throws<InvalidOperationException>(() => V2OfflineSessionSnapshotReader.VerifyAndCreateLedger(signed, verifier));
            return;
        }
        var ledger = V2OfflineSessionSnapshotReader.VerifyAndCreateLedger(signed, verifier);
        Assert.Equal(new V2PackagePayment(money, bonus), ledger.PurchasePayment);
        payload.PurchaseBonusCents++;
        Assert.Throws<InvalidOperationException>(() => V2OfflineSessionSnapshotReader.VerifyAndCreateLedger(signed, verifier));
    }

    [Theory]
    [InlineData(20, 80)]
    [InlineData(100, 0)]
    public async Task SignedBonusPurchaseDebitsOnlyMoneyAndPersistsConfirmedChoice(long bonus, long money)
    {
        var original = CreateLedger(balanceCents: 500, loginGrantMinutes: 0);
        var store = new InMemoryLedgerStore();
        var coordinator = new V2LocalLedgerCoordinator(store);
        await coordinator.InitializeAsync(original);
        var confirmation = new BonusPurchaseConfirmation(100, bonus, money, 0);
        var pending = await coordinator.BeginPortalPackagePurchaseAsync("new", bonusConfirmation: confirmation);
        var restarted = new V2LocalLedgerCoordinator(store);
        Assert.Equal(pending, await restarted.ReadPendingPortalPackagePurchaseAsync());
        await Assert.ThrowsAsync<InvalidOperationException>(() => restarted.BeginPortalPackagePurchaseAsync(
            "new", bonusConfirmation: confirmation with { BonusCents = bonus + 1 }));
        var receipt = original with {
            BalanceCents = 99999,
            Packages = [new(Guid.NewGuid().ToString(), "new", null, 2, V2LocalPackageStatus.Queued)],
            Tariffs = [new("new", "New", null, 2, 100, 0, true)],
            PurchasePayment = new(money, bonus),
        };
        await Assert.ThrowsAsync<InvalidOperationException>(() => restarted.CompletePortalPackagePurchaseAsync("new", DateTimeOffset.UtcNow));
        await Assert.ThrowsAsync<InvalidOperationException>(() => restarted.CompletePortalPackagePurchaseAsync(
            "new", DateTimeOffset.UtcNow, purchasedPackage: receipt with { PurchasePayment = new(money + 1, bonus) }));
        Assert.Equal(original, await restarted.ReadLedgerAsync());
        var result = await restarted.CompletePortalPackagePurchaseAsync("new", DateTimeOffset.UtcNow, purchasedPackage: receipt);
        Assert.Equal(500 - money, result.Ledger.BalanceCents);
        Assert.Equal(original.SnapshotId, result.Ledger.SnapshotId);
        Assert.Null(await restarted.ReadPendingPortalPackagePurchaseAsync());
        using var payload = System.Text.Json.JsonDocument.Parse(Assert.Single(result.OutboxFacts).PayloadJson);
        Assert.Equal(money, payload.RootElement.GetProperty("amount_cents").GetInt64());
        Assert.Equal(bonus, payload.RootElement.GetProperty("bonus_amount_cents").GetInt64());
    }

    [Fact]
    public async Task SignedPurchaseAddsNewTariffAtNegativeBalanceWithoutReplacingLedger()
    {
        var original = CreateLedger(balanceCents: -500, loginGrantMinutes: 0) with { DebtLimitCents = 1_000 };
        var store = new InMemoryLedgerStore();
        var coordinator = new V2LocalLedgerCoordinator(store);
        await coordinator.InitializeAsync(original);
        var pending = await coordinator.BeginPortalPackagePurchaseAsync("new-tariff");
        var packageId = Guid.NewGuid().ToString();
        var receipt = original with
        {
            SnapshotId = Guid.NewGuid(), BalanceCents = 99_999,
            Packages = [new(packageId, "new-tariff", null, 2, V2LocalPackageStatus.Active)],
            Tariffs = [new("new-tariff", "New 2 minutes", null, 2, 100, 0, true)],
        };
        await Assert.ThrowsAsync<InvalidOperationException>(() => coordinator.CompletePortalPackagePurchaseAsync(
            "new-tariff", DateTimeOffset.UtcNow, purchasedPackage: receipt with { SessionId = Guid.NewGuid() }));
        Assert.Equal(original, await coordinator.ReadLedgerAsync());
        var purchase = await coordinator.CompletePortalPackagePurchaseAsync(
            "new-tariff", DateTimeOffset.UtcNow, purchasedPackage: receipt);
        Assert.Equal(-600, purchase.Ledger.BalanceCents);
        Assert.Equal(original.SnapshotId, purchase.Ledger.SnapshotId);
        Assert.Equal(1_000, purchase.Ledger.DebtLimitCents);
        Assert.Equal(packageId, Assert.Single(purchase.Ledger.Packages).Id);
        using var payload = System.Text.Json.JsonDocument.Parse(Assert.Single(purchase.OutboxFacts).PayloadJson);
        Assert.Equal(pending.IdempotencyKey, payload.RootElement.GetProperty("purchase_idempotency_key").GetString());
        var minute = await coordinator.ConsumeOneMinuteAsync(Guid.NewGuid(), DateTimeOffset.UtcNow);
        Assert.Equal(1, Assert.Single(minute.Ledger.Packages).RemainingMinutes);
        Assert.Equal(-600, minute.Ledger.BalanceCents);
        Assert.Null(await coordinator.ReadPendingPortalPackagePurchaseAsync());
    }

    [Fact]
    public void ConsumesLoginGrantBeforePackageAndBalance()
    {
        var ledger = CreateLedger(loginGrantMinutes: 2);

        var transition = V2LocalLedgerEngine.ConsumeOneMinute(
            ledger,
            Guid.NewGuid(),
            DateTimeOffset.Parse("2026-09-27T12:00:00Z"));

        Assert.Equal(1, transition.Ledger.LoginGrantRemainingMinutes);
        Assert.Equal(1_000, transition.Ledger.BalanceCents);
        var fact = Assert.Single(transition.OutboxFacts);
        Assert.Equal("login_grant_consumed", fact.EventType);
        Assert.Equal(1, fact.Sequence);
        Assert.Null(fact.PreviousHash);
    }

    [Fact]
    public void GuestLedgerConsumesLocallyWithoutClientProfileFacts()
    {
        var ledger = CreateLedger(
            balanceCents: 0,
            packages: [new V2LocalPackage("guest-package", "guest", null, 1, V2LocalPackageStatus.Active)])
            with
        {
            ClientId = Guid.Empty,
            GuestName = "Гость",
            GuestPaymentId = Guid.NewGuid(),
        };

        var transition = V2LocalLedgerEngine.ConsumeOneMinute(
            ledger,
            Guid.NewGuid(),
            DateTimeOffset.UtcNow);

        Assert.Empty(transition.OutboxFacts);
        Assert.Equal(0, Assert.Single(transition.Ledger.Packages).RemainingMinutes);
        Assert.Equal(V2LocalSessionStatus.Active, transition.Ledger.Status);
    }

    [Fact]
    public void ActivatesQueuedPackageAndConsumesItBeforePerMinuteDebit()
    {
        var ledger = CreateLedger(
            packages:
            [
                new V2LocalPackage("package-1", "package", null, 1, V2LocalPackageStatus.Queued),
            ]);

        var transition = V2LocalLedgerEngine.ConsumeOneMinute(
            ledger,
            Guid.NewGuid(),
            DateTimeOffset.UtcNow);

        var package = Assert.Single(transition.Ledger.Packages);
        Assert.Equal(V2LocalPackageStatus.Exhausted, package.Status);
        Assert.Equal(0, package.RemainingMinutes);
        Assert.Equal("package_consumed", Assert.Single(transition.OutboxFacts).EventType);
        Assert.Equal(1_000, transition.Ledger.BalanceCents);
    }

    [Fact]
    public void DebitsPerMinuteOnlyInsideKnownDebtLimit()
    {
        var ledger = CreateLedger(balanceCents: 20, debtLimitCents: 50);

        var transition = V2LocalLedgerEngine.ConsumeOneMinute(
            ledger,
            Guid.NewGuid(),
            DateTimeOffset.UtcNow);

        Assert.Equal(-40, transition.Ledger.BalanceCents);
        Assert.Equal("per_minute_debit", Assert.Single(transition.OutboxFacts).EventType);

        var exhausted = V2LocalLedgerEngine.ConsumeOneMinute(
            transition.Ledger,
            Guid.NewGuid(),
            DateTimeOffset.UtcNow);

        Assert.Equal(V2LocalSessionStatus.Exhausted, exhausted.Ledger.Status);
        Assert.True(exhausted.LockWorkstation);
        Assert.Equal("session_stopped", Assert.Single(exhausted.OutboxFacts).EventType);
    }

    [Fact]
    public void PurchasesKnownPackageLocallyAndAddsItToQueue()
    {
        var ledger = CreateLedger(balanceCents: 1_000);

        var transition = V2LocalLedgerEngine.PurchasePackage(
            ledger,
            Guid.NewGuid(),
            "package",
            DateTimeOffset.UtcNow);

        Assert.Equal(700, transition.Ledger.BalanceCents);
        var package = Assert.Single(transition.Ledger.Packages);
        Assert.Equal("package", package.TariffId);
        Assert.Equal(30, package.RemainingMinutes);
        Assert.Equal(V2LocalPackageStatus.Queued, package.Status);
        Assert.Equal("package_purchased", Assert.Single(transition.OutboxFacts).EventType);
    }

    [Fact]
    public void ServerStopStopsBillingAndBurnsTheActivePackageWithoutClientStopFact()
    {
        var ledger = CreateLedger(
            packages:
            [
                new V2LocalPackage("active", "package", null, 12, V2LocalPackageStatus.Active),
                new V2LocalPackage("queued", "package", null, 30, V2LocalPackageStatus.Queued),
            ]);

        var transition = V2LocalLedgerEngine.ApplyServerStop(ledger);
        var repeated = V2LocalLedgerEngine.ApplyServerStop(transition.Ledger);

        Assert.Equal(V2LocalSessionStatus.Stopped, transition.Ledger.Status);
        Assert.True(transition.LockWorkstation);
        Assert.Empty(transition.OutboxFacts);
        Assert.Equal(V2LocalPackageStatus.Burned,
            transition.Ledger.Packages.Single(item => item.Id == "active").Status);
        Assert.Equal(V2LocalPackageStatus.Queued,
            transition.Ledger.Packages.Single(item => item.Id == "queued").Status);
        Assert.True(repeated.IsDuplicate);
        Assert.Equal(transition.Ledger, repeated.Ledger);
    }

    [Fact]
    public async Task NextSessionPreservesPendingFactsFromTheCompletedSession()
    {
        var store = new InMemoryLedgerStore();
        var coordinator = new V2LocalLedgerCoordinator(store);
        var previous = CreateLedger();
        var next = CreateLedger() with
        {
            SnapshotId = Guid.NewGuid(),
            SessionId = Guid.NewGuid(),
        };
        await coordinator.InitializeAsync(previous);
        await coordinator.StopEarlyAsync(Guid.NewGuid(), DateTimeOffset.UtcNow);
        var pending = await coordinator.ReadPendingOutboxAsync();

        await coordinator.InitializeNextSessionAsync(next);

        var snapshot = Assert.IsType<V2LocalLedgerStorageSnapshot>(await store.ReadAsync());
        Assert.Equal(next.SessionId, snapshot.Ledger.SessionId);
        Assert.Equal(pending, snapshot.PendingOutbox);
    }

    [Fact]
    public async Task PortalPackagePurchaseKeepsOneIdempotencyKeyUntilLocalCompletion()
    {
        var store = new InMemoryLedgerStore();
        var ledger = new V2LocalLedgerCoordinator(store);
        await ledger.InitializeAsync(CreateLedger(balanceCents: 310));

        var pending = await ledger.BeginPortalPackagePurchaseAsync("package");
        await ledger.ConsumeOneMinuteAsync(Guid.NewGuid(), DateTimeOffset.UtcNow);
        var recoveredCoordinator = new V2LocalLedgerCoordinator(store);
        var retried = await recoveredCoordinator.BeginPortalPackagePurchaseAsync("package");
        Assert.Equal(pending, retried);

        var transition = await recoveredCoordinator.CompletePortalPackagePurchaseAsync(
            "package",
            DateTimeOffset.UtcNow);
        var snapshot = Assert.IsType<V2LocalLedgerStorageSnapshot>(await store.ReadAsync());

        Assert.Equal(-50, transition.Ledger.BalanceCents);
        Assert.Equal(-50, snapshot.Ledger.BalanceCents);
        Assert.Single(snapshot.Ledger.Packages);
        Assert.Equal(
            ["per_minute_debit", "package_purchased"],
            snapshot.PendingOutbox.Select(fact => fact.EventType));
        Assert.Null(snapshot.PendingPortalPackagePurchase);
    }

    [Fact]
    public void EarlyExitBurnsOnlyActivePackageAndKeepsQueuedPackages()
    {
        var ledger = CreateLedger(
            packages:
            [
                new V2LocalPackage("active", "package", null, 12, V2LocalPackageStatus.Active),
                new V2LocalPackage("queued", "package", null, 30, V2LocalPackageStatus.Queued),
            ]);

        var transition = V2LocalLedgerEngine.StopEarly(
            ledger,
            Guid.NewGuid(),
            DateTimeOffset.UtcNow);

        Assert.Equal(V2LocalSessionStatus.Stopped, transition.Ledger.Status);
        Assert.True(transition.LockWorkstation);
        Assert.Equal(
            ["package_burned", "session_stopped"],
            transition.OutboxFacts.Select(item => item.EventType));
        Assert.Equal(
            V2LocalPackageStatus.Burned,
            transition.Ledger.Packages.Single(item => item.Id == "active").Status);
        var queued = transition.Ledger.Packages.Single(item => item.Id == "queued");
        Assert.Equal(V2LocalPackageStatus.Queued, queued.Status);
        Assert.Equal(30, queued.RemainingMinutes);
    }

    [Fact]
    public void EarlyExitBurnsActiveLoginGrantWithDedicatedFact()
    {
        var ledger = CreateLedger(loginGrantMinutes: 5);

        var transition = V2LocalLedgerEngine.StopEarly(
            ledger,
            Guid.NewGuid(),
            DateTimeOffset.UtcNow);

        Assert.Equal(0, transition.Ledger.LoginGrantRemainingMinutes);
        Assert.Equal(
            ["login_grant_burned", "session_stopped"],
            transition.OutboxFacts.Select(item => item.EventType));
    }

    [Fact]
    public void RepeatedLocalActionDoesNotCreateSecondDebit()
    {
        var actionId = Guid.NewGuid();
        var first = V2LocalLedgerEngine.ConsumeOneMinute(
            CreateLedger(), actionId, DateTimeOffset.UtcNow);

        var duplicate = V2LocalLedgerEngine.ConsumeOneMinute(
            first.Ledger, actionId, DateTimeOffset.UtcNow);

        Assert.True(duplicate.IsDuplicate);
        Assert.Equal(first.Ledger, duplicate.Ledger);
        Assert.Empty(duplicate.OutboxFacts);
    }

    [Fact]
    public void AppliesServerBalanceDeltaOnceWithoutReplacingPendingLocalBalance()
    {
        var afterDebit = V2LocalLedgerEngine.ConsumeOneMinute(
            CreateLedger(balanceCents: 100), Guid.NewGuid(), DateTimeOffset.UtcNow).Ledger;
        var depositOperation = Guid.NewGuid();

        var credited = V2LocalLedgerEngine.ApplyBalanceCredit(afterDebit, depositOperation, 500);
        var duplicate = V2LocalLedgerEngine.ApplyBalanceCredit(credited.Ledger, depositOperation, 500);

        Assert.Equal(540, credited.Ledger.BalanceCents);
        Assert.True(duplicate.IsDuplicate);
        Assert.Equal(540, duplicate.Ledger.BalanceCents);
    }

    [Fact]
    public async Task CoordinatorPersistsDebitAndOutboxAsOneLogicalChange()
    {
        var store = new InMemoryLedgerStore();
        var coordinator = new V2LocalLedgerCoordinator(store);
        await coordinator.InitializeAsync(CreateLedger());

        var transition = await coordinator.ConsumeOneMinuteAsync(
            Guid.NewGuid(),
            DateTimeOffset.UtcNow);
        var persisted = Assert.IsType<V2LocalLedgerStorageSnapshot>(await store.ReadAsync());

        Assert.Equal(940, persisted.Ledger.BalanceCents);
        Assert.Equal(transition.OutboxFacts, persisted.PendingOutbox);

        await coordinator.AcknowledgeOutboxAsync([transition.OutboxFacts[0].EventId]);

        Assert.Empty(await coordinator.ReadPendingOutboxAsync());
    }

    [Fact]
    public async Task CoordinatorPersistsServerCreditWithoutAddingItToClientOutbox()
    {
        var store = new InMemoryLedgerStore();
        var coordinator = new V2LocalLedgerCoordinator(store);
        await coordinator.InitializeAsync(CreateLedger(balanceCents: 100));

        var transition = await coordinator.ApplyBalanceCreditAsync(
            Guid.NewGuid(),
            Guid.NewGuid(),
            500);
        var persisted = Assert.IsType<V2LocalLedgerStorageSnapshot>(await store.ReadAsync());

        Assert.Equal(600, transition.Ledger.BalanceCents);
        Assert.Equal(600, persisted.Ledger.BalanceCents);
        Assert.Empty(persisted.PendingOutbox);
        Assert.Single(persisted.ClientInbox);
    }

    [Fact]
    public async Task CoordinatorAcceptsSameServerCreditOnlyOnceThroughClientInbox()
    {
        var store = new InMemoryLedgerStore();
        var coordinator = new V2LocalLedgerCoordinator(store);
        await coordinator.InitializeAsync(CreateLedger(balanceCents: 100));
        var eventId = Guid.NewGuid();
        var operationId = Guid.NewGuid();

        var first = await coordinator.ApplyBalanceCreditAsync(eventId, operationId, 500);
        var duplicate = await coordinator.ApplyBalanceCreditAsync(eventId, operationId, 500);

        Assert.Equal(600, first.Ledger.BalanceCents);
        Assert.True(duplicate.IsDuplicate);
        Assert.Equal(600, duplicate.Ledger.BalanceCents);
        Assert.Empty(await coordinator.ReadPendingOutboxAsync());
    }

    [Fact]
    public async Task ServerEventProcessorChecksTargetAndPersistsBalanceCreditBeforeAcknowledgement()
    {
        var store = new InMemoryLedgerStore();
        var coordinator = new V2LocalLedgerCoordinator(store);
        await coordinator.InitializeAsync(CreateLedger(balanceCents: 100));
        var processor = new V2ServerEventProcessor(coordinator);
        var message = CreateServerBalanceCredit();

        var accepted = await processor.ProcessAsync(message);
        var duplicate = await processor.ProcessAsync(message);
        var persisted = Assert.IsType<V2LocalLedgerStorageSnapshot>(await store.ReadAsync());

        Assert.Equal(V2EventProcessingStatus.Accepted, accepted.Status);
        Assert.Equal(V2EventProcessingStatus.Duplicate, duplicate.Status);
        Assert.Equal(600, persisted.Ledger.BalanceCents);
        Assert.Single(persisted.ClientInbox);
    }

    [Fact]
    public async Task ServerEventProcessorRejectsAnotherSessionWithoutChangingLedger()
    {
        var store = new InMemoryLedgerStore();
        var coordinator = new V2LocalLedgerCoordinator(store);
        await coordinator.InitializeAsync(CreateLedger(balanceCents: 100));
        var processor = new V2ServerEventProcessor(coordinator);
        var message = CreateServerBalanceCredit();
        message.SessionId = "00000000-0000-0000-0000-000000000099";

        var rejected = await processor.ProcessAsync(message);
        var persisted = Assert.IsType<V2LocalLedgerStorageSnapshot>(await store.ReadAsync());

        Assert.Equal(V2EventProcessingStatus.Rejected, rejected.Status);
        Assert.Equal("target_mismatch", rejected.ReasonCode);
        Assert.Equal(100, persisted.Ledger.BalanceCents);
        Assert.Empty(persisted.ClientInbox);
        Assert.NotNull(persisted.ServerEventIssues);
        var issue = Assert.Single(persisted.ServerEventIssues!);
        Assert.Equal("target_mismatch", issue.ReasonCode);
        Assert.Equal(1, issue.Attempts);
    }

    [Fact]
    public async Task ServerEventProcessorRejectsChangedPayloadEvenWhenTargetMatches()
    {
        var store = new InMemoryLedgerStore();
        var coordinator = new V2LocalLedgerCoordinator(store);
        await coordinator.InitializeAsync(CreateLedger(balanceCents: 100));
        var processor = new V2ServerEventProcessor(coordinator);
        var message = CreateServerBalanceCredit();
        message.PayloadJson = "{\"amount_delta_cents\":900,\"currency\":\"RUB\",\"deposit_operation_id\":\"00000000-0000-0000-0000-000000000301\",\"payment_method_types\":[\"cash\"]}";

        var rejected = await processor.ProcessAsync(message);
        var persisted = Assert.IsType<V2LocalLedgerStorageSnapshot>(await store.ReadAsync());

        Assert.Equal(V2EventProcessingStatus.Rejected, rejected.Status);
        Assert.Equal("invalid_server_event", rejected.ReasonCode);
        Assert.Equal(100, persisted.Ledger.BalanceCents);
        Assert.Empty(persisted.ClientInbox);
    }

    [Fact]
    public async Task OutboxPublisherAcknowledgesOnlyFactsConfirmedByTransportInOrder()
    {
        var store = new InMemoryLedgerStore();
        var coordinator = new V2LocalLedgerCoordinator(store);
        await coordinator.InitializeAsync(CreateLedger(loginGrantMinutes: 2));
        await coordinator.ConsumeOneMinuteAsync(Guid.NewGuid(), DateTimeOffset.UtcNow);
        await coordinator.ConsumeOneMinuteAsync(Guid.NewGuid(), DateTimeOffset.UtcNow);
        var transport = new RecordingClientPublisher(failOnCall: 2);
        var publisher = new V2ClientOutboxPublisher(coordinator, transport);

        var published = await publisher.PublishPendingAsync();

        Assert.Equal(1, published);
        Assert.Equal(2, transport.Facts.Count);
        var pending = await coordinator.ReadPendingOutboxAsync();
        Assert.Single(pending);
        Assert.Equal(transport.Facts[1].EventId, pending[0].EventId);
    }

    [Fact]
    public async Task OutboxPublisherReportsTransportFailureWithoutDroppingTheFact()
    {
        var store = new InMemoryLedgerStore();
        var coordinator = new V2LocalLedgerCoordinator(store);
        await coordinator.InitializeAsync(CreateLedger(loginGrantMinutes: 1));
        await coordinator.ConsumeOneMinuteAsync(Guid.NewGuid(), DateTimeOffset.UtcNow);
        var transport = new RecordingClientPublisher(failOnCall: 1);

        var result = await new V2ClientOutboxPublisher(coordinator, transport)
            .TryPublishPendingAsync();

        Assert.False(result.IsSuccessful);
        Assert.Equal(0, result.PublishedCount);
        Assert.Equal(1, result.PendingCount);
        Assert.Single(await coordinator.ReadPendingOutboxAsync());
    }

    [Fact]
    public async Task OutboxWorkerBacksOffAndRetriesTheSameFactInOrder()
    {
        var store = new InMemoryLedgerStore();
        var coordinator = new V2LocalLedgerCoordinator(store);
        await coordinator.InitializeAsync(CreateLedger(loginGrantMinutes: 1));
        await coordinator.ConsumeOneMinuteAsync(Guid.NewGuid(), DateTimeOffset.UtcNow);
        var transport = new FlakyClientPublisher(failuresBeforeSuccess: 2);
        var publisher = new V2ClientOutboxPublisher(coordinator, transport);
        var delays = new List<TimeSpan>();
        using var cancellation = new CancellationTokenSource();
        var worker = new V2ClientOutboxWorker(
            publisher,
            pollInterval: TimeSpan.FromSeconds(5),
            initialRetryDelay: TimeSpan.FromSeconds(1),
            maximumRetryDelay: TimeSpan.FromSeconds(4),
            delay: (delay, _) =>
            {
                delays.Add(delay);
                if (delays.Count == 3)
                {
                    cancellation.Cancel();
                }
                return Task.CompletedTask;
            });

        await worker.RunAsync(cancellation.Token);

        Assert.Equal(
            [TimeSpan.FromSeconds(1), TimeSpan.FromSeconds(2), TimeSpan.FromSeconds(5)],
            delays);
        Assert.Equal(3, transport.Attempts);
        Assert.Empty(await coordinator.ReadPendingOutboxAsync());
    }

    [Fact]
    public async Task RecoveryReadsLedgerAndOutboxTogetherAndRejectsAnotherDevice()
    {
        var store = new InMemoryLedgerStore();
        var coordinator = new V2LocalLedgerCoordinator(store);
        var ledger = CreateLedger(loginGrantMinutes: 1);
        await coordinator.InitializeAsync(ledger);
        await coordinator.ConsumeOneMinuteAsync(Guid.NewGuid(), DateTimeOffset.UtcNow);
        var recovery = new V2LocalLedgerRecoveryCoordinator(coordinator);

        var result = await recovery.RecoverAsync("device-01");

        Assert.Equal(V2LedgerRecoveryState.Active, result.State);
        Assert.Equal(1, result.PendingOutboxCount);
        Assert.Equal(ledger.SessionId, result.Ledger!.SessionId);
        await Assert.ThrowsAsync<InvalidOperationException>(() =>
            recovery.RecoverAsync("other-device"));
    }

    [Fact]
    public async Task RecoveryClearsOnlyKnownServerEventsThatHaveNoClientHandler()
    {
        var store = new InMemoryLedgerStore();
        var coordinator = new V2LocalLedgerCoordinator(store);
        await coordinator.InitializeAsync(CreateLedger(loginGrantMinutes: 1));
        var snapshot = Assert.IsType<V2LocalLedgerStorageSnapshot>(await store.ReadAsync());
        await store.WriteAsync(snapshot with
        {
            ServerEventIssues =
            [
                new(
                    Guid.NewGuid().ToString(),
                    Guid.NewGuid().ToString(),
                    "invalid_server_event",
                    "Для локального баланса разрешён только BalanceCreditApplied.",
                    DateTimeOffset.UtcNow,
                    DateTimeOffset.UtcNow,
                    1),
                new(
                    Guid.NewGuid().ToString(),
                    Guid.NewGuid().ToString(),
                    "target_mismatch",
                    "Сообщение предназначено другой V2-сессии.",
                    DateTimeOffset.UtcNow,
                    DateTimeOffset.UtcNow,
                    1),
            ],
        });

        var recovery = await new V2LocalLedgerRecoveryCoordinator(coordinator)
            .RecoverAsync("device-01");
        var remainingIssues = (await coordinator.ReadSnapshotAsync())!.ServerEventIssues!;

        Assert.Equal(1, recovery.ServerEventIssueCount);
        Assert.Equal("target_mismatch", Assert.Single(remainingIssues).ReasonCode);
    }

    [Fact]
    public void SerializerPreservesFullImmutableV2Envelope()
    {
        var fact = Assert.Single(V2LocalLedgerEngine.ConsumeOneMinute(
            CreateLedger(), Guid.NewGuid(), DateTimeOffset.UtcNow).OutboxFacts);

        var message = V2EventProtobufSerializer.Serialize(fact);

        Assert.Equal(fact.EventId.ToString(), message.EventId);
        Assert.Equal(fact.OperationId.ToString(), message.OperationId);
        Assert.Equal(V2EventType.PerMinuteDebit, message.EventType);
        Assert.Equal(fact.Sequence, checked((long)message.Sequence));
        Assert.Equal(fact.PayloadJson, message.PayloadJson);
        Assert.Equal(fact.PayloadHash, message.PayloadHash);
        Assert.Equal(fact.Traceparent, message.Traceparent);
        Assert.True(message.HasCausationId);
        Assert.False(message.HasPreviousHash);
    }

    [Theory]
    [InlineData(false)]
    [InlineData(true)]
    public void SignedSnapshotMustPassVerificationBeforeCreatingLedger(bool freeMinuteRate)
    {
        var payload = new OfflineSessionSnapshotPayload
        {
            SnapshotId = Guid.NewGuid().ToString(),
            SchemaVersion = 1,
            SnapshotVersion = 1,
            IssuedAt = Timestamp.FromDateTime(DateTime.UtcNow),
            ClientId = Guid.NewGuid().ToString(),
            SessionId = Guid.NewGuid().ToString(),
            DeviceId = "device-01",
            BalanceCents = 1_000,
            DebtLimitCents = 0,
            LoginGrantRemainingMinutes = 5,
            PolicyVersion = "2026-09-27",
        };
        payload.Tariffs.Add(new OfflineTariffSnapshot
        {
            TariffId = "rate", Name = "Поминутный", IsPerMinute = freeMinuteRate,
        });
        var signingBytes = V2OfflineSessionSnapshotReader.SerializeDeterministic(payload);
        var signed = new SignedOfflineSessionSnapshot
        {
            Payload = payload,
            SigningKeyId = "club-key-1",
            Signature = ByteString.CopyFrom([1, 2, 3]),
        };
        var verifier = new SnapshotVerifier(signingBytes, accepts: true);

        var ledger = V2OfflineSessionSnapshotReader.VerifyAndCreateLedger(signed, verifier);

        Assert.Equal(payload.SnapshotId, ledger.SnapshotId.ToString());
        Assert.Equal(5, ledger.LoginGrantRemainingMinutes);
        Assert.Equal(freeMinuteRate, V2LocalLedgerEngine.HasFreePerMinuteTime(ledger));
        Assert.Equal(signingBytes, verifier.Payload.ToArray());
    }

    [Fact]
    public void InvalidSnapshotSignatureDoesNotCreateLedger()
    {
        var signed = new SignedOfflineSessionSnapshot
        {
            Payload = new OfflineSessionSnapshotPayload(),
            SigningKeyId = "club-key-1",
            Signature = ByteString.CopyFrom([1]),
        };

        Assert.Throws<InvalidOperationException>(() =>
            V2OfflineSessionSnapshotReader.VerifyAndCreateLedger(
                signed,
                new SnapshotVerifier(Array.Empty<byte>(), accepts: false)));
    }

    [Fact]
    public void GuestAccessSnapshotCreatesGuestLedgerWithoutClientBalance()
    {
        var payload = new GuestSessionAccessPayload
        {
            GrantId = Guid.NewGuid().ToString(),
            SchemaVersion = 1,
            IssuedAt = Timestamp.FromDateTime(DateTime.UtcNow),
            ExpiresAt = Timestamp.FromDateTime(DateTime.UtcNow.AddMinutes(10)),
            PaymentId = Guid.NewGuid().ToString(),
            SessionId = Guid.NewGuid().ToString(),
            DeviceId = "guest-device",
            GuestName = "Гость",
            TariffId = Guid.NewGuid().ToString(),
            DurationMinutes = 60,
            TariffQuantity = 2,
        };
        var signingBytes = V2OfflineSessionSnapshotReader.SerializeDeterministic(payload);
        var signed = new SignedGuestSessionAccess
        {
            Payload = payload,
            SigningKeyId = "club-key-1",
            Signature = ByteString.CopyFrom([1, 2, 3]),
        };

        var ledger = V2OfflineSessionSnapshotReader.VerifyAndCreateGuestLedger(
            signed,
            new SnapshotVerifier(signingBytes, accepts: true),
            "guest-device");

        Assert.True(ledger.IsGuest);
        Assert.Equal(Guid.Parse(payload.PaymentId), ledger.GuestPaymentId);
        Assert.Equal(120, Assert.Single(ledger.Packages).RemainingMinutes);
        Assert.Equal(0, ledger.BalanceCents);
    }

    [Fact]
    public void GuestAdditionSignatureIsBoundToActiveSession()
    {
        var sessionId = Guid.NewGuid();
        var payload = new GuestSessionAccessPayload
        {
            GrantId = Guid.NewGuid().ToString(), SchemaVersion = 2,
            IssuedAt = Timestamp.FromDateTime(DateTime.UtcNow),
            ExpiresAt = Timestamp.FromDateTime(DateTime.UtcNow.AddMinutes(10)),
            PaymentId = Guid.NewGuid().ToString(), SessionId = sessionId.ToString(),
            DeviceId = "guest-device", GuestName = "Гость", TariffId = "second",
            TariffName = "Второй пакет", DurationMinutes = 30, TariffQuantity = 1,
        };
        var bytes = V2OfflineSessionSnapshotReader.SerializeDeterministic(payload);
        var signed = new SignedGuestSessionAccess
        {
            Payload = payload, SigningKeyId = "club-key-1",
            Signature = ByteString.CopyFrom([1, 2, 3]),
        };
        var verifier = new SnapshotVerifier(bytes, accepts: true);
        var addition = V2OfflineSessionSnapshotReader.VerifyAndCreateGuestLedger(
            signed, verifier, "guest-device", sessionId);
        Assert.Equal(30, Assert.Single(addition.Packages).RemainingMinutes);
        Assert.Equal("Второй пакет", Assert.Single(addition.Tariffs).Name);
        Assert.Throws<InvalidOperationException>(() =>
            V2OfflineSessionSnapshotReader.VerifyAndCreateGuestLedger(signed, verifier, "guest-device"));
        Assert.Throws<InvalidOperationException>(() =>
            V2OfflineSessionSnapshotReader.VerifyAndCreateGuestLedger(
                signed, verifier, "guest-device", Guid.NewGuid()));
        Assert.Throws<InvalidOperationException>(() =>
            V2OfflineSessionSnapshotReader.VerifyAndCreateGuestLedger(
                signed, new SnapshotVerifier(bytes, accepts: false), "guest-device", sessionId));
    }

    [Fact]
    public void Ed25519VerifierAcceptsKnownClubKeyAndRejectsUnknownOrChangedData()
    {
        var verifier = new V2Ed25519OfflineSnapshotSignatureVerifier(
            new Dictionary<string, string>
            {
                ["club-key-1"] = "11qYAYKxCrfVS/7TyWQHOg7hcvPapiMlrwIaaPcHURo=",
            });
        var signature = Convert.FromHexString(
            "e5564300c360ac729086e2cc806e828a84877f1eb8e5d974d873e06522490155"
            + "5fb8821590a33bacc61e39701cf9b46bd25bf5f0595bbe24655141438e7a100b");

        Assert.True(verifier.Verify("club-key-1", Array.Empty<byte>(), signature));
        Assert.False(verifier.Verify("club-key-2", Array.Empty<byte>(), signature));
        Assert.False(verifier.Verify("club-key-1", new byte[] { 1 }, signature));
    }

    [Fact]
    public void Ed25519VerifierAcceptsDeterministicSnapshotSignedByPythonServer()
    {
        var payload = new OfflineSessionSnapshotPayload
        {
            SnapshotId = "00000000-0000-0000-0000-000000000010",
            SchemaVersion = 1,
            SnapshotVersion = 7,
            IssuedAt = Timestamp.FromDateTime(DateTime.Parse("2026-09-27T12:00:00Z").ToUniversalTime()),
            ClientId = "00000000-0000-0000-0000-000000000001",
            SessionId = "00000000-0000-0000-0000-000000000002",
            DeviceId = "device-01",
            WorkstationZoneId = "vip",
            BalanceCents = 1_000,
            DebtLimitCents = 50,
            LoginGrantRemainingMinutes = 5,
            PolicyVersion = "policy-2026-09",
        };
        payload.Packages.Add(new OfflinePackageSnapshot
        {
            PackageId = "package-01",
            TariffId = "block",
            ZoneId = "vip",
            RemainingMinutes = 45,
            Status = OfflinePackageStatus.Active,
        });
        payload.Tariffs.Add(new OfflineTariffSnapshot
        {
            TariffId = "minute",
            Name = "Поминутный",
            PerMinutePriceCents = 60,
        });
        var signature = Convert.FromBase64String(
            "yeGZhZjunhzh3O7U5tUv2ZDdXfdZLb0J8fPn7cBKM7IhiiAYatnUeiCQ0cHTzuvIbCNGPFcNXEpVF/mYLj5cCQ==");
        var verifier = new V2Ed25519OfflineSnapshotSignatureVerifier(
            new Dictionary<string, string>
            {
                ["club-key-1"] = "11qYAYKxCrfVS/7TyWQHOg7hcvPapiMlrwIaaPcHURo=",
            });

        var ledger = V2OfflineSessionSnapshotReader.VerifyAndCreateLedger(
            new SignedOfflineSessionSnapshot
            {
                Payload = payload,
                SigningKeyId = "club-key-1",
                Signature = ByteString.CopyFrom(signature),
            },
            verifier);

        Assert.Equal(Guid.Parse(payload.SnapshotId), ledger.SnapshotId);
        Assert.Equal(50, ledger.DebtLimitCents);
        Assert.Equal(45, ledger.Packages.Single().RemainingMinutes);
    }

    [Fact]
    public void SnapshotPayloadUsesTheSameDeterministicBytesAsPythonServer()
    {
        var payload = new OfflineSessionSnapshotPayload
        {
            SnapshotId = "00000000-0000-0000-0000-000000000010",
            SchemaVersion = 1,
            SnapshotVersion = 7,
            IssuedAt = Timestamp.FromDateTime(DateTime.Parse("2026-09-27T12:00:00Z").ToUniversalTime()),
            ClientId = "00000000-0000-0000-0000-000000000001",
            SessionId = "00000000-0000-0000-0000-000000000002",
            DeviceId = "device-01",
            BalanceCents = 1_000,
            DebtLimitCents = 50,
            LoginGrantRemainingMinutes = 5,
            PolicyVersion = "policy-2026-09",
        };
        payload.Tariffs.Add(new OfflineTariffSnapshot
        {
            TariffId = "minute",
            Name = "Поминутный",
            PerMinutePriceCents = 60,
        });

        var encoded = Convert.ToBase64String(
            V2OfflineSessionSnapshotReader.SerializeDeterministic(payload));

        Assert.Equal(
            "CiQwMDAwMDAwMC0wMDAwLTAwMDAtMDAwMC0wMDAwMDAwMDAwMTAQARgHIgYIwIrk1QYq"
            + "JDAwMDAwMDAwLTAwMDAtMDAwMC0wMDAwLTAwMDAwMDAwMDAwMTIkMDAwMDAwMDAtMDAw"
            + "MC0wMDAwLTAwMDAtMDAwMDAwMDAwMDAyOglkZXZpY2UtMDFI0A9QZFgFaiAKBm1pbnV0"
            + "ZRIU0J/QvtC80LjQvdGD0YLQvdGL0LkweHIOcG9saWN5LTIwMjYtMDk=",
            encoded);
    }

    private static V2LocalSessionLedger CreateLedger(
        long balanceCents = 1_000,
        long debtLimitCents = 0,
        int loginGrantMinutes = 0,
        IReadOnlyList<V2LocalPackage>? packages = null) =>
        V2LocalSessionLedger.Create(
            snapshotVersion: 1,
            clientId: Guid.Parse("00000000-0000-0000-0000-000000000001"),
            sessionId: Guid.Parse("00000000-0000-0000-0000-000000000002"),
            deviceId: "device-01",
            zoneId: null,
            balanceCents,
            debtLimitCents,
            loginGrantMinutes,
            packages ?? Array.Empty<V2LocalPackage>(),
            [
                new V2LocalTariff("package", "30 минут", null, 30, 300, 0, true),
                new V2LocalTariff("minute", "Поминутный", null, 0, 0, 60, false),
            ]);

    private static EventEnvelope CreateServerBalanceCredit() => new()
    {
        EventId = "00000000-0000-0000-0000-000000000302",
        OperationId = "00000000-0000-0000-0000-000000000301",
        EventType = V2EventType.BalanceCreditApplied,
        SchemaVersion = 1,
        ProducerId = "server:deposit",
        ClientId = "00000000-0000-0000-0000-000000000001",
        SessionId = "00000000-0000-0000-0000-000000000002",
        DeviceId = "device-01",
        PayloadJson = "{\"amount_delta_cents\":500,\"currency\":\"RUB\",\"deposit_operation_id\":\"00000000-0000-0000-0000-000000000301\",\"payment_method_types\":[\"cash\"]}",
        PayloadHash = "993c7c3f88ebc77775035ec49b71aadb2fdad29e883d40804b0b347001d3767b",
    };

    private sealed class InMemoryLedgerStore : IV2LocalLedgerStore
    {
        private V2LocalLedgerStorageSnapshot? _snapshot;

        public Task<V2LocalLedgerStorageSnapshot?> ReadAsync(
            CancellationToken cancellationToken = default) =>
            Task.FromResult(_snapshot);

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

    private sealed class RecordingClientPublisher : IV2ClientEventPublisher
    {
        private readonly int? _failOnCall;

        public RecordingClientPublisher(int? failOnCall = null) => _failOnCall = failOnCall;

        public List<V2LocalFact> Facts { get; } = [];

        public Task PublishAsync(V2LocalFact fact, CancellationToken cancellationToken = default)
        {
            Facts.Add(fact);
            if (_failOnCall == Facts.Count)
            {
                throw new InvalidOperationException("transport is unavailable");
            }
            return Task.CompletedTask;
        }
    }

    private sealed class FlakyClientPublisher : IV2ClientEventPublisher
    {
        private int _failuresRemaining;

        public FlakyClientPublisher(int failuresBeforeSuccess) => _failuresRemaining = failuresBeforeSuccess;

        public int Attempts { get; private set; }

        public Task PublishAsync(V2LocalFact fact, CancellationToken cancellationToken = default)
        {
            Attempts++;
            if (_failuresRemaining-- > 0)
            {
                throw new InvalidOperationException("transport is unavailable");
            }
            return Task.CompletedTask;
        }
    }

    private sealed class SnapshotVerifier : IOfflineSnapshotSignatureVerifier
    {
        private readonly byte[] _expectedPayload;
        private readonly bool _accepts;

        public SnapshotVerifier(byte[] expectedPayload, bool accepts)
        {
            _expectedPayload = expectedPayload;
            _accepts = accepts;
        }

        public ReadOnlyMemory<byte> Payload { get; private set; }

        public bool Verify(
            string signingKeyId,
            ReadOnlyMemory<byte> payload,
            ReadOnlyMemory<byte> signature)
        {
            Payload = payload;
            return _accepts && payload.Span.SequenceEqual(_expectedPayload);
        }
    }
}
