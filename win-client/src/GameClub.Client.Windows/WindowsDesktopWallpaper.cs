using System.Runtime.InteropServices;
using System.Runtime.Versioning;

namespace GameClub.Client.Windows;

internal interface IWallpaperDesktop
{
    // Invoke beforeWrite only when the local desktop is ready, before any native mutation.
    bool TryApply(string path, Action beforeWrite);
}

/// <summary>Call synchronously on the interactive user's STA thread.</summary>
[SupportedOSPlatform("windows8.0")]
internal sealed class WindowsDesktopWallpaper : IWallpaperDesktop
{
    public bool TryApply(string path, Action beforeWrite)
    {
        const int remoteSession = 0x1000;
        if (!Environment.UserInteractive || GetSystemMetrics(remoteSession) != 0)
            return false;
        if (Thread.CurrentThread.GetApartmentState() != ApartmentState.STA)
            throw new InvalidOperationException("Desktop wallpaper requires the interactive STA thread.");
        if (path.Length < 3 || !char.IsAsciiLetter(path[0]) || path[1] != ':' || path[2] != '\\' ||
            !File.Exists(path))
            throw new ArgumentException("Wallpaper must have an existing local file.", nameof(path));

        var desktop = (IDesktopWallpaper)new DesktopWallpaperComObject();
        try
        {
            desktop.GetStatus(out var status);
            const uint disabledByRemoteSession = 4;
            if ((status & disabledByRemoteSession) != 0)
                return false;

            beforeWrite();
            desktop.SetWallpaper(null, path);
            const int fill = 4;
            desktop.SetPosition(fill);
            return true;
        }
        finally
        {
            Marshal.ReleaseComObject(desktop);
        }
    }

    [DllImport("user32.dll", ExactSpelling = true)]
    private static extern int GetSystemMetrics(int index);

    [ComImport, Guid("C2CF3110-460E-4FC1-B9D0-8A1C0C9CC4BD")]
    private class DesktopWallpaperComObject { }

    [ComImport, Guid("B92B56A9-8B55-4E14-9A89-0199BBB6F93B")]
    [InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    private interface IDesktopWallpaper
    {
        void SetWallpaper([MarshalAs(UnmanagedType.LPWStr)] string? monitor,
            [MarshalAs(UnmanagedType.LPWStr)] string path);
        // Slots preceding SetPosition/GetStatus must match the native vtable.
        void GetWallpaper([MarshalAs(UnmanagedType.LPWStr)] string? monitor,
            [MarshalAs(UnmanagedType.LPWStr)] out string path);
        void GetMonitorDevicePathAt(uint index, [MarshalAs(UnmanagedType.LPWStr)] out string monitor);
        void GetMonitorDevicePathCount(out uint count);
        void GetMonitorRect([MarshalAs(UnmanagedType.LPWStr)] string monitor, IntPtr rect);
        void SetBackgroundColor(uint color);
        void GetBackgroundColor(out uint color);
        void SetPosition(int position);
        void GetPosition(out int position);
        void SetSlideshow(IntPtr items);
        void GetSlideshow(out IntPtr items);
        void SetSlideshowOptions(uint options, uint tick);
        void GetSlideshowOptions(out uint options, out uint tick);
        void AdvanceSlideshow([MarshalAs(UnmanagedType.LPWStr)] string monitor, uint direction);
        void GetStatus(out uint state);
    }
}
