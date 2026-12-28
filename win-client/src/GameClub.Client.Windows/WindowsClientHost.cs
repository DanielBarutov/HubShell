using GameClub.Client.Application;
using GameClub.Client.Application.Ports;
using GameClub.Client.Avalonia.Hosting;
using GameClub.Client.Domain;
using GameClub.Client.Infrastructure;
using GameClub.Client.Presentation;
using System.Runtime.Versioning;
using System.Net.Http.Headers;
using System.Net.Http.Json;
using System.Text.Json;
using GameClub.Client.Infrastructure.Updates;
using Avalonia.Controls.ApplicationLifetimes;
using Avalonia.Threading;
using System.ComponentModel;

namespace GameClub.Client.Windows;

/// <summary>
/// Production-сборка общего окна Avalonia. Только здесь подключаются журнал DPAPI,
/// перезапуск Windows и цикл команд устройства. Linux developer-host их не имитирует.
/// </summary>
[SupportedOSPlatform("windows8.0")]
public sealed class WindowsClientHost : IClientHost
{
    private readonly V2DeviceEnrollmentTokenProvider _enrollment;
    private readonly V2LocalLedgerRecoveryCoordinator _v2Recovery;
    private readonly HttpClient? _v2EventsHttpClient;
    private readonly V2ClientOutboxWorker? _v2OutboxWorker;
    private readonly V2ServerEventWorker? _v2ServerEventWorker;
    private readonly IWorkstationPowerController _powerController;
    private readonly WindowsClientWindowAdapter _windowAdapter;
    private readonly WorkstationWallpaper _wallpaper;
    private readonly V2GrpcBackendClient _backend;
    private readonly WindowsRestrictionsCoordinator _restrictions;
    private bool _liftRequestInProgress;
    private bool _restoreFailureReported;
    private bool _accessWasLocked;
    private bool _started;
    private bool _updateRecoveryCompleted;
    private bool _updateStateFault;
    private string? _updateStateFaultDetail;
    private bool _releaseAllowed;
    private readonly V2LocalLedgerCoordinator _v2Ledger;
    private readonly GameSavesCoordinator? _gameSavesCoordinator;
    private readonly GameProcessCatalog _gameCatalog = new();
    private readonly ClientUpdateStateStore _updateState = new(AppContext.BaseDirectory);

    private readonly BootstrapSnapshotVerifier? _bootstrapVerifier;

    private sealed class BootstrapSnapshotVerifier : IOfflineSnapshotSignatureVerifier
    {
        private IOfflineSnapshotSignatureVerifier? _current;

        public bool Verify(string signingKeyId, ReadOnlyMemory<byte> payload, ReadOnlyMemory<byte> signature) =>
            Volatile.Read(ref _current)?.Verify(signingKeyId, payload, signature) == true;

        public async Task LoadAsync(Uri origin, CancellationToken token)
        {
            using var handler = new HttpClientHandler { AllowAutoRedirect = false };
            using var http = new HttpClient(handler) { Timeout = TimeSpan.FromSeconds(5), MaxResponseContentBufferSize = 16384 };
            var endpoint = new Uri(origin, "/api/v1/client-bootstrap");
            while (!token.IsCancellationRequested)
            {
                try
                {
                    using var response = await http.GetAsync(endpoint, token);
                    response.EnsureSuccessStatusCode();
                    using var json = JsonDocument.Parse(await response.Content.ReadAsByteArrayAsync(token));
                    var keys = json.RootElement.GetProperty("snapshot_public_keys").Deserialize<Dictionary<string, string>>()
                        ?? throw new JsonException("Snapshot public keys are missing");
                    Volatile.Write(ref _current, new V2Ed25519OfflineSnapshotSignatureVerifier(keys));
                    return;
                }
                catch (Exception error) when (!token.IsCancellationRequested &&
                    error is HttpRequestException or OperationCanceledException or JsonException or ArgumentException or
                        KeyNotFoundException or InvalidOperationException)
                {
                    ClientLog.Info("bootstrap", $"Snapshot keys unavailable: {error.GetType().Name}");
                }
                await Task.Delay(TimeSpan.FromSeconds(10), token);
            }
        }
    }

