using System.ComponentModel;
using System.Diagnostics;
using System.IO.Pipes;
using System.Runtime.InteropServices;
using System.Runtime.Versioning;
using System.Security.AccessControl;
using System.Security.Cryptography;
using System.Security.Principal;
using System.Text.Json;
using Microsoft.Win32.SafeHandles;

namespace GameClub.Client.Windows;

// Runs under LocalSystem in HubShell.Watchdog: owns the desktop ACL, the GUI only sends intent.
[SupportedOSPlatform("windows")]
internal sealed class WindowsDesktopAclService
{
    private const int MaxStateFileSize = 65536;
    private static readonly SecurityIdentifier SystemSid = new(WellKnownSidType.LocalSystemSid, null);
    private static readonly SecurityIdentifier AdminSid = new(WellKnownSidType.BuiltinAdministratorsSid, null);
    private static readonly SecurityIdentifier UsersSid = new(WellKnownSidType.AuthenticatedUserSid, null);
    private static readonly Guid DesktopFolder = new("B4BFCC3A-DB2C-424C-B029-7FE99A87C641");

    private readonly string _directory;
    private readonly string _statePath;
    private readonly Action<string, EventLogEntryType> _log;
    private readonly SemaphoreSlim _gate = new(1, 1);
    private WindowsDesktopAclState? _state;
    private bool _restrictionDirty;
    private string _stage = "desktop_acl";
    private string? _desktopPath;
    private string? _lastFailure;

