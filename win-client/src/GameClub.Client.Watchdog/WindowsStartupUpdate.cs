using System.ComponentModel;
using System.Diagnostics;
using System.Runtime.Versioning;
using System.Security.Cryptography;
using System.Text.RegularExpressions;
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
            var result = await StartupClientUpdate.RunWithStartupRetriesAsync(
                attemptToken => RunAsync(origin, key, session, attemptToken, manual: true, oldRelease: request.ReleaseId),
                Task.Delay, token, manual: true);
            await pipe.RequestAsync(checked((int)session), new("manual-result", Guid.Empty, Guid.Empty, result), token);
        }
        catch (Exception error) when (error is IOException or TimeoutException or Win32Exception or InvalidOperationException
            || error is OperationCanceledException && !token.IsCancellationRequested)
        {
            // The console GUI can exit between polling and delivering the result.
        }
    }

    internal static async Task<string> RunAsync(Uri origin, string key, uint session, CancellationToken token,
        bool manual = false, string? oldRelease = null)
    {
        using var handler = new HttpClientHandler { AllowAutoRedirect = false };
        using var http = new HttpClient(handler);
        var directory = AppContext.BaseDirectory;
        var source = new ClientReleaseSource(http, origin, key);
        var updater = new StartupClientUpdate(directory, source);
        var pipe = new WindowsUpdateGuiClient(directory);
        var operation = Guid.NewGuid();
        var clock = Stopwatch.StartNew();
        var release = "unknown";
        var stage = "discover";
        var reason = "release_unavailable";
        var sourceName = manual ? "manual" : "startup";
        var rollback = false;
        var result = "failed";
        var exitCode = "";
        var report = true;
        void SetDiagnosticStage(string next, string target)
        {
            release = target;
            stage = next;
            if (next == "recovery") sourceName = "recovery";
            reason = next switch
            {
                "preflight" => "deferred",
                "replace" => "replace_failed",
                "recovery" => "interrupted_update",
                _ => "release_unavailable",
            };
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
        string? refusal = null;
        try
        {
            var outcome = await updater.RunAsync(async cancellation =>
            {
                if (manual)
                {
                    reason = "pipe_unavailable";
                    var status = await pipe.RequestAsync(checked((int)session),
                        new("manual-ready", Guid.Empty, Guid.Empty), cancellation);
                    if (status.Ready && !status.ActiveSession && status.PendingFacts == 0) return true;
                    refusal = UpdatePreflight.RefusalFromGui(status.ErrorCode);
                    reason = refusal;
                    return false;
                }
                try
                {
                    using var probe = ClientWatchdogService.StartUpdateProcess(session, "--update-preflight");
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
                        reason = "probe_timeout";
                        return false;
                    }
                    refusal = UpdatePreflight.FromExitCode(probe.ExitCode);
                    reason = refusal ?? "deferred";
                    return refusal is null;
                }
                catch (Exception error) when (error is Win32Exception or ArgumentException or InvalidOperationException)
                {
                    reason = "process_start_failed";
                    return false;
                }
            }, async (manifest, cancellation) =>
            {
                stage = "launch";
                reason = "process_start_failed";
                candidate = ClientWatchdogService.StartUpdateProcess(session);
                stage = "readiness";
                reason = "pipe_unavailable";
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
                                reason = "confirmation_failed";
                                return true;
                            }
                            reason = status.ReleaseId != manifest.ReleaseId ? "version_mismatch" : "gui_not_ready";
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
                    stage = "readiness_timeout";
                    throw;
                }
                reason = "gui_exited";
                exitCode = FormattableString.Invariant($" exit_code={candidate.ExitCode}");
                return false;
            }, async cancellation =>
            {
                if (candidate is null) return;
                if (!candidate.HasExited) candidate.Kill();
                await candidate.WaitForExitAsync(cancellation);
            }, token, manual ? async (journal, cancellation) =>
            {
                stage = "preflight";
                reason = "pipe_unavailable";
                using var deadline = CancellationTokenSource.CreateLinkedTokenSource(cancellation);
                deadline.CancelAfter(TimeSpan.FromSeconds(15));
                var request = new UpdateIpcRequest("close", journal.DeploymentId, journal.RoundId);
                var status = await pipe.RequestAsync(checked((int)session), request, deadline.Token);
                if (!status.Closing || !status.Ready)
                {
                    refusal = UpdatePreflight.RefusalFromGui(status.ErrorCode);
                    reason = refusal;
                    return false;
                }
                reason = "close_failed";
                foreach (var process in Process.GetProcessesByName("HubShell"))
                {
                    using (process)
                    {
                        if (process.SessionId == session && string.Equals(process.MainModule?.FileName,
                            Path.Combine(directory, "HubShell.exe"), StringComparison.OrdinalIgnoreCase))
                            await process.WaitForExitAsync(deadline.Token);
                    }
                }
                return true;
            } : null, serviceProgress: (progressStage, target, bytes, total, serviceUpdate) =>
            {
                switch (progressStage)
                {
                    case "download":
                        SetDiagnosticStage("download", target);
                        break;
                    case "install":
                        SetDiagnosticStage("replace", target);
                        break;
                    case "rollback":
                        rollback = true;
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
            report = !workerOwned && (outcome is "deferred" or "unavailable" or "updated"
                || outcome == "rolled_back" && (rollback || stage == "recovery"));
            if (!workerOwned && outcome == "updated")
            {
                stage = "completed";
                reason = "client_ready";
            }
            var reportedOutcome = outcome;
            if (outcome == UpdatePreflight.Deferred)
                outcome = refusal ?? outcome;
            if (!workerOwned && lastProgress is not null)
                SaveProgress(lastProgress with { Result = outcome });
            if (!workerOwned)
            {
                var resultPath = Path.Combine(directory, UpdateIpcProtocol.StartupResultFile);
                try
                {
                    var temporary = resultPath + ".new";
                    if (File.Exists(temporary) && (File.GetAttributes(temporary) & FileAttributes.ReparsePoint) != 0)
                        throw new InvalidDataException("Update result cannot be written through a link");
                    // Heartbeat still reports the existing coarse result; IPC and the local window carry the reason.
                    File.WriteAllText(temporary, reportedOutcome);
                    File.Move(temporary, resultPath, overwrite: true);
                }
                catch (Exception error) when (error is IOException or InvalidDataException or UnauthorizedAccessException)
                {
                    Trace.TraceWarning("Could not save update result: {0}", error.GetType().Name);
                }
            }
            return outcome;
        }
        catch (OperationCanceledException) when (token.IsCancellationRequested)
        {
            report = false;
            throw;
        }
        catch
        {
            if (rollback || stage == "recovery")
            {
                stage = "recovery";
                reason = "restore_failed";
            }
            if (!updater.WorkerOwnedResult && lastProgress is not null)
                SaveProgress(lastProgress with { Result = "failed" });
            throw;
        }
        finally
        {
            candidate?.Dispose();
            if (report)
            {
                var elapsed = clock.ElapsedMilliseconds;
                var watchdog = UpdateIpcProtocol.ReleaseId(typeof(WindowsStartupUpdate).Assembly);
                WriteDiagnostic(FormattableString.Invariant(
                    $"update_result attempt_id={operation:N} watchdog={SafeRelease(watchdog)} old={SafeRelease(oldRelease)} target={SafeRelease(release)} source={sourceName} stage={stage} result={result} reason={reason} elapsed_ms={elapsed}{exitCode}"));
            }
        }
    }

    // shortcut: known release naming only; extend with the Alloy allowlist if the release workflow adds formats.
    private static string SafeRelease(string? release) =>
        Regex.IsMatch(release ?? "", @"\A(?:commit-[0-9a-f]{7,40}|v?[0-9]{1,6}\.[0-9]{1,6}\.[0-9]{1,6}(?:-(?:alpha|beta|rc)\.?[0-9]{0,6})?|development)\z")
            ? release! : "unknown";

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
