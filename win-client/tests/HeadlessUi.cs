using Avalonia;
using Avalonia.Headless;
using Avalonia.Threading;
using GameClub.Client.Avalonia;
using Xunit;

namespace GameClub.Client.Tests;

[CollectionDefinition(nameof(HeadlessUi), DisableParallelization = true)]
public sealed class HeadlessUiCollection : ICollectionFixture<HeadlessUi>;

public sealed class HeadlessUi : IAsyncLifetime
{
    private Dispatcher? _dispatcher;
    private Task _loop = Task.CompletedTask;

    public async Task InitializeAsync()
    {
        var ready = new TaskCompletionSource<Dispatcher>(TaskCreationOptions.RunContinuationsAsynchronously);
        // Avalonia's dispatcher is global; background callbacks can outlive a test.
        _loop = Task.Factory.StartNew(() =>
        {
            AppBuilder.Configure<App>().UseSkia()
                .UseHeadless(new AvaloniaHeadlessPlatformOptions { UseHeadlessDrawing = false })
                .SetupWithoutStarting();

            var dispatcher = Dispatcher.UIThread;
            ready.SetResult(dispatcher);
            dispatcher.MainLoop(CancellationToken.None);
        }, CancellationToken.None, TaskCreationOptions.LongRunning, TaskScheduler.Default);

        if (await Task.WhenAny(ready.Task, _loop) == _loop)
            await _loop;
        _dispatcher = await ready.Task;
    }

    public Task Run(Action scenario, CancellationToken token = default) =>
        _dispatcher!.InvokeAsync(scenario, DispatcherPriority.Default, token).GetTask();

    public Task Run(Func<Task> scenario, CancellationToken token = default) =>
        _dispatcher!.InvokeAsync<Task>(scenario, DispatcherPriority.Default, token).GetTask().Unwrap();

    public async Task DisposeAsync()
    {
        _dispatcher?.BeginInvokeShutdown(DispatcherPriority.Send);
        await _loop;
    }
}
