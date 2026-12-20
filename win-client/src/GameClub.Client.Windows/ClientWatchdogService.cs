using System.ComponentModel;
using System.Diagnostics;
using System.Runtime.InteropServices;
using System.Runtime.Versioning;
using System.ServiceProcess;
using System.Text;
using GameClub.Client.Infrastructure.Updates;

namespace GameClub.Client.Windows;

[SupportedOSPlatform("windows")]
internal sealed class ClientWatchdogService : ServiceBase
{
    private CancellationTokenSource? _stop;
    private Task? _loop;
    private Task? _updates;
    private Task? _desktopAcl;
    private Task? _restrictionPolicies;
    private readonly WindowsDesktopAclService _desktopAclService;
    private readonly WindowsRestrictionPolicyService _restrictionPolicyService;
    private readonly Func<ClientWatchdogService, CancellationToken, Task>? _updateWorker;
    private readonly SemaphoreSlim _recoveryGate = new(1, 1);
    private volatile bool _paused;
    private readonly Func<uint, CancellationToken, Task>? _beforeFirstLaunch;
    private readonly Func<uint, CancellationToken, Task>? _whileRunning;
    private readonly Action? _onStart;
    private uint? _checkedSession;
    private int _consoleLogon;

    public ClientWatchdogService(Func<ClientWatchdogService, CancellationToken, Task>? updateWorker = null, bool startPaused = false,
        Func<uint, CancellationToken, Task>? beforeFirstLaunch = null,
        Func<uint, CancellationToken, Task>? whileRunning = null, Action? onStart = null)
    {
        _updateWorker = updateWorker;
        _beforeFirstLaunch = beforeFirstLaunch;
        _whileRunning = whileRunning;
        _onStart = onStart;
        _paused = startPaused;
        _desktopAclService = new WindowsDesktopAclService(WriteRecoveryLog);
        _restrictionPolicyService = new WindowsRestrictionPolicyService(WriteRecoveryLog);
        ServiceName = "HubShell.Watchdog";
        CanShutdown = true;
        CanHandleSessionChangeEvent = beforeFirstLaunch is not null;
        AutoLog = true;
    }

    protected override void OnStart(string[] args)
    {
        try
        {
            _onStart?.Invoke();
        }
        catch (Exception error) when (error is not OperationCanceledException)
        {
            WriteRecoveryLog("hubshell_event area=bootstrap stage=service_start result=failed reason=unexpected_error"
                + WindowsDiagnosticFields.Format(error), EventLogEntryType.Warning);
        }
        _checkedSession = null;
        _stop = new CancellationTokenSource();
        _loop = Task.Run(() => WatchAsync(_stop.Token));
        _updates = _updateWorker is null ? Task.CompletedTask : Task.Run(() => _updateWorker(this, _stop.Token));
        _desktopAcl = Task.Run(() => _desktopAclService.RunAsync(_stop.Token));
        _restrictionPolicies = Task.Run(() => _restrictionPolicyService.RunAsync(_stop.Token));
    }

    protected override void OnStop()
    {
        _stop?.Cancel();
        Task.WhenAll(_loop ?? Task.CompletedTask, _updates ?? Task.CompletedTask,
            _desktopAcl ?? Task.CompletedTask, _restrictionPolicies ?? Task.CompletedTask).GetAwaiter().GetResult();
        _stop?.Dispose();
        _stop = null;
        _loop = null;
        _updates = null;
        _desktopAcl = null;
        _restrictionPolicies = null;
    }

    protected override void OnShutdown() => OnStop();

    protected override void OnSessionChange(SessionChangeDescription changeDescription)
    {
        if (changeDescription.Reason == SessionChangeReason.SessionLogon
            && changeDescription.SessionId == ConsoleSessionId)
            Interlocked.Exchange(ref _consoleLogon, 1);
    }

