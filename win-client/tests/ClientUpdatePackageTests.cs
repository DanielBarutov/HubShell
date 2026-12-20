using System.IO.Compression;
using System.Security.Cryptography;
using System.Text;
using System.Text.Json;
using GameClub.Client.Infrastructure.Updates;
using Xunit;

namespace GameClub.Client.Tests;

public sealed class ClientUpdatePackageTests
{
    [Theory]
    [InlineData("updated", 2, "updated")]
    [InlineData("unavailable", 3, "unavailable")]
    [InlineData("deferred", 1, "deferred")]
    [InlineData(UpdatePreflight.ServerUnavailable, 3, UpdatePreflight.ServerUnavailable)]
    [InlineData(UpdatePreflight.LedgerUnreadable, 1, UpdatePreflight.LedgerUnreadable)]
    [InlineData(UpdatePreflight.CheckpointUnconfirmed, 1, UpdatePreflight.CheckpointUnconfirmed)]
    [InlineData(UpdatePreflight.ServerRejected, 1, UpdatePreflight.ServerRejected)]
    [InlineData("rolled_back", 1, "rolled_back")]
    [InlineData("current", 1, "current")]
    public async Task StartupWaitsForNetworkAndRetriesOnlyUnavailable(
        string outcome, int expectedAttempts, string expectedResult)
    {
        var delays = new List<TimeSpan>();
        var attempts = 0;
        using var lifetime = new CancellationTokenSource();

        var result = await StartupClientUpdate.RunWithStartupRetriesAsync(token =>
        {
            Assert.Equal(lifetime.Token, token);
            Assert.Equal(++attempts, delays.Count);
            return Task.FromResult(outcome == "updated" && attempts == 1 ? "unavailable" : outcome);
        }, (delay, token) =>
        {
            Assert.Equal(lifetime.Token, token);
            delays.Add(delay);
            return Task.CompletedTask;
        }, lifetime.Token);

        Assert.Equal(expectedResult, result);
        Assert.Equal(expectedAttempts, attempts);
        Assert.Equal(TimeSpan.FromSeconds(10), delays[0]);
        Assert.All(delays.Skip(1), delay => Assert.Equal(TimeSpan.FromSeconds(5), delay));
    }

    [Theory]
    [InlineData(UpdatePreflight.ServerUnavailable, 1, "updated")]
    [InlineData("unavailable", 0, "unavailable")]
    [InlineData(UpdatePreflight.LedgerUnreadable, 0, UpdatePreflight.LedgerUnreadable)]
    public async Task ManualUpdateRetriesOnlyTemporaryConfirmationFailure(
        string firstResult, int expectedDelays, string expectedResult)
    {
        // Ручное обновление повторяет временный отказ сверки после восстановления связи.
        var delays = new List<TimeSpan>();
        var result = await StartupClientUpdate.RunWithStartupRetriesAsync(
            _ => Task.FromResult(delays.Count == 0 ? firstResult : "updated"),
            (delay, _) =>
            {
                delays.Add(delay);
                return Task.CompletedTask;
            }, CancellationToken.None, manual: true);

        Assert.Equal(expectedResult, result);
        Assert.Equal(expectedDelays, delays.Count);
        Assert.All(delays, delay => Assert.Equal(TimeSpan.FromSeconds(5), delay));
    }

    [Theory]
    [InlineData(true)]
    [InlineData(false)]
    public async Task CurrentReleaseStagesOnlyWithTrustedSignature(bool trusted)
    {
        using var package = new Package();
        using var otherKey = RSA.Create(2048);
        using var http = new HttpClient(new ReleaseMirror(package));
        var key = trusted ? package.PublicKey : otherKey.ExportSubjectPublicKeyInfoPem();
        var source = new ClientReleaseSource(http, new Uri("http://club.local"), key);
        if (!trusted)
        {
            await Assert.ThrowsAsync<CryptographicException>(() =>
                source.LoadCurrentManifestAsync(CancellationToken.None));
            Assert.False(Directory.Exists(package.Staging));
            return;
        }

        var manifest = await source.LoadCurrentManifestAsync(CancellationToken.None);
        var staged = await source.StageAsync(manifest, package.Staging, CancellationToken.None);
        Assert.Equal(package.Executable, await File.ReadAllBytesAsync(staged));
    }

