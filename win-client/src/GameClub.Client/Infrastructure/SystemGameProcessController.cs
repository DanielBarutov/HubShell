using System.Diagnostics;
using GameClub.Client.Application.Ports;

namespace GameClub.Client.Infrastructure;

public sealed class SystemGameProcessController : IGameProcessController
{
    private static readonly TimeSpan ExitWaitTimeout = TimeSpan.FromSeconds(10);

    public async Task TerminateAsync(string processName, CancellationToken cancellationToken = default)
    {
        var name = Normalize(processName);
        if (name.Length == 0)
        {
            return;
        }

        Exception? failure = null;
        foreach (var process in Process.GetProcessesByName(name))
        {
            using (process)
            {
                try
                {
                    cancellationToken.ThrowIfCancellationRequested();
                    if (process.HasExited)
                    {
                        continue;
                    }
                    process.Kill(entireProcessTree: true);
                    var deadline = DateTimeOffset.UtcNow + ExitWaitTimeout;
                    while (!process.HasExited)
                    {
                        if (DateTimeOffset.UtcNow >= deadline)
                        {
                            throw new InvalidOperationException(
                                $"Process '{name}' did not exit within {ExitWaitTimeout.TotalSeconds} seconds");
                        }
                        await Task.Delay(100, cancellationToken);
                    }
                }
                catch (OperationCanceledException)
                {
                    throw;
                }
                catch (InvalidOperationException) when (process.HasExited)
                {
                    // Процесс завершился между проверкой и Kill.
                }
                catch (Exception error)
                {
                    failure ??= error;
                }
            }
        }

        if (failure is not null)
        {
            throw new InvalidOperationException($"Failed to terminate process '{name}': {failure.Message}", failure);
        }
    }

    public Task<bool> AnyRunningAsync(IReadOnlyList<string> processNames, CancellationToken cancellationToken = default)
    {
        cancellationToken.ThrowIfCancellationRequested();
        foreach (var rawName in processNames)
        {
            var name = Normalize(rawName);
            if (name.Length == 0)
            {
                continue;
            }
            foreach (var process in Process.GetProcessesByName(name))
            {
                using (process)
                {
                    try
                    {
                        if (!process.HasExited)
                        {
                            return Task.FromResult(true);
                        }
                    }
                    catch (InvalidOperationException)
                    {
                        // Процесс исчез во время проверки.
                    }
                }
            }
        }
        return Task.FromResult(false);
    }

    private static string Normalize(string processName)
    {
        var name = processName.Trim();
        return name.EndsWith(".exe", StringComparison.OrdinalIgnoreCase)
            ? name[..^4]
            : name;
    }
}
