using System.Reflection;
using GameClub.Client.Application;
using GameClub.Client.Domain;
using GameClub.Client.Presentation;
using static GameClub.Client.Tests.PostLoginNotificationTesterData;
using Xunit;
namespace GameClub.Client.Tests;
public sealed class PostLoginNotificationTesterTests
{
    [Theory]
    [InlineData(false)]
    [InlineData(true)]
    /// <summary>
    /// Проверяет, что отключённая настройка и отсутствие снимка от legacy-сервера
    /// не показывают уведомление ни аккаунту, ни гостю, даже если поля заполнены.
    /// </summary>
    public async Task DisabledOrLegacySnapshotNeverShowsNotification(bool legacy)
    {
        var (vm, _) = PostLoginNotificationFixtures.CreateViewModel(
            legacy ? null : Settings(enabled: false));
        await DeliverHeartbeatAsync(vm);
        foreach (var guest in new[] { false, true })
        {
            PostLoginNotificationFixtures.OpenV2Session(vm, isGuest: guest);
            AssertCleared(vm);
        }
    }
    [Theory]
    [InlineData(false)]
    [InlineData(true)]
    /// <summary>
    /// Проверяет, что пустой или пробельный текст подавляет уведомление
    /// только для соответствующей аудитории, не затрагивая другую.
    /// </summary>
    public async Task BlankTextSuppressesOnlyItsOwnAudience(bool accountBlank)
    {
        var settings = accountBlank
            ? Settings(accountText: "   ", guestText: GuestText)
            : Settings(accountText: AccountText, guestText: "");
        var (vm, _) = PostLoginNotificationFixtures.CreateViewModel(settings);
        await DeliverHeartbeatAsync(vm);
        var blankGuest = !accountBlank;
        PostLoginNotificationFixtures.OpenV2Session(vm, isGuest: blankGuest);
        AssertCleared(vm);
        PostLoginNotificationFixtures.OpenV2Session(vm, isGuest: !blankGuest);
        Assert.True(vm.IsPostLoginNotificationVisible);
        Assert.Equal(accountBlank ? GuestText : AccountText, vm.PostLoginNotificationText);
        Assert.Equal(accountBlank ? null : ValidPng, vm.PostLoginNotificationQrPng);
        Assert.Equal(!accountBlank, vm.HasPostLoginNotificationQr);
    }
    [Fact]
    /// <summary>
    /// Проверяет, что включённая настройка с обоими текстами и PNG показывает
    /// аккаунту account_text с QR, а гостю guest_text без QR даже при переданных байтах.
    /// </summary>
    public async Task EnabledSettingsChooseTextAndQrPerAudience()
    {
        var (vm, _) = PostLoginNotificationFixtures.CreateViewModel(Settings());
        await DeliverHeartbeatAsync(vm);
        PostLoginNotificationFixtures.OpenV2Session(vm, isGuest: false);
        Assert.Equal(AccountText, vm.PostLoginNotificationText);
        Assert.Equal(ValidPng, vm.PostLoginNotificationQrPng);
        Assert.True(vm.HasPostLoginNotificationQr);
        PostLoginNotificationFixtures.OpenV2Session(vm, isGuest: true);
        Assert.True(vm.IsPostLoginNotificationVisible);
        Assert.Equal(GuestText, vm.PostLoginNotificationText);
        Assert.Null(vm.PostLoginNotificationQrPng);
        Assert.False(vm.HasPostLoginNotificationQr);
    }
    [Fact]
    /// <summary>
    /// Проверяет, что новый heartbeat обновляет снимок для следующего входа,
    /// но не меняет уже показанное уведомление.
    /// </summary>
    public async Task HeartbeatUpdatesSnapshotOnlyForNextLogin()
    {
        var (vm, backend) = PostLoginNotificationFixtures.CreateViewModel(Settings(revision: 3));
        await DeliverHeartbeatAsync(vm);
        PostLoginNotificationFixtures.OpenV2Session(vm);
        var nextQr = ValidPng.Reverse().ToArray();
        backend.Enqueue(Settings(accountText: "Свежий текст", qr: nextQr, revision: 4));
        await DeliverHeartbeatAsync(vm);
        Assert.Equal(AccountText, vm.PostLoginNotificationText);
        Assert.Equal(ValidPng, vm.PostLoginNotificationQrPng);
        Assert.True(vm.IsPostLoginNotificationVisible);
        PostLoginNotificationFixtures.OpenV2Session(vm);
        Assert.Equal("Свежий текст", vm.PostLoginNotificationText);
        Assert.Equal(nextQr, vm.PostLoginNotificationQrPng);
        Assert.True(vm.HasPostLoginNotificationQr);
        backend.Enqueue(Settings(enabled: false, revision: 5));
        await DeliverHeartbeatAsync(vm);
        Assert.Equal("Свежий текст", vm.PostLoginNotificationText);
        PostLoginNotificationFixtures.OpenV2Session(vm);
        AssertCleared(vm);
    }
    [Fact]
    /// <summary>
    /// Проверяет, что повторный вход во время показа заменяет текст и QR
    /// и перезапускает таймер, не позволяя старому таймеру скрыть новое уведомление.
    /// </summary>
    public async Task RepeatedLoginReplacesContentAndRestartsTimer()
    {
        var (vm, _) = PostLoginNotificationFixtures.CreateViewModel(Settings(), TimeSpan.FromMilliseconds(500));
        await DeliverHeartbeatAsync(vm);
        PostLoginNotificationFixtures.OpenV2Session(vm);
        await Task.Delay(250);
        PostLoginNotificationFixtures.OpenV2Session(vm, isGuest: true);
        Assert.Equal(GuestText, vm.PostLoginNotificationText);
        Assert.Null(vm.PostLoginNotificationQrPng);
        Assert.False(vm.HasPostLoginNotificationQr);
        await Task.Delay(300);
        Assert.True(vm.IsPostLoginNotificationVisible);
        Assert.True(await PostLoginNotificationFixtures.WaitUntilAsync(() => !vm.IsPostLoginNotificationVisible,
            TimeSpan.FromSeconds(3)));
    }
    [Fact]
    /// <summary>
    /// Проверяет, что блокировка, обслуживание и выход скрывают уведомление
    /// и публикуют обновлённые свойства.
    /// </summary>
    public async Task LockMaintenanceAndLogoutHideNotificationAndPublishChanges()
    {
        var ledger = PostLoginNotificationFixtures.CreateLedger();
        var coordinator = new V2LocalLedgerCoordinator(new PostLoginNotificationFixtures.InMemoryLedgerStore());
        await coordinator.InitializeAsync(ledger);
        var (vm, _) = PostLoginNotificationFixtures.CreateViewModel(Settings(), ledger: coordinator);
        await DeliverHeartbeatAsync(vm);
        var changed = new List<string>();
        vm.PropertyChanged += (_, args) => changed.Add(args.PropertyName!);
        PostLoginNotificationFixtures.OpenV2Session(vm, ledger: ledger);
        Assert.True(vm.IsPostLoginNotificationVisible);
        vm.LockClient();
        AssertCleared(vm);
        string[] properties = [nameof(MainViewModel.IsPostLoginNotificationVisible),
            nameof(MainViewModel.PostLoginNotificationText), nameof(MainViewModel.PostLoginNotificationQrPng),
            nameof(MainViewModel.HasPostLoginNotificationQr)];
        foreach (var name in properties) Assert.Contains(name, changed);
        changed.Clear();
        PostLoginNotificationFixtures.OpenV2Session(vm, ledger: ledger);
        vm.ShowManagerLogin();
        vm.ManagerPassword = "manager";
        Assert.True(vm.TryEnterMaintenance());
        Assert.True(vm.IsMaintenanceMode);
        AssertCleared(vm);
        Assert.Contains(nameof(MainViewModel.HasPostLoginNotificationQr), changed);
        PostLoginNotificationFixtures.OpenV2Session(vm, ledger: ledger);
        Assert.True(await vm.LogoutAsync());
        AssertCleared(vm);
        await vm.DisposeAsync();
    }
}

