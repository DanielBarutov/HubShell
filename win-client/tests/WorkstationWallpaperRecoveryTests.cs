using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Text.Json;
using Avalonia.Headless;
using Avalonia.Threading;
using GameClub.Client.Domain;
using GameClub.Client.Windows;
using Xunit;

#pragma warning disable CA1416 // Нативный рабочий стол заменён тестовой границей.

namespace GameClub.Client.Tests;

[CollectionDefinition(nameof(WorkstationWallpaperRecoveryTests), DisableParallelization = true)]
public sealed class WorkstationWallpaperRecoveryCollection;

[Collection(nameof(WorkstationWallpaperRecoveryTests))]
public sealed class WorkstationWallpaperRecoveryTests : IDisposable
{
    private const string Device = "device-01";
    private static readonly byte[] Png = Convert.FromBase64String(
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jR1sAAAAASUVORK5CYII=");
    private static readonly WorkstationWallpaperSnapshot Managed =
        new("00000000-0000-0000-0000-000000000001", Convert.ToHexString(SHA256.HashData(Png)));
    private static readonly WorkstationWallpaperSnapshot Changed =
        Managed with { Id = "00000000-0000-0000-0000-000000000002" };
    private static readonly WorkstationWallpaperSnapshot Reset = WorkstationWallpaperSnapshot.Unassigned;

    private readonly DirectoryInfo _directory = Directory.CreateTempSubdirectory();
    private readonly FakeDesktop _desktop = new();
    private readonly List<string> _diagnostics = [];
    private string? _gate;
    private TaskCompletionSource _shown = new(TaskCreationOptions.RunContinuationsAsynchronously);

    [Fact]
    public Task RetriesUnavailableDesktopWithoutReapplyingAfterSuccess() => OnDispatcher(async token =>
    {
        // Недоступный сеанс не меняет обои, возврат к локальному сеансу повторяет
        // попытку, а после успеха повтор и перезапуск сохраняют ручной выбор.
        _desktop.Unavailable = true;
        var wallpaper = CreateWallpaper();
        await ObserveAndWaitForGate(wallpaper, Managed, token);
        Assert.Empty(_desktop.Writes);

        _desktop.Unavailable = false;
        var applied = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        _desktop.OnWrite = () => applied.TrySetResult();
        wallpaper.Observe(Device, Managed, token);
        await applied.Task.WaitAsync(token);
        Assert.Equal(Png, File.ReadAllBytes(Assert.Single(_desktop.Writes)));

        _desktop.Current = "manual";
        wallpaper.Observe(Device, Managed, token);
        await ObserveAndWaitForGate(CreateWallpaper(), Managed, token);
        Assert.Equal("manual", _desktop.Current);
        Assert.Single(_desktop.Writes);

        await ObserveAndWaitForGate(wallpaper, Changed, token);
        Assert.Equal(2, _desktop.Writes.Count);
    });

    [Fact]
    public Task ExplicitResetLeavesDesktopAndAllowsReassignment() => OnDispatcher(async token =>
    {
        // Ответ старого сервера не меняет назначение. Явный сброс возвращает
        // штатный фон входа без записи в Windows; то же назначение снова применимо.
        var wallpaper = CreateWallpaper();
        await ObserveAndWaitForGate(wallpaper, Managed, token);
        var installed = Assert.Single(_desktop.Writes);
        wallpaper.Observe(Device, null, token);
        Assert.Equal(installed, _gate);
        wallpaper.Observe(Device, Reset, token);
        Assert.Null(_gate);
        Assert.Equal(installed, _desktop.Current);
        Assert.Single(_desktop.Writes);

        await ObserveAndWaitForGate(CreateWallpaper(), Managed, token);
        Assert.Equal(2, _desktop.Writes.Count);
    });

    [Theory]
    [InlineData("applied")]
    [InlineData("skipped")]
    [InlineData("pending")]
    [InlineData("reset")]
    public Task ReadsLegacyStateWithoutRestoringPreviousWallpaper(string kind) => OnDispatcher(async token =>
    {
        // Старые журналы не откатывают фон. Применённое, пропущенное и прерванное
        // назначение сохраняет ручной выбор; прерванный сброс разрешает новое применение.
        var original = new { Path = @"C:\missing-original.png", Position = 1 };
        var applied = new { Assignment = Managed, Picture = new { Path = @"C:\old-cache.png", Position = 4 } };
        var statePath = Path.Combine(_directory.FullName, "state.json");
        File.WriteAllText(statePath, JsonSerializer.Serialize(new
        {
            Original = original,
            LastApplied = kind is "applied" or "reset" ? applied : null,
            Skipped = kind == "skipped" ? Managed : null,
            Pending = kind is "pending" or "reset"
                ? new { Target = kind == "pending" ? applied : null, Expected = original }
                : null,
        }));
        _desktop.Current = "manual";
        var wallpaper = CreateWallpaper();
        await ObserveAndWaitForGate(wallpaper, Managed, token);
        if (kind == "reset")
            Assert.Equal(_gate, Assert.Single(_desktop.Writes));
        else
        {
            Assert.Empty(_desktop.Writes);
            Assert.Equal("manual", _desktop.Current);
        }

        var current = _desktop.Current;
        wallpaper.Observe(Device, Reset, token);
        Assert.Null(_gate);
        Assert.Equal(current, _desktop.Current);
    });

    [Fact]
    public Task PreservesManualChangeAfterUncertainWrite() => OnDispatcher(async token =>
    {
        // После частичной записи и ручной смены повтор или перезапуск не затирает обои.
        _desktop.FailAfterWrite = true;
        var wallpaper = CreateWallpaper();
        await ObserveAndWaitForGate(wallpaper, Managed, token);
        Assert.Single(_desktop.Writes);
        Assert.Contains("outcome=desktop_failed stage=desktop_apply exception=COMException hresult=0x80070005",
            _diagnostics);
        Assert.DoesNotContain(_diagnostics, line => line.Contains("SECRET", StringComparison.Ordinal));

        _desktop.Current = "manual";
        wallpaper.Observe(Device, Managed, token);
        await ObserveAndWaitForGate(CreateWallpaper(), Managed, token);
        Assert.Equal("manual", _desktop.Current);
        Assert.Single(_desktop.Writes);
        Assert.Contains("outcome=desktop_failed stage=state_pending", _diagnostics);
    });

    [Fact]
    public Task ExplicitResetCancelsInFlightAssignment() => OnDispatcher(async token =>
    {
        // Сброс во время скачивания не даёт устаревшему назначению изменить оба фона.
        var started = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        var cancelled = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        var wallpaper = CreateWallpaper(async ct =>
        {
            using var registration = ct.Register(() => cancelled.TrySetResult());
            started.TrySetResult();
            await Task.Delay(Timeout.Infinite, ct);
            return ("image/png", Png);
        });
        wallpaper.Observe(Device, Managed, token);
        await started.Task.WaitAsync(token);
        wallpaper.Observe(Device, Reset, token);
        await cancelled.Task.WaitAsync(token);
        Assert.Null(_gate);
        Assert.Empty(_desktop.Writes);
    });

    private static async Task OnDispatcher(Func<CancellationToken, Task> scenario)
    {
        using var session = HeadlessUnitTestSession.StartNew(typeof(global::Avalonia.Application));
        using var timeout = new CancellationTokenSource(TimeSpan.FromSeconds(10));
        await session.Dispatch(async () =>
        {
            await scenario(timeout.Token);
            return true;
        }, timeout.Token);
    }

    private WorkstationWallpaper CreateWallpaper(
        Func<CancellationToken, Task<(string, ReadOnlyMemory<byte>)>>? download = null) =>
        new(_directory.FullName,
            (_, _, ct) => download?.Invoke(ct) ?? Task.FromResult<(string, ReadOnlyMemory<byte>)>(("image/png", Png)),
            path =>
            {
                _gate = path;
                if (path is not null)
                    _shown.TrySetResult();
                return true;
            }, _desktop, _diagnostics.Add);

    private async Task ObserveAndWaitForGate(WorkstationWallpaper wallpaper, WorkstationWallpaperSnapshot assignment,
        CancellationToken token)
    {
        _shown = new(TaskCreationOptions.RunContinuationsAsynchronously);
        wallpaper.Observe(Device, assignment, token);
        await _shown.Task.WaitAsync(token);
        await Dispatcher.UIThread.InvokeAsync(() => { }, DispatcherPriority.Background);
    }

    public void Dispose() => _directory.Delete(recursive: true);

    private sealed class FakeDesktop : IWallpaperDesktop
    {
        public string? Current { get; set; }
        public bool Unavailable { get; set; }
        public bool FailAfterWrite { get; set; }
        public Action? OnWrite { get; set; }
        public List<string> Writes { get; } = [];

        public bool TryApply(string path, Action beforeWrite)
        {
            if (Unavailable)
                return false;
            beforeWrite();
            Writes.Add(path);
            Current = path;
            OnWrite?.Invoke();
            if (FailAfterWrite)
                throw new COMException(@"Interrupted desktop write: C:\Users\SECRET\wallpaper.png token=SECRET",
                    unchecked((int)0x80070005));
            return true;
        }
    }
}
