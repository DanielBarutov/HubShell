using System.ComponentModel;
using System.Diagnostics;
using System.Text.Json;

namespace GameClub.Client.Infrastructure.Updates;

public sealed class ServiceUpdateWorker
{
    private readonly ServiceUpdatePaths _paths;
    private readonly IServiceControl _services;
    private readonly Action<string>? _log;

    public ServiceUpdateWorker(ServiceUpdatePaths paths, IServiceControl services, Action<string>? log = null)
    {
        _paths = paths;
        _services = services;
        _log = log;
    }

    public TimeSpan ServiceTimeout { get; init; } = TimeSpan.FromSeconds(30);
    public TimeSpan ConfirmationTimeout { get; init; } = TimeSpan.FromSeconds(60);
    public TimeSpan PollInterval { get; init; } = TimeSpan.FromMilliseconds(250);

    public async Task<string> ApplyAsync(Guid operationId, CancellationToken cancellationToken)
    {
        var clock = Stopwatch.StartNew();
        if (operationId == Guid.Empty) throw new InvalidDataException("Invalid operation id");
        var request = ServiceUpdateFiles.ReadRequest(_paths, operationId);
        EnsureNoUnfinishedJournal();
        var installedBefore = request.InstalledState ?? ServiceUpdateFiles.ReadInstalled(_paths);
        ServiceUpdateValidation.ValidateInstalled(installedBefore);
        ServiceUpdateValidation.ValidateCompatibility(request.Components, installedBefore);
        ServiceUpdateFiles.ValidateStagedFiles(request);
        var components = ServiceUpdateFiles.BuildComponentJournals(_paths, request);
        var journal = new ServiceUpdateJournal(operationId, request.ReleaseId, request.Source,
            request.OldWatchdogReleaseId, request.InstallDirectory, request.StagingDirectory,
            components, installedBefore, request.CloseClient, ServiceUpdateJournalStages.Prepared, null);
        ServiceUpdateFiles.WriteJournal(_paths, journal);
        ServiceUpdateFiles.TryWriteProgress(request.InstallDirectory, operationId, request.ReleaseId,
            ServiceUpdateProgressStages.StopService, null, request.CloseClient);

        journal = journal with { Stage = ServiceUpdateJournalStages.Backup };
        ServiceUpdateFiles.WriteJournal(_paths, journal);
        try
        {
            journal = BackupComponents(journal);
        }
        catch (Exception error) when (ServiceUpdateFiles.IsExpectedError(error)
            && !cancellationToken.IsCancellationRequested)
        {
            return PreStopFailure(journal, ServiceUpdateReasons.BackupFailed, clock);
        }

        journal = journal with { Stage = ServiceUpdateJournalStages.Stopping };
        ServiceUpdateFiles.WriteJournal(_paths, journal);
        var stopFailure = await StopServiceAndWaitAsync(cancellationToken);
        if (stopFailure is not null)
        {
            var stopped = journal with { Stage = ServiceUpdateJournalStages.RolledBack, Reason = stopFailure };
            try { ServiceUpdateFiles.WriteJournal(_paths, stopped); }
            catch (Exception error) when (ServiceUpdateFiles.IsExpectedError(error)) { }
            ServiceUpdateFiles.CleanupBackup(_paths, journal);
            ServiceUpdateFiles.TryWriteStartupResult(journal.InstallDirectory, ServiceUpdateOutcomes.Unavailable);
            ServiceUpdateFiles.TryWriteProgress(journal.InstallDirectory, journal.OperationId, journal.ReleaseId,
                ServiceUpdateProgressStages.StopService, ServiceUpdateOutcomes.Unavailable, journal.CloseClient);
            WriteResultLog(journal, journal.Source, ServiceUpdateProgressStages.StopService,
                ServiceUpdateOutcomes.Unavailable, stopFailure, clock.ElapsedMilliseconds);
            return ServiceUpdateOutcomes.Unavailable;
        }

        try
        {
            journal = ReplaceComponents(journal);
        }
        catch (OperationCanceledException) when (cancellationToken.IsCancellationRequested)
        {
            throw;
        }
        catch (Exception error) when (ServiceUpdateFiles.IsExpectedError(error))
        {
            return await RollbackAsync(journal, ServiceUpdateReasons.ReplaceFailed, clock,
                journal.Source, cancellationToken);
        }

        ServiceUpdateFiles.TryWriteProgress(journal.InstallDirectory, journal.OperationId, journal.ReleaseId,
            ServiceUpdateProgressStages.StartService, null, journal.CloseClient);
        try
        {
            var startFailure = await StartServiceAndWaitRunningAsync(cancellationToken);
            if (startFailure is not null)
                return await RollbackAsync(journal, startFailure, clock, journal.Source, cancellationToken);
            journal = journal with { Stage = ServiceUpdateJournalStages.Verifying };
            ServiceUpdateFiles.WriteJournal(_paths, journal);
            ServiceUpdateFiles.TryWriteProgress(journal.InstallDirectory, journal.OperationId, journal.ReleaseId,
                ServiceUpdateProgressStages.Launch, null, journal.CloseClient);
            if (!await WaitForReadyAsync(journal, cancellationToken))
                return await RollbackAsync(journal, ServiceUpdateReasons.ReadyTimeout, clock,
                    journal.Source, cancellationToken);
            return await CompleteSuccessAsync(journal, clock, journal.Source);
        }
        catch (OperationCanceledException) when (cancellationToken.IsCancellationRequested)
        {
            throw;
        }
        catch (Exception error) when (ServiceUpdateFiles.IsExpectedError(error))
        {
            return await RollbackAsync(journal, ServiceUpdateReasons.FinalizeFailed, clock,
                journal.Source, cancellationToken);
        }
    }

