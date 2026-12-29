using GameClub.Client.Application.Ports;
using GameClub.Client.Domain;
using GameClub.Client.Infrastructure;

namespace GameClub.Client.Application;

public sealed class ClientSessionCoordinator
{
    private readonly IBackendClient _backendClient;
    private readonly IOfflineJournal? _offlineJournal;
    private readonly Dictionary<string, CommandExecutionResult> _pendingAcknowledgements = new();
    private const int MaxPendingAcknowledgements = 128;

    public ClientSessionCoordinator(
        IBackendClient backendClient,
        IOfflineJournal? offlineJournal = null)
    {
        _backendClient = backendClient;
        _offlineJournal = offlineJournal;
    }

    public IWorkstationSessionGateway BackendClient => _backendClient;

    public IClientPortalGateway ClientPortal => _backendClient;

    /// <summary>
    /// Доступен только в V2-совместимой transport composition. К V1 portal API
    /// этот путь не обращается.
    /// </summary>
    public IV2OfflineSessionGateway? V2OfflineSession => _backendClient as IV2OfflineSessionGateway;

    public IV2ClientPortalGateway? V2ClientPortal => _backendClient as IV2ClientPortalGateway;

    public async Task QueueOfflineOperationAsync(
        SessionSnapshot session,
        OfflineOperationSnapshot operation,
        CancellationToken cancellationToken = default)
    {
        if (_offlineJournal is null)
        {
            throw new InvalidOperationException("Offline journal is not configured");
        }
        if (!session.Id.Equals(operation.SessionId, StringComparison.Ordinal)
            || !session.Status.Contains("ACTIVE", StringComparison.OrdinalIgnoreCase))
        {
            throw new InvalidOperationException("Offline operations require an active server session");
        }
        await _offlineJournal.AppendAsync(operation, cancellationToken);
    }

    public async Task<OfflineBatchResultSnapshot?> ReplayOfflineOperationsAsync(
        SessionSnapshot session,
        string deviceId,
        CancellationToken cancellationToken = default)
    {
        if (_offlineJournal is null
            || !session.Status.Contains("ACTIVE", StringComparison.OrdinalIgnoreCase))
        {
            return null;
        }
        var pending = await _offlineJournal.ReadPendingAsync(session.Id, cancellationToken);
        if (pending.Count == 0)
        {
            return null;
        }

        OfflineBatchResultSnapshot result = default!;
        const int maxAttempts = 3;
        for (var attempt = 1; attempt <= maxAttempts; attempt++)
        {
            try
            {
                result = await _backendClient.ReplayOfflineBatchAsync(
                    session.Id,
                    deviceId,
                    pending,
                    cancellationToken);
                break;
            }
            catch (OperationCanceledException) when (cancellationToken.IsCancellationRequested)
            {
                throw;
            }
            catch (Exception) when (attempt < maxAttempts)
            {
                await Task.Delay(TimeSpan.FromMilliseconds(250 * Math.Pow(2, attempt - 1)), cancellationToken);
            }
        }
        var acknowledged = result.Results
            .Where(item => item.Status is "applied" or "duplicate")
            .Select(item => item.OperationId)
            .ToArray();
        await _offlineJournal.AcknowledgeAsync(acknowledged, cancellationToken);
        return result;
    }

    public async Task<ClientConnectionSnapshot> CheckConnectionAsync(
        CancellationToken cancellationToken = default)
    {
        try
        {
            return await _backendClient.CheckConnectionAsync(cancellationToken);
        }
        catch (OperationCanceledException)
        {
            throw;
        }
        catch (DeviceAuthenticationRequiredException)
        {
            return AuthenticationRequiredSnapshot();
        }
        catch (DeviceEnrollmentPendingException)
        {
            return WaitingForAssignmentSnapshot();
        }
        catch (DeviceEnrollmentDisabledException)
        {
            return new ClientConnectionSnapshot(
                ClientConnectionState.Offline,
                "Место отключено администратором",
                null,
                "—");
        }
        catch (DeviceEnrollmentRejectedException)
        {
            return new ClientConnectionSnapshot(
                ClientConnectionState.Offline,
                "Эта установка уже привязана к другому месту",
                null,
                "—");
        }
        catch (Exception)
        {
            return new ClientConnectionSnapshot(
                ClientConnectionState.Offline,
                "Нет связи с сервером",
                null,
                "—");
        }
    }

