using Avalonia;
using Avalonia.Controls;
using Avalonia.Controls.Primitives;
using Avalonia.Media.Imaging;
using Avalonia.Threading;
using GameClub.Client.Avalonia;
using GameClub.Client.Avalonia.Hosting;
using GameClub.Client.Presentation;
using static GameClub.Client.Tests.PostLoginNotificationTesterData;
using Xunit;

namespace GameClub.Client.Tests;

[Collection(nameof(HeadlessUi))]
public sealed class PostLoginNotificationScrollTests(HeadlessUi ui)
{
    [Fact]
    /// <summary>
    /// Проверяет, что длинный многострочный текст прокручивается внутри панели
    /// с ограниченной высотой, а QR остаётся видимым рядом.
    /// </summary>
    public Task LongMultilineTextScrollsInsideBoundedPanel() => ui.Run(async () =>
    {
        var text = string.Join("\n", Enumerable.Range(1, 100)
            .Select(index => $"Строка {index}: бонусные рубли доступны после входа в аккаунт"));
        var (vm, _) = PostLoginNotificationFixtures.CreateViewModel(Settings(accountText: text));
        var window = new MainWindow(new TesterHost(vm));
        try
        {
            var panel = window.FindControl<Border>("PostLoginNotificationPanel")!;
            var scroll = window.FindControl<ScrollViewer>("PostLoginNotificationTextScroll")!;
            var qr = window.FindControl<Image>("PostLoginNotificationQr")!;
            await DeliverHeartbeatAsync(vm);
            PostLoginNotificationFixtures.OpenV2Session(vm);
            window.Show();
            Dispatcher.UIThread.RunJobs();

            Assert.True(panel.IsVisible);
            Assert.True(scroll.MaxHeight > 0 && scroll.MaxHeight < window.MinHeight);
            Assert.Equal(ScrollBarVisibility.Auto, scroll.VerticalScrollBarVisibility);
            Assert.Equal(ScrollBarVisibility.Disabled, scroll.HorizontalScrollBarVisibility);
            Assert.True(panel.Bounds.Height > 0 && panel.Bounds.Height < window.MinHeight);
            Assert.True(qr.IsVisible);
            Assert.IsType<Bitmap>(qr.Source);
            Assert.True(qr.Bounds.Height <= 120);
            Assert.True(scroll.Extent.Height > scroll.Viewport.Height);

            scroll.Offset = new Vector(0, scroll.Extent.Height - scroll.Viewport.Height);
            Assert.True(scroll.Offset.Y > 0);
            Assert.Equal(scroll.Extent.Height, scroll.Offset.Y + scroll.Viewport.Height, precision: 2);
            Assert.Equal(text, ((TextBlock)scroll.Content!).Text);
        }
        finally
        {
            PostLoginNotificationWindowCleanup.CloseForTest(window);
        }
    });

    private sealed class TesterHost(MainViewModel viewModel) : IClientHost
    {
        public MainViewModel ViewModel => viewModel;
        public string WindowTitle => "Notification scroll test";
        public string HostDisclaimer => "";
        public IClientWindowAdapter? WindowAdapter => null;
        public Task StartAsync() => Task.CompletedTask;
        public ValueTask DisposeAsync() => ValueTask.CompletedTask;
    }
}
