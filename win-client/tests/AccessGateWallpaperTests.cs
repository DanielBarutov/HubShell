using System.Reflection;
using System.Security.Cryptography;
using Avalonia;
using Avalonia.Animation;
using Avalonia.Controls;
using Avalonia.Controls.Documents;
using Avalonia.Controls.Presenters;
using Avalonia.Headless;
using Avalonia.Input;
using Avalonia.Media;
using Avalonia.Media.Imaging;
using Avalonia.Threading;
using Avalonia.VisualTree;
using GameClub.Client.Application;
using GameClub.Client.Application.Ports;
using GameClub.Client.Avalonia;
using GameClub.Client.Avalonia.Development;
using GameClub.Client.Avalonia.Hosting;
using GameClub.Client.Domain;
using GameClub.Client.Presentation;
using GameClub.Client.Windows;
using SkiaSharp;
using Xunit;
using Ellipse = Avalonia.Controls.Shapes.Ellipse;
using Icon = Avalonia.Controls.Shapes.Path;

// Windows API не вызывается: нативный рабочий стол заменён тестовой заглушкой.
#pragma warning disable CA1416

namespace GameClub.Client.Tests;

[CollectionDefinition(nameof(AccessGateWallpaperTests), DisableParallelization = true)]
public sealed class AccessGateWallpaperCollection;

[Collection(nameof(AccessGateWallpaperTests))]
public sealed class AccessGateWallpaperTests
{
    private const string Device = "device-01";
    private const string ManagerPassword = "test-manager-password";
    private static readonly DateTimeOffset TestTime = new(2026, 12, 14, 12, 0, 0, TimeSpan.Zero);
    private static readonly byte[] ZoneImage = Convert.FromBase64String(
        "iVBORw0KGgoAAAANSUhEUgAAAAMAAAACCAIAAAASFvFNAAAAEElEQVR4nGP4z/AfghjgLAB3nAv1nNJ9pAAAAABJRU5ErkJggg==");
    private static readonly Guid TestId = Guid.Parse("00000000-0000-0000-0000-000000000001");

    [Theory]
    [InlineData("standard", "#B6F35A", "#75993E")]
    [InlineData("vip", "#C49BFF", "#7D65A1")]
    public async Task LoginAndRegistrationUseTheZoneAccentAndShowOnlyBunkerBranding(
        string theme, string accent, string outline)
    {
        // На входе и регистрации видны только BUNKER и оформление в акценте назначенной зоны.
        using var session = HeadlessUnitTestSession.StartNew(typeof(SkiaTestApp));
        using var timeout = new CancellationTokenSource(TimeSpan.FromSeconds(10));
        await session.Dispatch(() =>
        {
            var backend = DispatchProxy.Create<IOfflineTestBackend, NoNetwork>();
            var viewModel = new MainViewModel(new ClientSessionCoordinator(backend), new TestCredentials(),
                deviceId: Device, clock: () => TestTime);
            var window = new MainWindow(new TestHost(viewModel));
            window.Show();
            try
            {
                viewModel.ApplyTheme(theme);
                viewModel.PortalIdentifier = "player";
                viewModel.PortalPassword = "test-password";
                AssertPortalForm(window, accent, outline, "пожаловать", "PortalLoginButton",
                    "OpenPortalRegistrationButton", "PortalIdentifierBox", "PortalPasswordBox");

                viewModel.ShowPortalRegistration();
                viewModel.PortalNickname = "player";
                viewModel.PortalPhone = "+79000000000";
                viewModel.PortalRegistrationPassword = "test-password";
                AssertPortalForm(window, accent, outline, "аккаунт", "PortalRegisterButton",
                    "BackToPortalLoginButton", "PortalNicknameBox", "PortalPhoneBox", "PortalRegistrationPasswordBox");
            }
            finally
            {
                viewModel.ApplyDeploymentBlock(true);
                viewModel.AuthorizeUpdateShutdown();
                Dispatcher.UIThread.RunJobs();
                window.Close();
            }
            return true;
        }, timeout.Token);
    }

