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
        Task? uploadTask = null;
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
            _uploadCompleted = pending.UploadCompleted;
            _uploadSkipped = pending.UploadSkipped;
            _nextRetryAt = _clock.UtcNow;
            var deadline = pending.RestartDeadline;
            var waitingAfterDeadlinePublished = false;
            while (true)
            {
                cancellationToken.ThrowIfCancellationRequested();
                var now = _clock.UtcNow;
                var remaining = RemainingSeconds(deadline, now);
                var countdownActive = deadline is { } target && now < target;

                if (uploadTask is not null)
                {
                    if (!uploadTask.IsCompleted)
                    {
                        if (countdownActive)
                        {
                            Publish(GameSavesState.Uploading, "Выгрузка сохранений", remaining, true);
                            var delayTask = _clock.DelayAsync(NextStep(deadline), cancellationToken);
                            if (await Task.WhenAny(uploadTask, delayTask) != uploadTask)
                            {
                                // При отмене delayTask пробрасывает OperationCanceledException вместо нового тика.
                                await delayTask;
                                continue;
                            }
                        }
                        else if (!waitingAfterDeadlinePublished)
                        {
                            Publish(
                                GameSavesState.WaitingForSaves,
                                "ПК ждёт выгрузки сохранений, перезагрузка отложена",
                                remaining,
                                true);
                            waitingAfterDeadlinePublished = true;
                        }
                    }

                    try
                    {
                        // Ожидание отменяется вместе с клиентом: заблокированный SMB-вызов не держит закрытие.
                        await uploadTask.WaitAsync(cancellationToken);
                        _uploadCompleted = true;
                        pending = pending with { UploadCompleted = true, UploadSkipped = _uploadSkipped };
                        _pending = pending;
                        if (deadline is null)
                        {
                            await _pendingStore.ClearAsync(cancellationToken);
                            _pending = null;
                        }
                        else
                        {
                            await _pendingStore.SaveAsync(pending, cancellationToken);
                        }
                        PublishCompleted(RemainingSeconds(deadline, _clock.UtcNow));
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

                    uploadTask = null;
                    waitingAfterDeadlinePublished = false;
                    continue;
                }

                if (_uploadCompleted)
                {
                    if (deadline is null || _clock.UtcNow >= deadline.Value)
                    {
                        if (deadline is not null)
                        {
                            var result = _power.RestartNow();
                            await _pendingStore.ClearAsync(cancellationToken);
                            _pending = null;
                            if (result.Success)
                            {
                                PublishCompleted(0);
                            }
                            else
                            {
                                Publish(GameSavesState.Error, result.Message, 0);
                            }
                        }
                        break;
                    }
                    PublishCompleted(remaining);
                }
                else if (now >= _nextRetryAt)
                {
                    _uploadSkipped = false;
                    Publish(GameSavesState.Uploading, "Выгрузка сохранений", remaining, true);
                    uploadTask = UploadOrSkipAsync(pending, cancellationToken);
                    continue;
                }
                else
                {
                    Publish(
                        GameSavesState.WaitingForSaves,
                        "ПК ждёт выгрузки сохранений, перезагрузка отложена",
                        remaining,
                        true);
                }

                await _clock.DelayAsync(NextStep(deadline), cancellationToken);
            }
        }
        finally
        {
            // Отмена может прервать цикл раньше uploadTask; наблюдаем его возможный отложенный отказ.
            if (uploadTask is not null)
            {
                _ = uploadTask.ContinueWith(static task => _ = task.Exception,
                    TaskContinuationOptions.OnlyOnFaulted);
            }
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

    private async Task UploadOrSkipAsync(GameSavesPendingUpload pending, CancellationToken cancellationToken)
    {
        var local = pending.Settings.LocalPath;
        var remote = GameSavesPaths.BuildRemotePath(pending.ShareRoot, pending.Settings.SmbFolder, pending.ClientId);
        // Исчезновение папки — потеря источника, а не пустая папка: разрешать рестарт нельзя.
        var state = await _files.InspectAsync(local, cancellationToken);
        if (state == GameSavesDirectoryState.Missing)
        {
            throw new DirectoryNotFoundException($"Локальная папка сохранений исчезла: {local}");
        }
        if (state == GameSavesDirectoryState.Empty)
        {
            _uploadSkipped = true;
            return;
        }

        await _files.CopyAsync(local, remote, cancellationToken);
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
