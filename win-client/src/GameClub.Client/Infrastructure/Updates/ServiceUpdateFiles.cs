using System.ComponentModel;
using System.Security.Cryptography;
using System.Text;
using System.Text.Json;
using System.Text.Json.Serialization;
using System.Text.RegularExpressions;

namespace GameClub.Client.Infrastructure.Updates;

internal static class ServiceUpdateValidation
{
    internal static readonly JsonSerializerOptions JsonOptions = new()
    {
        PropertyNamingPolicy = JsonNamingPolicy.CamelCase,
        UnmappedMemberHandling = JsonUnmappedMemberHandling.Disallow,
    };

    private const string ReleasePattern = @"\A[A-Za-z0-9][A-Za-z0-9._-]{0,127}\z";
    private const string HashPattern = @"\A[a-f0-9]{64}\z";
    private const string ReasonPattern = @"\A[a-z][a-z0-9_]{0,63}\z";

    private static readonly HashSet<string> JournalStages = new(StringComparer.Ordinal)
    {
        ServiceUpdateJournalStages.Prepared,
        ServiceUpdateJournalStages.Backup,
        ServiceUpdateJournalStages.Stopping,
        ServiceUpdateJournalStages.Replacing,
        ServiceUpdateJournalStages.Starting,
        ServiceUpdateJournalStages.Verifying,
        ServiceUpdateJournalStages.Completed,
        ServiceUpdateJournalStages.RollingBack,
        ServiceUpdateJournalStages.RolledBack,
        ServiceUpdateJournalStages.Failed,
    };

    internal static string RequireRootedPath(string? value, string what)
    {
        if (string.IsNullOrWhiteSpace(value) || value.Length > 1024 || value.IndexOf('\0') >= 0
            || !Path.IsPathFullyQualified(value))
            throw new InvalidDataException($"Invalid {what}");
        if (value.EndsWith(Path.DirectorySeparatorChar) || value.EndsWith(Path.AltDirectorySeparatorChar))
            throw new InvalidDataException($"Invalid {what}");
        var comparison = OperatingSystem.IsWindows() ? StringComparison.OrdinalIgnoreCase : StringComparison.Ordinal;
        if (!string.Equals(Path.GetFullPath(value), value, comparison))
            throw new InvalidDataException($"Invalid {what}");
        return value;
    }

    internal static bool IsWithin(string parent, string child)
    {
        var comparison = OperatingSystem.IsWindows() ? StringComparison.OrdinalIgnoreCase : StringComparison.Ordinal;
        return child.Length > parent.Length
            && child.StartsWith(parent + Path.DirectorySeparatorChar, comparison);
    }

    internal static void EnsureNoReparseChain(string root, string path)
    {
        if (!IsWithin(root, path))
            throw new InvalidDataException("Update path is outside allowed directory");
        EnsureNotReparse(root);
        var relative = path[root.Length..].TrimStart(Path.DirectorySeparatorChar, Path.AltDirectorySeparatorChar);
        var current = root;
        foreach (var segment in relative.Split(
            new[] { Path.DirectorySeparatorChar, Path.AltDirectorySeparatorChar },
            StringSplitOptions.RemoveEmptyEntries))
        {
            current = Path.Combine(current, segment);
            EnsureNotReparse(current);
        }
    }

    internal static bool SamePath(string left, string right) =>
        string.Equals(left, right, OperatingSystem.IsWindows() ? StringComparison.OrdinalIgnoreCase : StringComparison.Ordinal);

    internal static void EnsureNotReparse(string path)
    {
        FileAttributes attributes;
        try
        {
            attributes = File.GetAttributes(path);
        }
        catch (FileNotFoundException)
        {
            return;
        }
        catch (DirectoryNotFoundException)
        {
            return;
        }
        if ((attributes & FileAttributes.ReparsePoint) != 0)
            throw new InvalidDataException("Update path cannot be a reparse point");
    }

    internal static void EnsureDirectory(string path)
    {
        if (Directory.Exists(path))
        {
            EnsureNotReparse(path);
            return;
        }
        Directory.CreateDirectory(path);
        EnsureNotReparse(path);
    }

