using GameClub.Client.Domain;
using GameClub.Client.Infrastructure;
using Xunit;

namespace GameClub.Client.Tests;

public sealed class GameSavesPathsTests : IDisposable
{
    private readonly string _root = Path.Combine(Path.GetTempPath(), "game-saves-paths-" + Guid.NewGuid());

    public GameSavesPathsTests() => Directory.CreateDirectory(_root);

    public void Dispose() => Directory.Delete(_root, recursive: true);

    [Theory]
    [InlineData(@"C:\Games\..")]
    [InlineData("C:/Games/..")]
    [InlineData(@"C:\")]
    [InlineData(@"C:\Games\..\..")]
    [InlineData("/tmp/..")]
    [InlineData("/")]
    [InlineData(@"\\nas\share\folder\..")]
    [InlineData(@"\\nas\share")]
    [InlineData("//nas/share")]
    [InlineData(@"\\nas\share\..\..")]
    [InlineData(@"\\nas")]
    [InlineData(@"\\?\UNC\nas\share")]
    [InlineData(@"\\?\C:\")]
    [InlineData(@"\\?\C:\Games")]
    [InlineData(@"\\.\C:\")]
    [InlineData("//?/UNC/nas/share")]
    [InlineData("//./C:/")]
    [InlineData("Games\\saves")]
    [InlineData("")]
    [InlineData(" ")]
    public void ValidateLocalPathRejectsRootsAndRelativePaths(string path) =>
        Assert.Throws<ArgumentException>(() => GameSavesPaths.ValidateLocalPath(path));

    [Theory]
    [InlineData(@"C:\Games\saves")]
    [InlineData(@"C:\Games\Saves")]
    [InlineData("C:/Games/saves")]
    [InlineData(@"C:\Games\..\Games\saves")]
    [InlineData("/tmp/game-saves")]
    [InlineData("/tmp/saves")]
    [InlineData("/tmp/../tmp/games")]
    [InlineData(@"\\nas\share\folder")]
    [InlineData("//nas/share/Games/../saves")]
    public void ValidateLocalPathAcceptsNormalizedSubfolders(string path) =>
        GameSavesPaths.ValidateLocalPath(path);

    [Fact]
    public async Task FileStoreMissingDirectoryReturnsFalseAndEnumerationErrorsPropagate()
    {
        var store = new SystemGameSavesFileStore();
        var blocker = Path.Combine(_root, "blocker");
        File.WriteAllText(blocker, "not a directory");
        var invalid = Path.Combine(blocker, "child");
        var tooLong = Path.Combine(_root, new string('a', 5000));

        Assert.False(await store.HasEntriesAsync(Path.Combine(_root, "missing")));
        Assert.False(await store.HasEntriesAsync(invalid));
        Assert.True(await store.DirectoryExistsAsync(_root));
        Assert.False(await store.DirectoryExistsAsync(Path.Combine(_root, "missing")));
        Assert.False(await store.DirectoryExistsAsync(invalid));
        var dirExistsFaulted = store.DirectoryExistsAsync(tooLong);
        await Assert.ThrowsAsync<PathTooLongException>(() => dirExistsFaulted);
        Assert.True(dirExistsFaulted.IsFaulted);
        var hasEntriesFaulted = store.HasEntriesAsync(tooLong);
        await Assert.ThrowsAsync<PathTooLongException>(() => hasEntriesFaulted);
        Assert.True(hasEntriesFaulted.IsFaulted);
        var copyMissing = store.CopyAsync(Path.Combine(_root, "missing"), Path.Combine(_root, "dest"));
        await Assert.ThrowsAsync<DirectoryNotFoundException>(() => copyMissing);
        Assert.True(copyMissing.IsFaulted);
        Assert.False(Directory.Exists(Path.Combine(_root, "dest")));
        var copyTooLong = store.CopyAsync(tooLong, Path.Combine(_root, "dest"));
        await Assert.ThrowsAsync<PathTooLongException>(() => copyTooLong);
        Assert.True(copyTooLong.IsFaulted);
    }
}
