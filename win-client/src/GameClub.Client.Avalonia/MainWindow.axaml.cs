using System.ComponentModel;
using System.Reflection;
using Avalonia;
using Avalonia.Controls;
using Avalonia.Input;
using Avalonia.Interactivity;
using Avalonia.Layout;
using Avalonia.Media;
using Avalonia.Media.Imaging;
using Avalonia.Threading;
using GameClub.Client.Avalonia.Hosting;
using GameClub.Client.Presentation;
using GameClub.Client.Domain;

namespace GameClub.Client.Avalonia;

public partial class MainWindow : Window
{
    private const double DeveloperAccessGateWidth = 1120;
    private const double DeveloperAccessGateHeight = 680;
    private const double DeveloperWidgetWidth = 390;
    private const double DeveloperWidgetHeight = 1000;
    private readonly IClientHost _clientHost;
    private AccountHistoryWindow? _accountHistoryWindow;
    private WidgetNotificationsWindow? _widgetNotificationsWindow;
    private bool _normalizingPhone;
    private bool _hostStarted;
    private bool _isWidgetCollapsed;
    private ClientWindowMode? _appliedWindowMode;
    private DispatcherTimer? _widgetAnimation;


    public MainWindow()
        : this(AvaloniaClientHostFactory.Create())
    {
    }

    public MainWindow(IClientHost clientHost)
    {
        _clientHost = clientHost;
        InitializeComponent();
        Title = clientHost.WindowTitle;
        this.FindControl<TextBlock>("HostDisclaimer")!.Text = clientHost.HostDisclaimer;

        var version = Assembly.GetEntryAssembly()?.GetCustomAttribute<AssemblyInformationalVersionAttribute>()
            ?.InformationalVersion ?? "";
        var commit = version[(version.LastIndexOf('+') + 1)..];
        if (commit.Length == 40 && commit.All(Uri.IsHexDigit))
        {
            this.FindControl<TextBlock>("BuildCommitLabel")!.Text = commit[..7];
        }

        this.FindControl<Button>("CheckUpdatesButton")!.IsVisible = clientHost.CanCheckUpdates;
        this.FindControl<Button>("OpenDesktopButton")!.IsVisible = clientHost.WindowAdapter is not null;
        this.FindControl<Button>("TestTimeNotificationButton")!.IsVisible = clientHost.WindowAdapter is not null;
        TransparencyLevelHint = [WindowTransparencyLevel.Transparent];
        Background = Brushes.Transparent;
        TransparencyBackgroundFallback = new SolidColorBrush(Color.Parse("#020D12"));
        DataContext = _clientHost.ViewModel;
        ViewModel.PropertyChanged += ViewModelPropertyChanged;
        ApplyWorkstationTheme();
        Opened += MainWindowOpened;
        Closed += MainWindowClosed;
        PositionChanged += MainWindowGeometryChanged;
        SizeChanged += MainWindowGeometryChanged;
        PropertyChanged += MainWindowPropertyChanged;
    }

    private MainViewModel ViewModel => _clientHost.ViewModel;

    public bool SetAccessGateBackground(string? path)
    {
        var image = this.FindControl<Image>("ZoneAccessGateBackground")!;
        Bitmap? bitmap = null;
        if (path is not null)
        {
            try
            {
                bitmap = new Bitmap(path);
            }
            catch (Exception error) when (error is IOException or ArgumentException or
                UnauthorizedAccessException or InvalidOperationException or NotSupportedException)
            {
                // The built-in image stays visible if decoding fails.
            }
        }

        var previous = image.Source as Bitmap;
        image.Source = bitmap;
        previous?.Dispose();
        return path is null || bitmap is not null;
    }

    public void SetAccessGateKeyboardLayout(string? layout)
    {
        var label = this.FindControl<TextBlock>("KeyboardLayoutLabel")!;
        var normalized = layout?.Trim() ?? string.Empty;
        label.Text = normalized;
        label.IsVisible = normalized.Length > 0;
    }

    private async void MainWindowOpened(object? sender, EventArgs args)
    {
        // Avalonia raises Opened again after Hide/Show; recovery must run only once.
        if (_hostStarted)
        {
            return;
        }
        _hostStarted = true;
        _clientHost.WindowAdapter?.Attach(this);
        ApplyHostWindowMode();
        await _clientHost.StartAsync();
    }

    protected override void OnClosing(WindowClosingEventArgs args)
    {
        if (args.CloseReason != WindowCloseReason.OSShutdown && !ViewModel.AllowUpdateShutdown)
        {
            args.Cancel = true;
        }
        base.OnClosing(args);
    }