    private async Task WatchAsync(CancellationToken cancellationToken)
    {
        using var timer = new PeriodicTimer(TimeSpan.FromSeconds(2));
        try
        {
            do
            {
                try
                {
                    if (await RestoreGuiAsync(cancellationToken))
                    {
                        // shortcut: one local console user, add WTS session enumeration for RDP deployments.
                        WriteRecoveryLog("hubshell_event area=recovery stage=gui result=recovered reason=client_started",
                            EventLogEntryType.Information);
                        await Task.Delay(TimeSpan.FromSeconds(10), cancellationToken);
                    }
                }
                catch (Win32Exception error) when (error.NativeErrorCode == 1008)
                {
                    // Console session exists before its user token is available at logon.
                }
                catch (Exception error) when (error is not OperationCanceledException)
                {
                    WriteRecoveryLog("hubshell_event area=recovery stage=gui result=failed reason=process_start_failed"
                        + WindowsDiagnosticFields.Format(error), EventLogEntryType.Error);
                    await Task.Delay(TimeSpan.FromSeconds(10), cancellationToken);
                }
            } while (await timer.WaitForNextTickAsync(cancellationToken));
        }
        catch (OperationCanceledException) when (cancellationToken.IsCancellationRequested)
        {
        }
    }

    internal static uint? ConsoleSessionId
    {
        get { var id = WTSGetActiveConsoleSessionId(); return id is 0 or uint.MaxValue ? null : id; }
    }

    internal async Task PauseRecoveryAsync(CancellationToken token)
    {
        await _recoveryGate.WaitAsync(token);
        try { _paused = true; }
        finally { _recoveryGate.Release(); }
    }

    internal async Task ResumeRecoveryAsync(CancellationToken token)
    {
        await _recoveryGate.WaitAsync(token);
        try { _paused = false; }
        finally { _recoveryGate.Release(); }
    }

    private async Task<bool> RestoreGuiAsync(CancellationToken token)
    {
        await _recoveryGate.WaitAsync(token);
        try
        {
            if (_paused) return false;
            var executable = ClientProcessRecovery.ClientExecutable(AppContext.BaseDirectory);
            var sessionId = ConsoleSessionId;
            if (Interlocked.Exchange(ref _consoleLogon, 0) != 0) _checkedSession = null;
            if (_beforeFirstLaunch is not null && sessionId != _checkedSession)
            {
                if (sessionId is { } session && !ClientIsRunning(executable, session))
                {
                    if (!WTSQueryUserToken(session, out var userToken))
                        throw new Win32Exception(Marshal.GetLastWin32Error());
                    CloseHandle(userToken);
                    await _beforeFirstLaunch(session, token);
                }
                _checkedSession = sessionId;
            }
            if (_whileRunning is not null && sessionId is { } runningSession
                && ClientIsRunning(executable, runningSession))
                await _whileRunning(runningSession, token);
            return ClientProcessRecovery.RestoreIfMissing(sessionId,
                session => ClientIsRunning(executable, session),
                session => LaunchInUserSession(executable, session));
        }
        finally { _recoveryGate.Release(); }
    }

    internal async Task StartGuiForUpdateAsync(CancellationToken token)
    {
        await _recoveryGate.WaitAsync(token);
        try
        {
            var id = ConsoleSessionId ?? throw new InvalidOperationException("No interactive console session");
            var executable = ClientProcessRecovery.ClientExecutable(AppContext.BaseDirectory);
            if (!ClientIsRunning(executable, id)) LaunchInUserSession(executable, id);
        }
        finally { _recoveryGate.Release(); }
    }

    internal void WriteUpdateLog(string stage, Exception error) => WriteRecoveryLog(
        $"hubshell_event area=update_runtime stage={stage} result=failed reason=unexpected_error"
        + WindowsDiagnosticFields.Format(error), EventLogEntryType.Warning);

    private void WriteRecoveryLog(string message, EventLogEntryType type)
    {
        try
        {
            EventLog.WriteEntry(message, type);
        }
        catch (Exception error)
        {
            Trace.TraceError("Watchdog Event Log unavailable:" + WindowsDiagnosticFields.Format(error));
        }
    }