    private static void AssertPortalForm(Window window, string accent, string outline, string headingAccent,
        string primaryButton, string secondaryButton, params string[] inputs)
    {
        Dispatcher.UIThread.RunJobs();
        window.UpdateLayout();
        var brand = window.FindControl<Border>("AccessPortalBrand")!;
        var brandText = Assert.IsType<TextBlock>(brand.Child);
        Assert.True(brandText.IsEffectivelyVisible);
        Assert.Equal("BUNKER", brandText.Text);
        Assert.DoesNotContain(window.GetVisualDescendants().OfType<TextBlock>(),
            text => text.IsEffectivelyVisible && text.Text is "H" or "HUBSHELL");
        Assert.True(brand.BorderThickness.Left > 0);
        AssertBrush(accent, brand.BorderBrush);
        AssertBrush(accent, brandText.Foreground);

        var card = window.FindControl<Border>("AccessLoginCard")!;
        AssertBrush(outline, card.BorderBrush);
        AssertBrush(outline, window.FindControl<Border>("AccessFormCard")!.BorderBrush);
        var heading = Assert.Single(card.GetVisualDescendants().OfType<TextBlock>(),
            text => text.IsEffectivelyVisible && text.Inlines?.OfType<Run>()
                .Any(run => run.Text == headingAccent) == true);
        AssertBrush(accent, heading.Inlines!.OfType<Run>()
            .Single(run => run.Text == headingAccent).Foreground);

        var workstation = window.FindControl<Border>("AccessWorkstationBadge")!;
        var highlights = window.FindControl<StackPanel>("AccessHighlights")!;
        AssertBrush(accent, workstation.BorderBrush);
        AssertBrush(accent, Assert.Single(workstation.GetVisualDescendants().OfType<TextBlock>()).Foreground);
        AssertBrush(accent, Assert.Single(workstation.GetVisualDescendants().OfType<Icon>()).Stroke);
        var icons = highlights.GetVisualDescendants().OfType<Icon>().Where(icon => icon.IsEffectivelyVisible).ToArray();
        Assert.Equal(3, icons.Length);
        Assert.All(icons, icon =>
        {
            AssertBrush(accent, icon.Stroke);
            AssertBrush(outline, icon.FindAncestorOfType<Border>()!.BorderBrush);
        });

        foreach (var name in inputs)
        {
            var input = window.FindControl<TextBox>(name)!;
            Assert.True(input.IsEffectivelyVisible);
            var frame = InputFrame(input);
            AssertBrush(input.IsFocused ? accent : outline, frame.BorderBrush);
        }

        var firstInput = window.FindControl<TextBox>(inputs[0])!;
        Assert.True(firstInput.Focus(NavigationMethod.Tab));
        Dispatcher.UIThread.RunJobs();
        var focusedFrame = InputFrame(firstInput);
        AssertBrush(accent, focusedFrame.BorderBrush);
        Assert.True(focusedFrame.BorderThickness.Left > 1);

        var primary = ButtonFace(primaryButton);
        AssertBrush(accent, primary.Background);
        AssertBrush(accent, primary.BorderBrush);
        var secondary = ButtonFace(secondaryButton);
        AssertBrush(accent, secondary.Foreground);
        AssertBrush(accent, secondary.BorderBrush);

        static Border InputFrame(TextBox input) => Assert.Single(input.GetVisualDescendants().OfType<Border>(),
            border => border.Name == "PART_BorderElement");

        ContentPresenter ButtonFace(string name)
        {
            var button = window.FindControl<Button>(name)!;
            Assert.True(button.IsEffectivelyVisible && button.IsEnabled);
            return Assert.Single(button.GetVisualDescendants().OfType<ContentPresenter>(),
                presenter => presenter.Name == "PART_ContentPresenter");
        }
    }

    private static void AssertBrush(string expected, IBrush? brush) =>
        Assert.Equal(Color.Parse(expected), Assert.IsAssignableFrom<ISolidColorBrush>(brush).Color);

    [Theory]
    [InlineData("#FF7A0B", "#000000")]
    [InlineData("#F80A11", "#000000")]
    [InlineData("#000000", "#FFFFFF")]
    [InlineData("#FFFFFF", "#000000")]
    public async Task HeartbeatChangesPortalAccentInPlaceAndLegacyResponseRestoresTheme(
        string accent, string buttonText)
    {
        // Heartbeat меняет вид входа и регистрации без перезапуска, сохраняя контраст кнопки.
        // Ответ старого сервера без акцента возвращает цвет темы даже в открытой регистрации.
        using var session = HeadlessUnitTestSession.StartNew(typeof(SkiaTestApp));
        using var timeout = new CancellationTokenSource(TimeSpan.FromSeconds(10));
        await session.Dispatch(async () =>
        {
            var backend = DispatchProxy.Create<IOfflineTestBackend, NoNetwork>();
            var transport = (NoNetwork)backend;
            var coordinator = new ClientSessionCoordinator(backend);
            var viewModel = new MainViewModel(coordinator, new TestCredentials(),
                deviceId: Device, clock: () => TestTime);
            var window = new MainWindow(new TestHost(viewModel));
            window.Show();
            try
            {
                viewModel.PortalIdentifier = "player";
                viewModel.PortalPassword = "test-password";
                await ReceiveHeartbeat(new(Device, "vip", "vip", AccentColor: accent));
                AssertPrimaryButton("PortalLoginButton", accent, buttonText);

                viewModel.ShowPortalRegistration();
                viewModel.PortalNickname = "player";
                viewModel.PortalPhone = "+79000000000";
                viewModel.PortalRegistrationPassword = "test-password";
                AssertPrimaryButton("PortalRegisterButton", accent, buttonText);

                await ReceiveHeartbeat(new(Device, "vip", "vip"));
                AssertPrimaryButton("PortalRegisterButton", "#C49BFF", "#11180C");
                AssertBrush("#C49BFF", window.FindControl<Border>("AccessPortalBrand")!.BorderBrush);
            }
            finally
            {
                viewModel.ApplyDeploymentBlock(true);
                viewModel.AuthorizeUpdateShutdown();
                Dispatcher.UIThread.RunJobs();
                window.Close();
            }
            return true;

            Task ReceiveHeartbeat(WorkstationHeartbeatSnapshot response) =>
                DeliverHeartbeat(coordinator, transport, viewModel, response, timeout.Token);

            void AssertPrimaryButton(string name, string fill, string foreground)
            {
                Dispatcher.UIThread.RunJobs();
                window.UpdateLayout();
                var button = window.FindControl<Button>(name)!;
                Assert.True(button.IsEffectivelyVisible && button.IsEnabled);
                var face = Assert.Single(button.GetVisualDescendants().OfType<ContentPresenter>(),
                    presenter => presenter.Name == "PART_ContentPresenter");
                AssertBrush(fill, face.Background);
                AssertBrush(foreground, face.Foreground);
            }
        }, timeout.Token);
    }

