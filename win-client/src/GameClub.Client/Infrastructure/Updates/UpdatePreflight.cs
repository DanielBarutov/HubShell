namespace GameClub.Client.Infrastructure.Updates;

internal static class UpdatePreflight
{
    internal const string Deferred = "deferred";
    internal const string ServerUnavailable = "preflight_unavailable";
    internal const string ServerRejected = "preflight_rejected";
    internal const string CheckpointUnconfirmed = "checkpoint_unconfirmed";
    internal const string LedgerUnreadable = "ledger_unreadable";

    // Exit code 1 remains deferred for the previously installed GUI.
    internal static int ToExitCode(string? refusal) => refusal switch
    {
        null => 0,
        ServerUnavailable => 2,
        ServerRejected => 3,
        CheckpointUnconfirmed => 4,
        LedgerUnreadable => 5,
        _ => 1,
    };

    internal static string? FromExitCode(int exitCode) => exitCode switch
    {
        0 => null,
        2 => ServerUnavailable,
        3 => ServerRejected,
        4 => CheckpointUnconfirmed,
        5 => LedgerUnreadable,
        _ => Deferred,
    };

    internal static string RefusalFromGui(string? reason) => reason switch
    {
        ServerUnavailable or ServerRejected or CheckpointUnconfirmed or LedgerUnreadable => reason,
        _ => Deferred,
    };

    internal static string? Message(string? result) => result switch
    {
        Deferred => "Обновление отложено: завершите игру и дождитесь обработки локальных операций.",
        ServerUnavailable => "Сервер сверки недоступен. Проверьте связь и повторите обновление.",
        ServerRejected => "Не удалось выполнить сверку. Обратитесь к администратору для проверки подключения ПК.",
        CheckpointUnconfirmed => "Сервер не подтвердил журнал. Не удаляйте его; проверьте синхронизацию с администратором.",
        LedgerUnreadable => "Не удалось прочитать или восстановить журнал. Сохраните оба файла и обратитесь к администратору.",
        _ => null,
    };
}
