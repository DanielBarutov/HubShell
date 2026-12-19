namespace GameClub.Client.Infrastructure.Updates;

public static class ServiceUpdateProtocol
{
    public const string WorkerExecutableFileName = "HubShell.UpdateWorker.exe";
    public const string JournalFileName = "service-update.json";
    public const string ReadyFileName = "service-ready.json";
    public const string InstalledFileName = "installed-components.json";
    public const string RequestsDirectoryName = "requests";
    public const string BackupsDirectoryName = "backups";
    public const string StagedSuffix = ".new";
    public const string SourceStartup = "startup";
    public const string SourceManual = "manual";
    public const string SourceRecovery = "recovery";
    public const int MaxJsonBytes = 64 * 1024;
    public const long MaxComponentBytes = 512L * 1024 * 1024;
}

public static class ServiceUpdateJournalStages
{
    public const string Prepared = "prepared";
    public const string Backup = "backup";
    public const string Stopping = "stopping";
    public const string Replacing = "replacing";
    public const string Starting = "starting";
    public const string Verifying = "verifying";
    public const string Completed = "completed";
    public const string RollingBack = "rolling_back";
    public const string RolledBack = "rolled_back";
    public const string Failed = "failed";
}

public static class ServiceUpdateProgressStages
{
    public const string StopService = "stop_service";
    public const string Install = "install";
    public const string StartService = "start_service";
    public const string Launch = "launch";
    public const string Rollback = "rollback";
    public const string RolledBack = "rolled_back";
    public const string Completed = "completed";
}

public static class ServiceUpdateOutcomes
{
    public const string Updated = "updated";
    public const string RolledBack = "rolled_back";
    public const string Unavailable = "unavailable";
    public const string Failed = "failed";
    public const string Current = "current";
}

public static class ServiceUpdateReasons
{
    public const string ServiceReady = "service_ready";
    public const string StopFailed = "stop_failed";
    public const string StopTimeout = "stop_timeout";
    public const string BackupFailed = "backup_failed";
    public const string ReplaceFailed = "replace_failed";
    public const string StartFailed = "start_failed";
    public const string StartTimeout = "start_timeout";
    public const string ReadyTimeout = "ready_timeout";
    public const string FinalizeFailed = "finalize_failed";
    public const string TargetMismatch = "target_mismatch";
    public const string RollbackFailed = "rollback_failed";
}

public sealed class ServiceUpdatePaths
{
    public ServiceUpdatePaths(string workerDirectory)
    {
        WorkerDirectory = ServiceUpdateValidation.RequireRootedPath(workerDirectory, "worker directory");
    }

    public string WorkerDirectory { get; }
    public string WorkerExecutablePath => Path.Combine(WorkerDirectory, ServiceUpdateProtocol.WorkerExecutableFileName);
    public string JournalPath => Path.Combine(WorkerDirectory, ServiceUpdateProtocol.JournalFileName);
    public string ReadyPath => Path.Combine(WorkerDirectory, ServiceUpdateProtocol.ReadyFileName);
    public string InstalledPath => Path.Combine(WorkerDirectory, ServiceUpdateProtocol.InstalledFileName);
    public string RequestsDirectory => Path.Combine(WorkerDirectory, ServiceUpdateProtocol.RequestsDirectoryName);
    public string BackupsDirectory => Path.Combine(WorkerDirectory, ServiceUpdateProtocol.BackupsDirectoryName);

    public string RequestPath(Guid operationId) =>
        Path.Combine(RequestsDirectory, operationId.ToString("N") + ".json");

    public string BackupDirectory(Guid operationId) =>
        Path.Combine(BackupsDirectory, operationId.ToString("N"));

    public string BackupPath(Guid operationId, string fileName) =>
        Path.Combine(BackupDirectory(operationId), fileName);

    public string StagedPath(string stagingDirectory, string fileName) =>
        Path.Combine(stagingDirectory, fileName + ServiceUpdateProtocol.StagedSuffix);
}

public enum ServiceUpdateServiceStatus
{
    Stopped,
    Running,
    StartPending,
    StopPending,
    Unknown,
}

public interface IServiceControl
{
    Task<ServiceUpdateServiceStatus> GetStatusAsync(CancellationToken cancellationToken);
    Task StopAsync(CancellationToken cancellationToken);
    Task StartAsync(CancellationToken cancellationToken);
}