    [Theory]
    [InlineData(false, "Игрок")]
    [InlineData(true, "Гость")]
    public async Task ZoneAccentUpdatesTheOpenWidgetAndCollapsedTimer(bool guest, string accountLabel)
    {
        // В сессии аккаунта и гостя открытый виджет и свёрнутый таймер меняют акцент по heartbeat.
        // Рамки карточек и строк следуют за акцентом и возвращаются к теме при сбросе.
        // Будущая бронь текущего ПК видна в аккаунте: рамка меняется, заголовок остаётся голубым.
        // Шапка содержит только знак BUNKER, статусы и недоступные действия сохраняют цвета.
        // У кнопки покупки текст читается и в середине перехода при нажатии.
        using var session = HeadlessUnitTestSession.StartNew(typeof(SkiaTestApp));
        using var timeout = new CancellationTokenSource(TimeSpan.FromSeconds(10));
        var directory = Directory.CreateTempSubdirectory("widget-accent-");
        try
        {
            await session.Dispatch(async () =>
            {
                var backend = DispatchProxy.Create<IOfflineTestBackend, NoNetwork>();
                var transport = (NoNetwork)backend;
                const string workstation = "pc-01";
                // Отбор будущих броней читает системные часы; берём время с запасом.
                var bookingStart = DateTimeOffset.UtcNow.AddHours(3);
                transport.Portal = new(TestId.ToString(), "Игрок", "79990000000", 10000, 0, 0,
                    [], [], [], [],
                    [new("package", "hour", null, "queued", 60, 60, 5000, 1, "Час", TestTime.ToString("O"),
                        null, false, null, null, null, null, null, "account")],
                    [new("hour", "Час", null, 60, 5000, false, null, null, null, null, null, "account")],
                    [new("booking", [workstation], bookingStart.ToString("O"), bookingStart.AddHours(1).ToString("O"),
                        "confirmed", "hour")]);
                var coordinator = new ClientSessionCoordinator(backend);
                var ledger = new V2LocalLedgerCoordinator(new JsonV2LocalLedgerStore(Path.Combine(directory.FullName, "ledger.json")));
                var credentials = new TestCredentials();
                var viewModel = new MainViewModel(coordinator, credentials,
                    deviceId: Device, clock: () => TestTime, v2Ledger: ledger,
                    v2OfflineLogin: new V2OfflineLoginCoordinator(backend, ledger),
                    v2MinuteRunner: new V2MinuteLedgerRunner(ledger), v2SignatureVerifier: credentials,
                    v2ClientPortal: backend);
                viewModel.SetDeviceIdentity(Device, workstation, "ПК-01");
                var window = new MainWindow(new TestHost(viewModel));
                var widget = window.FindControl<Border>("PortalWidgetSurface")!;
                var header = window.FindControl<Grid>("WidgetHeader")!;
                var hud = window.FindControl<Button>("CompactWidgetButton")!;
                window.Show();
                try
                {
                    await ledger.InitializeAsync(V2LocalSessionLedger.Create(1, guest ? Guid.Empty : TestId,
                        TestId, Device, null, 0, 0, 147,
                        guest ? [new("package", "hour", null, 60, V2LocalPackageStatus.Queued)] : [],
                        [new("hour", "Час", null, 60, 5000, 0, false)], snapshotId: TestId,
                        activatedAtUtc: TestTime, guestPaymentId: guest ? TestId : null), timeout.Token);
                    await viewModel.RecoverV2SessionAsync(new V2LocalLedgerRecoveryCoordinator(ledger), timeout.Token);
                    viewModel.ApplyV2ServerEventTransportFailure(new IOException());
                    await ReceiveAccent("#FF7A0B");
                    AssertWidget("#FF7A0B", "#FF7A0B", "#000000");
                    if (!guest)
                        AssertPurchasePressContrast(window, PurchaseButton());
                    await ReceiveAccent("#000000");
                    var darkAccent = AssertWidget(null, "#000000", "#FFFFFF");
                    Assert.NotEqual(Color.Parse("#FF7A0B"), darkAccent);

                    await SetCollapsed(true);
                    AssertHud(darkAccent);
                    await ReceiveAccent("#FF7A0B");
                    AssertHud(Color.Parse("#FF7A0B"));
                    await ReceiveAccent("");
                    AssertHud(Color.Parse("#C49BFF"));
                    await SetCollapsed(false);
                    AssertWidget("#C49BFF", "#C49BFF", "#11180C", "#7D65A1");
                }
                finally
                {
                    viewModel.LockClient();
                    viewModel.ApplyDeploymentBlock(true);
                    viewModel.AuthorizeUpdateShutdown();
                    Dispatcher.UIThread.RunJobs();
                    window.Close();
                }
                return true;

                async Task ReceiveAccent(string accent)
                {
                    await DeliverHeartbeat(coordinator, transport, viewModel,
                        new(Device, "vip", "vip", AccentColor: accent), timeout.Token);
                    Layout();
                }

                async Task SetCollapsed(bool collapsed)
                {
                    var button = collapsed ? window.FindControl<Button>("HideToTrayButton")! : hud;
                    Assert.True(button.IsEffectivelyVisible && button.IsEnabled);
                    button.RaiseEvent(new(Button.ClickEvent));

                    // При развороте HUD кратко скрывается ещё до запуска анимации.
                    var changed = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
                    hud.PropertyChanged += OnVisibilityChanged;
                    try
                    {
                        await changed.Task.WaitAsync(timeout.Token);
                        Layout();
                    }
                    finally
                    {
                        hud.PropertyChanged -= OnVisibilityChanged;
                    }

                    void OnVisibilityChanged(object? sender, AvaloniaPropertyChangedEventArgs change)
                    {
                        if (change.Property == Visual.IsVisibleProperty && hud.IsVisible == collapsed)
                            changed.TrySetResult();
                    }
                }

                Color AssertWidget(string? expectedAccent, string fill, string ink, string? themeOutline = null)
                {
                    Assert.True(widget.IsEffectivelyVisible);
                    var visibleText = widget.GetVisualDescendants().OfType<TextBlock>()
                        .Where(text => text.IsEffectivelyVisible).ToArray();
                    Assert.Contains(visibleText, text => text.Text == accountLabel);
                    var brand = Assert.Single(visibleText, text => text.Text == "BUNKER");
                    Assert.DoesNotContain(header.GetVisualDescendants().OfType<TextBlock>(),
                        text => text.IsEffectivelyVisible && text.Text is "H" or "HUBSHELL");
                    var frame = Assert.IsType<Border>(brand.Parent);
                    Assert.True(frame.BorderThickness.Left > 0);
                    var accent = BrushColor(brand.Foreground);
                    Assert.Equal(accent, BrushColor(frame.BorderBrush));
                    if (expectedAccent is not null)
                        Assert.Equal(Color.Parse(expectedAccent), accent);
                    AssertReadable(accent, BrushColor(frame.Background));
                    var active = window.FindControl<Border>("WidgetActiveSessionPanel")!;
                    AssertFrame(active, accent);
                    AssertBrush("#61D8FF", Assert.Single(visibleText, text => text.Text == "СЕССИЯ АКТИВНА").Foreground);
                    AssertBrush("#61D8FF", Assert.Single(active.GetVisualDescendants().OfType<Ellipse>()).Fill);

                    var outline = themeOutline is null ? accent : Color.Parse(themeOutline);
                    var packages = window.FindControl<ItemsControl>("PortalEntitlementQueueList")!;
                    AssertFrame(packages.FindAncestorOfType<Border>()!, outline);
                    var row = Assert.Single(packages.GetVisualDescendants().OfType<Border>(),
                        border => border.IsEffectivelyVisible && border.Classes.Contains("widget-row"));
                    AssertFrame(row, outline);
                    var status = Assert.Single(row.GetVisualDescendants().OfType<Border>(),
                        border => border.Classes.Contains("package-status"));
                    AssertBrush("#2C6079", status.BorderBrush);
                    AssertBrush("#61D8FF", Assert.Single(row.GetVisualDescendants().OfType<Icon>()).Stroke);

                    var warning = window.FindControl<Border>("WidgetDeliveryWarning")!;
                    Assert.True(warning.IsEffectivelyVisible);
                    AssertBrush("#D9854E", warning.BorderBrush);

                    if (guest)
                    {
                        var transfer = window.FindControl<Button>("GuestTransferButton")!;
                        Assert.True(transfer.IsEffectivelyVisible);
                        Assert.False(transfer.IsEnabled);
                        AssertBrush("#286174", ButtonFace(transfer).BorderBrush);
                    }
                    else
                    {
                        var booking = window.FindControl<Border>("UpcomingBookingPanel")!;
                        AssertFrame(booking, outline);
                        AssertBrush("#1B2733", booking.Background);
                        var bookingHeading = Assert.Single(booking.GetVisualDescendants().OfType<TextBlock>(),
                            text => text.IsEffectivelyVisible && text.Text == "БЛИЖАЙШАЯ БРОНЬ НА ЭТОМ МЕСТЕ");
                        AssertBrush("#61D8FF", bookingHeading.Foreground);

                        var history = window.FindControl<Button>("OpenAccountHistoryButton")!;
                        Assert.True(history.IsEffectivelyVisible && history.IsEnabled);
                        Assert.Equal(accent, BrushColor(ButtonFace(history).BorderBrush));
                        var buy = PurchaseButton();
                        AssertFrame(window.FindControl<Border>("WidgetTariffPanel")!, outline);
                        var tariffRow = buy.GetVisualAncestors().OfType<Border>()
                            .First(border => border.Classes.Contains("widget-row"));
                        AssertFrame(tariffRow, outline);
                        Assert.True(buy.IsEnabled);
                        var face = ButtonFace(buy);
                        AssertBrush(fill, face.Background);
                        AssertBrush(ink, face.Foreground);
                        AssertReadable(BrushColor(face.Foreground), BrushColor(face.Background));
                    }
                    return accent;
                }

                static void AssertFrame(Border border, Color expected)
                {
                    Assert.True(border.IsEffectivelyVisible && border.BorderThickness.Left > 0);
                    Assert.Equal(expected, BrushColor(border.BorderBrush));
                }

                Button PurchaseButton() => Assert.Single(widget.GetVisualDescendants().OfType<Button>(),
                    button => button.IsEffectivelyVisible && Equals(button.Content, "Купить"));

                void AssertHud(Color accent)
                {
                    Assert.False(widget.IsEffectivelyVisible);
                    Assert.True(hud.IsEffectivelyVisible);
                    var timer = Assert.Single(hud.GetVisualDescendants().OfType<TextBlock>(), text => text.Text == "02:27");
                    Assert.True(timer.IsEffectivelyVisible);
                    Assert.Equal(accent, BrushColor(timer.Foreground));
                    var outline = Assert.Single(hud.GetVisualDescendants().OfType<Icon>());
                    Assert.Equal(accent, BrushColor(outline.Stroke));
                    var background = Assert.IsAssignableFrom<IGradientBrush>(outline.Fill);
                    Assert.All(background.GradientStops, stop => AssertReadable(accent, stop.Color));
                }

                void Layout()
                {
                    Dispatcher.UIThread.RunJobs();
                    window.UpdateLayout();
                }
            }, timeout.Token);
        }
        finally
        {
            directory.Delete(recursive: true);
        }
    }

