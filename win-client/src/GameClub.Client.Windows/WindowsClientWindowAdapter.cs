using System.Diagnostics;
using System.Runtime.InteropServices;
using Avalonia.Threading;
using System.Runtime.Versioning;
using Avalonia;
using Avalonia.Controls;
using GameClub.Client.Application;
using GameClub.Client.Application.Ports;
using GameClub.Client.Avalonia.Hosting;
using GameClub.Client.Domain;
using GameClub.Client.Infrastructure;
using GameClub.Client.Presentation;

namespace GameClub.Client.Windows;

/// <summary>
/// Нативное поведение рабочего стола только для Windows-развёртывания. Avalonia
/// владеет общим представлением, а адаптер восстанавливает режимы access-gate и
/// виджета и позволяет вернуть компактное окно через трей Windows.
/// </summary>
[SupportedOSPlatform("windows")]
public sealed class WindowsClientWindowAdapter : IClientWindowAdapter, ITimeNotificationPresenter
{
    private const double WidgetWidth = 390;
    private const double WidgetHeight = 1000;
    private const double WidgetCornerRadius = 14;
    private const int GwlWndProc = -4;
    private const uint WmSysCommand = 0x0112;
    private const uint WmWindowPosChanging = 0x0046;
    private const int SwpNoMove = WindowsWidgetVisibilityPolicy.SwpNoMove;
    private const int SwpNoSize = WindowsWidgetVisibilityPolicy.SwpNoSize;
    private const int SwShowNoActivate = 4;
    private const int SwpNoActivate = 0x0010;
    private static readonly IntPtr HwndBottom = new(1);
    private readonly ForegroundCallback _foregroundCallback;
    private readonly KeyboardCallback _keyboardCallback;
    private readonly WindowProc _windowMessageProc;
    private readonly AccessGateKeyboardGuard _keyboardGuard = new();
    private Window? _window;
    private Border? _windowContentSurface;
    private NativeTrayIcon? _trayIcon;
    private ClientWindowMode _windowMode = ClientWindowMode.Locked;
    private bool _disposed;
    private IntPtr _foregroundHook;
    private IntPtr _previousWindowProc;
    private PixelPoint? _lastVisiblePosition;
    private PixelSize? _lastVisibleSize;
    private IntPtr _keyboardHook;
    private readonly DispatcherTimer _desktopVisibilityTimer;
    private readonly DispatcherTimer _keyboardLayoutTimer;
    private string _keyboardLayoutLabel = string.Empty;

    public WindowsClientWindowAdapter()
    {
        _foregroundCallback = OnForegroundChanged;
        _keyboardCallback = OnKeyboardEvent;
        _windowMessageProc = OnWindowMessage;
        // Explorer can minimize the widget after the foreground event for Win+D.
        // Reconcile on the UI thread even when the desktop stays in the foreground.
        _desktopVisibilityTimer = new DispatcherTimer
        {
            Interval = TimeSpan.FromMilliseconds(250),
        };
        _desktopVisibilityTimer.Tick += OnDesktopVisibilityTick;
        // Active keyboard layout belongs to the UI thread's input queue.
        _keyboardLayoutTimer = new DispatcherTimer
        {
            Interval = TimeSpan.FromMilliseconds(250),
        };
        _keyboardLayoutTimer.Tick += OnKeyboardLayoutTick;
    }

    public bool UsesTransparentWindow => true;

    internal bool SetAccessGateBackground(string? path) =>
        _window is GameClub.Client.Avalonia.MainWindow window && window.SetAccessGateBackground(path);

