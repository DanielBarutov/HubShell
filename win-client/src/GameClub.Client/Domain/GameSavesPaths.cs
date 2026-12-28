namespace GameClub.Client.Domain;

public static class GameSavesPaths
{
    public const string DefaultShareRoot = @"\\nas\game-saves";

    public static string BuildRemotePath(string shareRoot, string smbFolder, string clientId)
    {
        if (string.IsNullOrWhiteSpace(shareRoot))
        {
            throw new ArgumentException("Требуется корень шары сохранений", nameof(shareRoot));
        }
        ValidateSegment(smbFolder, nameof(smbFolder));
        ValidateSegment(clientId, nameof(clientId));
        return Path.Combine(Path.TrimEndingDirectorySeparator(shareRoot.Trim()), smbFolder, clientId);
    }

    public static void ValidateLocalPath(string localPath)
    {
        if (string.IsNullOrWhiteSpace(localPath) || !Path.IsPathFullyQualified(localPath))
        {
            throw new ArgumentException("Локальный путь сохранений должен быть абсолютным", nameof(localPath));
        }
        var trimmed = Path.TrimEndingDirectorySeparator(localPath);
        if (string.Equals(trimmed, Path.GetPathRoot(trimmed), StringComparison.Ordinal))
        {
            throw new ArgumentException("Корень диска не может быть папкой сохранений", nameof(localPath));
        }
    }

    private static void ValidateSegment(string value, string name)
    {
        if (string.IsNullOrWhiteSpace(value)
            || value.IndexOfAny(['/', '\\', '\0']) >= 0
            || value is "." or "..")
        {
            throw new ArgumentException($"Некорректный сегмент пути: {name}", name);
        }
    }
}
