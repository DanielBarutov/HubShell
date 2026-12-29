using System.Reflection;
using Avalonia;
using Avalonia.Controls;
using Avalonia.Controls.Primitives;
using Avalonia.Threading;
using GameClub.Client.Avalonia;
using GameClub.Client.Domain;
using GameClub.Client.Presentation;
using Xunit;

namespace GameClub.Client.Tests;

[Collection(nameof(HeadlessUi))]
public sealed class PostLoginNotificationUiTesterTests(HeadlessUi ui)
{
    [Fact]
    public Task LongMultilineNotificationScrollsInsideBoundedPanel() => ui.Run(() =>
    {
        const int lineCount = 100;
        var text = string.Join("\n", Enumerable.Range(1, lineCount)
            .Select(index => $"Строка {index}: бонусные рубли доступны после входа в аккаунт"));
        var window = new MainWindow();
        var vm = (MainViewModel)window.DataContext!;
        typeof(MainViewModel).GetField("_postLoginSettings", BindingFlags.Instance | BindingFlags.NonPublic)!
            .SetValue(vm, new PostLoginNotificationSettingsSnapshot(true, text, text, [1, 2, 3, 4], 1));
        PostLoginNotificationFixtures.OpenV2Session(vm);
        window.Show();
        window.Measure(new Size(390, 1000));
        window.Arrange(new Rect(0, 0, 390, 1000));
        Dispatcher.UIThread.RunJobs();

        var panel = window.FindControl<Border>("PostLoginNotificationPanel")!;
        var scroll = window.FindControl<ScrollViewer>("PostLoginNotificationTextScroll")!;
        var qr = window.FindControl<Image>("PostLoginNotificationQr")!;
        Assert.True(panel.IsVisible);
        Assert.True(scroll.MaxHeight > 0 && scroll.MaxHeight < window.MinHeight);
        Assert.Equal(ScrollBarVisibility.Auto, scroll.VerticalScrollBarVisibility);
        Assert.Equal(ScrollBarVisibility.Disabled, scroll.HorizontalScrollBarVisibility);
        Assert.True(panel.Bounds.Height > 0 && panel.Bounds.Height < window.MinHeight);
        Assert.True(qr.IsVisible);
        Assert.True(qr.Bounds.Height <= 120);
        Assert.True(scroll.Extent.Height > scroll.Viewport.Height);

        scroll.Offset = new Vector(0, scroll.Extent.Height - scroll.Viewport.Height);
        Assert.True(scroll.Offset.Y > 0);
        Assert.Equal(scroll.Extent.Height, scroll.Offset.Y + scroll.Viewport.Height, precision: 2);
        Assert.Equal(text, ((TextBlock)scroll.Content!).Text);
        window.Close();
    });
}
