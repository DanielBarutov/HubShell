using GameClub.Client.Avalonia.Hosting;
using GameClub.Client.Windows;
using Xunit;

namespace GameClub.Client.Tests;

public sealed class WindowsWidgetVisibilityPolicyTests
{
    [Fact]
    public void WinMMinimizeIsBlockedOnlyForUserWidget()
    {
        const int minimize = WindowsWidgetVisibilityPolicy.ScMinimize;
        Assert.True(WindowsWidgetVisibilityPolicy.ShouldBlockMinimize(ClientWindowMode.User, minimize));
        Assert.True(WindowsWidgetVisibilityPolicy.ShouldBlockMinimize(ClientWindowMode.User, minimize | 0x0003));
        Assert.False(WindowsWidgetVisibilityPolicy.ShouldBlockMinimize(ClientWindowMode.Locked, minimize));
        Assert.False(WindowsWidgetVisibilityPolicy.ShouldBlockMinimize(ClientWindowMode.Maintenance, minimize));
        Assert.False(WindowsWidgetVisibilityPolicy.ShouldBlockMinimize(ClientWindowMode.User, 0xF060)); // SC_CLOSE
        Assert.False(WindowsWidgetVisibilityPolicy.ShouldBlockMinimize(ClientWindowMode.User, 0xF030)); // SC_MAXIMIZE
    }

    [Fact]
    public void ShowDesktopOffscreenAndZeroGeometryAreBlockedOnlyForUserWidget()
    {
        Assert.True(WindowsWidgetVisibilityPolicy.ShouldBlockWindowPosition(ClientWindowMode.User, -32000, -32000, 390, 1000));
        Assert.True(WindowsWidgetVisibilityPolicy.ShouldBlockWindowPosition(ClientWindowMode.User, 100, -32000, 68, 280));
        Assert.True(WindowsWidgetVisibilityPolicy.ShouldBlockWindowPosition(ClientWindowMode.User, 100, 100, 0, 0));
        Assert.False(WindowsWidgetVisibilityPolicy.ShouldBlockWindowPosition(ClientWindowMode.Locked, -32000, -32000, 390, 1000));
        Assert.False(WindowsWidgetVisibilityPolicy.ShouldBlockWindowPosition(ClientWindowMode.Maintenance, -32000, -32000, 0, 0));
    }

    [Fact]
    public void CompactAndExpandedGeometryStayAllowedInUserMode()
    {
        Assert.False(WindowsWidgetVisibilityPolicy.ShouldBlockWindowPosition(ClientWindowMode.User, 1852, 340, 68, 280));
        Assert.False(WindowsWidgetVisibilityPolicy.ShouldBlockWindowPosition(ClientWindowMode.User, 1530, 140, 390, 1000));
        Assert.False(WindowsWidgetVisibilityPolicy.ShouldBlockWindowPosition(ClientWindowMode.User, -1920, 100, 390, 1000)); // left monitor
    }

    [Fact]
    public void WindowPositionChangingRespectsSwpNoMoveAndSwpNoSizeFlags()
    {
        const ClientWindowMode user = ClientWindowMode.User;
        const int noSize = WindowsWidgetVisibilityPolicy.SwpNoSize;
        const int noMove = WindowsWidgetVisibilityPolicy.SwpNoMove;

        // Restore/reposition passes SWP_NOSIZE with 0x0 cx/cy and must not be blocked as a zero-size request.
        Assert.False(WindowsWidgetVisibilityPolicy.ShouldBlockWindowPosition(user, 1834, 400, 0, 0, noSize));
        // When SWP_NOMOVE is set, offscreen x/y are ignored and a legitimate resize is allowed.
        Assert.False(WindowsWidgetVisibilityPolicy.ShouldBlockWindowPosition(user, -32000, -32000, 390, 1000, noMove));

        Assert.True(WindowsWidgetVisibilityPolicy.ShouldBlockWindowPosition(user, -32000, -32000, 390, 1000, 0));
        Assert.True(WindowsWidgetVisibilityPolicy.ShouldBlockWindowPosition(user, 1852, 340, 0, 0, 0));
        Assert.True(WindowsWidgetVisibilityPolicy.ShouldBlockWindowPosition(user, -32000, -32000, 390, 1000, noSize));
        Assert.True(WindowsWidgetVisibilityPolicy.ShouldBlockWindowPosition(user, 1852, 340, 0, 0, noMove));
        Assert.False(WindowsWidgetVisibilityPolicy.ShouldBlockWindowPosition(ClientWindowMode.Locked, -32000, -32000, 0, 0, 0));
        Assert.False(WindowsWidgetVisibilityPolicy.ShouldBlockWindowPosition(ClientWindowMode.Maintenance, -32000, -32000, 0, 0, 0));
    }

