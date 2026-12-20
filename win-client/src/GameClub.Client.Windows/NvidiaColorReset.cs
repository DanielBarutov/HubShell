using System.Runtime.InteropServices;
using System.Runtime.Versioning;
using System.Text;
using GameClub.Client.Application;

namespace GameClub.Client.Windows;

[SupportedOSPlatform("windows8.0")]
internal static class NvidiaColorReset
{
    private const int ChannelLength = 256;
    private const int RampLength = ChannelLength * 3;
    private const int GammaCorrectionLength = 1024;
    private const int GammaCorrectionValues = GammaCorrectionLength * 3;
    private const int GammaAttempts = 3;
    private const int GammaRetryDelayMs = 30;
    internal const int GammaRampTolerance = 256;
    private const uint NvDvcInfoExVersion = 0x10014;
    private const uint NvHueInfoVersion = 0x1000C;
    private const uint NvGpuDisplayIdsVersion = 0x30010;
    private const uint NvGammaCorrectionExVersion = 0x13008;
    private const int NeutralDigitalVibrance = 50;
    private const int NeutralHue = 0;

    private const uint NvApiInitializeId = 0x0150E828;
    private const uint NvApiUnloadId = 0xD22BDD7E;
    private const uint NvApiEnumDisplayId = 0x9ABDD40D;
    private const uint NvApiGetAssociatedOutputId = 0xD995937E;
    private const uint NvApiGetDvcInfoExId = 0x0E45002D;
    private const uint NvApiSetDvcLevelExId = 0x4A82C2B1;
    private const uint NvApiSetDvcLevelId = 0x172409B4;
    private const uint NvApiGetHueInfoId = 0x95B64341;
    private const uint NvApiSetHueAngleId = 0xF5A0F22C;
    private const uint NvApiEnumPhysicalGpusId = 0xE5AC921F;
    private const uint NvApiGpuGetConnectedDisplayIdsId = 0x0078DBA2;
    private const uint NvApiDispSetTargetGammaCorrectionId = 0x7082A053;
    private const uint NvApiGetErrorMessageId = 0x6C2D048C;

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

    internal static NvHueInfo CreateHueInfo() => new() { Version = NvHueInfoVersion };

    internal static NvGpuDisplayIds CreateGpuDisplayIds() => new() { Version = NvGpuDisplayIdsVersion };

    internal static NvGammaCorrectionEx CreateNeutralGammaCorrection()
    {
        var values = new float[GammaCorrectionValues];
        for (var index = 0; index < GammaCorrectionLength; index++)
        {
            var value = index / 1023f;
            values[3 * index] = value;
            values[3 * index + 1] = value;
            values[3 * index + 2] = value;
        }
        return new NvGammaCorrectionEx
        {
            Version = NvGammaCorrectionExVersion,
            GammaRampEx = values,
            Unknown = 1,
        };
    }

    internal static int MaxRampDelta(ushort[] expected, ushort[] actual)
    {
        if (expected.Length != actual.Length)
            return int.MaxValue;

        var max = 0;
        for (var i = 0; i < expected.Length; i++)
        {
            var delta = Math.Abs(actual[i] - expected[i]);
            if (delta > max) max = delta;
        }
        return max;
    }

    [StructLayout(LayoutKind.Sequential)]
    internal struct NvDisplayDvcInfoEx
    {
        public uint Version;
        public int CurrentLevel;
        public int MinLevel;
        public int MaxLevel;
        public int DefaultLevel;
    }

    [StructLayout(LayoutKind.Sequential)]
    internal struct NvHueInfo
    {
        public uint Version;
        public int CurrentHueAngle;
        public int DefaultHueAngle;
    }

    [StructLayout(LayoutKind.Sequential)]
    internal struct NvGpuDisplayIds
    {
        public uint Version;
        public int ConnectorType;
        public uint DisplayId;
        public uint Flags;
    }

    [StructLayout(LayoutKind.Sequential)]
    internal struct NvGammaCorrectionEx
    {
        public uint Version;
        [MarshalAs(UnmanagedType.ByValArray, SizeConst = 3072)]
        public float[] GammaRampEx;
        public uint Unknown;
    }

