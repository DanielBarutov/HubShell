using GameClub.Client.Windows;
using Xunit;

namespace GameClub.Client.Tests;

public sealed class WindowsRestrictionsEntryPolicyTests
{
    private static readonly DateTimeOffset Start = new(2026, 12, 20, 10, 0, 0, TimeSpan.Zero);
    private static readonly TimeSpan Threshold = TimeSpan.FromSeconds(30);

    private static WindowsRestrictionsEntryStatus PendingOnly => new(true, false, false, false);
    private static WindowsRestrictionsEntryStatus Idle => new(false, false, false, false);

    [Fact]
    /// <summary>
    /// Проверяет, что мягкое ожидание ограничений блокирует вход до 30 секунд,
    /// а ровно на пороге и позже разрешает вход.
    /// </summary>
    public void PendingBlocksUntilThresholdAndThenAllows()
    {
        var now = Start;
        var gate = new WindowsRestrictionsEntryGate(() => now);

        Assert.Equal(WindowsRestrictionsEntryDecision.Wait, gate.Evaluate(PendingOnly));
        Assert.Equal(Start, gate.PendingSince);

        now = Start.AddSeconds(29);
        Assert.Equal(WindowsRestrictionsEntryDecision.Wait, gate.Evaluate(PendingOnly));
        Assert.Equal(Start, gate.PendingSince);

        now = Start.Add(Threshold) - TimeSpan.FromTicks(1);
        Assert.Equal(WindowsRestrictionsEntryDecision.Wait, gate.Evaluate(PendingOnly));

        now = Start.Add(Threshold);
        Assert.Equal(WindowsRestrictionsEntryDecision.AllowAfterThreshold, gate.Evaluate(PendingOnly));

        now = Start.AddSeconds(45);
        Assert.Equal(WindowsRestrictionsEntryDecision.AllowAfterThreshold, gate.Evaluate(PendingOnly));
    }

    [Fact]
    /// <summary>
    /// Проверяет, что снятие ожидания сбрасывает отметку времени,
    /// а новая серия ожидания снова выдерживает полные 30 секунд.
    /// </summary>
    public void ClearedPendingResetsTimerAndNewSeriesWaitsAgain()
    {
        var now = Start;
        var gate = new WindowsRestrictionsEntryGate(() => now);
        Assert.Equal(WindowsRestrictionsEntryDecision.Wait, gate.Evaluate(PendingOnly));

        now = Start.AddSeconds(30);
        Assert.Equal(WindowsRestrictionsEntryDecision.AllowAfterThreshold, gate.Evaluate(PendingOnly));

        now = Start.AddSeconds(31);
        Assert.Equal(WindowsRestrictionsEntryDecision.Allow, gate.Evaluate(Idle));
        Assert.Null(gate.PendingSince);

        var restarted = Start.AddSeconds(40);
        now = restarted;
        Assert.Equal(WindowsRestrictionsEntryDecision.Wait, gate.Evaluate(PendingOnly));
        Assert.Equal(restarted, gate.PendingSince);

        now = restarted.AddSeconds(29);
        Assert.Equal(WindowsRestrictionsEntryDecision.Wait, gate.Evaluate(PendingOnly));

        now = restarted.AddSeconds(30);
        Assert.Equal(WindowsRestrictionsEntryDecision.AllowAfterThreshold, gate.Evaluate(PendingOnly));
    }

    [Theory]
    [InlineData(true, false, false)]
    [InlineData(false, true, false)]
    [InlineData(false, false, true)]
    [InlineData(true, true, true)]
    /// <summary>
    /// Проверяет, что жёсткие блокировки входа возвращают HardBlock
    /// независимо от прошедшего времени и значения флага ожидания.
    /// </summary>
    public void HardBlocksIgnoreThresholdAndPendingFlag(bool liftActive, bool needsRestoreReport,
        bool chromeCleanupPending)
    {
        var now = Start;
        var gate = new WindowsRestrictionsEntryGate(() => now);
        var status = new WindowsRestrictionsEntryStatus(false, liftActive, needsRestoreReport, chromeCleanupPending);

        Assert.Equal(WindowsRestrictionsEntryDecision.HardBlock, gate.Evaluate(status));
        Assert.Null(gate.PendingSince);

        now = Start.AddHours(1);
        Assert.Equal(WindowsRestrictionsEntryDecision.HardBlock, gate.Evaluate(status));

        now = Start;
        var pendingStatus = status with { Pending = true };
        Assert.Equal(WindowsRestrictionsEntryDecision.HardBlock, gate.Evaluate(pendingStatus));

        now = Start.AddHours(1);
        Assert.Equal(WindowsRestrictionsEntryDecision.HardBlock, gate.Evaluate(pendingStatus));
    }

    [Fact]
    /// <summary>
    /// Проверяет, что явное время в Evaluate управляет отсчётом порога независимо от часов шлюза.
    /// </summary>
    public void ExplicitNowOverloadUsesProvidedTime()
    {
        var gate = new WindowsRestrictionsEntryGate(() => Start.AddDays(10));

        Assert.Equal(WindowsRestrictionsEntryDecision.Wait, gate.Evaluate(PendingOnly, Start));
        Assert.Equal(Start, gate.PendingSince);
        Assert.Equal(WindowsRestrictionsEntryDecision.Wait, gate.Evaluate(PendingOnly, Start.AddSeconds(29)));
        Assert.Equal(WindowsRestrictionsEntryDecision.AllowAfterThreshold,
            gate.Evaluate(PendingOnly, Start.AddSeconds(30)));
    }

    [Fact]
    /// <summary>
    /// Проверяет контрактные значения порога и текста блокировки входа.
    /// </summary>
    public void PolicyExposesExpectedThresholdAndMessage()
    {
        Assert.Equal(TimeSpan.FromSeconds(30), WindowsRestrictionsEntryPolicy.Threshold);
        Assert.Equal("Ожидаем применения ограничений Windows и завершения очистки.",
            WindowsRestrictionsEntryPolicy.BlockMessage);
    }
}
