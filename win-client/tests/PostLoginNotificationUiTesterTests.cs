using Avalonia;
using Avalonia.Controls;
using Avalonia.Media.Imaging;
using Avalonia.Threading;
using Avalonia.LogicalTree;
using GameClub.Client.Avalonia;
using GameClub.Client.Avalonia.Hosting;
using GameClub.Client.Presentation;
using static GameClub.Client.Tests.PostLoginNotificationTesterData;
using Xunit;
namespace GameClub.Client.Tests;
[Collection(nameof(HeadlessUi))]
public sealed class PostLoginNotificationUiTesterTests(HeadlessUi ui)
{
    [Fact]
    /// <summary>
    /// Проверяет в headless-окне, что валидный PNG отображается в панели,
    /// а после блокировки панель и старый bitmap не используются.
    /// </summary>
    public Task HeadlessPanelShowsValidPngAndClearsBitmapWhenHidden() => ui.Run(async () =>
    {
        var (vm, _) = PostLoginNotificationFixtures.CreateViewModel(Settings());
        var window = new MainWindow(new TesterHost(vm));
        try
        {
            var panel = window.FindControl<Border>("PostLoginNotificationPanel")!;
            var qr = window.FindControl<Image>("PostLoginNotificationQr")!;
            var text = panel.GetLogicalDescendants().OfType<TextBlock>().Single();
            await DeliverHeartbeatAsync(vm);
            PostLoginNotificationFixtures.OpenV2Session(vm);
            Dispatcher.UIThread.RunJobs();
            Assert.True(panel.IsVisible);
            Assert.Equal(AccountText, text.Text);
            Assert.True(qr.IsVisible);
            var bitmap = Assert.IsType<Bitmap>(qr.Source);
            Assert.Equal(new PixelSize(1, 1), bitmap.PixelSize);
            vm.LockClient();
            Dispatcher.UIThread.RunJobs();
            Assert.False(panel.IsVisible);
            Assert.False(qr.IsVisible);
            Assert.Null(qr.Source);
            Assert.Equal(string.Empty, text.Text);
            PostLoginNotificationFixtures.OpenV2Session(vm, isGuest: true);
            Dispatcher.UIThread.RunJobs();
            Assert.True(panel.IsVisible);
            Assert.Equal(GuestText, text.Text);
            Assert.False(qr.IsVisible);
            Assert.Null(qr.Source);
        }
        finally
        {
            PostLoginNotificationWindowCleanup.CloseForTest(window);
        }
    });
    [Fact]
    /// <summary>
    /// Проверяет в headless-окне, что битый PNG не ломает показ текста,
    /// не записывается в Image.Source и сбрасывает предыдущий bitmap.
    /// </summary>
    public Task HeadlessBrokenPngKeepsTextAndNeverSetsInvalidImageSource() => ui.Run(async () =>
    {
        var (vm, backend) = PostLoginNotificationFixtures.CreateViewModel(Settings(qr: [1, 2, 3, 4]));
        var window = new MainWindow(new TesterHost(vm));
        try
        {
            var panel = window.FindControl<Border>("PostLoginNotificationPanel")!;
            var qr = window.FindControl<Image>("PostLoginNotificationQr")!;
            var text = panel.GetLogicalDescendants().OfType<TextBlock>().Single();
            await DeliverHeartbeatAsync(vm);
            PostLoginNotificationFixtures.OpenV2Session(vm);
            Dispatcher.UIThread.RunJobs();
            Assert.True(vm.HasPostLoginNotificationQr);
            Assert.True(panel.IsVisible);
            Assert.Equal(AccountText, text.Text);
            Assert.True(qr.IsVisible);
            Assert.Null(qr.Source);
            backend.Enqueue(Settings(qr: ValidPng, revision: 4));
            await DeliverHeartbeatAsync(vm);
            PostLoginNotificationFixtures.OpenV2Session(vm);
            Dispatcher.UIThread.RunJobs();
            Assert.IsType<Bitmap>(qr.Source);
            backend.Enqueue(Settings(qr: [1, 2, 3, 4], revision: 5));
            await DeliverHeartbeatAsync(vm);
            PostLoginNotificationFixtures.OpenV2Session(vm);
            Dispatcher.UIThread.RunJobs();
            Assert.True(panel.IsVisible);
            Assert.Equal(AccountText, text.Text);
            Assert.Null(qr.Source);
        }
        finally
        {
            PostLoginNotificationWindowCleanup.CloseForTest(window);
        }
    });
    private sealed class TesterHost(MainViewModel viewModel) : IClientHost
    {
        public MainViewModel ViewModel => viewModel;
        public string WindowTitle => "Notification test";
        public string HostDisclaimer => "";
        public IClientWindowAdapter? WindowAdapter => null;
        public Task StartAsync() => Task.CompletedTask;
        public ValueTask DisposeAsync() => ValueTask.CompletedTask;
    }
}

internal static class PostLoginNotificationWindowCleanup
{
    /// <summary>
    /// Закрывает тестовое окно принудительно и проверяет, что обработчик Closed
    /// освободил bitmap QR; обычный Close отменяется политикой MainWindow.OnClosing.
    /// </summary>
    internal static void CloseForTest(MainWindow window)
    {
        try
        {
            var vm = (MainViewModel)window.DataContext!;
            if (vm.HasActiveGameSession)
            {
                vm.LockClient();
            }
            vm.ApplyDeploymentBlock(true);
            vm.AuthorizeUpdateShutdown();

            // Сбрасываем отложенные UI-задачи до уничтожения платформенного окна.
            Dispatcher.UIThread.RunJobs();
            var closed = false;
            window.Closed += (_, _) => closed = true;
            if (!window.IsVisible)
            {
                window.Show();
                Dispatcher.UIThread.RunJobs();
            }
            window.Close();
            Assert.True(closed, "MainWindow.Closed did not fire");
            Assert.Null(window.FindControl<Image>("PostLoginNotificationQr")!.Source);
        }
        finally
        {
            window.Hide();
        }
    }
}
