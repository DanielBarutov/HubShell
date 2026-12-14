using System.Reflection;
using System.Security.Cryptography;
using Avalonia;
using Avalonia.Controls;
using Avalonia.Headless;
using Avalonia.Media.Imaging;
using Avalonia.Threading;
using GameClub.Client.Application;
using GameClub.Client.Application.Ports;
using GameClub.Client.Avalonia;
using GameClub.Client.Avalonia.Development;
using GameClub.Client.Avalonia.Hosting;
using GameClub.Client.Domain;
using GameClub.Client.Presentation;
using GameClub.Client.Windows;
using SkiaSharp;
using Xunit;
using ChangeResult = GameClub.Client.Windows.WindowsDesktopWallpaper.ChangeResult;
using Picture = GameClub.Client.Windows.WindowsDesktopWallpaper.Picture;
using Position = GameClub.Client.Windows.WindowsDesktopWallpaper.Position;

// Windows API не вызывается: нативный рабочий стол заменён тестовой заглушкой.
#pragma warning disable CA1416

namespace GameClub.Client.Tests;

[CollectionDefinition(nameof(AccessGateWallpaperTests), DisableParallelization = true)]
public sealed class AccessGateWallpaperCollection;

[Collection(nameof(AccessGateWallpaperTests))]
public sealed class AccessGateWallpaperTests
{
    private const string Device = "device-01";
    private const string ManagerPassword = "test-manager-password";
    private static readonly DateTimeOffset TestTime = new(2026, 12, 14, 12, 0, 0, TimeSpan.Zero);
    private static readonly byte[] ZoneImage = Convert.FromBase64String(
        "iVBORw0KGgoAAAANSUhEUgAAAAMAAAACCAIAAAASFvFNAAAAEElEQVR4nGP4z/AfghjgLAB3nAv1nNJ9pAAAAABJRU5ErkJggg==");
    private static readonly Guid TestId = Guid.Parse("00000000-0000-0000-0000-000000000001");

    [Theory]
    [InlineData(false)]
    [InlineData(true)]
    public async Task VerifiedZoneImageStaysOnBothAccessFormsUntilExplicitResetEvenIfDesktopFails(
        bool desktopCanBeCaptured)
    {
        // При сбое рабочего стола вход и регистрация показывают проверенную картинку зоны.
        // Обслуживание показывает только штатный фон; при выходе из него картинка зоны возвращается.
        // Старый heartbeat без поля сохраняет фон, виджет не наследует его, явный сброс возвращает штатный фон.
        using var session = HeadlessUnitTestSession.StartNew(typeof(SkiaTestApp));
        using var timeout = new CancellationTokenSource(TimeSpan.FromSeconds(10));
        var directory = Directory.CreateTempSubdirectory("access-wallpaper-");
        try
        {
            await session.Dispatch(async () =>
            {
                await CheckWallpaperFlow(directory.FullName, desktopCanBeCaptured, timeout.Token);
                return true;
            }, timeout.Token);
        }
        finally
        {
            directory.Delete(recursive: true);
        }
    }