    public void Attach(Window window)
    {
        ObjectDisposedException.ThrowIf(_disposed, this);
        _window = window;
        _windowContentSurface = window.FindControl<Border>("WindowContentSurface");
        window.SystemDecorations = SystemDecorations.None;
        window.CanResize = false;
        window.Topmost = true;
        if (window.ActualTransparencyLevel != WindowTransparencyLevel.Transparent)
        {
            StartupDiagnostics.Info(
                $"Avalonia Windows transparency fallback: {window.ActualTransparencyLevel}");
        }

        var windowHandle = window.TryGetPlatformHandle()?.Handle ?? IntPtr.Zero;
        if (windowHandle == IntPtr.Zero)
        {
            Trace.TraceError("HubShell tray was not initialized: Avalonia did not expose a native window handle.");
            return;
        }

        // Own-window message filter only (not a global hook): blocks Win+M minimize and
        // Show Desktop/Win+D offscreen moves in User mode. Installed before the tray subclass
        // so disposal unwinds the tray first.
        _previousWindowProc = SetWindowLongPtr(
            windowHandle,
            GwlWndProc,
            Marshal.GetFunctionPointerForDelegate(_windowMessageProc));
        if (_previousWindowProc == IntPtr.Zero)
        {
            StartupDiagnostics.Error("Widget window message filter failed", new System.ComponentModel.Win32Exception(Marshal.GetLastWin32Error()));
        }

        _foregroundHook = SetWinEventHook(3, 3, IntPtr.Zero, _foregroundCallback, 0, 0, 0);
        if (_foregroundHook == IntPtr.Zero)
        {
            StartupDiagnostics.Error("Desktop foreground tracking failed", new System.ComponentModel.Win32Exception(Marshal.GetLastWin32Error()));
        }
        window.ShowActivated = false;
        UpdateKeyboardHook();
        try
        {
            _trayIcon = new NativeTrayIcon(windowHandle, RestoreFromTray);
            StartupDiagnostics.Info("Avalonia Windows tray message handler initialized");
        }
        catch (Exception error)
        {
            // Ошибка трея не должна лишить станцию защиты access-gate.
            // Работу трея отдельно проверяют на Windows.
            Trace.TraceError($"HubShell tray initialization failed: {error}");
            StartupDiagnostics.Error("Avalonia Windows tray initialization failed", error);
        }
    }

    public void ApplyWindowMode(ClientWindowMode mode)
    {
        if (_disposed || _window is null)
        {
            return;
        }

        _window.SystemDecorations = SystemDecorations.None;
        _window.CanResize = false;
        _window.Topmost = mode == ClientWindowMode.Locked;
        _windowMode = mode;
        if (mode == ClientWindowMode.User)
        {
            _desktopVisibilityTimer.Start();
            _keyboardLayoutTimer.Stop();
        }
        else
        {
            _desktopVisibilityTimer.Stop();
            _keyboardLayoutTimer.Start();
        }
        UpdateKeyboardLayout();
        UpdateKeyboardHook();

        if (mode == ClientWindowMode.Locked)
        {
            _window.MinHeight = 520;
            SetWindowContentCornerRadius(0);
            _window.Show();
            _window.WindowState = WindowState.FullScreen;
            _window.Activate();
            return;
        }

        if (mode == ClientWindowMode.Maintenance)
        {
            SetWindowContentCornerRadius(14);
            _window.WindowState = WindowState.Normal;
            _window.MinHeight = 520;
            _window.Width = 1120;
            _window.Height = 680;
            var maintenanceScreen = _window.Screens.ScreenFromWindow(_window) ?? _window.Screens.Primary;
            if (maintenanceScreen is not null)
            {
                _window.Position = new PixelPoint(
                    maintenanceScreen.WorkingArea.X + Math.Max(0, (maintenanceScreen.WorkingArea.Width - (int)(_window.Width * maintenanceScreen.Scaling)) / 2),
                    maintenanceScreen.WorkingArea.Y + Math.Max(0, (maintenanceScreen.WorkingArea.Height - (int)(_window.Height * maintenanceScreen.Scaling)) / 2));
            }
            _window.Show();
            _window.Activate();
            return;
        }

        SetWindowContentCornerRadius(WidgetCornerRadius);
        _window.WindowState = WindowState.Normal;
        _window.Width = WidgetWidth;
        var widgetHeight = _window.DataContext is MainViewModel { IsGuestWidgetVisible: true } ? 700 : WidgetHeight;
        var screen = _window.Screens.ScreenFromWindow(_window) ?? _window.Screens.Primary;
        var availableHeight = screen is null ? widgetHeight : screen.WorkingArea.Height / screen.Scaling - 36;
        _window.MinHeight = Math.Min(520, Math.Max(0, availableHeight));
        _window.Height = Math.Clamp(availableHeight, _window.MinHeight, widgetHeight);
        PlaceWidgetNearRightEdge(_window);
        _lastVisiblePosition = null;
        _lastVisibleSize = null;
        if (!_window.IsVisible)
        {
            _window.Show();
        }
        UpdateDesktopVisibility();
    }

