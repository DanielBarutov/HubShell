using System.Reflection;
using GameClub.Client.Application.Ports;
using GameClub.Client.Domain;
using GameClub.Client.Infrastructure;
using Xunit;

namespace GameClub.Client.Tests;

public sealed class PostLoginNotificationContentTests
{
    [Fact]
    public async Task AccountUsesAccountTextAndQrWhileGuestUsesGuestTextWithoutQr()
    {
        var (vm, _) = PostLoginNotificationFixtures.CreateViewModel(PostLoginNotificationFixtures.Enabled);
        await PostLoginNotificationFixtures.DeliverHeartbeatAsync(vm);

        PostLoginNotificationFixtures.OpenV2Session(vm);
        Assert.True(vm.IsPostLoginNotificationVisible);
        Assert.Equal("Войдите в аккаунт", vm.PostLoginNotificationText);
        Assert.Equal(PostLoginNotificationFixtures.QrPng, vm.PostLoginNotificationQrPng);
        Assert.True(vm.HasPostLoginNotificationQr);

        PostLoginNotificationFixtures.OpenV2Session(vm, isGuest: true);
        Assert.True(vm.IsPostLoginNotificationVisible);
        Assert.Equal("Гостю доступны бонусы после входа", vm.PostLoginNotificationText);
        Assert.Null(vm.PostLoginNotificationQrPng);
        Assert.False(vm.HasPostLoginNotificationQr);
    }

    [Fact]
    public async Task NewHeartbeatDoesNotChangeShownNotification()
    {
        var (vm, backend) = PostLoginNotificationFixtures.CreateViewModel(
            PostLoginNotificationFixtures.Enabled, TimeSpan.FromMilliseconds(600));
        await PostLoginNotificationFixtures.DeliverHeartbeatAsync(vm);
        PostLoginNotificationFixtures.OpenV2Session(vm);
        var shownText = vm.PostLoginNotificationText;
        var shownQr = vm.PostLoginNotificationQrPng;

        backend.Enqueue(PostLoginNotificationFixtures.Enabled with
        {
            AccountText = "Новый текст",
            GuestText = "Новый гостевой текст",
            AccountQrPng = [],
            Revision = 4,
        });
        await PostLoginNotificationFixtures.DeliverHeartbeatAsync(vm);

        Assert.True(vm.IsPostLoginNotificationVisible);
        Assert.Equal(shownText, vm.PostLoginNotificationText);
        Assert.Equal(shownQr, vm.PostLoginNotificationQrPng);
        Assert.True(vm.HasPostLoginNotificationQr);
    }

    [Fact]
    public async Task BrokenQrPngDoesNotHideText()
    {
        var (vm, _) = PostLoginNotificationFixtures.CreateViewModel(
            PostLoginNotificationFixtures.Enabled with { AccountQrPng = [1, 2, 3, 4] });
        await PostLoginNotificationFixtures.DeliverHeartbeatAsync(vm);

        PostLoginNotificationFixtures.OpenV2Session(vm);

        Assert.True(vm.IsPostLoginNotificationVisible);
        Assert.Equal("Войдите в аккаунт", vm.PostLoginNotificationText);
        Assert.Equal(new byte[] { 1, 2, 3, 4 }, vm.PostLoginNotificationQrPng);
    }
}

internal class PostLoginNotificationHeartbeatBackend : DispatchProxy
{
    private readonly Queue<PostLoginNotificationSettingsSnapshot?> _settings = new();

    internal static PostLoginNotificationHeartbeatBackend Create(PostLoginNotificationSettingsSnapshot? initial)
    {
        var backend = (PostLoginNotificationHeartbeatBackend)DispatchProxy.Create<IBackendClient,
            PostLoginNotificationHeartbeatBackend>();
        if (initial is not null)
        {
            backend._settings.Enqueue(initial);
        }
        return backend;
    }

    internal IBackendClient Client => (IBackendClient)this;

    internal void Enqueue(PostLoginNotificationSettingsSnapshot settings) => _settings.Enqueue(settings);

    protected override object? Invoke(MethodInfo? targetMethod, object?[]? args)
    {
        if (targetMethod?.Name == nameof(IBackendClient.Logout))
        {
            return null;
        }
        if (targetMethod?.Name == nameof(IBackendClient.SendHeartbeatAsync))
        {
            var deviceId = (string)args![0]!;
            return _settings.Count > 0
                ? Task.FromResult(new WorkstationHeartbeatSnapshot(
                    deviceId, "group-1", "theme",
                    PostLoginNotification: _settings.Dequeue()))
                : throw new DeviceEnrollmentDisabledException();
        }
        if (targetMethod?.ReturnType == typeof(ValueTask))
        {
            return ValueTask.CompletedTask;
        }
        if (targetMethod?.Name == nameof(IBackendClient.AcknowledgeDeviceCommandAsync))
        {
            return Task.FromResult<WorkstationCommandSnapshot?>(null);
        }
        throw new NotSupportedException($"Unexpected backend call: {targetMethod?.Name}");
    }
}
