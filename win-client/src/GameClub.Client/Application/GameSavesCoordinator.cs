using GameClub.Client.Application.Ports;
using GameClub.Client.Domain;

namespace GameClub.Client.Application;

public sealed partial class GameSavesCoordinator
{
    public static readonly TimeSpan RestartCountdown = TimeSpan.FromSeconds(30);
    public static readonly TimeSpan UploadRetryDelay = TimeSpan.FromSeconds(5);
    public static readonly TimeSpan ProcessExitTimeout = TimeSpan.FromSeconds(10);
    private static readonly TimeSpan TickStep = TimeSpan.FromSeconds(1);

    private readonly IGameSavesFileStore _files;
    private readonly IGameProcessController _processes;
    private readonly IPendingGameSavesStore _pendingStore;
    private readonly IGameSavesClock _clock;
    private readonly IWorkstationPowerController _power;
    private readonly string _shareRoot;
    private readonly Action<GameSavesStatus>? _onStatus;
    // Сессии и выгрузка используют общую локальную папку: вход не должен её очищать до завершения выгрузки.
    private readonly SemaphoreSlim _sessionGate = new(1, 1);

    private GameSavesSettingsSnapshot? _activeSettings;
    private GameSavesSession? _activeSession;

    public GameSavesCoordinator(
        IGameSavesFileStore files,
        IGameProcessController processes,
        IPendingGameSavesStore pendingStore,
        IGameSavesClock clock,
        IWorkstationPowerController power,
        string? shareRoot = null,
        Action<GameSavesStatus>? onStatus = null)
    {
        _files = files;
        _processes = processes;
        _pendingStore = pendingStore;
        _clock = clock;
        _power = power;
        _shareRoot = string.IsNullOrWhiteSpace(shareRoot) ? GameSavesPaths.DefaultShareRoot : shareRoot;
        _onStatus = onStatus;
        Status = new GameSavesStatus(GameSavesState.Idle, "Перенос сохранений не активен");
    }

    public GameSavesStatus Status { get; private set; }

    public GameSavesSettingsSnapshot? ActiveSettings => _activeSettings;

    public GameSavesSession? ActiveSession => _activeSession;

    public async Task<bool> EnterSessionAsync(
        GameSavesSettingsSnapshot settings,
        GameSavesSession session,
        CancellationToken cancellationToken = default)
    {
        await _sessionGate.WaitAsync(cancellationToken);
        try
        {
            return await EnterSessionCoreAsync(settings, session, cancellationToken);
        }
        finally
        {
            _sessionGate.Release();
        }
    }

    private async Task<bool> EnterSessionCoreAsync(
        GameSavesSettingsSnapshot settings,
        GameSavesSession session,
        CancellationToken cancellationToken)
    {
        var entered = await EnterSessionInnerAsync(settings, session, cancellationToken);
        if (!entered || _activeSettings is null || _activeSession is null)
        {
            if (!entered)
            {
                _activeSettings = null;
                _activeSession = null;
            }
            await ClearActiveSnapshotAsync(cancellationToken);
            return entered;
        }
        try
        {
            await _pendingStore.SaveActiveAsync(
                new GameSavesActiveSession(_activeSettings, _activeSession.ClientId, _activeSession.IsGuest),
                cancellationToken);
        }
        catch (Exception error) when (error is IOException or UnauthorizedAccessException)
        {
            // Вспомогательный файл не должен блокировать вход в сессию.
        }
        return true;
    }

    private async Task<bool> EnterSessionInnerAsync(
        GameSavesSettingsSnapshot settings,
        GameSavesSession session,
        CancellationToken cancellationToken)
    {
        _activeSettings = settings.Enabled
            ? settings with { ProcessNames = settings.ProcessNames.ToArray() }
            : null;
        _activeSession = settings.Enabled ? session : null;
        if (_activeSettings is null)
        {
            Publish(GameSavesState.Idle, "Перенос сохранений выключен");
            return true;
        }

        try
        {
            GameSavesPaths.ValidateLocalPath(settings.LocalPath);
        }
        catch (ArgumentException)
        {
            Publish(GameSavesState.SavesNotLoaded, "Сохранения не загружены");
            return true;
        }

        if (!await EnsureEmptyLocalAsync(settings.LocalPath, cancellationToken))
        {
            Publish(GameSavesState.Error, "Не удалось очистить папку сохранений");
            return false;
        }

        if (IsGuest(session))
        {
            Publish(GameSavesState.Idle, "Для гостя сохранения не восстанавливаются");
            return true;
        }

        try
        {
            Publish(GameSavesState.Restoring, "Восстановление сохранений");
            await _files.CopyAsync(RemotePath(settings.SmbFolder, session.ClientId!), settings.LocalPath, cancellationToken);
            Publish(GameSavesState.Idle, "Сохранения загружены");
            return true;
        }
        catch (OperationCanceledException)
        {
            throw;
        }
        catch (DirectoryNotFoundException)
        {
            if (!await EnsureEmptyLocalAsync(settings.LocalPath, cancellationToken))
            {
                Publish(GameSavesState.Error, "Не удалось очистить папку сохранений");
                return false;
            }
            Publish(GameSavesState.Idle, "Папка клиента на шаре ещё не создана");
            return true;
        }
        catch (Exception)
        {
            if (!await EnsureEmptyLocalAsync(settings.LocalPath, cancellationToken))
            {
                Publish(GameSavesState.Error, "Не удалось очистить папку сохранений");
                return false;
            }
            Publish(GameSavesState.SavesNotLoaded, "Сохранения не загружены");
            return true;
        }
    }

