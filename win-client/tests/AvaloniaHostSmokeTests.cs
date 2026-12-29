using System.Reflection;
using Avalonia;
using Avalonia.Controls;
using Avalonia.Headless;
using Avalonia.Input;
using Avalonia.Layout;
using Avalonia.Media;
using Avalonia.Styling;
using Avalonia.Threading;
using Avalonia.VisualTree;
using GameClub.Client.Application;
using GameClub.Client.Application.Ports;
using GameClub.Client.Avalonia;
using GameClub.Client.Domain;
using GameClub.Client.Presentation;
using Xunit;

namespace GameClub.Client.Tests;

[Collection(nameof(HeadlessUi))]
public sealed class AvaloniaHostSmokeTests(HeadlessUi ui)
{
    [Fact]
    public Task WidgetShowsExactAvailablePendingAndReservedBonuses() => ui.Run(() =>
    {
        var vm = (MainViewModel)new MainWindow().DataContext!;
        var profile = new GameClub.Client.Domain.ClientPortalSnapshot(
            "client", "Игрок", "79990000000", 10000, 12, 0, [], [], [], [], [], [], [],
            BonusWallet: new(1234, 1100, 134, 5));
        typeof(MainViewModel).GetMethod("SetPortalSnapshot", System.Reflection.BindingFlags.Instance | System.Reflection.BindingFlags.NonPublic)!
            .Invoke(vm, [profile]);
        Assert.Contains("Доступно бонусов: 11,00 ₽", vm.PortalBonusSummary);
        Assert.Contains("Ожидает начисления: 0,05 ₽", vm.PortalBonusSummary);
        Assert.Contains("Резерв для игры: 1,34 ₽", vm.PortalBonusSummary);
        Assert.DoesNotContain("Бонусы: 12", vm.PortalBalanceSummary);
    });

    [Fact]
    public Task BonusPurchaseDialogStartsUncheckedAndWaitsForServerQuote() => ui.Run(() =>
    {
        var initial = new GameClub.Client.Domain.BonusGameQuote(100, 0, 100, 5, 500, 10000, 100, 0, true, true);
        var pending = new TaskCompletionSource<GameClub.Client.Domain.BonusGameQuote?>();
        var dialog = new BonusPackagePurchaseDialog("Пакет", "1 час", initial, _ => pending.Task);
        var content = (StackPanel)((Border)dialog.Content!).Child!;
        var toggle = (ToggleSwitch)content.Children[2];
        var amounts = (TextBlock)content.Children[3];
        var actions = (StackPanel)content.Children[5];
        var confirm = (Button)actions.Children[1];
        Assert.False(toggle.IsChecked);
        Assert.Contains("С депозита", amounts.Text);
        Assert.True(confirm.IsEnabled);
        toggle.IsChecked = true;
        Assert.False(confirm.IsEnabled);
        Assert.Equal("", amounts.Text);
        pending.SetResult(initial with { BonusCents = 100, MoneyCents = 0, EarnedBonusCents = 0 });
        Dispatcher.UIThread.RunJobs();
        Assert.True(confirm.IsEnabled);
        Assert.Contains("Бонусами", amounts.Text);
        dialog.Close();
    });

    [Fact]
    public Task FreeMinuteRateShowsUnlimitedTimeInWidget() => ui.Run(() =>
    {
        var vm = (MainViewModel)new MainWindow().DataContext!;
        var flags = System.Reflection.BindingFlags.Instance | System.Reflection.BindingFlags.NonPublic;
        var ledger = GameClub.Client.Domain.V2LocalSessionLedger.Create(1, Guid.NewGuid(), Guid.NewGuid(),
            "device-01", null, 0, 0, 0, [],
            [new("rate", "Admin", null, 0, 0, 0, false, IsPerMinute: true)]);
        typeof(MainViewModel).GetMethod("OpenV2Session", flags)!.Invoke(vm, [ledger, "Тест"]);
        Assert.Equal("∞", vm.WidgetTimerSummary);
        Assert.Equal("Бесплатно", vm.ActiveTimeSummary);
    });

