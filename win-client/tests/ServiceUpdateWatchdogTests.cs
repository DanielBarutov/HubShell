using System.IO.Compression;
using System.Security.Cryptography;
using System.Text;
using System.Text.Json;
using GameClub.Client.Infrastructure.Updates;
using Xunit;

namespace GameClub.Client.Tests;

public sealed class ServiceUpdateWatchdogTests
{
    private const string Release = "v2.5.0";
    private const string OldRelease = "v2.4.0";
    private static readonly byte[] OldGui = Encoding.UTF8.GetBytes("old gui binary");
    private static readonly byte[] OldWatchdog = Encoding.UTF8.GetBytes("old watchdog binary");

    [Fact]
    public void ComponentChangesSelectGuiOnlyOrServiceUpdate()
    {
        using var env = new EnvironmentHarness();
        var newGui = Encoding.UTF8.GetBytes("new gui binary");
        var newWatchdog = Encoding.UTF8.GetBytes("new watchdog binary");
        var guiOld = Component("gui", OldGui);
        var guiNew = Component("gui", newGui);
        var watchdogOld = Component("watchdog", OldWatchdog);
        var watchdogNew = Component("watchdog", newWatchdog);

        Assert.Equal(new ServiceUpdateChanges(true, false),
            ServiceUpdatePlanner.FindChanges(env.InstallDirectory, Manifest(guiNew)));
        Assert.Equal(new ServiceUpdateChanges(true, false),
            ServiceUpdatePlanner.FindChanges(env.InstallDirectory, Manifest(guiNew, watchdogOld)));
        Assert.Equal(new ServiceUpdateChanges(false, true),
            ServiceUpdatePlanner.FindChanges(env.InstallDirectory, Manifest(guiOld, watchdogNew)));
        Assert.Equal(new ServiceUpdateChanges(true, true),
            ServiceUpdatePlanner.FindChanges(env.InstallDirectory, Manifest(guiNew, watchdogNew)));
        Assert.Equal(new ServiceUpdateChanges(false, false),
            ServiceUpdatePlanner.FindChanges(env.InstallDirectory, Manifest(guiOld, watchdogOld)));

        File.Delete(env.Target("HubShell.exe"));
        Assert.Equal(new ServiceUpdateChanges(true, false),
            ServiceUpdatePlanner.FindChanges(env.InstallDirectory, Manifest(guiOld)));
    }

    [Fact]
    public void ServiceRequestContainsManifestComponentsPathsAndInstalledState()
    {
        using var env = new EnvironmentHarness();
        var gui = Component("gui", Encoding.UTF8.GetBytes("new gui"));
        var watchdog = Component("watchdog", Encoding.UTF8.GetBytes("new watchdog"));
        var manifest = Manifest(gui, watchdog);
        var installed = new InstalledComponentsState(
            new InstalledComponentState(Sha(OldGui), 1, 1, 1),
            new InstalledComponentState(Sha(OldWatchdog), 1, 1, 1));
        var operation = Guid.NewGuid();
        var installWithSeparator = env.InstallDirectory + Path.DirectorySeparatorChar;
        var request = ServiceUpdatePlanner.BuildRequest(manifest, installWithSeparator,
            Path.Combine(installWithSeparator, ".startup-update"), installed,
            ServiceUpdateProtocol.SourceManual, closeClient: true, OldRelease, operation);

        Assert.Equal(operation, request.OperationId);
        Assert.Equal(Release, request.ReleaseId);
        Assert.Equal(ServiceUpdateProtocol.SourceManual, request.Source);
        Assert.Equal(OldRelease, request.OldWatchdogReleaseId);
        Assert.Equal(Path.TrimEndingDirectorySeparator(env.InstallDirectory), request.InstallDirectory);
        Assert.Equal(Path.Combine(Path.TrimEndingDirectorySeparator(env.InstallDirectory), ".startup-update"),
            request.StagingDirectory);
        Assert.Equal(manifest.Components, request.Components);
        Assert.Equal(installed, request.InstalledState);
        Assert.True(request.CloseClient);

        ServiceUpdateFiles.WriteRequest(env.Paths, request);
        var read = ServiceUpdateFiles.ReadRequest(env.Paths, operation);
        Assert.Equal(request.OperationId, read.OperationId);
        Assert.Equal(request.InstallDirectory, read.InstallDirectory);
        Assert.Equal(request.Components, read.Components);
        Assert.Equal(request.InstalledState, read.InstalledState);
        Assert.Equal(request.CloseClient, read.CloseClient);
        Assert.Equal(request.OldWatchdogReleaseId, read.OldWatchdogReleaseId);
        var startup = ServiceUpdatePlanner.BuildRequest(manifest, env.InstallDirectory,
            Path.Combine(env.InstallDirectory, ".startup-update"), null,
            ServiceUpdateProtocol.SourceStartup, closeClient: false, OldRelease, Guid.NewGuid());
        Assert.False(startup.CloseClient);
        Assert.Null(startup.InstalledState);
    }