    internal static void RequireDirectory(string path, string what)
    {
        if (!Directory.Exists(path)) throw new InvalidDataException($"Missing {what}");
        EnsureNotReparse(path);
    }

    internal static byte[] ReadSmallFile(string path, int maxBytes, string what)
    {
        if (!File.Exists(path)) throw new InvalidDataException($"Missing {what}");
        EnsureNotReparse(path);
        if (new FileInfo(path).Length > maxBytes) throw new InvalidDataException($"Oversized {what}");
        return File.ReadAllBytes(path);
    }

    internal static void WriteAtomic(string path, byte[] bytes, int maxBytes)
    {
        if (bytes.Length > maxBytes) throw new InvalidDataException("Update record is too large");
        var directory = Path.GetDirectoryName(path) ?? throw new InvalidDataException("Invalid update path");
        EnsureDirectory(directory);
        EnsureNotReparse(path);
        var temporary = path + ".new";
        EnsureNotReparse(temporary);
        using (var stream = new FileStream(temporary, FileMode.Create, FileAccess.Write, FileShare.None))
        {
            stream.Write(bytes, 0, bytes.Length);
            stream.Flush(flushToDisk: true);
        }
        EnsureNotReparse(temporary);
        File.Move(temporary, path, overwrite: true);
    }

    internal static string HashFile(string path)
    {
        EnsureNotReparse(path);
        using var stream = new FileStream(path, FileMode.Open, FileAccess.Read, FileShare.Read);
        return Convert.ToHexString(SHA256.HashData(stream)).ToLowerInvariant();
    }

    internal static void CopyDurable(string source, string destination)
    {
        EnsureNotReparse(source);
        EnsureNotReparse(destination);
        var directory = Path.GetDirectoryName(destination) ?? throw new InvalidDataException("Invalid backup path");
        EnsureDirectory(directory);
        var temporary = destination + ".new";
        EnsureNotReparse(temporary);
        using (var input = new FileStream(source, FileMode.Open, FileAccess.Read, FileShare.Read))
        using (var output = new FileStream(temporary, FileMode.Create, FileAccess.Write, FileShare.None))
        {
            input.CopyTo(output);
            output.Flush(flushToDisk: true);
        }
        EnsureNotReparse(temporary);
        File.Move(temporary, destination, overwrite: true);
    }

    internal static void ValidateReleaseId(string? releaseId)
    {
        if (!Regex.IsMatch(releaseId ?? "", ReleasePattern))
            throw new InvalidDataException("Invalid release id");
    }

    internal static void ValidateSource(string? source)
    {
        if (source is not (ServiceUpdateProtocol.SourceStartup or ServiceUpdateProtocol.SourceManual))
            throw new InvalidDataException("Invalid update source");
    }

    internal static bool IsHash(string? value) => Regex.IsMatch(value ?? "", HashPattern);

    internal static void ValidateComponents(ClientReleaseComponent[]? components, string what = "components")
    {
        if (components is null || components.Length is < 1 or > 2)
            throw new InvalidDataException($"Invalid {what}");
        var names = new HashSet<string>(StringComparer.Ordinal);
        foreach (var component in components)
        {
            if (component is null || !IsValidComponent(component) || !names.Add(component.Name))
                throw new InvalidDataException($"Invalid {what}");
        }
    }

    internal static bool IsValidComponent(ClientReleaseComponent? component)
    {
        if (component is null) return false;
        var expected = ClientUpdatePackage.ExpectedFileName(component.Name);
        return expected is not null
            && component.FileName == expected
            && IsHash(component.Sha256)
            && component.Bytes is > 0 and <= ServiceUpdateProtocol.MaxComponentBytes
            && component.Protocol > 0
            && component.MinPeerProtocol >= 1
            && component.MaxPeerProtocol >= component.MinPeerProtocol;
    }

    internal static void ValidateInstalled(InstalledComponentsState? state)
    {
        if (state is null) return;
        ValidateInstalledComponent(state.Gui);
        ValidateInstalledComponent(state.Watchdog);
    }