    [Fact]
    public Task MainWindowCanBeCreatedOnTheHeadlessPlatform() => ui.Run(() =>
    {
        var app = new App();
        app.Initialize();

        var window = new MainWindow();

        Assert.Equal(ThemeVariant.Dark, app.RequestedThemeVariant);
        Assert.Equal("HubShell, Linux developer host", window.Title);
        Assert.IsType<MainViewModel>(window.DataContext);
        Assert.True(((MainViewModel)window.DataContext!).IsAccessGateVisible);
        Assert.Equal(390, window.MinWidth);
    });

    [Fact]
    public Task EnterInLoginPasswordUsesTheEnabledLoginButton() => ui.Run(() =>
    {
        var host = new CountingHost((MainViewModel)new MainWindow().DataContext!);
        var window = new MainWindow(host);
        window.Show();
        try
        {
            var identifier = window.FindControl<TextBox>("PortalIdentifierBox")!;
            var password = window.FindControl<TextBox>("PortalPasswordBox")!;
            var login = window.FindControl<Button>("PortalLoginButton")!;
            var clicks = 0;
            login.Click += (_, _) => clicks++;

            identifier.Text = "player";
            password.Text = "123";
            Dispatcher.UIThread.RunJobs();
            Assert.True(password.Focus());
            window.KeyPressQwerty(PhysicalKey.Enter, RawInputModifiers.None);
            Assert.Equal(0, clicks);

            password.Text = "1234";
            Dispatcher.UIThread.RunJobs();
            window.KeyPressQwerty(PhysicalKey.Enter, RawInputModifiers.None);
            Assert.Equal(1, clicks);

            host.ViewModel.ShowPortalRegistration();
            Dispatcher.UIThread.RunJobs();
            Assert.True(window.FindControl<TextBox>("PortalRegistrationPasswordBox")!.Focus());
            window.KeyPressQwerty(PhysicalKey.Enter, RawInputModifiers.None);
            Assert.Equal(1, clicks);
        }
        finally
        {
            window.Hide();
        }
    });

    [Fact]
    public Task MainWindowContainsAllServerBackedPortalAndMaintenanceSurfaces() => ui.Run(() =>
    {
        var app = new App();
        app.Initialize();
        var window = new MainWindow();

        Assert.NotNull(window.FindControl<TextBox>("PortalIdentifierBox"));
        Assert.NotNull(window.FindControl<TextBox>("PortalPasswordBox"));
        Assert.NotNull(window.FindControl<TextBox>("PortalPhoneBox"));
        var login = window.FindControl<Button>("PortalLoginButton");
        var registration = window.FindControl<Button>("OpenPortalRegistrationButton");
        var feedback = window.FindControl<Border>("AccessFeedbackPanel");
        Assert.NotNull(login);
        Assert.NotNull(registration);
        Assert.NotNull(feedback);
        Assert.Contains("access-primary", login.Classes);
        Assert.Contains("access-secondary", registration.Classes);
        Assert.False(feedback.IsVisible);
        Assert.NotNull(window.FindControl<Border>("UpcomingBookingPanel"));
        Assert.NotNull(window.FindControl<ItemsControl>("PortalTariffList"));
        Assert.False(window.FindControl<ToggleSwitch>("MinuteBonusToggle")!.IsChecked);
        Assert.False(window.FindControl<Border>("MinuteBonusPanel")!.IsVisible);
        Assert.NotNull(window.FindControl<ItemsControl>("PortalEntitlementQueueList"));
        Assert.NotNull(window.FindControl<Border>("TransferPanel"));
        Assert.NotNull(window.FindControl<Button>("OpenAccountHistoryButton"));
        Assert.NotNull(window.FindControl<Border>("PortalWidgetSurface"));
        Assert.NotNull(window.FindControl<Border>("WidgetNotificationPanel"));
        Assert.NotNull(window.FindControl<Grid>("WidgetFooterActions"));
        Assert.Equal(1, Grid.GetColumn(window.FindControl<Button>("OpenAccountHistoryButton")!));
        Assert.Equal(0, Grid.GetColumn(window.FindControl<Button>("ToggleTransferButton")!));
        Assert.NotNull(window.FindControl<Button>("ToggleTransferButton"));
        Assert.False(window.FindControl<Button>("GuestTransferButton")!.IsEnabled);
        Assert.NotNull(window.FindControl<Button>("ActivatePortalEntitlementButton"));
        Assert.Null(window.FindControl<Expander>("PortalHistory"));
        Assert.NotNull(window.FindControl<Border>("WindowContentSurface"));
        Assert.NotNull(window.FindControl<Button>("PortalLogoutButton"));
        Assert.NotNull(window.FindControl<Button>("StopActiveSessionButton"));
        Assert.NotNull(window.FindControl<Button>("OpenDesktopButton"));
        Assert.True(window.FindControl<Button>("HideToTrayButton")!.IsVisible);
        Assert.False(window.FindControl<Button>("CompactWidgetButton")!.IsVisible);
        Assert.False(window.FindControl<Button>("OpenDesktopButton")!.IsVisible);
        Assert.False(window.FindControl<Button>("CheckUpdatesButton")!.IsVisible);
        var postLoginPanel = window.FindControl<Border>("PostLoginNotificationPanel");
        Assert.NotNull(postLoginPanel);
        Assert.NotNull(window.FindControl<Image>("PostLoginNotificationQr"));
        Assert.False(postLoginPanel.IsVisible);
    });