    private static void AssertPurchasePressContrast(Window window, Button buy)
    {
        var face = ButtonFace(buy);
        // В Avalonia 11 часы переходов внутренние. Двигаем часы только этого шаблона.
        const BindingFlags nonPublic = BindingFlags.Instance | BindingFlags.NonPublic;
        var clockType = typeof(Animatable).Assembly.GetType("Avalonia.Animation.ClockBase", throwOnError: true)!;
        var clock = Activator.CreateInstance(clockType, nonPublic, null, [], null)!;
        typeof(Animatable).GetProperty("Clock", nonPublic)!.SetValue(face, clock);
        var pulse = clockType.GetMethod("Pulse", nonPublic)!.CreateDelegate<Action<TimeSpan>>(clock);
        Assert.True(buy.Focus());
        // Задаём наведение без координат: в headless размер поверхности зависит от очереди компоновки.
        var states = (IPseudoClasses)buy.Classes;
        states.Set(":pointerover", true);
        pulse(TimeSpan.Zero);
        pulse(TimeSpan.FromMilliseconds(140));
        var hoverBorder = BrushColor(face.BorderBrush);
        window.KeyPressQwerty(PhysicalKey.Space, RawInputModifiers.None);
        Assert.True(buy.IsPressed);
        pulse(TimeSpan.FromMilliseconds(140));
        pulse(TimeSpan.FromMilliseconds(210));
        var halfwayBorder = BrushColor(face.BorderBrush);
        AssertReadable(BrushColor(face.Foreground), BrushColor(face.Background), "через 70 мс после нажатия");
        pulse(TimeSpan.FromMilliseconds(280));
        AssertBrush("#333333", face.Background);
        AssertReadable(BrushColor(face.Foreground), BrushColor(face.Background), "при удержании");
        Assert.NotEqual(hoverBorder, halfwayBorder);
        Assert.NotEqual(BrushColor(face.BorderBrush), halfwayBorder);

        // Уводим фокус до отпускания пробела, чтобы не запустить покупку.
        Assert.True(window.FindControl<Button>("HideToTrayButton")!.Focus());
        states.Set(":pointerover", false);
        Assert.False(buy.IsPressed);
    }