    [Fact]
    public void RectOffscreenDetectionUsesScreenBoundsNotOnlySentinel()
    {
        var single = new[] { new WindowsWidgetVisibilityPolicy.WindowsWidgetRect(0, 0, 1920, 1080) };
        var offRight = new WindowsWidgetVisibilityPolicy.WindowsWidgetRect(2500, 100, 2890, 1100);
        Assert.True(WindowsWidgetVisibilityPolicy.IsOffscreen(offRight, single));
        Assert.Equal(
            WindowsWidgetReconcileAction.RepositionNoActivate,
            WindowsWidgetVisibilityPolicy.DecideReconcile(ClientWindowMode.User, visible: true, iconic: false, offscreen: true));

        var target = WindowsWidgetVisibilityPolicy.ResolveRepositionTarget(
            savedX: 2500,
            savedY: 100,
            workAreaX: 0,
            workAreaY: 0,
            workAreaWidth: 1920,
            workAreaHeight: 1080,
            windowWidth: 390,
            windowHeight: 1000,
            screenBounds: single);
        Assert.Equal((1512, 40), target);
        Assert.False(WindowsWidgetVisibilityPolicy.IsOffscreen(
            new WindowsWidgetVisibilityPolicy.WindowsWidgetRect(target.Item1, target.Item2, target.Item1 + 390, target.Item2 + 1000),
            single));

        var monitors = new[]
        {
            new WindowsWidgetVisibilityPolicy.WindowsWidgetRect(-1920, 0, 0, 1080),
            new WindowsWidgetVisibilityPolicy.WindowsWidgetRect(0, 0, 1920, 1080),
        };
        Assert.False(WindowsWidgetVisibilityPolicy.IsOffscreen(
            new WindowsWidgetVisibilityPolicy.WindowsWidgetRect(-1500, 100, -1110, 1100), monitors));
        Assert.False(WindowsWidgetVisibilityPolicy.IsOffscreen(
            new WindowsWidgetVisibilityPolicy.WindowsWidgetRect(100, 100, 490, 1100), monitors));
        Assert.True(WindowsWidgetVisibilityPolicy.IsOffscreen(
            new WindowsWidgetVisibilityPolicy.WindowsWidgetRect(-3000, 100, -2610, 1100), monitors));

        // Saved position off all screens falls back into work area; valid saved position stays.
        Assert.Equal((1512, 40), WindowsWidgetVisibilityPolicy.ResolveRepositionTarget(
            savedX: 2500, savedY: 100, workAreaX: 0, workAreaY: 0, workAreaWidth: 1920, workAreaHeight: 1080,
            windowWidth: 390, windowHeight: 1000, screenBounds: single));
        Assert.Equal((1200, 300), WindowsWidgetVisibilityPolicy.ResolveRepositionTarget(
            savedX: 1200, savedY: 300, workAreaX: 0, workAreaY: 0, workAreaWidth: 1920, workAreaHeight: 1080,
            windowWidth: 390, windowHeight: 1000, screenBounds: single));
        Assert.Equal((-1500, 100), WindowsWidgetVisibilityPolicy.ResolveRepositionTarget(
            savedX: -1500, savedY: 100, workAreaX: 0, workAreaY: 0, workAreaWidth: 1920, workAreaHeight: 1080,
            windowWidth: 390, windowHeight: 1000, screenBounds: monitors));
    }