    [Fact]
    public async Task RolledBackSameReleaseIsRetriedOnNextCheck()
    {
        using var package = new Package();
        using var http = new HttpClient(new ReleaseMirror(package));
        var directory = Path.GetDirectoryName(package.ArchivePath)!;
        var executable = Path.Combine(directory, "HubShell.exe");
        var oldBytes = Encoding.UTF8.GetBytes("previous binary");
        await File.WriteAllBytesAsync(executable, oldBytes);
        var state = new ClientUpdateStateStore(directory);
        var update = new StartupClientUpdate(directory,
            new ClientReleaseSource(http, new Uri("http://club.local"), package.PublicKey));

        Assert.Equal("rolled_back", await update.RunAsync(
            _ => Task.FromResult(true), (_, _) => Task.FromResult(false),
            _ => Task.CompletedTask, CancellationToken.None));
        Assert.Equal(oldBytes, await File.ReadAllBytesAsync(executable));
        var rolledBack = state.Read()!;
        Assert.True(rolledBack.Startup);
        Assert.Equal("rolled_back", rolledBack.Stage);
        Assert.Equal(package.Manifest.ExecutableSha256, rolledBack.ExecutableSha256);
        Assert.False(rolledBack.Blocked);

        Assert.Equal("updated", await update.RunAsync(
            _ => Task.FromResult(true), (_, _) => Task.FromResult(true),
            _ => Task.CompletedTask, CancellationToken.None));
        Assert.Equal(package.Executable, await File.ReadAllBytesAsync(executable));
        var completed = state.Read()!;
        Assert.Equal("completed", completed.Stage);
        Assert.Equal(package.Manifest.ExecutableSha256, completed.ExecutableSha256);
        Assert.False(completed.Blocked);
    }

    [Theory]
    [InlineData(false, false, "deferred")]
    [InlineData(true, false, "rolled_back")]
    [InlineData(true, true, "updated")]
    public async Task StartupReplacementRequiresReadinessAndRestoresPreviousOnFailedLaunch(
        bool ready, bool healthy, string expected)
    {
        using var package = new Package();
        using var http = new HttpClient(new ReleaseMirror(package));
        var directory = Path.GetDirectoryName(package.ArchivePath)!;
        var executable = Path.Combine(directory, "HubShell.exe");
        var oldBytes = Encoding.UTF8.GetBytes("previous binary");
        await File.WriteAllBytesAsync(executable, oldBytes);

        var source = new ClientReleaseSource(http, new Uri("http://club.local"), package.PublicKey);
        var update = new StartupClientUpdate(directory, source);
        bool launched = false;
        bool stopped = false;
        var result = await update.RunAsync(
            _ => Task.FromResult(ready),
            async (manifest, token) =>
            {
                launched = true;
                Assert.Equal(package.Manifest.ReleaseId, manifest.ReleaseId);
                Assert.Equal(package.Manifest.Components, manifest.Components);
                Assert.Equal(package.Manifest.ArchiveSha256, manifest.ArchiveSha256);
                Assert.Equal(package.Executable, await File.ReadAllBytesAsync(executable, token));
                Assert.True(new ClientUpdateStateStore(directory).Read()!.Blocked);
                return healthy;
            },
            _ => { stopped = true; return Task.CompletedTask; },
            CancellationToken.None);

        Assert.Equal(expected, result);
        Assert.Equal(ready, launched);
        Assert.Equal(ready && !healthy, stopped);
        Assert.Equal(ready && healthy ? package.Executable : oldBytes, await File.ReadAllBytesAsync(executable));
        Assert.False(new ClientUpdateStateStore(directory).Read()?.Blocked ?? false);
        Assert.Equal("existing configuration", await File.ReadAllTextAsync(package.ConfigurationPath));
    }

