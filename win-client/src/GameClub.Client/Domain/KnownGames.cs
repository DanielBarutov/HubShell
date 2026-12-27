namespace GameClub.Client.Domain;

/// <summary>
/// Управляемый список известных игр: наружу уходит только стабильный
/// <c>game_key</c>, имена процессов остаются локальными.
/// </summary>
public static class KnownGames
{
    private static readonly IReadOnlyDictionary<string, string> ProcessToKey =
        new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase)
        {
            ["cs2.exe"] = "cs2",
            ["dota2.exe"] = "dota2",
            ["VALORANT-Win64-Shipping.exe"] = "valorant",
            ["League of Legends.exe"] = "lol",
            ["GTA5.exe"] = "gta5",
            ["r5apex.exe"] = "apex",
            ["TslGame.exe"] = "pubg",
            ["Wow.exe"] = "wow",
        };

    private static readonly IReadOnlySet<string> Keys =
        ProcessToKey.Values.ToHashSet(StringComparer.Ordinal);

    public static bool IsKnown(string? gameKey) =>
        gameKey is not null && Keys.Contains(gameKey);

    public static string? GameKeyForProcess(string? processName) =>
        NormalizeProcessName(processName) is { } name && ProcessToKey.TryGetValue(name, out var key)
            ? key
            : null;

    internal static string? NormalizeProcessName(string? processName)
    {
        if (string.IsNullOrWhiteSpace(processName))
        {
            return null;
        }
        var name = processName.Trim();
        return name.EndsWith(".exe", StringComparison.OrdinalIgnoreCase) ? name : name + ".exe";
    }
}