    internal WindowsDesktopAclService(Action<string, EventLogEntryType> log)
        : this(Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.CommonApplicationData),
            "HubShell"), log)
    {
    }

    internal WindowsDesktopAclService(string directory, Action<string, EventLogEntryType> log)
    {
        _directory = directory;
        _statePath = Path.Combine(directory, "desktop-acl.json");
        _log = log;
    }

    internal async Task RunAsync(CancellationToken token)
    {
        try
        {
            await _gate.WaitAsync(token);
            try { ApplyOnStart(); }
            catch (Exception error) when (error is not OperationCanceledException)
            {
                _restrictionDirty = true;
                LogFailure("startup", error);
            }
            finally { _gate.Release(); }
            await Task.WhenAll(RunPipeAsync(token), RunLoopAsync(token));
        }
        catch (OperationCanceledException) when (token.IsCancellationRequested) { }
        if (token.IsCancellationRequested)
            RestoreOnStop();
    }

    private void ApplyOnStart()
    {
        var state = Load();
        if (state.Desktops.Length == 0)
            return;
        ApplyRestricted(state);
        if (state.LiftUntil is not null)
            Save(state with { LiftUntil = null });
        _lastFailure = null;
        LogAudit("startup", "applied", null);
    }

    private async Task RunLoopAsync(CancellationToken token)
    {
        using var timer = new PeriodicTimer(TimeSpan.FromSeconds(1));
        try
        {
            do
            {
                await _gate.WaitAsync(token);
                try
                {
                    var state = Load();
                    if (_restrictionDirty || WindowsDesktopAclProtocol.ShouldRestoreRestriction(
                            state, DateTimeOffset.UtcNow, ClientIsRunning(), serviceStarting: false))
                    {
                        ApplyRestricted(state);
                        if (state.LiftUntil is not null)
                            Save(state with { LiftUntil = null });
                        _restrictionDirty = false;
                        _lastFailure = null;
                        LogAudit("restore", "applied", null);
                    }
                }
                catch (Exception error) when (error is not OperationCanceledException)
                {
                    _restrictionDirty = true;
                    LogFailure("restore", error);
                }
                finally { _gate.Release(); }
            } while (await timer.WaitForNextTickAsync(token));
        }
        catch (OperationCanceledException) when (token.IsCancellationRequested) { }
    }

    private async Task RunPipeAsync(CancellationToken token)
    {
        var security = new PipeSecurity();
        security.AddAccessRule(new PipeAccessRule(SystemSid, PipeAccessRights.FullControl, AccessControlType.Allow));
        security.AddAccessRule(new PipeAccessRule(AdminSid, PipeAccessRights.FullControl, AccessControlType.Allow));
        security.AddAccessRule(new PipeAccessRule(UsersSid, PipeAccessRights.ReadWrite, AccessControlType.Allow));
        try
        {
            while (!token.IsCancellationRequested)
            {
                await using var pipe = NamedPipeServerStreamAcl.Create(WindowsDesktopAclProtocol.PipeName,
                    PipeDirection.InOut, 1, PipeTransmissionMode.Byte, PipeOptions.Asynchronous,
                    WindowsDesktopAclProtocol.MaxLineLength, WindowsDesktopAclProtocol.MaxLineLength, security);
                await pipe.WaitForConnectionAsync(token);
                try
                {
                    await HandleConnectionAsync(pipe, token);
                }
                catch (Exception error) when (error is IOException or UnauthorizedAccessException
                    or InvalidOperationException or OperationCanceledException)
                {
                    if (token.IsCancellationRequested)
                        break;
                }
            }
        }
        catch (OperationCanceledException) when (token.IsCancellationRequested) { }
    }

    private static bool TrustedClient(NamedPipeServerStream pipe)
    {
        if (ClientWatchdogService.ConsoleSessionId is not { } session)
            return false;
        SecurityIdentifier? client = null;
        try
        {
            pipe.RunAsClient(() =>
            {
                using var identity = WindowsIdentity.GetCurrent();
                client = identity.User;
            });
        }
        catch (Exception error) when (error is IOException or UnauthorizedAccessException or InvalidOperationException)
        {
            return false;
        }
        if (client is null || !GetNamedPipeClientProcessId(pipe.SafePipeHandle, out var processId))
            return false;
        try
        {
            using var process = Process.GetProcessById(checked((int)processId));
            if (process.SessionId != session || !string.Equals(process.MainModule?.FileName,
                    Path.Combine(AppContext.BaseDirectory, "HubShell.exe"), StringComparison.OrdinalIgnoreCase))
                return false;
        }
        catch (Exception error) when (error is ArgumentException or InvalidOperationException or Win32Exception)
        {
            return false;
        }
        return ConsoleUserSid(session) is { } expected && Equals(client, expected);
    }

    private static SecurityIdentifier? ConsoleUserSid(uint session)
    {
        if (!WTSQueryUserToken(session, out var raw))
            return null;
        using var token = new SafeAccessTokenHandle(raw);
        using var identity = new WindowsIdentity(token.DangerousGetHandle());
        return identity.User;
    }

    private async Task HandleConnectionAsync(NamedPipeServerStream pipe, CancellationToken token)
    {
        using var timeout = CancellationTokenSource.CreateLinkedTokenSource(token);
        timeout.CancelAfter(TimeSpan.FromSeconds(10));
        var line = await WindowsDesktopAclProtocol.ReadLineAsync(pipe, timeout.Token);
        if (string.IsNullOrEmpty(line))
            return;
        // ImpersonateNamedPipeClient needs data written by the client, so read before RunAsClient.
        if (!TrustedClient(pipe))
            return;
        if (!WindowsDesktopAclProtocol.TryParseRequest(line, out var request))
            return;
        DesktopAclResult result;
        await _gate.WaitAsync(timeout.Token);
        try { result = Handle(request); }
        finally { _gate.Release(); }
        using var writer = new StreamWriter(pipe, new System.Text.UTF8Encoding(false),
            WindowsDesktopAclProtocol.MaxLineLength, leaveOpen: true);
        await writer.WriteLineAsync(JsonSerializer.Serialize(result, WindowsDesktopAclProtocol.Json).AsMemory(),
            timeout.Token);
        await writer.FlushAsync(timeout.Token);
    }

    private DesktopAclResult Handle(DesktopAclRequest request)
    {
        _stage = "desktop_acl";
        _desktopPath = null;
        var liftUntil = WindowsDesktopAclProtocol.EffectiveLiftUntil(request, DateTimeOffset.UtcNow);
        var operation = !request.ReadOnlyDesktop ? "restore" : liftUntil is not null ? "lift" : "apply";
        try
        {
            var state = Load();
            if (!request.ReadOnlyDesktop)
            {
                RestoreDesktops(state);
                Save(new WindowsDesktopAclState([], null));
                _lastFailure = null;
                LogAudit(operation, "ok", null);
                return Success();
            }
            if (liftUntil is { } until)
            {
                if (state.Desktops.Length > 0)
                {
                    Save(state with { LiftUntil = until });
                    RestoreDesktops(state);
                }
                _lastFailure = null;
                LogAudit(operation, "ok", null);
                return Success();
            }
            if (state.Desktops.Length == 0)
            {
                state = CaptureDesktops();
                if (state.Desktops.Length > 0)
                    Save(state);
            }
            ApplyRestricted(state);
            VerifyReadOnly();
            if (state.LiftUntil is not null)
            {
                state = state with { LiftUntil = null };
                Save(state);
            }
            _lastFailure = null;
            LogAudit(operation, "ok", null);
            return Success();
        }
        catch (Exception error) when (error is not OperationCanceledException)
        {
            LogFailure(operation, error);
            return Failure(error);
        }
    }

    private WindowsDesktopAclState CaptureDesktops()
    {
        var session = ClientWatchdogService.ConsoleSessionId
            ?? throw new Win32Exception(1008, "No interactive console session");
        if (!WTSQueryUserToken(session, out var raw))
            throw new Win32Exception(Marshal.GetLastWin32Error());
        using var token = new SafeAccessTokenHandle(raw);
        using var identity = new WindowsIdentity(token.DangerousGetHandle());
        var user = identity.User ?? throw new Win32Exception(5, "Console user SID is unavailable");
        var entries = new List<DesktopAclEntry>();
        foreach (var (path, stage) in DesktopPaths(token))
        {
            _stage = stage;
            _desktopPath = path;
            EnsureDesktop(path);
            if (WindowsIdentity.RunImpersonated(token, () => WindowsDesktopAclPlatform.DesktopIsReadOnly(path)))
                continue;
            entries.Add(WindowsDesktopAclPlatform.CaptureDesktopAcl(path, user));
        }
        _stage = "desktop_acl";
        _desktopPath = null;
        return new(entries.ToArray(), null);
    }

    private void VerifyReadOnly()
    {
        var session = ClientWatchdogService.ConsoleSessionId
            ?? throw new Win32Exception(1008, "No interactive console session");
        if (!WTSQueryUserToken(session, out var raw))
            throw new Win32Exception(Marshal.GetLastWin32Error());
        using var token = new SafeAccessTokenHandle(raw);
        foreach (var (path, stage) in DesktopPaths(token))
        {
            _stage = stage;
            _desktopPath = path;
            EnsureDesktop(path);
            if (!WindowsIdentity.RunImpersonated(token, () => WindowsDesktopAclPlatform.DesktopIsReadOnly(path)))
                throw new InvalidOperationException("The desktop still permits changes");
        }
        _stage = "desktop_acl";
        _desktopPath = null;
    }

    private static (string Path, string Stage)[] DesktopPaths(SafeAccessTokenHandle token)
    {
        var common = Environment.GetFolderPath(Environment.SpecialFolder.CommonDesktopDirectory);
        if (string.IsNullOrWhiteSpace(common))
            throw new DirectoryNotFoundException("Windows desktop path is unavailable");
        var personal = UserDesktop(token);
        return string.Equals(common, personal, StringComparison.OrdinalIgnoreCase)
            ? [(common, "public_desktop_acl")]
            : [(common, "public_desktop_acl"), (personal, "user_desktop_acl")];
    }

    private static string UserDesktop(SafeAccessTokenHandle token)
    {
        var folder = DesktopFolder;
        var result = SHGetKnownFolderPath(ref folder, 0, token.DangerousGetHandle(), out var buffer);
        if (result < 0)
            throw new IOException("Windows desktop path is unavailable", Marshal.GetExceptionForHR(result));
        try
        {
            return Marshal.PtrToStringUni(buffer)
                ?? throw new IOException("Windows desktop path is unavailable");
        }
        finally { Marshal.FreeCoTaskMem(buffer); }
    }

    private static void EnsureDesktop(string path)
    {
        if (string.IsNullOrWhiteSpace(path))
            throw new DirectoryNotFoundException("Windows desktop path is unavailable");
        if ((File.GetAttributes(path) & FileAttributes.ReparsePoint) != 0)
            throw new IOException("Windows desktop is redirected");
    }

    private void SetDesktopStage(string path)
    {
        _stage = string.Equals(path,
            Environment.GetFolderPath(Environment.SpecialFolder.CommonDesktopDirectory),
            StringComparison.OrdinalIgnoreCase) ? "public_desktop_acl" : "user_desktop_acl";
        _desktopPath = path;
    }

    private void ApplyRestricted(WindowsDesktopAclState state)
    {
        foreach (var entry in state.Desktops)
        {
            SetDesktopStage(entry.Path);
            WindowsDesktopAclPlatform.SetDesktopAcl(entry, apply: true);
        }
        _stage = "desktop_acl";
        _desktopPath = null;
    }

    private void RestoreDesktops(WindowsDesktopAclState state)
    {
        foreach (var entry in state.Desktops)
        {
            SetDesktopStage(entry.Path);
            WindowsDesktopAclPlatform.SetDesktopAcl(entry, apply: false);
        }
        _stage = "desktop_acl";
        _desktopPath = null;
    }

    private static bool ClientIsRunning() =>
        ClientWatchdogService.ConsoleSessionId is { } session &&
        ClientWatchdogService.ClientIsRunning(
            ClientProcessRecovery.ClientExecutable(AppContext.BaseDirectory), session);

    private DesktopAclResult Success() => new(WindowsDesktopAclProtocol.Version, true,
        _state?.Desktops.Length > 0, null, null, 0, 0, null);

    private DesktopAclResult Failure(Exception error) => new(WindowsDesktopAclProtocol.Version, false,
        _state?.Desktops.Length > 0,
        WindowsDesktopAclProtocol.IsKnownStage(_stage) ? _stage : "desktop_acl",
        ReasonOf(error), error.HResult,
        error is Win32Exception windows ? windows.NativeErrorCode : 0,
        _desktopPath);

    private static string ReasonOf(Exception error) => error switch
    {
        UnauthorizedAccessException or System.Security.SecurityException => "access_denied",
        Win32Exception { NativeErrorCode: 5 } => "access_denied",
        Win32Exception => "windows_error",
        CryptographicException => "protected_state_error",
        JsonException or InvalidDataException => "invalid_state",
        InvalidOperationException when error.Message == "Desktop permissions were changed outside HubShell" => "acl_changed",
        InvalidOperationException when error.Message == "The desktop still permits changes" => "desktop_writable",
        IOException when error.Message.EndsWith(" is redirected", StringComparison.Ordinal) => "redirected_path",
        IOException => "io_error",
        _ => "operation_failed",
    };

    private void LogAudit(string operation, string outcome, string? reason,
        EventLogEntryType type = EventLogEntryType.Information)
    {
        var line = $"Desktop ACL: operation={operation} outcome={outcome}";
        if (reason is not null)
            line += $" reason={reason}";
        _log(line, type);
    }

    private void LogFailure(string operation, Exception error)
    {
        var line = $"Desktop ACL: operation={operation} outcome=failed reason={ReasonOf(error)}";
        if (line == _lastFailure)
            return;
        _lastFailure = line;
        _log(line, EventLogEntryType.Error);
    }

    private WindowsDesktopAclState Load()
    {
        if (_state is not null)
            return _state;
        if (!File.Exists(_statePath))
            return _state = new WindowsDesktopAclState([], null);
        var file = new FileInfo(_statePath);
        if (file.Length > MaxStateFileSize || (file.Attributes & FileAttributes.ReparsePoint) != 0)
            throw new CryptographicException("Desktop ACL state file is not protected");
        var acl = file.GetAccessControl();
        var owner = acl.GetOwner(typeof(SecurityIdentifier));
        if (!Equals(owner, SystemSid) && !Equals(owner, AdminSid))
            throw new CryptographicException("Desktop ACL state owner is not SYSTEM or Administrators");
        foreach (FileSystemAccessRule rule in acl.GetAccessRules(true, true, typeof(SecurityIdentifier)))
            if (rule.AccessControlType == AccessControlType.Allow
                && !Equals(rule.IdentityReference, SystemSid) && !Equals(rule.IdentityReference, AdminSid))
                throw new CryptographicException("Desktop ACL state is readable by ordinary users");
        WindowsDesktopAclState state;
        try
        {
            state = JsonSerializer.Deserialize<WindowsDesktopAclState>(File.ReadAllBytes(_statePath),
                WindowsDesktopAclProtocol.Json) ?? throw new InvalidDataException("Missing desktop ACL state");
        }
        catch (JsonException error)
        {
            throw new InvalidDataException("Invalid desktop ACL state", error);
        }
        if (state.Desktops.Length > 2)
            throw new InvalidDataException("Invalid desktop ACL state");
        foreach (var entry in state.Desktops)
            if (string.IsNullOrWhiteSpace(entry.Path) || !Path.IsPathFullyQualified(entry.Path)
                || string.IsNullOrWhiteSpace(entry.Original) || string.IsNullOrWhiteSpace(entry.Restricted)
                || entry.Original == entry.Restricted)
                throw new InvalidDataException("Invalid desktop ACL state");
        return _state = state;
    }

    private void Save(WindowsDesktopAclState state)
    {
        Directory.CreateDirectory(_directory);
        new DirectoryInfo(_directory).SetAccessControl(SecureDirectory());
        var security = SecureFile();
        var temporary = _statePath + ".tmp";
        try
        {
            using (var stream = FileSystemAclExtensions.Create(new FileInfo(temporary), FileMode.Create,
                FileSystemRights.Write, FileShare.None, 4096, FileOptions.WriteThrough, security))
            {
                stream.Write(JsonSerializer.SerializeToUtf8Bytes(state, WindowsDesktopAclProtocol.Json));
                stream.Flush(flushToDisk: true);
            }
            File.Move(temporary, _statePath, overwrite: true);
            new FileInfo(_statePath).SetAccessControl(security);
        }
        finally
        {
            if (File.Exists(temporary))
                File.Delete(temporary);
        }
        _state = state;
    }

    private static DirectorySecurity SecureDirectory()
    {
        var security = new DirectorySecurity();
        security.SetAccessRuleProtection(true, false);
        security.SetOwner(SystemSid);
        security.AddAccessRule(new FileSystemAccessRule(SystemSid, FileSystemRights.FullControl,
            InheritanceFlags.ContainerInherit | InheritanceFlags.ObjectInherit, PropagationFlags.None,
            AccessControlType.Allow));
        security.AddAccessRule(new FileSystemAccessRule(AdminSid, FileSystemRights.FullControl,
            InheritanceFlags.ContainerInherit | InheritanceFlags.ObjectInherit, PropagationFlags.None,
            AccessControlType.Allow));
        return security;
    }

    private static FileSecurity SecureFile()
    {
        var security = new FileSecurity();
        security.SetAccessRuleProtection(true, false);
        security.SetOwner(SystemSid);
        security.AddAccessRule(new FileSystemAccessRule(SystemSid, FileSystemRights.FullControl,
            AccessControlType.Allow));
        security.AddAccessRule(new FileSystemAccessRule(AdminSid, FileSystemRights.FullControl,
            AccessControlType.Allow));
        return security;
    }

    private void RestoreOnStop()
    {
        try
        {
            var restore = Task.Run(() =>
            {
                _gate.Wait();
                try
                {
                    var state = Load();
                    if (state.Desktops.Length == 0 || state.LiftUntil is null)
                        return;
                    ApplyRestricted(state);
                    Save(state with { LiftUntil = null });
                    LogAudit("stop", "applied", null);
                }
                finally { _gate.Release(); }
            });
            if (!restore.Wait(TimeSpan.FromSeconds(10)))
                LogAudit("stop", "timeout", null, EventLogEntryType.Warning);
        }
        catch (Exception error) when (error is not OperationCanceledException)
        {
            LogFailure("stop", error);
        }
    }

    [DllImport("kernel32.dll", SetLastError = true)]
    [return: MarshalAs(UnmanagedType.Bool)]
    private static extern bool GetNamedPipeClientProcessId(SafePipeHandle pipe, out uint processId);

    [DllImport("wtsapi32.dll", SetLastError = true)]
    [return: MarshalAs(UnmanagedType.Bool)]
    private static extern bool WTSQueryUserToken(uint sessionId, out IntPtr token);

    [DllImport("shell32.dll")]
    private static extern int SHGetKnownFolderPath(ref Guid folderId, uint flags, IntPtr token,
        out IntPtr path);
}