    private static ContentPresenter ButtonFace(Button button) =>
        Assert.Single(button.GetVisualDescendants().OfType<ContentPresenter>(),
            presenter => presenter.Name == "PART_ContentPresenter");

    private static Color BrushColor(IBrush? brush) => Assert.IsAssignableFrom<ISolidColorBrush>(brush).Color;

    private static void AssertReadable(Color foreground, Color background, string state = "")
    {
        static double Linear(byte channel) => channel <= 10
            ? channel / 3294.6 : Math.Pow((channel / 255.0 + 0.055) / 1.055, 2.4);
        static double Luminance(Color color) =>
            0.2126 * Linear(color.R) + 0.7152 * Linear(color.G) + 0.0722 * Linear(color.B);
        var a = Luminance(foreground);
        var b = Luminance(background);
        var ratio = (Math.Max(a, b) + 0.05) / (Math.Min(a, b) + 0.05);
        Assert.True(ratio >= 4.5, $"Недостаточный контраст {state}: {ratio:F2}:1 ({foreground} на {background})");
    }

    private static async Task DeliverHeartbeat(ClientSessionCoordinator coordinator, NoNetwork transport,
        MainViewModel viewModel, WorkstationHeartbeatSnapshot response, CancellationToken token)
    {
        transport.Heartbeat = response;
        using var delivered = CancellationTokenSource.CreateLinkedTokenSource(token);
        try
        {
            await coordinator.RunWorkstationHeartbeatLoopAsync(Device, "test", [],
                onThemeReceived: viewModel.ApplyTheme,
                onConnectionStateChanged: viewModel.ApplyHeartbeatConnectionState,
                cancellationToken: delivered.Token,
                refreshSessionSnapshot: () =>
                {
                    delivered.Cancel();
                    return Task.CompletedTask;
                });
        }
        catch (OperationCanceledException) when (!token.IsCancellationRequested)
        {
            // Достаточно одного ответа, следующего тика не ждём.
        }
        token.ThrowIfCancellationRequested();
    }