    private static void ValidateInstalledComponent(InstalledComponentState? component)
    {
        if (component is null) return;
        if (component.Protocol <= 0 || component.MinPeerProtocol < 1
            || component.MaxPeerProtocol < component.MinPeerProtocol
            || (component.Sha256 is not null && !IsHash(component.Sha256)))
            throw new InvalidDataException("Invalid installed component state");
    }

    internal static void ValidateCompatibility(ClientReleaseComponent[] components, InstalledComponentsState? installed)
    {
        var gui = Resolve(components.FirstOrDefault(component => component.Name == "gui"), installed?.Gui);
        var watchdog = Resolve(components.FirstOrDefault(component => component.Name == "watchdog"), installed?.Watchdog);
        if (gui.MinPeerProtocol > watchdog.Protocol || watchdog.Protocol > gui.MaxPeerProtocol
            || watchdog.MinPeerProtocol > gui.Protocol || gui.Protocol > watchdog.MaxPeerProtocol)
            throw new InvalidDataException("Service update components are not protocol compatible");
    }

    private static InstalledComponentState Resolve(ClientReleaseComponent? component, InstalledComponentState? installed) =>
        component is not null
            ? new InstalledComponentState(component.Sha256, component.Protocol,
                component.MinPeerProtocol, component.MaxPeerProtocol)
            : installed ?? InstalledComponentState.Default;

    internal static void ValidateRequest(ServiceUpdateRequest? request, Guid operationId)
    {
        if (request is null || request.OperationId == Guid.Empty || request.OperationId != operationId)
            throw new InvalidDataException("Invalid service update request");
        ValidateReleaseId(request.ReleaseId);
        ValidateSource(request.Source);
        if (request.OldWatchdogReleaseId is not null) ValidateReleaseId(request.OldWatchdogReleaseId);
        var install = RequireRootedPath(request.InstallDirectory, "install directory");
        var staging = RequireRootedPath(request.StagingDirectory, "staging directory");
        if (!IsWithin(install, staging))
            throw new InvalidDataException("Staging directory must be inside the install directory");
        ValidateComponents(request.Components, "request components");
        ValidateInstalled(request.InstalledState);
        ValidateCompatibility(request.Components, request.InstalledState);
    }

    internal static void ValidateJournal(ServiceUpdatePaths paths, ServiceUpdateJournal? journal)
    {
        if (journal is null || journal.OperationId == Guid.Empty)
            throw new InvalidDataException("Invalid service update journal");
        ValidateReleaseId(journal.ReleaseId);
        ValidateSource(journal.Source);
        if (journal.OldWatchdogReleaseId is not null) ValidateReleaseId(journal.OldWatchdogReleaseId);
        var install = RequireRootedPath(journal.InstallDirectory, "install directory");
        var staging = RequireRootedPath(journal.StagingDirectory, "staging directory");
        if (!IsWithin(install, staging))
            throw new InvalidDataException("Invalid journal staging directory");
        if (journal.Components is null || journal.Components.Length is < 1 or > 2)
            throw new InvalidDataException("Invalid journal components");
        var names = new HashSet<string>(StringComparer.Ordinal);
        foreach (var component in journal.Components)
        {
            if (component is null || !IsValidComponent(component.Target) || !names.Add(component.Target.Name))
                throw new InvalidDataException("Invalid journal components");
            var staged = RequireRootedPath(component.StagedPath, "staged path");
            var backup = RequireRootedPath(component.BackupPath, "backup path");
            if (!SamePath(staged, paths.StagedPath(staging, component.Target.FileName))
                || !SamePath(backup, paths.BackupPath(journal.OperationId, component.Target.FileName)))
                throw new InvalidDataException("Journal component path is outside allowed directories");
            if (component.ExistedBefore)
            {
                if (!IsHash(component.OldSha256) || component.OldBytes is not > 0)
                    throw new InvalidDataException("Invalid journal previous component state");
            }
            else if (component.OldSha256 is not null || component.OldBytes is not null)
            {
                throw new InvalidDataException("Invalid journal previous component state");
            }
            if (component.Replaced && !component.BackedUp)
                throw new InvalidDataException("Invalid journal component flags");
        }
        ValidateInstalled(journal.InstalledBefore);
        if (!JournalStages.Contains(journal.Stage))
            throw new InvalidDataException("Invalid journal stage");
        if (journal.Reason is not null && !Regex.IsMatch(journal.Reason, ReasonPattern))
            throw new InvalidDataException("Invalid journal reason");
    }

