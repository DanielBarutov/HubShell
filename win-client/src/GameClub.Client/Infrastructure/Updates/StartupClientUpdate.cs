using System.ComponentModel;
using System.Diagnostics;
using System.Security.Cryptography;
using System.Text.Json;

namespace GameClub.Client.Infrastructure.Updates;

/// <summary>One startup attempt while the platform owns exclusive access to the GUI launch.</summary>
internal sealed class StartupClientUpdate
{
    private readonly string _directory;
    private readonly ClientReleaseSource _source;
    private readonly ClientUpdateStateStore _state;
    private readonly ClientExecutableInstaller _installer;
    private readonly ServiceUpdatePaths? _servicePaths;

    internal StartupClientUpdate(string directory, ClientReleaseSource source, ServiceUpdatePaths? servicePaths = null)
    {
        _directory = directory;
        _source = source;
        _state = new(directory);
        _installer = new(directory, _state);
        _servicePaths = servicePaths;
    }

    internal TimeSpan DownloadTimeout { get; set; } = TimeSpan.FromSeconds(30);
    internal bool WorkerOwnedResult { get; private set; }
    internal string? LastReason { get; private set; }
    internal string? LastDetail { get; private set; }

    private void SetReason(string? reason, string? detail = null)
    {
        LastReason = reason;
        LastDetail = UpdatePreflight.NormalizeDetail(detail);
    }

    internal static async Task<string> RunWithStartupRetriesAsync(
        Func<CancellationToken, Task<string>> check,
        Func<TimeSpan, CancellationToken, Task> delay,
        CancellationToken token, bool manual = false)
    {
        // The console user can be ready before the network is ready after boot.
        if (!manual)
            await delay(TimeSpan.FromSeconds(10), token);
        for (var attempt = 1; ; attempt++)
        {
            var result = await check(token);
            if (attempt == 3 || (result != UpdatePreflight.ServerUnavailable && (manual || result != "unavailable")))
                return result;

            await delay(TimeSpan.FromSeconds(5), token);
        }
    }