    private async void MainWindowClosed(object? sender, EventArgs args)
    {
        SetAccessGateBackground(null);
        _widgetAnimation?.Stop();
        _widgetNotificationsWindow?.Close();
        _accountHistoryWindow?.Close();
        ViewModel.PropertyChanged -= ViewModelPropertyChanged;
        PositionChanged -= MainWindowGeometryChanged;
        SizeChanged -= MainWindowGeometryChanged;
        PropertyChanged -= MainWindowPropertyChanged;
        _clientHost.WindowAdapter?.Dispose();
        await _clientHost.DisposeAsync();
    }

    private void MainWindowGeometryChanged(object? sender, EventArgs args) =>
        Dispatcher.UIThread.Post(() =>
        {
            if (_widgetNotificationsWindow is not null)
            {
                SyncWidgetNotificationsWindow();
            }
        });

    private void MainWindowPropertyChanged(object? sender, AvaloniaPropertyChangedEventArgs args)
    {
        if (args.Property.Name is nameof(Topmost) or nameof(WindowState))
        {
            Dispatcher.UIThread.Post(SyncWidgetNotificationsWindow);
        }
    }

    private void SyncWidgetNotificationsWindow()
    {
        var shouldShow = ViewModel.HasActiveWidgetNotifications
            && !ViewModel.IsAccessLocked
            && !ViewModel.IsMaintenanceMode;
        if (!shouldShow)
        {
            _widgetNotificationsWindow?.Close();
            return;
        }

        if (_widgetNotificationsWindow is null)
        {
            _widgetNotificationsWindow = new WidgetNotificationsWindow(ViewModel, this);
            _widgetNotificationsWindow.Closed += (_, _) => _widgetNotificationsWindow = null;
            _widgetNotificationsWindow.Show(this);
        }
        else if (!_widgetNotificationsWindow.IsVisible)
        {
            _widgetNotificationsWindow.Show(this);
        }
        _widgetNotificationsWindow.Topmost = Topmost;
        _widgetNotificationsWindow.UpdatePosition();
    }

    private void ApplyWorkstationTheme()
    {
        if (global::Avalonia.Application.Current is App application)
        {
            application.ApplyWorkstationTheme(ViewModel.ThemeName, ViewModel.AccentColor);
        }
    }

    private void ViewModelPropertyChanged(object? sender, PropertyChangedEventArgs args)
    {
        if (args.PropertyName is nameof(MainViewModel.ThemeName) or nameof(MainViewModel.AccentColor))
        {
            Dispatcher.UIThread.Post(ApplyWorkstationTheme);
        }

        if (args.PropertyName == nameof(MainViewModel.IsWidgetContentVisible)
            && !ViewModel.IsWidgetContentVisible && (_isWidgetCollapsed || _widgetAnimation is not null))
        {
            Dispatcher.UIThread.Post(() =>
            {
                if (!ViewModel.IsWidgetContentVisible)
                {
                    ApplyHostWindowMode(force: true);
                }
            });
        }

        if (args.PropertyName is nameof(MainViewModel.IsAccessLocked)
            or nameof(MainViewModel.IsMaintenanceMode))
        {
            Dispatcher.UIThread.Post(() => ApplyHostWindowMode());
        }

        if (args.PropertyName is nameof(MainViewModel.IsAccessLocked)
            or nameof(MainViewModel.IsMaintenanceMode)
            or nameof(MainViewModel.HasActiveWidgetNotifications))
        {
            Dispatcher.UIThread.Post(SyncWidgetNotificationsWindow);
        }
    }

    private void RecordKeyActivity(object? sender, KeyEventArgs args)
    {
        if (ViewModel.TrySuppressLockedSystemShortcut(
                altPressed: (args.KeyModifiers & KeyModifiers.Alt) != 0,
                tabPressed: args.Key == Key.Tab,
                windowsPressed: (args.KeyModifiers & KeyModifiers.Meta) != 0,
                rPressed: args.Key == Key.R,
                dPressed: args.Key == Key.D))
        {
            args.Handled = true;
            ViewModel.TouchAccessActivity();
            return;
        }

        var openedManagerLogin = ViewModel.TryOpenManagerLoginShortcut(
            controlPressed: (args.KeyModifiers & KeyModifiers.Control) != 0,
            altPressed: (args.KeyModifiers & KeyModifiers.Alt) != 0,
            pPressed: args.Key == Key.P);
        if (openedManagerLogin)
        {
            args.Handled = true;
            Dispatcher.UIThread.Post(() => this.FindControl<TextBox>("ManagerPasswordBox")?.Focus());
        }

        ViewModel.TouchAccessActivity();
    }

