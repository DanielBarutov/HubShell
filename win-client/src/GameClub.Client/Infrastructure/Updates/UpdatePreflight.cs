using System.ComponentModel;
using System.Diagnostics.CodeAnalysis;
using System.Net.Http;
using System.Text.RegularExpressions;

namespace GameClub.Client.Infrastructure.Updates;

internal static class UpdatePreflight
{
    internal const string Current = "current";
    internal const string Updated = "updated";
    internal const string RolledBack = "rolled_back";
    internal const string Unavailable = "unavailable";
    internal const string Failed = "failed";
    internal const string ClientReady = "client_ready";
    internal const string ServiceReady = "service_ready";
    internal const string Deferred = "deferred";
    internal const string PreflightFailed = "preflight_failed";
    internal const string ServerUnavailable = "preflight_unavailable";
    internal const string ServerRejected = "preflight_rejected";
    internal const string CheckpointUnconfirmed = "checkpoint_unconfirmed";
    internal const string LedgerUnreadable = "ledger_unreadable";
    internal const string LedgerActive = "ledger_active";
    internal const string LedgerNeedsReview = "ledger_needs_review";
    internal const string PendingFacts = "pending_facts";
    internal const string ServiceUpdatePending = "service_update_pending";
    internal const string ServiceUpdateUnavailable = "service_update_unavailable";
    internal const string GuiNotReady = "gui_not_ready";
    internal const string UpdateStateFault = "update_state_fault";
    internal const string ServerAddressMissing = "server_address_missing";
    internal const string DeviceUnbound = "device_unbound";
    internal const string DeviceTokenUnavailable = "device_token_unavailable";
    internal const string DeviceNotEnrolled = "device_not_enrolled";
    internal const string LegacyUpdatePending = "legacy_update_pending";
    internal const string ReleaseUnavailable = "release_unavailable";
    internal const string ProbeTimeout = "probe_timeout";
    internal const string CloseFailed = "close_failed";
    internal const string ProcessStartFailed = "process_start_failed";
    internal const string PipeUnavailable = "pipe_unavailable";
    internal const string VersionMismatch = "version_mismatch";
    internal const string GuiExited = "gui_exited";
    internal const string ConfirmationFailed = "confirmation_failed";
    internal const string InterruptedUpdate = "interrupted_update";
    internal const string RestoreFailed = "restore_failed";
    internal const string ReplaceFailed = "replace_failed";
    internal const string StopFailed = "stop_failed";
    internal const string StopTimeout = "stop_timeout";
    internal const string BackupFailed = "backup_failed";
    internal const string StartFailed = "start_failed";
    internal const string StartTimeout = "start_timeout";
    internal const string ReadyTimeout = "ready_timeout";
    internal const string FinalizeFailed = "finalize_failed";
    internal const string TargetMismatch = "target_mismatch";
    internal const string RollbackFailed = "rollback_failed";
    internal const string UnexpectedError = "unexpected_error";

    internal const int MaxDetailLength = 200;

    private static readonly HashSet<string> KnownReasons = new(StringComparer.Ordinal)
    {
        Current, Updated, RolledBack, Unavailable, Failed, ClientReady, ServiceReady,
        PreflightFailed, ServerUnavailable, ServerRejected, CheckpointUnconfirmed, LedgerUnreadable, LedgerActive,
        LedgerNeedsReview, PendingFacts, ServiceUpdatePending, ServiceUpdateUnavailable, GuiNotReady,
        UpdateStateFault, ServerAddressMissing, DeviceUnbound, DeviceTokenUnavailable, DeviceNotEnrolled,
        LegacyUpdatePending, ReleaseUnavailable, ProbeTimeout, CloseFailed, ProcessStartFailed,
        PipeUnavailable, VersionMismatch, GuiExited, ConfirmationFailed, InterruptedUpdate, RestoreFailed,
        ReplaceFailed, StopFailed, StopTimeout, BackupFailed, StartFailed, StartTimeout, ReadyTimeout,
        FinalizeFailed, TargetMismatch, RollbackFailed, UnexpectedError,
    };

    private static readonly HashSet<string> KnownResults = new(StringComparer.Ordinal)
    {
        Current, Updated, Deferred, Unavailable, RolledBack, Failed,
    };

    internal static bool IsValidReason([NotNullWhen(true)] string? reason) =>
        reason is not null && Regex.IsMatch(reason, @"\A[a-z][a-z0-9_]{0,63}\z");

    internal static bool IsKnownReason([NotNullWhen(true)] string? reason) =>
        reason is not null && KnownReasons.Contains(reason);

    internal static string? NormalizeReason(string? reason) => IsKnownReason(reason) ? reason : null;

    internal static bool IsValidResult([NotNullWhen(true)] string? result) =>
        result is not null && KnownResults.Contains(result);

    internal static string? NormalizeDetail(string? detail) =>
        detail is { Length: <= MaxDetailLength } && Regex.IsMatch(detail, @"\A[A-Za-z0-9_.:+/=,-]+\z")
            ? detail : null;