    [Fact]
    public async Task UpdatePublishesDownloadVerificationAndRollbackInOrder()
    {
        using var package = new Package();
        using var http = new HttpClient(new ReleaseMirror(package));
        var directory = Path.GetDirectoryName(package.ArchivePath)!;
        await File.WriteAllTextAsync(Path.Combine(directory, "HubShell.exe"), "previous binary");
        var update = new StartupClientUpdate(directory,
            new ClientReleaseSource(http, new Uri("http://club.local"), package.PublicKey));
        var operation = Guid.NewGuid();
        var stages = new List<string>();
        var archiveBytes = 0L;
        var result = await update.RunAsync(_ => Task.FromResult(true), (_, _) => Task.FromResult(false),
            _ => Task.CompletedTask, CancellationToken.None, (_, _) => Task.FromResult(true),
            (stage, release, received, total) =>
            {
                if (stages.LastOrDefault() != stage) stages.Add(stage);
                if (stage == "download" && received == total) archiveBytes = total;
                new UpdateProgress(operation, stage, release, received, total).Write(directory);
            });
        Assert.Equal("rolled_back", result);
        Assert.Equal(["download", "verify", "ready", "close", "install", "launch", "rollback"], stages);
        Assert.Equal(package.Manifest.ArchiveBytes, archiveBytes);
        Assert.Equal(new UpdateProgress(operation, "rollback", package.Manifest.ReleaseId),
            UpdateProgress.Read(directory));
    }

    [Fact]
    public async Task ManualReadinessChangeReleasesBlockAndAllowsRetry()
    {
        using var package = new Package();
        using var http = new HttpClient(new ReleaseMirror(package));
        var directory = Path.GetDirectoryName(package.ArchivePath)!;
        var executable = Path.Combine(directory, "HubShell.exe");
        await File.WriteAllTextAsync(executable, "running binary");
        var update = new StartupClientUpdate(directory,
            new ClientReleaseSource(http, new Uri("http://club.local"), package.PublicKey));
        var state = new ClientUpdateStateStore(directory);
        var result = await update.RunAsync(_ => Task.FromResult(true),
            (_, _) => throw new InvalidOperationException("The running GUI refused to close"), _ => Task.CompletedTask,
            CancellationToken.None, (journal, _) =>
            {
                Assert.Equal(journal, state.Read());
                Assert.True(journal.Blocked);
                return Task.FromResult(false);
            });
        Assert.Equal("deferred", result);
        Assert.Equal("running binary", await File.ReadAllTextAsync(executable));
        Assert.False(state.Read()!.Blocked);

        result = await update.RunAsync(_ => Task.FromResult(true), (_, _) => Task.FromResult(true),
            _ => Task.CompletedTask, CancellationToken.None, (_, _) => Task.FromResult(true));
        Assert.Equal("updated", result);
        Assert.Equal(package.Executable, await File.ReadAllBytesAsync(executable));
    }

    [Theory]
    [InlineData(true)]
    [InlineData(false)]
    public async Task UnavailableOrDamagedStartupReleaseLeavesCurrentExecutable(bool offline)
    {
        using var package = new Package();
        using var http = new HttpClient(new ReleaseMirror(package, offline));
        var directory = Path.GetDirectoryName(package.ArchivePath)!;
        var executable = Path.Combine(directory, "HubShell.exe");
        await File.WriteAllTextAsync(executable, "current binary");
        if (!offline)
        {
            var damaged = await File.ReadAllBytesAsync(package.ArchivePath);
            damaged[0] ^= 1;
            await File.WriteAllBytesAsync(package.ArchivePath, damaged);
        }
        var update = new StartupClientUpdate(directory,
            new ClientReleaseSource(http, new Uri("http://club.local"), package.PublicKey));
        Assert.Equal("unavailable", await update.RunAsync(
            _ => throw new InvalidOperationException("Failed download must not reach readiness"),
            (_, _) => throw new InvalidOperationException("Failed download must not launch a candidate"),
            _ => throw new InvalidOperationException("Failed download must not stop GUI"),
            CancellationToken.None));
        Assert.Equal("current binary", await File.ReadAllTextAsync(executable));
        Assert.Null(new ClientUpdateStateStore(directory).Read());
    }