    [Theory]
    [InlineData(false)]
    [InlineData(true)]
    public async Task VerifiedZoneImageStaysOnBothAccessFormsUntilExplicitResetEvenIfDesktopFails(
        bool desktopWriteFails)
    {
        // При сбое рабочего стола вход и регистрация показывают проверенную картинку зоны с затемнением 10%.
        // Обслуживание показывает только штатный фон; при выходе из него картинка зоны возвращается.
        // Старый heartbeat без поля сохраняет фон, виджет не наследует его, явный сброс возвращает штатный фон.
        using var session = HeadlessUnitTestSession.StartNew(typeof(SkiaTestApp));
        using var timeout = new CancellationTokenSource(TimeSpan.FromSeconds(10));
        var directory = Directory.CreateTempSubdirectory("access-wallpaper-");
        try
        {
            await session.Dispatch(async () =>
            {
                await CheckWallpaperFlow(directory.FullName, desktopWriteFails, timeout.Token);
                return true;
            }, timeout.Token);
        }
        finally
        {
            directory.Delete(recursive: true);
        }
    }

    private static async Task CheckWallpaperFlow(string directory, bool desktopWriteFails, CancellationToken token)
    {
        var backend = DispatchProxy.Create<IOfflineTestBackend, NoNetwork>();
        var ledger = new V2LocalLedgerCoordinator(new JsonV2LocalLedgerStore(Path.Combine(directory, "ledger.json")));
        var credentials = new TestCredentials();
        var viewModel = new MainViewModel(new ClientSessionCoordinator(backend), credentials,
            deviceId: Device, clock: () => TestTime, v2Ledger: ledger,
            v2OfflineLogin: new V2OfflineLoginCoordinator(backend, ledger),
            v2MinuteRunner: new V2MinuteLedgerRunner(ledger), v2SignatureVerifier: credentials);
        var window = new MainWindow(new TestHost(viewModel));
        var desktop = new UnavailableDesktop(desktopWriteFails);
        var shown = new TaskCompletionSource<string>(TaskCreationOptions.RunContinuationsAsynchronously);
        var wallpaper = new WorkstationWallpaper(directory,
            (_, _, _) => Task.FromResult<(string, ReadOnlyMemory<byte>)>(("image/png", ZoneImage)),
            path =>
            {
                var accepted = window.SetAccessGateBackground(path);
                if (path is not null && accepted)
                    shown.TrySetResult(path);
                return accepted;
            }, desktop, _ => { });

        window.Show();
        try
        {
            viewModel.ApplyTheme("vip", "#F80A11");
            var zoneImage = window.FindControl<Image>("ZoneAccessGateBackground")!;
            var defaultImage = window.FindControl<Image>("AccessGateBackground")!;
            var widget = window.FindControl<Border>("PortalWidgetSurface")!;
            var widgetBackground = widget.Background;
            var login = window.FindControl<Button>("PortalLoginButton")!;
            var register = window.FindControl<Button>("PortalRegisterButton")!;
            var maintenance = window.FindControl<StackPanel>("MaintenancePanel")!;
            var defaultPixel = RenderBackground(window);
            Assert.True(login.IsEffectivelyVisible);
            Assert.True(defaultImage.IsEffectivelyVisible);
            AssertStockShade(defaultPixel, RenderPixel(defaultImage));

            var assignment = new WorkstationWallpaperSnapshot(TestId.ToString(), Convert.ToHexString(SHA256.HashData(ZoneImage)));
            wallpaper.Observe(Device, assignment, token);
            var verifiedPath = await shown.Task.WaitAsync(token);
            Assert.Equal(ZoneImage, File.ReadAllBytes(verifiedPath));
            Assert.Equal(desktopWriteFails ? verifiedPath : null, desktop.AttemptedPath);
            Assert.False(defaultImage.IsEffectivelyVisible);
            Assert.True(zoneImage.IsEffectivelyVisible);
            var zoneBitmap = Assert.IsType<Bitmap>(zoneImage.Source);
            var zonePixel = RenderBackground(window);
            Assert.NotEqual(defaultPixel, zonePixel);
            // Пурпурный PNG на тёмной подложке: допускаем округление Skia на один уровень.
            Assert.Equal(255, zonePixel.Alpha);
            Assert.InRange(zonePixel.Red, 229, 231);
            Assert.InRange(zonePixel.Green, 0, 2);
            Assert.InRange(zonePixel.Blue, 230, 232);

            viewModel.ShowManagerLogin();
            viewModel.ManagerPassword = ManagerPassword;
            Assert.True(viewModel.TryEnterMaintenance());
            Dispatcher.UIThread.RunJobs();
            Assert.True(maintenance.IsEffectivelyVisible);
            Assert.False(window.FindControl<Border>("AccessPortalBrand")!.IsEffectivelyVisible);
            Assert.True(window.FindControl<StackPanel>("AccessLegacyBrand")!.IsEffectivelyVisible);
            AssertBrush("#3C5960", window.FindControl<Border>("AccessLoginCard")!.BorderBrush);
            AssertBrush("#293F43", window.FindControl<Border>("AccessFormCard")!.BorderBrush);
            Assert.False(zoneImage.IsEffectivelyVisible);
            Assert.True(defaultImage.IsEffectivelyVisible);
            Assert.Equal(defaultPixel, RenderBackground(window));

            Assert.True(await viewModel.LogoutAsync());
            Dispatcher.UIThread.RunJobs();
            Assert.True(login.IsEffectivelyVisible);
            Assert.False(maintenance.IsEffectivelyVisible);
            Assert.Equal(zonePixel, RenderBackground(window));

            viewModel.ShowPortalRegistration();
            Dispatcher.UIThread.RunJobs();
            Assert.True(register.IsEffectivelyVisible);
            Assert.False(login.IsEffectivelyVisible);
            Assert.Same(zoneBitmap, zoneImage.Source);
            Assert.Equal(zonePixel, RenderBackground(window));

            wallpaper.Observe(Device, assignment: null, token);
            Assert.Same(zoneBitmap, zoneImage.Source);
            Assert.Equal(zonePixel, RenderBackground(window));

            wallpaper.Observe(Device, WorkstationWallpaperSnapshot.Unassigned, token);
            Assert.Null(zoneImage.Source);
            Assert.True(defaultImage.IsEffectivelyVisible);
            Assert.Equal(defaultPixel, RenderBackground(window));

            shown = new(TaskCreationOptions.RunContinuationsAsynchronously);
            wallpaper.Observe(Device, assignment, token);
            await shown.Task.WaitAsync(token);
            await ledger.InitializeAsync(V2LocalSessionLedger.Create(1, Guid.Empty, TestId, Device, null, 0, 0, 0,
                [], [], snapshotId: TestId, activatedAtUtc: TestTime, guestPaymentId: TestId), token);
            await viewModel.RecoverV2SessionAsync(new V2LocalLedgerRecoveryCoordinator(ledger), token);
            Dispatcher.UIThread.RunJobs();
            Assert.True(widget.IsEffectivelyVisible);
            Assert.False(window.FindControl<Border>("AccessPortalBrand")!.IsEffectivelyVisible);
            Assert.False(zoneImage.IsEffectivelyVisible);
            Assert.NotNull(zoneImage.Source);
            Assert.Same(widgetBackground, widget.Background);
        }
        finally
        {
            wallpaper.Cancel();
            viewModel.LockClient();
            viewModel.ApplyDeploymentBlock(true);
            viewModel.AuthorizeUpdateShutdown();
            Dispatcher.UIThread.RunJobs();
            window.Close();
        }
    }

