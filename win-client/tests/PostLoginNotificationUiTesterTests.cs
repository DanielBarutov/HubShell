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
            window.Close();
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
            window.Close();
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
