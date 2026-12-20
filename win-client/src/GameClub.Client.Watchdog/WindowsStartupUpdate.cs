using System.ComponentModel;
using System.Diagnostics;
using System.Runtime.Versioning;
using System.Security.Cryptography;
using GameClub.Client.Infrastructure.Updates;
using GameClub.Client.Windows;

namespace GameClub.Client.Watchdog;

[SupportedOSPlatform("windows")]
internal static class WindowsStartupUpdate
{
    internal static async Task CheckManualAsync(Uri origin, string key, uint session, CancellationToken token)
    {
        var pipe = new WindowsUpdateGuiClient(AppContext.BaseDirectory);
        try
        {
            var request = await pipe.RequestAsync(checked((int)session),
                new("manual-request", Guid.Empty, Guid.Empty), token);
            if (!request.Ready) return;
            string? reportedResult = null;
            string? reportedReason = null;
            string? reportedDetail = null;
            var result = await StartupClientUpdate.RunWithStartupRetriesAsync(
                attemptToken => RunAsync(origin, key, session, attemptToken, manual: true,
                    oldRelease: request.ReleaseId, onOutcome: (outcome, reason, detail) =>
                    {
                        reportedResult = outcome;
                        reportedReason = reason;
                        reportedDetail = detail;
                    }),
                Task.Delay, token, manual: true);
            await pipe.RequestAsync(checked((int)session),
                new("manual-result", Guid.Empty, Guid.Empty, reportedResult ?? result, reportedReason, reportedDetail),
                token);
        }
        catch (Exception error) when (error is IOException or TimeoutException or Win32Exception or InvalidOperationException
            || error is OperationCanceledException && !token.IsCancellationRequested)
        {
            // The console GUI can exit between polling and delivering the result.
        }
    }

