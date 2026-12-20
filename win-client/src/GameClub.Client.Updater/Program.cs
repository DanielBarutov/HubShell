using Avalonia;
using Avalonia.Controls;
using Avalonia.Controls.ApplicationLifetimes;
using Avalonia.Layout;
using Avalonia.Media;
using Avalonia.Styling;
using Avalonia.Themes.Fluent;
using Avalonia.Threading;
using GameClub.Client.Infrastructure.Updates;

namespace GameClub.Client.Updater;

internal static class Program
{
    [STAThread]
    public static void Main(string[] args)
    {
        if (args is not [var operation] || !Guid.TryParseExact(operation, "N", out _)) return;
        AppBuilder.Configure<UpdaterApp>().UsePlatformDetect().StartWithClassicDesktopLifetime(args);
    }
}

internal sealed class UpdaterApp : Application
{
    public override void Initialize()
    {
        RequestedThemeVariant = ThemeVariant.Dark;
        Styles.Add(new FluentTheme());
    }

    public override void OnFrameworkInitializationCompleted()
    {
        if (ApplicationLifetime is IClassicDesktopStyleApplicationLifetime { Args: [var operation] } desktop)
            desktop.MainWindow = new ProgressWindow(Guid.ParseExact(operation, "N"));
        base.OnFrameworkInitializationCompleted();
    }
}

internal sealed class ProgressWindow : Window
{
    private static readonly IBrush Ink = new SolidColorBrush(Color.Parse("#ECE9F5"));
    private static readonly IBrush Muted = new SolidColorBrush(Color.Parse("#AAA4BD"));
    private static readonly IBrush Accent = new SolidColorBrush(Color.Parse("#BFA7FA"));
    private static readonly (string Key, string Label)[] Steps =
    [
        ("download", "Скачиваем пакет"),
        ("verify", "Проверяем подпись и файлы"),
        ("ready", "Проверяем готовность ПК"),
        ("close", "Закрываем клиент"),
        ("stop_service", "Останавливаем службу"),
        ("install", "Устанавливаем обновление"),
        ("start_service", "Запускаем службу"),
        ("launch", "Проверяем запуск HubShell"),
    ];

    public ProgressWindow(Guid operation)
    {
        Title = "Обновление HubShell";
        Width = 480;
        SizeToContent = SizeToContent.Height;
        CanResize = false;
        Topmost = true;
        WindowStartupLocation = WindowStartupLocation.CenterScreen;
        Background = new SolidColorBrush(Color.Parse("#1C1927"));

        var release = new TextBlock { Foreground = Muted, FontSize = 13 };
        var detail = new TextBlock { Foreground = Ink, FontSize = 14, TextWrapping = TextWrapping.Wrap };
        var bar = new ProgressBar { Height = 6, Foreground = Accent, IsIndeterminate = true };
        var steps = new StackPanel { Spacing = 9 };
        var rows = Steps.Select(step => new TextBlock { Text = step.Label, Foreground = Muted, FontSize = 14 }).ToArray();
        foreach (var row in rows) steps.Children.Add(row);
        var close = new Button { Content = "Закрыть", HorizontalAlignment = HorizontalAlignment.Right, IsVisible = false };
        close.Click += (_, _) => Close();
        Content = new Border
        {
            Padding = new Thickness(30, 26),
            Child = new StackPanel
            {
                Spacing = 16,
                Children =
                {
                    new TextBlock { Text = "Обновление HubShell", FontSize = 28, FontWeight = FontWeight.SemiBold, Foreground = Ink },
                    release, bar,
                    new Border { Background = new SolidColorBrush(Color.Parse("#272235")), CornerRadius = new CornerRadius(10),
                        Padding = new Thickness(16), Child = steps },
                    detail, close,
                },
            },
        };

        var idleDeadline = DateTime.UtcNow.AddMinutes(3);
        var timer = new DispatcherTimer { Interval = TimeSpan.FromMilliseconds(200) };
        timer.Tick += (_, _) =>
        {
            UpdateProgress? snapshot;
            try { snapshot = UpdateProgress.Read(AppContext.BaseDirectory); }
            catch (Exception error) when (error is IOException or UnauthorizedAccessException or System.Text.Json.JsonException) { return; }
            if (snapshot?.OperationId != operation)
            {
                if (DateTime.UtcNow >= idleDeadline) Close();
                return;
            }
            release.Text = snapshot.Release is { } version ? $"Выпуск {version}" : "";
            var index = snapshot.Result == "updated" ? rows.Length : Array.FindIndex(Steps, step => step.Key == snapshot.Stage);
            for (var i = 0; i < rows.Length; i++)
            {
                rows[i].IsVisible = (Steps[i].Key != "close" || snapshot.CloseClient)
                    && (Steps[i].Key is not ("stop_service" or "start_service") || snapshot.ServiceUpdate);
                rows[i].Foreground = i == index ? Accent : i < index ? Ink : Muted;
                rows[i].Text = (i == index ? "●  " : i < index ? "✓  " : "○  ") + Steps[i].Label;
            }
            bar.IsIndeterminate = snapshot.Result is null && (snapshot.Stage != "download" || snapshot.Total <= 0);
            if (snapshot.Stage == "download" && snapshot.Total > 0)
                bar.Value = Math.Clamp(100d * snapshot.Downloaded / snapshot.Total, 0, 100);
            detail.Text = snapshot.Stage == "download" && snapshot.Total > 0 ? $"Загружено {bar.Value:0} %" :
                snapshot.Stage switch
                {
                    "stop_service" => "Останавливаем службу…",
                    "start_service" => "Запускаем службу…",
                    "rollback" => "Восстанавливаем предыдущую версию…",
                    _ => "",
                };
            if (snapshot.Result is null && DateTime.UtcNow < idleDeadline) return;
            detail.Text = snapshot.Result switch
            {
                "updated" => UpdatePreflight.Message(snapshot.Result, snapshot.Reason, snapshot.Detail)
                    ?? "Новая версия запущена.",
                "rolled_back" => UpdatePreflight.Message(snapshot.Result, snapshot.Reason, snapshot.Detail)
                    ?? "Обновление не запустилось. Восстановили предыдущую версию.",
                "unavailable" => UpdatePreflight.Message(snapshot.Result, snapshot.Reason, snapshot.Detail)
                    ?? "Не удалось скачать или проверить пакет. HubShell продолжит работу.",
                "failed" => UpdatePreflight.Message(snapshot.Result, snapshot.Reason, snapshot.Detail)
                    ?? "Не удалось завершить обновление или откат. Обратитесь к администратору.",
                _ => UpdatePreflight.Message(snapshot.Result, snapshot.Reason, snapshot.Detail)
                    ?? "Служба не сообщила результат. Проверьте состояние HubShell.",
            };
            bar.IsIndeterminate = false;
            if (snapshot.Result == "updated")
            {
                bar.Value = 100;
                DispatcherTimer.RunOnce(Close, TimeSpan.FromSeconds(2));
            }
            close.IsVisible = true;
            timer.Stop();
        };
        Closed += (_, _) => timer.Stop();
        timer.Start();
    }
}