    private void RecordPointerActivity(object? sender, PointerPressedEventArgs args) =>
        ViewModel.TouchAccessActivity();

    private void PortalIdentifierChanged(object? sender, TextChangedEventArgs args) =>
        ViewModel.PortalIdentifier = ((TextBox)sender!).Text ?? string.Empty;

    private void PortalPasswordChanged(object? sender, TextChangedEventArgs args) =>
        ViewModel.PortalPassword = ((TextBox)sender!).Text ?? string.Empty;

    private void PortalNicknameChanged(object? sender, TextChangedEventArgs args) =>
        ViewModel.PortalNickname = ((TextBox)sender!).Text ?? string.Empty;

    private void PortalPhoneChanged(object? sender, TextChangedEventArgs args)
    {
        if (sender is not TextBox textBox || _normalizingPhone)
        {
            return;
        }

        var formatted = FormatRussianPhone(textBox.Text ?? string.Empty);
        if (!string.Equals(textBox.Text, formatted, StringComparison.Ordinal))
        {
            _normalizingPhone = true;
            textBox.Text = formatted;
            textBox.CaretIndex = formatted.Length;
            _normalizingPhone = false;
        }

        ViewModel.PortalPhone = formatted;
    }

    private void PortalRegistrationPasswordChanged(object? sender, TextChangedEventArgs args) =>
        ViewModel.PortalRegistrationPassword = ((TextBox)sender!).Text ?? string.Empty;

    private void ManagerPasswordChanged(object? sender, TextChangedEventArgs args) =>
        ViewModel.ManagerPassword = ((TextBox)sender!).Text ?? string.Empty;

    private void PortalPasswordSetupChanged(object? sender, TextChangedEventArgs args) =>
        ViewModel.PortalPasswordSetup = ((TextBox)sender!).Text ?? string.Empty;

    private void PortalPasswordSetupConfirmationChanged(object? sender, TextChangedEventArgs args) =>
        ViewModel.PortalPasswordSetupConfirmation = ((TextBox)sender!).Text ?? string.Empty;

    private async void RefreshConnection(object? sender, RoutedEventArgs args) =>
        await ViewModel.RefreshConnectionAsync();

    private void OpenPortalRegistration(object? sender, RoutedEventArgs args) =>
        ViewModel.ShowPortalRegistration();

    private void CancelPortalRegistration(object? sender, RoutedEventArgs args)
    {
        ClearTextBox("PortalRegistrationPasswordBox");
        ViewModel.CancelPortalRegistration();
    }

    private async void LoginPortal(object? sender, RoutedEventArgs args)
    {
        await ViewModel.LoginPortalAsync();
        ClearTextBox("PortalPasswordBox");
    }

    private async void RegisterPortal(object? sender, RoutedEventArgs args)
    {
        await ViewModel.RegisterPortalAsync();
        ClearTextBox("PortalRegistrationPasswordBox");
    }

    private async void SetPortalPassword(object? sender, RoutedEventArgs args)
    {
        if (await ViewModel.SetPortalPasswordAsync())
        {
            ClearTextBox("PortalPasswordSetupBox");
            ClearTextBox("PortalPasswordSetupConfirmationBox");
        }
    }

    private void OpenManagerLogin(object? sender, RoutedEventArgs args) =>
        ViewModel.ShowManagerLogin();

    private void CancelManagerLogin(object? sender, RoutedEventArgs args)
    {
        ClearTextBox("ManagerPasswordBox");
        ViewModel.CancelManagerLogin();
    }

    private void EnterMaintenance(object? sender, RoutedEventArgs args)
    {
        var entered = ViewModel.TryEnterMaintenance();
        ClearTextBox("ManagerPasswordBox");
        if (!entered)
        {
            this.FindControl<TextBox>("ManagerPasswordBox")?.Focus();
        }
    }

    private async void CheckUpdates(object? sender, RoutedEventArgs args)
    {
        if (!ViewModel.IsMaintenanceMode || sender is not Button button) return;
        var status = this.FindControl<TextBlock>("UpdateCheckStatus")!;
        button.IsEnabled = false;
        status.Text = "Проверка обновлений…";
        status.IsVisible = true;
        try { status.Text = await _clientHost.CheckUpdatesAsync(); }
        finally { button.IsEnabled = true; }
    }