    public WindowsClientHost()
    {
        var environment = DeploymentSettings.EnvironmentName;
        _enrollment = new V2DeviceEnrollmentTokenProvider(DeploymentSettings.GrpcAddress, environment);
        _powerController = new WindowsWorkstationPowerController();
        _windowAdapter = new WindowsClientWindowAdapter();
        var backend = _backend = new V2GrpcBackendClient(DeploymentSettings.GrpcAddress, _enrollment);
        _restrictions = new WindowsRestrictionsCoordinator(Path.Combine(
            Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "HubShell"));
        _wallpaper = new WorkstationWallpaper(
            Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),
                "HubShell", "wallpaper"),
            backend.DownloadWallpaperAsync,
            _windowAdapter.SetAccessGateBackground,
            new WindowsDesktopWallpaper(),
            diagnostic => ClientLog.Info("wallpaper", diagnostic));
        var v2Ledger = _v2Ledger = new V2LocalLedgerCoordinator(new ProtectedV2LocalLedgerStore());
        _v2Recovery = new V2LocalLedgerRecoveryCoordinator(v2Ledger);
        Uri? v2ServerEventsEndpoint = null;
        if (DeploymentSettings.V2EventsHttpAddress is { } eventsAddress)
        {
            _v2EventsHttpClient = new HttpClient();
            _v2OutboxWorker = new V2ClientOutboxWorker(
                new V2ClientOutboxPublisher(
                    v2Ledger,
                    new V2HttpClientEventPublisher(
                        _v2EventsHttpClient,
                        DeploymentSettings.DefaultClientFactsEndpoint(eventsAddress),
                        _enrollment)));
            v2ServerEventsEndpoint = new Uri(eventsAddress, "/api/events/server");
        }
        var v2Login = new V2OfflineLoginCoordinator(backend, v2Ledger);
        var gameSaves = _gameSavesCoordinator = new GameSavesCoordinator(
            new SystemGameSavesFileStore(),
            new SystemGameProcessController(),
            new JsonPendingGameSavesStore(),
            new SystemGameSavesClock(),
            _powerController,
            DeploymentSettings.GameSavesShare,
            onStatus: status => ViewModel?.ApplyGameSavesStatus(status));
        IOfflineSnapshotSignatureVerifier v2Verifier =
            DeploymentSettings.ServerAddress is not null && string.IsNullOrWhiteSpace(DeploymentSettings.ConfiguredSnapshotKeys)
                ? (_bootstrapVerifier = new BootstrapSnapshotVerifier())
                : new V2Ed25519OfflineSnapshotSignatureVerifier(DeploymentSettings.V2SnapshotPublicKeys);
        ViewModel = new MainViewModel(
            new ClientSessionCoordinator(
                backend,
                new JsonlOfflineJournal()),
            new EnvironmentAccessCredentialVerifier(environment),
            clientVersion: UpdateIpcProtocol.ReleaseId(typeof(Program).Assembly),
            capabilities: ["display-lock.v2", "v2.local-ledger", "v2.time-notifications", "v2.device-commands", "widget.v2", "client-updates.v1"],
            powerController: _powerController,
            timeNotificationPresenter: _windowAdapter,
            v2OfflineLogin: v2Login,
            v2Ledger: v2Ledger,
            v2MinuteRunner: new V2MinuteLedgerRunner(v2Ledger),
            v2SignatureVerifier: v2Verifier,
            v2GuestSession: backend,
            sessionStartBlocker: () => _restrictions.EntryBlock,
            prepareMaintenanceDesktop: () => !ViewModel!.HasActiveGameSession && _restrictions.PrepareMaintenanceDesktop(),
            gameSavesCoordinator: gameSaves);
        _accessWasLocked = ViewModel.IsAccessLocked;
        ViewModel.PropertyChanged += OnAccessChanged;
        if (v2ServerEventsEndpoint is not null)
        {
            _v2ServerEventWorker = new V2ServerEventWorker(
                new V2HttpServerEventConsumer(
                    _v2EventsHttpClient!,
                    v2ServerEventsEndpoint,
                    _enrollment,
                    new V2ServerEventProcessor(v2Ledger)),
                onFailure: ViewModel.ApplyV2ServerEventTransportFailure,
                onPoll: result => ViewModel.ApplyV2ServerEventPollResult(result.RejectedCount));
        }
    }

    public MainViewModel ViewModel { get; }

    public string WindowTitle => "HubShell";

    public string HostDisclaimer => "Клиент подключается к назначенному серверу клуба.";

    public IClientWindowAdapter? WindowAdapter => _windowAdapter;

    private TaskCompletionSource<string>? _manualUpdate;
    private bool _manualUpdateTaken;

    public bool CanCheckUpdates => DeploymentSettings.ServerAddress is not null;
    public bool CanOpenMaintenanceDesktop => _restrictions.CanOpenMaintenanceDesktop;

    public async Task<string> LiftWindowsRestrictionsAsync()
    {
        if (_liftRequestInProgress || !ViewModel.IsMaintenanceMode || ViewModel.HasActiveGameSession ||
            !_restrictions.CanLift || ViewModel.DeviceId is not { Length: > 0 } deviceId)
            return "Временное снятие ограничений недоступно.";
        _liftRequestInProgress = true;
        try
        {
            var until = await _backend.RequestMaintenanceLiftAsync(deviceId, ViewModel.LifetimeToken);
            if (until is null || !ViewModel.IsMaintenanceMode || ViewModel.HasActiveGameSession)
                return "Сервер не разрешил снять ограничения.";
            if (!await _restrictions.LiftAsync(until.Value, ViewModel.LifetimeToken))
                return "Не удалось снять ограничения Windows.";
            PublishRestrictionsState();
            return $"Ограничения временно сняты до {until.Value.ToLocalTime():HH:mm}.";
        }
        catch (OperationCanceledException) when (ViewModel.LifetimeToken.IsCancellationRequested)
        {
            return "Обслуживание завершено.";
        }
        catch (Exception error) when (error is DeviceAuthenticationRequiredException or
            DeviceEnrollmentRejectedException or DeviceEnrollmentDisabledException or DeviceEnrollmentPendingException)
        {
            return "Подтвердите привязку ПК к серверу.";
        }
        finally { _liftRequestInProgress = false; }
    }

    public Task<string> SaveDesktopLayoutAsync() => Task.FromResult(
        ViewModel.IsMaintenanceMode && !ViewModel.HasActiveGameSession && _restrictions.CanSaveLayout
            ? _restrictions.SaveLayout() ? "Раскладка сохранена." : "Не удалось сохранить раскладку."
            : "Сохранение раскладки недоступно.");

    private void PublishRestrictionsState(string status = "") => ViewModel.ApplyWindowsRestrictionsState(
        _restrictions.CanLift, _restrictions.LiftActive, _restrictions.CanSaveLayout, status);

    private async Task RunRestrictionsLoopAsync(CancellationToken token)
    {
        using var timer = new PeriodicTimer(TimeSpan.FromSeconds(1));
        do
        {
            if (!ViewModel.IsSessionEntryInProgress)
            {
                var ok = await _restrictions.ReconcileAsync(ViewModel.IsMaintenanceMode,
                    ViewModel.AccessMode == AccessMode.User, ViewModel.HasActiveGameSession,
                    _wallpaper.ConfirmedDesktopPath, token);
                var failureReason = _restrictions.FailureReason;
                PublishRestrictionsState(ok
                    ? _restrictions.LiftActive ? "Ограничения временно сняты."
                        : _restrictions.NeedsRestoreReport ? "Ожидаем подтверждения возврата ограничений Windows."
                        : _restrictions.EntryHardBlocked ? _restrictions.EntryBlock ?? ""
                        : ""
                    : failureReason is not null
                        ? $"Не удалось применить или восстановить ограничения Windows: " +
                          $"{WindowsDesktopAclDiagnostics.DescribeFailure(failureReason)}."
                        : "Не удалось применить или восстановить ограничения Windows.");
            }
            if (ViewModel.DeviceId is { Length: > 0 } deviceId)
            {
                try
                {
                    if (_restrictions.NeedsRestoreReport &&
                        await _backend.ReportMaintenanceRestoreAsync(deviceId, true, token))
                    {
                        _restrictions.ConfirmRestore();
                        _restoreFailureReported = false;
                    }
                    else if (_restrictions.RestoreFailed && !_restoreFailureReported)
                    {
                        _restoreFailureReported = await _backend.ReportMaintenanceRestoreAsync(deviceId, false, token);
                    }
                }
                catch (Exception error) when (error is DeviceAuthenticationRequiredException or
                    DeviceEnrollmentRejectedException or DeviceEnrollmentDisabledException or DeviceEnrollmentPendingException)
                {
                    // Retry once the current device can authenticate.
                }
            }
        } while (await timer.WaitForNextTickAsync(token));
    }

    public async Task<string> CheckUpdatesAsync()
    {
        if (!CanCheckUpdates || !ViewModel.IsMaintenanceMode || ViewModel.HasActiveGameSession)
            return "Проверка доступна в режиме обслуживания без активной игры.";
        if (_manualUpdate is not null) return "Проверка уже выполняется.";
        var request = new TaskCompletionSource<string>(TaskCreationOptions.RunContinuationsAsynchronously);
        _manualUpdateTaken = false;
        _manualUpdate = request;
        try
        {
            return await request.Task.WaitAsync(TimeSpan.FromSeconds(90), ViewModel.LifetimeToken);
        }
        catch (TimeoutException) { return "Служба обновления не ответила."; }
        catch (OperationCanceledException) { return "Проверка завершена."; }
        finally { _manualUpdate = null; }
    }

    public async Task StartAsync()
    {
        if (_started)
        {
            return;
        }

        _started = true;
        if (_bootstrapVerifier is not null && DeploymentSettings.ServerAddress is { } origin)
            ViewModel.TrackBackgroundTask(_bootstrapVerifier.LoadAsync(origin, ViewModel.LifetimeToken));
        _releaseAllowed = DeploymentSettings.V2EventsHttpAddress is null;
        try { ViewModel.ApplyDeploymentBlock(!_releaseAllowed || _updateState.Read()?.Blocked == true); }
        catch (Exception error) when (error is IOException or InvalidDataException or JsonException or UnauthorizedAccessException)
        {
            _updateStateFault = true;
            _updateStateFaultDetail = UpdateDetail.Error(error);
            ViewModel.ApplyDeploymentBlock(true);
        }
        var updatePipe = new WindowsGuiUpdatePipe(HandleUpdateRequestAsync, () =>
            Dispatcher.UIThread.Post(() =>
            {
                if (global::Avalonia.Application.Current?.ApplicationLifetime is IClassicDesktopStyleApplicationLifetime lifetime)
                    lifetime.Shutdown();
            }));
        ViewModel.TrackBackgroundTask(updatePipe.RunAsync(ViewModel.LifetimeToken));
        ViewModel.TrackBackgroundTask(RunRestrictionsLoopAsync(ViewModel.LifetimeToken));
        await ViewModel.RefreshConnectionAsync();
        ViewModel.TrackBackgroundTask(ViewModel.RunHeartbeatLoopAsync());
        ViewModel.TrackBackgroundTask(ViewModel.RunAccessLockLoopAsync());
        ViewModel.TrackBackgroundTask(ViewModel.RunSessionCountdownLoopAsync());
        ViewModel.TrackBackgroundTask(new V2GameLaunchTracker(
            _v2Ledger,
            new ProcessGameProbe(),
            () => ViewModel.AccessMode == AccessMode.User,
            catalog: _gameCatalog).RunAsync(ViewModel.LifetimeToken));
        ViewModel.TrackBackgroundTask(ActivateEnrollmentAsync());
        if (_gameSavesCoordinator is not null)
            ViewModel.TrackBackgroundTask(_gameSavesCoordinator.ResumePendingAsync(ViewModel.LifetimeToken));
    }

    public async ValueTask DisposeAsync()
    {
        ViewModel.PropertyChanged -= OnAccessChanged;
        _wallpaper.Cancel();
        WindowAdapter?.Dispose();
        await ViewModel.DisposeAsync();
        _v2EventsHttpClient?.Dispose();
        _enrollment.Dispose();
    }

    private void OnAccessChanged(object? sender, PropertyChangedEventArgs args)
    {
        if (args.PropertyName == nameof(MainViewModel.AccessMode))
            _restrictions.ObserveAccessMode(ViewModel.AccessMode);
        if (args.PropertyName != nameof(MainViewModel.IsAccessLocked))
            return;
        var locked = ViewModel.IsAccessLocked;
        DispatchWallpaper(() =>
        {
            if (locked && !_accessWasLocked)
                _wallpaper.Cancel();
            _accessWasLocked = locked;
        });
    }

    private static void DispatchWallpaper(Action action)
    {
        if (Dispatcher.UIThread.CheckAccess())
            action();
        else
            Dispatcher.UIThread.Post(action);
    }

    private async Task ActivateEnrollmentAsync()
    {
        while (string.IsNullOrWhiteSpace(_enrollment.DeviceId)
            && !ViewModel.LifetimeToken.IsCancellationRequested)
        {
            await Task.Delay(TimeSpan.FromSeconds(10), ViewModel.LifetimeToken);
            await ViewModel.RefreshConnectionAsync(ViewModel.LifetimeToken);
        }

        if (string.IsNullOrWhiteSpace(_enrollment.DeviceId))
        {
            return;
        }

        ViewModel.SetDeviceIdentity(
            _enrollment.DeviceId,
            _enrollment.WorkstationId,
            _enrollment.WorkstationName);
        if (_v2EventsHttpClient is not null && DeploymentSettings.V2EventsHttpAddress is not null)
            ViewModel.TrackBackgroundTask(RunGuiUpdateLoopAsync(ViewModel.LifetimeToken));
        if (_v2OutboxWorker is not null)
        {
            ViewModel.TrackBackgroundTask(_v2OutboxWorker.RunAsync(ViewModel.LifetimeToken));
        }
        if (_v2ServerEventWorker is not null)
        {
            ViewModel.TrackBackgroundTask(_v2ServerEventWorker.RunAsync(ViewModel.LifetimeToken));
        }
        var deviceId = ViewModel.DeviceId;
        if (string.IsNullOrWhiteSpace(deviceId))
        {
            return;
        }

        ViewModel.TrackBackgroundTask(
            ViewModel.RunWorkstationHeartbeatLoopAsync(
                ViewModel.ApplyTheme,
                ViewModel.ApplyWorkstationName,
                ViewModel.ApplyManagerPasswordVerifier,
                ViewModel.ApplyLockdownPolicy,
                ViewModel.ApplySessionSnapshotFromHeartbeat,
                state =>
                {
                    if (state != ClientConnectionState.Online)
                        DispatchWallpaper(_wallpaper.Cancel);
                    ViewModel.ApplyHeartbeatConnectionState(state);
                },
                () => ViewModel.LockClient("Место отключено администратором"),
                readStartupUpdateResult: DeploymentSettings.ServerAddress is null ? null
                    : () => UpdateIpcProtocol.ReadStartupResult(AppContext.BaseDirectory),
                readStartupUpdateReason: DeploymentSettings.ServerAddress is null ? null
                    : result => UpdateIpcProtocol.ReadStartupReason(AppContext.BaseDirectory, result),
                readWindowsRestrictionsReport: () => _restrictions.Report(_wallpaper.FailedRestrictionVersion),
                onWindowsRestrictionsReceived: heartbeat => DispatchWallpaper(() =>
                {
                    var lockVersion = heartbeat.WindowsRestrictions is { LockWallpaper: true } windows &&
                        heartbeat.Wallpaper is { IsUnassigned: false } ? windows.Version : (Guid?)null;
                    if (lockVersion is null || !ViewModel.HasActiveGameSession && ViewModel.AccessMode != AccessMode.User)
                        _wallpaper.Observe(deviceId, heartbeat.Wallpaper, ViewModel.LifetimeToken, lockVersion);
                    _restrictions.Observe(heartbeat);
                }),
                onCustomGameProcessesReceived: rules => _gameCatalog.UpdateCustom(rules)));
        ViewModel.TrackBackgroundTask(
            ViewModel.RunCommandLoopAsync(
                new V2WindowsCommandExecutor(
                    _powerController,
                    reason => ViewModel.LockClient(reason))));
        using var recoveryTimer = new PeriodicTimer(TimeSpan.FromSeconds(1));
        while (_restrictions.EntryBlock is not null || ViewModel.IsMaintenanceMode || ViewModel.IsSessionEntryInProgress)
            await recoveryTimer.WaitForNextTickAsync(ViewModel.LifetimeToken);
        await ViewModel.RecoverV2SessionAsync(_v2Recovery, ViewModel.LifetimeToken);
        ViewModel.TrackBackgroundTask(ViewModel.RunV2TransferLoopAsync());
        _updateRecoveryCompleted = true;
    }

    private async Task<UpdateIpcStatus> HandleUpdateRequestAsync(UpdateIpcRequest request, CancellationToken token)
    {
        var releaseId = UpdateIpcProtocol.ReleaseId(typeof(Program).Assembly);
        if (request.Command is "manual-request" or "manual-result")
        {
            var pendingRequest = request.Command == "manual-request" && _manualUpdate is not null
                && !_manualUpdateTaken && ViewModel.IsMaintenanceMode && !ViewModel.HasActiveGameSession;
            if (pendingRequest) _manualUpdateTaken = true;
            string? manualError = null;
            string? manualDetail = null;
            if (request.Command == "manual-result")
            {
                var reason = UpdatePreflight.NormalizeReason(request.Reason);
                var detail = UpdatePreflight.NormalizeDetail(request.Detail);
                _manualUpdate?.TrySetResult(request.Result switch
                {
                    "current" => "Установлена актуальная версия.",
                    "updated" => "Обновление установлено.",
                    "rolled_back" => "Восстановлена предыдущая версия.",
                    _ => UpdatePreflight.Message(request.Result, reason, detail)
                        ?? "Выпуск недоступен. Повторите проверку позже.",
                });
                try { ViewModel.ApplyDeploymentBlock(!_releaseAllowed || _updateStateFault || _updateState.Read()?.Blocked == true); }
                catch (Exception error) when (error is IOException or InvalidDataException or JsonException or UnauthorizedAccessException)
                {
                    _updateStateFault = true;
                    _updateStateFaultDetail = UpdateDetail.Error(error);
                    ViewModel.ApplyDeploymentBlock(true);
                }
            }
            else if (!pendingRequest)
            {
                manualError = UpdatePreflight.GuiNotReady;
                manualDetail = UpdateDetail.GuiNotReady(ViewModel.HasActiveGameSession, 0, null);
            }
            return new(_enrollment.DeviceId, _enrollment.InstallationId, releaseId, false, 0,
                pendingRequest, ViewModel.IsDeploymentBlocked, ErrorCode: manualError, ErrorDetail: manualDetail);
        }
        ClientUpdateJournal? journal;
        try { journal = _updateState.Read(); }
        catch (Exception error) when (error is IOException or InvalidDataException or JsonException or UnauthorizedAccessException)
        {
            _updateStateFault = true;
            _updateStateFaultDetail = UpdateDetail.Error(error);
            journal = null;
            ViewModel.ApplyDeploymentBlock(true);
        }
        var matches = journal is not null && journal.DeploymentId == request.DeploymentId
            && journal.RoundId == request.RoundId;
        if ((request.Command == "prepare" || request.Command == "close" && journal?.Startup == true)
            && matches && journal!.Blocked)
            ViewModel.ApplyDeploymentBlock(true);
        if (request.Command == "release" && matches && !journal!.Blocked && !_updateStateFault)
            ViewModel.ApplyDeploymentBlock(!_releaseAllowed);
        var checkStartupReadiness = request.Command == "manual-ready"
            || request.Command == "close" && journal?.Startup == true;
        bool active;
        int pending;
        int pendingOutbox, pendingPortal, pendingTransfer, pendingMinute, pendingServerEvents;
        string? refusal = null;
        string? refusalDetail = null;
        string? ledgerStatus = null;
        V2LocalLedgerStorageSnapshot? snapshot = null;
        try
        {
            snapshot = await _v2Ledger.ReadSnapshotAsync(token);
            ledgerStatus = snapshot?.Ledger.Status.ToString();
            active = ViewModel.HasActiveGameSession || snapshot?.Ledger.Status is
                V2LocalSessionStatus.Active or V2LocalSessionStatus.NeedsReview;
            pendingOutbox = snapshot?.PendingOutbox.Count ?? 0;
            pendingPortal = snapshot?.PendingPortalPackagePurchase is not null ? 1 : 0;
            pendingTransfer = snapshot?.PendingSourceTransfer is not null ? 1 : 0;
            pendingMinute = snapshot?.PendingMinuteBonusRequest is not null
                || snapshot?.MinuteBonusCancellationPending == true ? 1 : 0;
            pendingServerEvents = snapshot?.ServerEventIssues?.Count ?? 0;
            pending = pendingOutbox + pendingPortal + pendingTransfer + pendingMinute + pendingServerEvents;
        }
        catch (Exception error) when (error is not OperationCanceledException)
        {
            refusal = UpdatePreflight.LedgerUnreadable;
            refusalDetail = UpdateDetail.Error(error);
            active = true;
            pending = 1;
            pendingOutbox = pendingPortal = pendingTransfer = pendingMinute = pendingServerEvents = 0;
        }
        if (refusal is null)
        {
            if (_updateStateFault)
            {
                refusal = UpdatePreflight.UpdateStateFault;
                refusalDetail = _updateStateFaultDetail ?? "error=InvalidDataException";
            }
            else if (snapshot?.Ledger.Status == V2LocalSessionStatus.Active)
            {
                refusal = UpdatePreflight.LedgerActive;
                refusalDetail = "ledger_status=Active";
            }
            else if (snapshot?.Ledger.Status == V2LocalSessionStatus.NeedsReview)
            {
                refusal = UpdatePreflight.LedgerNeedsReview;
                refusalDetail = "ledger_status=NeedsReview";
            }
            else if (ViewModel.HasActiveGameSession)
            {
                refusal = UpdatePreflight.GuiNotReady;
                refusalDetail = UpdateDetail.GuiNotReady(true, pending, ledgerStatus);
            }
            else if (pending > 0)
            {
                refusal = UpdatePreflight.PendingFacts;
                refusalDetail = UpdateDetail.Pending(pendingOutbox, pendingPortal, pendingTransfer,
                    pendingMinute, pendingServerEvents);
            }
            else if (_v2EventsHttpClient is null)
            {
                refusal = UpdatePreflight.ServerAddressMissing;
            }
            else if (string.IsNullOrWhiteSpace(_enrollment.DeviceId))
            {
                refusal = UpdatePreflight.DeviceUnbound;
            }
            else if (!_updateRecoveryCompleted)
            {
                refusal = UpdatePreflight.GuiNotReady;
                refusalDetail = UpdateDetail.GuiNotReady(active, pending, ledgerStatus);
            }
        }
        var ready = _updateRecoveryCompleted && !_updateStateFault && !active && pending == 0
            && !string.IsNullOrWhiteSpace(_enrollment.DeviceId) && _v2EventsHttpClient is not null;
        if (checkStartupReadiness)
        {
            if (ready && _manualUpdateTaken && _manualUpdate is not null && ViewModel.IsMaintenanceMode)
            {
                var preflight = await WindowsUpdatePreflight.CheckFactsAsync(snapshot, token);
                if (preflight.Reason is not null)
                {
                    refusal = preflight.Reason;
                    refusalDetail = preflight.Detail;
                }
                ready = preflight.Reason is null && _manualUpdate is not null && ViewModel.IsMaintenanceMode
                    && !ViewModel.HasActiveGameSession;
                if (!ready && refusal is null)
                {
                    refusal = UpdatePreflight.GuiNotReady;
                    refusalDetail = UpdateDetail.GuiNotReady(ViewModel.HasActiveGameSession, pending, ledgerStatus);
                }
            }
            else if (ready)
            {
                refusal = UpdatePreflight.GuiNotReady;
                refusalDetail = UpdateDetail.GuiNotReady(active, pending, ledgerStatus);
                ready = false;
            }
            if (!ready)
            {
                refusal ??= UpdatePreflight.GuiNotReady;
                refusalDetail ??= UpdateDetail.GuiNotReady(active, pending, ledgerStatus);
                ClientLog.Warning("update.preflight", refusalDetail is null
                    ? $"deferred reason={refusal}" : $"deferred reason={refusal} detail={refusalDetail}");
            }
        }
        var closing = request.Command == "close" && ready && matches && journal!.Blocked
            && ViewModel.IsDeploymentBlocked;
        if (closing) ViewModel.AuthorizeUpdateShutdown();
        var errorCode = ready ? null : refusal ?? UpdatePreflight.GuiNotReady;
        var errorDetail = ready ? null : refusalDetail
            ?? (errorCode == UpdatePreflight.GuiNotReady
                ? UpdateDetail.GuiNotReady(active, pending, ledgerStatus) : null);
        return new UpdateIpcStatus(_enrollment.DeviceId, _enrollment.InstallationId,
            UpdateIpcProtocol.ReleaseId(typeof(Program).Assembly), active, pending, ready,
            ViewModel.IsDeploymentBlocked, closing,
            errorCode,
            snapshot?.Ledger.SessionId, snapshot?.Ledger.NextSequence - 1 ?? 0,
            snapshot?.Ledger.PreviousPayloadHash, ErrorDetail: errorDetail);
    }

    private async Task RunGuiUpdateLoopAsync(CancellationToken token)
    {
        var endpoint = new Uri(DeploymentSettings.V2EventsHttpAddress!, "/api/v1/client-updates/gui/current?release_id="
            + Uri.EscapeDataString(UpdateIpcProtocol.ReleaseId(typeof(Program).Assembly))
            + (DeploymentSettings.ServerAddress is not null ? "&include_deployment=false" : ""));
        using var timer = new PeriodicTimer(TimeSpan.FromSeconds(5));
        do
        {
            try
            {
                using var request = new HttpRequestMessage(HttpMethod.Get, endpoint);
                request.Headers.Authorization = new AuthenticationHeaderValue("Bearer", await _enrollment.GetAccessTokenAsync(token));
                using var response = await _v2EventsHttpClient!.SendAsync(request, token);
                response.EnsureSuccessStatusCode();
                using var document = await JsonDocument.ParseAsync(await response.Content.ReadAsStreamAsync(token), cancellationToken: token);
                var deployment = document.RootElement.GetProperty("deployment");
                _releaseAllowed = document.RootElement.GetProperty("release_allowed").GetBoolean();
                var journalBlocked = true;
                try { journalBlocked = _updateState.Read()?.Blocked == true; }
                catch (Exception error) when (error is IOException or InvalidDataException or JsonException or UnauthorizedAccessException)
                {
                    _updateStateFault = true;
                    _updateStateFaultDetail = UpdateDetail.Error(error);
                }
                ViewModel.ApplyDeploymentBlock(!_releaseAllowed || _updateStateFault || journalBlocked
                    || (deployment.ValueKind != JsonValueKind.Null && deployment.GetProperty("block_gui").GetBoolean()));
                if (deployment.ValueKind != JsonValueKind.Null)
                {
                    if (deployment.GetProperty("phase").GetString() == "authorized"
                        && deployment.GetProperty("release_id").GetString() == UpdateIpcProtocol.ReleaseId(typeof(Program).Assembly))
                    {
                        var local = await HandleUpdateRequestAsync(new UpdateIpcRequest("status",
                            deployment.GetProperty("id").GetGuid(), deployment.GetProperty("round_id").GetGuid()), token);
                        if (!local.Ready || !local.Blocked) continue;
                        using var confirm = new HttpRequestMessage(HttpMethod.Post, new Uri(endpoint,
                            $"/api/v1/client-updates/{deployment.GetProperty("id").GetString()}/gui-confirm"));
                        confirm.Headers.Authorization = request.Headers.Authorization;
                        confirm.Content = JsonContent.Create(new { release_id = UpdateIpcProtocol.ReleaseId(typeof(Program).Assembly) });
                        using var confirmed = await _v2EventsHttpClient.SendAsync(confirm, token);
                        confirmed.EnsureSuccessStatusCode();
                    }
                }
            }
            catch (Exception error) when (error is not OperationCanceledException)
            {
                _releaseAllowed = false;
                ViewModel.ApplyDeploymentBlock(true);
            }
        } while (await timer.WaitForNextTickAsync(token));
    }

}
