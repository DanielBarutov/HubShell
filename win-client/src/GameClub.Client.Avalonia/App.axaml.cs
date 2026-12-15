using Avalonia;
using Avalonia.Controls.ApplicationLifetimes;
using Avalonia.Markup.Xaml;
using Avalonia.Media;
using GameClub.Client.Application;
using GameClub.Client.Avalonia.Hosting;
using AvaloniaApplication = Avalonia.Application;

namespace GameClub.Client.Avalonia;

public partial class App : AvaloniaApplication
{
    public override void Initialize() => AvaloniaXamlLoader.Load(this);

    public override void OnFrameworkInitializationCompleted()
    {
        if (ApplicationLifetime is IClassicDesktopStyleApplicationLifetime desktop)
        {
            var host = AvaloniaClientHostFactory.Create();
            ClientLog.Info("startup", $"host created type={host.GetType().FullName}");
            desktop.MainWindow = new MainWindow(host);
        }

        base.OnFrameworkInitializationCompleted();
    }

    public void ApplyWorkstationTheme(string themeKey, string accentColor = "")
    {
        var accent = themeKey.Trim().ToLowerInvariant() switch
        {
            "vip" or "vip-зона" => "#C49BFF",
            "neon" or "неон" => "#5BE7FF",
            "minimal" or "минимал" => "#ADB5BD",
            _ => "#B6F35A",
        };

        var themeColor = Color.Parse(accent);
        SetColor("AccentBrush", themeColor);

        var hasOverride = accentColor.Length == 7 && accentColor[0] == '#'
            && accentColor.Skip(1).All(Uri.IsHexDigit);
        var fill = hasOverride ? Color.Parse(accentColor) : themeColor;
        var foreground = fill;
        var outline = Mix(fill, Color.FromRgb(20, 20, 20), 0.4);
        var ink = Color.Parse("#11180C");
        if (hasOverride)
        {
            // Keep the selected fill; lighten only accents on dark surfaces if needed.
            var surface = Color.Parse("#333333"); // Lightest button state.
            for (var step = 1; Contrast(foreground, surface) < 4.5; step++)
            {
                foreground = Mix(fill, Colors.White, step / 20.0);
            }
            if (Contrast(outline, surface) < 3)
            {
                outline = foreground;
            }
            ink = Contrast(fill, Colors.Black) >= Contrast(fill, Colors.White)
                ? Colors.Black : Colors.White;
        }

        SetColor("PortalAccentFillBrush", fill);
        SetColor("PortalAccentBrush", foreground);
        SetColor("PortalAccentMutedBrush", outline);
        SetColor("PortalAccentTextBrush", ink);
    }

    private void SetColor(string key, Color color) => ((SolidColorBrush)Resources[key]!).Color = color;

    private static Color Mix(Color from, Color to, double amount) => Color.FromRgb(
        (byte)(from.R + (to.R - from.R) * amount),
        (byte)(from.G + (to.G - from.G) * amount),
        (byte)(from.B + (to.B - from.B) * amount));

    private static double Contrast(Color first, Color second)
    {
        static double Linear(double value) => value <= 0.04045
            ? value / 12.92 : Math.Pow((value + 0.055) / 1.055, 2.4);
        static double Luminance(Color color) => 0.2126 * Linear(color.R / 255.0)
            + 0.7152 * Linear(color.G / 255.0) + 0.0722 * Linear(color.B / 255.0);

        var a = Luminance(first);
        var b = Luminance(second);
        return (Math.Max(a, b) + 0.05) / (Math.Min(a, b) + 0.05);
    }
}