    [Theory]
    [InlineData(false)]
    [InlineData(true)]
    public Task TransferControlIsDisabledWhileAccessGateShowsWaiting(bool guest) => ui.Run(() =>
    {
        var window = new MainWindow();
        var vm = (MainViewModel)window.DataContext!;
        var flags = System.Reflection.BindingFlags.Instance | System.Reflection.BindingFlags.NonPublic;
        var ledger = GameClub.Client.Domain.V2LocalSessionLedger.Create(1, Guid.NewGuid(), Guid.NewGuid(),
            "device-01", null, 0, 0, 5, [], []);
        if (guest)
            ledger = ledger with { ClientId = Guid.Empty, GuestPaymentId = Guid.NewGuid(), GuestName = "Гость" };
        vm.ApplyHeartbeatConnectionState(GameClub.Client.Domain.ClientConnectionState.Online);
        typeof(MainViewModel).GetMethod("OpenV2Session", flags)!.Invoke(vm, [ledger, "Сессия открыта"]);

        var transfer = window.FindControl<Button>(guest ? "GuestTransferButton" : "ToggleTransferButton")!;
        var wait = window.FindControl<StackPanel>("TransferWaitPanel")!;
        Assert.True(transfer.IsEnabled);
        Assert.False(wait.IsVisible);

        typeof(MainViewModel).GetMethod("ShowTransferWait", flags)!.Invoke(vm, null);
        Dispatcher.UIThread.RunJobs();

        Assert.False(transfer.IsEnabled);
        Assert.True(vm.IsAccessLocked);
        Assert.True(wait.IsVisible);
        Assert.True(wait.Children.OfType<ProgressBar>().Single().IsIndeterminate);
    });

    [Fact]
    public Task KeyboardLayoutLabelShowsOnlyDefinedLayout() => ui.Run(() =>
    {
        var window = new MainWindow();
        var label = window.FindControl<TextBlock>("KeyboardLayoutLabel")!;

        Assert.False(label.IsVisible);
        window.SetAccessGateKeyboardLayout("RU");
        Assert.True(label.IsVisible);
        Assert.Equal("RU", label.Text);
        window.SetAccessGateKeyboardLayout("");
        Assert.False(label.IsVisible);
    });