    internal async Task<string> RunAsync(Func<CancellationToken, Task<bool>> canReplace,
        Func<ClientReleaseManifest, CancellationToken, Task<bool>> startAndCheck,
        Func<CancellationToken, Task> stopCandidate, CancellationToken token,
        Func<ClientUpdateJournal, CancellationToken, Task<bool>>? beforeInstall = null,
        Action<string, string, long, long>? progress = null,
        Action<string, string>? diagnosticStage = null,
        Func<bool>? ensureWorkerReady = null,
        string? oldWatchdogReleaseId = null,
        bool manual = false,
        Action<string, string, long, long, bool>? serviceProgress = null,
        Action<Guid>? operationCallback = null)
    {
        WorkerOwnedResult = false;
        LastReason = null;
        LastDetail = null;
        string Outcome(string result, string? reason, string? detail = null)
        {
            SetReason(reason, detail);
            return result;
        }
        void Report(string stage, string release, long downloaded, long total, bool serviceUpdate)
        {
            if (serviceProgress is not null) serviceProgress(stage, release, downloaded, total, serviceUpdate);
            else progress?.Invoke(stage, release, downloaded, total);
        }

        var previous = _state.Read();
        if (previous is { Startup: false, Blocked: true })
            return Outcome(UpdatePreflight.Deferred, UpdatePreflight.LegacyUpdatePending);
        if (previous is { Startup: true, Blocked: true })
        {
            diagnosticStage?.Invoke("recovery", previous.ReleaseId);
            await stopCandidate(token);
            RestorePrevious(previous);
            return Outcome(UpdatePreflight.RolledBack, UpdatePreflight.InterruptedUpdate,
                $"stage={previous.Stage}");
        }

        using var download = CancellationTokenSource.CreateLinkedTokenSource(token);
        download.CancelAfter(DownloadTimeout);
        ClientReleaseManifest manifest;
        string staged;
        try
        {
            manifest = await _source.LoadCurrentManifestAsync(download.Token);
            var changes = ServiceUpdatePlanner.FindChanges(_directory, manifest);
            if (!changes.Any) return Outcome(UpdatePreflight.Current, UpdatePreflight.Current);
            var paths = _servicePaths ?? new ServiceUpdatePaths(ServiceUpdatePlanner.DefaultWorkerDirectory());
            var installedState = ServiceUpdateFiles.ReadInstalled(paths);
            ClientPackageCompatibility.EnsureCompatible(manifest, installedState);
            if (changes.RequiresServiceUpdate)
            {
                try
                {
                    if (ServiceUpdatePlanner.HasUnfinishedJournal(paths, out var journalStage))
                        return Outcome(UpdatePreflight.Deferred, UpdatePreflight.ServiceUpdatePending,
                            $"stage={journalStage}");
                }
                catch (Exception error) when (!token.IsCancellationRequested &&
                    ServiceUpdateFiles.IsExpectedError(error))
                {
                    return Outcome(UpdatePreflight.Unavailable, UpdatePreflight.ServiceUpdatePending,
                        UpdateDetail.Error(error));
                }
                if (ensureWorkerReady is not null && !ensureWorkerReady())
                    return Outcome(UpdatePreflight.Unavailable, UpdatePreflight.ServiceUpdateUnavailable);
                var installDirectory = ServiceUpdatePlanner.NormalizeDirectory(_directory);
                var stagingDirectory = Path.Combine(installDirectory, ServiceUpdatePlanner.StagingDirectoryName);
                var operationId = Guid.NewGuid();
                operationCallback?.Invoke(operationId);
                Report("download", manifest.ReleaseId, 0, manifest.ArchiveBytes, true);
                await _source.StageComponentsAsync(manifest, stagingDirectory, download.Token,
                    (bytes, total) => Report("download", manifest.ReleaseId, bytes, total, true),
                    () => Report("verify", manifest.ReleaseId, 0, 0, true));
                Report("ready", manifest.ReleaseId, 0, 0, true);
                diagnosticStage?.Invoke("preflight", manifest.ReleaseId);
                if (!await canReplace(token)) return "deferred";
                diagnosticStage?.Invoke("replace", manifest.ReleaseId);
                return await RunServiceUpdateAsync(manifest, paths, installDirectory, stagingDirectory,
                    installedState, manual, oldWatchdogReleaseId, operationId, token, beforeInstall, Report);
            }
            Report("download", manifest.ReleaseId, 0, manifest.ArchiveBytes, false);
            staged = await _source.StageAsync(manifest, Path.Combine(_directory, ".startup-update"), download.Token,
                (bytes, total) => Report("download", manifest.ReleaseId, bytes, total, false),
                () => Report("verify", manifest.ReleaseId, 0, 0, false));
            Report("ready", manifest.ReleaseId, 0, 0, false);
            diagnosticStage?.Invoke("preflight", manifest.ReleaseId);
            if (!await canReplace(token))
                return "deferred";
        }
        catch (Exception error) when (!token.IsCancellationRequested &&
            error is HttpRequestException or IOException or InvalidDataException or CryptographicException or JsonException
                or OperationCanceledException or KeyNotFoundException or InvalidOperationException)
        {
            return Outcome(UpdatePreflight.Unavailable, UpdatePreflight.ReleaseUnavailable,
                UpdateDetail.FromException(error));
        }

        var operation = Guid.NewGuid();
        diagnosticStage?.Invoke("replace", manifest.ReleaseId);
        var journal = new ClientUpdateJournal(operation, operation, manifest.ReleaseId,
            manifest.ExecutableSha256, "closing", true, ClientExecutableInstaller.Hash(_installer.ExecutablePath),
            Startup: true);
        _state.Write(journal);

        try
        {
            if (beforeInstall is not null)
                Report("close", manifest.ReleaseId, 0, 0, false);
            if (beforeInstall is not null && !await beforeInstall(journal, token))
            {
                _state.Write(journal with { Stage = "deferred", Blocked = false });
                return "deferred";
            }
            Report("install", manifest.ReleaseId, 0, 0, false);
            journal = _installer.Install(staged, manifest, journal);
            using var health = CancellationTokenSource.CreateLinkedTokenSource(token);
            health.CancelAfter(TimeSpan.FromSeconds(30));
            Report("launch", manifest.ReleaseId, 0, 0, false);
            if (await startAndCheck(manifest, health.Token))
            {
                _state.Write(journal with { Stage = "completed", Blocked = false });
                return Outcome(UpdatePreflight.Updated, UpdatePreflight.ClientReady);
            }
        }
        catch (Exception error) when (!token.IsCancellationRequested &&
            error is IOException or InvalidDataException or OperationCanceledException or InvalidOperationException
                or Win32Exception or TimeoutException)
        {
            // Recover from the last durable stage below, including interrupted file replacement.
            SetReason(UpdatePreflight.ReplaceFailed, UpdateDetail.FromException(error));
        }

        Report("rollback", manifest.ReleaseId, 0, 0, false);
        await stopCandidate(token);
        RestorePrevious(_state.Read() ?? journal);
        return "rolled_back";
    }

