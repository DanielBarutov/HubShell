using System.ComponentModel;
using System.Runtime.InteropServices;

namespace GameClub.Client.Infrastructure;

internal sealed class NativeTrayIcon : IDisposable
{
    private const int GwlWndProc = -4;
    private const uint NifIcon = 0x00000002;
    private const uint NifMessage = 0x00000001;
    private const uint NifInfo = 0x00000010;
    private const uint NifTip = 0x00000004;
    private const uint NiifInfo = 0x00000001;
    private const uint NiifNoSound = 0x00000010;
    private const uint NimAdd = 0x00000000;
    private const uint NimModify = 0x00000001;
    private const uint NimDelete = 0x00000002;
    private const uint WmApp = 0x00008000;
    private const uint WmLButtonDoubleClick = 0x00000203;
    private const uint WmNull = 0x00000000;
    private const uint WmRButtonUp = 0x00000205;
    private const uint WmTrayIcon = WmApp + 0x44;
    private const uint MfString = 0x00000000;
    private const uint TpmNonotify = 0x00000080;
    private const uint TpmRetcmd = 0x00000100;
    private const uint TpmRightButton = 0x00000002;
    private const uint TrayShowCommand = 1;
    private const uint WsPopup = 0x80000000;
    private const uint WsExToolWindow = 0x00000080;
    private const uint WsExNoActivate = 0x08000000;
    private static readonly IntPtr IdiApplication = new(32512);

    private readonly uint _taskbarCreated = RegisterWindowMessage("TaskbarCreated");
    private readonly Action _onRestore;
    private readonly IntPtr _iconHandle;
    private readonly bool _ownsIconHandle;
    private readonly IntPtr _windowHandle;
    private readonly WindowProc _windowProc;
    private readonly IntPtr _previousWindowProc;
    private IntPtr _menuOwner;
    private bool _disposed;

    public NativeTrayIcon(IntPtr windowHandle, Action onRestore)
    {
        if (windowHandle == IntPtr.Zero)
        {
            throw new ArgumentException("Window handle is required.", nameof(windowHandle));
        }

        _windowHandle = windowHandle;
        _onRestore = onRestore;
        (_iconHandle, _ownsIconHandle) = LoadTrayIcon();
        _windowProc = HandleWindowMessage;
        _previousWindowProc = SetWindowLongPtr(
            _windowHandle,
            GwlWndProc,
            Marshal.GetFunctionPointerForDelegate(_windowProc));
        if (_previousWindowProc == IntPtr.Zero)
        {
            ReleaseIcon();
            throw new Win32Exception(Marshal.GetLastWin32Error(), "Не удалось подключить обработчик tray-сообщений.");
        }

        RegisterIcon();
    }

    private void RegisterIcon()
    {
        var data = CreateNotifyIconData();
        if (!Shell_NotifyIcon(NimAdd, ref data))
        {
            StartupDiagnostics.Info(
                $"HubShell tray registration did not succeed (Win32: {Marshal.GetLastWin32Error()})");
        }
    }

    public void Dispose()
    {
        if (_disposed)
        {
            return;
        }

        var data = CreateNotifyIconData();
        Shell_NotifyIcon(NimDelete, ref data);
        if (_menuOwner != IntPtr.Zero)
        {
            DestroyWindow(_menuOwner);
            _menuOwner = IntPtr.Zero;
        }
        RestoreWindowProcedure();
        ReleaseIcon();
        _disposed = true;
        GC.KeepAlive(_windowProc);
    }

    public bool ShowBalloon(string title, string message)
    {
        if (_disposed || string.IsNullOrWhiteSpace(message))
        {
            return false;
        }

        var data = CreateNotifyIconData();
        data.Flags |= NifInfo;
        var normalizedTitle = title.Trim();
        var normalizedMessage = message.Trim();
        data.InfoTitle = normalizedTitle[..Math.Min(63, normalizedTitle.Length)];
        data.Info = normalizedMessage[..Math.Min(255, normalizedMessage.Length)];
        data.InfoFlags = NiifInfo | NiifNoSound;
        return Shell_NotifyIcon(NimModify, ref data) || Shell_NotifyIcon(NimAdd, ref data);
    }

    private IntPtr HandleWindowMessage(IntPtr hwnd, uint message, IntPtr wParam, IntPtr lParam)
    {
        if (_taskbarCreated != 0 && message == _taskbarCreated)
        {
            RegisterIcon();
        }

        if (message == WmTrayIcon)
        {
            var notification = unchecked((uint)lParam.ToInt64());
            if (notification == WmLButtonDoubleClick)
            {
                _onRestore();
                return IntPtr.Zero;
            }

            if (notification == WmRButtonUp)
            {
                ShowContextMenu();
                return IntPtr.Zero;
            }
        }

        return CallWindowProc(_previousWindowProc, hwnd, message, wParam, lParam);
    }

