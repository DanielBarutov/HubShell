using System.Text.Json;
using System.Text.RegularExpressions;

namespace GameClub.Client.Infrastructure.Updates;

internal sealed class ClientReleaseSource(HttpClient http, Uri backend, string publicKey)
{
    internal static string? EmbeddedPublicKey()
    {
        using var resource = typeof(ClientReleaseSource).Assembly.GetManifestResourceStream("HubShell.ReleasePublicKey.pem");
        if (resource is null) return null;
        using var reader = new StreamReader(resource);
        return reader.ReadToEnd();
    }

    internal async Task<ClientReleaseManifest> LoadCurrentManifestAsync(CancellationToken token)
    {
        var pointer = await DownloadAsync("/api/v1/client-updates/releases/current", 1024, token);
        using var document = JsonDocument.Parse(pointer);
        var releaseId = document.RootElement.GetProperty("release_id").GetString();
        if (!Regex.IsMatch(releaseId ?? "", @"\A[A-Za-z0-9][A-Za-z0-9._-]{0,127}\z"))
            throw new InvalidDataException("Invalid current release identifier");
        return await LoadManifestAsync(releaseId!, 1, token);
    }

    internal async Task<ClientReleaseManifest> LoadManifestAsync(string releaseId, int backendProtocol, CancellationToken token)
    {
        var release = ReleasePath(releaseId);
        var bytes = await DownloadAsync(release + "release.json", 16384, token);
        var signature = await DownloadAsync(release + "release.json.sig", 2048, token);
        var manifest = ClientUpdatePackage.VerifyManifest(bytes, signature, publicKey, backendProtocol, 2);
        if (manifest.ReleaseId != releaseId)
            throw new InvalidDataException("Signed package does not match the requested release");
        return manifest;
    }

    private static string ReleasePath(string releaseId) =>
        $"/api/v1/client-updates/releases/{Uri.EscapeDataString(releaseId)}/";

    internal async Task<string> StageAsync(ClientReleaseManifest manifest, string directory, CancellationToken token, Action<long, long>? onDownload = null, Action? onVerify = null)
    {
        var gui = manifest.RequireGui();
        var staged = await StageComponentsAsync(manifest, directory, token, onDownload, onVerify);
        return staged[gui.Name];
    }

    internal async Task<IReadOnlyDictionary<string, string>> StageComponentsAsync(
        ClientReleaseManifest manifest, string directory, CancellationToken token,
        Action<long, long>? onDownload = null, Action? onVerify = null)
    {
        var components = manifest.Components
            ?? throw new InvalidDataException("Release manifest has no components");
        if (components.Length is < 1 or > 2)
            throw new InvalidDataException("Release manifest has no components");
        Directory.CreateDirectory(directory);
        if ((File.GetAttributes(directory) & FileAttributes.ReparsePoint) != 0)
            throw new InvalidDataException("Update staging cannot be a link");
        var expected = new Dictionary<string, (ClientReleaseComponent Component, string Path)>(StringComparer.Ordinal);
        foreach (var component in components)
        {
            var fileName = component is null ? null : ClientUpdatePackage.ExpectedFileName(component.Name);
            if (component is null || fileName is null || component.FileName != fileName
                || !expected.TryAdd(component.Name, (component, Path.Combine(directory, fileName + ".new"))))
                throw new InvalidDataException("Invalid component in release manifest");
        }
        if (expected.Values.All(value => File.Exists(value.Path)
                && ClientExecutableInstaller.Hash(value.Path) == value.Component.Sha256))
            return expected.ToDictionary(pair => pair.Key, pair => pair.Value.Path, StringComparer.Ordinal);
        foreach (var value in expected.Values)
            if (File.Exists(value.Path)) File.Delete(value.Path);
        var archivePath = Path.Combine(directory, "HubShell.zip");
        using var request = new HttpRequestMessage(HttpMethod.Get, new Uri(backend, ReleasePath(manifest.ReleaseId) + "HubShell.zip"));
        using var response = await http.SendAsync(request, HttpCompletionOption.ResponseHeadersRead, token);
        response.EnsureSuccessStatusCode();
        await using (var output = new FileStream(archivePath, FileMode.Create, FileAccess.Write, FileShare.None, 81920, true))
        await using (var input = await response.Content.ReadAsStreamAsync(token))
        {
            var buffer = new byte[81920];
            long size = 0;
            int count;
            var reported = -1;
            onDownload?.Invoke(0, manifest.ArchiveBytes);
            while ((count = await input.ReadAsync(buffer, token)) != 0)
            {
                size += count;
                if (size > manifest.ArchiveBytes) throw new InvalidDataException("Archive exceeds signed size");
                await output.WriteAsync(buffer.AsMemory(0, count), token);
                var percent = (int)(100 * size / manifest.ArchiveBytes);
                if (percent != reported)
                {
                    reported = percent;
                    onDownload?.Invoke(size, manifest.ArchiveBytes);
                }
            }
            if (size != manifest.ArchiveBytes) throw new InvalidDataException("Incomplete archive");
        }
        onVerify?.Invoke();
        return await ClientUpdatePackage.ExtractVerifiedComponentsAsync(manifest, archivePath, directory, token);
    }

    private async Task<byte[]> DownloadAsync(string path, int limit, CancellationToken token)
    {
        using var response = await http.GetAsync(new Uri(backend, path), HttpCompletionOption.ResponseHeadersRead, token);
        response.EnsureSuccessStatusCode();
        await using var input = await response.Content.ReadAsStreamAsync(token);
        using var output = new MemoryStream();
        var buffer = new byte[4096];
        int count;
        while ((count = await input.ReadAsync(buffer, token)) != 0)
        {
            if (output.Length + count > limit) throw new InvalidDataException("Release metadata exceeds limit");
            output.Write(buffer, 0, count);
        }
        return output.ToArray();
    }
}
