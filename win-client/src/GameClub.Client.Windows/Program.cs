using Avalonia;
using System.Runtime.Versioning;
using GameClub.Client.Application;
using GameClub.Client.Avalonia;
using GameClub.Client.Avalonia.Hosting;
using GameClub.Client.Infrastructure;
using GameClub.Client.Infrastructure.Updates;

namespace GameClub.Client.Windows;

[SupportedOSPlatform("windows8.0")]
internal static class Program
{
    [STAThread]
    public static void Main(string[] args)
    {
        if (args.Contains("--watchdog-service", StringComparer.Ordinal))
        {
            System.ServiceProcess.ServiceBase.Run(new ClientWatchdogService());
            return;
        }
        if (WindowsClientSetup.HandleStartup(args) || WindowsClientSetup.UseRunningWatchdog(args))
            return;

        var preflight = args.Length is 1 or 2 && args[0] == "--update-preflight";
        Guid? preflightAttempt = null;
        if (preflight && args.Length == 2 && Guid.TryParseExact(args[1], "N", out var parsedAttempt))
            preflightAttempt = parsedAttempt;
        using var instance = new Mutex(true, @"Local\HubShell.Client", out var firstInstance);
        if (!firstInstance)
        {
            if (preflight) Environment.ExitCode = 1;
            return;
        }
        if (preflight)
        {
            ClientLog.Initialize("windows-update-preflight");
            UpdatePreflightResult outcome;
            try
            {
                outcome = WindowsUpdatePreflight.CheckAsync().GetAwaiter().GetResult();
            }
            catch (Exception error)
            {
                ClientLog.Exception("update.preflight", error, "preflight failed");
                outcome = new(UpdatePreflight.PreflightFailed, UpdateDetail.Error(error));
            }
            if (preflightAttempt is { } attemptId)
            {
                try
                {
                    UpdateIpcProtocol.WritePreflight(AppContext.BaseDirectory, new PreflightDiagnostics(
                        attemptId.ToString("N"),
                        outcome.Reason is null ? UpdatePreflight.Current : UpdatePreflight.Deferred,
                        outcome.Reason, outcome.Detail));
                }
                catch (Exception error) when (error is IOException or InvalidDataException or UnauthorizedAccessException)
                {
                    ClientLog.Warning("update.preflight", $"write_failed error={error.GetType().Name}");
                }
            }
            Environment.ExitCode = UpdatePreflight.ToExitCode(outcome.Reason);
            return;
        }

        ClientLog.Initialize("windows");
        ClientLog.Info("startup", $"arguments={args.Length} log={ClientLog.FilePath}");
        NvidiaColorReset.Reset();
        StartupDiagnostics.Info($"Avalonia Windows startup: PID={Environment.ProcessId}");
        AppDomain.CurrentDomain.UnhandledException += (_, eventArgs) =>
        {
            if (eventArgs.ExceptionObject is Exception error)
            {
                ClientLog.Exception("unhandled", error, "appdomain exception");
                StartupDiagnostics.Error("Unhandled AppDomain exception", error);
            }
        };
        TaskScheduler.UnobservedTaskException += (_, eventArgs) =>
        {
            ClientLog.Exception("unhandled", eventArgs.Exception, "unobserved task exception");
            StartupDiagnostics.Error("Unobserved task exception", eventArgs.Exception);
            eventArgs.SetObserved();
        };

        try
        {
            AvaloniaClientHostFactory.Configure(static () => new WindowsClientHost());
            AppBuilder.Configure<App>()
                .UsePlatformDetect()
                .LogToTrace()
                .StartWithClassicDesktopLifetime(args is [ClientProcessRecovery.ManagedLaunchArgument] ? [] : args);
        }
        catch (Exception error)
        {
            ClientLog.Exception("startup", error, "avalonia lifetime failed");
            StartupDiagnostics.Error("Avalonia Windows startup failed", error);
            throw;
        }
    }
}