    private async Task<string> RunServiceUpdateAsync(
        ClientReleaseManifest manifest, ServiceUpdatePaths paths, string installDirectory,
        string stagingDirectory, InstalledComponentsState? installedState, bool manual,
        string? oldWatchdogReleaseId, Guid operationId, CancellationToken token,
        Func<ClientUpdateJournal, CancellationToken, Task<bool>>? beforeInstall,
        Action<string, string, long, long, bool> report)
    {
        ClientUpdateJournal? temporaryJournal = null;
        var clientStateTouched = false;
        var workerStarted = false;
        try
        {
            if (manual)
            {
                if (beforeInstall is null) return "deferred";
                var target = manifest.GuiComponent ?? manifest.Components[0];
                temporaryJournal = new ClientUpdateJournal(operationId, operationId, manifest.ReleaseId,
                    target.Sha256, "closing", true, target.Sha256, Startup: true);
                _state.Write(temporaryJournal);
                clientStateTouched = true;
                report("close", manifest.ReleaseId, 0, 0, true);
                bool ready;
                try
                {
                    ready = await beforeInstall(temporaryJournal, token);
                }
                catch (Exception error) when (error is not OperationCanceledException || !token.IsCancellationRequested)
                {
                    if (error is not (IOException or InvalidDataException or TimeoutException or Win32Exception
                        or InvalidOperationException or OperationCanceledException))
                        throw;
                    SetReason(UpdatePreflight.CloseFailed, UpdateDetail.FromException(error));
                    ready = false;
                }
                if (!ready) return "deferred";
                ClearClientState(temporaryJournal);
                clientStateTouched = false;
                temporaryJournal = null;
            }
            var source = manual ? ServiceUpdateProtocol.SourceManual : ServiceUpdateProtocol.SourceStartup;
            var request = ServiceUpdatePlanner.BuildRequest(manifest, installDirectory, stagingDirectory,
                installedState, source, manual,
                oldWatchdogReleaseId ?? UpdateIpcProtocol.ReleaseId(typeof(StartupClientUpdate).Assembly),
                operationId);
            ServiceUpdateFiles.WriteRequest(paths, request);
            Process worker;
            try
            {
                worker = ServiceUpdatePlanner.StartApply(paths, operationId);
            }
            catch (Exception error) when (error is Win32Exception or InvalidOperationException or IOException
                or UnauthorizedAccessException)
            {
                SetReason(UpdatePreflight.ServiceUpdateUnavailable, UpdateDetail.FromException(error));
                return ServiceUpdateOutcomes.Unavailable;
            }
            workerStarted = true;
            WorkerOwnedResult = true;
            try
            {
                await worker.WaitForExitAsync(token);
            }
            finally
            {
                worker.Dispose();
            }
            // The worker only exits before stopping the service on a pre-stop failure and owns its result record.
            return ServiceUpdateOutcomes.Unavailable;
        }
        catch (Exception error) when (!token.IsCancellationRequested && ServiceUpdateFiles.IsExpectedError(error))
        {
            SetReason(UpdatePreflight.ServiceUpdateUnavailable, UpdateDetail.FromException(error));
            return ServiceUpdateOutcomes.Unavailable;
        }
        finally
        {
            if (clientStateTouched && temporaryJournal is not null)
                ClearClientState(temporaryJournal);
            if (!workerStarted)
                ServiceUpdatePlanner.TryDeleteRequest(paths, operationId);
        }
    }

    private void ClearClientState(ClientUpdateJournal journal)
    {
        try
        {
            var path = Path.Combine(_directory, ".client-update.json");
            if (File.Exists(path))
            {
                if ((File.GetAttributes(path) & FileAttributes.ReparsePoint) != 0)
                    throw new InvalidDataException("Update journal cannot be a link");
                File.Delete(path);
            }
            return;
        }
        catch (Exception error) when (error is IOException or InvalidDataException or UnauthorizedAccessException)
        {
        }
        try
        {
            _state.Write(journal with { Stage = "deferred", Blocked = false });
        }
        catch (Exception error) when (error is IOException or InvalidDataException or UnauthorizedAccessException
            or JsonException)
        {
        }
    }

    private void RestorePrevious(ClientUpdateJournal journal)
    {
        if (File.Exists(_installer.ExecutablePath) &&
            ClientExecutableInstaller.Hash(_installer.ExecutablePath) == journal.OldExecutableSha256)
        {
            _state.Write(journal with { Stage = "rolled_back", Blocked = false });
        }
        else
        {
            _installer.Rollback(journal);
        }
    }
}
