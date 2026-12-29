using System.Globalization;
using Avalonia;
using Avalonia.Controls;
using Avalonia.Media;
using Avalonia.Media.Imaging;
using Avalonia.Threading;
using Avalonia.VisualTree;
using GameClub.Client.Avalonia;
using GameClub.Client.Presentation;
using SkiaSharp;
using Xunit;

namespace GameClub.Client.Tests;

[Collection(nameof(HeadlessUi))]
public sealed class WidgetNotificationCompactLayoutTests(HeadlessUi ui)
{
    [Theory]
    [InlineData(159)]
    [InlineData(160)]
    [InlineData(165)]
    [InlineData(200)]
    [InlineData(279)]
    /// <summary>
    /// Проверяет, что в компактном диапазоне ширин подписи действий полностью
    /// помещаются в отведённую область без обрезки, кнопки доступны, а текст и QR видны.
    /// </summary>
    public Task CompactWindowDoesNotClipActionLabels(int targetWidth) => ui.Run(async () =>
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
                [WidgetNotificationFixtures.Note("compact", text: "Компактный QR", qr: CreatePng())]);
            WidgetNotificationFixtures.OpenSession(vm);
            Dispatcher.UIThread.RunJobs();
            var window = Assert.Single(mainWindow.OwnedWindows.OfType<WidgetNotificationsWindow>());
            mainWindow.Position = new PixelPoint(
                area.X + marginPx + (int)Math.Ceiling(targetWidth * scale), area.Y + 100);
            window.UpdatePosition();
            window.UpdateLayout();
            Dispatcher.UIThread.RunJobs();

            Assert.InRange(window.Width, (targetWidth - 2) * scale, (targetWidth + 2) * scale);
            Assert.True(window.IsVisible);

            var buttons = List(window).GetVisualDescendants().OfType<Button>().ToArray();
            Assert.Equal(3, buttons.Length);
            foreach (var button in buttons)
            {
                Assert.True(button.IsVisible);
                Assert.True(button.IsEffectivelyEnabled);
                AssertInsideWindow(button, window, 20);
            }

            var labels = List(window).GetVisualDescendants().OfType<TextBlock>()
                .Where(text => text.Text is "Интересно" or "Не интересно").ToArray();
            Assert.Equal(2, labels.Length);
            foreach (var label in labels)
            {
                Assert.True(label.IsEffectivelyVisible);
                AssertInsideWindow(label, window, 20);
                AssertLabelFitsItsBox(label);
            }

            var cardText = Assert.Single(List(window).GetVisualDescendants().OfType<TextBlock>(),
                text => text.Classes.Contains("notification-text-block"));
            Assert.Equal("Компактный QR", cardText.Text);
            AssertInsideWindow(cardText, window);

            var qr = Assert.Single(List(window).GetVisualDescendants().OfType<Image>(),
                image => image.Name == "NotificationQr");
            Assert.IsType<Bitmap>(qr.Source);
            Assert.True(qr.IsEffectivelyVisible);
            AssertInsideWindow(qr, window);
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

    private static void AssertLabelFitsItsBox(TextBlock label)
    {
        var text = label.Text ?? string.Empty;
        var typeface = new Typeface(label.FontFamily, label.FontStyle, label.FontWeight);
        FormattedText Measure() => new(text, CultureInfo.CurrentCulture, FlowDirection.LeftToRight,
            typeface, label.FontSize, Brushes.Black);
        var natural = Measure();
        if (natural.Width > label.Bounds.Width + 1.0)
        {
            Assert.Equal(TextWrapping.Wrap, label.TextWrapping);
            var wrapped = Measure();
            wrapped.MaxTextWidth = label.Bounds.Width;
            Assert.True(wrapped.Height <= label.Bounds.Height + 2.0,
                $"«{text}» высотой {wrapped.Height} не помещается в {label.Bounds.Height}");
            return;
        }
        Assert.True(natural.Height <= label.Bounds.Height + 2.0,
            $"«{text}» высотой {natural.Height} не помещается в {label.Bounds.Height}");
    }

    private static void AssertInsideWindow(Control control, Window window, double minWidth = 1)
    {
        var bounds = control.Bounds;
        Assert.True(bounds.Width >= minWidth,
            $"{control.GetType().Name} width {bounds.Width} < {minWidth}");
        Assert.True(bounds.Height > 0,
            $"{control.GetType().Name} height {bounds.Height} <= 0");
        var origin = control.TranslatePoint(new Point(0, 0), window) ?? new Point();
        Assert.True(origin.X >= -0.5,
            $"{control.GetType().Name} left {origin.X} outside window");
        Assert.True(origin.Y >= -0.5,
            $"{control.GetType().Name} top {origin.Y} outside window");
        Assert.True(origin.X + bounds.Width <= window.Bounds.Width + 0.5,
            $"{control.GetType().Name} right {origin.X + bounds.Width} > {window.Bounds.Width}");
        Assert.True(origin.Y + bounds.Height <= window.Bounds.Height + 0.5,
            $"{control.GetType().Name} bottom {origin.Y + bounds.Height} > {window.Bounds.Height}");
    }

    private static byte[] CreatePng()
    {
        using var bitmap = new SKBitmap(1, 1);
        bitmap.Erase(SKColors.Green);
        using var encoded = bitmap.Encode(SKEncodedImageFormat.Png, 100);
        return encoded!.ToArray();
    }
}
