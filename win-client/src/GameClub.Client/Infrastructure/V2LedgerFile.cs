namespace GameClub.Client.Infrastructure;

internal static class V2LedgerFile
{
    internal static async Task<T?> ReadAsync<T>(
        string path, Func<string, T> decode, CancellationToken token) where T : class
    {
        var temporaryPath = path + ".tmp";
        var current = await ReadIfPresentAsync(path, token);
        if (current is not null)
        {
            if (HasTemporaryFile(temporaryPath))
                throw new InvalidDataException("Conflicting V2 local ledger files");
            return decode(current);
        }

        var temporary = await ReadIfPresentAsync(temporaryPath, token);
        if (temporary is null) return null;
        var snapshot = decode(temporary);
        token.ThrowIfCancellationRequested();
        File.Move(temporaryPath, path);
        return snapshot;
    }

    private static async Task<string?> ReadIfPresentAsync(string path, CancellationToken token)
    {
        try { return await File.ReadAllTextAsync(path, token); }
        catch (Exception error) when (error is FileNotFoundException or DirectoryNotFoundException)
        { return null; }
    }

    private static bool HasTemporaryFile(string path)
    {
        try { _ = File.GetAttributes(path); return true; }
        catch (Exception error) when (error is FileNotFoundException or DirectoryNotFoundException)
        { return false; }
    }
}