    private static SKColor RenderBackground(Window window)
    {
        Dispatcher.UIThread.RunJobs();
        window.UpdateLayout();
        var gate = (Panel)window.FindControl<Image>("AccessGateBackground")!.Parent!;
        // Рисуем только слои фона: Skia не может рисовать заглушки глифов другого headless-теста.
        var foreground = Assert.Single(gate.Children.OfType<Grid>());
        var opacity = foreground.Opacity;
        try
        {
            foreground.Opacity = 0;
            return RenderPixel(gate);
        }
        finally
        {
            foreground.Opacity = opacity;
        }
    }

    private static void AssertStockShade(SKColor shown, SKColor stock)
    {
        // Штатный фон сохраняет прежнюю подложку #3007090D независимо от фона зоны.
        static int WithStockOverlay(int channel, int overlay) => (207 * channel + 48 * overlay) / 255;
        static void AssertChannel(int actual, int expected) => Assert.InRange(actual, expected - 1, expected + 1);
        Assert.Equal(255, shown.Alpha);
        AssertChannel(shown.Red, WithStockOverlay(stock.Red, 7));
        AssertChannel(shown.Green, WithStockOverlay(stock.Green, 9));
        AssertChannel(shown.Blue, WithStockOverlay(stock.Blue, 13));
    }

