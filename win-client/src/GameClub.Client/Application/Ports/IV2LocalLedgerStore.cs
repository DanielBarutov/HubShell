using GameClub.Client.Domain;

namespace GameClub.Client.Application.Ports;

/// <summary>
/// Постоянная V2-запись: ledger и outbox сохраняются только вместе.
/// </summary>
public interface IV2LocalLedgerStore
{
    Task<V2LocalLedgerStorageSnapshot?> ReadAsync(
        CancellationToken cancellationToken = default);

    Task WriteAsync(
        V2LocalLedgerStorageSnapshot snapshot,
        CancellationToken cancellationToken = default,
        Func<bool>? canCommit = null);
}

/// <summary>
/// Запись отклонена проверкой <c>canCommit</c> непосредственно перед атомарной
/// заменой файла: новый снимок не зафиксирован.
/// </summary>
public sealed class V2LocalLedgerCommitRejectedException : Exception
{
    public V2LocalLedgerCommitRejectedException()
        : base("V2 local ledger commit was rejected")
    {
    }
}