    private static ClientConnectionSnapshot AuthenticationRequiredSnapshot() =>
        new(
            ClientConnectionState.AuthenticationRequired,
            "Требуется повторная авторизация устройства",
            null,
            "—");

    private static ClientConnectionSnapshot WaitingForAssignmentSnapshot() =>
        new(
            ClientConnectionState.WaitingForAssignment,
            "Ожидаем привязку этого ПК администратором",
            null,
            "—");

    public async Task RunWorkstationHeartbeatLoopAsync(
        string deviceId,
        string clientVersion,
        IReadOnlyCollection<string> capabilities,
        Action<string, string>? onThemeReceived = null,
        Action<string>? onWorkstationNameReceived = null,
        Action<string>? onManagerPasswordVerifierReceived = null,
        Action<WorkstationLockdownPolicySnapshot>? onLockdownPolicyReceived = null,
        Action<SessionSnapshot>? onSessionSnapshotReceived = null,
        Action<ClientConnectionState>? onConnectionStateChanged = null,
        Action? onWorkstationDisabled = null,
        Func<Task>? refreshSessionSnapshot = null,
        CancellationToken cancellationToken = default,
        Action<DateTimeOffset?, DateTimeOffset?>? onReservationReceived = null,
        Action<IReadOnlyList<TimeNotificationSnapshot>>? onTimeNotificationRulesReceived = null,
        Func<string?>? readStartupUpdateResult = null,
        Action<WorkstationWallpaperSnapshot?>? onWallpaperReceived = null,
        Func<WindowsRestrictionsReportSnapshot?>? readWindowsRestrictionsReport = null,
        Action<WorkstationHeartbeatSnapshot>? onWindowsRestrictionsReceived = null,
        Func<string?, string?>? readStartupUpdateReason = null,
        Action<IReadOnlyList<CustomGameProcessSnapshot>>? onCustomGameProcessesReceived = null,
        Action<GameSavesSettingsSnapshot>? onGameSavesReceived = null,
        Action<PostLoginNotificationSettingsSnapshot>? onPostLoginNotificationReceived = null)
    {
        ClientConnectionState? lastLoggedHeartbeatState = null;
        using var timer = new PeriodicTimer(TimeSpan.FromSeconds(10));
        while (!cancellationToken.IsCancellationRequested)
        {
            try
            {
                var updateResult = readStartupUpdateResult?.Invoke();
                var updateReason = updateResult is null ? null : readStartupUpdateReason?.Invoke(updateResult);
                IReadOnlyCollection<string> reportedCapabilities = capabilities;
                if (updateResult is not null)
                {
                    var list = capabilities.ToList();
                    list.Add("startup-update.result=" + updateResult);
                    if (!string.IsNullOrWhiteSpace(updateReason) && updateReason != updateResult)
                        list.Add("startup-update.reason=" + updateReason);
                    reportedCapabilities = list;
                }
                var heartbeat = await _backendClient.SendHeartbeatAsync(
                    deviceId,
                    clientVersion,
                    reportedCapabilities,
                    cancellationToken,
                    readWindowsRestrictionsReport?.Invoke());
                if (lastLoggedHeartbeatState != ClientConnectionState.Online)
                {
                    ClientLog.Info("heartbeat", $"device_id={deviceId} status=online");
                    lastLoggedHeartbeatState = ClientConnectionState.Online;
                }
                onConnectionStateChanged?.Invoke(ClientConnectionState.Online);
                onWallpaperReceived?.Invoke(heartbeat.Wallpaper);
                onWindowsRestrictionsReceived?.Invoke(heartbeat);
                onReservationReceived?.Invoke(heartbeat.ReservationStartsAt, heartbeat.ReservationEndsAt);
                onThemeReceived?.Invoke(heartbeat.Theme, heartbeat.AccentColor);
                if (!string.IsNullOrWhiteSpace(heartbeat.WorkstationName))
                {
                    onWorkstationNameReceived?.Invoke(heartbeat.WorkstationName);
                }
                if (!string.IsNullOrWhiteSpace(heartbeat.ManagerPasswordVerifier))
                {
                    onManagerPasswordVerifierReceived?.Invoke(heartbeat.ManagerPasswordVerifier);
                }
                if (heartbeat.LockdownPolicy is not null)
                {
                    onLockdownPolicyReceived?.Invoke(heartbeat.LockdownPolicy);
                }
                if (heartbeat.TimeNotificationRules is not null)
                {
                    onTimeNotificationRulesReceived?.Invoke(heartbeat.TimeNotificationRules);
                }
                if (heartbeat.CustomGameProcesses is not null)
                {
                    onCustomGameProcessesReceived?.Invoke(heartbeat.CustomGameProcesses);
                }
                if (heartbeat.GameSaves is not null)
                {
                    onGameSavesReceived?.Invoke(heartbeat.GameSaves);
                }
                if (heartbeat.PostLoginNotification is not null)
                {
                    onPostLoginNotificationReceived?.Invoke(heartbeat.PostLoginNotification);
                }
                if (heartbeat.SessionSnapshot is not null)
                {
                    onSessionSnapshotReceived?.Invoke(heartbeat.SessionSnapshot);
                }
                if (refreshSessionSnapshot is not null)
                {
                    await refreshSessionSnapshot();
                }
            }
            catch (OperationCanceledException) when (cancellationToken.IsCancellationRequested)
            {
                return;
            }
            catch (DeviceEnrollmentDisabledException)
            {
                ClientLog.Warning("heartbeat", $"device_id={deviceId} status=disabled");
                lastLoggedHeartbeatState = ClientConnectionState.Offline;
                onWorkstationDisabled?.Invoke();
                onConnectionStateChanged?.Invoke(ClientConnectionState.Offline);
                return;
            }
            catch (Exception error)
            {
                if (lastLoggedHeartbeatState != ClientConnectionState.Reconnecting)
                {
                    ClientLog.Exception("heartbeat", error, $"device_id={deviceId} status=reconnecting");
                    lastLoggedHeartbeatState = ClientConnectionState.Reconnecting;
                }
                onConnectionStateChanged?.Invoke(ClientConnectionState.Reconnecting);
            }

            if (!await timer.WaitForNextTickAsync(cancellationToken))
            {
                return;
            }
        }
    }

