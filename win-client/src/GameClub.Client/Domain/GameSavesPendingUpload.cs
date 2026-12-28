namespace GameClub.Client.Domain;

public sealed record GameSavesPendingUpload(
    GameSavesSettingsSnapshot Settings,
    string ClientId,
    DateTimeOffset? RestartDeadline,
    string ShareRoot);