    // Exit code 1 remains deferred for the previously installed GUI.
    internal static int ToExitCode(string? refusal) => refusal switch
    {
        null => 0,
        ServerUnavailable => 2,
        ServerRejected => 3,
        CheckpointUnconfirmed => 4,
        LedgerUnreadable => 5,
        LedgerActive => 6,
        LedgerNeedsReview => 7,
        PendingFacts => 8,
        ServerAddressMissing => 9,
        DeviceUnbound => 10,
        DeviceTokenUnavailable => 11,
        DeviceNotEnrolled => 12,
        ServiceUpdatePending => 13,
        ServiceUpdateUnavailable => 14,
        GuiNotReady => 15,
        UpdateStateFault => 16,
        LegacyUpdatePending => 17,
        ReleaseUnavailable => 18,
        PreflightFailed => 19,
        _ => 1,
    };

    internal static string? FromExitCode(int exitCode) => exitCode switch
    {
        0 => null,
        2 => ServerUnavailable,
        3 => ServerRejected,
        4 => CheckpointUnconfirmed,
        5 => LedgerUnreadable,
        6 => LedgerActive,
        7 => LedgerNeedsReview,
        8 => PendingFacts,
        9 => ServerAddressMissing,
        10 => DeviceUnbound,
        11 => DeviceTokenUnavailable,
        12 => DeviceNotEnrolled,
        13 => ServiceUpdatePending,
        14 => ServiceUpdateUnavailable,
        15 => GuiNotReady,
        16 => UpdateStateFault,
        17 => LegacyUpdatePending,
        18 => ReleaseUnavailable,
        19 => PreflightFailed,
        _ => PreflightFailed,
    };

    internal static string? ExitCodeDetail(int exitCode) =>
        FromExitCode(exitCode) == PreflightFailed
            ? FormattableString.Invariant($"exit_code={exitCode}") : null;

    internal static string RefusalFromGui(string? reason) =>
        IsKnownReason(reason) ? reason : GuiNotReady;

    internal static string? Message(string? result, string? reason = null, string? detail = null)
    {
        var code = NormalizeReason(reason);
        if (code is null && !IsValidResult(result) && IsKnownReason(result)) code = result;
        var effectiveResult = IsValidResult(result) ? result : null;
        if (code is null && effectiveResult is not null) code = effectiveResult;
        var text = Describe(code, effectiveResult, detail);
        if (text is null) return null;
        var suffix = code is null ? "" : $" Код: {code}.";
        var safeDetail = NormalizeDetail(detail);
        var detailSuffix = safeDetail is null ? "" : $" ({safeDetail})";
        return $"{text}{suffix}{detailSuffix}";
    }

