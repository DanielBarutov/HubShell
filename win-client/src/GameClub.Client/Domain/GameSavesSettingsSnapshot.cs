namespace GameClub.Client.Domain;

public sealed record GameSavesSettingsSnapshot(
    bool Enabled,
    string SmbFolder,
    string LocalPath,
    IReadOnlyList<string> ProcessNames,
    int Revision);