    public void HideToTray()
    {
        if (_disposed || _window is null || _windowMode == ClientWindowMode.Locked)
        {
            return;
        }

        if (_windowMode == ClientWindowMode.Maintenance)
        {
            _window.Hide();
        }
    }

    public void Present(TimeNotificationCandidate candidate)
    {
        if (!Dispatcher.UIThread.CheckAccess())
        {
            Dispatcher.UIThread.Post(() => Present(candidate));
            return;
        }

        if (_disposed)
        {
            return;
        }

        if (candidate.PlaySound)
        {
            if (candidate.Sound.Equals("custom", StringComparison.OrdinalIgnoreCase)
                && candidate.CustomSoundPath is not null
                && (candidate.CustomSoundPath.EndsWith(".wav", StringComparison.OrdinalIgnoreCase)
                    || candidate.CustomSoundPath.EndsWith(".mp3", StringComparison.OrdinalIgnoreCase))
                && File.Exists(candidate.CustomSoundPath))
            {
                NativeSound.PlayCustom(candidate.CustomSoundPath, candidate.ThresholdMinutes);
            }
            else
            {
                NativeSound.PlayStandard(candidate.ThresholdMinutes);
            }
        }

        if (candidate.ShowSystemNotification && _trayIcon?.ShowBalloon("HubShell", candidate.Message) != true)
        {
            ClientLog.Warning("time-notification", "Windows notification area did not accept the notification");
        }
    }

    public void Dispose()
    {
        if (_disposed)
        {
            return;
        }

        if (_foregroundHook != IntPtr.Zero)
        {
            UnhookWinEvent(_foregroundHook);
            _foregroundHook = IntPtr.Zero;
        }
        RemoveKeyboardHook();
        _desktopVisibilityTimer.Stop();
        _desktopVisibilityTimer.Tick -= OnDesktopVisibilityTick;
        _keyboardLayoutTimer.Stop();
        _keyboardLayoutTimer.Tick -= OnKeyboardLayoutTick;
        _trayIcon?.Dispose();
        _trayIcon = null;
        RestoreWindowProc();
        _lastVisiblePosition = null;
        _lastVisibleSize = null;
        _windowContentSurface = null;
        _window = null;
        _disposed = true;
    }

    private void RestoreWindowProc()
    {
        if (_previousWindowProc != IntPtr.Zero && _window is not null)
        {
            var handle = _window.TryGetPlatformHandle()?.Handle ?? IntPtr.Zero;
            if (handle != IntPtr.Zero)
            {
                SetWindowLongPtr(handle, GwlWndProc, _previousWindowProc);
            }
            _previousWindowProc = IntPtr.Zero;
        }
    }

    private void RestoreFromTray()
    {
        if (_disposed || _window is null)
        {
            return;
        }

        if (_windowMode == ClientWindowMode.User)
        {
            UpdateDesktopVisibility();
            return;
        }
        _window.Show();
        _window.Activate();
    }

    private void UpdateKeyboardHook()
    {
        if (_windowMode != ClientWindowMode.Locked)
        {
            RemoveKeyboardHook();
            return;
        }
        if (_keyboardHook != IntPtr.Zero)
        {
            return;
        }
        _keyboardHook = SetWindowsHookEx(13, _keyboardCallback, GetModuleHandle(null), 0);
        if (_keyboardHook == IntPtr.Zero)
        {
            StartupDiagnostics.Error("Access-gate keyboard hook failed",
                new System.ComponentModel.Win32Exception(Marshal.GetLastWin32Error()));
        }
    }

