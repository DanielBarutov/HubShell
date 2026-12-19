using System.Text.Json.Serialization;

namespace GameClub.Client.Infrastructure.Updates;

public sealed record ServiceUpdateRequest(
    [property: JsonRequired] Guid OperationId,
    [property: JsonRequired] string ReleaseId,
    [property: JsonRequired] string Source,
    [property: JsonRequired] string? OldWatchdogReleaseId,
    [property: JsonRequired] string InstallDirectory,
    [property: JsonRequired] string StagingDirectory,
    [property: JsonRequired] ClientReleaseComponent[] Components,
    [property: JsonRequired] InstalledComponentsState? InstalledState,
    [property: JsonRequired] bool CloseClient);

public sealed record ServiceUpdateComponentJournal(
    [property: JsonRequired] ClientReleaseComponent Target,
    [property: JsonRequired] string StagedPath,
    [property: JsonRequired] string BackupPath,
    [property: JsonRequired] bool ExistedBefore,
    [property: JsonRequired] string? OldSha256,
    [property: JsonRequired] long? OldBytes,
    [property: JsonRequired] bool BackedUp,
    [property: JsonRequired] bool Replaced);

public sealed record ServiceUpdateJournal(
    [property: JsonRequired] Guid OperationId,
    [property: JsonRequired] string ReleaseId,
    [property: JsonRequired] string Source,
    [property: JsonRequired] string? OldWatchdogReleaseId,
    [property: JsonRequired] string InstallDirectory,
    [property: JsonRequired] string StagingDirectory,
    [property: JsonRequired] ServiceUpdateComponentJournal[] Components,
    [property: JsonRequired] InstalledComponentsState? InstalledBefore,
    [property: JsonRequired] bool CloseClient,
    [property: JsonRequired] string Stage,
    [property: JsonRequired] string? Reason);

public sealed record ServiceUpdateReady(
    [property: JsonRequired] Guid OperationId,
    [property: JsonRequired] string ReleaseId,
    [property: JsonRequired] int ProcessId,
    [property: JsonRequired] ServiceUpdateReadyComponent[] Components,
    [property: JsonRequired] DateTimeOffset StartedAt);

public sealed record ServiceUpdateReadyComponent(
    [property: JsonRequired] string Name,
    [property: JsonRequired] string Sha256);