    internal static void ValidateReady(ServiceUpdateReady? ready)
    {
        if (ready is null || ready.OperationId == Guid.Empty)
            throw new InvalidDataException("Invalid service ready record");
        ValidateReleaseId(ready.ReleaseId);
        if (ready.ProcessId <= 0 || ready.StartedAt == default
            || ready.Components is null || ready.Components.Length is < 1 or > 2)
            throw new InvalidDataException("Invalid service ready record");
        var names = new HashSet<string>(StringComparer.Ordinal);
        foreach (var component in ready.Components)
        {
            if (component is null || component.Name is not ("gui" or "watchdog")
                || !IsHash(component.Sha256) || !names.Add(component.Name))
                throw new InvalidDataException("Invalid service ready components");
        }
    }

    internal static bool ReadyMatches(ServiceUpdateReady ready, ServiceUpdateJournal journal)
    {
        if (ready.OperationId != journal.OperationId || ready.ReleaseId != journal.ReleaseId
            || ready.Components.Length != journal.Components.Length)
            return false;
        var expected = journal.Components.ToDictionary(
            component => component.Target.Name, component => component.Target.Sha256, StringComparer.Ordinal);
        foreach (var component in ready.Components)
        {
            if (!expected.TryGetValue(component.Name, out var hash) || hash != component.Sha256)
                return false;
        }
        return true;
    }
}

internal static class ServiceUpdateFiles
{
    internal static void WriteRequest(ServiceUpdatePaths paths, ServiceUpdateRequest request)
    {
        ServiceUpdateValidation.ValidateRequest(request, request.OperationId);
        var bytes = JsonSerializer.SerializeToUtf8Bytes(request, ServiceUpdateValidation.JsonOptions);
        ServiceUpdateValidation.WriteAtomic(paths.RequestPath(request.OperationId), bytes, ServiceUpdateProtocol.MaxJsonBytes);
    }

    internal static ServiceUpdateRequest ReadRequest(ServiceUpdatePaths paths, Guid operationId)
    {
        if (operationId == Guid.Empty) throw new InvalidDataException("Invalid operation id");
        ServiceUpdateValidation.EnsureDirectory(paths.WorkerDirectory);
        if (Directory.Exists(paths.RequestsDirectory))
            ServiceUpdateValidation.EnsureNoReparseChain(paths.WorkerDirectory, paths.RequestsDirectory);
        var path = paths.RequestPath(operationId);
        var bytes = ServiceUpdateValidation.ReadSmallFile(path, ServiceUpdateProtocol.MaxJsonBytes, "service update request");
        var request = JsonSerializer.Deserialize<ServiceUpdateRequest>(bytes, ServiceUpdateValidation.JsonOptions)
            ?? throw new InvalidDataException("Missing service update request");
        ServiceUpdateValidation.ValidateRequest(request, operationId);
        return request;
    }

    internal static void WriteJournal(ServiceUpdatePaths paths, ServiceUpdateJournal journal)
    {
        ServiceUpdateValidation.ValidateJournal(paths, journal);
        var bytes = JsonSerializer.SerializeToUtf8Bytes(journal, ServiceUpdateValidation.JsonOptions);
        ServiceUpdateValidation.WriteAtomic(paths.JournalPath, bytes, ServiceUpdateProtocol.MaxJsonBytes);
    }

    internal static ServiceUpdateJournal ReadJournal(ServiceUpdatePaths paths)
    {
        ServiceUpdateValidation.EnsureDirectory(paths.WorkerDirectory);
        var bytes = ServiceUpdateValidation.ReadSmallFile(paths.JournalPath,
            ServiceUpdateProtocol.MaxJsonBytes, "service update journal");
        var journal = JsonSerializer.Deserialize<ServiceUpdateJournal>(bytes, ServiceUpdateValidation.JsonOptions)
            ?? throw new InvalidDataException("Missing service update journal");
        ServiceUpdateValidation.ValidateJournal(paths, journal);
        return journal;
    }