    private void ShowContextMenu()
    {
        var menu = CreatePopupMenu();
        if (menu == IntPtr.Zero)
        {
            return;
        }

        try
        {
            AppendMenu(menu, MfString, new UIntPtr(TrayShowCommand), "Показать");
            if (!GetCursorPos(out var cursorPosition))
            {
                return;
            }

            // A hidden non-activating owner window lets the menu dismiss on outside click
            // without making the widget foreground or stealing focus from the current app.
            var previousForeground = GetForegroundWindow();
            var menuOwner = GetOrCreateMenuOwner();
            if (menuOwner == IntPtr.Zero || !IsWindow(menuOwner))
            {
                // Owner creation failed and was logged; skip the popup instead of
                // calling TrackPopupMenu with an invalid HWND or activating the widget.
                return;
            }
            SetForegroundWindow(menuOwner);
            var command = TrackPopupMenu(
                menu,
                TpmRetcmd | TpmNonotify | TpmRightButton,
                cursorPosition.X,
                cursorPosition.Y,
                0,
                menuOwner,
                IntPtr.Zero);
            PostMessage(menuOwner, WmNull, IntPtr.Zero, IntPtr.Zero);
            var currentForeground = GetForegroundWindow();
            if (IsWindow(previousForeground)
                && previousForeground != _windowHandle
                && previousForeground != menuOwner
                && (currentForeground == menuOwner || currentForeground == _windowHandle))
            {
                SetForegroundWindow(previousForeground);
            }

            if (command == TrayShowCommand)
            {
                _onRestore();
            }
        }
        finally
        {
            DestroyMenu(menu);
        }
    }

    private IntPtr GetOrCreateMenuOwner()
    {
        if (_menuOwner != IntPtr.Zero && IsWindow(_menuOwner))
        {
            return _menuOwner;
        }
        if (_menuOwner != IntPtr.Zero)
        {
            DestroyWindow(_menuOwner);
            _menuOwner = IntPtr.Zero;
        }
        _menuOwner = CreateWindowEx(
            WsExToolWindow | WsExNoActivate,
            "STATIC",
            string.Empty,
            WsPopup,
            0,
            0,
            0,
            0,
            IntPtr.Zero,
            IntPtr.Zero,
            GetModuleHandle(null),
            IntPtr.Zero);
        if (_menuOwner == IntPtr.Zero)
        {
            StartupDiagnostics.Error(
                "Tray menu owner window creation failed",
                new Win32Exception(Marshal.GetLastWin32Error()));
        }
        return _menuOwner;
    }

    private NotifyIconData CreateNotifyIconData() => new()
    {
        CbSize = (uint)Marshal.SizeOf<NotifyIconData>(),
        WindowHandle = _windowHandle,
        Id = 1,
        Flags = NifMessage | NifIcon | NifTip,
        CallbackMessage = WmTrayIcon,
        IconHandle = _iconHandle,
        Tip = "HubShell",
        Info = string.Empty,
        InfoTitle = string.Empty,
    };

    private void RestoreWindowProcedure()
    {
        if (_previousWindowProc != IntPtr.Zero)
        {
            SetWindowLongPtr(_windowHandle, GwlWndProc, _previousWindowProc);
        }
    }

    private void ReleaseIcon()
    {
        if (_ownsIconHandle && _iconHandle != IntPtr.Zero)
        {
            DestroyIcon(_iconHandle);
        }
    }

    private static (IntPtr IconHandle, bool OwnsIconHandle) LoadTrayIcon()
    {
        var executablePath = Environment.ProcessPath;
        if (!string.IsNullOrWhiteSpace(executablePath)
            && ExtractIconEx(executablePath, 0, out var largeIcon, out var smallIcon, 1) > 0)
        {
            if (smallIcon != IntPtr.Zero)
            {
                if (largeIcon != IntPtr.Zero)
                {
                    DestroyIcon(largeIcon);
                }
                return (smallIcon, true);
            }
            if (largeIcon != IntPtr.Zero)
            {
                return (largeIcon, true);
            }
        }

        return (LoadIcon(IntPtr.Zero, IdiApplication), false);
    }

    private delegate IntPtr WindowProc(IntPtr hwnd, uint message, IntPtr wParam, IntPtr lParam);

    [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]
    private struct NotifyIconData
    {
        public uint CbSize;
        public IntPtr WindowHandle;
        public uint Id;
        public uint Flags;
        public uint CallbackMessage;
        public IntPtr IconHandle;