    [Fact]
    public void ZeroSizeVisibleUserWindowRestoresLastValidGeometryWithoutActivation()
    {
        var screens = new[] { new WindowsWidgetVisibilityPolicy.WindowsWidgetRect(0, 0, 1920, 1080) };
        var zeroRect = new WindowsWidgetVisibilityPolicy.WindowsWidgetRect(2500, 100, 2500, 100);
        Assert.True(WindowsWidgetVisibilityPolicy.IsOffscreen(zeroRect, screens));
        Assert.Equal(
            WindowsWidgetReconcileAction.RepositionNoActivate,
            WindowsWidgetVisibilityPolicy.DecideReconcile(ClientWindowMode.User, visible: true, iconic: false, offscreen: true));

        // Current logical compact/full state wins over a stale saved physical size.
        Assert.Equal((68, 280), WindowsWidgetVisibilityPolicy.ResolveRestoreSize(390, 1000, 0, 0, 68, 280, 1));
        Assert.Equal((390, 1000), WindowsWidgetVisibilityPolicy.ResolveRestoreSize(68, 280, 0, 0, 390, 1000, 1));
        Assert.Equal((102, 420), WindowsWidgetVisibilityPolicy.ResolveRestoreSize(390, 1000, 0, 0, 68, 280, 1.5));

        // Unavailable screen/scaling must not behave as known 100% DPI: saved size wins.
        Assert.Equal((102, 420), WindowsWidgetVisibilityPolicy.ResolveRestoreSize(102, 420, 0, 0, 68, 280, double.NaN));
        Assert.Equal((102, 420), WindowsWidgetVisibilityPolicy.ResolveRestoreSize(102, 420, 0, 0, 390, 1000, double.NaN));
        Assert.Equal((68, 280), WindowsWidgetVisibilityPolicy.ResolveRestoreSize(102, 420, 0, 0, 68, 280, 1));

        // Saved size is used only when the logical size is unavailable/invalid.
        Assert.Equal((390, 1000), WindowsWidgetVisibilityPolicy.ResolveRestoreSize(390, 1000, 0, 0, 0, 280, 1));
        Assert.Equal((390, 1000), WindowsWidgetVisibilityPolicy.ResolveRestoreSize(390, 1000, 0, 0, double.NaN, 1000, 1));

        // No saved size: derive physical size from current logical Width/Height and scaling.
        Assert.Equal((102, 420), WindowsWidgetVisibilityPolicy.ResolveRestoreSize(null, null, 0, 0, 68, 280, 1.5));
        Assert.Equal((585, 1500), WindowsWidgetVisibilityPolicy.ResolveRestoreSize(null, null, 0, 0, 390, 1000, 1.5));

        // Positive geometry is preserved; normal on-screen state is a no-op.
        Assert.Equal((68, 280), WindowsWidgetVisibilityPolicy.ResolveRestoreSize(390, 1000, 68, 280, 390, 1000, 1.5));
        var valid = new WindowsWidgetVisibilityPolicy.WindowsWidgetRect(1852, 340, 1920, 620);
        Assert.False(WindowsWidgetVisibilityPolicy.IsOffscreen(valid, screens));
        Assert.Equal(
            WindowsWidgetReconcileAction.None,
            WindowsWidgetVisibilityPolicy.DecideReconcile(ClientWindowMode.User, visible: true, iconic: false, offscreen: false));
    }

