using System.Runtime.InteropServices;
using System.Security.Cryptography;
using Avalonia.Headless;
using Avalonia.Threading;
using GameClub.Client.Domain;
using GameClub.Client.Windows;
using Xunit;
using ChangeResult = GameClub.Client.Windows.WindowsDesktopWallpaper.ChangeResult;
using Picture = GameClub.Client.Windows.WindowsDesktopWallpaper.Picture;
using Position = GameClub.Client.Windows.WindowsDesktopWallpaper.Position;

// Используем только типы адаптера; вызовы Windows заменены FakeDesktop.
#pragma warning disable CA1416

namespace GameClub.Client.Tests;

[CollectionDefinition(nameof(WorkstationWallpaperRecoveryTests), DisableParallelization = true)]
public sealed class WorkstationWallpaperRecoveryCollection;

[Collection(nameof(WorkstationWallpaperRecoveryTests))]
public sealed class WorkstationWallpaperRecoveryTests : IDisposable
{
    private const string Device = "device-01";
    private static readonly byte[] Png = Convert.FromBase64String(
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jR1sAAAAASUVORK5CYII=");
    private static readonly WorkstationWallpaperSnapshot Managed =
        new("00000000-0000-0000-0000-000000000001", Convert.ToHexString(SHA256.HashData(Png)));
    private static readonly WorkstationWallpaperSnapshot Reset = WorkstationWallpaperSnapshot.Unassigned;

    private readonly DirectoryInfo _directory = Directory.CreateTempSubdirectory();

    [Fact]
    public Task RetriesUnavailableResetOnNextLocalHeartbeat()
    {
        // Сброс через RDP не меняет обои; тот же ответ heartbeat после возврата
        // к локальному рабочему столу восстанавливает исходное изображение и положение.
        return OnDispatcher(async token =>
        {
            var original = PictureFile("original", Position.Tile);
            var desktop = new FakeDesktop(original);
            var wallpaper = CreateWallpaper(desktop);
            await ShowAssignment(wallpaper, desktop, token);
            AssertInstalled(desktop, original);
            var managed = desktop.Current;

            desktop.Unavailable = true;
            wallpaper.Observe(Device, Reset, token);
            await Dispatcher.UIThread.InvokeAsync(() => { }, DispatcherPriority.Background);
            wallpaper.Observe(Device, Reset, token);
            await Dispatcher.UIThread.InvokeAsync(() => { }, DispatcherPriority.Background);
            Assert.Equal(managed, desktop.Current);

            desktop.Unavailable = false;
            wallpaper.Observe(Device, Reset, token);
            Assert.Equal(original, desktop.Current);
        });
    }

    [Theory]
    [InlineData(true)]
    [InlineData(false)]
    public Task RecoversInterruptedInstallAfterRestart(bool assignmentStillActive)
    {
        // Сбой между изменениями положения и картинки не теряет исходный фон.
        // После перезапуска клиент завершает назначение либо выполняет явный сброс.
        return OnDispatcher(async token =>
        {
            var original = PictureFile("original", Position.Tile);
            var desktop = new FakeDesktop(original) { InterruptAfterPosition = true };
            await ShowAssignment(CreateWallpaper(desktop), desktop, token);
            Assert.Equal(original with { Position = Position.Fill }, desktop.Current);

            var restarted = CreateWallpaper(desktop);
            if (assignmentStillActive)
            {
                await ShowAssignment(restarted, desktop, token);
                AssertInstalled(desktop, original);
            }

            restarted.Observe(Device, Reset, token);
            Assert.Equal(original, desktop.Current);
        });
    }

    [Theory]
    [InlineData(false)]
    [InlineData(true)]
    public Task HandlesInterruptedRestoreAfterRestart(bool userChangedWallpaper)
    {
        // При сбое после возврата исходного положения остаётся картинка зоны;
        // после перезапуска сброс восстанавливает исходный фон, если пользователь не сменил обои.
        return OnDispatcher(async token =>
        {
            var original = PictureFile("original", Position.Tile);
            var desktop = new FakeDesktop(original);
            var wallpaper = CreateWallpaper(desktop);
            await ShowAssignment(wallpaper, desktop, token);
            var managed = desktop.Current;

            desktop.InterruptAfterPosition = true;
            wallpaper.Observe(Device, Reset, token);
            Assert.Equal(managed with { Position = original.Position }, desktop.Current);

            var expected = original;
            if (userChangedWallpaper)
                desktop.Current = expected = PictureFile("manual", original.Position);

            CreateWallpaper(desktop).Observe(Device, Reset, token);
            Assert.Equal(expected, desktop.Current);
        });
    }

    [Theory]
    [InlineData(false)]
    [InlineData(true)]
    public Task PreservesManualChangeAcrossHeartbeatRestartAndExplicitReset(bool interruptedInstall)
    {
        // Картинка, которую пользователь выбрал после успешной или прерванной установки,
        // сохраняется при повторном heartbeat, перезапуске и явном сбросе.
        return OnDispatcher(async token =>
        {
            var original = PictureFile("original", Position.Tile);
            var desktop = new FakeDesktop(original) { InterruptAfterPosition = interruptedInstall };
            var wallpaper = CreateWallpaper(desktop);
            await ShowAssignment(wallpaper, desktop, token);

            var manual = PictureFile("manual", Position.Fill);
            desktop.Current = manual;
            wallpaper.Observe(Device, Managed, token);
            await Dispatcher.UIThread.InvokeAsync(() => { }, DispatcherPriority.Background);
            Assert.Equal(manual, desktop.Current);

            var shownAfterRestart = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
            var restarted = CreateWallpaper(desktop, path =>
            {
                if (path is not null)
                    shownAfterRestart.TrySetResult();
                return true;
            });
            restarted.Observe(Device, Managed, token);
            await shownAfterRestart.Task.WaitAsync(token);
            Assert.Equal(manual, desktop.Current);

            restarted.Observe(Device, Reset, token);
            Assert.Equal(manual, desktop.Current);
        });
    }

    [Fact]
    public Task RestoresManualWallpaperWhenFirstAssignmentWasSkippedDuringDownload()
    {
        // Ручная смена фона во время скачивания первого назначения не перезаписывается.
        // Если следующее назначение успешно, его сброс возвращает выбранные пользователем обои.
        return OnDispatcher(async token =>
        {
            var original = PictureFile("original", Position.Tile);
            var manual = PictureFile("manual", Position.Center);
            var desktop = new FakeDesktop(original);
            var firstImage = Convert.FromBase64String(
                "iVBORw0KGgoAAAANSUhEUgAAAAMAAAACCAIAAAASFvFNAAAAEElEQVR4nGP4z/AfghjgLAB3nAv1nNJ9pAAAAABJRU5ErkJggg==");
            var first = new WorkstationWallpaperSnapshot("00000000-0000-0000-0000-000000000002",
                Convert.ToHexString(SHA256.HashData(firstImage)));
            var downloadStarted = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
            var finishDownload = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
            var firstImageShown = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
            var wallpaper = new WorkstationWallpaper(_directory.FullName, async (_, id, ct) =>
            {
                if (id == Managed.Id)
                    return ("image/png", Png);

                downloadStarted.TrySetResult();
                await finishDownload.Task.WaitAsync(ct);
                return ("image/png", firstImage);
            }, path =>
            {
                if (path is not null)
                    firstImageShown.TrySetResult();
                return true;
            }, desktop);

            wallpaper.Observe(Device, first, token);
            await downloadStarted.Task.WaitAsync(token);
            desktop.Current = manual;
            finishDownload.SetResult();
            await firstImageShown.Task.WaitAsync(token);
            await Dispatcher.UIThread.InvokeAsync(() => { }, DispatcherPriority.Background);
            Assert.Equal(manual, desktop.Current);

            await ShowAssignment(wallpaper, desktop, token);
            AssertInstalled(desktop, manual);

            wallpaper.Observe(Device, Reset, token);
            Assert.Equal(manual, desktop.Current);
        });
    }

    private static async Task OnDispatcher(Func<CancellationToken, Task> scenario)
    {
        using var session = HeadlessUnitTestSession.StartNew(typeof(global::Avalonia.Application));
        using var timeout = new CancellationTokenSource(TimeSpan.FromSeconds(10));
        await session.Dispatch(async () =>
        {
            await scenario(timeout.Token);
            return true;
        }, timeout.Token);
    }

    private WorkstationWallpaper CreateWallpaper(FakeDesktop desktop, Func<string?, bool>? show = null) =>
        new(_directory.FullName, (_, _, _) => Task.FromResult<(string, ReadOnlyMemory<byte>)>(("image/png", Png)),
            show ?? (_ => true), desktop);

    private Picture PictureFile(string name, Position position)
    {
        var path = Path.Combine(_directory.FullName, name + ".png");
        File.WriteAllBytes(path, Png);
        return new Picture(path, position);
    }

    private static async Task ShowAssignment(WorkstationWallpaper wallpaper, FakeDesktop desktop,
        CancellationToken token)
    {
        var attempt = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        desktop.OnImageReplacement = () => attempt.TrySetResult();
        try
        {
            wallpaper.Observe(Device, Managed, token);
            await attempt.Task.WaitAsync(token);
            await Dispatcher.UIThread.InvokeAsync(() => { }, DispatcherPriority.Background);
        }
        finally
        {
            desktop.OnImageReplacement = null;
        }
    }

    private static void AssertInstalled(FakeDesktop desktop, Picture original)
    {
        Assert.NotEqual(original.Path, desktop.Current.Path);
        Assert.Equal(Position.Fill, desktop.Current.Position);
        Assert.Equal(Png, File.ReadAllBytes(desktop.Current.Path));
    }

    public void Dispose() => _directory.Delete(recursive: true);

    private sealed class FakeDesktop(Picture original) : IWallpaperDesktop
    {
        public Picture Current { get; set; } = original;
        public bool Unavailable { get; set; }
        public bool InterruptAfterPosition { get; set; }
        public Action? OnImageReplacement { get; set; }

        public bool TryCapture(out Picture? picture)
        {
            picture = Unavailable ? null : Current;
            return !Unavailable;
        }

        public ChangeResult Replace(Picture expected, Picture replacement)
        {
            if (Unavailable)
                return ChangeResult.Unavailable;
            if (Current != expected)
                return ChangeResult.BackgroundChanged;
            if (Current == replacement)
                return ChangeResult.Unchanged;

            var changeImage = Current.Path != replacement.Path;
            var changePosition = Current.Position != replacement.Position;
            Current = Current with { Position = replacement.Position };
            if (changeImage)
            {
                OnImageReplacement?.Invoke();
                if (changePosition && InterruptAfterPosition)
                {
                    InterruptAfterPosition = false;
                    throw new COMException("Interrupted after SetPosition");
                }
            }
            Current = replacement;
            return ChangeResult.Changed;
        }
    }
}