    private void OpenDesktop(object? sender, RoutedEventArgs args)
    {
        if (_clientHost.CanOpenMaintenanceDesktop)
            _clientHost.WindowAdapter?.HideToTray();
        else
            RestrictionsStatusText.SetCurrentValue(TextBlock.TextProperty,
                "Рабочий стол будет доступен после восстановления ограничений.");
    }

    private async void LiftWindowsRestrictions(object? sender, RoutedEventArgs args)
    {
        if (!ViewModel.IsMaintenanceMode || sender is not Button button) return;
        button.IsEnabled = false;
        try
        {
            if (await ShowConfirmationAsync("Временно снять ограничения?",
                "Ограничения вернутся при закрытии обслуживания или не позднее чем через 30 минут. Профиль Chrome останется временным.",
                "Снять ограничения"))
                RestrictionsStatusText.SetCurrentValue(TextBlock.TextProperty,
                    await _clientHost.LiftWindowsRestrictionsAsync());
        }
        finally { button.IsEnabled = true; }
    }

    private async void SaveDesktopLayout(object? sender, RoutedEventArgs args)
    {
        if (!ViewModel.IsMaintenanceMode || sender is not Button button) return;
        button.IsEnabled = false;
        try
        {
            RestrictionsStatusText.SetCurrentValue(TextBlock.TextProperty, await _clientHost.SaveDesktopLayoutAsync());
        }
        finally { button.IsEnabled = true; }
    }

    private async void LockClient(object? sender, RoutedEventArgs args) =>
        await ViewModel.LogoutAsync();

    private async void Logout(object? sender, RoutedEventArgs args)
    {
        if (!await ConfirmSessionExitAsync("Выйти из аккаунта?", "Выйти"))
        {
            return;
        }

        await ViewModel.LogoutAsync();
    }

    private void TestTimeNotification(object? sender, RoutedEventArgs args)
    {
        if (ViewModel.IsMaintenanceMode)
        {
            ViewModel.TestTimeNotification();
        }
    }

    private void CollapseWidget(object? sender, RoutedEventArgs args) => AnimateWidget(collapsed: true);

    private void ExpandWidget(object? sender, RoutedEventArgs args) => AnimateWidget(collapsed: false);

    private void AnimateWidget(bool collapsed)
    {
        if (_widgetAnimation is not null || !ViewModel.IsWidgetContentVisible
            || ViewModel.IsAccessLocked || ViewModel.IsMaintenanceMode || collapsed == _isWidgetCollapsed)
        {
            return;
        }

        _accountHistoryWindow?.Close();
        var expanded = this.FindControl<Grid>("ExpandedWidgetContainer")!;
        var compact = this.FindControl<Button>("CompactWidgetButton")!;
        var startWidth = Width;
        var startHeight = Height;
        var startPosition = Position;
        if (!collapsed)
        {
            ApplyHostWindowMode(force: true);
            expanded.IsVisible = false;
            compact.IsVisible = true;
        }
        var targetWidth = collapsed ? 68 : Width;
        var targetHeight = collapsed ? 280 : Height;
        var screen = Screens.ScreenFromWindow(this) ?? Screens.Primary;
        var scale = screen?.Scaling ?? 1;
        var area = screen?.WorkingArea;
        var targetPosition = area is { } workArea
            ? new PixelPoint(workArea.Right - (int)Math.Ceiling(targetWidth * scale) - (collapsed ? 0 : 18),
                workArea.Y + Math.Max(0, (workArea.Height - (int)Math.Ceiling(targetHeight * scale)) / 2))
            : new PixelPoint(startPosition.X + (int)((startWidth - targetWidth) * scale), startPosition.Y);
        MinWidth = 68;
        MinHeight = 0;
        Width = startWidth;
        Height = startHeight;
        Position = startPosition;
        expanded.IsHitTestVisible = false;
        compact.IsHitTestVisible = false;
        var started = System.Diagnostics.Stopwatch.StartNew();
        _widgetAnimation = new DispatcherTimer { Interval = TimeSpan.FromMilliseconds(16) };
        _widgetAnimation.Tick += (_, _) =>
        {
            var progress = Math.Clamp(started.Elapsed.TotalMilliseconds / 260, 0, 1);
            var eased = 1 - Math.Pow(1 - progress, 3);
            Width = startWidth + (targetWidth - startWidth) * eased;
            Height = startHeight + (targetHeight - startHeight) * eased;
            Position = new PixelPoint(
                (int)Math.Round(startPosition.X + (targetPosition.X - startPosition.X) * eased),
                (int)Math.Round(startPosition.Y + (targetPosition.Y - startPosition.Y) * eased));
            if (collapsed)
            {
                expanded.Opacity = 1 - eased;
            }
            else
            {
                compact.Opacity = 1 - eased;
            }
            if (progress < 1)
            {
                return;
            }
            _widgetAnimation?.Stop();
            _widgetAnimation = null;
            _isWidgetCollapsed = collapsed;
            this.FindControl<Border>("WindowContentSurface")!.Background = collapsed
                ? Brushes.Transparent : new SolidColorBrush(Color.Parse("#020D12"));
            this.FindControl<Border>("WindowContentSurface")!.CornerRadius = new CornerRadius(collapsed ? 0 : 14);
            this.FindControl<Grid>("WindowContentGrid")!.Background = collapsed
                ? Brushes.Transparent : new SolidColorBrush(Color.Parse("#020D12"));
            expanded.IsVisible = !collapsed;
            expanded.Opacity = 1;
            expanded.IsHitTestVisible = true;
            compact.IsVisible = collapsed;
            compact.Opacity = 1;
            compact.IsHitTestVisible = true;
            if (!collapsed)
            {
                MinWidth = DeveloperWidgetWidth;
                this.FindControl<Button>("HideToTrayButton")!.Focus();
            }
            else
            {
                compact.Focus();
            }
        };
        _widgetAnimation.Start();
    }

