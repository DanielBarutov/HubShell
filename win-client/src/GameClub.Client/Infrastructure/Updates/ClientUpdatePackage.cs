using System.IO.Compression;
using System.Security.Cryptography;
using System.Text.Json;
using System.Text.Json.Serialization;
using System.Text.RegularExpressions;

namespace GameClub.Client.Infrastructure.Updates;

public sealed record ClientReleaseComponent(
    string Name,
    string FileName,
    string Sha256,
    long Bytes,
    int Protocol,
    int MinPeerProtocol,
    int MaxPeerProtocol);

public sealed record ClientReleaseManifest(
    int SchemaVersion,
    string ReleaseId,
    string Commit,
    string Runtime,
    ClientReleaseComponent[] Components,
    string ArchiveSha256,
    long ArchiveBytes,
    int MinUpdaterProtocol,
    int MaxUpdaterProtocol,
    int MinBackendProtocol,
    int MaxBackendProtocol)
{
    [JsonIgnore] public ClientReleaseComponent? GuiComponent => Components?.FirstOrDefault(c => c?.Name == "gui");
    [JsonIgnore] public ClientReleaseComponent? WatchdogComponent => Components?.FirstOrDefault(c => c?.Name == "watchdog");
    [JsonIgnore] public string ExecutableName => RequireGui().FileName;
    [JsonIgnore] public string ExecutableSha256 => RequireGui().Sha256;
    [JsonIgnore] public long ExecutableBytes => RequireGui().Bytes;

    internal ClientReleaseComponent RequireGui() =>
        GuiComponent ?? throw new InvalidDataException("Release package has no GUI component");
}

public static class ClientUpdatePackage
{
    private const long MaxArtifactBytes = 512L * 1024 * 1024;

    internal static string? ExpectedFileName(string? name) => name switch
    {
        "gui" => "HubShell.exe",
        "watchdog" => "HubShell.Watchdog.exe",
        _ => null,
    };

    private static readonly JsonSerializerOptions JsonOptions = new()
    {
        PropertyNamingPolicy = JsonNamingPolicy.CamelCase,
        UnmappedMemberHandling = JsonUnmappedMemberHandling.Disallow,
    };

    public static ClientReleaseManifest VerifyManifest(
        byte[] manifestBytes, byte[] signature, string trustedPublicKeyPem,
        int backendProtocol, int updaterProtocol)
    {
        if (manifestBytes.Length is 0 or > 16384)
            throw new InvalidDataException("Invalid release manifest size");
        using var rsa = RSA.Create();
        rsa.ImportFromPem(trustedPublicKeyPem);
        if (rsa.KeySize < 2048 || !rsa.VerifyData(manifestBytes, signature,
                HashAlgorithmName.SHA256, RSASignaturePadding.Pkcs1))
            throw new CryptographicException("Untrusted release manifest");
        var manifest = JsonSerializer.Deserialize<ClientReleaseManifest>(manifestBytes, JsonOptions)
            ?? throw new InvalidDataException("Missing release manifest");
        if (manifest.SchemaVersion != 2 || manifest.Runtime != "win-x64"
            || !Regex.IsMatch(manifest.ReleaseId ?? "", @"\A[A-Za-z0-9][A-Za-z0-9._-]{0,127}\z")
            || !Regex.IsMatch(manifest.Commit ?? "", @"\A[a-f0-9]{40}\z")
            || manifest.Components is null || manifest.Components.Length is < 1 or > 2
            || !IsHash(manifest.ArchiveSha256)
            || manifest.ArchiveBytes is <= 0 or > MaxArtifactBytes
            || !IsRange(manifest.MinUpdaterProtocol, manifest.MaxUpdaterProtocol)
            || !IsRange(manifest.MinBackendProtocol, manifest.MaxBackendProtocol)
            || updaterProtocol < manifest.MinUpdaterProtocol || updaterProtocol > manifest.MaxUpdaterProtocol
            || backendProtocol < manifest.MinBackendProtocol || backendProtocol > manifest.MaxBackendProtocol)
            throw new InvalidDataException("Invalid or incompatible release manifest");
        var names = new HashSet<string>(StringComparer.Ordinal);
        foreach (var component in manifest.Components)
        {
            if (component is null || !IsValidComponent(component) || !names.Add(component.Name))
                throw new InvalidDataException("Invalid or incompatible release manifest");
        }
        return manifest;
    }

    public static async Task<string> ExtractVerifiedExecutableAsync(
        ClientReleaseManifest manifest, string archivePath, string stagingDirectory,
        CancellationToken cancellationToken = default)
    {
        var gui = manifest.RequireGui();
        var staged = await ExtractVerifiedComponentsAsync(manifest, archivePath, stagingDirectory, cancellationToken);
        return staged[gui.Name];
    }

