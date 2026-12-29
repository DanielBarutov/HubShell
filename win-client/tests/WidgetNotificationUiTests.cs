using System.Reflection;
using Avalonia;
using Avalonia.Controls;
using Avalonia.Interactivity;
using Avalonia.Media.Imaging;
using Avalonia.Threading;
using Avalonia.VisualTree;
using GameClub.Client.Avalonia;
using GameClub.Client.Domain;
using GameClub.Client.Presentation;
using SkiaSharp;
using Xunit;

namespace GameClub.Client.Tests;

[Collection(nameof(HeadlessUi))]
public sealed class WidgetNotificationUiTests(HeadlessUi ui)
{
    [Fact]
    /// <summary>
    /// Проверяет, что окно уведомлений показывается без активации и системной рамки,
    /// содержит текст, QR и все три кнопки, а блокировка скрывает окно и освобождает Bitmap.
    /// </summary>
    public Task NotificationWindowShowsQrButtonsAndHidesOnLock() => ui.Run(async () =>
    {
        var mainWindow = new MainWindow();
        var vm = (MainViewModel)mainWindow.DataContext!;
        mainWindow.Show();
        try
        {
            var window = ShowNotifications(mainWindow, vm,
                WidgetNotificationFixtures.Note("qr-1", text: "Текст с QR", qr: CreatePng()));
            Assert.True(window.IsVisible);
            Assert.False(window.ShowActivated);
            Assert.False(window.ShowInTaskbar);
            Assert.Equal(SystemDecorations.None, window.SystemDecorations);
            Assert.Equal(mainWindow.Topmost, window.Topmost);
            Assert.Equal(new[] { "Текст с QR" }, CardTexts(window));
            var qr = Assert.Single(QrImages(window));
            Assert.IsType<Bitmap>(qr.Source);
            Assert.True(qr.IsVisible);
            Assert.Equal("Интересно", ButtonByContent(window, "Интересно").Content);
            Assert.Equal("Не интересно", ButtonByContent(window, "Не интересно").Content);
            Assert.NotNull(CloseButton(window));
            Assert.Single(QrBitmaps(window));

            vm.LockClient("Заблокировано");
            Dispatcher.UIThread.RunJobs();
            Assert.False(window.IsVisible);
            Assert.Empty(vm.ActiveWidgetNotifications);
            Assert.Empty(QrBitmaps(window));
        }
        finally
        {
            await CloseAsync(mainWindow, vm);
        }
    });

    [Fact]
    /// <summary>
    /// Проверяет, что повреждённый PNG не скрывает текст уведомления
    /// и не создаёт картинку или кэш bitmap.
    /// </summary>
    public Task BrokenQrPngKeepsTextVisibleWithoutImage() => ui.Run(async () =>
    {
        var mainWindow = new MainWindow();
        var vm = (MainViewModel)mainWindow.DataContext!;
        mainWindow.Show();
        try
        {
            var window = ShowNotifications(mainWindow, vm,
                WidgetNotificationFixtures.Note("broken-qr", text: "Текст при битом QR",
                    qr: [0x89, 0x50, 0x4E, 0x47, 0x01, 0x02, 0x03]));
            Assert.True(window.IsVisible);
            Assert.Equal(new[] { "Текст при битом QR" }, CardTexts(window));
            var qr = Assert.Single(QrImages(window));
            Assert.Null(qr.Source);
            Assert.False(qr.IsVisible);
            Assert.Empty(QrBitmaps(window));
        }
        finally
        {
            await CloseAsync(mainWindow, vm);
        }
    });