    [Fact]
    public Task NeonAccessGateLoadsItsBundledBackground() => ui.Run(() =>
    {
        var window = new MainWindow();
        Assert.NotNull(window.FindControl<Image>("AccessGateBackground")!.Source);
        Assert.NotNull(window.FindControl<Border>("AccessLoginCard"));
    });

    [Fact]
    public Task RegistrationUsesTheNeonFormAndKeepsTheReturnToLoginRoute() => ui.Run(() =>
    {
        var window = new MainWindow();
        var viewModel = (MainViewModel)window.DataContext!;
        viewModel.ShowPortalRegistration();
        Assert.True(viewModel.IsPortalRegistrationVisible);
        Assert.False(viewModel.IsUserLoginVisible);
        foreach (var name in new[] { "PortalNicknameBox", "PortalPhoneBox", "PortalRegistrationPasswordBox" })
            Assert.Contains("neon-input", window.FindControl<TextBox>(name)!.Classes);
        Assert.Equal(HorizontalAlignment.Stretch, window.FindControl<Button>("PortalRegisterButton")!.HorizontalAlignment);
        Assert.NotNull(window.FindControl<Button>("BackToPortalLoginButton"));
        viewModel.CancelPortalRegistration();
        Assert.True(viewModel.IsUserLoginVisible);
    });

    [Fact]
    public Task AccountHistoryIsASeparateBorderlessClientWindowWithCloseControl() => ui.Run(() =>
    {
        var app = new App();
        app.Initialize();
        var window = new MainWindow();
        var history = new AccountHistoryWindow((MainViewModel)window.DataContext!, useTransparentWindow: false);

        Assert.Equal(SystemDecorations.None, history.SystemDecorations);
        Assert.False(history.CanResize);
        Assert.Equal(SizeToContent.Height, history.SizeToContent);
        Assert.Equal(650, history.MaxHeight);
        var closeButton = history.FindControl<Button>("CloseAccountHistoryButton");
        Assert.NotNull(closeButton);
        Assert.Equal(HorizontalAlignment.Center, closeButton.HorizontalContentAlignment);
        Assert.Equal(VerticalAlignment.Center, closeButton.VerticalContentAlignment);
        Assert.NotNull(history.FindControl<ItemsControl>("AccountBalanceHistory"));
        Assert.NotNull(history.FindControl<ItemsControl>("AccountPurchaseHistory"));
        Assert.Null(history.FindControl<ItemsControl>("AccountChargeHistory"));
        Assert.NotNull(history.FindControl<ItemsControl>("AccountSessionHistory"));
    });

    [Fact]
    public Task ConfirmationFitsItsContentAndKeepsBothActionsAndWarning() => ui.Run(() =>
    {
        var window = new MainWindow();
        var method = typeof(MainWindow).GetMethod("CreateConfirmationDialog",
            System.Reflection.BindingFlags.Instance | System.Reflection.BindingFlags.NonPublic)!;
        var dialog = (Window)method.Invoke(window,
            ["Завершить игровую сессию?", "Неиспользованные минуты текущего пакета сгорят.", "Завершить"])!;
        Assert.Equal(SizeToContent.Height, dialog.SizeToContent);
        Assert.Equal(SystemDecorations.None, dialog.SystemDecorations);
        var content = (StackPanel)((Border)dialog.Content!).Child!;
        Assert.Contains("сгорят", ((TextBlock)content.Children[1]).Text);
        var actions = (StackPanel)content.Children[2];
        Assert.Equal("Отмена", ((Button)actions.Children[0]).Content);
        Assert.Contains("widget-secondary", ((Button)actions.Children[0]).Classes);
        Assert.Equal("Завершить", ((Button)actions.Children[1]).Content);
        Assert.Contains("widget-primary", ((Button)actions.Children[1]).Classes);
    });