    internal static void WriteReady(ServiceUpdatePaths paths, ServiceUpdateReady ready)
    {
        ServiceUpdateValidation.ValidateReady(ready);
        var bytes = JsonSerializer.SerializeToUtf8Bytes(ready, ServiceUpdateValidation.JsonOptions);
        ServiceUpdateValidation.WriteAtomic(paths.ReadyPath, bytes, ServiceUpdateProtocol.MaxJsonBytes);
    }

    internal static ServiceUpdateReady? TryReadReady(ServiceUpdatePaths paths)
    {
        try
        {
            if (!File.Exists(paths.ReadyPath)) return null;
            var bytes = ServiceUpdateValidation.ReadSmallFile(paths.ReadyPath,
                ServiceUpdateProtocol.MaxJsonBytes, "service ready record");
            var ready = JsonSerializer.Deserialize<ServiceUpdateReady>(bytes, ServiceUpdateValidation.JsonOptions);
            if (ready is null) return null;
            ServiceUpdateValidation.ValidateReady(ready);
            return ready;
        }
        catch (Exception error) when (error is IOException or InvalidDataException or JsonException
            or UnauthorizedAccessException)
        {
            return null;
        }
    }

    internal static InstalledComponentsState? ReadInstalled(ServiceUpdatePaths paths)
    {
        if (!File.Exists(paths.InstalledPath)) return null;
        ServiceUpdateValidation.EnsureNotReparse(paths.WorkerDirectory);
        var bytes = ServiceUpdateValidation.ReadSmallFile(paths.InstalledPath,
            ServiceUpdateProtocol.MaxJsonBytes, "installed components state");
        var state = JsonSerializer.Deserialize<InstalledComponentsState>(bytes, ServiceUpdateValidation.JsonOptions)
            ?? throw new InvalidDataException("Invalid installed components state");
        ServiceUpdateValidation.ValidateInstalled(state);
        return state;
    }

    internal static void WriteInstalled(ServiceUpdatePaths paths, InstalledComponentsState state)
    {
        ServiceUpdateValidation.ValidateInstalled(state);
        var bytes = JsonSerializer.SerializeToUtf8Bytes(state, ServiceUpdateValidation.JsonOptions);
        ServiceUpdateValidation.WriteAtomic(paths.InstalledPath, bytes, ServiceUpdateProtocol.MaxJsonBytes);
    }

    internal static InstalledComponentsState BuildInstalledAfter(ServiceUpdateJournal journal)
    {
        var gui = journal.InstalledBefore?.Gui;
        var watchdog = journal.InstalledBefore?.Watchdog;
        foreach (var component in journal.Components)
        {
            var state = new InstalledComponentState(component.Target.Sha256, component.Target.Protocol,
                component.Target.MinPeerProtocol, component.Target.MaxPeerProtocol);
            if (component.Target.Name == "gui") gui = state;
            else if (component.Target.Name == "watchdog") watchdog = state;
        }
        var result = new InstalledComponentsState(gui, watchdog);
        ServiceUpdateValidation.ValidateInstalled(result);
        return result;
    }

    internal static void ValidateStagedFiles(ServiceUpdateRequest request)
    {
        ServiceUpdateValidation.RequireDirectory(request.InstallDirectory, "install directory");
        ServiceUpdateValidation.RequireDirectory(request.StagingDirectory, "staging directory");
        ServiceUpdateValidation.EnsureNoReparseChain(request.InstallDirectory, request.StagingDirectory);
        foreach (var component in request.Components)
        {
            var staged = Path.Combine(request.StagingDirectory,
                component.FileName + ServiceUpdateProtocol.StagedSuffix);
            if (!File.Exists(staged)) throw new InvalidDataException("Staged component is missing");
            ServiceUpdateValidation.EnsureNotReparse(staged);
            if (new FileInfo(staged).Length != component.Bytes
                || ServiceUpdateValidation.HashFile(staged) != component.Sha256)
                throw new InvalidDataException("Staged component verification failed");
        }
    }

