using GameClub.Client.Domain;

namespace GameClub.Client.Application;

public sealed partial class GameSavesCoordinator
{
    private GameSavesPendingUpload? _pending;
    private DateTimeOffset _nextRetryAt;
    private bool _uploadCompleted;
    private bool _uploadSkipped;
    private bool _processing;

    public GameSavesPendingUpload? Pending => _pending;

    private async Task ProcessPendingAsync(CancellationToken cancellationToken)
    {
        if (_processing)
        {
            return;
        }
        _processing = true;
        try
        {
            var pending = _pending ?? await _pendingStore.LoadAsync(cancellationToken);
            if (pending is null)
            {
                Publish(GameSavesState.Idle, "Ожидающих выгрузок нет");
                return;
            }
            if (!IsValidPending(pending))
            {
                await _pendingStore.ClearAsync(cancellationToken);
                _pending = null;
                Publish(GameSavesState.Error, "Некорректная задача выгрузки сохранений");
                return;
            }

            _pending = pending;
            _uploadCompleted = false;
            _uploadSkipped = false;
            _nextRetryAt = _clock.UtcNow;
            var deadline = pending.RestartDeadline;
            while (true)
            {
                var now = _clock.UtcNow;
                var remaining = RemainingSeconds(deadline, now);
                if (_uploadCompleted)
                {
                    PublishCompleted(remaining);
                }
                else if (now >= _nextRetryAt)
                {
                    _uploadSkipped = false;
                    Publish(GameSavesState.Uploading, "Выгрузка сохранений", remaining, true);
                    try
                    {
                        await UploadOrSkipAsync(pending, remaining, cancellationToken);
                        _uploadCompleted = true;
                        await _pendingStore.ClearAsync(cancellationToken);
                        _pending = null;
                    }
                    catch (OperationCanceledException)
                    {
                        throw;
                    }
                    catch (Exception)
                    {
                        _nextRetryAt = _clock.UtcNow + UploadRetryDelay;
                        Publish(
                            GameSavesState.WaitingForSaves,
                            "Сохранения не выгружены, повтор через 5 секунд",
                            RemainingSeconds(deadline, _clock.UtcNow),
                            true);
                    }
                }
                else
                {
                    Publish(
                        GameSavesState.WaitingForSaves,
                        "ПК ждёт выгрузки сохранений, перезагрузка отложена",
                        remaining,
                        true);
                }

                var countdownDone = deadline is null || _clock.UtcNow >= deadline.Value;
                if (_uploadCompleted && countdownDone)
                {
                    break;
                }
                await _clock.DelayAsync(NextStep(deadline), cancellationToken);
            }

            if (deadline is not null)
            {
                var result = _power.RestartNow();
                if (result.Success)
                {
                    PublishCompleted(0);
                }
                else
                {
                    Publish(GameSavesState.Error, result.Message, 0);
                }
            }
        }
        finally
        {
            _processing = false;
        }
    }

    private void PublishCompleted(int? remaining)
    {
        if (_uploadSkipped)
        {
            Publish(
                GameSavesState.SkippedEmpty,
                remaining is > 0
                    ? $"Локальная папка пуста, перезагрузка через {remaining} с"
                    : "Локальная папка пуста, выгрузка пропущена",
                remaining);
            return;
        }
        Publish(
            GameSavesState.Uploaded,
            remaining is > 0 ? $"Сохранения выгружены, перезагрузка через {remaining} с" : "Сохранения выгружены",
            remaining);
    }

    private async Task UploadOrSkipAsync(GameSavesPendingUpload pending, int? remaining, CancellationToken cancellationToken)
    {
        var local = pending.Settings.LocalPath;
        var remote = GameSavesPaths.BuildRemotePath(pending.ShareRoot, pending.Settings.SmbFolder, pending.ClientId);
        if (!await _files.HasEntriesAsync(local, cancellationToken))
        {
            _uploadSkipped = true;
            var hasRemote = await _files.HasEntriesAsync(remote, cancellationToken);
            Publish(
                GameSavesState.SkippedEmpty,
                hasRemote
                    ? "Локальная папка пуста, сохранения на шаре не затронуты"
                    : "Локальная папка пуста, выгрузка пропущена",
                remaining);
            return;
        }

        await _files.CopyAsync(local, remote, cancellationToken);
        Publish(GameSavesState.Uploaded, "Сохранения выгружены", RemainingSeconds(pending.RestartDeadline, _clock.UtcNow));
    }

    private async Task RunCountdownOnlyAsync(DateTimeOffset deadline, CancellationToken cancellationToken)
    {
        while (true)
        {
            var remaining = RemainingSeconds(deadline, _clock.UtcNow);
            if (remaining == 0)
            {
                break;
            }
            Publish(GameSavesState.Uploaded, $"Перезагрузка через {remaining} с", remaining);
            var untilDeadline = deadline - _clock.UtcNow;
            await _clock.DelayAsync(untilDeadline < TickStep ? untilDeadline : TickStep, cancellationToken);
        }
        var result = _power.RestartNow();
        Publish(result.Success ? GameSavesState.Uploaded : GameSavesState.Error, result.Message, 0);
    }

    private TimeSpan NextStep(DateTimeOffset? deadline)
    {
        var now = _clock.UtcNow;
        var countdownActive = deadline is { } target && now < target;
        var step = countdownActive ? TickStep : TimeSpan.FromHours(1);
        if (!_uploadCompleted)
        {
            var untilRetry = _nextRetryAt - now;
            if (untilRetry > TimeSpan.Zero && untilRetry < step)
            {
                step = untilRetry;
            }
        }
        if (deadline is { } deadlineValue)
        {
            var untilDeadline = deadlineValue - now;
            if (untilDeadline > TimeSpan.Zero && untilDeadline < step)
            {
                step = untilDeadline;
            }
        }
        return step;
    }

    private static int? RemainingSeconds(DateTimeOffset? deadline, DateTimeOffset now) =>
        deadline is { } target
            ? (int)Math.Max(0, Math.Ceiling((target - now).TotalSeconds))
            : null;

    private static bool IsValidPending(GameSavesPendingUpload pending)
    {
        if (pending.Settings is null || string.IsNullOrWhiteSpace(pending.ClientId))
        {
            return false;
        }
        try
        {
            GameSavesPaths.ValidateLocalPath(pending.Settings.LocalPath);
            GameSavesPaths.BuildRemotePath(pending.ShareRoot, pending.Settings.SmbFolder, pending.ClientId);
            return true;
        }
        catch (ArgumentException)
        {
            return false;
        }
    }
}
