using System.Diagnostics;
using System.Runtime.Versioning;
using GameClub.Client.Infrastructure.Updates;

namespace GameClub.Client.UpdateWorker;

[SupportedOSPlatform("windows")]
internal static class Program
{
    public static int Main(string[] args)
    {
        var clock = Stopwatch.StartNew();
        var recover = args.Length == 1 && args[0] == "--recover";
        Guid operationId = Guid.Empty;
        if (!recover && !(args.Length == 2 && args[0] == "--apply"
            && Guid.TryParse(args[1], out operationId) && operationId != Guid.Empty))
        {
            Console.Error.WriteLine("Usage: HubShell.UpdateWorker --apply <operationId:guid> | --recover");
            return 1;
        }
        void Log(string line)
        {
            try
            {
                if (OperatingSystem.IsWindows())
                    EventLog.WriteEntry("HubShell.Watchdog", line, EventLogEntryType.Warning, 3801);
                else
                    Console.Error.WriteLine(line);
            }
            catch (Exception error)
            {
                Trace.TraceWarning("Update Event Log unavailable: {0}", error.GetType().Name);
            }
        }
        ServiceUpdatePaths? paths = null;
        try
        {
            var workerDirectory = Path.Combine(
                Environment.GetFolderPath(Environment.SpecialFolder.CommonApplicationData),
                "HubShell", "Updater");
            paths = new ServiceUpdatePaths(workerDirectory);
            var service = OperatingSystem.IsWindows()
                ? new WindowsServiceControl("HubShell.Watchdog")
                : throw new PlatformNotSupportedException("Service control requires Windows");
            var worker = new ServiceUpdateWorker(paths, service, Log);
            if (recover)
                worker.RecoverAsync(CancellationToken.None).GetAwaiter().GetResult();
            else
                worker.ApplyAsync(operationId, CancellationToken.None).GetAwaiter().GetResult();
            return 0;
        }
        catch (Exception error)
        {
            var (id, watchdog, target, source, stage) = ReadContext(paths, operationId, recover);
            var detail = UpdatePreflight.NormalizeDetail(UpdateDetail.Error(error))
                ?? "error=" + error.GetType().Name;
            Log(ServiceUpdateLog.FormatResult(id, watchdog, null, target, source, stage,
                UpdatePreflight.Failed, UpdatePreflight.UnexpectedError, detail, clock.ElapsedMilliseconds));
            return 1;
        }
    }

    private static (Guid OperationId, string? Watchdog, string? Target, string? Source, string Stage)
        ReadContext(ServiceUpdatePaths? paths, Guid operationId, bool recover)
    {
        try
        {
            if (paths is not null && recover && File.Exists(paths.JournalPath))
            {
                var journal = ServiceUpdateFiles.ReadJournal(paths);
                var id = journal.OperationId != Guid.Empty ? journal.OperationId : operationId;
                return (id, journal.OldWatchdogReleaseId, journal.ReleaseId,
                    ServiceUpdateProtocol.SourceRecovery,
                    ServiceUpdateLog.StageForJournal(journal.Stage, recovery: true));
            }
            if (paths is not null && !recover && operationId != Guid.Empty)
            {
                ServiceUpdateRequest? request = null;
                try { request = ServiceUpdateFiles.ReadRequest(paths, operationId); }
                catch { }
                string? stage = null;
                try
                {
                    if (File.Exists(paths.JournalPath))
                    {
                        var journal = ServiceUpdateFiles.ReadJournal(paths);
                        if (journal.OperationId == operationId)
                            stage = ServiceUpdateLog.StageForJournal(journal.Stage, recovery: false);
                    }
                }
                catch { }
                return (operationId, request?.OldWatchdogReleaseId, request?.ReleaseId, request?.Source,
                    stage ?? "failed");
            }
        }
        catch { }
        return (operationId, null, null, recover ? ServiceUpdateProtocol.SourceRecovery : null, "failed");
    }
}
