using GameClub.Client.Avalonia.Hosting;

namespace GameClub.Client.Windows;

// Pure User-widget visibility decisions shared with Linux tests: no Win32 or Avalonia UI types here.
internal enum WindowsWidgetReconcileAction
{
    None,
    ShowNoActivate,
    RestoreNoActivate,
    RepositionNoActivate,
}

internal static class WindowsWidgetVisibilityPolicy
{
    internal const int ScMinimize = 0xF020;
    internal const int SwpNoSize = 0x0001;
    internal const int SwpNoMove = 0x0002;
    private const int OffscreenSentinel = -32000;

    internal readonly record struct WindowsWidgetRect(int Left, int Top, int Right, int Bottom);

    // Win+M (SC_MINIMIZE) must not minimize the User widget; Locked/Maintenance keep legacy behavior.
    internal static bool ShouldBlockMinimize(ClientWindowMode mode, int sysCommand) =>
        mode == ClientWindowMode.User && (sysCommand & 0xFFF0) == ScMinimize;

    // Show Desktop/Win+D moves the window offscreen (-32000) or zeroes it in WM_WINDOWPOSCHANGING;
    // compact/expand animation uses ordinary on-screen geometry and stays allowed.
    // SWP_NOSIZE means cx/cy are ignored; SWP_NOMOVE means x/y are ignored.
    internal static bool ShouldBlockWindowPosition(
        ClientWindowMode mode,
        int x,
        int y,
        int width,
        int height,
        int flags = 0)
    {
        if (mode != ClientWindowMode.User)
        {
            return false;
        }
        var moveBlocked = (flags & SwpNoMove) == 0 && IsOffscreenPosition(x, y);
        var sizeBlocked = (flags & SwpNoSize) == 0 && (width <= 0 || height <= 0);
        return moveBlocked || sizeBlocked;
    }

    internal static bool IsOffscreenPosition(int x, int y) =>
        x <= OffscreenSentinel || y <= OffscreenSentinel;

    // A window rectangle is offscreen when it does not intersect any current screen bounds.
    // Empty screen list falls back to the -32000 marker because bounds are unavailable.
    internal static bool IsOffscreen(WindowsWidgetRect window, IReadOnlyList<WindowsWidgetRect>? screenBounds)
    {
        if (window.Right <= window.Left || window.Bottom <= window.Top)
        {
            return true;
        }
        if (screenBounds is null || screenBounds.Count == 0)
        {
            return IsOffscreenPosition(window.Left, window.Top);
        }
        foreach (var screen in screenBounds)
        {
            if (window.Left < screen.Right && window.Right > screen.Left
                && window.Top < screen.Bottom && window.Bottom > screen.Top)
            {
                return false;
            }
        }
        return true;
    }

    // Chooses the physical size to restore when a visible window lost its size (0x0).
    // Positive current geometry is never resized. Otherwise the current logical Width/Height
    // scaled to physical pixels wins so an in-flight compact/full state is preserved; the
    // saved size is only used when the logical size is unavailable.
    internal static (int Width, int Height) ResolveRestoreSize(
        int? lastValidWidth,
        int? lastValidHeight,
        int currentWidth,
        int currentHeight,
        double windowWidth,
        double windowHeight,
        double scaling)
    {
        if (currentWidth > 0 && currentHeight > 0)
        {
            return (currentWidth, currentHeight);
        }
        var validScale = scaling > 0 && double.IsFinite(scaling);
        if (validScale
            && windowWidth > 0 && double.IsFinite(windowWidth)
            && windowHeight > 0 && double.IsFinite(windowHeight))
        {
            return (
                Math.Max(1, (int)Math.Ceiling(windowWidth * scaling)),
                Math.Max(1, (int)Math.Ceiling(windowHeight * scaling)));
        }
        if (lastValidWidth is > 0 && lastValidHeight is > 0)
        {
            return (lastValidWidth.Value, lastValidHeight.Value);
        }
        var fallbackScale = validScale ? scaling : 1;
        var logicalWidth = windowWidth > 0 && double.IsFinite(windowWidth) ? windowWidth : 1;
        var logicalHeight = windowHeight > 0 && double.IsFinite(windowHeight) ? windowHeight : 1;
        return (
            Math.Max(1, (int)Math.Ceiling(logicalWidth * fallbackScale)),
            Math.Max(1, (int)Math.Ceiling(logicalHeight * fallbackScale)));
    }

    // Fallback for a visible offscreen window with no remembered on-screen position:
    // place it near the right edge of the working area without resizing or activating it.
    internal static (int X, int Y) ResolveRepositionTarget(
        int? savedX,
        int? savedY,
        int workAreaX,
        int workAreaY,
        int workAreaWidth,
        int workAreaHeight,
        int windowWidth,
        int windowHeight,
        IReadOnlyList<WindowsWidgetRect>? screenBounds = null)
    {
        if (savedX is { } x && savedY is { } y
            && !IsOffscreen(new WindowsWidgetRect(x, y, x + Math.Max(0, windowWidth), y + Math.Max(0, windowHeight)), screenBounds))
        {
            return (x, y);
        }
        return (
            workAreaX + Math.Max(18, workAreaWidth - windowWidth - 18),
            workAreaY + Math.Max(18, (workAreaHeight - windowHeight) / 2));
    }

    internal static WindowsWidgetReconcileAction DecideReconcile(
        ClientWindowMode mode,
        bool visible,
        bool iconic,
        bool offscreen)
    {
        if (mode != ClientWindowMode.User)
        {
            return WindowsWidgetReconcileAction.None;
        }
        if (iconic)
        {
            return WindowsWidgetReconcileAction.RestoreNoActivate;
        }
        if (!visible)
        {
            return WindowsWidgetReconcileAction.ShowNoActivate;
        }
        return offscreen
            ? WindowsWidgetReconcileAction.RepositionNoActivate
            : WindowsWidgetReconcileAction.None;
    }
}
