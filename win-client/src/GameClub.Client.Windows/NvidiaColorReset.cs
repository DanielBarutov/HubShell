using System.Runtime.InteropServices;
using System.Runtime.Versioning;
using GameClub.Client.Application;

namespace GameClub.Client.Windows;

[SupportedOSPlatform("windows8.0")]
internal static class NvidiaColorReset
{
    private const int ChannelLength = 256;
    private const int RampLength = ChannelLength * 3;
    private const uint NvDvcInfoExVersion = 0x10014;
    private const int NeutralDigitalVibrance = 50;
    private const int NeutralHue = 0;

    private const uint NvApiInitializeId = 0x0150E828;
    private const uint NvApiUnloadId = 0xD22BDD7E;
    private const uint NvApiEnumDisplayId = 0x9ABDD40D;
    private const uint NvApiGetDvcInfoExId = 0x0E45002D;
    private const uint NvApiSetDvcLevelExId = 0x4A82C2B1;
    private const uint NvApiSetHueAngleId = 0xF5A0F22C;

    internal static ushort[] CreateNeutralRamp()
    {
        // SetDeviceGammaRamp expects R, G and B planes of 256 WORDs each.
        var ramp = new ushort[RampLength];
        for (var channel = 0; channel < 3; channel++)
        {
            for (var i = 0; i < ChannelLength; i++)
                ramp[channel * ChannelLength + i] = (ushort)(i * 257);
        }
        return ramp;
    }

    internal static NvDisplayDvcInfoEx CreateNeutralDvcInfo() => new()
    {
        Version = NvDvcInfoExVersion,
        CurrentLevel = NeutralDigitalVibrance,
    };

    [StructLayout(LayoutKind.Sequential)]
    internal struct NvDisplayDvcInfoEx
    {
        public uint Version;
        public int CurrentLevel;
        public int MinLevel;
        public int MaxLevel;
        public int DefaultLevel;
    }

    public static void Reset()
    {
        var gammaOk = 0;
        var gammaFailed = 0;
        string? gammaError = null;
        try
        {
            (gammaOk, gammaFailed) = ResetGamma();
        }
        catch (Exception error)
        {
            gammaError = error.GetType().Name;
        }

        var (nvapi, nvDisplays, dvcOk, hueOk) = ("absent", 0, 0, 0);
        try
        {
            (nvapi, nvDisplays, dvcOk, hueOk) = ResetNvidia();
        }
        catch (Exception error)
        {
            nvapi = $"error={error.GetType().Name}";
        }

        ClientLog.Info("startup",
            $"color_reset gamma_ok={gammaOk} gamma_failed={gammaFailed} nvapi={nvapi} " +
            $"nv_displays={nvDisplays} dvc_ok={dvcOk} hue_ok={hueOk}" +
            (gammaError is null ? string.Empty : $" gamma_error={gammaError}"));
    }

    private static (int Ok, int Failed) ResetGamma()
    {
        var ramp = CreateNeutralRamp();
        var ok = 0;
        var failed = 0;

        bool Apply(IntPtr monitor, IntPtr hdc, IntPtr rect, IntPtr data)
        {
            try
            {
                var info = new MonitorInfoEx { Size = Marshal.SizeOf<MonitorInfoEx>(), Device = string.Empty };
                if (!GetMonitorInfo(monitor, ref info) || string.IsNullOrWhiteSpace(info.Device))
                {
                    failed++;
                    return true;
                }

                var dc = CreateDC("DISPLAY", info.Device, null, IntPtr.Zero);
                if (dc == IntPtr.Zero)
                {
                    failed++;
                    return true;
                }
                try
                {
                    if (SetDeviceGammaRamp(dc, ramp)) ok++;
                    else failed++;
                }
                finally
                {
                    DeleteDC(dc);
                }
            }
            catch
            {
                failed++;
            }
            return true;
        }

        MonitorEnumProc callback = Apply;
        EnumDisplayMonitors(IntPtr.Zero, IntPtr.Zero, callback, IntPtr.Zero);
        GC.KeepAlive(callback);
        return (ok, failed);
    }

