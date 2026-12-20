using System.ComponentModel;
using System.Diagnostics;
using System.IO.Pipes;
using System.Runtime.InteropServices;
using System.Runtime.Versioning;
using System.Security.AccessControl;
using System.Security.Principal;
using System.Text.Json;
using Microsoft.Win32;
using Microsoft.Win32.SafeHandles;

namespace GameClub.Client.Windows;

// Runs under LocalSystem in HubShell.Watchdog: writes allowlisted policy values into the console user's hive.
[SupportedOSPlatform("windows")]
internal sealed class WindowsRestrictionPolicyService
{
    private const uint TokenQuery = 0x0008;
    private static readonly SecurityIdentifier SystemSid = new(WellKnownSidType.LocalSystemSid, null);
    private static readonly SecurityIdentifier AdminSid = new(WellKnownSidType.BuiltinAdministratorsSid, null);
    private static readonly SecurityIdentifier UsersSid = new(WellKnownSidType.AuthenticatedUserSid, null);
    private static readonly Guid LocalAppDataFolder = new("F1B32785-6FBA-4FCF-9D55-7B8E7F157091");

    private readonly Action<string, EventLogEntryType> _log;
    private string? _lastFailure;
    private string? _lastClientCheckFailure;
    private string? _lastPipeDiagnostic;

    internal WindowsRestrictionPolicyService(Action<string, EventLogEntryType> log)
    {
        _log = log;
    }

    internal async Task RunAsync(CancellationToken token)
    {
        try
        {
            await RunPipeAsync(token);
        }
        catch (OperationCanceledException) when (token.IsCancellationRequested) { }
    }

    private async Task RunPipeAsync(CancellationToken token)
    {
        var security = new PipeSecurity();
        security.AddAccessRule(new PipeAccessRule(SystemSid, PipeAccessRights.FullControl, AccessControlType.Allow));
        security.AddAccessRule(new PipeAccessRule(AdminSid, PipeAccessRights.FullControl, AccessControlType.Allow));
        security.AddAccessRule(new PipeAccessRule(UsersSid, PipeAccessRights.ReadWrite, AccessControlType.Allow));
        while (!token.IsCancellationRequested)
        {
            try
            {
                await using var pipe = NamedPipeServerStreamAcl.Create(WindowsRestrictionPolicyProtocol.PipeName,
                    PipeDirection.InOut, 1, PipeTransmissionMode.Byte, PipeOptions.Asynchronous,
                    WindowsRestrictionPolicyProtocol.MaxLineLength, WindowsRestrictionPolicyProtocol.MaxLineLength, security);
                await pipe.WaitForConnectionAsync(token);
                try
                {
                    await HandleConnectionAsync(pipe, token);
                }
                catch (Exception error) when (!(error is OperationCanceledException && token.IsCancellationRequested))
                {
                    LogPipeFailure("connection", error);
                }
            }
            catch (OperationCanceledException) when (token.IsCancellationRequested)
            {
                break;
            }
            catch (Exception error)
            {
                LogPipeFailure("create", error);
                try
                {
                    await Task.Delay(TimeSpan.FromSeconds(1), token);
                }
                catch (OperationCanceledException) when (token.IsCancellationRequested)
                {
                    break;
                }
            }
        }
    }

    private async Task HandleConnectionAsync(NamedPipeServerStream pipe, CancellationToken token)
    {
        using var timeout = CancellationTokenSource.CreateLinkedTokenSource(token);
        timeout.CancelAfter(TimeSpan.FromSeconds(10));
        var line = await WindowsRestrictionPolicyProtocol.ReadLineAsync(pipe, timeout.Token);
        if (string.IsNullOrEmpty(line))
        {
            LogConnectionIssue("empty_request");
            return;
        }
        if (!TrustedClient(pipe, out var userSid, out var session))
            return;
        PolicyWriteResult result;
        if (!WindowsRestrictionPolicyProtocol.TryParseRequest(line, out var request))
            result = new(WindowsRestrictionPolicyProtocol.Version, false, "invalid_request", 0, 0);
        else
            result = Handle(request, userSid, session);
        using var writer = new StreamWriter(pipe, new System.Text.UTF8Encoding(false),
            WindowsRestrictionPolicyProtocol.MaxLineLength, leaveOpen: true);
        await writer.WriteLineAsync(JsonSerializer.Serialize(result, WindowsRestrictionPolicyProtocol.Json).AsMemory(),
            timeout.Token);
        await writer.FlushAsync(timeout.Token);
    }

