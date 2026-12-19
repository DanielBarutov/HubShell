using System.Diagnostics;
using System.Runtime.Versioning;
using GameClub.Client.Infrastructure.Updates;

namespace GameClub.Client.UpdateWorker;

[SupportedOSPlatform("windows")]
internal static class Program
{
    public static int Main(string[] args)
    {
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
        try
        {
            var workerDirectory = Path.Combine(
                Environment.GetFolderPath(Environment.SpecialFolder.CommonApplicationData),
                "HubShell", "Updater");
            var paths = new ServiceUpdatePaths(workerDirectory);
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
            Log(FormattableString.Invariant(
                $"update_result result=failed reason=unexpected_error error_type={error.GetType().Name}"));
            return 1;
        }
    }
}
