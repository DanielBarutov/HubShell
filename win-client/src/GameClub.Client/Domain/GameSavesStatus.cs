namespace GameClub.Client.Domain;

public enum GameSavesState
{
    Idle,
    Restoring,
    SavesNotLoaded,
    WaitingForProcesses,
    Uploading,
    Uploaded,
    SkippedEmpty,
    WaitingForSaves,
    Error,
}

public sealed record GameSavesStatus(
    GameSavesState State,
    string Message,
    int? CountdownSeconds = null,
    bool WaitingForSaves = false);