    private async void StopCurrentSession(object? sender, RoutedEventArgs args)
    {
        if (!await ConfirmSessionExitAsync("Завершить игровую сессию?", "Завершить"))
        {
            return;
        }

        await ViewModel.StopActiveSessionAsync();
    }

    private Task<bool> ConfirmSessionExitAsync(string title, string confirmationText) =>
        ShowConfirmationAsync(title,
            "Активная игровая сессия будет завершена. Неиспользованные минуты текущего пакета сгорят.",
            confirmationText);

    private async void ActivateFirstPortalEntitlement(object? sender, RoutedEventArgs args) =>
        await ViewModel.ActivateFirstPortalEntitlementAsync();

    private async void ToggleTransferPanel(object? sender, RoutedEventArgs args)
    {
        if (!ViewModel.UsesV2Transfer)
        {
            ViewModel.ToggleTransferPanel();
            return;
        }
        if (!ViewModel.CanStartV2Transfer)
            return;

        try
        {
            var targets = await ViewModel.ListV2TransferTargetsAsync();
            if (targets.Count == 0)
            {
                ViewModel.ReportV2TransferProblem("Сейчас нет свободных ПК для переноса.");
                return;
            }

            var places = new ComboBox
            {
                HorizontalAlignment = HorizontalAlignment.Stretch,
                ItemsSource = targets.Select(target => target.Name).ToArray(),
                SelectedIndex = 0,
            };
            var selection = CreateConfirmationDialog(
                "Выберите ПК", "На новом ПК сессия откроется автоматически.", "Далее");
            if (selection.Content is Border { Child: StackPanel panel })
                panel.Children.Insert(panel.Children.Count - 1, places);
            bool confirmed;
            try { confirmed = await selection.ShowDialog<bool>(this); }
            finally { selection.Close(); }
            if (!confirmed || places.SelectedIndex < 0)
                return;

            var target = targets[places.SelectedIndex];
            var quote = await ViewModel.QuoteV2TransferAsync(target.WorkstationId);
            if (quote is null)
                return;
            var conditions = new List<string>();
            if (quote.PerMinutePriceCents is { } rate)
                conditions.Add($"Ставка {rate / 100m:0.##} ₽/мин.");
            if (quote.BurnedPackageName is { } package && quote.BurnedPackageMinutes is { } minutes)
                conditions.Add($"Пакет «{package}» с остатком {minutes} мин сгорит после успешного переноса.");
            if (quote.FallbackGrantMinutes is { } grant)
                conditions.Add($"Стартовое время на новом месте — {grant} мин.");
            conditions.Add("После переноса этот ПК перезапустится.");
            if (await ShowConfirmationAsync($"Пересесть на «{target.Name}»?",
                    string.Join("\n", conditions), "Пересесть"))
            {
                await ViewModel.BeginV2TransferAsync(target.WorkstationId, quote);
            }
        }
        catch (OperationCanceledException) when (ViewModel.LifetimeToken.IsCancellationRequested)
        {
        }
        catch (Exception error) when (error is Grpc.Core.RpcException or InvalidOperationException)
        {
            GameClub.Client.Application.ClientLog.Exception("v2.transfer", error, "select transfer target");
            ViewModel.ReportV2TransferProblem("Перенос недоступен. Обновите список мест и попробуйте снова.");
        }
    }