    public async Task RunCommandLoopAsync(
        string deviceId,
        IWorkstationCommandExecutor executor,
        CancellationToken cancellationToken = default)
    {
        var reconnectAttempt = 0;
        while (!cancellationToken.IsCancellationRequested)
        {
            try
            {
                await foreach (var command in _backendClient.WatchDeviceCommandsAsync(
                    deviceId,
                    cancellationToken))
                {
                    if (command.IsExpired(DateTimeOffset.UtcNow))
                    {
                        await _backendClient.AcknowledgeDeviceCommandAsync(
                            command.Id,
                            deviceId,
                            success: false,
                            message: "Команда просрочена и не исполнена",
                            cancellationToken: cancellationToken);
                        continue;
                    }

                    if (!_pendingAcknowledgements.TryGetValue(command.Id, out var result))
                    {
                        try
                        {
                            result = await executor.ExecuteAsync(command, cancellationToken);
                        }
                        catch (OperationCanceledException) when (cancellationToken.IsCancellationRequested)
                        {
                            throw;
                        }
                        catch (Exception)
                        {
                            result = new CommandExecutionResult(false, "Выполнение команды завершилось ошибкой");
                        }

                        // Если ответ на подтверждение потерян, сервер может повторить
                        // команду после reconnect. Возвращаем сохранённый результат,
                        // чтобы не выполнить побочный эффект дважды.
                        RememberPendingAcknowledgement(command.Id, result);
                    }

                    await _backendClient.AcknowledgeDeviceCommandAsync(
                        command.Id,
                        deviceId,
                        result.Success,
                        result.Message,
                        cancellationToken);
                    _pendingAcknowledgements.Remove(command.Id);
                    reconnectAttempt = 0;
                }
            }
            catch (OperationCanceledException) when (cancellationToken.IsCancellationRequested)
            {
                return;
            }
            catch (Exception)
            {
                var delaySeconds = Math.Min(30, 1 << Math.Min(reconnectAttempt, 5));
                reconnectAttempt = Math.Min(reconnectAttempt + 1, 5);
                await Task.Delay(TimeSpan.FromSeconds(delaySeconds), cancellationToken);
            }
        }
    }

    private void RememberPendingAcknowledgement(string commandId, CommandExecutionResult result)
    {
        if (_pendingAcknowledgements.Count >= MaxPendingAcknowledgements)
        {
            var oldestCommandId = _pendingAcknowledgements.Keys.First();
            _pendingAcknowledgements.Remove(oldestCommandId);
        }

        _pendingAcknowledgements[commandId] = result;
    }

    public ValueTask DisposeAsync() => _backendClient.DisposeAsync();
}
