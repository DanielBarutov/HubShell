using System.Security.Cryptography;
using GameClub.Client.Windows;
using Xunit;

namespace GameClub.Client.Tests;

public sealed class WorkstationWallpaperCacheTests : IDisposable
{
    private static readonly byte[] Png = Convert.FromBase64String(
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jR1sAAAAASUVORK5CYII=");
    private static readonly string Hash = Convert.ToHexString(SHA256.HashData(Png));
    private readonly DirectoryInfo _directory = Directory.CreateTempSubdirectory();

    [Fact]
    public async Task ReusesVerifiedFileAcrossInstancesAndReplacesCorruption()
    {
        // Проверенная копия переживает перезапуск, а изменённый файл скачивается заново.
        var path = await new WorkstationWallpaperCache(_directory.FullName).GetAsync(Hash, DownloadPng, default);
        var reused = await new WorkstationWallpaperCache(_directory.FullName).GetAsync(Hash,
            _ => throw new InvalidOperationException("The verified image should not be downloaded again."), default);
        Assert.Equal(path, reused);

        await File.WriteAllBytesAsync(path, [1]);
        var repaired = await new WorkstationWallpaperCache(_directory.FullName).GetAsync(Hash, DownloadPng, default);
        Assert.Equal(Png, await File.ReadAllBytesAsync(repaired));
    }

    [Theory]
    [InlineData("image/png", false, false)]
    [InlineData("image/jpeg", true, false)]
    [InlineData("image/png", true, true)]
    public async Task RejectsInvalidResponseWithoutCaching(string mediaType, bool matchingHash, bool oversized)
    {
        // Неверные SHA-256, тип файла и размер не оставляют изображение в кеше.
        var content = oversized ? new byte[1024 * 1024 + 1] : Png;
        if (oversized)
            Png.CopyTo(content, 0);
        var hash = matchingHash ? Convert.ToHexString(SHA256.HashData(content)) : new string('0', 64);
        await Assert.ThrowsAsync<InvalidDataException>(() =>
            new WorkstationWallpaperCache(_directory.FullName).GetAsync(hash,
                _ => Task.FromResult<(string, ReadOnlyMemory<byte>)>((mediaType, content)), default));
        Assert.Empty(_directory.GetFiles());
    }

    [Fact]
    public async Task OfflineDownloadLeavesNoCachedFileAndCanBeRetried()
    {
        // Пока сервер недоступен, кеш не меняется; после восстановления связи файл сохраняется.
        var cache = new WorkstationWallpaperCache(_directory.FullName);
        await Assert.ThrowsAsync<HttpRequestException>(() =>
            cache.GetAsync(Hash, _ => throw new HttpRequestException("offline"), default));
        Assert.Empty(_directory.GetFiles());

        var path = await cache.GetAsync(Hash, DownloadPng, default);
        Assert.Equal(Png, await File.ReadAllBytesAsync(path));
    }

    [Fact]
    public async Task DiscardsDownloadThatFinishesAfterAssignmentWasCancelled()
    {
        // Запоздалый ответ со старым назначением не оставляет файла даже после успешной проверки SHA-256.
        using var cancellation = new CancellationTokenSource();
        var response = new TaskCompletionSource<(string, ReadOnlyMemory<byte>)>(
            TaskCreationOptions.RunContinuationsAsynchronously);
        var download = new WorkstationWallpaperCache(_directory.FullName)
            .GetAsync(Hash, _ => response.Task, cancellation.Token);

        cancellation.Cancel();
        response.SetResult(("image/png", Png));

        await Assert.ThrowsAnyAsync<OperationCanceledException>(() => download);
        Assert.Empty(_directory.GetFiles());
    }

    public void Dispose() => _directory.Delete(recursive: true);

    private static Task<(string, ReadOnlyMemory<byte>)> DownloadPng(CancellationToken _) =>
        Task.FromResult<(string, ReadOnlyMemory<byte>)>(("image/png", Png));
}