    [Fact]
    public void UnfinishedJournalIsDetectedUntilTerminal()
    {
        using var env = new EnvironmentHarness();
        Assert.False(ServiceUpdatePlanner.HasUnfinishedJournal(env.Paths));
        var watchdog = Component("watchdog", Encoding.UTF8.GetBytes("new watchdog"));
        env.WriteJournal(watchdog, ServiceUpdateJournalStages.Verifying);
        Assert.True(ServiceUpdatePlanner.HasUnfinishedJournal(env.Paths));
        env.WriteJournal(watchdog, ServiceUpdateJournalStages.Completed);
        Assert.False(ServiceUpdatePlanner.HasUnfinishedJournal(env.Paths));
        env.WriteJournal(watchdog, ServiceUpdateJournalStages.RolledBack);
        Assert.False(ServiceUpdatePlanner.HasUnfinishedJournal(env.Paths));
    }

    [Fact]
    public async Task UnfinishedServiceOperationDefersStartupCheckWithoutReplacement()
    {
        using var release = new TestRelease(gui: true, watchdog: true);
        using var env = new EnvironmentHarness();
        env.WriteOldGui(); env.WriteOldWatchdog();
        env.WriteJournal(release.Manifest.Components[1], ServiceUpdateJournalStages.Stopping);
        var update = NewUpdate(env, release);
        var canReplaceCalls = 0;
        var progress = new List<(string Stage, string Release, long Downloaded, long Total)>();
        var result = await update.RunAsync(
            _ => { canReplaceCalls++; return Task.FromResult(true); },
            (_, _) => Task.FromResult(false), _ => Task.CompletedTask, CancellationToken.None,
            progress: (stage, target, downloaded, total) => progress.Add((stage, target, downloaded, total)));
        Assert.Equal("deferred", result);
        Assert.Equal(UpdatePreflight.ServiceUpdatePending, update.LastReason);
        Assert.Equal("stage=stopping", update.LastDetail);
        Assert.Equal(0, canReplaceCalls);
        Assert.Empty(progress);
        Assert.False(File.Exists(Path.Combine(env.InstallDirectory, UpdateIpcProtocol.StartupResultFile)));
    }

    [Fact]
    public async Task IncompatibleManifestReturnsUnavailableBeforeReplacement()
    {
        using var release = new TestRelease(gui: true, watchdog: false, guiProtocol: 2, guiMinPeer: 1, guiMaxPeer: 2);
        using var env = new EnvironmentHarness();
        env.WriteOldGui();
        var update = NewUpdate(env, release);
        var canReplaceCalls = 0;
        var progress = new List<string>();
        var result = await update.RunAsync(
            _ => { canReplaceCalls++; return Task.FromResult(true); },
            (_, _) => Task.FromResult(true), _ => Task.CompletedTask, CancellationToken.None,
            progress: (stage, _, _, _) => progress.Add(stage));
        Assert.Equal("unavailable", result);
        Assert.Equal(0, canReplaceCalls);
        Assert.Empty(progress);
        Assert.False(File.Exists(Path.Combine(env.InstallDirectory, ".client-update.json")));
        Assert.False(Directory.Exists(env.Paths.RequestsDirectory)
            && Directory.EnumerateFiles(env.Paths.RequestsDirectory).Any());
    }

