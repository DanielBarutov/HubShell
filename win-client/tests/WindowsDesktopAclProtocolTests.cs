using System.Text.Json;
using GameClub.Client.Windows;
using Xunit;

namespace GameClub.Client.Tests;

public sealed class WindowsDesktopAclProtocolTests
{
    private static readonly DateTimeOffset Now = new(2026, 12, 19, 10, 0, 0, TimeSpan.Zero);

    private static string Json(object value) => JsonSerializer.Serialize(value, WindowsDesktopAclProtocol.Json);

    [Fact]
    public void RequestsAreStrictlyValidated()
    {
        Assert.True(WindowsDesktopAclProtocol.TryParseRequest(Json(new
        {
            protocolVersion = 1,
            readOnlyDesktop = true,
            lifted = true,
            liftUntil = Now.AddMinutes(10),
        }), out var request));
        Assert.True(request.ReadOnlyDesktop && request.Lifted);

        Assert.False(WindowsDesktopAclProtocol.TryParseRequest(
            Json(new { protocolVersion = 2, readOnlyDesktop = true }), out _));
        Assert.False(WindowsDesktopAclProtocol.TryParseRequest(
            Json(new { protocolVersion = 1, readOnlyDesktop = true, path = @"C:\Users\Public\Desktop" }), out _));
        Assert.False(WindowsDesktopAclProtocol.TryParseRequest(
            Json(new { protocolVersion = 1, readOnlyDesktop = true, lifted = true }), out _));
        Assert.False(WindowsDesktopAclProtocol.TryParseRequest(
            Json(new { protocolVersion = 1, readOnlyDesktop = false, lifted = true, liftUntil = Now.AddMinutes(10) }),
            out _));
        Assert.False(WindowsDesktopAclProtocol.TryParseRequest(new string('x', 4097), out _));
    }

    [Fact]
    public void LiftDeadlineIsLimitedToThirtyMinutes()
    {
        var limit = Now + WindowsDesktopAclProtocol.MaxLift + WindowsDesktopAclProtocol.LiftTolerance;
        Assert.Equal(limit, WindowsDesktopAclProtocol.EffectiveLiftUntil(
            new DesktopAclRequest(1, true, true, Now.AddHours(2)), Now));
        Assert.Null(WindowsDesktopAclProtocol.EffectiveLiftUntil(
            new DesktopAclRequest(1, true, true, Now.AddMinutes(-1)), Now));
        Assert.Null(WindowsDesktopAclProtocol.EffectiveLiftUntil(
            new DesktopAclRequest(1, true, false, null), Now));
    }

    [Fact]
    public void RestrictionIsRestoredAfterExpiryOrClientExitOrRestart()
    {
        var desktop = new DesktopAclEntry(@"C:\Users\Public\Desktop", "original", "restricted");
        var state = new WindowsDesktopAclState([desktop], Now.AddMinutes(10));
        Assert.False(WindowsDesktopAclProtocol.ShouldRestoreRestriction(state, Now,
            clientRunning: true, serviceStarting: false));
        Assert.True(WindowsDesktopAclProtocol.ShouldRestoreRestriction(state, Now.AddMinutes(11),
            clientRunning: true, serviceStarting: false));
        Assert.True(WindowsDesktopAclProtocol.ShouldRestoreRestriction(state, Now,
            clientRunning: false, serviceStarting: false));
        Assert.True(WindowsDesktopAclProtocol.ShouldRestoreRestriction(state, Now,
            clientRunning: true, serviceStarting: true));
        Assert.False(WindowsDesktopAclProtocol.ShouldRestoreRestriction(
            new WindowsDesktopAclState([], Now.AddMinutes(10)), Now,
            clientRunning: true, serviceStarting: true));
    }
}