    private bool TrustedClient(NamedPipeServerStream pipe, out SecurityIdentifier userSid, out uint session)
    {
        userSid = null!;
        session = 0;
        try
        {
            if (ClientWatchdogService.ConsoleSessionId is not { } consoleSession)
                return ClientCheckFailed("no_console_session");
            session = consoleSession;
            if (!GetNamedPipeClientProcessId(pipe.SafePipeHandle, out var processId) || processId == 0)
                return ClientCheckFailed("client_pid_unavailable");
            SecurityIdentifier? client;
            using (var process = Process.GetProcessById(checked((int)processId)))
            {
                if (process.SessionId != session)
                    return ClientCheckFailed("session_mismatch");
                if (!string.Equals(process.MainModule?.FileName,
                        Path.Combine(AppContext.BaseDirectory, "HubShell.exe"), StringComparison.OrdinalIgnoreCase))
                    return ClientCheckFailed("image_mismatch");
                if (!OpenProcessToken(process.Handle, TokenQuery, out var raw))
                    return ClientCheckFailed("process_user_unavailable");
                using var token = new SafeAccessTokenHandle(raw);
                using var identity = new WindowsIdentity(token.DangerousGetHandle());
                client = identity.User;
            }
            if (client is null)
                return ClientCheckFailed("process_user_unavailable");
            if (ConsoleUserSid(session) is not { } expected)
                return ClientCheckFailed("console_user_unavailable");
            if (!Equals(client, expected))
                return ClientCheckFailed("user_mismatch");
            userSid = expected;
            _lastClientCheckFailure = null;
            return true;
        }
        catch (OperationCanceledException)
        {
            throw;
        }
        catch (Exception error)
        {
            return ClientCheckFailed("process_error", error);
        }
    }

    private bool ClientCheckFailed(string reason, Exception? error = null)
    {
        var line = $"Restriction policies: client check failed reason={reason}";
        if (error is not null)
        {
            line += $" type={error.GetType().Name}";
            if (error is Win32Exception windows)
                line += FormattableString.Invariant($" win32={windows.NativeErrorCode}");
        }
        if (line != _lastClientCheckFailure)
        {
            _lastClientCheckFailure = line;
            _log(line, EventLogEntryType.Warning);
        }
        return false;
    }

    private void LogConnectionIssue(string reason)
    {
        var line = $"Restriction policies: connection outcome=rejected reason={reason}";
        if (line == _lastPipeDiagnostic)
            return;
        _lastPipeDiagnostic = line;
        _log(line, EventLogEntryType.Warning);
    }

    private void LogPipeFailure(string stage, Exception error)
    {
        var reason = error is OperationCanceledException ? "timeout" : "operation_failed";
        var line = $"Restriction policies: pipe stage={stage} outcome=failed reason={reason} type={error.GetType().Name}";
        if (error is Win32Exception windows)
            line += FormattableString.Invariant($" win32={windows.NativeErrorCode}");
        if (line == _lastPipeDiagnostic)
            return;
        _lastPipeDiagnostic = line;
        _log(line, EventLogEntryType.Error);
    }

    private void LogFailure(PolicyWriteRequest request, PolicyWriteResult result)
    {
        var line = FormattableString.Invariant(
            $"Restriction policies: operation={request.Name} outcome=failed reason={result.Reason} hresult={result.HResult} win32={result.Win32}");
        if (line == _lastFailure)
            return;
        _lastFailure = line;
        _log(line, EventLogEntryType.Error);
    }

    private static SecurityIdentifier? ConsoleUserSid(uint session)
    {
        if (!WTSQueryUserToken(session, out var raw))
            return null;
        using var token = new SafeAccessTokenHandle(raw);
        using var identity = new WindowsIdentity(token.DangerousGetHandle());
        return identity.User;
    }

    private static string LocalAppDataPath(uint session)
    {
        if (!WTSQueryUserToken(session, out var raw))
            throw new Win32Exception(Marshal.GetLastWin32Error());
        using var token = new SafeAccessTokenHandle(raw);
        var folder = LocalAppDataFolder;
        var result = SHGetKnownFolderPath(ref folder, 0, token.DangerousGetHandle(), out var buffer);
        if (result < 0)
            throw new IOException("LocalAppData path is unavailable", Marshal.GetExceptionForHR(result));
        try
        {
            return Marshal.PtrToStringUni(buffer) ?? throw new IOException("LocalAppData path is unavailable");
        }
        finally { Marshal.FreeCoTaskMem(buffer); }
    }