    [Fact]
    public async Task WorkerUnavailableReturnsUnavailableBeforeStagingOrStopping()
    {
        using var release = new TestRelease(gui: true, watchdog: true);
        using var env = new EnvironmentHarness();
        env.WriteOldGui(); env.WriteOldWatchdog();
        var update = NewUpdate(env, release);
        var canReplaceCalls = 0;
        var progress = new List<string>();
        var result = await update.RunAsync(
            _ => { canReplaceCalls++; return Task.FromResult(true); },
            (_, _) => Task.FromResult(true), _ => Task.CompletedTask, CancellationToken.None,
            ensureWorkerReady: () => false,
            progress: (stage, _, _, _) => progress.Add(stage));
        Assert.Equal("unavailable", result);
        Assert.Equal(UpdatePreflight.ServiceUpdateUnavailable, update.LastReason);
        Assert.Equal(0, canReplaceCalls);
        Assert.Empty(progress);
        Assert.False(Directory.Exists(Path.Combine(env.InstallDirectory, ".startup-update")));
    }

    [Fact]
    public async Task JointReleaseWithUnchangedWatchdogKeepsGuiOnlyFlow()
    {
        using var release = new TestRelease(gui: true, watchdog: true);
        using var env = new EnvironmentHarness();
        env.WriteOldGui();
        File.WriteAllBytes(env.Target("HubShell.Watchdog.exe"), release.WatchdogBytes);
        var update = NewUpdate(env, release);
        var frames = new List<(string Stage, bool Service)>();
        var result = await update.RunAsync(
            _ => Task.FromResult(true), (_, _) => Task.FromResult(true), _ => Task.CompletedTask,
            CancellationToken.None,
            serviceProgress: (stage, _, _, _, service) => frames.Add((stage, service)));
        Assert.Equal("updated", result);
        Assert.Equal(release.GuiBytes, File.ReadAllBytes(env.Target("HubShell.exe")));
        Assert.Equal(["download", "verify", "ready", "install", "launch"], DistinctStages(frames));
        Assert.All(frames, frame => Assert.False(frame.Service));
        Assert.True(new ClientUpdateStateStore(env.InstallDirectory).Read() is { Stage: "completed", Blocked: false });
        Assert.False(File.Exists(env.Paths.ReadyPath));
        Assert.False(Directory.Exists(env.Paths.RequestsDirectory)
            && Directory.EnumerateFiles(env.Paths.RequestsDirectory).Any());
    }

    [Fact]
    public async Task CurrentReleaseReturnsCurrentWithoutDownloadOrReplacement()
    {
        using var release = new TestRelease(gui: true, watchdog: true);
        using var env = new EnvironmentHarness();
        File.WriteAllBytes(env.Target("HubShell.exe"), release.GuiBytes);
        File.WriteAllBytes(env.Target("HubShell.Watchdog.exe"), release.WatchdogBytes);
        var update = NewUpdate(env, release);
        var progress = new List<string>();
        var result = await update.RunAsync(
            _ => throw new InvalidOperationException("Current release must not start a replacement"),
            (_, _) => throw new InvalidOperationException("Current release must not launch a candidate"),
            _ => Task.CompletedTask, CancellationToken.None,
            progress: (stage, _, _, _) => progress.Add(stage));
        Assert.Equal("current", result);
        Assert.Equal(UpdatePreflight.Current, update.LastReason);
        Assert.Null(update.LastDetail);
        Assert.Empty(progress);
        Assert.Null(new ClientUpdateStateStore(env.InstallDirectory).Read());
        Assert.False(File.Exists(Path.Combine(env.InstallDirectory, ".client-update.json")));
        Assert.False(File.Exists(Path.Combine(env.InstallDirectory, UpdateIpcProtocol.StartupResultFile)));
    }