    private async void CreateTransferOffer(object? sender, RoutedEventArgs args)
    {
        if (!await ConfirmTransferAsync())
        {
            return;
        }

        await ViewModel.CreateTransferOfferAsync();
    }

    private async void ConfirmTransfer(object? sender, RoutedEventArgs args) =>
        await ViewModel.ConfirmTransferAsync();

    private Task<bool> ConfirmTransferAsync() =>
        ShowConfirmationAsync("Пересесть на другой ПК?",
            "После подтверждения войдите в этот же аккаунт на новом ПК. Активная сессия и доступное время перенесутся автоматически. Если зоны несовместимы, активный пакет может быть сожжён по правилам клуба.",
            "Пересесть");

    private void DismissSessionNotification(object? sender, RoutedEventArgs args) =>
        ViewModel.DismissSessionNotification();

    private void OpenAccountHistory(object? sender, RoutedEventArgs args)
    {
        if (_accountHistoryWindow is null)
        {
            _accountHistoryWindow = new AccountHistoryWindow(
                ViewModel,
                _clientHost.WindowAdapter?.UsesTransparentWindow == true)
            {
                Topmost = Topmost,
            };
            _accountHistoryWindow.Closed += (_, _) => _accountHistoryWindow = null;
            _accountHistoryWindow.Show(this);
            return;
        }

        _accountHistoryWindow.Show(this);
        _accountHistoryWindow.Activate();
    }

    private async void ToggleMinuteBonus(object? sender, RoutedEventArgs args)
    {
        if (sender is not ToggleSwitch toggle || toggle.IsChecked == ViewModel.IsMinuteBonusSelected) return;
        try {
            if (toggle.IsChecked == true) await ConfirmMinuteBonusAsync();
            else await ViewModel.SetMinuteBonusAsync(false);
        }
        finally { toggle.SetCurrentValue(ToggleSwitch.IsCheckedProperty, ViewModel.IsMinuteBonusSelected); }
    }

    private async Task ConfirmMinuteBonusAsync()
    {
        var quote = await ViewModel.QuoteMinuteBonusAsync();
        if (quote is null) return;
        static string Money(long cents) => (cents / 100m).ToString("N2", System.Globalization.CultureInfo.GetCultureInfo("ru-RU")) + " ₽";
        if (!quote.BonusAllowed || !quote.CanPay) {
            var reason = quote.PriceCents <= 0
                ? "Нет платного поминутного тарифа для этой сессии."
                : quote.PaymentLimitBps <= 0
                    ? "В условиях этой сессии бонусная оплата выключена."
                    : !quote.BonusAllowed && quote.AvailableBonusCents == 0 && quote.ReservedBonusCents > 0
                        ? $"Зарезервировано для игры: {Money(quote.ReservedBonusCents)}. Сервер пока не разрешает использовать этот резерв в текущей сессии. Дождитесь подтверждения завершения предыдущей игры."
                        : !quote.CanPay
                            ? $"Недостаточно средств для денежной части минуты: {Money(quote.MoneyCents)}."
                            : "Нет доступных бонусов, есть денежный долг или программа отключена для этой сессии.";
            await ShowConfirmationAsync("Бонусная оплата недоступна", reason, "Понятно");
            return;
        }
        var updating = ViewModel.IsMinuteBonusSelected;
        if (await ShowConfirmationAsync(updating ? "Обновить бонусный резерв?" : "Включить бонусную поминутку?",
            $"За одну минуту: {Money(quote.PriceCents)}\nБонусами: {Money(quote.BonusCents)}\nС депозита: {Money(quote.MoneyCents)}\nНачисление: {Money(quote.EarnedBonusCents)}\n\nСервер зарезервирует доступные бонусы. Пакеты и бесплатные минуты расходуются первыми. Выбор действует до отключения или завершения сессии.", updating ? "Обновить" : "Включить"))
            await ViewModel.SetMinuteBonusAsync(true);
    }

