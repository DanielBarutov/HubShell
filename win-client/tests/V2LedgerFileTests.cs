using GameClub.Client.Infrastructure;
using Xunit;

namespace GameClub.Client.Tests;

public sealed class V2LedgerFileTests : IDisposable
{
    private readonly DirectoryInfo _directory = Directory.CreateTempSubdirectory("hubshell-ledger-");
    private string LedgerPath => Path.Combine(_directory.FullName, "v2-local-ledger.json");

    [Fact]
    public async Task OnlyMissingFilesYieldNoLedger()
    {
        // Отсутствие обоих файлов допустимо; каталог на месте файла — ошибка чтения.
        Assert.Null(await V2LedgerFile.ReadAsync(LedgerPath, Decode, CancellationToken.None));
        Directory.CreateDirectory(LedgerPath);
        await Assert.ThrowsAsync<UnauthorizedAccessException>(
            () => V2LedgerFile.ReadAsync(LedgerPath, Decode, CancellationToken.None));
    }

    [Theory]
    [InlineData(false, "valid")]
    [InlineData(false, "corrupted")]
    [InlineData(true, "valid")]
    [InlineData(true, "corrupted")]
    public async Task RecoveryPublishesOnlyAValidatedSoleTemporaryFile(bool hasCurrent, string contents)
    {
        // Восстанавливается только проверенный одиночный .tmp; спорные файлы сохраняются.
        var temporaryPath = LedgerPath + ".tmp";
        if (hasCurrent) await File.WriteAllTextAsync(LedgerPath, "valid");
        await File.WriteAllTextAsync(temporaryPath, contents);
        if (!hasCurrent && contents == "valid")
        {
            Assert.Equal(contents, await V2LedgerFile.ReadAsync(LedgerPath, Decode, CancellationToken.None));
            Assert.Equal(contents, await File.ReadAllTextAsync(LedgerPath));
            Assert.False(File.Exists(temporaryPath));
        }
        else
        {
            await Assert.ThrowsAsync<InvalidDataException>(
                () => V2LedgerFile.ReadAsync(LedgerPath, Decode, CancellationToken.None));
            Assert.Equal(contents, await File.ReadAllTextAsync(temporaryPath));
            Assert.Equal(hasCurrent, File.Exists(LedgerPath));
            if (hasCurrent) Assert.Equal("valid", await File.ReadAllTextAsync(LedgerPath));
        }
    }

    // Заменяем только DPAPI, файловые операции выполняются на настоящих файлах.
    private static string Decode(string value) =>
        value == "valid" ? value : throw new InvalidDataException();

    public void Dispose() => _directory.Delete(recursive: true);
}