    [Fact]
    public async Task InterruptedStartupReplacementRestoresVerifiedPreviousExecutable()
    {
        using var package = new Package();
        using var http = new HttpClient(new ReleaseMirror(package));
        var directory = Path.GetDirectoryName(package.ArchivePath)!;
        var state = new ClientUpdateStateStore(directory);
        var installer = new ClientExecutableInstaller(directory, state);
        await File.WriteAllTextAsync(installer.ExecutablePath, "old binary");
        var staged = await ClientUpdatePackage.ExtractVerifiedExecutableAsync(
            package.Manifest, package.ArchivePath, package.Staging);
        var operation = Guid.NewGuid();
        installer.Install(staged, package.Manifest, new ClientUpdateJournal(operation, operation,
            package.Manifest.ReleaseId, package.Manifest.ExecutableSha256, "closing", true, Startup: true));
        Assert.Equal("verifying", state.Read()?.Stage);

        var source = new ClientReleaseSource(http, new Uri("http://club.local"), package.PublicKey);
        var update = new StartupClientUpdate(directory, source);
        var diagnostics = new List<(string Stage, string Release)>();
        Assert.Equal("rolled_back", await update.RunAsync(
            _ => throw new InvalidOperationException("Recovery must run before checking readiness"),
            (_, _) => throw new InvalidOperationException("Recovery must run before launching the candidate"),
            _ => Task.CompletedTask, CancellationToken.None,
            diagnosticStage: (stage, release) => diagnostics.Add((stage, release))));
        Assert.Equal(("recovery", package.Manifest.ReleaseId), Assert.Single(diagnostics));
        Assert.Equal(UpdatePreflight.InterruptedUpdate, update.LastReason);
        Assert.Equal("stage=verifying", update.LastDetail);
        Assert.Equal("old binary", await File.ReadAllTextAsync(installer.ExecutablePath));
        Assert.False(state.Read()!.Blocked);
    }

    private sealed class ReleaseMirror(Package package, bool offline = false) : HttpMessageHandler
    {
        protected override Task<HttpResponseMessage> SendAsync(HttpRequestMessage request, CancellationToken token)
        {
            Assert.Null(request.Headers.Authorization);
            if (offline) throw new HttpRequestException("Club server is unavailable");
            const string root = "/api/v1/client-updates/releases/";
            var release = root + package.Manifest.ReleaseId + "/";
            var path = request.RequestUri!.AbsolutePath;
            var bytes = path == root + "current"
                ? JsonSerializer.SerializeToUtf8Bytes(new { release_id = package.Manifest.ReleaseId })
                : path == release + "release.json" ? package.ManifestBytes()
                : path == release + "release.json.sig" ? package.Sign(package.ManifestBytes())
                : path == release + "HubShell.zip" ? File.ReadAllBytes(package.ArchivePath)
                : throw new InvalidOperationException(path);
            return Task.FromResult(new HttpResponseMessage(System.Net.HttpStatusCode.OK)
            {
                Content = new ByteArrayContent(bytes),
            });
        }
    }

    [Fact]
    public async Task SignedExeOnlyArchiveExtractsWithoutTouchingInstallationData()
    {
        using var package = new Package();
        var manifest = package.Verify();
        var staged = await ClientUpdatePackage.ExtractVerifiedExecutableAsync(
            manifest, package.ArchivePath, package.Staging);
        Assert.Equal(package.Executable, await File.ReadAllBytesAsync(staged));
        Assert.Equal("existing configuration", await File.ReadAllTextAsync(package.ConfigurationPath));
    }