    [Theory]
    [InlineData(false)]
    [InlineData(true)]
    public Task WidgetCollapsesAndRestoresWithoutEndingSessionAndLockRestoresGate(bool guest) => ui.Run(() =>
    {
        var window = new MainWindow();
        var vm = (MainViewModel)window.DataContext!;
        var flags = System.Reflection.BindingFlags.Instance | System.Reflection.BindingFlags.NonPublic;
        var ledger = GameClub.Client.Domain.V2LocalSessionLedger.Create(1, Guid.NewGuid(), Guid.NewGuid(),
            "device-01", null, 0, 0, 147, [], [], guestPaymentId: guest ? Guid.NewGuid() : null);
        var profile = new GameClub.Client.Domain.ClientPortalSnapshot(
            "client", "Игрок", "79990000000", 0, 0, 0, [], [], [], [], [], [], []);
        typeof(MainViewModel).GetMethod("SetPortalSnapshot", flags)!.Invoke(vm, [profile]);
        typeof(MainViewModel).GetMethod("OpenV2Session", flags)!.Invoke(vm, [ledger, "Тест"]);
        Dispatcher.UIThread.RunJobs();
        Assert.True(vm.IsWidgetContentVisible);
        Assert.False(window.Topmost);
        Assert.Equal("02:27", vm.WidgetTimerSummary);
        var animate = typeof(MainWindow).GetMethod("AnimateWidget", flags)!;
        animate.Invoke(window, [true]);
        PumpAnimation();
        Assert.Equal(68, window.Width);
        Assert.Equal(280, window.Height);
        Assert.True(window.FindControl<Button>("CompactWidgetButton")!.IsVisible);
        Assert.False(window.FindControl<Grid>("ExpandedWidgetContainer")!.IsVisible);
        Assert.True(vm.IsActiveSessionVisible);

        // The updater republishes access state when it polls the release policy.
        vm.ApplyDeploymentBlock(false);
        Dispatcher.UIThread.RunJobs();
        Assert.Equal(68, window.Width);
        Assert.True(window.FindControl<Button>("CompactWidgetButton")!.IsVisible);

        animate.Invoke(window, [false]);
        PumpAnimation();
        Assert.Equal(390, window.Width);
        Assert.True(window.FindControl<Grid>("ExpandedWidgetContainer")!.IsVisible);
        Assert.False(window.FindControl<Button>("CompactWidgetButton")!.IsVisible);
        animate.Invoke(window, [true]);
        vm.ShowManagerLogin();
        Dispatcher.UIThread.RunJobs();
        Assert.True(vm.IsAccessLocked);
        Assert.True(window.Topmost);
        Assert.False(window.FindControl<Button>("CompactWidgetButton")!.IsVisible);
        Assert.Equal(1120, window.Width);
    });

    private static void PumpAnimation()
    {
        using var cancellation = new CancellationTokenSource(TimeSpan.FromMilliseconds(350));
        Dispatcher.UIThread.MainLoop(cancellation.Token);
    }

    [Fact]
    public Task ShowingTheSameWindowAgainDoesNotRestartItsHostOrResetItsGeometry() => ui.Run(() =>
    {
        var vm = (MainViewModel)new MainWindow().DataContext!;
        var host = new CountingHost(vm);
        var window = new MainWindow(host);
        var opened = typeof(MainWindow).GetMethod("MainWindowOpened",
            System.Reflection.BindingFlags.Instance | System.Reflection.BindingFlags.NonPublic)!;
        opened.Invoke(window, [null, EventArgs.Empty]);
        window.MinWidth = 68;
        window.MinHeight = 0;
        window.Width = 68;
        window.Height = 280;
        opened.Invoke(window, [null, EventArgs.Empty]);
        Assert.Equal(1, host.Starts);
        Assert.Equal(68, window.Width);
        Assert.Equal(280, window.Height);
    });