    [Fact]
    public async Task WatchdogOnlyReleaseUsesServiceFlowWithoutClientJournal()
    {
        using var release = new TestRelease(gui: false, watchdog: true);
        using var env = new EnvironmentHarness();
        var update = NewUpdate(env, release);
        var frames = new List<(string Stage, bool Service)>();
        var result = await update.RunAsync(
            _ => Task.FromResult(true), (_, _) => Task.FromResult(true), _ => Task.CompletedTask,
            CancellationToken.None,
            ensureWorkerReady: () => true,
            oldWatchdogReleaseId: OldRelease,
            serviceProgress: (stage, _, _, _, service) => frames.Add((stage, service)));
        Assert.Equal("unavailable", result);
        Assert.False(update.WorkerOwnedResult);
        Assert.Equal(["download", "verify", "ready"], DistinctStages(frames));
        Assert.All(frames, frame => Assert.True(frame.Service));
        Assert.False(File.Exists(Path.Combine(env.InstallDirectory, ".client-update.json")));
        Assert.False(Directory.EnumerateFiles(env.Paths.RequestsDirectory).Any());
    }

    [Fact]
    public async Task WatchdogReplacementWritesRequestBeforeHandoffAndCleansFailedLaunch()
    {
        using var release = new TestRelease(gui: true, watchdog: true);
        using var env = new EnvironmentHarness();
        env.WriteOldGui(); env.WriteOldWatchdog();
        var update = NewUpdate(env, release);
        var frames = new List<(string Stage, bool Service)>();
        var diagnostics = new List<string>();
        var result = await update.RunAsync(
            _ => Task.FromResult(true), (_, _) => Task.FromResult(true), _ => Task.CompletedTask,
            CancellationToken.None,
            diagnosticStage: (stage, _) => diagnostics.Add(stage),
            ensureWorkerReady: () => true,
            oldWatchdogReleaseId: OldRelease,
            serviceProgress: (stage, _, _, _, service) => frames.Add((stage, service)));
        Assert.Equal("unavailable", result);
        Assert.False(update.WorkerOwnedResult);
        Assert.Equal(["preflight", "replace"], diagnostics);
        Assert.Equal(["download", "verify", "ready"], DistinctStages(frames));
        Assert.All(frames, frame => Assert.True(frame.Service));
        Assert.False(File.Exists(Path.Combine(env.InstallDirectory, ".client-update.json")));
        Assert.False(Directory.EnumerateFiles(env.Paths.RequestsDirectory).Any());
        Assert.Equal(release.WatchdogBytes, File.ReadAllBytes(Path.Combine(
            env.InstallDirectory, ".startup-update", "HubShell.Watchdog.exe.new")));
    }

    [Fact]
    public void ConfirmationWritesReadyOnlyForMatchingTargetFiles()
    {
        using var env = new EnvironmentHarness();
        var watchdog = Component("watchdog", Encoding.UTF8.GetBytes("new watchdog"));
        File.WriteAllBytes(env.Target("HubShell.Watchdog.exe"), Encoding.UTF8.GetBytes("new watchdog"));
        var operation = Guid.NewGuid();
        var journal = env.WriteJournal(watchdog, ServiceUpdateJournalStages.Verifying, operation);
        var startedAt = DateTimeOffset.UtcNow;

        Assert.True(ServiceUpdateConfirmation.TryWriteReady(env.Paths, 4321, startedAt, out var failure));
        Assert.Null(failure);
        var ready = ServiceUpdateFiles.TryReadReady(env.Paths)!;
        Assert.Equal(operation, ready.OperationId);
        Assert.Equal(Release, ready.ReleaseId);
        Assert.Equal(4321, ready.ProcessId);
        Assert.Equal(startedAt, ready.StartedAt);
        Assert.Equal([new ServiceUpdateReadyComponent("watchdog", watchdog.Sha256)], ready.Components);

        File.WriteAllBytes(env.Target("HubShell.Watchdog.exe"), Encoding.UTF8.GetBytes("partial"));
        Assert.False(ServiceUpdateConfirmation.TryWriteReady(env.Paths, 4321, startedAt, out failure));
        Assert.Equal("target_mismatch", failure);

        File.Delete(env.Paths.ReadyPath);
        env.WriteJournal(watchdog, ServiceUpdateJournalStages.Completed, operation);
        Assert.False(ServiceUpdateConfirmation.TryWriteReady(env.Paths, 4321, startedAt, out failure));
        Assert.False(File.Exists(env.Paths.ReadyPath));
    }

