namespace GameClub.Client.Infrastructure.Updates;

public sealed record InstalledComponentState(string? Sha256, int Protocol, int MinPeerProtocol, int MaxPeerProtocol)
{
    public static InstalledComponentState Default { get; } = new(null, 1, 1, 1);
}

public sealed record InstalledComponentsState(InstalledComponentState? Gui, InstalledComponentState? Watchdog);

public static class ClientPackageCompatibility
{
    public static void EnsureCompatible(ClientReleaseManifest manifest, InstalledComponentsState? installed = null)
    {
        var gui = Resolve(manifest.GuiComponent, installed?.Gui);
        var watchdog = Resolve(manifest.WatchdogComponent, installed?.Watchdog);
        if (gui.MinPeerProtocol > watchdog.Protocol || watchdog.Protocol > gui.MaxPeerProtocol
            || watchdog.MinPeerProtocol > gui.Protocol || gui.Protocol > watchdog.MaxPeerProtocol)
            throw new InvalidDataException("Release package components are not protocol compatible");
    }

    private static InstalledComponentState Resolve(
        ClientReleaseComponent? component, InstalledComponentState? installed) =>
        component is not null
            ? new InstalledComponentState(component.Sha256, component.Protocol,
                component.MinPeerProtocol, component.MaxPeerProtocol)
            : installed ?? InstalledComponentState.Default;
}
