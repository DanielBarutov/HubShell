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
            var result = await StartupClientUpdate.RunWithStartupRetriesAsync(
                attemptToken => RunAsync(origin, key, session, attemptToken, manual: true),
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
        bool manual = false)
    {
        using var handler = new HttpClientHandler { AllowAutoRedirect = false };
        using var http = new HttpClient(handler);
        var directory = AppContext.BaseDirectory;
        var source = new ClientReleaseSource(http, origin, key);
        var updater = new StartupClientUpdate(directory, source);
        var pipe = new WindowsUpdateGuiClient(directory);
        var operation = Guid.NewGuid();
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
                    var status = await pipe.RequestAsync(checked((int)session),
                        new("manual-ready", Guid.Empty, Guid.Empty), cancellation);
                    if (status.Ready && !status.ActiveSession && status.PendingFacts == 0) return true;
                    refusal = UpdatePreflight.RefusalFromGui(status.ErrorCode);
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
                        return false;
                    }
                    refusal = UpdatePreflight.FromExitCode(probe.ExitCode);
                    return refusal is null;
                }
                catch (Exception error) when (error is Win32Exception or ArgumentException or InvalidOperationException)
                {
                    return false;
                }
            }, async (manifest, cancellation) =>
            {
                candidate = ClientWatchdogService.StartUpdateProcess(session);
                var state = new ClientUpdateStateStore(directory).Read()!;
                while (!candidate.HasExited)
                {
                    try
                    {
                        var status = await pipe.RequestAsync(checked((int)session),
                            new("status", state.DeploymentId, state.RoundId), cancellation);
                        if (status.Ready && status.Blocked && status.ReleaseId == manifest.ReleaseId)
                            return true;
                    }
                    catch (Exception error) when (error is IOException or TimeoutException or Win32Exception
                        or InvalidOperationException || error is OperationCanceledException && !cancellation.IsCancellationRequested)
                    {
                        // Allow the GUI to finish initializing and attach the pipe.
                    }
                    await Task.Delay(TimeSpan.FromMilliseconds(500), cancellation);
                }
                return false;
            }, async cancellation =>
            {
                if (candidate is null) return;
                if (!candidate.HasExited) candidate.Kill();
                await candidate.WaitForExitAsync(cancellation);
            }, token, manual ? async (journal, cancellation) =>
            {
                using var deadline = CancellationTokenSource.CreateLinkedTokenSource(cancellation);
                deadline.CancelAfter(TimeSpan.FromSeconds(15));
                var request = new UpdateIpcRequest("close", journal.DeploymentId, journal.RoundId);
                var status = await pipe.RequestAsync(checked((int)session), request, deadline.Token);
                if (!status.Closing || !status.Ready)
                {
                    refusal = UpdatePreflight.RefusalFromGui(status.ErrorCode);
                    return false;
                }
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
            } : null, (stage, release, bytes, total) =>
            {
                lastProgress = new UpdateProgress(operation, stage, release, bytes, total, CloseClient: manual);
                SaveProgress(lastProgress);
            });
            var reportedOutcome = outcome;
            if (outcome == UpdatePreflight.Deferred)
                outcome = refusal ?? outcome;
            if (lastProgress is not null)
                SaveProgress(lastProgress with { Result = outcome });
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
            return outcome;
        }
        catch
        {
            if (lastProgress is not null)
                SaveProgress(lastProgress with { Result = "failed" });
            throw;
        }
        finally { candidate?.Dispose(); }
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