    [Fact]
    public void FirstOffscreenReconcileWithoutSavedPositionComputesOnScreenTargetWithoutResize()
    {
        Assert.Equal(
            WindowsWidgetReconcileAction.RepositionNoActivate,
            WindowsWidgetVisibilityPolicy.DecideReconcile(ClientWindowMode.User, visible: true, iconic: false, offscreen: true));

        var compactTarget = WindowsWidgetVisibilityPolicy.ResolveRepositionTarget(
            savedX: null, savedY: null, workAreaX: 0, workAreaY: 0, workAreaWidth: 1920, workAreaHeight: 1080,
            windowWidth: 68, windowHeight: 280);
        Assert.False(WindowsWidgetVisibilityPolicy.IsOffscreenPosition(compactTarget.Item1, compactTarget.Item2));
        Assert.InRange(compactTarget.Item1, 0, 1920 - 68);
        Assert.InRange(compactTarget.Item2, 0, 1080 - 280);
        Assert.Equal((1834, 400), compactTarget);

        var fullTarget = WindowsWidgetVisibilityPolicy.ResolveRepositionTarget(
            savedX: null, savedY: null, workAreaX: 0, workAreaY: 0, workAreaWidth: 1920, workAreaHeight: 1080,
            windowWidth: 390, windowHeight: 1000);
        Assert.InRange(fullTarget.Item1, 0, 1920 - 390);
        Assert.InRange(fullTarget.Item2, 0, 1080 - 1000);

        Assert.Equal((1200, 300), WindowsWidgetVisibilityPolicy.ResolveRepositionTarget(
            savedX: 1200, savedY: 300, workAreaX: 0, workAreaY: 0, workAreaWidth: 1920, workAreaHeight: 1080,
            windowWidth: 390, windowHeight: 1000));
        Assert.Equal((1834, 400), WindowsWidgetVisibilityPolicy.ResolveRepositionTarget(
            savedX: -32000, savedY: -32000, workAreaX: 0, workAreaY: 0, workAreaWidth: 1920, workAreaHeight: 1080,
            windowWidth: 68, windowHeight: 280));
    }

    [Fact]
    public void ReconcileRestoresOnlyUserWidgetWithoutFocusOrActivationPath()
    {
        Assert.Equal(
            WindowsWidgetReconcileAction.None,
            WindowsWidgetVisibilityPolicy.DecideReconcile(ClientWindowMode.User, visible: true, iconic: false, offscreen: false));
        Assert.Equal(
            WindowsWidgetReconcileAction.ShowNoActivate,
            WindowsWidgetVisibilityPolicy.DecideReconcile(ClientWindowMode.User, visible: false, iconic: false, offscreen: false));
        Assert.Equal(
            WindowsWidgetReconcileAction.RestoreNoActivate,
            WindowsWidgetVisibilityPolicy.DecideReconcile(ClientWindowMode.User, visible: true, iconic: true, offscreen: false));
        Assert.Equal(
            WindowsWidgetReconcileAction.RepositionNoActivate,
            WindowsWidgetVisibilityPolicy.DecideReconcile(ClientWindowMode.User, visible: true, iconic: false, offscreen: true));
    }

    [Fact]
    public void ReconcileDoesNotChangeLockedOrMaintenanceModes()
    {
        foreach (var mode in new[] { ClientWindowMode.Locked, ClientWindowMode.Maintenance })
        {
            Assert.Equal(
                WindowsWidgetReconcileAction.None,
                WindowsWidgetVisibilityPolicy.DecideReconcile(mode, visible: false, iconic: false, offscreen: false));
            Assert.Equal(
                WindowsWidgetReconcileAction.None,
                WindowsWidgetVisibilityPolicy.DecideReconcile(mode, visible: true, iconic: true, offscreen: false));
            Assert.Equal(
                WindowsWidgetReconcileAction.None,
                WindowsWidgetVisibilityPolicy.DecideReconcile(mode, visible: false, iconic: true, offscreen: true));
        }
    }
}