    public async Task<string> RecoverAsync(CancellationToken cancellationToken)
    {
        var clock = Stopwatch.StartNew();
        if (!File.Exists(_paths.JournalPath)) return ServiceUpdateOutcomes.Current;
        var journal = ServiceUpdateFiles.ReadJournal(_paths);
        if (journal.Stage is ServiceUpdateJournalStages.Completed or ServiceUpdateJournalStages.RolledBack)
            return ServiceUpdateOutcomes.Current;

        if (!TargetsIntact(journal))
            return await RollbackAsync(journal, ServiceUpdateReasons.TargetMismatch, clock,
                ServiceUpdateProtocol.SourceRecovery, cancellationToken);

        try
        {
            bool running;
            try
            {
                running = await _services.GetStatusAsync(cancellationToken) == ServiceUpdateServiceStatus.Running;
            }
            catch (Exception error) when (IsServiceError(error))
            {
                running = false;
            }
            if (!running)
            {
                var startFailure = await StartServiceAndWaitRunningAsync(cancellationToken);
                if (startFailure is not null)
                    return await RollbackAsync(journal, startFailure, clock,
                        ServiceUpdateProtocol.SourceRecovery, cancellationToken);
            }
            if (!await WaitForReadyAsync(journal, cancellationToken))
                return await RollbackAsync(journal, ServiceUpdateReasons.ReadyTimeout, clock,
                    ServiceUpdateProtocol.SourceRecovery, cancellationToken);
            return await CompleteSuccessAsync(journal, clock, ServiceUpdateProtocol.SourceRecovery);
        }
        catch (OperationCanceledException) when (cancellationToken.IsCancellationRequested)
        {
            throw;
        }
        catch (Exception error) when (ServiceUpdateFiles.IsExpectedError(error))
        {
            return await RollbackAsync(journal, ServiceUpdateReasons.FinalizeFailed, clock,
                ServiceUpdateProtocol.SourceRecovery, cancellationToken);
        }
    }

    private void EnsureNoUnfinishedJournal()
    {
        if (!File.Exists(_paths.JournalPath)) return;
        var existing = ServiceUpdateFiles.ReadJournal(_paths);
        if (existing.Stage is not (ServiceUpdateJournalStages.Completed or ServiceUpdateJournalStages.RolledBack))
            throw new InvalidDataException("Another service update is in progress");
    }