    private async Task<bool> EnsureEmptyLocalAsync(string localPath, CancellationToken cancellationToken)
    {
        for (var attempt = 0; attempt < 2; attempt++)
        {
            try
            {
                await _files.CreateOrClearAsync(localPath, cancellationToken);
                if (!await _files.HasEntriesAsync(localPath, cancellationToken))
                {
                    return true;
                }
            }
            catch (OperationCanceledException)
            {
                throw;
            }
            catch (Exception)
            {
                // Повторная очистка — последняя попытка перед отказом во входе.
            }
        }
        return false;
    }

    public async Task ExitSessionAsync(bool restartAfterSession, CancellationToken cancellationToken = default)
    {
        await _sessionGate.WaitAsync(cancellationToken);
        try
        {
            await ExitSessionCoreAsync(restartAfterSession, cancellationToken);
        }
        finally
        {
            _sessionGate.Release();
        }
    }

    private async Task ExitSessionCoreAsync(bool restartAfterSession, CancellationToken cancellationToken)
    {
        var settings = _activeSettings;
        var session = _activeSession;
        if (settings is null || session is null)
        {
            return;
        }
        await ClearActiveSnapshotAsync(cancellationToken);
        if (settings.ProcessNames.Count > 0 && !await StopProcessesAsync(settings.ProcessNames, cancellationToken))
        {
            return;
        }

        if (IsGuest(session))
        {
            if (restartAfterSession)
            {
                await RunCountdownOnlyAsync(_clock.UtcNow + RestartCountdown, cancellationToken);
            }
            else
            {
                Publish(GameSavesState.Idle, "Сохранения гостя не выгружаются");
            }
            return;
        }

        try
        {
            GameSavesPaths.ValidateLocalPath(settings.LocalPath);
            // Проверяем путь до сохранения задачи: некорректный путь не должен уйти в бесконечные повторы.
            RemotePath(settings.SmbFolder, session.ClientId!);
            var deadline = restartAfterSession ? _clock.UtcNow + RestartCountdown : (DateTimeOffset?)null;
            _pending = new GameSavesPendingUpload(settings, session.ClientId!, deadline, _shareRoot);
            await _pendingStore.SaveAsync(_pending, cancellationToken);
        }
        catch (Exception error) when (error is ArgumentException or IOException or UnauthorizedAccessException)
        {
            Publish(GameSavesState.Error, "Не удалось подготовить выгрузку сохранений");
            return;
        }

        await ProcessPendingAsync(cancellationToken);
    }

    public async Task<bool> ResumePendingAsync(CancellationToken cancellationToken = default)
    {
        await _sessionGate.WaitAsync(cancellationToken);
        try
        {
            return await ResumePendingCoreAsync(cancellationToken);
        }
        finally
        {
            _sessionGate.Release();
        }
    }

    private async Task<bool> ResumePendingCoreAsync(CancellationToken cancellationToken)
    {
        if (_pending is null)
        {
            _pending = await _pendingStore.LoadAsync(cancellationToken);
        }
        if (_pending is null)
        {
            return false;
        }
        await ProcessPendingAsync(cancellationToken);
        return true;
    }

    public async Task<bool> RestoreActiveSessionAsync(
        GameSavesSession expectedSession,
        CancellationToken cancellationToken = default)
    {
        var active = await _pendingStore.LoadActiveAsync(cancellationToken);
        if (active is null)
        {
            return false;
        }
        if (active.Settings is not { Enabled: true } || active.Settings.ProcessNames is null
            || active.IsGuest != expectedSession.IsGuest
            || !string.Equals(active.ClientId, expectedSession.ClientId, StringComparison.Ordinal))
        {
            await ClearActiveSnapshotAsync(cancellationToken);
            return false;
        }
        _activeSettings = active.Settings with { ProcessNames = active.Settings.ProcessNames.ToArray() };
        _activeSession = new GameSavesSession(active.ClientId, active.IsGuest);
        Publish(GameSavesState.Idle, "Сохранения активны");
        return true;
    }

    private async Task ClearActiveSnapshotAsync(CancellationToken cancellationToken)
    {
        try
        {
            await _pendingStore.ClearActiveAsync(cancellationToken);
        }
        catch (Exception error) when (error is IOException or UnauthorizedAccessException)
        {
            // Вспомогательный файл не должен блокировать вход или выход из сессии.
        }
    }

    private async Task<bool> StopProcessesAsync(IReadOnlyList<string> processNames, CancellationToken cancellationToken)
    {
        Publish(GameSavesState.WaitingForProcesses, "Ожидание завершения игровых процессов");
        try
        {
            foreach (var name in processNames)
            {
                await _processes.TerminateAsync(name, cancellationToken);
            }
        }
        catch (OperationCanceledException)
        {
            throw;
        }
        catch (Exception)
        {
            Publish(GameSavesState.Error, "Не удалось завершить игровые процессы, сохранения не выгружены");
            return false;
        }

        var deadline = _clock.UtcNow + ProcessExitTimeout;
        while (await _processes.AnyRunningAsync(processNames, cancellationToken))
        {
            if (_clock.UtcNow >= deadline)
            {
                Publish(GameSavesState.Error, "Игровые процессы не завершились, сохранения не выгружены");
                return false;
            }
            await _clock.DelayAsync(TickStep, cancellationToken);
        }
        return true;
    }

    private static bool IsGuest(GameSavesSession session) =>
        session.IsGuest || string.IsNullOrWhiteSpace(session.ClientId);

    private string RemotePath(string smbFolder, string clientId) =>
        GameSavesPaths.BuildRemotePath(_shareRoot, smbFolder, clientId);

    private void Publish(GameSavesState state, string message, int? countdown = null, bool waiting = false)
    {
        Status = new GameSavesStatus(state, message, countdown, waiting);
        _onStatus?.Invoke(Status);
    }
}
