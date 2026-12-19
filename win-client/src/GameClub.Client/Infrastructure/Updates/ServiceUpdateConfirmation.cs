namespace GameClub.Client.Infrastructure.Updates;

internal static class ServiceUpdateConfirmation
{
    internal static bool IsTerminal(string stage) =>
        stage is ServiceUpdateJournalStages.Completed or ServiceUpdateJournalStages.RolledBack;

    internal static bool TargetsMatch(ServiceUpdateJournal journal)
    {
        foreach (var component in journal.Components)
        {
            var path = Path.Combine(journal.InstallDirectory, component.Target.FileName);
            if (!FileMatches(path, component.Target.Sha256, component.Target.Bytes)) return false;
        }
        return true;
    }

    internal static bool TryWriteReady(ServiceUpdatePaths paths, int processId, DateTimeOffset startedAt,
        out string? failure)
    {
        failure = null;
        if (processId <= 0)
        {
            failure = "invalid_process";
            return false;
        }
        try
        {
            if (!File.Exists(paths.JournalPath)) return false;
            var journal = ServiceUpdateFiles.ReadJournal(paths);
            if (IsTerminal(journal.Stage)) return false;
            if (!TargetsMatch(journal))
            {
                failure = "target_mismatch";
                return false;
            }
            var ready = new ServiceUpdateReady(journal.OperationId, journal.ReleaseId, processId,
                journal.Components.Select(component => new ServiceUpdateReadyComponent(
                    component.Target.Name, component.Target.Sha256)).ToArray(),
                startedAt);
            ServiceUpdateFiles.WriteReady(paths, ready);
            return true;
        }
        catch (Exception error) when (ServiceUpdateFiles.IsExpectedError(error))
        {
            failure = error is InvalidDataException ? "invalid_data" : "write_failed";
            return false;
        }
    }

    private static bool FileMatches(string path, string sha256, long bytes)
    {
        try
        {
            if (!File.Exists(path)) return false;
            ServiceUpdateValidation.EnsureNotReparse(path);
            if (new FileInfo(path).Length != bytes) return false;
            return ServiceUpdateValidation.HashFile(path) == sha256;
        }
        catch (Exception error) when (error is IOException or InvalidDataException or UnauthorizedAccessException)
        {
            return false;
        }
    }
}