    [Fact]
    public void ChangedManifestAndUntrustedSigningKeyAreRejected()
    {
        using var package = new Package();
        var bytes = package.ManifestBytes();
        var signature = package.Sign(bytes);
        bytes[^1] ^= 1;
        Assert.Throws<CryptographicException>(() => ClientUpdatePackage.VerifyManifest(
            bytes, signature, package.PublicKey, 1, 2));
        using var otherKey = RSA.Create(2048);
        Assert.Throws<CryptographicException>(() => ClientUpdatePackage.VerifyManifest(
            package.ManifestBytes(), package.Sign(package.ManifestBytes()),
            otherKey.ExportSubjectPublicKeyInfoPem(), 1, 2));
    }

    [Theory]
    [InlineData("../HubShell.exe")]
    [InlineData("folder/HubShell.exe")]
    [InlineData("server.ini")]
    public async Task ArchiveCannotExtractAnyOtherPath(string entryName)
    {
        using var package = new Package(entryName);
        await Assert.ThrowsAsync<InvalidDataException>(() =>
            ClientUpdatePackage.ExtractVerifiedExecutableAsync(package.Verify(), package.ArchivePath, package.Staging));
        Assert.False(Directory.Exists(package.Staging));
    }

    [Fact]
    public async Task ArchiveCannotContainConfigurationOrSymbolicLinks()
    {
        using var extra = new Package(extraEntry: true);
        await Assert.ThrowsAsync<InvalidDataException>(() =>
            ClientUpdatePackage.ExtractVerifiedExecutableAsync(extra.Verify(), extra.ArchivePath, extra.Staging));
        using var link = new Package(symlink: true);
        await Assert.ThrowsAsync<InvalidDataException>(() =>
            ClientUpdatePackage.ExtractVerifiedExecutableAsync(link.Verify(), link.ArchivePath, link.Staging));
    }

    [Fact]
    public async Task CorruptArchiveAndExecutableHashMismatchDoNotLeaveAStagedExecutable()
    {
        using var package = new Package();
        var valid = package.Verify();
        var bytes = await File.ReadAllBytesAsync(package.ArchivePath);
        bytes[0] ^= 1;
        await File.WriteAllBytesAsync(package.ArchivePath, bytes);
        await Assert.ThrowsAsync<InvalidDataException>(() =>
            ClientUpdatePackage.ExtractVerifiedExecutableAsync(valid, package.ArchivePath, package.Staging));
        using var wrongExe = new Package();
        var manifest = wrongExe.Verify(wrongExe.Manifest with {
            Components = new[] { wrongExe.Manifest.Components[0] with { Sha256 = new string('b', 64) } }
        });
        await Assert.ThrowsAsync<InvalidDataException>(() =>
            ClientUpdatePackage.ExtractVerifiedExecutableAsync(manifest, wrongExe.ArchivePath, wrongExe.Staging));
        Assert.False(File.Exists(Path.Combine(wrongExe.Staging, "HubShell.exe.new")));
    }

    [Fact]
    public async Task ExistingStagedFileIsNeverOverwrittenOrDeletedOnFailure()
    {
        using var package = new Package();
        Directory.CreateDirectory(package.Staging);
        var path = Path.Combine(package.Staging, "HubShell.exe.new");
        await File.WriteAllTextAsync(path, "previous staged data");
        await Assert.ThrowsAsync<IOException>(() => ClientUpdatePackage.ExtractVerifiedExecutableAsync(
            package.Verify(), package.ArchivePath, package.Staging));
        Assert.Equal("previous staged data", await File.ReadAllTextAsync(path));
    }