    [Fact]
    /// <summary>
    /// Проверяет, что окно уведомлений располагается слева от главного окна,
    /// не выходит за левый край рабочей области и не перекрывает виджет.
    /// </summary>
    public Task NotificationWindowStaysLeftOfWidgetInsideWorkingArea() => ui.Run(async () =>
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
            var ownerLeft = area.X + Math.Min(800, Math.Max(300, area.Width / 2));
            mainWindow.Position = new PixelPoint(ownerLeft, area.Y + 100);

            var window = ShowNotifications(mainWindow, vm,
                WidgetNotificationFixtures.Note("position", text: "Слева от виджета"));
            window.UpdatePosition();
            Dispatcher.UIThread.RunJobs();

            Assert.True(window.IsVisible);
            Assert.True(window.Position.X >= area.X);
            var rightPx = window.Position.X + (int)Math.Ceiling(window.Width * scale);
            Assert.True(rightPx <= mainWindow.Position.X);
            Assert.True(window.Width > 0);
        }
        finally
        {
            await CloseAsync(mainWindow, vm);
        }
    });

    [Fact]
    /// <summary>
    /// Проверяет, что кнопки «Не интересно» и крестик скрывают только выбранную карточку,
    /// а при пустом списке окно уведомлений закрывается.
    /// </summary>
    public Task NotificationButtonsDismissOneCardAndCloseWindowOnEmptyList() => ui.Run(async () =>
    {
        var mainWindow = new MainWindow();
        var vm = (MainViewModel)mainWindow.DataContext!;
        mainWindow.Show();
        try
        {
            var window = ShowNotifications(mainWindow, vm,
                WidgetNotificationFixtures.Note("one", text: "Первое"),
                WidgetNotificationFixtures.Note("two", text: "Второе"));
            Assert.Equal(2, ButtonsByContent(window, "Интересно").Length);
            var dismiss = ButtonsByContent(window, "Не интересно");
            Assert.Equal(2, dismiss.Length);
            Assert.Equal(2, List(window).GetVisualDescendants().OfType<Button>()
                .Count(button => button.Content is TextBlock text && text.Text == "×"));

            dismiss[0].RaiseEvent(new RoutedEventArgs(Button.ClickEvent));
            Dispatcher.UIThread.RunJobs();
            Assert.Equal(new[] { "two" }, WidgetNotificationFixtures.Ids(vm));
            Assert.Equal(new[] { "Второе" }, CardTexts(window));

            CloseButton(window).RaiseEvent(new RoutedEventArgs(Button.ClickEvent));
            Dispatcher.UIThread.RunJobs();
            Assert.Empty(vm.ActiveWidgetNotifications);
            Assert.False(vm.HasActiveWidgetNotifications);
            Assert.False(window.IsVisible);
        }
        finally
        {
            await CloseAsync(mainWindow, vm);
        }
    });

    private static WidgetNotificationsWindow ShowNotifications(
        MainWindow mainWindow, MainViewModel vm, params WidgetNotificationSnapshot[] notifications)
    {
        WidgetNotificationFixtures.SetSnapshot(vm, notifications);
        WidgetNotificationFixtures.OpenSession(vm);
        Dispatcher.UIThread.RunJobs();
        var window = Assert.Single(mainWindow.OwnedWindows.OfType<WidgetNotificationsWindow>());
        window.UpdateLayout();
        Dispatcher.UIThread.RunJobs();
        return window;
    }

    private static ItemsControl List(WidgetNotificationsWindow window) =>
        window.FindControl<ItemsControl>("WidgetNotificationsList")!;

    private static string[] CardTexts(WidgetNotificationsWindow window) =>
        List(window).GetVisualDescendants().OfType<TextBlock>()
            .Where(text => text.Parent is ScrollViewer)
            .Select(text => text.Text ?? "")
            .ToArray();

    private static Image[] QrImages(WidgetNotificationsWindow window) =>
        List(window).GetVisualDescendants().OfType<Image>()
            .Where(image => image.Name == "NotificationQr").ToArray();

    private static Button[] ButtonsByContent(WidgetNotificationsWindow window, string content) =>
        List(window).GetVisualDescendants().OfType<Button>()
            .Where(button => Equals(button.Content, content)).ToArray();

    private static Button ButtonByContent(WidgetNotificationsWindow window, string content) =>
        Assert.Single(ButtonsByContent(window, content));

    private static Button CloseButton(WidgetNotificationsWindow window) =>
        Assert.Single(List(window).GetVisualDescendants().OfType<Button>(),
            button => button.Content is TextBlock text && text.Text == "×");

    private static Dictionary<string, Bitmap> QrBitmaps(WidgetNotificationsWindow window) =>
        (Dictionary<string, Bitmap>)typeof(WidgetNotificationsWindow)
            .GetField("_qrBitmaps", BindingFlags.Instance | BindingFlags.NonPublic)!
            .GetValue(window)!;

    private static byte[] CreatePng()
    {
        using var bitmap = new SKBitmap(1, 1);
        bitmap.Erase(SKColors.Blue);
        using var encoded = bitmap.Encode(SKEncodedImageFormat.Png, 100);
        return encoded!.ToArray();
    }

    private static async Task CloseAsync(MainWindow window, MainViewModel vm)
    {
        vm.LockClient();
        vm.ApplyDeploymentBlock(true);
        vm.AuthorizeUpdateShutdown();
        Dispatcher.UIThread.RunJobs();
        window.Close();
        await vm.DisposeAsync();
    }
}