    internal static async Task<string> RunAsync(Uri origin, string key, uint session, CancellationToken token,
        bool manual = false, string? oldRelease = null, Action<string, string?, string?>? onOutcome = null)
    {
        using var handler = new HttpClientHandler { AllowAutoRedirect = false };
        using var http = new HttpClient(handler);
        var directory = AppContext.BaseDirectory;
        var source = new ClientReleaseSource(http, origin, key);
        var updater = new StartupClientUpdate(directory, source);
        var pipe = new WindowsUpdateGuiClient(directory);
        var operation = Guid.NewGuid();
        var clock = Stopwatch.StartNew();
        var watchdog = UpdateIpcProtocol.ReleaseId(typeof(WindowsStartupUpdate).Assembly);
        var release = "unknown";
        var stage = "discover";
        var reason = UpdatePreflight.ReleaseUnavailable;
        string? detail = null;
        var sourceName = manual ? "manual" : "startup";
        var rollback = false;
        var result = UpdatePreflight.Failed;
        int? exitCode = null;
        var report = true;
        var useWatchdogOutcomeReason = false;
        var lastLoggedStage = "";
        void LogStage(string nextStage)
        {
            if (lastLoggedStage == nextStage) return;
            lastLoggedStage = nextStage;
            WriteDiagnostic(ServiceUpdateLog.FormatStage(operation, watchdog, oldRelease, release,
                sourceName, nextStage, clock.ElapsedMilliseconds));
        }
        void SetStage(string next, string? target = null)
        {
            if (target is not null) release = target;
            stage = next;
            if (next == "recovery") sourceName = "recovery";
            LogStage(next);
        }
        void SetDiagnosticStage(string next, string target)
        {
            release = target;
            stage = next;
            if (next == "recovery")
            {
                sourceName = "recovery";
                reason = UpdatePreflight.InterruptedUpdate;
                detail = null;
            }
            else if (next is "download" or "verify")
            {
                if (!useWatchdogOutcomeReason)
                {
                    reason = UpdatePreflight.ReleaseUnavailable;
                    detail = null;
                }
            }
            else if (next == "preflight")
            {
                useWatchdogOutcomeReason = false;
                reason = UpdatePreflight.GuiNotReady;
                detail = null;
            }
            else if (next == "replace")
            {
                useWatchdogOutcomeReason = false;
                reason = UpdatePreflight.ReplaceFailed;
                detail = null;
            }
            LogStage(next);
        }
        UpdateProgress? lastProgress = null;
        var progressAttempted = false;
        void SaveProgress(UpdateProgress frame)
        {
            try
            {
                frame.Write(directory);
                if (!progressAttempted)
                {
                    progressAttempted = true;
                    if (PrepareProgressWindow(directory))
                        ClientWatchdogService.StartProgressWindow(session, operation);
                }
            }
            catch (Exception error) when (error is IOException or InvalidDataException or UnauthorizedAccessException
                or Win32Exception or InvalidOperationException)
            {
                Trace.TraceWarning("Update progress window unavailable: {0}", error.GetType().Name);
            }
        }
        Process? candidate = null;
        try
        {
            var outcome = await updater.RunAsync(async cancellation =>
            {
                if (manual)
                {
                    useWatchdogOutcomeReason = true;
                    reason = UpdatePreflight.PipeUnavailable;
                    detail = null;
                    try
                    {
                        var status = await pipe.RequestAsync(checked((int)session),
                            new("manual-ready", Guid.Empty, Guid.Empty), cancellation);
                        if (status.Ready && !status.ActiveSession && status.PendingFacts == 0)
                        {
                            useWatchdogOutcomeReason = false;
                            return true;
                        }
                        reason = UpdatePreflight.RefusalFromGui(status.ErrorCode);
                        detail = UpdatePreflight.NormalizeDetail(status.ErrorDetail);
                        return false;
                    }
                    catch (Exception error) when (error is IOException or TimeoutException or Win32Exception
                        or InvalidOperationException || error is OperationCanceledException && !cancellation.IsCancellationRequested)
                    {
                        reason = UpdatePreflight.PipeUnavailable;
                        detail = UpdateDetail.FromException(error);
                        return false;
                    }
                }
                try
                {
                    var probeId = Guid.NewGuid();
                    try
                    {
                        var preflightPath = Path.Combine(directory, UpdateIpcProtocol.PreflightFile);
                        if (File.Exists(preflightPath))
                        {
                            if ((File.GetAttributes(preflightPath) & FileAttributes.ReparsePoint) != 0)
                                throw new InvalidDataException("Preflight result cannot be a link");
                            File.Delete(preflightPath);
                        }
                    }
                    catch (Exception error) when (error is IOException or InvalidDataException or UnauthorizedAccessException)
                    {
                        Trace.TraceWarning("Could not clear the old update preflight result: {0}", error.GetType().Name);
                    }
                    using var probe = ClientWatchdogService.StartUpdateProcess(session,
                        $"--update-preflight {probeId:N}");
                    using var deadline = CancellationTokenSource.CreateLinkedTokenSource(cancellation);
                    deadline.CancelAfter(TimeSpan.FromSeconds(20));
                    try
                    {
                        await probe.WaitForExitAsync(deadline.Token);
                    }
                    catch (OperationCanceledException)
                    {
                        try { if (!probe.HasExited) probe.Kill(); }
                        catch (Exception error) when (error is InvalidOperationException or Win32Exception)
                        { Trace.TraceWarning("Could not stop the update probe: {0}", error.GetType().Name); }
                        cancellation.ThrowIfCancellationRequested();
                        useWatchdogOutcomeReason = true;
                        reason = UpdatePreflight.ProbeTimeout;
                        detail = null;
                        return false;
                    }
                    var reply = UpdateIpcProtocol.ReadPreflight(directory, probeId);
                    string? refusal;
                    string? refusalDetail;
                    if (reply is not null && UpdatePreflight.ToExitCode(reply.Reason) == probe.ExitCode)
                    {
                        refusal = reply.Reason;
                        refusalDetail = reply.Detail;
                    }
                    else
                    {
                        refusal = UpdatePreflight.FromExitCode(probe.ExitCode);
                        refusalDetail = UpdatePreflight.ExitCodeDetail(probe.ExitCode);
                    }
                    if (refusal is null)
                    {
                        useWatchdogOutcomeReason = false;
                        return true;
                    }
                    useWatchdogOutcomeReason = true;
                    reason = refusal;
                    detail = UpdatePreflight.NormalizeDetail(refusalDetail);
                    return false;
                }
                catch (Exception error) when (error is Win32Exception or ArgumentException or InvalidOperationException)
                {
                    useWatchdogOutcomeReason = true;
                    reason = UpdatePreflight.ProcessStartFailed;
                    detail = UpdateDetail.FromException(error);
                    return false;
                }
            }, async (manifest, cancellation) =>
            {
                useWatchdogOutcomeReason = true;
                SetStage("launch", manifest.ReleaseId);
                reason = UpdatePreflight.ProcessStartFailed;
                detail = null;
                candidate = ClientWatchdogService.StartUpdateProcess(session);
                SetStage("readiness", manifest.ReleaseId);
                reason = UpdatePreflight.PipeUnavailable;
                detail = null;
                var state = new ClientUpdateStateStore(directory).Read()!;
                try
                {
                    while (!candidate.HasExited)
                    {
                        try
                        {
                            var status = await pipe.RequestAsync(checked((int)session),
                                new("status", state.DeploymentId, state.RoundId), cancellation);
                            if (status.Ready && status.Blocked && status.ReleaseId == manifest.ReleaseId)
                            {
                                useWatchdogOutcomeReason = false;
                                return true;
                            }
                            if (status.ReleaseId != manifest.ReleaseId)
                            {
                                reason = UpdatePreflight.VersionMismatch;
                                detail = UpdateDetail.GuiNotReady(status.ActiveSession, status.PendingFacts, null);
                            }
                            else
                            {
                                reason = UpdatePreflight.GuiNotReady;
                                detail = UpdatePreflight.NormalizeDetail(status.ErrorDetail)
                                    ?? UpdateDetail.GuiNotReady(status.ActiveSession, status.PendingFacts, null);
                            }
                        }
                        catch (Exception error) when (error is IOException or TimeoutException or Win32Exception
                            or InvalidOperationException || error is OperationCanceledException && !cancellation.IsCancellationRequested)
                        {
                            // Allow the GUI to finish initializing and attach the pipe.
                        }
                        await Task.Delay(TimeSpan.FromMilliseconds(500), cancellation);
                    }
                }
                catch (OperationCanceledException) when (!token.IsCancellationRequested && cancellation.IsCancellationRequested)
                {
                    SetStage("readiness_timeout", manifest.ReleaseId);
                    useWatchdogOutcomeReason = true;
                    if (reason is UpdatePreflight.PipeUnavailable or UpdatePreflight.ProcessStartFailed)
                        reason = UpdatePreflight.GuiNotReady;
                    detail ??= UpdateDetail.GuiNotReady(false, 0, null);
                    throw;
                }
                reason = UpdatePreflight.GuiExited;
                detail = null;
                exitCode = candidate.ExitCode;
                useWatchdogOutcomeReason = true;
                return false;
            }, async cancellation =>
            {
                if (candidate is null) return;
                if (!candidate.HasExited) candidate.Kill();
                await candidate.WaitForExitAsync(cancellation);
            }, token, manual ? async (journal, cancellation) =>
            {
                useWatchdogOutcomeReason = true;
                SetStage("close");
                reason = UpdatePreflight.PipeUnavailable;
                detail = null;
                using var deadline = CancellationTokenSource.CreateLinkedTokenSource(cancellation);
                deadline.CancelAfter(TimeSpan.FromSeconds(15));
                try
                {
                    var request = new UpdateIpcRequest("close", journal.DeploymentId, journal.RoundId);
                    var status = await pipe.RequestAsync(checked((int)session), request, deadline.Token);
                    if (!status.Closing || !status.Ready)
                    {
                        reason = UpdatePreflight.RefusalFromGui(status.ErrorCode);
                        detail = UpdatePreflight.NormalizeDetail(status.ErrorDetail);
                        return false;
                    }
                }
                catch (Exception error) when (error is IOException or TimeoutException or Win32Exception
                    or InvalidOperationException || error is OperationCanceledException && !cancellation.IsCancellationRequested)
                {
                    reason = UpdatePreflight.CloseFailed;
                    detail = UpdateDetail.FromException(error);
                    return false;
                }
                reason = UpdatePreflight.CloseFailed;
                detail = null;
                try
                {
                    foreach (var process in Process.GetProcessesByName("HubShell"))
                    {
                        using (process)
                        {
                            if (process.SessionId == session && string.Equals(process.MainModule?.FileName,
                                Path.Combine(directory, "HubShell.exe"), StringComparison.OrdinalIgnoreCase))
                                await process.WaitForExitAsync(deadline.Token);
                        }
                    }
                }
                catch (Exception error) when (error is IOException or TimeoutException or Win32Exception
                    or InvalidOperationException || error is OperationCanceledException && !cancellation.IsCancellationRequested)
                {
                    reason = UpdatePreflight.CloseFailed;
                    detail = UpdateDetail.FromException(error);
                    return false;
                }
                useWatchdogOutcomeReason = false;
                return true;
            } : null, serviceProgress: (progressStage, target, bytes, total, serviceUpdate) =>
            {
                switch (progressStage)
                {
                    case "download":
                        SetDiagnosticStage("download", target);
                        break;
                    case "verify":
                        SetDiagnosticStage("verify", target);
                        break;
                    case "close":
                        SetStage("close", target);
                        break;
                    case "install":
                        SetDiagnosticStage("replace", target);
                        break;
                    case "launch":
                        SetStage("launch", target);
                        break;
                    case "rollback":
                        rollback = true;
                        SetStage("rollback", target);
                        break;
                }
                lastProgress = new UpdateProgress(operation, progressStage, target, bytes, total,
                    CloseClient: manual, ServiceUpdate: serviceUpdate);
                SaveProgress(lastProgress);
            },
            diagnosticStage: SetDiagnosticStage,
            ensureWorkerReady: WindowsServiceUpdateBootstrap.EnsureReady,
            oldWatchdogReleaseId: UpdateIpcProtocol.ReleaseId(typeof(WindowsStartupUpdate).Assembly),
            manual: manual,
            operationCallback: id => operation = id);
            result = outcome;
            var workerOwned = updater.WorkerOwnedResult;
            report = !workerOwned;
            if (workerOwned)
            {
                reason = UpdatePreflight.ServiceUpdateUnavailable;
                detail = null;
            }
            else
            {
                if (!useWatchdogOutcomeReason && updater.LastReason is not null)
                {
                    reason = updater.LastReason;
                    detail = updater.LastDetail;
                }
                if (outcome == UpdatePreflight.Current)
                {
                    stage = "completed";
                    reason = UpdatePreflight.Current;
                    detail = null;
                }
                else if (outcome == UpdatePreflight.Updated)
                {
                    stage = "completed";
                    reason = UpdatePreflight.ClientReady;
                    detail = null;
                }
                else if (outcome == UpdatePreflight.RolledBack && stage != "recovery")
                {
                    stage = "rolled_back";
                }
                if (!UpdatePreflight.IsKnownReason(reason))
                    reason = outcome switch
                    {
                        UpdatePreflight.Current => UpdatePreflight.Current,
                        UpdatePreflight.Updated => UpdatePreflight.ClientReady,
                        UpdatePreflight.RolledBack => UpdatePreflight.ReplaceFailed,
                        UpdatePreflight.Deferred => UpdatePreflight.GuiNotReady,
                        _ => UpdatePreflight.ReleaseUnavailable,
                    };
                detail = UpdatePreflight.NormalizeDetail(detail);
                if (lastProgress is not null)
                    SaveProgress(lastProgress with { Result = outcome, Reason = reason, Detail = detail });
                try
                {
                    UpdateIpcProtocol.WriteStartupOutcome(directory, outcome, reason, detail, operation);
                }
                catch (Exception error) when (error is IOException or InvalidDataException or UnauthorizedAccessException)
                {
                    Trace.TraceWarning("Could not save update result: {0}", error.GetType().Name);
                }
            }
            onOutcome?.Invoke(outcome, workerOwned ? null : reason, workerOwned ? null : detail);
            return outcome == UpdatePreflight.Deferred ? reason : outcome;
        }
        catch (OperationCanceledException) when (token.IsCancellationRequested)
        {
            report = false;
            throw;
        }
        catch (Exception error)
        {
            report = !updater.WorkerOwnedResult;
            if (rollback || stage == "recovery")
            {
                stage = "recovery";
                reason = UpdatePreflight.RestoreFailed;
            }
            else
            {
                stage = "failed";
            }
            detail = UpdateDetail.Error(error);
            result = UpdatePreflight.Failed;
            if (!updater.WorkerOwnedResult && lastProgress is not null)
                SaveProgress(lastProgress with { Result = result, Reason = reason, Detail = detail });
            throw;
        }
        finally
        {
            candidate?.Dispose();
            if (report)
            {
                if (lastLoggedStage != stage) LogStage(stage);
                WriteDiagnostic(ServiceUpdateLog.FormatResult(operation, watchdog, oldRelease, release,
                    sourceName, stage, result, reason, detail, clock.ElapsedMilliseconds, exitCode));
            }
        }
    }

    private static void WriteDiagnostic(string line)
    {
        try { EventLog.WriteEntry("HubShell.Watchdog", line, EventLogEntryType.Warning, 3801); }
        catch (Exception error) { Trace.TraceWarning("Update Event Log unavailable: {0}", error.GetType().Name); }
    }

    private static bool PrepareProgressWindow(string directory)
    {
        using var resource = typeof(WindowsStartupUpdate).Assembly.GetManifestResourceStream("HubShell.Updater.exe");
        if (resource is null) return false;
        var expected = Convert.ToHexString(SHA256.HashData(resource)).ToLowerInvariant();
        var target = Path.Combine(directory, "HubUpdater.exe");
        if (File.Exists(target) && ClientExecutableInstaller.Hash(target) == expected)
            return true;
        resource.Position = 0;
        var temporary = target + "." + Guid.NewGuid().ToString("N");
        try
        {
            using (var output = new FileStream(temporary, FileMode.CreateNew))
                resource.CopyTo(output);
            File.Move(temporary, target, overwrite: true);
            return true;
        }
        finally { if (File.Exists(temporary)) File.Delete(temporary); }
    }
}