    [Fact]
    public void SignedButIncompatibleOrUnsafeMetadataIsRejected()
    {
        using var package = new Package();
        Assert.Throws<InvalidDataException>(() => package.Verify(package.Manifest with { MinUpdaterProtocol = 3 }));
        Assert.Throws<InvalidDataException>(() => package.Verify(package.Manifest with {
            MinUpdaterProtocol = 1, MaxUpdaterProtocol = 1 }));
        Assert.Throws<InvalidDataException>(() => package.Verify(package.Manifest with { MaxBackendProtocol = 0 }));
        Assert.Throws<InvalidDataException>(() => package.Verify(package.Manifest with { ReleaseId = "../release" }));
        Assert.Throws<InvalidDataException>(() => package.Verify(package.Manifest with {
            Components = new[] { package.Manifest.Components[0] with { Bytes = long.MaxValue } } }));
        Assert.Throws<InvalidDataException>(() => ClientUpdatePackage.VerifyManifest(
            package.ManifestBytes(), package.Sign(package.ManifestBytes()), package.PublicKey, 1, 1));
        Assert.Throws<InvalidDataException>(() => ClientUpdatePackage.VerifyManifest(
            package.ManifestBytes(), package.Sign(package.ManifestBytes()), package.PublicKey, 2, 2));
    }

    [Fact]
    public void SchemaTwoManifestRejectsOldOrMalformedFields()
    {
        using var package = new Package();
        var gui = package.Manifest.Components[0];
        var watchdog = new ClientReleaseComponent("watchdog", "HubShell.Watchdog.exe",
            package.Manifest.ArchiveSha256, 1, 1, 1, 1);
        var invalid = new[]
        {
            package.Manifest with { SchemaVersion = 1 },
            package.Manifest with { Components = Array.Empty<ClientReleaseComponent>() },
            package.Manifest with { Components = new[] { gui, gui } },
            package.Manifest with { Components = new[] { gui, watchdog, watchdog } },
            package.Manifest with { Components = new[] { gui with { Name = "server" } } },
            package.Manifest with { Components = new[] { gui with { FileName = "HubShell.Watchdog.exe" } } },
            package.Manifest with { Components = new[] { gui with { Sha256 = new string('A', 64) } } },
            package.Manifest with { Components = new[] { gui with { Bytes = 0 } } },
            package.Manifest with { Components = new[] { gui with { Bytes = 536870913 } } },
            package.Manifest with { Components = new[] { gui with { Protocol = 0 } } },
            package.Manifest with { Components = new[] { gui with { MinPeerProtocol = 0 } } },
            package.Manifest with { Components = new[] { gui with { MinPeerProtocol = 2, MaxPeerProtocol = 1 } } },
            package.Manifest with { ArchiveBytes = 0 },
            package.Manifest with { ArchiveBytes = 536870913 },
            package.Manifest with { ArchiveSha256 = new string('z', 64) },
            package.Manifest with { MinBackendProtocol = 2, MaxBackendProtocol = 1 },
            package.Manifest with { Commit = new string('A', 40) },
        };
        foreach (var manifest in invalid)
            Assert.Throws<InvalidDataException>(() => package.Verify(manifest));
        var bytes = package.ManifestBytes();
        var json = Encoding.UTF8.GetString(bytes);
        var withUnknown = Encoding.UTF8.GetBytes(json.Insert(json.LastIndexOf('}'), ",\"unexpected\":1"));
        Assert.Throws<JsonException>(() => ClientUpdatePackage.VerifyManifest(
            withUnknown, package.Sign(withUnknown), package.PublicKey, 1, 2));
        var component = JsonSerializer.Serialize(gui, new JsonSerializerOptions { PropertyNamingPolicy = JsonNamingPolicy.CamelCase });
        var badComponent = Encoding.UTF8.GetBytes(json.Replace(component,
            component.Insert(component.LastIndexOf('}'), ",\"unexpected\":1")));
        Assert.Throws<JsonException>(() => ClientUpdatePackage.VerifyManifest(
            badComponent, package.Sign(badComponent), package.PublicKey, 1, 2));
    }

