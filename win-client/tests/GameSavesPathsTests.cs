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
    [InlineData("Games\\saves")]
    [InlineData("")]
    [InlineData(" ")]
    public void ValidateLocalPathRejectsRootsAndRelativePaths(string path) =>
        Assert.Throws<ArgumentException>(() => GameSavesPaths.ValidateLocalPath(path));

    [Theory]
    [InlineData(@"C:\Games\saves")]
    [InlineData("C:/Games/saves")]
    [InlineData(@"C:\Games\..\Games\saves")]
    [InlineData("/tmp/game-saves")]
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
        await Assert.ThrowsAsync<PathTooLongException>(() => store.HasEntriesAsync(tooLong));
        await store.CopyAsync(Path.Combine(_root, "missing"), Path.Combine(_root, "dest"));
        Assert.False(Directory.Exists(Path.Combine(_root, "dest")));
        await Assert.ThrowsAsync<PathTooLongException>(() => store.CopyAsync(tooLong, Path.Combine(_root, "dest")));
    }
}