    internal static ServiceUpdateComponentJournal[] BuildComponentJournals(
        ServiceUpdatePaths paths, ServiceUpdateRequest request)
    {
        var result = new List<ServiceUpdateComponentJournal>(request.Components.Length);
        foreach (var component in request.Components)
        {
            var targetPath = Path.Combine(request.InstallDirectory, component.FileName);
            ServiceUpdateValidation.EnsureNotReparse(targetPath);
            if (Directory.Exists(targetPath)) throw new InvalidDataException("Target component is a directory");
            var exists = File.Exists(targetPath);
            string? oldHash = null;
            long? oldBytes = null;
            if (exists)
            {
                oldBytes = new FileInfo(targetPath).Length;
                if (oldBytes <= 0) throw new InvalidDataException("Existing component is empty");
                oldHash = ServiceUpdateValidation.HashFile(targetPath);
            }
            result.Add(new ServiceUpdateComponentJournal(
                component,
                paths.StagedPath(request.StagingDirectory, component.FileName),
                paths.BackupPath(request.OperationId, component.FileName),
                exists,
                oldHash,
                oldBytes,
                BackedUp: false,
                Replaced: false));
        }
        return result.ToArray();
    }

    internal static void CleanupAfterConfirmation(ServiceUpdatePaths paths, ServiceUpdateJournal journal)
    {
        TryDeleteFile(paths.RequestPath(journal.OperationId));
        CleanupBackup(paths, journal);
        try
        {
            ServiceUpdateValidation.EnsureNoReparseChain(journal.InstallDirectory, journal.StagingDirectory);
            foreach (var component in journal.Components) TryDeleteFile(component.StagedPath);
            if (Directory.Exists(journal.StagingDirectory))
            {
                ServiceUpdateValidation.EnsureNotReparse(journal.StagingDirectory);
                if (!Directory.EnumerateFileSystemEntries(journal.StagingDirectory).Any())
                    Directory.Delete(journal.StagingDirectory);
            }
        }
        catch (Exception error) when (error is IOException or InvalidDataException or UnauthorizedAccessException)
        {
        }
    }

    internal static void CleanupBackup(ServiceUpdatePaths paths, ServiceUpdateJournal journal)
    {
        try
        {
            ServiceUpdateValidation.EnsureNotReparse(paths.BackupsDirectory);
            var directory = paths.BackupDirectory(journal.OperationId);
            ServiceUpdateValidation.EnsureNoReparseChain(paths.WorkerDirectory, directory);
            if (!Directory.Exists(directory)) return;
            foreach (var component in journal.Components) TryDeleteFile(component.BackupPath);
            if (!Directory.EnumerateFileSystemEntries(directory).Any()) Directory.Delete(directory);
        }
        catch (Exception error) when (error is IOException or InvalidDataException or UnauthorizedAccessException)
        {
        }
    }

    private static void TryDeleteFile(string path)
    {
        try
        {
            ServiceUpdateValidation.EnsureNotReparse(path);
            if (File.Exists(path)) File.Delete(path);
        }
        catch (Exception error) when (error is IOException or InvalidDataException or UnauthorizedAccessException)
        {
        }
    }

    internal static void TryWriteStartupResult(string installDirectory, string value,
        string? reason = null, string? detail = null, Guid? attemptId = null)
    {
        try
        {
            UpdateIpcProtocol.WriteStartupOutcome(installDirectory, value, reason, detail, attemptId);
        }
        catch (Exception error) when (error is IOException or InvalidDataException or UnauthorizedAccessException)
        {
        }
    }

    internal static void TryWriteProgress(string installDirectory, Guid operationId, string releaseId,
        string stage, string? result, bool closeClient, string? reason = null, string? detail = null)
    {
        try
        {
            new UpdateProgress(operationId, stage, releaseId, Result: result, CloseClient: closeClient,
                ServiceUpdate: true, Reason: reason, Detail: detail).Write(installDirectory);
        }
        catch (Exception error) when (error is IOException or InvalidDataException or UnauthorizedAccessException)
        {
        }
    }

    internal static bool IsExpectedError(Exception error) =>
        error is IOException or InvalidDataException or UnauthorizedAccessException or TimeoutException
            or InvalidOperationException or Win32Exception or JsonException or CryptographicException;
}
