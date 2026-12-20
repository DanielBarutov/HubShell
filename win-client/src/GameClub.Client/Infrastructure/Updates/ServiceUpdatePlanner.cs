using System.ComponentModel;
using System.Diagnostics;

namespace GameClub.Client.Infrastructure.Updates;

internal sealed record ServiceUpdateChanges(bool GuiChanged, bool WatchdogChanged)
{
    internal bool Any => GuiChanged || WatchdogChanged;
    internal bool RequiresServiceUpdate => WatchdogChanged;
}

internal static class ServiceUpdatePlanner
{
    internal const string StagingDirectoryName = ".startup-update";

    internal static string DefaultWorkerDirectory()
    {
        var root = Environment.GetFolderPath(Environment.SpecialFolder.CommonApplicationData);
        if (string.IsNullOrWhiteSpace(root))
            throw new InvalidOperationException("Program data directory is unavailable");
        return Path.Combine(root, "HubShell", "Updater");
    }

    internal static string NormalizeDirectory(string directory)
    {
        if (string.IsNullOrWhiteSpace(directory)) throw new InvalidDataException("Invalid directory");
        return Path.TrimEndingDirectorySeparator(Path.GetFullPath(directory));
    }

    internal static ServiceUpdateChanges FindChanges(string installDirectory, ClientReleaseManifest manifest)
    {
        var gui = manifest.GuiComponent;
        var watchdog = manifest.WatchdogComponent;
        return new ServiceUpdateChanges(
            gui is not null && ComponentDiffers(installDirectory, gui),
            watchdog is not null && ComponentDiffers(installDirectory, watchdog));
    }

    internal static bool ComponentDiffers(string installDirectory, ClientReleaseComponent component)
    {
        var path = Path.Combine(installDirectory, component.FileName);
        if (!File.Exists(path)) return true;
        return !string.Equals(ClientExecutableInstaller.Hash(path), component.Sha256, StringComparison.Ordinal);
    }

    internal static bool HasUnfinishedJournal(ServiceUpdatePaths paths) =>
        HasUnfinishedJournal(paths, out _);

    internal static bool HasUnfinishedJournal(ServiceUpdatePaths paths, out string stage)
    {
        stage = string.Empty;
        if (!File.Exists(paths.JournalPath)) return false;
        var journal = ServiceUpdateFiles.ReadJournal(paths);
        stage = journal.Stage;
        return !ServiceUpdateConfirmation.IsTerminal(journal.Stage);
    }

    internal static ServiceUpdateRequest BuildRequest(
        ClientReleaseManifest manifest, string installDirectory, string stagingDirectory,
        InstalledComponentsState? installedState, string source, bool closeClient,
        string? oldWatchdogReleaseId, Guid operationId)
    {
        var install = NormalizeDirectory(installDirectory);
        var staging = NormalizeDirectory(stagingDirectory);
        if (!ServiceUpdateValidation.IsWithin(install, staging))
            throw new InvalidDataException("Staging directory must be inside the install directory");
        return new ServiceUpdateRequest(operationId, manifest.ReleaseId, source, oldWatchdogReleaseId,
            install, staging, manifest.Components, installedState, closeClient);
    }

    internal static void TryDeleteRequest(ServiceUpdatePaths paths, Guid operationId)
    {
        try
        {
            var path = paths.RequestPath(operationId);
            foreach (var candidate in new[] { path, path + ".new" })
            {
                ServiceUpdateValidation.EnsureNotReparse(candidate);
                if (File.Exists(candidate)) File.Delete(candidate);
            }
        }
        catch (Exception error) when (ServiceUpdateFiles.IsExpectedError(error))
        {
        }
    }

    internal static ProcessStartInfo CreateApplyStartInfo(ServiceUpdatePaths paths, Guid operationId)
    {
        if (operationId == Guid.Empty) throw new InvalidDataException("Invalid operation id");
        var info = new ProcessStartInfo
        {
            FileName = paths.WorkerExecutablePath,
            WorkingDirectory = paths.WorkerDirectory,
            UseShellExecute = false,
            CreateNoWindow = true,
        };
        info.ArgumentList.Add("--apply");
        info.ArgumentList.Add(operationId.ToString("N"));
        return info;
    }

    internal static Process StartApply(ServiceUpdatePaths paths, Guid operationId) =>
        Process.Start(CreateApplyStartInfo(paths, operationId))
            ?? throw new InvalidOperationException("Service update worker could not start");
}