    private ServiceUpdateJournal BackupComponents(ServiceUpdateJournal journal)
    {
        ServiceUpdateValidation.EnsureDirectory(_paths.BackupsDirectory);
        ServiceUpdateValidation.EnsureNoReparseChain(_paths.WorkerDirectory, _paths.BackupsDirectory);
        var backupDirectory = _paths.BackupDirectory(journal.OperationId);
        ServiceUpdateValidation.EnsureDirectory(backupDirectory);
        ServiceUpdateValidation.EnsureNoReparseChain(_paths.WorkerDirectory, backupDirectory);
        var components = journal.Components.ToArray();
        for (var index = 0; index < components.Length; index++)
        {
            var component = components[index];
            var targetPath = Path.Combine(journal.InstallDirectory, component.Target.FileName);
            ServiceUpdateValidation.EnsureNotReparse(targetPath);
            if (Directory.Exists(targetPath)) throw new InvalidDataException("Target component is a directory");
            if (component.ExistedBefore)
            {
                if (!File.Exists(targetPath))
                    throw new InvalidDataException("Target component is missing before backup");
                if (new FileInfo(targetPath).Length != component.OldBytes
                    || ServiceUpdateValidation.HashFile(targetPath) != component.OldSha256)
                    throw new InvalidDataException("Target component changed before backup");
                ServiceUpdateValidation.CopyDurable(targetPath, component.BackupPath);
                if (new FileInfo(component.BackupPath).Length != component.OldBytes
                    || ServiceUpdateValidation.HashFile(component.BackupPath) != component.OldSha256)
                    throw new InvalidDataException("Backup verification failed");
            }
            else if (File.Exists(targetPath))
            {
                throw new InvalidDataException("Target component appeared before backup");
            }
            components[index] = component with { BackedUp = true };
            journal = journal with { Components = components };
            ServiceUpdateFiles.WriteJournal(_paths, journal);
        }
        return journal;
    }

    private ServiceUpdateJournal ReplaceComponents(ServiceUpdateJournal journal)
    {
        ServiceUpdateFiles.TryWriteProgress(journal.InstallDirectory, journal.OperationId, journal.ReleaseId,
            ServiceUpdateProgressStages.Install, null, journal.CloseClient);
        journal = journal with { Stage = ServiceUpdateJournalStages.Replacing, Reason = null };
        ServiceUpdateFiles.WriteJournal(_paths, journal);
        var components = journal.Components.ToArray();
        for (var index = 0; index < components.Length; index++)
        {
            var component = components[index];
            var targetPath = Path.Combine(journal.InstallDirectory, component.Target.FileName);
            ServiceUpdateValidation.EnsureNotReparse(targetPath);
            if (Directory.Exists(targetPath)) throw new InvalidDataException("Target component is a directory");
            InstallVerifiedFile(component.StagedPath, component.Target.Sha256,
                component.Target.Bytes, targetPath);
            components[index] = component with { Replaced = true };
            journal = journal with { Components = components };
            ServiceUpdateFiles.WriteJournal(_paths, journal);
        }
        journal = journal with { Stage = ServiceUpdateJournalStages.Starting };
        ServiceUpdateFiles.WriteJournal(_paths, journal);
        return journal;
    }

    private string PreStopFailure(ServiceUpdateJournal journal, string reason, Stopwatch clock)
    {
        try
        {
            ServiceUpdateFiles.WriteJournal(_paths,
                journal with { Stage = ServiceUpdateJournalStages.RolledBack, Reason = reason });
        }
        catch (Exception error) when (ServiceUpdateFiles.IsExpectedError(error))
        {
        }
        ServiceUpdateFiles.CleanupBackup(_paths, journal);
        ServiceUpdateFiles.TryWriteStartupResult(journal.InstallDirectory, ServiceUpdateOutcomes.Unavailable);
        ServiceUpdateFiles.TryWriteProgress(journal.InstallDirectory, journal.OperationId, journal.ReleaseId,
            ServiceUpdateProgressStages.StopService, ServiceUpdateOutcomes.Unavailable, journal.CloseClient);
        WriteResultLog(journal, journal.Source, ServiceUpdateProgressStages.StopService,
            ServiceUpdateOutcomes.Unavailable, reason, clock.ElapsedMilliseconds);
        return ServiceUpdateOutcomes.Unavailable;
    }