    public static void Reset()
    {
        Log("begin");
        var gammaOk = 0;
        var gammaFailed = 0;
        var (nvapi, nvDisplays, dvcOk, hueOk, targetOk, targetFailed) = ("absent", 0, 0, 0, 0, 0);
        try
        {
            (gammaOk, gammaFailed) = ResetGamma();
        }
        catch (Exception error)
        {
            LogException("gdi", error);
        }
        try
        {
            (nvapi, nvDisplays, dvcOk, hueOk, targetOk, targetFailed) = ResetNvidia();
        }
        catch (Exception error)
        {
            LogException("nvapi", error);
            nvapi = $"error={error.GetType().Name}";
        }

        Log($"end gamma_ok={gammaOk} gamma_failed={gammaFailed} nvapi={nvapi} " +
            $"nv_displays={nvDisplays} dvc_ok={dvcOk} hue_ok={hueOk} " +
            $"target_gamma_ok={targetOk} target_gamma_failed={targetFailed}");
    }

    private static void Log(string message) => ClientLog.Info("startup", $"color_reset {message}");

    private static void LogException(string area, Exception error) =>
        Log($"exception area={area} type={error.GetType().Name} hresult=0x{error.HResult:X8}");

    private static (int Ok, int Failed) ResetGamma()
    {
        var ramp = CreateNeutralRamp();
        var ok = 0;
        var failed = 0;
        var monitors = 0;
        Log("gdi begin");

        bool Apply(IntPtr monitor, IntPtr hdc, IntPtr rect, IntPtr data)
        {
            monitors++;
            var index = monitors;
            string? device = null;
            try
            {
                var info = new MonitorInfoEx { Size = Marshal.SizeOf<MonitorInfoEx>(), Device = string.Empty };
                var gotInfo = GetMonitorInfo(monitor, ref info);
                var infoErr = gotInfo ? 0 : Marshal.GetLastWin32Error();
                device = info.Device;
                Log($"gdi monitor={index} get_info={gotInfo} get_info_err={infoErr} device={device}");
                if (!gotInfo || string.IsNullOrWhiteSpace(device))
                {
                    failed++;
                    return true;
                }

                var dc = CreateDC("DISPLAY", device, null, IntPtr.Zero);
                var createErr = dc == IntPtr.Zero ? Marshal.GetLastWin32Error() : 0;
                Log($"gdi monitor={index} create_dc={dc != IntPtr.Zero} create_err={createErr}");
                if (dc == IntPtr.Zero)
                {
                    failed++;
                    return true;
                }

                try
                {
                    var applied = false;
                    for (var attempt = 1; attempt <= GammaAttempts; attempt++)
                    {
                        var set = SetDeviceGammaRamp(dc, ramp);
                        var setErr = set ? 0 : Marshal.GetLastWin32Error();
                        var actual = new ushort[RampLength];
                        var got = GetDeviceGammaRamp(dc, actual);
                        var getErr = got ? 0 : Marshal.GetLastWin32Error();
                        var maxDelta = got ? MaxRampDelta(ramp, actual) : -1;
                        var matched = got && maxDelta <= GammaRampTolerance;
                        Log($"gdi monitor={index} attempt={attempt} set={set} set_err={setErr} " +
                            $"get={got} get_err={getErr} max_delta={maxDelta} matched={matched}");
                        if (matched)
                        {
                            applied = true;
                            break;
                        }
                        if (attempt < GammaAttempts) Thread.Sleep(GammaRetryDelayMs);
                    }

                    if (applied) ok++;
                    else failed++;
                }
                finally
                {
                    var deleted = DeleteDC(dc);
                    var deleteErr = deleted ? 0 : Marshal.GetLastWin32Error();
                    Log($"gdi monitor={index} delete_dc={deleted} delete_err={deleteErr}");
                }
            }
            catch (Exception error)
            {
                LogException($"gdi monitor={index} device={device}", error);
                failed++;
            }
            return true;
        }

        MonitorEnumProc callback = Apply;
        var enumResult = EnumDisplayMonitors(IntPtr.Zero, IntPtr.Zero, callback, IntPtr.Zero);
        var enumErr = enumResult ? 0 : Marshal.GetLastWin32Error();
        GC.KeepAlive(callback);
        Log($"gdi enum_monitors={enumResult} enum_err={enumErr} count={monitors} ok={ok} failed={failed}");
        return (ok, failed);
    }