    private static async Task CheckWallpaperFlow(string directory, bool desktopCanBeCaptured, CancellationToken token)
    {
        var backend = DispatchProxy.Create<IOfflineTestBackend, NoNetwork>();
        var ledger = new V2LocalLedgerCoordinator(new JsonV2LocalLedgerStore(Path.Combine(directory, "ledger.json")));
        var credentials = new TestCredentials();
        var viewModel = new MainViewModel(new ClientSessionCoordinator(backend), credentials,
            deviceId: Device, clock: () => TestTime, v2Ledger: ledger,
            v2OfflineLogin: new V2OfflineLoginCoordinator(backend, ledger),
            v2MinuteRunner: new V2MinuteLedgerRunner(ledger), v2SignatureVerifier: credentials);
        var window = new MainWindow(new TestHost(viewModel));
        var originalPath = Path.Combine(directory, "original.png");
        File.WriteAllBytes(originalPath, ZoneImage);
        var desktop = new UnavailableDesktop(desktopCanBeCaptured ? new Picture(originalPath, Position.Center) : null);
        var shown = new TaskCompletionSource<string>(TaskCreationOptions.RunContinuationsAsynchronously);
        var wallpaper = new WorkstationWallpaper(directory,
            (_, _, _) => Task.FromResult<(string, ReadOnlyMemory<byte>)>(("image/png", ZoneImage)),
            path =>
            {
                var accepted = window.SetAccessGateBackground(path);
                if (path is not null && accepted)
                    shown.TrySetResult(path);
                return accepted;
            }, desktop);

        window.Show();
        try
        {
            var zoneImage = window.FindControl<Image>("ZoneAccessGateBackground")!;
            var defaultImage = window.FindControl<Image>("AccessGateBackground")!;
            var widget = window.FindControl<Border>("PortalWidgetSurface")!;
            var widgetBackground = widget.Background;
            var login = window.FindControl<Button>("PortalLoginButton")!;
            var register = window.FindControl<Button>("PortalRegisterButton")!;
            var maintenance = window.FindControl<StackPanel>("MaintenancePanel")!;
            var defaultPixel = RenderBackground(window, defaultImage, zoneImage);
            Assert.True(login.IsEffectivelyVisible);
            Assert.True(defaultImage.IsEffectivelyVisible);

            var assignment = new WorkstationWallpaperSnapshot(TestId.ToString(), Convert.ToHexString(SHA256.HashData(ZoneImage)));
            wallpaper.Observe(Device, assignment, token);
            var verifiedPath = await shown.Task.WaitAsync(token);
            Assert.Equal(ZoneImage, File.ReadAllBytes(verifiedPath));
            Assert.Equal(desktopCanBeCaptured ? verifiedPath : null, desktop.AttemptedPath);
            Assert.False(defaultImage.IsEffectivelyVisible);
            Assert.True(zoneImage.IsEffectivelyVisible);
            var zoneBitmap = Assert.IsType<Bitmap>(zoneImage.Source);
            var zonePixel = RenderBackground(window, defaultImage, zoneImage);
            Assert.NotEqual(defaultPixel, zonePixel);

            viewModel.ShowManagerLogin();
            viewModel.ManagerPassword = ManagerPassword;
            Assert.True(viewModel.TryEnterMaintenance());
            Dispatcher.UIThread.RunJobs();
            Assert.True(maintenance.IsEffectivelyVisible);
            Assert.False(zoneImage.IsEffectivelyVisible);
            Assert.True(defaultImage.IsEffectivelyVisible);
            Assert.Equal(defaultPixel, RenderBackground(window, defaultImage, zoneImage));

            Assert.True(await viewModel.LogoutAsync());
            Dispatcher.UIThread.RunJobs();
            Assert.True(login.IsEffectivelyVisible);
            Assert.False(maintenance.IsEffectivelyVisible);
            Assert.Equal(zonePixel, RenderBackground(window, defaultImage, zoneImage));

            viewModel.ShowPortalRegistration();
            Dispatcher.UIThread.RunJobs();
            Assert.True(register.IsEffectivelyVisible);
            Assert.False(login.IsEffectivelyVisible);
            Assert.Same(zoneBitmap, zoneImage.Source);
            Assert.Equal(zonePixel, RenderBackground(window, defaultImage, zoneImage));

            wallpaper.Observe(Device, assignment: null, token);
            Assert.Same(zoneBitmap, zoneImage.Source);
            Assert.Equal(zonePixel, RenderBackground(window, defaultImage, zoneImage));

            wallpaper.Observe(Device, WorkstationWallpaperSnapshot.Unassigned, token);
            Assert.Null(zoneImage.Source);
            Assert.True(defaultImage.IsEffectivelyVisible);
            Assert.Equal(defaultPixel, RenderBackground(window, defaultImage, zoneImage));

            shown = new(TaskCreationOptions.RunContinuationsAsynchronously);
            wallpaper.Observe(Device, assignment, token);
            await shown.Task.WaitAsync(token);
            await ledger.InitializeAsync(V2LocalSessionLedger.Create(1, Guid.Empty, TestId, Device, null, 0, 0, 0,
                [], [], snapshotId: TestId, activatedAtUtc: TestTime, guestPaymentId: TestId), token);
            await viewModel.RecoverV2SessionAsync(new V2LocalLedgerRecoveryCoordinator(ledger), token);
            Dispatcher.UIThread.RunJobs();
            Assert.True(widget.IsEffectivelyVisible);
            Assert.False(zoneImage.IsEffectivelyVisible);
            Assert.NotNull(zoneImage.Source);
            Assert.Same(widgetBackground, widget.Background);
        }
        finally
        {
            wallpaper.Cancel();
            viewModel.LockClient();
            viewModel.ApplyDeploymentBlock(true);
            viewModel.AuthorizeUpdateShutdown();
            Dispatcher.UIThread.RunJobs();
            window.Close();
        }
    }