    [Fact]
    public void RecoveryTaskArgumentsAndApplyStartInfoUseArgumentList()
    {
        var workerPath = Path.Combine(Path.GetTempPath(), "Hub Shell Data", "Updater",
            "HubShell.UpdateWorker.exe");
        var arguments = ServiceUpdateBootstrap.BuildRecoveryTaskArguments(workerPath);
        Assert.Equal([
            "/Create", "/TN", "HubShell.UpdateRecovery", "/SC", "ONSTART", "/RU", "SYSTEM",
            "/RL", "HIGHEST", "/TR", $"\"{workerPath}\" --recover", "/F",
        ], arguments);

        var paths = new ServiceUpdatePaths(Path.GetDirectoryName(workerPath)!);
        var operation = Guid.NewGuid();
        var info = ServiceUpdatePlanner.CreateApplyStartInfo(paths, operation);
        Assert.Equal(workerPath, info.FileName);
        Assert.Equal(paths.WorkerDirectory, info.WorkingDirectory);
        Assert.False(info.UseShellExecute);
        Assert.True(info.CreateNoWindow);
        Assert.Equal(["--apply", operation.ToString("N")], info.ArgumentList);
    }

    [Fact]
    public void EmbeddedWorkerIsExtractedVerifiedAndReplacedAtomically()
    {
        var root = TempDirectory();
        try
        {
            var destination = Path.Combine(root, "worker", "HubShell.UpdateWorker.exe");
            var first = Encoding.UTF8.GetBytes("first worker binary");
            var secured = new List<string>();
            Assert.True(ServiceUpdateBootstrap.EnsureEmbeddedWorker(
                new MemoryStream(first), destination, secured.Add));
            Assert.Equal(first, File.ReadAllBytes(destination));
            Assert.Equal([destination], secured);
            Assert.Single(Directory.EnumerateFiles(Path.GetDirectoryName(destination)!));

            var second = Encoding.UTF8.GetBytes("second worker binary");
            Assert.True(ServiceUpdateBootstrap.EnsureEmbeddedWorker(new MemoryStream(second), destination));
            Assert.Equal(second, File.ReadAllBytes(destination));
            Assert.Single(Directory.EnumerateFiles(Path.GetDirectoryName(destination)!));

            Assert.False(ServiceUpdateBootstrap.EnsureEmbeddedWorker(null, destination));
            Assert.Throws<InvalidDataException>(() =>
                ServiceUpdateBootstrap.EnsureEmbeddedWorker(new MemoryStream(), destination));
        }
        finally
        {
            Directory.Delete(root, recursive: true);
        }
    }