    private async Task<string> CompleteSuccessAsync(ServiceUpdateJournal journal, Stopwatch clock, string sourceName)
    {
        ServiceUpdateFiles.WriteInstalled(_paths, ServiceUpdateFiles.BuildInstalledAfter(journal));
        ServiceUpdateFiles.TryWriteStartupResult(journal.InstallDirectory, ServiceUpdateOutcomes.Updated);
        ServiceUpdateFiles.TryWriteProgress(journal.InstallDirectory, journal.OperationId, journal.ReleaseId,
            ServiceUpdateProgressStages.Completed, ServiceUpdateOutcomes.Updated, journal.CloseClient);
        journal = journal with { Stage = ServiceUpdateJournalStages.Completed, Reason = ServiceUpdateReasons.ServiceReady };
        ServiceUpdateFiles.WriteJournal(_paths, journal);
        WriteResultLog(journal, sourceName, ServiceUpdateJournalStages.Completed,
            ServiceUpdateOutcomes.Updated, ServiceUpdateReasons.ServiceReady, clock.ElapsedMilliseconds);
        ServiceUpdateFiles.CleanupAfterConfirmation(_paths, journal);
        return await Task.FromResult(ServiceUpdateOutcomes.Updated);
    }

    private async Task<string> RollbackAsync(ServiceUpdateJournal journal, string reason, Stopwatch clock,
        string sourceName, CancellationToken cancellationToken)
    {
        ServiceUpdateFiles.TryWriteProgress(journal.InstallDirectory, journal.OperationId, journal.ReleaseId,
            ServiceUpdateProgressStages.Rollback, null, journal.CloseClient);
        try
        {
            journal = journal with { Stage = ServiceUpdateJournalStages.RollingBack, Reason = reason };
            ServiceUpdateFiles.WriteJournal(_paths, journal);
            var stopFailure = await StopServiceAndWaitAsync(cancellationToken);
            if (stopFailure is not null)
                throw new InvalidDataException("Service could not be stopped for rollback");
            var components = journal.Components.ToArray();
            for (var index = 0; index < components.Length; index++)
            {
                var component = components[index];
                var targetPath = Path.Combine(journal.InstallDirectory, component.Target.FileName);
                if (component.ExistedBefore)
                {
                    var oldSha256 = component.OldSha256!;
                    var oldBytes = component.OldBytes!.Value;
                    if (!FileMatches(targetPath, oldSha256, oldBytes))
                    {
                        ServiceUpdateValidation.EnsureNotReparse(_paths.BackupsDirectory);
                        ServiceUpdateValidation.EnsureNoReparseChain(_paths.WorkerDirectory,
                            _paths.BackupDirectory(journal.OperationId));
                        if (!File.Exists(component.BackupPath))
                            throw new InvalidDataException("Service update backup is missing");
                        ServiceUpdateValidation.EnsureNotReparse(component.BackupPath);
                        if (new FileInfo(component.BackupPath).Length != oldBytes
                            || ServiceUpdateValidation.HashFile(component.BackupPath) != oldSha256)
                            throw new InvalidDataException("Service update backup verification failed");
                        InstallVerifiedFile(component.BackupPath, oldSha256, oldBytes, targetPath);
                    }
                    if (!FileMatches(targetPath, oldSha256, oldBytes))
                        throw new InvalidDataException("Restored component verification failed");
                }
                else
                {
                    if (Directory.Exists(targetPath))
                        throw new InvalidDataException("Unexpected directory at target path");
                    if (File.Exists(targetPath))
                    {
                        ServiceUpdateValidation.EnsureNotReparse(targetPath);
                        File.Delete(targetPath);
                    }
                }
                components[index] = component with { Replaced = false };
                journal = journal with { Components = components };
                ServiceUpdateFiles.WriteJournal(_paths, journal);
            }
            var startFailure = await StartServiceAndWaitRunningAsync(cancellationToken);
            if (startFailure is not null)
                throw new InvalidDataException("Restored service could not be started");
            ServiceUpdateFiles.TryWriteStartupResult(journal.InstallDirectory, ServiceUpdateOutcomes.RolledBack);
            ServiceUpdateFiles.TryWriteProgress(journal.InstallDirectory, journal.OperationId, journal.ReleaseId,
                ServiceUpdateProgressStages.RolledBack, ServiceUpdateOutcomes.RolledBack, journal.CloseClient);
            journal = journal with { Stage = ServiceUpdateJournalStages.RolledBack, Reason = reason };
            ServiceUpdateFiles.WriteJournal(_paths, journal);
            WriteResultLog(journal, sourceName, ServiceUpdateJournalStages.RolledBack,
                ServiceUpdateOutcomes.RolledBack, reason, clock.ElapsedMilliseconds);
            ServiceUpdateFiles.CleanupBackup(_paths, journal);
            return ServiceUpdateOutcomes.RolledBack;
        }
        catch (OperationCanceledException) when (cancellationToken.IsCancellationRequested)
        {
            throw;
        }
        catch (Exception error) when (ServiceUpdateFiles.IsExpectedError(error) || error is OperationCanceledException)
        {
            try
            {
                ServiceUpdateFiles.TryWriteProgress(journal.InstallDirectory, journal.OperationId,
                    journal.ReleaseId, ServiceUpdateProgressStages.Rollback,
                    ServiceUpdateOutcomes.Failed, journal.CloseClient);
                ServiceUpdateFiles.WriteJournal(_paths,
                    journal with { Stage = ServiceUpdateJournalStages.Failed,
                        Reason = ServiceUpdateReasons.RollbackFailed });
            }
            catch (Exception writeError) when (ServiceUpdateFiles.IsExpectedError(writeError))
            {
            }
            WriteResultLog(journal, sourceName, ServiceUpdateJournalStages.Failed,
                ServiceUpdateOutcomes.Failed, ServiceUpdateReasons.RollbackFailed, clock.ElapsedMilliseconds);
            return ServiceUpdateOutcomes.Failed;
        }
    }