    [Theory]
    [InlineData(true, false)]
    [InlineData(false, true)]
    public async Task SignedSubsetArchiveExtractsEveryManifestComponent(bool gui, bool watchdog)
    {
        using var package = new Package(gui: gui, watchdog: watchdog);
        var manifest = package.Verify();
        var staged = await ClientUpdatePackage.ExtractVerifiedComponentsAsync(
            manifest, package.ArchivePath, package.Staging);
        Assert.Equal((gui ? 1 : 0) + (watchdog ? 1 : 0), staged.Count);
        if (gui)
        {
            Assert.Equal(package.Executable, await File.ReadAllBytesAsync(staged["gui"]));
            Assert.Equal(Path.Combine(package.Staging, "HubShell.exe.new"), staged["gui"]);
            Assert.Equal(package.Executable, await File.ReadAllBytesAsync(
                await ClientUpdatePackage.ExtractVerifiedExecutableAsync(
                    manifest, package.ArchivePath, Path.Combine(package.Staging, "gui-path"))));
        }
        else
        {
            Assert.Equal(package.Watchdog, await File.ReadAllBytesAsync(staged["watchdog"]));
            Assert.Equal(Path.Combine(package.Staging, "HubShell.Watchdog.exe.new"), staged["watchdog"]);
        }
        Assert.Equal("existing configuration", await File.ReadAllTextAsync(package.ConfigurationPath));
    }

    [Fact]
    public async Task ReleaseSourceStagesAllComponentsAndReturnsGuiPath()
    {
        using var package = new Package(gui: true, watchdog: true);
        using var http = new HttpClient(new ReleaseMirror(package));
        var source = new ClientReleaseSource(http, new Uri("http://club.local"), package.PublicKey);
        var manifest = await source.LoadCurrentManifestAsync(CancellationToken.None);
        var staged = await source.StageComponentsAsync(manifest, package.Staging, CancellationToken.None);
        Assert.Equal(package.Executable, await File.ReadAllBytesAsync(staged["gui"]));
        Assert.Equal(package.Watchdog, await File.ReadAllBytesAsync(staged["watchdog"]));
        Assert.Equal(staged["gui"], await source.StageAsync(manifest, package.Staging, CancellationToken.None));
    }

    [Fact]
    public async Task ArchiveMustMatchManifestOrderAndComponents()
    {
        using var reversed = new Package(gui: true, watchdog: true, reverseEntries: true);
        await Assert.ThrowsAsync<InvalidDataException>(() => ClientUpdatePackage.ExtractVerifiedComponentsAsync(
            reversed.Verify(), reversed.ArchivePath, reversed.Staging));
        using var missing = new Package(watchdog: true, archiveWatchdog: false);
        await Assert.ThrowsAsync<InvalidDataException>(() => ClientUpdatePackage.ExtractVerifiedComponentsAsync(
            missing.Verify(), missing.ArchivePath, missing.Staging));
        using var wrongHash = new Package(watchdog: true);
        var manifest = wrongHash.Verify(wrongHash.Manifest with {
            Components = new[] {
                wrongHash.Manifest.Components[0],
                wrongHash.Manifest.Components[1] with { Sha256 = new string('b', 64) }
            }
        });
        await Assert.ThrowsAsync<InvalidDataException>(() => ClientUpdatePackage.ExtractVerifiedComponentsAsync(
            manifest, wrongHash.ArchivePath, wrongHash.Staging));
        Assert.False(File.Exists(Path.Combine(wrongHash.Staging, "HubShell.exe.new")));
        Assert.False(File.Exists(Path.Combine(wrongHash.Staging, "HubShell.Watchdog.exe.new")));
    }

    [Fact]
    public async Task WatchdogOnlyPackageCannotBeExtractedAsGuiExecutable()
    {
        using var package = new Package(gui: false, watchdog: true);
        var manifest = package.Verify();
        var staged = await ClientUpdatePackage.ExtractVerifiedComponentsAsync(
            manifest, package.ArchivePath, package.Staging);
        Assert.Equal(package.Watchdog, await File.ReadAllBytesAsync(staged["watchdog"]));
        await Assert.ThrowsAsync<InvalidDataException>(() => ClientUpdatePackage.ExtractVerifiedExecutableAsync(
            manifest, package.ArchivePath, Path.Combine(package.Staging, "second")));
    }

