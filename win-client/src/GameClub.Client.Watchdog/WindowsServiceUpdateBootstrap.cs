using System.ComponentModel;
using System.Diagnostics;
using System.Runtime.Versioning;
using System.Security;
using System.Security.AccessControl;
using System.Security.Cryptography;
using System.Security.Principal;
using GameClub.Client.Infrastructure.Updates;

namespace GameClub.Client.Watchdog;

[SupportedOSPlatform("windows")]
internal static class WindowsServiceUpdateBootstrap
{
    private const int BootstrapEventId = 3802;
    private static readonly SecurityIdentifier SystemSid = new(WellKnownSidType.LocalSystemSid, null);
    private static readonly SecurityIdentifier AdminSid = new(WellKnownSidType.BuiltinAdministratorsSid, null);
    private static readonly object Gate = new();
    private static bool _prepared;
    private static bool _ready;

    internal static string WorkerDirectory() =>
        Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.CommonApplicationData),
            "HubShell", "Updater");

    internal static ServiceUpdatePaths Paths => new(WorkerDirectory());

    internal static void OnServiceStart()
    {
        WriteServiceReady();
        PrepareOnStart();
    }

    internal static void PrepareOnStart()
    {
        lock (Gate)
        {
            if (_prepared) return;
            PrepareLocked();
        }
    }

    internal static bool EnsureReady()
    {
        lock (Gate)
        {
            if (!_prepared) PrepareLocked();
            if (!_ready) return false;
            try
            {
                var worker = Paths.WorkerExecutablePath;
                return File.Exists(worker) && (File.GetAttributes(worker) & FileAttributes.ReparsePoint) == 0;
            }
            catch (Exception error) when (error is IOException or UnauthorizedAccessException
                or InvalidDataException or ArgumentException)
            {
                return false;
            }
        }
    }

    private static void WriteServiceReady()
    {
        try
        {
            if (ServiceUpdateConfirmation.TryWriteReady(Paths, Environment.ProcessId,
                    DateTimeOffset.UtcNow, out var failure))
                return;
            if (failure is not null)
                Log("ack", "failed", failure);
        }
        catch (Exception error) when (error is IOException or UnauthorizedAccessException
            or InvalidDataException or SecurityException or ArgumentException)
        {
            Log("ack", "failed", Reason(error), error);
        }
    }

    private static void PrepareLocked()
    {
        _prepared = true;
        _ready = false;
        try
        {
            var paths = Paths;
            EnsureProtectedDirectory(paths.WorkerDirectory);
            using var resource = typeof(WindowsServiceUpdateBootstrap).Assembly
                .GetManifestResourceStream(ServiceUpdateBootstrap.WorkerResourceName);
            if (resource is null)
            {
                Log("worker", "failed", "resource_missing");
                return;
            }
            var workerOk = false;
            try
            {
                if (ServiceUpdateBootstrap.EnsureEmbeddedWorker(resource, paths.WorkerExecutablePath, SecureFile))
                    workerOk = true;
                else
                    Log("worker", "failed", "resource_missing");
            }
            catch (Exception error) when (ServiceUpdateFiles.IsExpectedError(error) || error is SecurityException)
            {
                if (ExistingWorkerUsable(paths.WorkerExecutablePath))
                {
                    workerOk = true;
                    Log("worker", "fallback_existing", Reason(error), error);
                    ScheduleWorkerRetry(paths);
                }
                else
                {
                    Log("worker", "failed", Reason(error), error);
                }
            }
            if (!workerOk) return;
            var taskOk = false;
            try
            {
                RegisterRecoveryTask(paths.WorkerExecutablePath);
                taskOk = true;
            }
            catch (Exception error) when (error is Win32Exception or InvalidOperationException or IOException
                or TimeoutException or UnauthorizedAccessException or SecurityException)
            {
                Log("task", "failed", Reason(error), error);
            }
            _ready = taskOk;
            Log("prepare", taskOk ? "ready" : "failed",
                taskOk ? "worker_and_task_ready" : "worker_ready_task_failed");
        }
        catch (Exception error) when (error is IOException or UnauthorizedAccessException or InvalidDataException
            or SecurityException or InvalidOperationException or ArgumentException)
        {
            _ready = false;
            Log("prepare", "failed", Reason(error), error);
        }
    }

    private static void ScheduleWorkerRetry(ServiceUpdatePaths paths)
    {
        _ = Task.Run(async () =>
        {
            for (var attempt = 0; attempt < 5; attempt++)
            {
                await Task.Delay(TimeSpan.FromSeconds(2));
                try
                {
                    lock (Gate)
                    {
                        using var resource = typeof(WindowsServiceUpdateBootstrap).Assembly
                            .GetManifestResourceStream(ServiceUpdateBootstrap.WorkerResourceName);
                        if (resource is null) return;
                        ServiceUpdateBootstrap.EnsureEmbeddedWorker(resource, paths.WorkerExecutablePath, SecureFile);
                    }
                    Log("worker_retry", "updated", "updated_deferred");
                    return;
                }
                catch (Exception error) when (error is IOException or InvalidDataException or UnauthorizedAccessException
                    or SecurityException or Win32Exception)
                {
                }
                catch (Exception error)
                {
                    Log("worker_retry", "failed", Reason(error), error);
                    return;
                }
            }
        });
    }

    private static bool ExistingWorkerUsable(string path)
    {
        try
        {
            if (!File.Exists(path)) return false;
            ServiceUpdateValidation.EnsureNotReparse(path);
            return new FileInfo(path).Length > 0;
        }
        catch (Exception error) when (error is IOException or InvalidDataException or UnauthorizedAccessException)
        {
            return false;
        }
    }

    private static void EnsureProtectedDirectory(string directory)
    {
        var path = ServiceUpdateValidation.RequireRootedPath(directory, "worker directory");
        if (File.Exists(path)) throw new InvalidDataException("Worker directory is a file");
        EnsureNoReparseAncestors(path);
        Directory.CreateDirectory(path);
        EnsureNoReparseAncestors(path);
        var security = new DirectorySecurity();
        security.SetAccessRuleProtection(true, false);
        security.SetOwner(SystemSid);
        security.AddAccessRule(new FileSystemAccessRule(SystemSid, FileSystemRights.FullControl,
            InheritanceFlags.ContainerInherit | InheritanceFlags.ObjectInherit, PropagationFlags.None,
            AccessControlType.Allow));
        security.AddAccessRule(new FileSystemAccessRule(AdminSid, FileSystemRights.FullControl,
            InheritanceFlags.ContainerInherit | InheritanceFlags.ObjectInherit, PropagationFlags.None,
            AccessControlType.Allow));
        new DirectoryInfo(path).SetAccessControl(security);
    }

    private static void EnsureNoReparseAncestors(string path)
    {
        var full = Path.GetFullPath(path);
        var root = Path.GetPathRoot(full) ?? throw new InvalidDataException("Invalid directory root");
        var current = root;
        var segments = full[root.Length..].Split(
            new[] { Path.DirectorySeparatorChar, Path.AltDirectorySeparatorChar },
            StringSplitOptions.RemoveEmptyEntries);
        foreach (var segment in segments)
        {
            current = Path.Combine(current, segment);
            ServiceUpdateValidation.EnsureNotReparse(current);
        }
    }

    private static void SecureFile(string path)
    {
        var security = new FileSecurity();
        security.SetAccessRuleProtection(true, false);
        security.SetOwner(SystemSid);
        security.AddAccessRule(new FileSystemAccessRule(SystemSid, FileSystemRights.FullControl,
            AccessControlType.Allow));
        security.AddAccessRule(new FileSystemAccessRule(AdminSid, FileSystemRights.FullControl,
            AccessControlType.Allow));
        new FileInfo(path).SetAccessControl(security);
    }

    private static void RegisterRecoveryTask(string workerPath)
    {
        var arguments = ServiceUpdateBootstrap.BuildRecoveryTaskArguments(workerPath);
        var info = new ProcessStartInfo
        {
            FileName = string.IsNullOrEmpty(Environment.SystemDirectory)
                ? "schtasks.exe" : Path.Combine(Environment.SystemDirectory, "schtasks.exe"),
            UseShellExecute = false,
            CreateNoWindow = true,
            RedirectStandardOutput = true,
            RedirectStandardError = true,
        };
        foreach (var argument in arguments) info.ArgumentList.Add(argument);
        using var process = Process.Start(info) ?? throw new InvalidOperationException("schtasks failed to start");
        var output = process.StandardOutput.ReadToEndAsync();
        var error = process.StandardError.ReadToEndAsync();
        if (!process.WaitForExit(15000))
        {
            try { process.Kill(); }
            catch (Exception killError) when (killError is InvalidOperationException or Win32Exception)
            {
            }
            throw new TimeoutException("schtasks timed out");
        }
        process.WaitForExit();
        _ = output.GetAwaiter().GetResult();
        _ = error.GetAwaiter().GetResult();
        if (process.ExitCode != 0) throw new InvalidOperationException("schtasks failed");
    }

    private static string Reason(Exception error) => error switch
    {
        UnauthorizedAccessException or SecurityException => "access_denied",
        InvalidDataException => "invalid_data",
        IOException => "io_error",
        TimeoutException => "timeout",
        Win32Exception => "win32_error",
        CryptographicException => "crypto_error",
        ArgumentException => "invalid_argument",
        _ => "operation_failed",
    };

    private static string Event(string stage, string result, string reason, Exception? error) =>
        $"hubshell_event area=bootstrap stage={stage} result={result} reason={reason}"
        + WindowsDiagnosticFields.Format(error);

    private static void Log(string stage, string result, string reason, Exception? error = null)
    {
        try
        {
            EventLog.WriteEntry("HubShell.Watchdog", Event(stage, result, reason, error),
                EventLogEntryType.Warning, BootstrapEventId);
        }
        catch (Exception logError)
        {
            Trace.TraceWarning(Event("event_log", "failed", "write_failed", logError));
        }
    }
}
