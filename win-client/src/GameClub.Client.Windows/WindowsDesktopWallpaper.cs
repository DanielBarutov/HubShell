using System.Runtime.InteropServices;
using System.Runtime.Versioning;
using Microsoft.Win32;
using Picture = GameClub.Client.Windows.WindowsDesktopWallpaper.Picture;
using ChangeResult = GameClub.Client.Windows.WindowsDesktopWallpaper.ChangeResult;

namespace GameClub.Client.Windows;

internal interface IWallpaperDesktop
{
    // False means temporarily unavailable; a null picture means a local unsupported mode.
    bool TryCapture(out Picture? picture);
    ChangeResult Replace(Picture expected, Picture replacement);
}

/// <summary>Call synchronously on the interactive user's STA thread.</summary>
[SupportedOSPlatform("windows8.0")]
internal sealed class WindowsDesktopWallpaper : IWallpaperDesktop
{
    internal enum Position { Center, Tile, Stretch, Fit, Fill, Span }

    internal sealed record Picture(string Path, Position Position);

    internal enum ChangeResult { Changed, Unchanged, UnsupportedBackground, BackgroundChanged, Unavailable }

    public bool TryCapture(out Picture? picture)
    {
        if (IsRemoteSession())
        {
            picture = null;
            return false;
        }
        var desktop = OpenDesktop();
        try
        {
            return TryReadPicture(desktop, out picture);
        }
        finally
        {
            Marshal.ReleaseComObject(desktop);
        }
    }

    public ChangeResult Replace(Picture expected, Picture replacement)
    {
        if (IsRemoteSession())
            return ChangeResult.Unavailable;
        var desktop = OpenDesktop();
        try
        {
            if (!TryReadPicture(desktop, out var current))
                return ChangeResult.Unavailable;
            if (current is null)
                return ChangeResult.UnsupportedBackground;
            if (!Matches(current, expected))
                return ChangeResult.BackgroundChanged;
            if (Matches(current, replacement))
                return ChangeResult.Unchanged;

            var changePosition = current.Position != replacement.Position;
            var changePath = !string.Equals(current.Path, replacement.Path, StringComparison.OrdinalIgnoreCase);
            if (!Enum.IsDefined(replacement.Position) || changePath && !UsablePath(replacement.Path))
                throw new ArgumentException("Wallpaper must have an existing local file and a valid position.");

            if (changePosition)
                desktop.SetPosition(replacement.Position);
            try
            {
                if (changePath)
                    desktop.SetWallpaper(null, replacement.Path);
            }
            catch (COMException writeError)
            {
                if (changePosition)
                {
                    try
                    {
                        // Do not roll back the position over a new background selected meanwhile.
                        if (TryReadPicture(desktop, out var after) &&
                            Matches(after, current with { Position = replacement.Position }))
                            desktop.SetPosition(current.Position);
                    }
                    catch (Exception rollbackError)
                    {
                        throw new AggregateException("Wallpaper write and position rollback failed.",
                            writeError, rollbackError);
                    }
                }
                throw;
            }
            return ChangeResult.Changed;
        }
        finally
        {
            Marshal.ReleaseComObject(desktop);
        }
    }

    private static bool TryReadPicture(IDesktopWallpaper desktop, out Picture? picture)
    {
        picture = null;
        desktop.GetStatus(out var status);
        const uint disabledByRemoteSession = 4;
        if ((status & disabledByRemoteSession) != 0)
            return false;
        if (status != 1) // Enabled; reject configured slideshows.
            return true;

        // shortcut: the shell API has no documented Spotlight discriminator; require
        // Explorer's Picture value (read-only) until a supported mode query is available.
        using var settings = Registry.CurrentUser.OpenSubKey(@"Software\Microsoft\Windows\CurrentVersion\Explorer\Wallpapers");
        if (settings?.GetValue("BackgroundType") is not 0)
            return true;

        var result = desktop.GetWallpaper(null, out var path);
        Marshal.ThrowExceptionForHR(result);
        // shortcut: only a common static picture can be restored with one call;
        // add per-monitor snapshots if distinct backgrounds are required.
        if (result != 0 || !IsLocalPath(path))
            return true;

        desktop.GetPosition(out var position);
        if (Enum.IsDefined(position))
            picture = new Picture(path, position);
        return true;
    }

    internal static bool Matches(Picture? current, Picture expected) =>
        current is not null && current.Position == expected.Position &&
        string.Equals(current.Path, expected.Path, StringComparison.OrdinalIgnoreCase);

    private static bool UsablePath(string? path) => IsLocalPath(path) && File.Exists(path);

    private static bool IsLocalPath(string? path) =>
        path is { Length: >= 3 } && char.IsAsciiLetter(path[0]) && path[1] == ':' && path[2] == '\\';

    private static bool IsRemoteSession()
    {
        const int remoteSession = 0x1000;
        return GetSystemMetrics(remoteSession) != 0;
    }

    [DllImport("user32.dll", ExactSpelling = true)]
    private static extern int GetSystemMetrics(int index);

    private static IDesktopWallpaper OpenDesktop()
    {
        if (Thread.CurrentThread.GetApartmentState() != ApartmentState.STA)
            throw new InvalidOperationException("Desktop wallpaper requires the interactive STA thread.");
        return (IDesktopWallpaper)new DesktopWallpaperComObject();
    }

    [ComImport, Guid("C2CF3110-460E-4FC1-B9D0-8A1C0C9CC4BD")]
    private class DesktopWallpaperComObject { }

    [ComImport, Guid("B92B56A9-8B55-4E14-9A89-0199BBB6F93B")]
    [InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    private interface IDesktopWallpaper
    {
        void SetWallpaper([MarshalAs(UnmanagedType.LPWStr)] string? monitor,
            [MarshalAs(UnmanagedType.LPWStr)] string path);
        [PreserveSig]
        int GetWallpaper([MarshalAs(UnmanagedType.LPWStr)] string? monitor,
            [MarshalAs(UnmanagedType.LPWStr)] out string path);
        // Slots preceding SetPosition/GetStatus must match the native vtable.
        void GetMonitorDevicePathAt(uint index, [MarshalAs(UnmanagedType.LPWStr)] out string monitor);
        void GetMonitorDevicePathCount(out uint count);
        void GetMonitorRect([MarshalAs(UnmanagedType.LPWStr)] string monitor, IntPtr rect);
        void SetBackgroundColor(uint color);
        void GetBackgroundColor(out uint color);
        void SetPosition(Position position);
        void GetPosition(out Position position);
        void SetSlideshow(IntPtr items);
        void GetSlideshow(out IntPtr items);
        void SetSlideshowOptions(uint options, uint tick);
        void GetSlideshowOptions(out uint options, out uint tick);
        void AdvanceSlideshow([MarshalAs(UnmanagedType.LPWStr)] string monitor, uint direction);
        void GetStatus(out uint state);
    }
}