    [Fact]
    public Task HidingTheClientCancelsPendingConfirmationAndReleasesItsWindow() => ui.Run(async () =>
    {
        var host = new CountingHost((MainViewModel)new MainWindow().DataContext!);
        var window = new MainWindow(host);
        window.Show();
        var flags = System.Reflection.BindingFlags.Instance | System.Reflection.BindingFlags.NonPublic;
        var pending = (Task<bool>)typeof(MainWindow).GetMethod("ShowConfirmationAsync", flags)!
            .Invoke(window, ["Подтвердите покупку", "Сумма будет списана с баланса.", "Купить"])!;
        Assert.False(pending.IsCompleted);
        var dialog = Assert.Single(window.OwnedWindows);
        var closed = false;
        dialog.Closed += (_, _) => closed = true;
        window.Hide();
        Dispatcher.UIThread.RunJobs();
        Assert.False(await pending.WaitAsync(TimeSpan.FromSeconds(10)));
        Assert.True(closed);
        typeof(Window).GetMethod("CloseCore", flags)!.Invoke(window, [WindowCloseReason.OSShutdown, true, true]);
    });

    [Fact]
    /// <summary>
    /// Проверяет, что строка каталога тарифов показывает длительность
    /// в часах, а не исходное число минут.
    /// </summary>
    public Task TariffCatalogRowShowsDurationInHours() => ui.Run(async () =>
    {
        var viewModel = CreateUnlockedViewModel();
        var window = new MainWindow(new CountingHost(viewModel));
        window.Show();
        try
        {
            SetPortalSnapshot(viewModel, PortalSnapshotWithTwoHourTariff());
            Dispatcher.UIThread.RunJobs();
            window.UpdateLayout();

            var tariffList = window.FindControl<ItemsControl>("PortalTariffList")!;
            Assert.True(tariffList.IsEffectivelyVisible);
            var texts = tariffList.GetVisualDescendants().OfType<TextBlock>()
                .Where(text => text.IsEffectivelyVisible)
                .Select(text => text.Text)
                .ToArray();
            Assert.Contains("2 ч", texts);
            Assert.DoesNotContain("120 мин", texts);
        }
        finally
        {
            await CloseWindowAsync(window, viewModel);
        }
    });

    [Fact]
    /// <summary>
    /// Проверяет, что подтверждение покупки тарифа показывает ту же длительность
    /// в часах, что и строка каталога, и отмена закрывает диалог без покупки.
    /// </summary>
    public Task TariffPurchaseConfirmationUsesSameHourDurationFormat() => ui.Run(async () =>
    {
        var viewModel = CreateUnlockedViewModel();
        var window = new MainWindow(new CountingHost(viewModel));
        window.Show();
        try
        {
            SetPortalSnapshot(viewModel, PortalSnapshotWithTwoHourTariff());
            Dispatcher.UIThread.RunJobs();
            window.UpdateLayout();

            var tariffList = window.FindControl<ItemsControl>("PortalTariffList")!;
            var buy = Assert.Single(tariffList.GetVisualDescendants().OfType<Button>(),
                button => button.IsEffectivelyVisible && Equals(button.Content, "Купить"));
            Assert.Equal("tariff-120", buy.Tag);
            buy.RaiseEvent(new(Button.ClickEvent));
            Dispatcher.UIThread.RunJobs();

            var dialog = Assert.Single(window.OwnedWindows);
            var content = (StackPanel)((Border)dialog.Content!).Child!;
            var message = ((TextBlock)content.Children[1]).Text;
            Assert.StartsWith("2 ч · ", message);
            Assert.DoesNotContain("120 мин", message);

            var actions = (StackPanel)content.Children[2];
            var cancel = (Button)actions.Children[0];
            cancel.RaiseEvent(new(Button.ClickEvent));
            Dispatcher.UIThread.RunJobs();
            Assert.Empty(window.OwnedWindows);
        }
        finally
        {
            await CloseWindowAsync(window, viewModel);
        }
    });

    private static MainViewModel CreateUnlockedViewModel()
    {
        var backend = DispatchProxy.Create<IBackendClient, UnconfiguredBackendProxy>();
        var viewModel = new MainViewModel(
            new ClientSessionCoordinator(backend),
            new AcceptingCredentials(),
            deviceId: "device-01");
        viewModel.UserAccessCode = "4826";
        Assert.True(viewModel.TryUnlockUser());
        return viewModel;
    }