    private static (string Status, int Displays, int DvcOk, int HueOk, int TargetGammaOk, int TargetGammaFailed)
        ResetNvidia()
    {
        Log("nvapi begin");
        if (!NativeLibrary.TryLoad("nvapi64.dll", out var library))
        {
            Log("nvapi load=absent");
            return ("absent", 0, 0, 0, 0, 0);
        }

        List<Delegate>? keepAlive = null;
        try
        {
            Log("nvapi load=ok");
            if (!NativeLibrary.TryGetExport(library, "nvapi_QueryInterface", out var queryPointer))
            {
                Log("nvapi export=nvapi_QueryInterface found=False");
                return ("no_query", 0, 0, 0, 0, 0);
            }
            Log("nvapi export=nvapi_QueryInterface found=True");
            var query = Marshal.GetDelegateForFunctionPointer<QueryInterface>(queryPointer);
            keepAlive = new List<Delegate> { query };

            IntPtr Resolve(uint id, string name)
            {
                var pointer = query(id);
                Log($"nvapi ptr={name} found={pointer != IntPtr.Zero}");
                return pointer;
            }

            T? DelegateFor<T>(IntPtr pointer) where T : Delegate
            {
                if (pointer == IntPtr.Zero) return null;
                var value = Marshal.GetDelegateForFunctionPointer<T>(pointer);
                keepAlive.Add(value);
                return value;
            }

            var initialize = DelegateFor<InitializeNvApi>(Resolve(NvApiInitializeId, "init"));
            var unload = DelegateFor<UnloadNvApi>(Resolve(NvApiUnloadId, "unload"));
            var enumDisplay = DelegateFor<EnumNvidiaDisplay>(Resolve(NvApiEnumDisplayId, "enum_display"));
            var getDvc = DelegateFor<GetDvcInfoEx>(Resolve(NvApiGetDvcInfoExId, "get_dvc"));
            var setDvc = DelegateFor<SetDvcLevelEx>(Resolve(NvApiSetDvcLevelExId, "set_dvc"));
            var setDvcLegacy = DelegateFor<SetDvcLevel>(Resolve(NvApiSetDvcLevelId, "set_dvc_legacy"));
            var getHue = DelegateFor<GetHueInfo>(Resolve(NvApiGetHueInfoId, "get_hue"));
            var setHue = DelegateFor<SetHueAngle>(Resolve(NvApiSetHueAngleId, "set_hue"));
            var getOutputId = DelegateFor<GetAssociatedDisplayOutputId>(
                Resolve(NvApiGetAssociatedOutputId, "get_output_id"));
            var enumPhysicalGpus = DelegateFor<EnumPhysicalGpus>(
                Resolve(NvApiEnumPhysicalGpusId, "enum_physical_gpus"));
            var getConnectedDisplayIds = DelegateFor<GpuGetConnectedDisplayIds>(
                Resolve(NvApiGpuGetConnectedDisplayIdsId, "get_connected_display_ids"));
            var setTargetGamma = DelegateFor<DispSetTargetGammaCorrection>(
                Resolve(NvApiDispSetTargetGammaCorrectionId, "set_target_gamma"));
            var getErrorMessage = DelegateFor<GetErrorMessage>(
                Resolve(NvApiGetErrorMessageId, "get_error_message"));

            string Describe(int status)
            {
                if (status == 0) return "0";
                var hex = $"0x{status:X8}";
                if (getErrorMessage is null) return hex;
                try
                {
                    var buffer = new byte[64];
                    if (getErrorMessage(status, buffer) != 0) return hex;
                    var length = Array.IndexOf(buffer, (byte)0);
                    if (length < 0) length = buffer.Length;
                    var chars = new char[length];
                    for (var i = 0; i < length; i++)
                    {
                        var value = buffer[i];
                        chars[i] = value >= 0x20 && value <= 0x7E ? (char)value : ' ';
                    }
                    var text = new string(chars).Trim().Replace(' ', '_');
                    if (text.Length > 80) text = text[..80];
                    return text.Length == 0 ? hex : $"{hex}:{text}";
                }
                catch (Exception error)
                {
                    LogException("nvapi get_error_message", error);
                    return hex;
                }
            }

            if (initialize is null)
            {
                Log("nvapi init status=missing");
                return ("no_init", 0, 0, 0, 0, 0);
            }
            var initStatus = initialize();
            Log($"nvapi init status={Describe(initStatus)}");
            if (initStatus != 0)
                return ("init_failed", 0, 0, 0, 0, 0);

            var displays = 0;
            var dvcOk = 0;
            var hueOk = 0;
            var targetOk = 0;
            var targetFailed = 0;
            try
            {
                if (enumDisplay is not null)
                {
                    for (var index = 0; index < 64; index++)
                    {
                        var enumStatus = enumDisplay(index, out var display);
                        Log($"nvapi display={index} enum_status={Describe(enumStatus)} " +
                            $"handle_nonzero={display != IntPtr.Zero}");
                        if (enumStatus != 0 || display == IntPtr.Zero) break;
                        displays++;
                        try
                        {
                            uint outputId = 0;
                            if (getOutputId is not null)
                            {
                                var outputStatus = getOutputId(display, out var associated);
                                Log($"nvapi display={index} output_status={Describe(outputStatus)} " +
                                    $"output_id={associated}");
                                if (outputStatus == 0) outputId = associated;
                            }
                            else
                            {
                                Log($"nvapi display={index} output_status=unavailable output_id={outputId}");
                            }

                            if (getDvc is not null)
                            {
                                var before = CreateNeutralDvcInfo();
                                var beforeStatus = getDvc(display, outputId, ref before);
                                Log($"nvapi display={index} dvc_before status={Describe(beforeStatus)} " +
                                    $"current={before.CurrentLevel} min={before.MinLevel} max={before.MaxLevel} " +
                                    $"default={before.DefaultLevel}");
                            }
                            else
                            {
                                Log($"nvapi display={index} dvc_before status=unavailable");
                            }

                            var info = CreateNeutralDvcInfo();
                            info.Version = NvDvcInfoExVersion;
                            info.CurrentLevel = NeutralDigitalVibrance;
                            var dvcSet = false;
                            if (setDvc is not null)
                            {
                                var setStatus = setDvc(display, outputId, ref info);
                                Log($"nvapi display={index} dvc_ex output={outputId} " +
                                    $"status={Describe(setStatus)} level={NeutralDigitalVibrance}");
                                if (setStatus == 0) dvcSet = true;
                            }
                            if (!dvcSet && setDvcLegacy is not null)
                            {
                                var legacyStatus = setDvcLegacy(display, outputId, NeutralDigitalVibrance);
                                Log($"nvapi display={index} dvc_legacy output={outputId} " +
                                    $"status={Describe(legacyStatus)} level={NeutralDigitalVibrance}");
                                if (legacyStatus == 0) dvcSet = true;
                            }
                            if (dvcSet) dvcOk++;
                            if (getDvc is not null)
                            {
                                var after = CreateNeutralDvcInfo();
                                var afterStatus = getDvc(display, outputId, ref after);
                                Log($"nvapi display={index} dvc_after status={Describe(afterStatus)} " +
                                    $"current={after.CurrentLevel} min={after.MinLevel} max={after.MaxLevel} " +
                                    $"default={after.DefaultLevel}");
                            }

                            if (getHue is not null)
                            {
                                var hueInfo = CreateHueInfo();
                                var hueStatus = getHue(display, outputId, ref hueInfo);
                                Log($"nvapi display={index} hue_before status={Describe(hueStatus)} " +
                                    $"current={hueInfo.CurrentHueAngle} default={hueInfo.DefaultHueAngle}");
                            }
                            else
                            {
                                Log($"nvapi display={index} hue_before status=unavailable");
                            }
                            if (setHue is not null)
                            {
                                var hueSetStatus = setHue(display, outputId, NeutralHue);
                                Log($"nvapi display={index} hue_set output={outputId} " +
                                    $"status={Describe(hueSetStatus)} level={NeutralHue}");
                                if (hueSetStatus == 0) hueOk++;
                            }
                        }
                        catch (Exception error)
                        {
                            LogException($"nvapi display={index}", error);
                        }
                    }
                }
                else
                {
                    Log("nvapi displays skipped reason=no_enum");
                }

                if (enumPhysicalGpus is not null && getConnectedDisplayIds is not null && setTargetGamma is not null)
                {
                    var gpuHandles = new IntPtr[64];
                    var gpuCount = 0u;
                    var gpuStatus = enumPhysicalGpus(gpuHandles, out gpuCount);
                    Log($"nvapi gpus enum_status={Describe(gpuStatus)} count={gpuCount}");
                    if (gpuStatus == 0)
                    {
                        var gamma = CreateNeutralGammaCorrection();
                        var gpuLimit = (int)Math.Min(gpuCount, (uint)gpuHandles.Length);
                        for (var gpuIndex = 0; gpuIndex < gpuLimit; gpuIndex++)
                        {
                            var gpu = gpuHandles[gpuIndex];
                            Log($"nvapi gpu={gpuIndex} handle_nonzero={gpu != IntPtr.Zero}");
                            if (gpu == IntPtr.Zero) continue;
                            try
                            {
                                uint count = 0;
                                var countStatus = getConnectedDisplayIds(gpu, IntPtr.Zero, ref count, 0);
                                Log($"nvapi gpu={gpuIndex} display_ids_count_status={Describe(countStatus)} " +
                                    $"count={count}");
                                if (countStatus != 0 || count == 0) continue;
                                var limit = Math.Min(count, 64u);
                                if (limit != count)
                                    Log($"nvapi gpu={gpuIndex} display_ids_clamped={limit}");
                                var structSize = Marshal.SizeOf<NvGpuDisplayIds>();
                                var buffer = Marshal.AllocHGlobal(checked((int)limit * structSize));
                                try
                                {
                                    for (var i = 0; i < (int)limit; i++)
                                    {
                                        Marshal.StructureToPtr(CreateGpuDisplayIds(),
                                            IntPtr.Add(buffer, i * structSize), false);
                                    }
                                    var requested = limit;
                                    var idsStatus = getConnectedDisplayIds(gpu, buffer, ref requested, 0);
                                    Log($"nvapi gpu={gpuIndex} display_ids_status={Describe(idsStatus)} " +
                                        $"count={requested}");
                                    if (idsStatus != 0) continue;
                                    var readCount = Math.Min(limit, requested);
                                    for (var i = 0; i < (int)readCount; i++)
                                    {
                                        var ids = Marshal.PtrToStructure<NvGpuDisplayIds>(
                                            IntPtr.Add(buffer, i * structSize));
                                        var gammaStatus = setTargetGamma(ids.DisplayId, ref gamma);
                                        Log($"nvapi gpu={gpuIndex} display_id={ids.DisplayId} " +
                                            $"target_gamma_status={Describe(gammaStatus)}");
                                        if (gammaStatus == 0) targetOk++;
                                        else targetFailed++;
                                    }
                                }
                                finally
                                {
                                    Marshal.FreeHGlobal(buffer);
                                }
                            }
                            catch (Exception error)
                            {
                                LogException($"nvapi gpu={gpuIndex}", error);
                            }
                        }
                    }
                }
                else
                {
                    Log("nvapi target_gamma skipped reason=missing_ptr");
                }
            }
            finally
            {
                if (unload is not null)
                {
                    var unloadStatus = unload();
                    Log($"nvapi unload status={Describe(unloadStatus)}");
                }
            }

            return ("ok", displays, dvcOk, hueOk, targetOk, targetFailed);
        }
        finally
        {
            GC.KeepAlive(keepAlive);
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
    private delegate int GetAssociatedDisplayOutputId(IntPtr display, out uint outputId);

    [UnmanagedFunctionPointer(CallingConvention.Cdecl)]
    private delegate int GetDvcInfoEx(IntPtr display, uint outputId, ref NvDisplayDvcInfoEx info);

    [UnmanagedFunctionPointer(CallingConvention.Cdecl)]
    private delegate int SetDvcLevelEx(IntPtr display, uint outputId, ref NvDisplayDvcInfoEx info);

    [UnmanagedFunctionPointer(CallingConvention.Cdecl)]
    private delegate int SetDvcLevel(IntPtr display, uint outputId, int level);

    [UnmanagedFunctionPointer(CallingConvention.Cdecl)]
    private delegate int GetHueInfo(IntPtr display, uint outputId, ref NvHueInfo info);

    [UnmanagedFunctionPointer(CallingConvention.Cdecl)]
    private delegate int SetHueAngle(IntPtr display, uint outputId, int level);

    [UnmanagedFunctionPointer(CallingConvention.Cdecl)]
    private delegate int EnumPhysicalGpus([Out] IntPtr[] handles, out uint count);

    [UnmanagedFunctionPointer(CallingConvention.Cdecl)]
    private delegate int GpuGetConnectedDisplayIds(IntPtr gpu, IntPtr displayIds, ref uint count, uint flags);

    [UnmanagedFunctionPointer(CallingConvention.Cdecl)]
    private delegate int DispSetTargetGammaCorrection(uint displayId, ref NvGammaCorrectionEx gamma);

    [UnmanagedFunctionPointer(CallingConvention.Cdecl)]
    private delegate int GetErrorMessage(int status, [Out] byte[] description);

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
    private static extern bool GetDeviceGammaRamp(IntPtr hdc, [Out] ushort[] ramp);

    [DllImport("gdi32.dll", ExactSpelling = true, SetLastError = true)]
    [return: MarshalAs(UnmanagedType.Bool)]
    private static extern bool DeleteDC(IntPtr hdc);
}