    private async void PurchaseTariff(object? sender, RoutedEventArgs args)
    {
        if (sender is not Button { Tag: string tariffId })
        {
            return;
        }

        var tariff = ViewModel.FindPortalTariff(tariffId);
        if (tariff is not null && ViewModel.CanQuoteBonusPackage)
        {
            var quote = await ViewModel.QuotePortalTariffAsync(tariffId, false);
            if (quote is null) return;
            var dialog = new BonusPackagePurchaseDialog(tariff.Name, tariff.DurationSummary, quote,
                useBonus => ViewModel.QuotePortalTariffAsync(tariffId, useBonus)) { Topmost = Topmost };
            BonusPackagePurchaseDecision? decision;
            try { decision = await dialog.ShowDialog<BonusPackagePurchaseDecision?>(this); }
            finally { dialog.Close(); }
            if (decision is null) return;
            var confirmation = decision.UseBonus ? new BonusPurchaseConfirmation(decision.Quote.PriceCents,
                decision.Quote.BonusCents, decision.Quote.MoneyCents, decision.Quote.EarnedBonusCents) : null;
            await ViewModel.PurchasePortalTariffAsync(tariffId, bonusConfirmation: confirmation);
            return;
        }
        if (tariff is null || !await ConfirmTariffPurchaseAsync(tariff.Name, tariff.DurationSummary, tariff.PriceSummary))
        {
            return;
        }

        await ViewModel.PurchasePortalTariffAsync(tariffId);
    }

    private Task<bool> ConfirmTariffPurchaseAsync(string name, string duration, string price) =>
        ShowConfirmationAsync($"Купить «{name}»?",
            $"{duration} · {price}. Сумма будет списана с баланса.",
            "Купить");

    private async Task<bool> ShowConfirmationAsync(string title, string message, string confirmationText)
    {
        var dialog = CreateConfirmationDialog(title, message, confirmationText);
        try
        {
            return await dialog.ShowDialog<bool>(this);
        }
        finally
        {
            // Hiding the owner cancels Avalonia's modal task without closing its native window.
            dialog.Close();
        }
    }

    private Window CreateConfirmationDialog(string title, string message, string confirmationText)
    {
        var dialog = new Window
        {
            Title = title,
            Width = 390,
            SizeToContent = SizeToContent.Height,
            CanResize = false,
            SystemDecorations = SystemDecorations.None,
            WindowStartupLocation = WindowStartupLocation.CenterOwner,
            Topmost = Topmost,
            Background = new SolidColorBrush(Color.Parse("#020D12")),
        };
        var cancel = new Button
        {
            Content = "Отмена", MinWidth = 110,
            HorizontalContentAlignment = HorizontalAlignment.Center,
            VerticalContentAlignment = VerticalAlignment.Center,
            Classes = { "widget-secondary" },
        };
        var confirm = new Button
        {
            Content = confirmationText, MinWidth = 110,
            HorizontalContentAlignment = HorizontalAlignment.Center,
            VerticalContentAlignment = VerticalAlignment.Center,
            Classes = { "widget-primary" },
        };
        cancel.Click += (_, _) => dialog.Close(false);
        confirm.Click += (_, _) => dialog.Close(true);
        dialog.KeyDown += (_, args) =>
        {
            if (args.Key == Key.Escape)
            {
                dialog.Close(false);
                args.Handled = true;
            }
        };
        dialog.Opened += (_, _) => cancel.Focus();
        dialog.Content = new Border
        {
            Background = new LinearGradientBrush
            {
                StartPoint = new RelativePoint(0, 0, RelativeUnit.Relative),
                EndPoint = new RelativePoint(1, 1, RelativeUnit.Relative),
                GradientStops =
                {
                    new GradientStop(Color.Parse("#020D12"), 0),
                    new GradientStop(Color.Parse("#061E2A"), 1),
                },
            },
            BorderBrush = new SolidColorBrush(Color.Parse("#246176")),
            BorderThickness = new Thickness(1),
            CornerRadius = new CornerRadius(14),
            Padding = new Thickness(16),
            Child = new StackPanel
            {
                Spacing = 12,
                Children =
                {
                    new TextBlock
                    {
                        Text = title, FontSize = 17, FontWeight = FontWeight.SemiBold,
                        TextWrapping = TextWrapping.Wrap,
                        Foreground = new SolidColorBrush(Color.Parse("#EDF5EF")),
                    },
                    new TextBlock
                    {
                        Text = message, FontSize = 12, TextWrapping = TextWrapping.Wrap,
                        Foreground = new SolidColorBrush(Color.Parse("#A6C0C8")),
                    },
                    new StackPanel
                    {
                        Orientation = Orientation.Horizontal,
                        HorizontalAlignment = HorizontalAlignment.Right,
                        Spacing = 8,
                        Children = { cancel, confirm },
                    },
                },
            },
        };
        return dialog;
    }

