using GameClub.Client.Infrastructure.Updates;
using Xunit;

namespace GameClub.Client.Tests;

public sealed class ClientPackageCompatibilityTests
{
    [Fact]
    public void MissingInstalledComponentsDefaultToProtocolOneRange()
    {
        Assert.Null(InstalledComponentState.Default.Sha256);
        Assert.Equal(1, InstalledComponentState.Default.Protocol);
        Assert.Equal(1, InstalledComponentState.Default.MinPeerProtocol);
        Assert.Equal(1, InstalledComponentState.Default.MaxPeerProtocol);
        ClientPackageCompatibility.EnsureCompatible(Manifest(Gui(1, 1, 1)));
        Assert.Throws<InvalidDataException>(() =>
            ClientPackageCompatibility.EnsureCompatible(Manifest(Gui(2, 1, 2))));
    }

    [Theory]
    [InlineData(2, 1, 2, 2, 1, 2, true)]
    [InlineData(1, 1, 1, 2, 1, 2, false)]
    [InlineData(2, 1, 2, 1, 1, 1, false)]
    [InlineData(2, 2, 2, 2, 1, 2, true)]
    [InlineData(3, 2, 3, 2, 2, 3, true)]
    public void PackageComponentsMustBeCompatibleInBothDirections(
        int guiProtocol, int guiMin, int guiMax,
        int watchdogProtocol, int watchdogMin, int watchdogMax, bool compatible)
    {
        var manifest = Manifest(
            Gui(guiProtocol, guiMin, guiMax),
            Watchdog(watchdogProtocol, watchdogMin, watchdogMax));
        if (compatible) ClientPackageCompatibility.EnsureCompatible(manifest);
        else Assert.Throws<InvalidDataException>(() => ClientPackageCompatibility.EnsureCompatible(manifest));
    }

    [Fact]
    public void ComponentAbsentFromPackageKeepsInstalledProtocols()
    {
        var guiOnly = Manifest(Gui(2, 1, 2));
        ClientPackageCompatibility.EnsureCompatible(guiOnly, new InstalledComponentsState(
            new InstalledComponentState(new string('a', 64), 1, 1, 1),
            new InstalledComponentState(new string('b', 64), 2, 1, 2)));
        Assert.Throws<InvalidDataException>(() => ClientPackageCompatibility.EnsureCompatible(
            guiOnly, new InstalledComponentsState(null,
                new InstalledComponentState(new string('b', 64), 1, 1, 1))));
    }

    [Fact]
    public void ManifestComponentsReplaceInstalledProtocols()
    {
        var bothNew = Manifest(Gui(2, 1, 2), Watchdog(2, 1, 2));
        ClientPackageCompatibility.EnsureCompatible(bothNew, new InstalledComponentsState(
            new InstalledComponentState(new string('a', 64), 1, 1, 1),
            new InstalledComponentState(new string('b', 64), 1, 1, 1)));
    }

    private static ClientReleaseManifest Manifest(params ClientReleaseComponent[] components) =>
        new(2, "v2.4.0", new string('a', 40), "win-x64", components,
            new string('b', 64), 1, 2, 2, 1, 1);

    private static ClientReleaseComponent Gui(int protocol, int minPeer, int maxPeer) =>
        new("gui", "HubShell.exe", new string('c', 64), 1, protocol, minPeer, maxPeer);

    private static ClientReleaseComponent Watchdog(int protocol, int minPeer, int maxPeer) =>
        new("watchdog", "HubShell.Watchdog.exe", new string('d', 64), 1, protocol, minPeer, maxPeer);
}
