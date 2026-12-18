using System.Runtime.InteropServices;
using System.Runtime.Versioning;
using System.Text.Json;
using Avalonia.Threading;
using GameClub.Client.Domain;
using Grpc.Core;

namespace GameClub.Client.Windows;

[SupportedOSPlatform("windows8.0")]
internal sealed class WorkstationWallpaper(
    string directory,
    Func<string, string, CancellationToken, Task<(string MediaType, ReadOnlyMemory<byte> Content)>> download,
    Func<string?, bool> showAccessGateBackground,
    IWallpaperDesktop desktop,
    Action<string> logDiagnostic)
{
    private sealed record Applied(WorkstationWallpaperSnapshot Assignment);
    private sealed record Pending(Applied? Target);
    private sealed record State(Applied? LastApplied = null, Pending? Pending = null,
        WorkstationWallpaperSnapshot? Skipped = null);

    private readonly WorkstationWallpaperCache _cache = new(directory);
    private readonly string _statePath = Path.Combine(directory, "state.json");
    private WorkstationWallpaperSnapshot? _observed;
    private WorkstationWallpaperSnapshot? _shown;
    private CancellationTokenSource? _work;
    private Guid? _forceVersion;
    private Guid? _confirmedVersion;
    private string? _confirmedPath;
    internal Guid? FailedRestrictionVersion { get; private set; }
    private readonly HashSet<string> _reported = [];

    internal void Cancel()
    {
        Dispatcher.UIThread.VerifyAccess();
        _work?.Cancel();
        _work = null;
        _observed = null;
    }

    internal string? ConfirmedDesktopPath(Guid version) => _confirmedVersion == version ? _confirmedPath : null;

    internal void Observe(string deviceId, WorkstationWallpaperSnapshot? assignment, CancellationToken lifetime,
        Guid? forceVersion = null)
    {
        Dispatcher.UIThread.VerifyAccess();
        if (lifetime.IsCancellationRequested)
            return;
        if (assignment is { IsUnassigned: false } &&
            (!Guid.TryParse(assignment.Id, out _) || assignment.Sha256.Length != 64 ||
                !assignment.Sha256.All(char.IsAsciiHexDigit)))
            assignment = null;
        if (assignment is null || assignment == _observed && _forceVersion == forceVersion && _work is not null)
            return;
        if (assignment != _observed)
        {
            _reported.Clear();
            Report(assignment.IsUnassigned ? "unassigned" : "assigned");
        }
        Cancel();

        _observed = assignment;
        _forceVersion = forceVersion;
        _work = CancellationTokenSource.CreateLinkedTokenSource(lifetime);
        _ = ReconcileAsync(deviceId, assignment, _work, forceVersion);
    }

    private async Task ReconcileAsync(
        string deviceId, WorkstationWallpaperSnapshot assignment, CancellationTokenSource work, Guid? forceVersion)
    {
        var token = work.Token;
        var stage = "access_gate";
        try
        {
            if (assignment.IsUnassigned)
            {
                ClearAccessGateBackground();
                try
                {
                    File.Delete(_statePath);
                }
                catch (DirectoryNotFoundException)
                {
                    // Nothing was persisted yet.
                }
                catch (Exception error) when (IsReconcileError(error))
                {
                    Report("desktop_failed", "state_clear", error);
                }
                return;
            }
            if (_shown != assignment)
                ClearAccessGateBackground();
            var applyDesktop = false;
            var stateStage = "state_read";
            try
            {
                var state = ReadState();
                // Legacy reset intents have no target: a reset ended the previous assignment.
                var previous = state?.Pending is { } pending
                    ? pending.Target?.Assignment
                    : state?.Skipped ?? state?.LastApplied?.Assignment;
                if (previous != assignment || forceVersion is not null && _confirmedVersion != forceVersion)
                {
                    if (state is not null)
                    {
                        stateStage = "state_reset";
                        File.Delete(_statePath);
                    }
                    applyDesktop = true;
                }
                else if (state?.Pending is not null)
                    Report("desktop_failed", "state_pending");
                else if (state?.Skipped is not null)
                    Report("background_changed");
                else
                    Report("applied");
            }
            catch (Exception error) when (IsReconcileError(error))
            {
                Report("desktop_failed", stateStage, error);
            }
            if (!applyDesktop && _shown == assignment)
                return;
            stage = "asset";
            var path = await Task.Run(() => _cache.GetAsync(assignment.Sha256,
                ct => download(deviceId, assignment.Id, ct), token), token).ConfigureAwait(false);
            stage = "access_gate";
            await Dispatcher.UIThread.InvokeAsync(() =>
            {
                if (token.IsCancellationRequested || !ReferenceEquals(_work, work))
                    return;
                try
                {
                    if (_shown != assignment && showAccessGateBackground(path))
                        _shown = assignment;
                    if (applyDesktop && ApplyDesktop(assignment, path))
                    {
                        _confirmedVersion = forceVersion;
                        _confirmedPath = path;
                        FailedRestrictionVersion = null;
                    }
                    else if (applyDesktop)
                        FailedRestrictionVersion = forceVersion;
                }
                finally
                {
                    if (ReferenceEquals(_work, work))
                        _work = null;
                }
            });
        }
        catch (Exception) when (token.IsCancellationRequested)
        {
        }
        catch (Exception error) when (IsReconcileError(error) || error is RpcException or InvalidDataException)
        {
            await Dispatcher.UIThread.InvokeAsync(() =>
            {
                if (ReferenceEquals(_work, work) && !token.IsCancellationRequested)
                {
                    FailedRestrictionVersion = forceVersion;
                    Report(error switch
                    {
                        WallpaperHashMismatchException => "hash_mismatch",
                        InvalidDataException => "validation_failed",
                        _ => "reconcile_failed",
                    }, stage, error);
                }
            });
        }
        finally
        {
            await Dispatcher.UIThread.InvokeAsync(() =>
            {
                if (ReferenceEquals(_work, work))
                    _work = null;
                work.Dispose();
            });
        }
    }

    private void Report(string outcome, string? stage = null, Exception? error = null)
    {
        var diagnostic = $"outcome={outcome}";
        if (stage is not null)
            diagnostic += $" stage={stage}";
        if (error is not null)
        {
            var name = error.GetType().Name;
            var type = name switch
            {
                "WallpaperHashMismatchException" or "InvalidDataException" or "IOException" or
                "FileNotFoundException" or "DirectoryNotFoundException" or "PathTooLongException" or
                "UnauthorizedAccessException" or "JsonException" or "COMException" or
                "InvalidOperationException" or "ArgumentException" or "ArgumentNullException" or
                "ArgumentOutOfRangeException" or "AggregateException" or "RpcException" => name,
                _ => "OtherException",
            };
            diagnostic += $" exception={type}";
            if (error is COMException or IOException or UnauthorizedAccessException)
                diagnostic += $" hresult=0x{error.HResult:X8}";
        }
        if (_reported.Add(diagnostic))
            logDiagnostic(diagnostic);
    }

    private void ClearAccessGateBackground()
    {
        if (_shown is null)
            return;
        showAccessGateBackground(null);
        _shown = null;
    }

    private static bool IsReconcileError(Exception error) => error is IOException or UnauthorizedAccessException or
        JsonException or COMException or InvalidOperationException or ArgumentException or AggregateException;

    private bool ApplyDesktop(WorkstationWallpaperSnapshot assignment, string path)
    {
        var stage = "desktop_apply";
        try
        {
            var target = new Applied(assignment);
            // shortcut: after an interrupted native write we cannot distinguish success
            // from a later manual change; revisit if Windows exposes write provenance.
            if (desktop.TryApply(path, () =>
                {
                    stage = "state_intent";
                    Save(new State(Pending: new Pending(target)));
                    stage = "desktop_apply";
                }))
            {
                stage = "state_commit";
                Save(new State(LastApplied: target));
                Report("applied");
                return true;
            }
            else
                Report("desktop_unavailable", stage);
        }
        catch (Exception error) when (IsReconcileError(error))
        {
            Report("desktop_failed", stage, error);
        }
        return false;
    }

    private State? ReadState()
    {
        try
        {
            var state = JsonSerializer.Deserialize<State>(File.ReadAllText(_statePath));
            if (state is null || state.LastApplied is null && state.Pending is null && state.Skipped is null ||
                state.LastApplied is { Assignment: null } || state.Pending?.Target is { Assignment: null } ||
                state.Pending is { Target: null } && state.LastApplied is null)
                throw new JsonException("Invalid wallpaper state.");
            return state;
        }
        catch (Exception error) when (error is FileNotFoundException or DirectoryNotFoundException)
        {
            return null;
        }
    }

    private void Save(State state)
    {
        var temporary = _statePath + ".tmp";
        try
        {
            using (var file = File.Create(temporary))
            {
                JsonSerializer.Serialize(file, state);
                file.Flush(flushToDisk: true);
            }
            File.Move(temporary, _statePath, overwrite: true);
        }
        finally
        {
            File.Delete(temporary);
        }
    }
}