    [Fact]
    public async Task FailedMultiComponentExtractionRemovesCreatedFilesOnly()
    {
        using var package = new Package(watchdog: true);
        Directory.CreateDirectory(package.Staging);
        var existing = Path.Combine(package.Staging, "HubShell.Watchdog.exe.new");
        await File.WriteAllTextAsync(existing, "previous staged data");
        await Assert.ThrowsAsync<IOException>(() => ClientUpdatePackage.ExtractVerifiedComponentsAsync(
            package.Verify(), package.ArchivePath, package.Staging));
        Assert.False(File.Exists(Path.Combine(package.Staging, "HubShell.exe.new")));
        Assert.Equal("previous staged data", await File.ReadAllTextAsync(existing));
    }

    private sealed class Package : IDisposable
    {
        private readonly RSA _key = RSA.Create(2048);
        private readonly string _root = Path.Combine(Path.GetTempPath(), "hubshell-update-" + Guid.NewGuid().ToString("N"));
        public byte[] Executable { get; } = Encoding.UTF8.GetBytes("MZ test executable content");
        public byte[] Watchdog { get; } = Encoding.UTF8.GetBytes("MZ test watchdog content");
        public string ArchivePath => Path.Combine(_root, "HubShell.zip");
        public string Staging => Path.Combine(_root, "staging");
        public string ConfigurationPath => Path.Combine(_root, "server.ini");
        public string PublicKey => _key.ExportSubjectPublicKeyInfoPem();
        public ClientReleaseManifest Manifest { get; }

        public Package(string entryName = "HubShell.exe", bool extraEntry = false, bool symlink = false,
            bool gui = true, bool watchdog = false, bool reverseEntries = false, bool archiveWatchdog = true)
        {
            Directory.CreateDirectory(_root);
            File.WriteAllText(ConfigurationPath, "existing configuration");
            var components = new List<ClientReleaseComponent>();
            if (gui)
                components.Add(new("gui", "HubShell.exe", Hash(Executable), Executable.Length, 1, 1, 1));
            if (watchdog)
                components.Add(new("watchdog", "HubShell.Watchdog.exe", Hash(Watchdog), Watchdog.Length, 1, 1, 1));
            using (var archive = ZipFile.Open(ArchivePath, ZipArchiveMode.Create))
            {
                var entries = new List<(string Name, byte[] Bytes)>();
                if (entryName == "HubShell.exe")
                {
                    if (gui) entries.Add(("HubShell.exe", Executable));
                    if (watchdog && archiveWatchdog) entries.Add(("HubShell.Watchdog.exe", Watchdog));
                }
                else entries.Add((entryName, Executable));
                if (reverseEntries) entries.Reverse();
                foreach (var (name, bytes) in entries)
                {
                    var entry = archive.CreateEntry(name);
                    if (symlink) entry.ExternalAttributes = unchecked((int)0xA1FF0000);
                    using (var output = entry.Open()) output.Write(bytes);
                }
                if (extraEntry) archive.CreateEntry("server.ini");
            }
            Manifest = new ClientReleaseManifest(2, "v2.4.0", new string('a', 40), "win-x64",
                components.ToArray(),
                Hash(File.ReadAllBytes(ArchivePath)), new FileInfo(ArchivePath).Length, 2, 2, 1, 1);
        }

        private static string Hash(byte[] bytes) =>
            Convert.ToHexString(SHA256.HashData(bytes)).ToLowerInvariant();

        public byte[] ManifestBytes(ClientReleaseManifest? manifest = null) => JsonSerializer.SerializeToUtf8Bytes(
            manifest ?? Manifest, new JsonSerializerOptions { PropertyNamingPolicy = JsonNamingPolicy.CamelCase });
        public byte[] Sign(byte[] bytes) => _key.SignData(bytes, HashAlgorithmName.SHA256, RSASignaturePadding.Pkcs1);
        public ClientReleaseManifest Verify(ClientReleaseManifest? manifest = null)
        {
            var bytes = ManifestBytes(manifest);
            return ClientUpdatePackage.VerifyManifest(bytes, Sign(bytes), PublicKey, 1, 2);
        }

        public void Dispose()
        {
            _key.Dispose();
            Directory.Delete(_root, recursive: true);
        }
    }
}
