namespace GameClub.Client.Domain;

public sealed record GameSavesActiveSession(
    GameSavesSettingsSnapshot Settings,
    string? ClientId,
    bool IsGuest);