    private static string? Describe(string? code, string? result, string? detail)
    {
        var enrollmentDisabled = detail?.Contains("enrollment=Disabled", StringComparison.Ordinal) == true;
        var enrollmentRejected = detail?.Contains("enrollment=Rejected", StringComparison.Ordinal) == true;
        return code switch
        {
            Current => "Установлена актуальная версия.",
            Updated or ClientReady or ServiceReady => "Обновление установлено.",
            Deferred => "Обновление отложено: завершите игру и дождитесь обработки локальных операций.",
            PreflightFailed => "Не удалось выполнить проверку готовности ПК перед обновлением. Повторите обновление позже или обратитесь к администратору.",
            LedgerActive => "Обновление отложено: есть активная игра. Завершите игру и повторите проверку обновлений.",
            LedgerNeedsReview => "Обновление отложено: локальный журнал требует проверки. Сохраните файлы и обратитесь к администратору.",
            PendingFacts => "Обновление отложено: есть неотправленные локальные операции. Дождитесь синхронизации и повторите.",
            ServiceUpdatePending => "Обновление отложено: завершается предыдущее обновление службы. Дождитесь его окончания и повторите.",
            ServiceUpdateUnavailable => "Служба обновления недоступна. Проверьте службу HubShell.Watchdog и повторите.",
            GuiNotReady => "Клиент не готов к обновлению. Завершите игру, закройте лишние окна и повторите проверку.",
            UpdateStateFault => "Не удалось прочитать состояние обновления. Обратитесь к администратору.",
            ServerAddressMissing => "Не настроен адрес сервера обновлений. Обратитесь к администратору.",
            DeviceUnbound => "ПК не привязан к серверу. Обратитесь к администратору.",
            DeviceTokenUnavailable => "Не удалось получить токен устройства. Проверьте связь и повторите обновление.",
            DeviceNotEnrolled => enrollmentDisabled ? "ПК отключён на сервере. Обратитесь к администратору."
                : enrollmentRejected ? "Сервер отклонил привязку ПК. Обратитесь к администратору."
                : "ПК ещё не допущен к серверу. Дождитесь подтверждения привязки и повторите.",
            LegacyUpdatePending => "Осталось незавершённое обновление старой версии. Обратитесь к администратору.",
            ReleaseUnavailable => "Не удалось получить пакет обновления. Проверьте связь и повторите позже.",
            ServerUnavailable => "Сервер сверки недоступен. Проверьте связь и повторите обновление.",
            ServerRejected => "Не удалось выполнить сверку. Обратитесь к администратору для проверки подключения ПК.",
            CheckpointUnconfirmed => "Сервер не подтвердил журнал. Не удаляйте его; проверьте синхронизацию с администратором.",
            LedgerUnreadable => "Не удалось прочитать или восстановить журнал. Сохраните оба файла и обратитесь к администратору.",
            ProbeTimeout => "Проверка готовности ПК не ответила. Повторите обновление позже.",
            CloseFailed => "Не удалось закрыть клиент для обновления. Завершите игру и повторите.",
            ProcessStartFailed => "Не удалось запустить клиент для обновления. Обратитесь к администратору.",
            PipeUnavailable => "Клиент не ответил на запрос обновления. Перезапустите клиент и повторите.",
            VersionMismatch => "Запущенная версия клиента не совпадает с обновлением. Повторите проверку позже.",
            GuiExited => "Клиент закрылся до подтверждения обновления. Повторите проверку позже.",
            ConfirmationFailed => "Клиент не подтвердил обновление. Повторите проверку позже.",
            InterruptedUpdate => "Предыдущее обновление было прервано и восстановлено. Повторите проверку позже.",
            RestoreFailed => "Не удалось восстановить предыдущую версию. Обратитесь к администратору.",
            ReplaceFailed => "Не удалось заменить файлы клиента. Обратитесь к администратору.",
            StopFailed => "Не удалось остановить службу. Обратитесь к администратору.",
            StopTimeout => "Служба не остановилась вовремя. Повторите обновление позже.",
            BackupFailed => "Не удалось создать резервную копию службы. Обратитесь к администратору.",
            StartFailed => "Не удалось запустить службу. Обратитесь к администратору.",
            StartTimeout => "Служба не запустилась вовремя. Повторите обновление позже.",
            ReadyTimeout => "Служба не подтвердила готовность. Обратитесь к администратору.",
            FinalizeFailed => "Не удалось завершить обновление службы. Обратитесь к администратору.",
            TargetMismatch => "Файлы службы изменились во время обновления. Обратитесь к администратору.",
            RollbackFailed => "Не удалось выполнить откат обновления. Обратитесь к администратору.",
            UnexpectedError => "Обновление завершилось с непредвиденной ошибкой. Обратитесь к администратору.",
            RolledBack => "Обновление не запустилось. Восстановлена предыдущая версия. Повторите проверку позже.",
            Unavailable => "Не удалось скачать или проверить пакет. HubShell продолжит работу. Повторите позже.",
            Failed => "Не удалось завершить обновление или откат. Обратитесь к администратору.",
            _ => result switch
            {
                Current => "Установлена актуальная версия.",
                Updated => "Обновление установлено.",
                RolledBack => "Восстановлена предыдущая версия.",
                Unavailable => "Выпуск недоступен. Повторите проверку позже.",
                Failed => "Не удалось завершить обновление. Обратитесь к администратору.",
                _ => null,
            },
        };
    }
}

internal static class UpdateDetail
{
    internal const string Timeout = "timeout=true";

    internal static string Error(Exception error)
    {
        var parts = new List<string>
        {
            "error=" + error.GetType().Name,
            FormattableString.Invariant($"hresult=0x{(uint)error.HResult:X8}"),
        };
        if (error is Win32Exception win32)
            parts.Add(FormattableString.Invariant($"win32={win32.NativeErrorCode}"));
        return UpdatePreflight.NormalizeDetail(string.Join(',', parts))
            ?? "error=" + error.GetType().Name;
    }

    internal static string FromException(Exception error)
    {
        if (error is OperationCanceledException) return Timeout;
        var parts = new List<string>
        {
            "error=" + error.GetType().Name,
            FormattableString.Invariant($"hresult=0x{(uint)error.HResult:X8}"),
        };
        if (error is Win32Exception win32)
            parts.Add(FormattableString.Invariant($"win32={win32.NativeErrorCode}"));
        if (error is HttpRequestException http)
        {
            if (http.HttpRequestError != HttpRequestError.Unknown)
                parts.Add("http_error=" + http.HttpRequestError);
            if (http.StatusCode is { } status)
                parts.Add(FormattableString.Invariant($"http_status={(int)status}"));
        }
        return UpdatePreflight.NormalizeDetail(string.Join(',', parts))
            ?? "error=" + error.GetType().Name;
    }

    internal static string Network(Exception error) => FromException(error);

    internal static string Pending(int outbox, int portal, int transfer, int minute, int serverEvents) =>
        FormattableString.Invariant(
            $"outbox={outbox},portal={portal},transfer={transfer},minute={minute},server_events={serverEvents}");

    internal static string GuiNotReady(bool active, int pending, string? ledgerStatus) =>
        FormattableString.Invariant(
            $"active={(active ? "true" : "false")},pending={pending},ledger_status={ledgerStatus ?? "none"}");
}

internal sealed record UpdatePreflightResult(string? Reason, string? Detail = null)
{
    internal static readonly UpdatePreflightResult Ready = new(null, null);
}