    [Fact]
    public void ProgressReadsLegacyJsonAndPreservesServiceFlags()
    {
        var root = TempDirectory();
        try
        {
            var operation = Guid.NewGuid();
            var legacy = JsonSerializer.SerializeToUtf8Bytes(new
            {
                OperationId = operation,
                Stage = "download",
                Release = OldRelease,
                Downloaded = 5L,
                Total = 10L,
                Result = (string?)null,
                CloseClient = true,
            });
            File.WriteAllBytes(Path.Combine(root, UpdateProgress.FileName), legacy);
            var old = UpdateProgress.Read(root)!;
            Assert.Equal(operation, old.OperationId);
            Assert.Equal("download", old.Stage);
            Assert.True(old.CloseClient);
            Assert.False(old.ServiceUpdate);

            var current = new UpdateProgress(Guid.NewGuid(), ServiceUpdateProgressStages.StopService,
                Release, Result: null, CloseClient: true, ServiceUpdate: true);
            current.Write(root);
            var read = UpdateProgress.Read(root)!;
            Assert.Equal(current, read);
            Assert.True(read.CloseClient);
            Assert.True(read.ServiceUpdate);

            var done = current with { Stage = ServiceUpdateProgressStages.Completed, Result = "updated" };
            done.Write(root);
            Assert.Equal(done, UpdateProgress.Read(root));
        }
        finally
        {
            Directory.Delete(root, recursive: true);
        }
    }

    private static StartupClientUpdate NewUpdate(EnvironmentHarness env, TestRelease release)
    {
        var http = new HttpClient(release);
        return new StartupClientUpdate(env.InstallDirectory,
            new ClientReleaseSource(http, new Uri("http://club.local"), release.PublicKey), env.Paths);
    }

    private static ClientReleaseManifest Manifest(params ClientReleaseComponent[] components) =>
        new(2, Release, new string('a', 40), "win-x64", components,
            Sha(Encoding.UTF8.GetBytes("archive")), 1, 2, 2, 1, 1);

    private static ClientReleaseComponent Component(string name, byte[] bytes,
        int protocol = 1, int minPeer = 1, int maxPeer = 1)
    {
        var fileName = name == "gui" ? "HubShell.exe" : "HubShell.Watchdog.exe";
        return new ClientReleaseComponent(name, fileName, Sha(bytes), bytes.Length, protocol, minPeer, maxPeer);
    }

    private static string Sha(byte[] bytes) =>
        Convert.ToHexString(SHA256.HashData(bytes)).ToLowerInvariant();

    private static string[] DistinctStages(IEnumerable<(string Stage, bool Service)> frames)
    {
        var stages = new List<string>();
        foreach (var frame in frames)
            if (stages.LastOrDefault() != frame.Stage) stages.Add(frame.Stage);
        return stages.ToArray();
    }

    private static string TempDirectory()
    {
        var path = Path.Combine(Path.GetTempPath(), "hubshell-service-watchdog-" + Guid.NewGuid().ToString("N"));
        Directory.CreateDirectory(path);
        return path;
    }

    private sealed class EnvironmentHarness : IDisposable
    {
        public EnvironmentHarness()
        {
            Root = TempDirectory();
            InstallDirectory = Path.Combine(Root, "install");
            Directory.CreateDirectory(InstallDirectory);
            Paths = new ServiceUpdatePaths(Path.Combine(Root, "worker"));
            WriteOldGui();
            WriteOldWatchdog();
        }

        public string Root { get; }
        public string InstallDirectory { get; }
        public ServiceUpdatePaths Paths { get; }

        public string Target(string fileName) => Path.Combine(InstallDirectory, fileName);
        public void WriteOldGui() => File.WriteAllBytes(Target("HubShell.exe"), OldGui);
        public void WriteOldWatchdog() => File.WriteAllBytes(Target("HubShell.Watchdog.exe"), OldWatchdog);

        public ServiceUpdateJournal WriteJournal(ClientReleaseComponent component, string stage,
            Guid? operation = null)
        {
            var op = operation ?? Guid.NewGuid();
            var staging = Path.Combine(InstallDirectory, ".startup-update");
            var journal = new ServiceUpdateJournal(op, Release, "startup", OldRelease,
                InstallDirectory, staging,
                [
                    new ServiceUpdateComponentJournal(component,
                        Paths.StagedPath(staging, component.FileName),
                        Paths.BackupPath(op, component.FileName), true, Sha(OldWatchdog), OldWatchdog.Length,
                        BackedUp: true, Replaced: true),
                ],
                null, true, stage, null);
            ServiceUpdateFiles.WriteJournal(Paths, journal);
            return journal;
        }

