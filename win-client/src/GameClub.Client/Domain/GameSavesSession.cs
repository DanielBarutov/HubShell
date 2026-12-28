namespace GameClub.Client.Domain;

public sealed record GameSavesSession(string? ClientId, bool IsGuest);
