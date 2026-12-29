using System.Collections.Concurrent;
using System.Reflection;
using Avalonia;
using Avalonia.Controls;
using Avalonia.Media.Imaging;
using Avalonia.Threading;
using Avalonia.VisualTree;
using GameClub.Client.Application;
using GameClub.Client.Application.Ports;
using GameClub.Client.Avalonia;
using GameClub.Client.Presentation;
using SkiaSharp;
using Xunit;

namespace GameClub.Client.Tests;

public sealed class WidgetNotificationRegressionTests
{
    [Fact]
    /// <summary>
    /// Проверяет, что «Интересно» отменяет таймер уведомления, поэтому после
    /// истечения исходного срока карточка остаётся, а ручное закрытие всё равно работает.
    /// </summary>
    public async Task InterestedCancelsTimerAndSurvivesOriginalExpiry()
    {
        await using var vm = WidgetNotificationFixtures.CreateViewModel();
        WidgetNotificationFixtures.SetSnapshot(vm,
        [
            WidgetNotificationFixtures.Note("keep", duration: 1),
            WidgetNotificationFixtures.Note("drop", duration: 1),
        ]);
        WidgetNotificationFixtures.OpenSession(vm);

        vm.MarkWidgetNotificationInterested("keep");
        var timers = (Dictionary<string, CancellationTokenSource>)typeof(MainViewModel)
            .GetField("_widgetNotificationTimers", BindingFlags.Instance | BindingFlags.NonPublic)!
            .GetValue(vm)!;
        Assert.True(timers["keep"].IsCancellationRequested);

        await WidgetNotificationFixtures.WaitForRemovalAsync(vm, "drop");
        await Task.Delay(TimeSpan.FromMilliseconds(1200));
        Assert.Equal(new[] { "keep" }, WidgetNotificationFixtures.Ids(vm));

        vm.DismissWidgetNotification("keep");
        Assert.Empty(vm.ActiveWidgetNotifications);
    }

    [Fact]
    /// <summary>
    /// Проверяет, что уже поставленный в очередь UI-контекста callback истёкшего
    /// таймера не скрывает карточку, если «Интересно» отменило этот таймер.
    /// </summary>
    public async Task InterestedProtectsCardAgainstAlreadyPostedTimerDismissal()
    {
        var context = new QueuedSynchronizationContext();
        var previous = SynchronizationContext.Current;
        SynchronizationContext.SetSynchronizationContext(context);
        MainViewModel vm;
        try
        {
            vm = new MainViewModel(
                new ClientSessionCoordinator(DispatchProxy.Create<IBackendClient,
                    WidgetNotificationFixtures.UnconfiguredBackendProxy>()),
                new WidgetNotificationFixtures.StubCredentials(),
                deviceId: WidgetNotificationFixtures.Device);
            WidgetNotificationFixtures.SetSnapshot(vm,
                [WidgetNotificationFixtures.Note("posted", duration: 1)]);
            WidgetNotificationFixtures.OpenSession(vm);
        }
        finally
        {
            SynchronizationContext.SetSynchronizationContext(previous);
        }

        await using (vm)
        {
            // Таймер истекает, но продолжение остаётся в очереди контекста.
            await Task.Delay(TimeSpan.FromMilliseconds(1200));
            Assert.True(context.HasPending);
            SynchronizationContext.SetSynchronizationContext(context);
            try
            {
                vm.MarkWidgetNotificationInterested("posted");
                context.Pump();
                Assert.Equal(new[] { "posted" }, WidgetNotificationFixtures.Ids(vm));
                Assert.True(vm.HasActiveWidgetNotifications);
            }
            finally
            {
                SynchronizationContext.SetSynchronizationContext(previous);
            }
        }
    }

    [Fact]
    /// <summary>
    /// Проверяет, что при повторном входе с тем же id старый таймер не скрывает
    /// новую карточку, а новый таймер скрывает её по новой длительности.
    /// </summary>
    public async Task ReentryWithSameIdUsesNewTimerInsteadOfOldOne()
    {
        await using var vm = WidgetNotificationFixtures.CreateViewModel();
        WidgetNotificationFixtures.SetSnapshot(vm,
            [WidgetNotificationFixtures.Note("same", duration: 1, text: "Старое")]);
        WidgetNotificationFixtures.OpenSession(vm);

        WidgetNotificationFixtures.SetSnapshot(vm,
            [WidgetNotificationFixtures.Note("same", duration: 3, text: "Новое")]);
        WidgetNotificationFixtures.OpenSession(vm);
        Assert.Equal("Новое", vm.ActiveWidgetNotifications[0].Text);

        await Task.Delay(TimeSpan.FromMilliseconds(1500));
        Assert.Equal(new[] { "same" }, WidgetNotificationFixtures.Ids(vm));
        Assert.Equal("Новое", vm.ActiveWidgetNotifications[0].Text);

        await WidgetNotificationFixtures.WaitForRemovalAsync(vm, "same");
        Assert.False(vm.HasActiveWidgetNotifications);
    }

