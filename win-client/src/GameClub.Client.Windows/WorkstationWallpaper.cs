using System.Runtime.InteropServices;
using System.Runtime.Versioning;
using System.Text.Json;
using Avalonia.Threading;
using GameClub.Client.Application;
using GameClub.Client.Domain;
using Grpc.Core;
using Picture = GameClub.Client.Windows.WindowsDesktopWallpaper.Picture;
using ChangeResult = GameClub.Client.Windows.WindowsDesktopWallpaper.ChangeResult;

namespace GameClub.Client.Windows;

[SupportedOSPlatform("windows8.0")]
internal sealed class WorkstationWallpaper(
    string directory,
    Func<string, string, CancellationToken, Task<(string MediaType, ReadOnlyMemory<byte> Content)>> download,
    Func<string?, bool> showAccessGateBackground,
    IWallpaperDesktop desktop)
{
    private sealed record Applied(WorkstationWallpaperSnapshot Assignment, Picture Picture);
    // A null target means restore Original. Expected is absent only in old apply journals.
    private sealed record Pending(Applied? Target, Picture? Expected = null);
    private sealed record State(Picture Original, Applied? LastApplied, Pending? Pending = null,
        WorkstationWallpaperSnapshot? Skipped = null);

    private readonly WorkstationWallpaperCache _cache = new(directory);
    private readonly string _statePath = Path.Combine(directory, "state.json");
    private WorkstationWallpaperSnapshot? _observed;
    private WorkstationWallpaperSnapshot? _shown;
    private CancellationTokenSource? _work;
    private readonly HashSet<string> _reported = [];

    internal void Cancel()
    {
        Dispatcher.UIThread.VerifyAccess();
        _work?.Cancel();
        _work = null;
        _observed = null;
    }

    internal void Observe(string deviceId, WorkstationWallpaperSnapshot? assignment, CancellationToken lifetime)
    {
        Dispatcher.UIThread.VerifyAccess();
        if (lifetime.IsCancellationRequested)
            return;
        if (assignment is { IsUnassigned: false } &&
            (!Guid.TryParse(assignment.Id, out _) || assignment.Sha256.Length != 64 ||
                !assignment.Sha256.All(char.IsAsciiHexDigit)))
            assignment = null;
        if (assignment is null || assignment == _observed && _work is not null)
            return;
        if (assignment != _observed)
        {
            _reported.Clear();
            Report(assignment.IsUnassigned ? "unassigned" : "assigned");
        }
        Cancel();

        _observed = assignment;
        _work = CancellationTokenSource.CreateLinkedTokenSource(lifetime);
        _ = ReconcileAsync(deviceId, assignment, _work);
    }

    private async Task ReconcileAsync(
        string deviceId, WorkstationWallpaperSnapshot assignment, CancellationTokenSource work)
    {
        var token = work.Token;
        try
        {
            if (assignment.IsUnassigned)
            {
                ClearAccessGateBackground();
                ResetDesktop();
                return;
            }
            if (_shown != assignment)
                ClearAccessGateBackground();
            (State? State, Picture Expected)? preparedDesktop = null;
            try
            {
                var state = ReadState();
                if (!Recover(ref state))
                    Report("desktop_unavailable");
                else if (state?.LastApplied?.Assignment == assignment)
                    Report("applied");
                else if (state?.Skipped == assignment)
                    Report("background_changed");
                else if (!desktop.TryCapture(out var expected))
                    Report("desktop_unavailable");
                else if (expected is null || !File.Exists(expected.Path))
                    Report("unsupported_background");
                else
                    preparedDesktop = (state, expected);
            }
            catch (Exception error) when (IsReconcileError(error))
            {
                Report("desktop_failed");
            }
            if (preparedDesktop is null && _shown == assignment)
                return;
            var path = await Task.Run(() => _cache.GetAsync(assignment.Sha256,
                ct => download(deviceId, assignment.Id, ct), token), token).ConfigureAwait(false);
            await Dispatcher.UIThread.InvokeAsync(() =>
            {
                if (token.IsCancellationRequested || !ReferenceEquals(_work, work))
                    return;
                if (_shown != assignment && showAccessGateBackground(path))
                    _shown = assignment;
                if (preparedDesktop is { } prepared)
                    ApplyDesktop(prepared.State, prepared.Expected, assignment, path);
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
                    Report(error switch
                    {
                        WallpaperHashMismatchException => "hash_mismatch",
                        InvalidDataException => "validation_failed",
                        _ => "reconcile_failed",
                    });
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

    private void Report(string outcome)
    {
        if (_reported.Add(outcome))
            ClientLog.Info("wallpaper", $"outcome={outcome}");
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

    private void ResetDesktop()
    {
        var state = ReadState();
        if (!Recover(ref state))
            return;

        if (state?.LastApplied is not { } last)
        {
            if (state is not null)
                Save(null);
            return;
        }
        Save(state with { Pending = new Pending(null, last.Picture) });
        if (desktop.Replace(last.Picture, state.Original) != ChangeResult.Unavailable)
            Save(null);
    }

    private void ApplyDesktop(State? state, Picture expected, WorkstationWallpaperSnapshot assignment, string path)
    {
        var target = new Applied(assignment, new Picture(path, WindowsDesktopWallpaper.Position.Fill));
        var before = state ?? new State(expected, null);
        // A skipped first assignment did not change the desktop or establish its original picture.
        if (before.LastApplied is null)
            before = before with { Original = expected };
        // Commit the intent before either native write so restart can undo a position-only change.
        Save(before with { Pending = new Pending(target, expected) });
        var result = desktop.Replace(expected, target.Picture);
        if (result is ChangeResult.Changed or ChangeResult.Unchanged)
            Save(before with { LastApplied = target, Skipped = null });
        else if (result == ChangeResult.BackgroundChanged)
            Save(before with { Skipped = assignment });
        else if (result != ChangeResult.Unavailable)
            Save(before.LastApplied is null && before.Skipped is null ? null : before);
        Report(result switch
        {
            ChangeResult.Changed or ChangeResult.Unchanged => "applied",
            ChangeResult.BackgroundChanged => "background_changed",
            ChangeResult.Unavailable => "desktop_unavailable",
            _ => "unsupported_background",
        });
    }

    private State? ReadState()
    {
        try
        {
            var state = JsonSerializer.Deserialize<State>(File.ReadAllText(_statePath));
            if (state?.Original is null || state.LastApplied is null && state.Pending is null && state.Skipped is null ||
                state.LastApplied is { } last && (last.Assignment is null || last.Picture is null) ||
                state.Pending is { } pending &&
                    (pending.Target is { } target && (target.Assignment is null || target.Picture is null) ||
                        pending.Target is null && (pending.Expected is null || state.LastApplied is null)))
                throw new JsonException("Invalid wallpaper state.");
            return state;
        }
        catch (Exception error) when (error is FileNotFoundException or DirectoryNotFoundException)
        {
            return null;
        }
    }

    private bool Recover(ref State? state)
    {
        if (state?.Pending is not { } pending)
            return true;
        if (!desktop.TryCapture(out var current))
            return false;

        var target = pending.Target?.Picture ?? state.Original;
        if (WindowsDesktopWallpaper.Matches(current, target))
        {
            state = pending.Target is { } applied
                ? state with { LastApplied = applied, Pending = null, Skipped = null }
                : null;
            Save(state);
            return true;
        }

        // A legacy first apply saved its expected picture as Original. Replacements
        // might have started from a manual picture that the old journal did not save.
        var previous = pending.Expected ?? (state.LastApplied is null ? state.Original : null);
        var manualChange = previous is null || !WindowsDesktopWallpaper.Matches(current, previous);
        if (previous is not null && manualChange)
        {
            var partial = previous with { Position = target.Position };
            // shortcut: a manual position change to exactly this intermediate state is
            // indistinguishable; revisit if Windows exposes atomic writes or change provenance.
            if (WindowsDesktopWallpaper.Matches(current, partial))
            {
                var result = desktop.Replace(partial, previous);
                if (result == ChangeResult.Unavailable)
                    return false;
                manualChange = result is ChangeResult.BackgroundChanged or ChangeResult.UnsupportedBackground;
            }
        }

        if (manualChange && pending.Target is null)
            state = null; // A user intervened while reset was in progress.
        else
        {
            state = state with
            {
                Pending = null,
                Skipped = manualChange ? pending.Target?.Assignment : state.Skipped,
            };
            if (state.LastApplied is null && state.Skipped is null)
                state = null;
        }
        Save(state);
        return true;
    }

    private void Save(State? state)
    {
        if (state is null)
        {
            File.Delete(_statePath);
            return;
        }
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