    private void ClearTextBox(string name)
    {
        if (this.FindControl<TextBox>(name) is { } textBox)
        {
            textBox.Text = string.Empty;
        }
    }

    private void ApplyHostWindowMode(bool force = false)
    {
        var mode = ViewModel.IsMaintenanceMode
            ? ClientWindowMode.Maintenance
            : ViewModel.IsAccessLocked
                ? ClientWindowMode.Locked
                : ClientWindowMode.User;
        if (!force && mode == ClientWindowMode.User && _appliedWindowMode == mode)
        {
            return;
        }

        _appliedWindowMode = mode;
        _widgetAnimation?.Stop();
        _widgetAnimation = null;
        _isWidgetCollapsed = false;
        MinWidth = DeveloperWidgetWidth;
        this.FindControl<Border>("WindowContentSurface")!.Background = new SolidColorBrush(Color.Parse("#020D12"));
        this.FindControl<Grid>("WindowContentGrid")!.Background = new SolidColorBrush(Color.Parse("#020D12"));
        var expanded = this.FindControl<Grid>("ExpandedWidgetContainer")!;
        expanded.IsVisible = true;
        expanded.Opacity = 1;
        expanded.IsHitTestVisible = true;
        var compact = this.FindControl<Button>("CompactWidgetButton")!;
        compact.IsVisible = false;
        compact.Opacity = 1;
        compact.IsHitTestVisible = true;
        this.FindControl<Border>("WindowContentSurface")!.CornerRadius = new CornerRadius(mode == ClientWindowMode.User ? 14 : 0);
        if (_clientHost.WindowAdapter is not null)
        {
            _clientHost.WindowAdapter.ApplyWindowMode(mode);
            return;
        }

        SystemDecorations = SystemDecorations.None;
        CanResize = false;
        Topmost = mode == ClientWindowMode.Locked;
        WindowState = WindowState.Normal;
        var useAccessGateSize = mode != ClientWindowMode.User;
        Width = useAccessGateSize ? DeveloperAccessGateWidth : DeveloperWidgetWidth;
        var widgetHeight = ViewModel.IsGuestWidgetVisible ? 700 : DeveloperWidgetHeight;
        var screen = Screens.ScreenFromWindow(this) ?? Screens.Primary;
        var availableHeight = screen is null
            ? widgetHeight
            : screen.WorkingArea.Height / screen.Scaling - 36;
        MinHeight = useAccessGateSize ? 520 : Math.Min(520, Math.Max(0, availableHeight));
        Height = useAccessGateSize ? DeveloperAccessGateHeight : Math.Clamp(availableHeight, MinHeight, widgetHeight);
        if (screen is not null)
        {
            Position = new PixelPoint(
                useAccessGateSize
                    ? screen.WorkingArea.X + Math.Max(0, (screen.WorkingArea.Width - (int)Math.Ceiling(Width * screen.Scaling)) / 2)
                    : screen.WorkingArea.Right - (int)Math.Ceiling(Width * screen.Scaling) - 18,
                screen.WorkingArea.Y + Math.Max(0, (screen.WorkingArea.Height - (int)Math.Ceiling(Height * screen.Scaling)) / 2));
        }
    }

    private static string FormatRussianPhone(string value)
    {
        var digits = new string(value.Where(char.IsDigit).ToArray());
        if (digits.StartsWith('7') || digits.StartsWith('8'))
        {
            digits = digits[1..];
        }
        if (digits.Length > 10)
        {
            digits = digits[..10];
        }
        if (digits.Length == 0)
        {
            return "+7 (";
        }

        var result = $"+7 ({digits[0]}";
        if (digits.Length > 1)
        {
            result += digits[1..Math.Min(3, digits.Length)];
        }
        if (digits.Length >= 3)
        {
            result += ")";
        }
        if (digits.Length > 3)
        {
            result += $" {digits[3..Math.Min(6, digits.Length)]}";
        }
        if (digits.Length > 6)
        {
            result += $"-{digits[6..Math.Min(8, digits.Length)]}";
        }
        if (digits.Length > 8)
        {
            result += $"-{digits[8..Math.Min(10, digits.Length)]}";
        }
        return result;
    }
}
