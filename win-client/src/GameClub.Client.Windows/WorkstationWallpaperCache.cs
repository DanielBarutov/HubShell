using System.Security.Cryptography;

namespace GameClub.Client.Windows;

internal sealed class WallpaperHashMismatchException()
    : IOException("Wallpaper bytes do not match the assignment.");

internal sealed class WorkstationWallpaperCache(string directory)
{
    private const int MaxBytes = 5 * 1024 * 1024;
    private static readonly byte[] PngSignature = [137, 80, 78, 71, 13, 10, 26, 10];
    private static readonly byte[] JpegSignature = [255, 216, 255];

    internal async Task<string> GetAsync(
        string sha256,
        Func<CancellationToken, Task<(string MediaType, ReadOnlyMemory<byte> Content)>> download,
        CancellationToken token)
    {
        if (sha256.Length != 64 || !sha256.All(char.IsAsciiHexDigit))
            throw new InvalidDataException("Invalid wallpaper hash.");
        var hash = Convert.FromHexString(sha256);
        var stem = Path.Combine(directory, sha256.ToLowerInvariant());
        foreach (var extension in new[] { ".jpg", ".png" })
        {
            var path = stem + extension;
            try
            {
                using var file = File.OpenRead(path);
                if (file.Length is <= 0 or > MaxBytes)
                    continue;
                var bytes = new byte[(int)file.Length];
                await file.ReadExactlyAsync(bytes, token).ConfigureAwait(false);
                if (file.ReadByte() == -1 && Valid(bytes, extension, hash))
                    return path;
            }
            catch (Exception error) when (error is FileNotFoundException or DirectoryNotFoundException)
            {
                // Cache miss.
            }
        }

        var (mediaType, content) = await download(token).ConfigureAwait(false);
        var suffix = mediaType switch
        {
            "image/jpeg" => ".jpg",
            "image/png" => ".png",
            _ => throw new InvalidDataException("Unsupported wallpaper media type."),
        };
        if (!ValidImage(content.Span, suffix))
            throw new InvalidDataException("Invalid wallpaper content.");
        if (!SHA256.HashData(content.Span).AsSpan().SequenceEqual(hash))
            throw new WallpaperHashMismatchException();

        var target = stem + suffix;
        // shortcut: retain verified files used by Explorer; add eviction if profiles accumulate many images.
        Directory.CreateDirectory(directory);
        var temporary = target + "." + Guid.NewGuid().ToString("N") + ".tmp";
        try
        {
            await using (var file = File.Create(temporary))
                await file.WriteAsync(content, token).ConfigureAwait(false);
            token.ThrowIfCancellationRequested();
            File.Move(temporary, target, overwrite: true);
            return target;
        }
        finally
        {
            File.Delete(temporary);
        }
    }

    private static bool Valid(ReadOnlySpan<byte> bytes, string extension, byte[] hash) =>
        ValidImage(bytes, extension) && SHA256.HashData(bytes).AsSpan().SequenceEqual(hash);

    private static bool ValidImage(ReadOnlySpan<byte> bytes, string extension) =>
        bytes.Length is > 0 and <= MaxBytes &&
        bytes.StartsWith(extension == ".jpg" ? JpegSignature : PngSignature);
}