    private sealed class QueuedSynchronizationContext : SynchronizationContext
    {
        private readonly ConcurrentQueue<(SendOrPostCallback Callback, object? State)> _queue = new();

        public override void Post(SendOrPostCallback d, object? state) => _queue.Enqueue((d, state));

        public bool HasPending => !_queue.IsEmpty;

        public void Pump()
        {
            while (_queue.TryDequeue(out var item))
            {
                item.Callback(item.State);
            }
        }
    }
}

[Collection(nameof(HeadlessUi))]
public sealed class WidgetNotificationNarrowWidthTests(HeadlessUi ui)
{
    [Fact]
    /// <summary>
    /// Проверяет, что при ширине окна 160 DIP текст и QR сохраняют ненулевые границы,
    /// а все три кнопки остаются внутри окна.
    /// </summary>
    public Task NarrowWindowKeepsTextQrAndButtonsWithinBounds() => ui.Run(async () =>
    {
        var mainWindow = new MainWindow();
        var vm = (MainViewModel)mainWindow.DataContext!;
        mainWindow.Show();
        try
        {
            var screen = mainWindow.Screens.ScreenFromWindow(mainWindow) ?? mainWindow.Screens.Primary;
            Assert.NotNull(screen);
            var area = screen.WorkingArea;
            var scale = screen.Scaling > 0 ? screen.Scaling : 1;
            var marginPx = (int)Math.Ceiling(12 * scale);

            WidgetNotificationFixtures.SetSnapshot(vm,
                [WidgetNotificationFixtures.Note("narrow", text: "Узкое окно с QR", qr: CreatePng())]);
            WidgetNotificationFixtures.OpenSession(vm);
            Dispatcher.UIThread.RunJobs();
            var window = Assert.Single(mainWindow.OwnedWindows.OfType<WidgetNotificationsWindow>());
            mainWindow.Position = new PixelPoint(
                area.X + marginPx + (int)Math.Floor(160 * scale), area.Y + 100);
            window.UpdatePosition();
            window.UpdateLayout();
            Dispatcher.UIThread.RunJobs();

            Assert.InRange(window.Width, 155 * scale, 165 * scale);
            var textBlock = Assert.Single(List(window).GetVisualDescendants().OfType<TextBlock>(),
                text => text.Parent is ScrollViewer);
            Assert.Equal("Узкое окно с QR", textBlock.Text);
            var textScroll = Assert.IsType<ScrollViewer>(textBlock.Parent);
            Assert.True(textScroll.Bounds.Width > 0);
            Assert.True(textScroll.Bounds.Width <= window.Bounds.Width);

            var qr = Assert.Single(List(window).GetVisualDescendants().OfType<Image>(),
                image => image.Name == "NotificationQr");
            Assert.IsType<Bitmap>(qr.Source);
            Assert.True(qr.Bounds.Width > 0);
            Assert.True(qr.Bounds.Width <= window.Bounds.Width);

            var buttons = List(window).GetVisualDescendants().OfType<Button>().ToArray();
            Assert.Equal(3, buttons.Length);
            foreach (var button in buttons)
            {
                var origin = button.TranslatePoint(new Point(0, 0), window) ?? new Point();
                Assert.True(origin.X >= -0.5);
                Assert.True(origin.Y >= -0.5);
                Assert.True(origin.X + button.Bounds.Width <= window.Bounds.Width + 0.5);
                Assert.True(origin.Y + button.Bounds.Height <= window.Bounds.Height + 0.5);
            }
        }
        finally
        {
            vm.LockClient();
            vm.ApplyDeploymentBlock(true);
            vm.AuthorizeUpdateShutdown();
            Dispatcher.UIThread.RunJobs();
            mainWindow.Close();
            await vm.DisposeAsync();
        }
    });

    private static ItemsControl List(WidgetNotificationsWindow window) =>
        window.FindControl<ItemsControl>("WidgetNotificationsList")!;

    private static byte[] CreatePng()
    {
        using var bitmap = new SKBitmap(1, 1);
        bitmap.Erase(SKColors.Green);
        using var encoded = bitmap.Encode(SKEncodedImageFormat.Png, 100);
        return encoded!.ToArray();
    }
}
