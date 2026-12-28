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
        if (string.IsNullOrWhiteSpace(localPath) || localPath.Contains('\0'))
        {
            throw new ArgumentException("Локальный путь сохранений должен быть абсолютным", nameof(localPath));
        }

        // \\?\ и \\.\ обходят обычный разбор UNC: \\?\UNC\server\share — это корень шары, а не папка.
        if (localPath.Length >= 4 && localPath[0] is '\\' or '/'
            && localPath[1] == localPath[0] && localPath[2] is '?' or '.'
            && localPath[3] is '\\' or '/')
        {
            throw new ArgumentException("Расширенные и device-пути не могут быть папкой сохранений", nameof(localPath));
        }

        // Windows/UNC-пути нужно разбирать вручную: Path.GetFullPath на Linux не понимает их корни.
        string[] rawSegments;
        if (localPath.Length >= 3 && char.IsAsciiLetter(localPath[0]) && localPath[1] == ':'
            && localPath[2] is '\\' or '/')
        {
            rawSegments = localPath[3..].Split(['\\', '/']);
        }
        else if (localPath.StartsWith(@"\\") || localPath.StartsWith("//"))
        {
            var parts = localPath.Split(['\\', '/'], StringSplitOptions.RemoveEmptyEntries);
            if (parts.Length < 3)
            {
                throw new ArgumentException("UNC-корень не может быть папкой сохранений", nameof(localPath));
            }
            rawSegments = parts[2..];
        }
        else if (localPath[0] == '/')
        {
            rawSegments = localPath.Split('/');
        }
        else
        {
            throw new ArgumentException("Локальный путь сохранений должен быть абсолютным", nameof(localPath));
        }

        var segments = new List<string>();
        foreach (var segment in rawSegments)
        {
            if (segment.Length == 0 || segment == ".")
            {
                continue;
            }
            if (segment == "..")
            {
                if (segments.Count > 0)
                {
                    segments.RemoveAt(segments.Count - 1);
                }
            }
            else
            {
                segments.Add(segment);
            }
        }
        if (segments.Count == 0)
        {
            throw new ArgumentException("Корень пути не может быть папкой сохранений", nameof(localPath));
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