    internal static bool ClientIsRunning(string executable, uint sessionId)
    {
        foreach (var process in Process.GetProcessesByName("HubShell"))
        {
            using (process)
            {
                try
                {
                    if (process.SessionId == sessionId
                        && string.Equals(process.MainModule?.FileName, executable, StringComparison.OrdinalIgnoreCase))
                    {
                        return true;
                    }
                }
                catch (InvalidOperationException)
                {
                    // Process exited between enumeration and inspection.
                }
            }
        }
        return false;
    }

    private static void LaunchInUserSession(string executable, uint sessionId) =>
        LaunchInUserSession(executable, sessionId, ClientProcessRecovery.ManagedLaunchArgument, track: false)?.Dispose();

    internal static Process StartUpdateProcess(uint sessionId, string argument = ClientProcessRecovery.ManagedLaunchArgument) =>
        LaunchInUserSession(ClientProcessRecovery.ClientExecutable(AppContext.BaseDirectory), sessionId,
            argument, track: true)!;

    internal static void StartProgressWindow(uint sessionId, Guid operation) =>
        LaunchInUserSession(Path.Combine(AppContext.BaseDirectory, "HubUpdater.exe"), sessionId,
            operation.ToString("N"), track: false)?.Dispose();

    private static Process? LaunchInUserSession(string executable, uint sessionId, string argument, bool track)
    {
        if (!WTSQueryUserToken(sessionId, out var token))
        {
            throw new Win32Exception(Marshal.GetLastWin32Error());
        }
        var environment = IntPtr.Zero;
        try
        {
            if (!CreateEnvironmentBlock(out environment, token, false))
            {
                throw new Win32Exception(Marshal.GetLastWin32Error());
            }
            var startup = new StartupInfo
            {
                Size = Marshal.SizeOf<StartupInfo>(),
                Desktop = @"winsta0\default",
            };
            if (!CreateProcessAsUser(token, executable, new StringBuilder($"\"{executable}\" {argument}"),
                    IntPtr.Zero, IntPtr.Zero, false, 0x00000400, environment,
                    Path.GetDirectoryName(executable) ?? throw new InvalidOperationException("Cannot locate client directory"),
                    ref startup, out var process))
            {
                throw new Win32Exception(Marshal.GetLastWin32Error());
            }
            CloseHandle(process.Thread);
            try
            {
                if (!track) return null;
                var launched = Process.GetProcessById(checked((int)process.ProcessId));
                try
                {
                    _ = launched.Handle;
                    return launched;
                }
                catch
                {
                    launched.Dispose();
                    throw;
                }
            }
            finally { CloseHandle(process.Process); }
        }
        finally
        {
            if (environment != IntPtr.Zero)
            {
                DestroyEnvironmentBlock(environment);
            }
            CloseHandle(token);
        }
    }

    [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]
    private struct StartupInfo
    {
        public int Size;
        public string? Reserved;
        public string? Desktop;
        public string? Title;
        public uint X, Y, XSize, YSize, XCountChars, YCountChars, FillAttribute, Flags;
        public ushort ShowWindow, ReservedSize;
        public IntPtr ReservedData, StandardInput, StandardOutput, StandardError;
    }

    [StructLayout(LayoutKind.Sequential)]
    private struct ProcessInformation
    {
        public IntPtr Process, Thread;
        public uint ProcessId, ThreadId;
    }

    [DllImport("kernel32.dll")]
    private static extern uint WTSGetActiveConsoleSessionId();
    [DllImport("wtsapi32.dll", SetLastError = true)]
    private static extern bool WTSQueryUserToken(uint sessionId, out IntPtr token);
    [DllImport("userenv.dll", SetLastError = true)]
    private static extern bool CreateEnvironmentBlock(out IntPtr environment, IntPtr token, bool inherit);
    [DllImport("userenv.dll")]
    private static extern bool DestroyEnvironmentBlock(IntPtr environment);
    [DllImport("kernel32.dll")]
    private static extern bool CloseHandle(IntPtr handle);
    [DllImport("advapi32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    private static extern bool CreateProcessAsUser(IntPtr token, string application, StringBuilder commandLine,
        IntPtr processAttributes, IntPtr threadAttributes, bool inheritHandles, uint flags, IntPtr environment,
        string currentDirectory, ref StartupInfo startup, out ProcessInformation process);
}