    public static async Task<IReadOnlyDictionary<string, string>> ExtractVerifiedComponentsAsync(
        ClientReleaseManifest manifest, string archivePath, string stagingDirectory,
        CancellationToken cancellationToken = default)
    {
        var components = manifest.Components;
        if (components is null || components.Length is < 1 or > 2)
            throw new InvalidDataException("Release manifest has no components");
        await using var archiveStream = new FileStream(archivePath, FileMode.Open,
            FileAccess.Read, FileShare.Read, 81920, useAsync: true);
        if (archiveStream.Length != manifest.ArchiveBytes
            || !MatchesHash(await SHA256.HashDataAsync(archiveStream, cancellationToken), manifest.ArchiveSha256))
            throw new InvalidDataException("Release archive does not match signed manifest");
        archiveStream.Position = 0;
        using var archive = new ZipArchive(archiveStream, ZipArchiveMode.Read, leaveOpen: true);
        if (archive.Entries.Count != components.Length)
            throw new InvalidDataException("Release archive must contain only manifest components");
        var entries = new List<(ClientReleaseComponent Component, ZipArchiveEntry Entry, string FileName)>();
        var names = new HashSet<string>(StringComparer.Ordinal);
        for (var index = 0; index < components.Length; index++)
        {
            var component = components[index];
            var fileName = component is null ? null : ExpectedFileName(component.Name);
            if (component is null || fileName is null || component.FileName != fileName
                || !names.Add(component.Name) || !IsHash(component.Sha256)
                || component.Bytes is <= 0 or > MaxArtifactBytes)
                throw new InvalidDataException("Invalid component in release manifest");
            var entry = archive.Entries[index];
            var unixType = (entry.ExternalAttributes >> 16) & 0xF000;
            if (entry.FullName != fileName || entry.Length != component.Bytes
                || unixType is not (0 or 0x8000) || (entry.ExternalAttributes & 0x10) != 0)
                throw new InvalidDataException("Invalid component entry in release archive");
            entries.Add((component, entry, fileName));
        }
        Directory.CreateDirectory(stagingDirectory);
        if ((File.GetAttributes(stagingDirectory) & FileAttributes.ReparsePoint) != 0)
            throw new InvalidDataException("Staging directory cannot be a link");
        var staged = new Dictionary<string, string>(StringComparer.Ordinal);
        var created = new List<string>();
        try
        {
            foreach (var (component, entry, fileName) in entries)
            {
                var destination = Path.Combine(stagingDirectory, fileName + ".new");
                await using (var output = new FileStream(destination, FileMode.CreateNew,
                                 FileAccess.Write, FileShare.None, 81920, useAsync: true))
                {
                    created.Add(destination);
                    using var hash = IncrementalHash.CreateHash(HashAlgorithmName.SHA256);
                    await using var input = entry.Open();
                    var buffer = new byte[81920];
                    long written = 0;
                    int count;
                    while ((count = await input.ReadAsync(buffer, cancellationToken)) != 0)
                    {
                        written = checked(written + count);
                        if (written > component.Bytes)
                            throw new InvalidDataException("Component exceeds signed size");
                        hash.AppendData(buffer, 0, count);
                        await output.WriteAsync(buffer.AsMemory(0, count), cancellationToken);
                    }
                    if (written != component.Bytes
                        || !MatchesHash(hash.GetHashAndReset(), component.Sha256))
                        throw new InvalidDataException("Component does not match signed manifest");
                    await output.FlushAsync(cancellationToken);
                    output.Flush(flushToDisk: true);
                }
                staged[component.Name] = destination;
            }
            return staged;
        }
        catch
        {
            foreach (var path in created)
            {
                try { File.Delete(path); }
                catch (Exception error) when (error is IOException or UnauthorizedAccessException) { }
            }
            throw;
        }
    }

    private static bool IsValidComponent(ClientReleaseComponent component) =>
        ExpectedFileName(component.Name) is { } fileName
        && component.FileName == fileName
        && IsHash(component.Sha256)
        && component.Bytes is > 0 and <= MaxArtifactBytes
        && component.Protocol > 0
        && IsRange(component.MinPeerProtocol, component.MaxPeerProtocol);

    private static bool IsRange(int minimum, int maximum) => minimum >= 1 && maximum >= minimum;

    private static bool IsHash(string? value) =>
        Regex.IsMatch(value ?? "", @"\A[a-f0-9]{64}\z");

    private static bool MatchesHash(byte[] actual, string expected) =>
        CryptographicOperations.FixedTimeEquals(actual, Convert.FromHexString(expected));
}