    private static (string Status, int Displays, int DvcOk, int HueOk) ResetNvidia()
    {
        if (!NativeLibrary.TryLoad("nvapi64.dll", out var library))
            return ("absent", 0, 0, 0);

        try
        {
            if (!NativeLibrary.TryGetExport(library, "nvapi_QueryInterface", out var queryPointer))
                return ("no_query", 0, 0, 0);

            var query = Marshal.GetDelegateForFunctionPointer<QueryInterface>(queryPointer);
            var initializePointer = query(NvApiInitializeId);
            if (initializePointer == IntPtr.Zero)
                return ("no_init", 0, 0, 0);

            var initialize = Marshal.GetDelegateForFunctionPointer<InitializeNvApi>(initializePointer);
            if (initialize() != 0)
                return ("init_failed", 0, 0, 0);

            try
            {
                var enumPointer = query(NvApiEnumDisplayId);
                if (enumPointer == IntPtr.Zero)
                    return ("no_enum", 0, 0, 0);
                var enumDisplay = Marshal.GetDelegateForFunctionPointer<EnumNvidiaDisplay>(enumPointer);

                var getDvcPointer = query(NvApiGetDvcInfoExId);
                var setDvcPointer = query(NvApiSetDvcLevelExId);
                var huePointer = query(NvApiSetHueAngleId);
                var getDvc = getDvcPointer == IntPtr.Zero
                    ? null
                    : Marshal.GetDelegateForFunctionPointer<GetDvcInfoEx>(getDvcPointer);
                var setDvc = setDvcPointer == IntPtr.Zero
                    ? null
                    : Marshal.GetDelegateForFunctionPointer<SetDvcLevelEx>(setDvcPointer);
                var setHue = huePointer == IntPtr.Zero
                    ? null
                    : Marshal.GetDelegateForFunctionPointer<SetHueAngle>(huePointer);

                var displays = 0;
                var dvcOk = 0;
                var hueOk = 0;
                for (var index = 0; index < 64; index++)
                {
                    if (enumDisplay(index, out var display) != 0 || display == IntPtr.Zero)
                        break;
                    displays++;
                    try
                    {
                        if (setDvc is not null)
                        {
                            var info = CreateNeutralDvcInfo();
                            if (getDvc is not null) getDvc(display, 0, ref info);
                            info.Version = NvDvcInfoExVersion;
                            info.CurrentLevel = NeutralDigitalVibrance;
                            if (setDvc(display, 0, ref info) == 0) dvcOk++;
                        }
                        if (setHue is not null && setHue(display, 0, NeutralHue) == 0) hueOk++;
                    }
                    catch
                    {
                        // A failed output must not block the remaining displays.
                    }
                }

                GC.KeepAlive(enumDisplay);
                GC.KeepAlive(getDvc);
                GC.KeepAlive(setDvc);
                GC.KeepAlive(setHue);
                return ("ok", displays, dvcOk, hueOk);
            }
            finally
            {
                var unloadPointer = query(NvApiUnloadId);
                if (unloadPointer != IntPtr.Zero)
                    Marshal.GetDelegateForFunctionPointer<UnloadNvApi>(unloadPointer)();
                GC.KeepAlive(query);
            }
        }
        finally
        {
            NativeLibrary.Free(library);
        }
    }

    [UnmanagedFunctionPointer(CallingConvention.Cdecl)]
    private delegate IntPtr QueryInterface(uint id);

    [UnmanagedFunctionPointer(CallingConvention.Cdecl)]
    private delegate int InitializeNvApi();

    [UnmanagedFunctionPointer(CallingConvention.Cdecl)]
    private delegate int UnloadNvApi();

    [UnmanagedFunctionPointer(CallingConvention.Cdecl)]
    private delegate int EnumNvidiaDisplay(int index, out IntPtr displayHandle);

    [UnmanagedFunctionPointer(CallingConvention.Cdecl)]
    private delegate int GetDvcInfoEx(IntPtr display, uint outputId, ref NvDisplayDvcInfoEx info);

    [UnmanagedFunctionPointer(CallingConvention.Cdecl)]
    private delegate int SetDvcLevelEx(IntPtr display, uint outputId, ref NvDisplayDvcInfoEx info);

    [UnmanagedFunctionPointer(CallingConvention.Cdecl)]
    private delegate int SetHueAngle(IntPtr display, uint outputId, int level);

    [UnmanagedFunctionPointer(CallingConvention.StdCall)]
    private delegate bool MonitorEnumProc(IntPtr monitor, IntPtr hdc, IntPtr rect, IntPtr data);

    [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]
    private struct MonitorInfoEx
    {
        public int Size;
        public Rect Monitor;
        public Rect Work;
        public uint Flags;
        [MarshalAs(UnmanagedType.ByValTStr, SizeConst = 32)]
        public string Device;
    }

    [StructLayout(LayoutKind.Sequential)]
    private struct Rect
    {
        public int Left;
        public int Top;
        public int Right;
        public int Bottom;
    }

    [DllImport("user32.dll", EntryPoint = "EnumDisplayMonitors", ExactSpelling = true, SetLastError = true)]
    [return: MarshalAs(UnmanagedType.Bool)]
    private static extern bool EnumDisplayMonitors(IntPtr hdc, IntPtr clip, MonitorEnumProc callback, IntPtr data);

    [DllImport("user32.dll", EntryPoint = "GetMonitorInfoW", CharSet = CharSet.Unicode, ExactSpelling = true, SetLastError = true)]
    [return: MarshalAs(UnmanagedType.Bool)]
    private static extern bool GetMonitorInfo(IntPtr monitor, ref MonitorInfoEx info);

    [DllImport("gdi32.dll", EntryPoint = "CreateDCW", CharSet = CharSet.Unicode, ExactSpelling = true, SetLastError = true)]
    private static extern IntPtr CreateDC(string driver, string device, string? output, IntPtr initData);

    [DllImport("gdi32.dll", ExactSpelling = true, SetLastError = true)]
    [return: MarshalAs(UnmanagedType.Bool)]
    private static extern bool SetDeviceGammaRamp(IntPtr hdc, [In] ushort[] ramp);

    [DllImport("gdi32.dll", ExactSpelling = true, SetLastError = true)]
    [return: MarshalAs(UnmanagedType.Bool)]
    private static extern bool DeleteDC(IntPtr hdc);
}