internal static class PostLoginNotificationTesterData
{
    internal const string AccountText = "Войдите в аккаунт для бонусов";
    internal const string GuestText = "Бонусы доступны после входа";

    // Минимальный валидный 1x1 RGBA PNG, декодируемый без сетевых зависимостей.
    internal static readonly byte[] ValidPng =
    [
        0x89, 0x50, 0x4E, 0x47, 0x0D, 0x0A, 0x1A, 0x0A, 0x00, 0x00, 0x00, 0x0D, 0x49, 0x48, 0x44, 0x52,
        0x00, 0x00, 0x00, 0x01, 0x00, 0x00, 0x00, 0x01, 0x08, 0x06, 0x00, 0x00, 0x00, 0x1F, 0x15, 0xC4,
        0x89, 0x00, 0x00, 0x00, 0x0B, 0x49, 0x44, 0x41, 0x54, 0x78, 0x9C, 0x63, 0x60, 0x00, 0x02, 0x00,
        0x00, 0x05, 0x00, 0x01, 0x7A, 0x5E, 0xAB, 0x3F, 0x00, 0x00, 0x00, 0x00, 0x49, 0x45, 0x4E, 0x44,
        0xAE, 0x42, 0x60, 0x82
    ];
    internal static PostLoginNotificationSettingsSnapshot Settings(bool enabled = true,
        string? accountText = AccountText, string? guestText = GuestText, byte[]? qr = null, ulong revision = 3) =>
        new(enabled, accountText ?? "", guestText ?? "", qr ?? ValidPng, revision);
    internal static async Task DeliverHeartbeatAsync(MainViewModel vm)
    {
        // Each heartbeat uses a fresh lifetime so consecutive heartbeats reach the view model.
        var field = typeof(MainViewModel).GetField("_lifetime", BindingFlags.Instance | BindingFlags.NonPublic)!;
        var original = field.GetValue(vm);
        var lifetime = new CancellationTokenSource();
        field.SetValue(vm, lifetime);
        try
        {
            await vm.RunWorkstationHeartbeatLoopAsync(
                onPostLoginNotificationReceived: _ => lifetime.Cancel());
        }
        catch (OperationCanceledException) { }
        finally
        {
            field.SetValue(vm, original);
            lifetime.Cancel();
            lifetime.Dispose();
        }
    }
    internal static void AssertCleared(MainViewModel vm)
    {
        Assert.False(vm.IsPostLoginNotificationVisible);
        Assert.Equal(string.Empty, vm.PostLoginNotificationText);
        Assert.Null(vm.PostLoginNotificationQrPng);
        Assert.False(vm.HasPostLoginNotificationQr);
    }
}
