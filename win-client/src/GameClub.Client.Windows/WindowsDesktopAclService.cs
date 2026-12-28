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
    private const uint TokenQuery = 0x0008;
    private static readonly SecurityIdentifier SystemSid = new(WellKnownSidType.LocalSystemSid, null);
    private static readonly SecurityIdentifier AdminSid = new(WellKnownSidType.BuiltinAdministratorsSid, null);
    private static readonly SecurityIdentifier UsersSid = new(WellKnownSidType.AuthenticatedUserSid, null);
    private static readonly Guid DesktopFolder = new("B4BFCC3A-DB2C-424C-B029-7FE99A87C641");

    private readonly string _directory;
    private readonly string _statePath;
    private readonly Action<string, EventLogEntryType> _log;
    private readonly SemaphoreSlim _gate = new(1, 1);
    private readonly WindowsDesktopAclFailureTracker _failures = new();
    private WindowsDesktopAclState? _state;
    private bool _restrictionDirty;
    private DateTimeOffset _retryNotBefore;
    private string _stage = "desktop_acl";
    private string? _desktopPath;
    private string? _lastClientCheckFailure;
    private string? _lastPipeDiagnostic;
    private string? _lastVerifyDiagnostic;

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
        _failures.BeginAttempt();
        state = ApplyRestricted(state);
        if (state.LiftUntil is not null)
            Save(state with { LiftUntil = null });
        LogSuccess("startup", "applied");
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
                    if (_restrictionDirty && DateTimeOffset.UtcNow < _retryNotBefore)
                        continue;
                    var state = Load();
                    if ((_restrictionDirty || WindowsDesktopAclProtocol.ShouldRestoreRestriction(
                            state, DateTimeOffset.UtcNow, ClientIsRunning(), serviceStarting: false))
                        && DateTimeOffset.UtcNow >= _retryNotBefore)
                    {
                        _failures.BeginAttempt();
                        state = ApplyRestricted(state);
                        if (state.LiftUntil is not null)
                            Save(state with { LiftUntil = null });
                        _restrictionDirty = false;
                        LogSuccess("restore", "applied");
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
        while (!token.IsCancellationRequested)
        {
            try
            {
                await using var pipe = NamedPipeServerStreamAcl.Create(WindowsDesktopAclProtocol.PipeName,
                    PipeDirection.InOut, 1, PipeTransmissionMode.Byte, PipeOptions.Asynchronous,
                    WindowsDesktopAclProtocol.MaxLineLength, WindowsDesktopAclProtocol.MaxLineLength, security);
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

    private bool TrustedClient(NamedPipeServerStream pipe)
    {
        try
        {
            if (ClientWatchdogService.ConsoleSessionId is not { } session)
                return ClientCheckFailed("no_console_session");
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
        var line = $"Desktop ACL: client check failed reason={reason}";
        if (error is not null)
        {
            var failure = WindowsDesktopAclDiagnostics.Classify(error);
            line += $" type={error.GetType().Name} " +
                WindowsDesktopAclDiagnostics.FormatCodes(failure.HResult, failure.Win32);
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
        var line = $"Desktop ACL: connection outcome=rejected reason={reason}";
        if (line == _lastPipeDiagnostic)
            return;
        _lastPipeDiagnostic = line;
        _log(line, EventLogEntryType.Warning);
    }

    private void LogPipeFailure(string stage, Exception error)
    {
        var failure = WindowsDesktopAclDiagnostics.Classify(error, DesktopAclFailureContext.Channel);
        var line = $"Desktop ACL: pipe stage={stage} outcome=failed " +
            $"{WindowsDesktopAclDiagnostics.FormatFailure(failure)} type={error.GetType().Name}";
        if (line == _lastPipeDiagnostic)
            return;
        _lastPipeDiagnostic = line;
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

    private async Task HandleConnectionAsync(NamedPipeServerStream pipe, CancellationToken token)
    {
        using var timeout = CancellationTokenSource.CreateLinkedTokenSource(token);
        timeout.CancelAfter(TimeSpan.FromSeconds(10));
        var line = await WindowsDesktopAclProtocol.ReadLineAsync(pipe, timeout.Token);
        if (string.IsNullOrEmpty(line))
        {
            LogConnectionIssue("empty_request");
            return;
        }
        if (!TrustedClient(pipe))
            return;
        if (!WindowsDesktopAclProtocol.TryParseRequest(line, out var request))
        {
            LogConnectionIssue("invalid_request");
            return;
        }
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
            _failures.BeginAttempt();
            var state = Load();
            if (!request.ReadOnlyDesktop)
            {
                if (state.Desktops.Length == 0)
                    CaptureDesktops();
                else
                {
                    using var token = ConsoleUserToken();
                    EnsurePersonalDesktop(state, token);
                }
                RestoreDesktops(state, allowAdopt: true);
                Save(new WindowsDesktopAclState([], null));
                return Applied(operation);
            }
            if (liftUntil is { } until)
            {
                if (state.Desktops.Length > 0)
                {
                    Save(state with { LiftUntil = until });
                    RestoreDesktops(state);
                }
                return Applied(operation);
            }
            if (state.Desktops.Length == 0)
            {
                state = CaptureDesktops();
                if (state.Desktops.Length > 0)
                    Save(state);
            }
            else
            {
                var captured = CaptureMissingPersonalDesktop(state);
                if (captured is not null)
                {
                    state = state with { Desktops = [.. state.Desktops, captured] };
                    Save(state);
                }
            }
            state = ApplyRestricted(state);
            VerifyReadOnly();
            if (state.LiftUntil is not null)
            {
                state = state with { LiftUntil = null };
                Save(state);
            }
            return Applied(operation);
        }
        catch (Exception error) when (error is not OperationCanceledException)
        {
            var failure = WindowsDesktopAclDiagnostics.Classify(error);
            _restrictionDirty = true;
            LogFailure(operation, failure);
            return Failure(failure);
        }
    }

    private static SafeAccessTokenHandle ConsoleUserToken()
    {
        var session = ClientWatchdogService.ConsoleSessionId
            ?? throw new Win32Exception(1008, "No interactive console session");
        if (!WTSQueryUserToken(session, out var raw))
            throw new Win32Exception(Marshal.GetLastWin32Error());
        return new SafeAccessTokenHandle(raw);
    }

    private static bool DesktopWritable(SafeAccessTokenHandle token, string path) =>
        !WindowsIdentity.RunImpersonated(token, () => WindowsDesktopAclPlatform.DesktopIsReadOnly(path));

    private WindowsDesktopAclState CaptureDesktops()
    {
        using var token = ConsoleUserToken();
        using var identity = new WindowsIdentity(token.DangerousGetHandle());
        var user = identity.User ?? throw new Win32Exception(5, "Console user SID is unavailable");
        var entries = new List<DesktopAclEntry>();
        foreach (var (path, stage) in DesktopPaths(token, out var personal))
        {
            _stage = stage;
            _desktopPath = path;
            EnsureDesktop(path);
            var decision = WindowsDesktopAclSddl.ClassifyCapture(path, personal,
                DesktopWritable(token, path));
            if (decision == DesktopAclCaptureDecision.Reject)
                throw new InvalidOperationException("Desktop permissions were changed outside HubShell");
            if (decision == DesktopAclCaptureDecision.SkipPublicReadOnly)
                continue;
            entries.Add(WindowsDesktopAclPlatform.CaptureDesktopAcl(path, user));
        }
        _stage = "desktop_acl";
        _desktopPath = null;
        return new(entries.ToArray(), null);
    }

    private void EnsurePersonalDesktop(WindowsDesktopAclState state, SafeAccessTokenHandle token)
    {
        if (PersonalDesktopDecision(state, token, out _) == DesktopAclCaptureDecision.Reject)
            throw new InvalidOperationException("Desktop permissions were changed outside HubShell");
    }

    private DesktopAclEntry? CaptureMissingPersonalDesktop(WindowsDesktopAclState state)
    {
        using var token = ConsoleUserToken();
        DesktopPaths(token, out var personal);
        // Check the saved path and the entry limit before touching the Desktop directory:
        // a junction for a different console user must refuse acl_changed, not redirected_path.
        if (state.Desktops.Any(entry => string.Equals(entry.Path, personal, StringComparison.OrdinalIgnoreCase)))
            return null;
        if (state.Desktops.Length >= 2)
            // The saved state already tracks a different console user's personal Desktop.
            // Dropping that snapshot would lose its restore point, so refuse without changing state.
            throw new InvalidOperationException("Desktop permissions were changed outside HubShell");
        var decision = PersonalDesktopDecision(state, token, out var path);
        if (decision != DesktopAclCaptureDecision.Capture)
            throw new InvalidOperationException("Desktop permissions were changed outside HubShell");
        using var identity = new WindowsIdentity(token.DangerousGetHandle());
        var user = identity.User ?? throw new Win32Exception(5, "Console user SID is unavailable");
        return WindowsDesktopAclPlatform.CaptureDesktopAcl(path, user);
    }

    // null means the personal Desktop is already in the saved state: never duplicate its entry.
    private DesktopAclCaptureDecision? PersonalDesktopDecision(WindowsDesktopAclState state,
        SafeAccessTokenHandle token, out string path)
    {
        var paths = DesktopPaths(token, out var personal);
        var last = paths[^1];
        path = last.Path;
        _stage = "desktop_acl";
        _desktopPath = null;
        if (state.Desktops.Any(entry => string.Equals(entry.Path, personal, StringComparison.OrdinalIgnoreCase)))
            return null;
        _stage = last.Stage;
        _desktopPath = path;
        EnsureDesktop(path);
        var decision = WindowsDesktopAclSddl.ClassifyCapture(path, personal, DesktopWritable(token, path));
        _stage = "desktop_acl";
        _desktopPath = null;
        return decision;
    }

    private void VerifyReadOnly()
    {
        using var token = ConsoleUserToken();
        foreach (var (path, stage) in DesktopPaths(token, out _))
        {
            _stage = stage;
            _desktopPath = path;
            EnsureDesktop(path);
            var detail = default(string);
            if (!WindowsIdentity.RunImpersonated(token,
                    () => WindowsDesktopAclPlatform.DesktopIsReadOnly(path, value => detail = value)))
            {
                LogVerifyDiagnostic(detail);
                throw new InvalidOperationException("The desktop still permits changes");
            }
        }
        _stage = "desktop_acl";
        _desktopPath = null;
    }

    private void LogVerifyDiagnostic(string? detail)
    {
        var line = $"Desktop ACL: verify failed {detail ?? "target=unknown right=0 win32=0"}";
        if (line == _lastVerifyDiagnostic)
            return;
        _lastVerifyDiagnostic = line;
        _log(line, EventLogEntryType.Warning);
    }

    private static (string Path, string Stage)[] DesktopPaths(SafeAccessTokenHandle token, out string personal)
    {
        var common = Environment.GetFolderPath(Environment.SpecialFolder.CommonDesktopDirectory);
        if (string.IsNullOrWhiteSpace(common))
            throw new DirectoryNotFoundException("Windows desktop path is unavailable");
        personal = UserDesktop(token);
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

    private WindowsDesktopAclState ApplyRestricted(WindowsDesktopAclState state)
    {
        // Keep the console token/SID lazy: known Original/Restricted ACLs must apply
        // even before console logon or after logoff, with no interactive token available.
        SafeAccessTokenHandle? token = null;
        string? consoleSid = null;
        SafeAccessTokenHandle GetToken() => token ??= ConsoleUserToken();
        string? GetSid()
        {
            if (consoleSid is null)
            {
                using var identity = new WindowsIdentity(GetToken().DangerousGetHandle());
                consoleSid = identity.User?.Value;
            }
            return consoleSid;
        }
        var result = state;
        try
        {
            for (var index = 0; index < state.Desktops.Length; index++)
            {
                var entry = state.Desktops[index];
                SetDesktopStage(entry.Path);
                var beforeAdoption = result;
                WindowsDesktopAclPlatform.SetDesktopAcl(entry, apply: true,
                    desktopWritable: () => DesktopWritable(GetToken(), entry.Path),
                    consoleSid: GetSid,
                    onAdopt: adopted =>
                    {
                        var desktops = (DesktopAclEntry[])result.Desktops.Clone();
                        desktops[index] = adopted;
                        result = result with { Desktops = desktops };
                        Save(result);
                    },
                    onAdoptRollback: () =>
                    {
                        result = beforeAdoption;
                        Save(result);
                    });
            }
        }
        finally
        {
            token?.Dispose();
        }
        _stage = "desktop_acl";
        _desktopPath = null;
        return result;
    }

    private void RestoreDesktops(WindowsDesktopAclState state, bool allowAdopt = false)
    {
        foreach (var entry in state.Desktops)
        {
            SetDesktopStage(entry.Path);
            Func<bool>? desktopWritable = allowAdopt
                ? () => DesktopWritableByConsoleUser(entry.Path)
                : null;
            WindowsDesktopAclPlatform.RestoreDesktopAcl(entry, desktopWritable);
        }
        _stage = "desktop_acl";
        _desktopPath = null;
    }

    private static bool DesktopWritableByConsoleUser(string path)
    {
        using var token = ConsoleUserToken();
        return DesktopWritable(token, path);
    }

    private static bool ClientIsRunning() =>
        ClientWatchdogService.ConsoleSessionId is { } session &&
        ClientWatchdogService.ClientIsRunning(
            ClientProcessRecovery.ClientExecutable(AppContext.BaseDirectory), session);

    private DesktopAclResult Success() => new(WindowsDesktopAclProtocol.Version, true,
        _state?.Desktops.Length > 0, null, null, 0, 0, null);

    private DesktopAclResult Applied(string operation)
    {
        _restrictionDirty = false;
        LogSuccess(operation, "applied");
        return Success();
    }

    private DesktopAclResult Failure(DesktopAclFailure failure) => new(WindowsDesktopAclProtocol.Version, false,
        _state?.Desktops.Length > 0, SafeStage, failure.Reason, failure.HResult, failure.Win32 ?? 0, _desktopPath);

    private string SafeStage => WindowsDesktopAclProtocol.IsKnownStage(_stage) ? _stage : "desktop_acl";

    private void LogSuccess(string operation, string outcome)
    {
        var stage = SafeStage;
        var record = _failures.RecordSuccess(outcome);
        _retryNotBefore = default;
        var line = $"Desktop ACL: operation={operation} outcome={record.Outcome} stage={stage}";
        if (record.LastFailure is { } failure)
            line += $" {WindowsDesktopAclDiagnostics.FormatFailure(failure)}";
        line += $" {WindowsDesktopAclDiagnostics.FormatAttempts(record.Attempts, record.ElapsedMs)}";
        _log(line, EventLogEntryType.Information);
    }

    private void LogFailure(string operation, Exception error) =>
        LogFailure(operation, WindowsDesktopAclDiagnostics.Classify(error));

    private void LogFailure(string operation, DesktopAclFailure failure)
    {
        var stage = SafeStage;
        var record = _failures.RecordFailure(operation, stage, failure);
        _retryNotBefore = DateTimeOffset.UtcNow + _failures.RetryDelay;
        if (record is null)
            return;
        var line = $"Desktop ACL: operation={operation} outcome={record.Outcome} stage={stage} " +
            $"{WindowsDesktopAclDiagnostics.FormatFailure(record.Failure)} " +
            WindowsDesktopAclDiagnostics.FormatAttempts(record.Attempts, record.ElapsedMs);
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
            // The temp file was created with SecureFile(); File.Move keeps that ACL.
            File.Move(temporary, _statePath, overwrite: true);
            _state = state;
        }
        finally
        {
            if (File.Exists(temporary))
                File.Delete(temporary);
        }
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
                    _failures.BeginAttempt();
                    state = ApplyRestricted(state);
                    Save(state with { LiftUntil = null });
                    LogSuccess("stop", "applied");
                }
                finally { _gate.Release(); }
            });
            if (!restore.Wait(TimeSpan.FromSeconds(10)))
                _log("Desktop ACL: operation=stop outcome=timeout", EventLogEntryType.Warning);
        }
        catch (Exception error) when (error is not OperationCanceledException)
        {
            LogFailure("stop", error);
        }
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