    private static SKColor RenderPixel(Control surface)
    {
        var size = new PixelSize((int)surface.Bounds.Width, (int)surface.Bounds.Height);
        using var frame = new RenderTargetBitmap(size);
        frame.Render(surface);
        using var encoded = new MemoryStream();
        frame.Save(encoded);
        encoded.Position = 0;
        using var decoded = SKBitmap.Decode(encoded);
        return decoded.GetPixel(10, 10);
    }

    public sealed class SkiaTestApp
    {
        public static AppBuilder BuildAvaloniaApp() => AppBuilder.Configure<App>().UseSkia()
            .UseHeadless(new AvaloniaHeadlessPlatformOptions { UseHeadlessDrawing = false });
    }

    private sealed class UnavailableDesktop(bool writeFails) : IWallpaperDesktop
    {
        public string? AttemptedPath { get; private set; }

        public bool TryApply(string path, Action beforeWrite)
        {
            if (!writeFails)
                return false;
            beforeWrite();
            AttemptedPath = path;
            throw new InvalidOperationException("Desktop write failed.");
        }
    }

    private sealed class TestHost(MainViewModel viewModel) : IClientHost
    {
        public MainViewModel ViewModel => viewModel;
        public string WindowTitle => "Проверка фона";
        public string HostDisclaimer => "";
        public IClientWindowAdapter? WindowAdapter => null;
        public Task StartAsync() => Task.CompletedTask;
        public ValueTask DisposeAsync() => viewModel.DisposeAsync();
    }

    public interface IOfflineTestBackend : IBackendClient, IV2OfflineSessionGateway, IV2ClientPortalGateway;

    public class NoNetwork : DispatchProxy
    {
        public WorkstationHeartbeatSnapshot? Heartbeat { get; set; }
        public ClientPortalSnapshot? Portal { get; set; }

        protected override object? Invoke(MethodInfo? targetMethod, object?[]? args) => targetMethod?.Name switch
        {
            nameof(IBackendClient.SendHeartbeatAsync) when Heartbeat is not null => Task.FromResult(Heartbeat),
            nameof(IV2ClientPortalGateway.ResumePortalAsync) when Portal is not null => Task.FromResult(Portal),
            nameof(IClientPortalGateway.Logout) => null,
            nameof(IAsyncDisposable.DisposeAsync) => ValueTask.CompletedTask,
            _ => throw new InvalidOperationException("В этом сценарии сеть не используется."),
        };
    }

    private sealed class TestCredentials : IAccessCredentialVerifier, IOfflineSnapshotSignatureVerifier
    {
        public bool IsUserAccessConfigured => false;
        public bool IsManagerAccessConfigured => true;
        public bool VerifyUserAccess(string accessCode) => false;
        public bool VerifyManagerPassword(string password) => password == ManagerPassword;
        public void UpdateManagerPasswordVerifier(string verifier) { }
        public bool Verify(string signingKeyId, ReadOnlyMemory<byte> payload, ReadOnlyMemory<byte> signature) => false;
    }
}
