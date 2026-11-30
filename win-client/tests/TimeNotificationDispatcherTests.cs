using GameClub.Client.Application;
using GameClub.Client.Application.Ports;
using GameClub.Client.Domain;
using Xunit;

namespace GameClub.Client.Tests;

public sealed class TimeNotificationDispatcherTests
{
    [Fact]
    public void DispatchesServerEventOnceAndSendsItToPresenter()
    {
        var presenter = new RecordingPresenter();
        var dispatcher = new TimeNotificationDispatcher(presenter);
        var notification = new TimeNotificationSnapshot(
            "server-event-5",
            5,
            "До окончания 5 минут",
            true,
            "standard",
            null,
            true);

        var first = dispatcher.Dispatch([notification]);
        var repeated = dispatcher.Dispatch([notification]);

        Assert.Single(first);
        Assert.Empty(repeated);
        Assert.Single(presenter.Items);
        Assert.Equal("server-event-5", presenter.Items[0].EventId);
    }

    [Fact]
    public void SendsConfiguredSoundOnceWhenV2TimeReachesThreshold()
    {
        var presenter = new RecordingPresenter();
        var dispatcher = new TimeNotificationDispatcher(presenter);
        var sessionId = Guid.NewGuid();
        TimeNotificationSnapshot[] rules = [new(
            "rule-5", 5, "До окончания 5 минут", true, "custom", @"C:\GameClub\warning.wav", false)];

        Assert.Empty(dispatcher.DispatchDueRules(rules, sessionId, 6));
        Assert.Single(dispatcher.DispatchDueRules(rules, sessionId, 5));
        Assert.Empty(dispatcher.DispatchDueRules(rules, sessionId, 4));
        Assert.Single(dispatcher.DispatchDueRules(rules, Guid.NewGuid(), 3));

        Assert.All(presenter.Items, item =>
        {
            Assert.True(item.PlaySound);
            Assert.Equal(rules[0].CustomSoundPath, item.CustomSoundPath);
            Assert.False(item.ShowSystemNotification);
        });
    }

    [Fact]
    public void TestCanBeRepeatedAndDoesNotConsumeTheRealFiveMinuteRule()
    {
        var presenter = new RecordingPresenter();
        var dispatcher = new TimeNotificationDispatcher(presenter);
        TimeNotificationSnapshot[] rules = [new("rule-5", 5, "До окончания 5 минут", true, "standard", null, true)];

        dispatcher.PresentTest();
        dispatcher.PresentTest();
        Assert.Single(dispatcher.DispatchDueRules(rules, Guid.NewGuid(), 5));

        Assert.Equal(new[] { "test", "test" }, presenter.Items.Take(2).Select(item => item.EventId));
        Assert.Equal(3, presenter.Items.Count);
        Assert.All(presenter.Items, item =>
        {
            Assert.Equal(5, item.ThresholdMinutes);
            Assert.True(item.PlaySound);
            Assert.True(item.ShowSystemNotification);
        });
    }

    private sealed class RecordingPresenter : ITimeNotificationPresenter
    {
        public List<TimeNotificationCandidate> Items { get; } = [];

        public void Present(TimeNotificationCandidate candidate) => Items.Add(candidate);
    }
}