        [MarshalAs(UnmanagedType.ByValTStr, SizeConst = 128)]
        public string Tip;

        public uint State;
        public uint StateMask;

        [MarshalAs(UnmanagedType.ByValTStr, SizeConst = 256)]
        public string Info;

        public uint TimeoutOrVersion;

        [MarshalAs(UnmanagedType.ByValTStr, SizeConst = 64)]
        public string InfoTitle;

        public uint InfoFlags;
        public Guid GuidItem;
        public IntPtr BalloonIconHandle;
    }

    [StructLayout(LayoutKind.Sequential)]
    private struct Point
    {
        public int X;
        public int Y;
    }

    [DllImport("shell32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    [return: MarshalAs(UnmanagedType.Bool)]
    private static extern bool Shell_NotifyIcon(uint message, ref NotifyIconData data);

    [DllImport("user32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    private static extern IntPtr LoadIcon(IntPtr instance, IntPtr resource);

    [DllImport("shell32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    private static extern uint ExtractIconEx(
        string fileName,
        int iconIndex,
        out IntPtr largeIcon,
        out IntPtr smallIcon,
        uint iconCount);

    [DllImport("user32.dll", SetLastError = true)]
    [return: MarshalAs(UnmanagedType.Bool)]
    private static extern bool DestroyIcon(IntPtr iconHandle);

    [DllImport("user32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    private static extern IntPtr CreatePopupMenu();

    [DllImport("user32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    [return: MarshalAs(UnmanagedType.Bool)]
    private static extern bool AppendMenu(IntPtr menu, uint flags, UIntPtr itemId, string text);

    [DllImport("user32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    private static extern uint TrackPopupMenu(
        IntPtr menu,
        uint flags,
        int x,
        int y,
        int reserved,
        IntPtr owner,
        IntPtr reservedRect);

    [DllImport("user32.dll", SetLastError = true)]
    [return: MarshalAs(UnmanagedType.Bool)]
    private static extern bool DestroyMenu(IntPtr menu);

    [DllImport("user32.dll", SetLastError = true)]
    [return: MarshalAs(UnmanagedType.Bool)]
    private static extern bool GetCursorPos(out Point point);

    [DllImport("user32.dll", SetLastError = true)]
    [return: MarshalAs(UnmanagedType.Bool)]
    private static extern bool SetForegroundWindow(IntPtr windowHandle);

    [DllImport("user32.dll")]
    private static extern IntPtr GetForegroundWindow();

    [DllImport("user32.dll")]
    [return: MarshalAs(UnmanagedType.Bool)]
    private static extern bool IsWindow(IntPtr windowHandle);

    [DllImport("user32.dll", EntryPoint = "CreateWindowExW", CharSet = CharSet.Unicode, SetLastError = true)]
    private static extern IntPtr CreateWindowEx(
        uint exStyle,
        string className,
        string windowName,
        uint style,
        int x,
        int y,
        int width,
        int height,
        IntPtr parent,
        IntPtr menu,
        IntPtr instance,
        IntPtr parameter);

    [DllImport("user32.dll", SetLastError = true)]
    [return: MarshalAs(UnmanagedType.Bool)]
    private static extern bool DestroyWindow(IntPtr windowHandle);

    [DllImport("kernel32.dll", CharSet = CharSet.Unicode)]
    private static extern IntPtr GetModuleHandle(string? moduleName);

    [DllImport("user32.dll", CharSet = CharSet.Unicode)]
    private static extern uint RegisterWindowMessage(string message);

    [DllImport("user32.dll", SetLastError = true)]
    [return: MarshalAs(UnmanagedType.Bool)]
    private static extern bool PostMessage(IntPtr windowHandle, uint message, IntPtr wParam, IntPtr lParam);

    [DllImport("user32.dll", EntryPoint = "CallWindowProcW", SetLastError = true)]
    private static extern IntPtr CallWindowProc(
        IntPtr previousWindowProc,
        IntPtr hwnd,
        uint message,
        IntPtr wParam,
        IntPtr lParam);

    [DllImport("user32.dll", EntryPoint = "SetWindowLongPtrW", SetLastError = true)]
    private static extern IntPtr SetWindowLongPtr64(IntPtr hwnd, int index, IntPtr newValue);

    [DllImport("user32.dll", EntryPoint = "SetWindowLongW", SetLastError = true)]
    private static extern IntPtr SetWindowLong32(IntPtr hwnd, int index, IntPtr newValue);

    private static IntPtr SetWindowLongPtr(IntPtr hwnd, int index, IntPtr newValue) =>
        IntPtr.Size == 8
            ? SetWindowLongPtr64(hwnd, index, newValue)
            : SetWindowLong32(hwnd, index, newValue);
}