    private bool TargetsIntact(ServiceUpdateJournal journal)
    {
        foreach (var component in journal.Components)
        {
            var targetPath = Path.Combine(journal.InstallDirectory, component.Target.FileName);
            if (!FileMatches(targetPath, component.Target.Sha256, component.Target.Bytes)) return false;
        }
        return true;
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

    private async Task<string?> StopServiceAndWaitAsync(CancellationToken cancellationToken)
    {
        using var deadline = CancellationTokenSource.CreateLinkedTokenSource(cancellationToken);
        deadline.CancelAfter(ServiceTimeout);
        try
        {
            var stopRequested = false;
            while (true)
            {
                var status = await _services.GetStatusAsync(deadline.Token);
                if (status == ServiceUpdateServiceStatus.Stopped) return null;
                if (!stopRequested && status != ServiceUpdateServiceStatus.StopPending)
                {
                    await _services.StopAsync(deadline.Token);
                    stopRequested = true;
                    continue;
                }
                await Task.Delay(PollInterval, deadline.Token);
            }
        }
        catch (OperationCanceledException) when (!cancellationToken.IsCancellationRequested)
        {
            return ServiceUpdateReasons.StopTimeout;
        }
        catch (Exception error) when (IsServiceError(error))
        {
            return ServiceUpdateReasons.StopFailed;
        }
    }

    private async Task<string?> StartServiceAndWaitRunningAsync(CancellationToken cancellationToken)
    {
        using var deadline = CancellationTokenSource.CreateLinkedTokenSource(cancellationToken);
        deadline.CancelAfter(ServiceTimeout);
        try
        {
            var startRequested = false;
            while (true)
            {
                var status = await _services.GetStatusAsync(deadline.Token);
                if (status == ServiceUpdateServiceStatus.Running) return null;
                if (!startRequested && status == ServiceUpdateServiceStatus.Stopped)
                {
                    await _services.StartAsync(deadline.Token);
                    startRequested = true;
                    continue;
                }
                await Task.Delay(PollInterval, deadline.Token);
            }
        }
        catch (OperationCanceledException) when (!cancellationToken.IsCancellationRequested)
        {
            return ServiceUpdateReasons.StartTimeout;
        }
        catch (Exception error) when (IsServiceError(error))
        {
            return ServiceUpdateReasons.StartFailed;
        }
    }

    private async Task<bool> WaitForReadyAsync(ServiceUpdateJournal journal, CancellationToken cancellationToken)
    {
        using var deadline = CancellationTokenSource.CreateLinkedTokenSource(cancellationToken);
        deadline.CancelAfter(ConfirmationTimeout);
        try
        {
            while (true)
            {
                var ready = ServiceUpdateFiles.TryReadReady(_paths);
                if (ready is not null && ServiceUpdateValidation.ReadyMatches(ready, journal)) return true;
                await Task.Delay(PollInterval, deadline.Token);
            }
        }
        catch (OperationCanceledException) when (!cancellationToken.IsCancellationRequested)
        {
            return false;
        }
    }

    private static void InstallVerifiedFile(string sourcePath, string expectedSha256, long expectedBytes,
        string destinationPath)
    {
        if (!File.Exists(sourcePath)) throw new InvalidDataException("Verified component source is missing");
        ServiceUpdateValidation.EnsureNotReparse(sourcePath);
        if (new FileInfo(sourcePath).Length != expectedBytes
            || ServiceUpdateValidation.HashFile(sourcePath) != expectedSha256)
            throw new InvalidDataException("Verified component source does not match");
        var directory = Path.GetDirectoryName(destinationPath)
            ?? throw new InvalidDataException("Invalid target component path");
        ServiceUpdateValidation.EnsureDirectory(directory);
        ServiceUpdateValidation.EnsureNotReparse(destinationPath);
        var temporary = destinationPath + ".service-new";
        ServiceUpdateValidation.EnsureNotReparse(temporary);
        try
        {
            using (var input = new FileStream(sourcePath, FileMode.Open, FileAccess.Read, FileShare.Read))
            using (var output = new FileStream(temporary, FileMode.Create, FileAccess.Write, FileShare.None))
            {
                input.CopyTo(output);
                output.Flush(flushToDisk: true);
            }
            if (new FileInfo(temporary).Length != expectedBytes
                || ServiceUpdateValidation.HashFile(temporary) != expectedSha256)
                throw new InvalidDataException("Temporary component verification failed");
            File.Move(temporary, destinationPath, overwrite: true);
            if (new FileInfo(destinationPath).Length != expectedBytes
                || ServiceUpdateValidation.HashFile(destinationPath) != expectedSha256)
                throw new InvalidDataException("Replaced component verification failed");
        }
        finally
        {
            try
            {
                ServiceUpdateValidation.EnsureNotReparse(temporary);
                if (File.Exists(temporary)) File.Delete(temporary);
            }
            catch (Exception error) when (error is IOException or InvalidDataException or UnauthorizedAccessException)
            {
            }
        }
    }

    private static bool IsServiceError(Exception error) =>
        error is Win32Exception or InvalidOperationException or IOException or UnauthorizedAccessException
            or TimeoutException;

    private void WriteResultLog(ServiceUpdateJournal journal, string sourceName, string stage,
        string result, string reason, long elapsedMs)
    {
        var line = FormattableString.Invariant(
            $"update_result attempt_id={journal.OperationId:N} watchdog={ServiceUpdateLog.SafeRelease(journal.OldWatchdogReleaseId)} target={ServiceUpdateLog.SafeRelease(journal.ReleaseId)} source={sourceName} stage={stage} result={result} reason={reason} elapsed_ms={elapsedMs}");
        try { _log?.Invoke(line); }
        catch
        {
            // Event Log failures must not change the update outcome.
        }
    }
}