    private static SKColor RenderBackground(Window window, params Image[] backgrounds)
    {
        Dispatcher.UIThread.RunJobs();
        window.UpdateLayout();
        var image = Assert.Single(backgrounds, image => image.IsEffectivelyVisible && image.Source is not null);
        var size = new PixelSize((int)image.Bounds.Width, (int)image.Bounds.Height);
        using var frame = new RenderTargetBitmap(size);
        frame.Render(image);
        using var encoded = new MemoryStream();
        frame.Save(encoded);
        encoded.Position = 0;
        using var decoded = SKBitmap.Decode(encoded);
        return decoded.GetPixel(10, 10);
    }

    public sealed class SkiaTestApp
    {
        public static AppBuilder BuildAvaloniaApp() => AppBuilder.Configure<App>().UseSkia()
            .UseHeadless(new AvaloniaHeadlessPlatformOptions { UseHeadlessDrawing = false });
    }

    private sealed class UnavailableDesktop(Picture? original) : IWallpaperDesktop
    {
        public string? AttemptedPath { get; private set; }

        public bool TryCapture(out Picture? picture)
        {
            picture = original;
            return picture is not null;
        }

        public ChangeResult Replace(Picture expected, Picture replacement)
        {
            AttemptedPath = replacement.Path;
            return ChangeResult.Unavailable;
        }
    }

    private sealed class TestHost(MainViewModel viewModel) : IClientHost
    {
        public MainViewModel ViewModel => viewModel;
        public string WindowTitle => "Проверка фона";
        public string HostDisclaimer => "";
        public IClientWindowAdapter? WindowAdapter => null;
        public Task StartAsync() => Task.CompletedTask;
        public ValueTask DisposeAsync() => viewModel.DisposeAsync();
    }

    public interface IOfflineTestBackend : IBackendClient, IV2OfflineSessionGateway;

    public class NoNetwork : DispatchProxy
    {
        protected override object? Invoke(MethodInfo? targetMethod, object?[]? args) => targetMethod?.Name switch
        {
            nameof(IClientPortalGateway.Logout) => null,
            nameof(IAsyncDisposable.DisposeAsync) => ValueTask.CompletedTask,
            _ => throw new InvalidOperationException("В этом сценарии сеть не используется."),
        };
    }

    private sealed class TestCredentials : IAccessCredentialVerifier, IOfflineSnapshotSignatureVerifier
    {
        public bool IsUserAccessConfigured => false;
        public bool IsManagerAccessConfigured => true;
        public bool VerifyUserAccess(string accessCode) => false;
        public bool VerifyManagerPassword(string password) => password == ManagerPassword;
        public void UpdateManagerPasswordVerifier(string verifier) { }
        public bool Verify(string signingKeyId, ReadOnlyMemory<byte> payload, ReadOnlyMemory<byte> signature) => false;
    }
}