    private void RemoveKeyboardHook()
    {
        if (_keyboardHook != IntPtr.Zero)
        {
            UnhookWindowsHookEx(_keyboardHook);
            _keyboardHook = IntPtr.Zero;
        }
        _keyboardGuard.Reset();
    }

    private IntPtr OnKeyboardEvent(int code, IntPtr message, IntPtr data)
    {
        if (code == 0)
        {
            var keyboardMessage = unchecked((uint)message.ToInt64());
            if (keyboardMessage is 0x100 or 0x101 or 0x104 or 0x105
                && _keyboardGuard.ShouldSuppress(_windowMode == ClientWindowMode.Locked,
                    keyboardMessage is 0x100 or 0x104, unchecked((uint)Marshal.ReadInt32(data))))
            {
                return new IntPtr(1);
            }
        }
        return CallNextHookEx(_keyboardHook, code, message, data);
    }

    private delegate IntPtr KeyboardCallback(int code, IntPtr message, IntPtr data);
    [DllImport("user32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    private static extern IntPtr SetWindowsHookEx(int hookType, KeyboardCallback callback, IntPtr module, uint threadId);
    [DllImport("user32.dll", SetLastError = true)]
    private static extern bool UnhookWindowsHookEx(IntPtr hook);
    [DllImport("user32.dll")]
    private static extern IntPtr CallNextHookEx(IntPtr hook, int code, IntPtr message, IntPtr data);
    [DllImport("kernel32.dll", CharSet = CharSet.Unicode)]
    private static extern IntPtr GetModuleHandle(string? moduleName);

    private void OnForegroundChanged(IntPtr hook, uint eventType, IntPtr hwnd, int objectId, int childId, uint threadId, uint time) =>
        Dispatcher.UIThread.Post(UpdateDesktopVisibility);

    private void OnDesktopVisibilityTick(object? sender, EventArgs args) =>
        UpdateDesktopVisibility();

    private void OnKeyboardLayoutTick(object? sender, EventArgs args) =>
        UpdateKeyboardLayout();

    private void UpdateKeyboardLayout()
    {
        if (_disposed || _window is not GameClub.Client.Avalonia.MainWindow window)
        {
            return;
        }
        var layout = _windowMode == ClientWindowMode.User
            ? string.Empty
            : WindowsKeyboardLayoutLabel.FromHandle(GetKeyboardLayout(0));
        if (layout == _keyboardLayoutLabel)
        {
            return;
        }
        _keyboardLayoutLabel = layout;
        window.SetAccessGateKeyboardLayout(layout);
    }

    private IntPtr OnWindowMessage(IntPtr hwnd, uint message, IntPtr wParam, IntPtr lParam)
    {
        if (_windowMode == ClientWindowMode.User)
        {
            if (message == WmSysCommand
                && WindowsWidgetVisibilityPolicy.ShouldBlockMinimize(_windowMode, unchecked((int)wParam.ToInt64())))
            {
                return IntPtr.Zero;
            }
            if (message == WmWindowPosChanging && lParam != IntPtr.Zero)
            {
                var position = Marshal.PtrToStructure<NativeWindowPos>(lParam);
                if (WindowsWidgetVisibilityPolicy.ShouldBlockWindowPosition(
                        _windowMode,
                        position.X,
                        position.Y,
                        position.Width,
                        position.Height,
                        unchecked((int)position.Flags)))
                {
                    position.Flags |= (uint)(SwpNoMove | SwpNoSize);
                    Marshal.StructureToPtr(position, lParam, false);
                }
            }
        }
        return CallWindowProc(_previousWindowProc, hwnd, message, wParam, lParam);
    }

    private void UpdateDesktopVisibility()
    {
        if (_disposed || _window is null || _windowMode != ClientWindowMode.User)
        {
            return;
        }
        var handle = _window.TryGetPlatformHandle()?.Handle ?? IntPtr.Zero;
        if (handle == IntPtr.Zero)
        {
            return;
        }
        var visible = IsWindowVisible(handle);
        var iconic = IsIconic(handle);
        var offscreen = false;
        var windowWidth = 0;
        var windowHeight = 0;
        var screenBounds = GetScreenBounds();
        if (GetWindowRect(handle, out var rect))
        {
            var windowRect = new WindowsWidgetVisibilityPolicy.WindowsWidgetRect(
                rect.Left, rect.Top, rect.Right, rect.Bottom);
            offscreen = WindowsWidgetVisibilityPolicy.IsOffscreen(windowRect, screenBounds);
            windowWidth = rect.Right - rect.Left;
            windowHeight = rect.Bottom - rect.Top;
            if (!offscreen && windowWidth > 0 && windowHeight > 0)
            {
                _lastVisiblePosition = new PixelPoint(rect.Left, rect.Top);
                _lastVisibleSize = new PixelSize(windowWidth, windowHeight);
            }
        }
        var action = WindowsWidgetVisibilityPolicy.DecideReconcile(_windowMode, visible, iconic, offscreen);
        if (action != WindowsWidgetReconcileAction.None)
        {
            // Restore without Show()/Activate()/WindowState reset so focus and HUD geometry stay intact.
            ShowWindow(handle, SwShowNoActivate);
        }
        if (action == WindowsWidgetReconcileAction.RepositionNoActivate)
        {
            var restoreSize = ResolveRestoreSize(windowWidth, windowHeight);
            if (ResolveRepositionTarget(restoreSize.Width, restoreSize.Height, screenBounds) is { } position)
            {
                var needsResize = windowWidth <= 0 || windowHeight <= 0;
                SetWindowPos(
                    handle,
                    HwndBottom,
                    position.X,
                    position.Y,
                    needsResize ? restoreSize.Width : 0,
                    needsResize ? restoreSize.Height : 0,
                    (uint)((needsResize ? 0 : SwpNoSize) | SwpNoActivate));
                return;
            }
        }
        // HWND_BOTTOM: ordinary applications cover the widget. Never activate
        // it or change the current HUD geometry while reconciling visibility.
        SetWindowPos(handle, HwndBottom, 0, 0, 0, 0, SwpNoSize | SwpNoMove | SwpNoActivate);
    }

    private (int Width, int Height) ResolveRestoreSize(int windowWidth, int windowHeight)
    {
        if (_window is null)
        {
            return WindowsWidgetVisibilityPolicy.ResolveRestoreSize(
                _lastVisibleSize?.Width,
                _lastVisibleSize?.Height,
                windowWidth,
                windowHeight,
                0,
                0,
                double.NaN);
        }
        var screen = _window.Screens.ScreenFromWindow(_window) ?? _window.Screens.Primary;
        return WindowsWidgetVisibilityPolicy.ResolveRestoreSize(
            _lastVisibleSize?.Width,
            _lastVisibleSize?.Height,
            windowWidth,
            windowHeight,
            _window.Width,
            _window.Height,
            screen?.Scaling ?? double.NaN);
    }

    private WindowsWidgetVisibilityPolicy.WindowsWidgetRect[] GetScreenBounds()
    {
        if (_window is null)
        {
            return [];
        }
        var screens = _window.Screens.All;
        if (screens is null || screens.Count == 0)
        {
            return [];
        }
        var bounds = new WindowsWidgetVisibilityPolicy.WindowsWidgetRect[screens.Count];
        for (var index = 0; index < screens.Count; index++)
        {
            var area = screens[index].Bounds;
            bounds[index] = new WindowsWidgetVisibilityPolicy.WindowsWidgetRect(
                area.X, area.Y, area.X + area.Width, area.Y + area.Height);
        }
        return bounds;
    }

    private PixelPoint? ResolveRepositionTarget(
        int windowWidth,
        int windowHeight,
        WindowsWidgetVisibilityPolicy.WindowsWidgetRect[] screenBounds)
    {
        if (_window is null)
        {
            return null;
        }
        var screen = _window.Screens.ScreenFromWindow(_window) ?? _window.Screens.Primary;
        if (screen is null)
        {
            return _lastVisiblePosition;
        }
        var area = screen.WorkingArea;
        var (x, y) = WindowsWidgetVisibilityPolicy.ResolveRepositionTarget(
            _lastVisiblePosition?.X,
            _lastVisiblePosition?.Y,
            area.X,
            area.Y,
            area.Width,
            area.Height,
            windowWidth,
            windowHeight,
            screenBounds);
        return new PixelPoint(x, y);
    }

    private delegate IntPtr WindowProc(IntPtr hwnd, uint message, IntPtr wParam, IntPtr lParam);

    [StructLayout(LayoutKind.Sequential)]
    private struct NativeWindowPos
    {
        public IntPtr Window;
        public IntPtr InsertAfter;
        public int X;
        public int Y;
        public int Width;
        public int Height;
        public uint Flags;
    }

    [StructLayout(LayoutKind.Sequential)]
    private struct NativeRect
    {
        public int Left;
        public int Top;
        public int Right;
        public int Bottom;
    }

    private delegate void ForegroundCallback(IntPtr hook, uint eventType, IntPtr hwnd, int objectId, int childId, uint threadId, uint time);

    [DllImport("user32.dll", EntryPoint = "CallWindowProcW", SetLastError = true)]
    private static extern IntPtr CallWindowProc(IntPtr previousWindowProc, IntPtr hwnd, uint message, IntPtr wParam, IntPtr lParam);
    [DllImport("user32.dll", EntryPoint = "SetWindowLongPtrW", SetLastError = true)]
    private static extern IntPtr SetWindowLongPtr64(IntPtr hwnd, int index, IntPtr newValue);
    [DllImport("user32.dll", EntryPoint = "SetWindowLongW", SetLastError = true)]
    private static extern IntPtr SetWindowLongPtr32(IntPtr hwnd, int index, IntPtr newValue);
    private static IntPtr SetWindowLongPtr(IntPtr hwnd, int index, IntPtr newValue) =>
        IntPtr.Size == 8
            ? SetWindowLongPtr64(hwnd, index, newValue)
            : SetWindowLongPtr32(hwnd, index, newValue);
    [DllImport("user32.dll")]
    private static extern bool GetWindowRect(IntPtr window, out NativeRect rect);
    [DllImport("user32.dll", SetLastError = true)]
    private static extern IntPtr SetWinEventHook(uint minimum, uint maximum, IntPtr module, ForegroundCallback callback, uint processId, uint threadId, uint flags);
    [DllImport("user32.dll")]
    private static extern bool UnhookWinEvent(IntPtr hook);
    [DllImport("user32.dll")]
    private static extern bool IsWindowVisible(IntPtr window);
    [DllImport("user32.dll")]
    private static extern bool IsIconic(IntPtr window);
    [DllImport("user32.dll")]
    private static extern bool ShowWindow(IntPtr window, int command);
    [DllImport("user32.dll")]
    private static extern bool SetWindowPos(IntPtr window, IntPtr insertAfter, int x, int y, int width, int height, uint flags);
    [DllImport("user32.dll")]
    private static extern IntPtr GetKeyboardLayout(uint threadId);

    private static void PlaceWidgetNearRightEdge(Window window)
    {
        var screen = window.Screens.ScreenFromWindow(window) ?? window.Screens.Primary;
        if (screen is null)
        {
            return;
        }

        var scale = screen.Scaling;
        var width = (int)Math.Ceiling(window.Width * scale);
        var height = (int)Math.Ceiling(window.Height * scale);
        var workArea = screen.WorkingArea;
        window.Position = new PixelPoint(
            workArea.X + Math.Max(18, workArea.Width - width - 18),
            workArea.Y + Math.Max(18, (workArea.Height - height) / 2));
    }

    private void SetWindowContentCornerRadius(double radius)
    {
        if (_windowContentSurface is not null)
        {
            _windowContentSurface.CornerRadius = new CornerRadius(radius);
        }
    }
}