    private PolicyWriteResult Handle(PolicyWriteRequest request, SecurityIdentifier userSid, uint session)
    {
        try
        {
            string? profileRoot = null;
            if (request.Kind == "string")
            {
                if (request.Key != WindowsRestrictionPolicyProtocol.ChromePolicyKey
                    || request.Name != WindowsRestrictionPolicyProtocol.UserDataDir)
                    return Invalid();
                profileRoot = Path.Combine(LocalAppDataPath(session), "HubShell", "chrome-profiles");
            }
            if (!WindowsRestrictionPolicyProtocol.IsAllowedRequest(request, profileRoot))
                return Invalid();
            if (request.Kind is null)
            {
                DeletePolicy(userSid, request);
                return Success();
            }
            if (!MatchesMachinePolicy(request))
                return new PolicyWriteResult(WindowsRestrictionPolicyProtocol.Version, false, "policy_conflict", 0, 0);
            WritePolicy(userSid, request);
            return Success();
        }
        catch (Exception error) when (error is not OperationCanceledException)
        {
            var result = Failure(error);
            LogFailure(request, result);
            return result;
        }
    }

    private static PolicyWriteResult Success() =>
        new(WindowsRestrictionPolicyProtocol.Version, true, null, 0, 0);

    private static PolicyWriteResult Invalid() =>
        new(WindowsRestrictionPolicyProtocol.Version, false, "invalid_request", 0, 0);

    private static PolicyWriteResult Failure(Exception error) => error switch
    {
        UnauthorizedAccessException or System.Security.SecurityException =>
            new(WindowsRestrictionPolicyProtocol.Version, false, "access_denied", error.HResult, 5),
        Win32Exception windows =>
            new(WindowsRestrictionPolicyProtocol.Version, false, "windows_error", error.HResult, windows.NativeErrorCode),
        _ => new(WindowsRestrictionPolicyProtocol.Version, false, "operation_failed", error.HResult, 0),
    };

    private static bool MatchesMachinePolicy(PolicyWriteRequest request)
    {
        using var machine = Registry.LocalMachine.OpenSubKey(request.Key);
        if (machine is null)
            return true;
        var existing = machine.GetValue(request.Name, null, RegistryValueOptions.DoNotExpandEnvironmentNames);
        if (existing is null)
            return true;
        return request.Kind switch
        {
            "dword" => request.Dword is { } dword && machine.GetValueKind(request.Name) == RegistryValueKind.DWord
                && existing is int value && value == dword,
            "string" => machine.GetValueKind(request.Name) is RegistryValueKind.String or RegistryValueKind.ExpandString
                && existing is string value && string.Equals(value, request.Text, StringComparison.OrdinalIgnoreCase),
            _ => false,
        };
    }

    private static void WritePolicy(SecurityIdentifier userSid, PolicyWriteRequest request)
    {
        using var hive = Registry.Users.OpenSubKey(userSid.Value, writable: true)
            ?? throw new InvalidOperationException("Console user registry hive is unavailable");
        using var key = hive.CreateSubKey(request.Key)
            ?? throw new InvalidOperationException("Policy registry key is unavailable");
        if (request.Kind == "dword")
            key.SetValue(request.Name, request.Dword!.Value, RegistryValueKind.DWord);
        else
            key.SetValue(request.Name, request.Text!, RegistryValueKind.String);
        key.Flush();
    }

    private static void DeletePolicy(SecurityIdentifier userSid, PolicyWriteRequest request)
    {
        using var hive = Registry.Users.OpenSubKey(userSid.Value, writable: true);
        if (hive is null)
            return;
        using var key = hive.OpenSubKey(request.Key, writable: true);
        if (key is null)
            return;
        key.DeleteValue(request.Name, throwOnMissingValue: false);
        key.Flush();
    }

    [DllImport("kernel32.dll", SetLastError = true)]
    [return: MarshalAs(UnmanagedType.Bool)]
    private static extern bool GetNamedPipeClientProcessId(SafePipeHandle pipe, out uint processId);

    [DllImport("advapi32.dll", SetLastError = true)]
    [return: MarshalAs(UnmanagedType.Bool)]
    private static extern bool OpenProcessToken(IntPtr processHandle, uint desiredAccess, out IntPtr tokenHandle);

    [DllImport("wtsapi32.dll", SetLastError = true)]
    [return: MarshalAs(UnmanagedType.Bool)]
    private static extern bool WTSQueryUserToken(uint sessionId, out IntPtr token);

    [DllImport("shell32.dll")]
    private static extern int SHGetKnownFolderPath(ref Guid folderId, uint flags, IntPtr token,
        out IntPtr path);
}