        public void Dispose()
        {
            try { Directory.Delete(Root, recursive: true); }
            catch (Exception error) when (error is IOException or UnauthorizedAccessException) { }
        }
    }

    private sealed class TestRelease : HttpMessageHandler, IDisposable
    {
        private readonly RSA _key = RSA.Create(2048);
        private readonly string _root = TempDirectory();
        private readonly byte[] _archive;

        public TestRelease(bool gui, bool watchdog, int guiProtocol = 1, int guiMinPeer = 1,
            int guiMaxPeer = 1, int watchdogProtocol = 1, int watchdogMinPeer = 1, int watchdogMaxPeer = 1)
        {
            GuiBytes = Encoding.UTF8.GetBytes("new gui binary");
            WatchdogBytes = Encoding.UTF8.GetBytes("new watchdog binary");
            var components = new List<ClientReleaseComponent>();
            if (gui) components.Add(Component("gui", GuiBytes, guiProtocol, guiMinPeer, guiMaxPeer));
            if (watchdog) components.Add(Component("watchdog", WatchdogBytes, watchdogProtocol,
                watchdogMinPeer, watchdogMaxPeer));
            ArchivePath = Path.Combine(_root, "HubShell.zip");
            using (var archive = ZipFile.Open(ArchivePath, ZipArchiveMode.Create))
            {
                foreach (var component in components)
                {
                    var bytes = component.Name == "gui" ? GuiBytes : WatchdogBytes;
                    var entry = archive.CreateEntry(component.FileName);
                    using var output = entry.Open();
                    output.Write(bytes);
                }
            }
            _archive = File.ReadAllBytes(ArchivePath);
            Manifest = new ClientReleaseManifest(2, Release, new string('a', 40), "win-x64",
                components.ToArray(), Sha(_archive), _archive.Length, 2, 2, 1, 1);
        }

        public ClientReleaseManifest Manifest { get; }
        public byte[] GuiBytes { get; }
        public byte[] WatchdogBytes { get; }
        public string ArchivePath { get; }
        public string PublicKey => _key.ExportSubjectPublicKeyInfoPem();
        public byte[] ManifestBytes() => JsonSerializer.SerializeToUtf8Bytes(Manifest,
            new JsonSerializerOptions { PropertyNamingPolicy = JsonNamingPolicy.CamelCase });
        public byte[] Sign(byte[] bytes) =>
            _key.SignData(bytes, HashAlgorithmName.SHA256, RSASignaturePadding.Pkcs1);

        protected override Task<HttpResponseMessage> SendAsync(HttpRequestMessage request,
            CancellationToken cancellationToken)
        {
            const string root = "/api/v1/client-updates/releases/";
            var release = root + Manifest.ReleaseId + "/";
            var path = request.RequestUri!.AbsolutePath;
            var bytes = path == root + "current"
                ? JsonSerializer.SerializeToUtf8Bytes(new { release_id = Manifest.ReleaseId })
                : path == release + "release.json" ? ManifestBytes()
                : path == release + "release.json.sig" ? Sign(ManifestBytes())
                : path == release + "HubShell.zip" ? _archive
                : throw new InvalidOperationException(path);
            return Task.FromResult(new HttpResponseMessage(System.Net.HttpStatusCode.OK)
            {
                Content = new ByteArrayContent(bytes),
            });
        }

        protected override void Dispose(bool disposing)
        {
            if (disposing)
            {
                _key.Dispose();
                try { Directory.Delete(_root, recursive: true); }
                catch (Exception error) when (error is IOException or UnauthorizedAccessException) { }
            }
            base.Dispose(disposing);
        }
    }
}
