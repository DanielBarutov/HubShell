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

    internal StartupClientUpdate(string directory, ClientReleaseSource source)
    {
        _directory = directory;
        _source = source;
        _state = new(directory);
        _installer = new(directory, _state);
    }

    internal TimeSpan DownloadTimeout { get; set; } = TimeSpan.FromSeconds(30);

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
        Action<string, string>? diagnosticStage = null)
    {
        var previous = _state.Read();
        if (previous is { Startup: false, Blocked: true })
            return "legacy_update_pending";
        if (previous is { Startup: true, Blocked: true })
        {
            diagnosticStage?.Invoke("recovery", previous.ReleaseId);
            await stopCandidate(token);
            RestorePrevious(previous);
            return "rolled_back";
        }

        using var download = CancellationTokenSource.CreateLinkedTokenSource(token);
        download.CancelAfter(DownloadTimeout);
        ClientReleaseManifest manifest;
        string staged;
        try
        {
            manifest = await _source.LoadCurrentManifestAsync(download.Token);
            if (ClientExecutableInstaller.Hash(_installer.ExecutablePath) == manifest.ExecutableSha256)
                return "current";
            if (previous is { Startup: true, Stage: "rolled_back" }
                && previous.ExecutableSha256 == manifest.ExecutableSha256)
                return "rolled_back";
            progress?.Invoke("download", manifest.ReleaseId, 0, manifest.ArchiveBytes);
            staged = await _source.StageAsync(manifest, Path.Combine(_directory, ".startup-update"), download.Token,
                (bytes, total) => progress?.Invoke("download", manifest.ReleaseId, bytes, total),
                () => progress?.Invoke("verify", manifest.ReleaseId, 0, 0));
            progress?.Invoke("ready", manifest.ReleaseId, 0, 0);
            diagnosticStage?.Invoke("preflight", manifest.ReleaseId);
            if (!await canReplace(token))
                return "deferred";
        }
        catch (Exception error) when (!token.IsCancellationRequested &&
            error is HttpRequestException or IOException or InvalidDataException or CryptographicException or JsonException
                or OperationCanceledException or KeyNotFoundException or InvalidOperationException)
        {
            return "unavailable";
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
                progress?.Invoke("close", manifest.ReleaseId, 0, 0);
            if (beforeInstall is not null && !await beforeInstall(journal, token))
            {
                _state.Write(journal with { Stage = "deferred", Blocked = false });
                return "deferred";
            }
            progress?.Invoke("install", manifest.ReleaseId, 0, 0);
            journal = _installer.Install(staged, manifest, journal);
            using var health = CancellationTokenSource.CreateLinkedTokenSource(token);
            health.CancelAfter(TimeSpan.FromSeconds(30));
            progress?.Invoke("launch", manifest.ReleaseId, 0, 0);
            if (await startAndCheck(manifest, health.Token))
            {
                _state.Write(journal with { Stage = "completed", Blocked = false });
                return "updated";
            }
        }
        catch (Exception error) when (!token.IsCancellationRequested &&
            error is IOException or InvalidDataException or OperationCanceledException or InvalidOperationException
                or System.ComponentModel.Win32Exception or TimeoutException)
        {
            // Recover from the last durable stage below, including interrupted file replacement.
        }

        progress?.Invoke("rollback", manifest.ReleaseId, 0, 0);
        await stopCandidate(token);
        RestorePrevious(_state.Read() ?? journal);
        return "rolled_back";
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