    private static void SetPortalSnapshot(MainViewModel viewModel, ClientPortalSnapshot snapshot) =>
        typeof(MainViewModel).GetMethod("SetPortalSnapshot",
            BindingFlags.Instance | BindingFlags.NonPublic)!.Invoke(viewModel, [snapshot]);

    private static ClientPortalSnapshot PortalSnapshotWithTwoHourTariff() =>
        new("client-1", "Игрок", "79990000000", 10000, 12, 0, [], [], [], [], [],
            [new ClientPortalTariff("tariff-120", "Два часа", null, 120, 5000, false,
                null, null, null, null, null, "all")],
            []);

    private static async Task CloseWindowAsync(Window window, MainViewModel viewModel)
    {
        viewModel.LockClient();
        viewModel.ApplyDeploymentBlock(true);
        viewModel.AuthorizeUpdateShutdown();
        Dispatcher.UIThread.RunJobs();
        window.Close();
        await viewModel.DisposeAsync();
    }

    private sealed class CountingHost(MainViewModel viewModel) : GameClub.Client.Avalonia.Hosting.IClientHost
    {
        public int Starts { get; private set; }
        public MainViewModel ViewModel => viewModel;
        public string WindowTitle => "Test";
        public string HostDisclaimer => "";
        public GameClub.Client.Avalonia.Hosting.IClientWindowAdapter? WindowAdapter => null;
        public Task StartAsync() { Starts++; return Task.CompletedTask; }
        public ValueTask DisposeAsync() => ValueTask.CompletedTask;
    }

    private class UnconfiguredBackendProxy : DispatchProxy
    {
        protected override object? Invoke(MethodInfo? targetMethod, object?[]? args)
        {
            if (targetMethod?.Name == nameof(IClientPortalGateway.Logout))
            {
                return null;
            }
            if (targetMethod?.ReturnType == typeof(ValueTask))
            {
                return ValueTask.CompletedTask;
            }
            throw new NotSupportedException($"Unexpected backend call: {targetMethod?.Name}");
        }
    }

    private sealed class AcceptingCredentials : IAccessCredentialVerifier
    {
        public bool IsUserAccessConfigured => true;
        public bool IsManagerAccessConfigured => true;
        public bool VerifyUserAccess(string accessCode) => accessCode == "4826";
        public bool VerifyManagerPassword(string password) => false;
        public void UpdateManagerPasswordVerifier(string verifier) { }
    }

    [Theory]
    [InlineData(WindowCloseReason.WindowClosing, true)]
    [InlineData(WindowCloseReason.ApplicationShutdown, true)]
    [InlineData(WindowCloseReason.OSShutdown, false)]
    public Task OrdinaryClosingIsCancelledButWindowsShutdownIsAllowed(WindowCloseReason reason, bool cancelled) => ui.Run(() =>
    {
        var window = new MainWindow();
        var args = (WindowClosingEventArgs)Activator.CreateInstance(typeof(WindowClosingEventArgs),
            System.Reflection.BindingFlags.Instance | System.Reflection.BindingFlags.NonPublic,
            binder: null, args: [reason, false], culture: null)!;
        typeof(MainWindow).GetMethod("OnClosing", System.Reflection.BindingFlags.Instance | System.Reflection.BindingFlags.NonPublic)!
            .Invoke(window, [args]);
        Assert.Equal(cancelled, args.Cancel);
    });

    [Fact]
    public Task WorkstationThemeChangesTheSharedAvaloniaAccentResource() => ui.Run(() =>
    {
        var app = new App();
        app.Initialize();
        app.ApplyWorkstationTheme("vip");

        var accent = Assert.IsType<SolidColorBrush>(app.Resources["AccentBrush"]);
        Assert.Equal(Color.Parse("#C49BFF"), accent.Color);
    });
}
