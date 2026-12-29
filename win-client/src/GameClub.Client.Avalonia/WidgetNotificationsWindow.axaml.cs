using System.Collections.Specialized;
using Avalonia;
using Avalonia.Controls;
using Avalonia.Interactivity;
using Avalonia.Media;
using Avalonia.Media.Imaging;
using Avalonia.Threading;
using Avalonia.VisualTree;
using GameClub.Client.Domain;
using GameClub.Client.Presentation;

namespace GameClub.Client.Avalonia;

public partial class WidgetNotificationsWindow : Window
{
    private const double PreferredWidthDip = 360;
    private const double CompactWidthDip = 280;
    private const double MarginDip = 12;
    private const double TopMarginDip = 16;
    private const double MinUsableWidthDip = 80;

    private MainViewModel? _viewModel;
    private readonly Dictionary<string, Bitmap> _qrBitmaps = new();

    public WidgetNotificationsWindow()
    {
        InitializeComponent();
    }

    public WidgetNotificationsWindow(MainViewModel viewModel, MainWindow owner)
        : this()
    {
        _viewModel = viewModel;
        DataContext = viewModel;
        TransparencyLevelHint = [WindowTransparencyLevel.Transparent];
        Background = Brushes.Transparent;
        TransparencyBackgroundFallback = new SolidColorBrush(Color.Parse("#020D12"));
        Topmost = owner.Topmost;

        _viewModel.ActiveWidgetNotifications.CollectionChanged += OnNotificationsChanged;
        Opened += (_, _) =>
        {
            SyncQrImages();
            UpdatePosition();
        };
        Closed += (_, _) =>
        {
            _viewModel.ActiveWidgetNotifications.CollectionChanged -= OnNotificationsChanged;
            DisposeQrBitmaps();
        };
        SizeChanged += (_, _) => UpdatePosition();
        LayoutUpdated += (_, _) => SyncQrImages();
    }

    private MainViewModel ViewModel => _viewModel ?? (MainViewModel)DataContext!;

    public void UpdatePosition()
    {
        if (Owner is not MainWindow owner)
        {
            return;
        }
        var screen = Screens.ScreenFromWindow(owner) ?? Screens.Primary;
        if (screen is null)
        {
            return;
        }
        var area = screen.WorkingArea;
        var scale = screen.Scaling > 0 ? screen.Scaling : 1;
        var marginPx = (int)Math.Ceiling(MarginDip * scale);
        var ownerLeftPx = owner.Position.X;
        var availableLeftPx = Math.Max(0, ownerLeftPx - marginPx - area.X);
        if (availableLeftPx < (int)Math.Ceiling(MinUsableWidthDip * scale))
        {
            Hide();
            return;
        }

        Width = Math.Floor(Math.Min(PreferredWidthDip * scale, availableLeftPx)) / scale;
        MaxHeight = Math.Max(120, area.Height / scale - TopMarginDip * 2);
        var rightPx = Math.Min(ownerLeftPx - marginPx, area.Right);
        var leftPx = Math.Max(area.X, rightPx - (int)Math.Ceiling(Width * scale));
        Position = new PixelPoint(leftPx, area.Y + (int)Math.Ceiling(TopMarginDip * scale));
    }

    private void OnNotificationsChanged(object? sender, NotifyCollectionChangedEventArgs args)
    {
        var validIds = ViewModel.ActiveWidgetNotifications
            .Where(item => item.QrPng is { Length: > 0 })
            .Select(item => item.Id)
            .ToHashSet();
        foreach (var (id, bitmap) in _qrBitmaps.Where(entry => !validIds.Contains(entry.Key)).ToArray())
        {
            _qrBitmaps.Remove(id);
            bitmap.Dispose();
        }
        Dispatcher.UIThread.Post(() =>
        {
            SyncQrImages();
            UpdatePosition();
        });
    }

    private void SyncQrImages()
    {
        if (!IsVisible)
        {
            return;
        }
        var list = this.FindControl<ItemsControl>("WidgetNotificationsList");
        if (list is null)
        {
            return;
        }
        ApplyCompactLayout(list);
        foreach (var image in list.GetVisualDescendants().OfType<Image>()
                     .Where(image => image.Name == "NotificationQr"))
        {
            if (image.DataContext is not WidgetNotificationItem item)
            {
                continue;
            }
            Bitmap? bitmap = null;
            if (item.QrPng is { Length: > 0 })
            {
                if (!_qrBitmaps.TryGetValue(item.Id, out bitmap))
                {
                    try
                    {
                        using var stream = new MemoryStream(item.QrPng);
                        bitmap = new Bitmap(stream);
                        _qrBitmaps[item.Id] = bitmap;
                    }
                    catch (Exception)
                    {
                        // Повреждённый PNG не должен скрывать текст уведомления.
                    }
                }
            }
            if (!ReferenceEquals(image.Source, bitmap))
            {
                image.Source = bitmap;
            }
            image.IsVisible = bitmap is not null;
        }
    }

    private void ApplyCompactLayout(ItemsControl list)
    {
        var compact = Width < CompactWidthDip;
        var qrSize = compact ? Math.Max(32, Math.Min(104, Width - 56)) : 120;
        var columnSpan = compact ? 2 : 1;
        foreach (var text in list.GetVisualDescendants().OfType<ScrollViewer>()
                     .Where(view => view.Classes.Contains("notification-text")))
        {
            if (Grid.GetColumnSpan(text) != columnSpan)
            {
                Grid.SetColumnSpan(text, columnSpan);
            }
        }
        foreach (var image in list.GetVisualDescendants().OfType<Image>()
                     .Where(image => image.Name == "NotificationQr"))
        {
            var row = compact ? 1 : 0;
            var column = compact ? 0 : 1;
            if (Grid.GetRow(image) != row)
            {
                Grid.SetRow(image, row);
            }
            if (Grid.GetColumn(image) != column)
            {
                Grid.SetColumn(image, column);
            }
            if (image.Width != qrSize || image.Height != qrSize)
            {
                image.Width = qrSize;
                image.Height = qrSize;
            }
        }
    }

    private void DisposeQrBitmaps()
    {
        foreach (var bitmap in _qrBitmaps.Values)
        {
            bitmap.Dispose();
        }
        _qrBitmaps.Clear();
    }

    private void DismissNotification(object? sender, RoutedEventArgs args)
    {
        if ((sender as Button)?.DataContext is WidgetNotificationItem item)
        {
            ViewModel.DismissWidgetNotification(item.Id);
        }
    }

    private void MarkInterested(object? sender, RoutedEventArgs args)
    {
        if ((sender as Button)?.DataContext is WidgetNotificationItem item)
        {
            ViewModel.MarkWidgetNotificationInterested(item.Id);
        }
    }
}
