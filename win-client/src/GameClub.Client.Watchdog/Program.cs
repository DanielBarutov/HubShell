using System.Runtime.Versioning;
using System.ServiceProcess;
using GameClub.Client.Windows;
using GameClub.Client.Infrastructure;
using GameClub.Client.Infrastructure.Updates;

namespace GameClub.Client.Watchdog;

[SupportedOSPlatform("windows")]
internal static class Program
{
    public static int Main(string[] args)
    {
        if (args.Length > 0)
        {
            try
            {
                if (args.Length == 4 && args[0] == "--configure-updater")
                    WindowsUpdaterSettings.Configure(AppContext.BaseDirectory, args[1], args[2], args[3]);
                else if (args.Length == 1 && args[0] == "--validate-updater-config")
                    _ = WindowsUpdaterSettings.Load(AppContext.BaseDirectory)?.DecryptSecret()
                        ?? throw new InvalidDataException("Updater configuration is missing");
                else throw new ArgumentException("Unsupported watchdog arguments");
                return 0;
            }
            catch (Exception error)
            {
                Console.Error.WriteLine("Updater configuration failed: " + error.GetType().Name);
                return 1;
            }
        }
        var origin = DeploymentSettings.ServerAddress;
        var key = ClientReleaseSource.EmbeddedPublicKey();
        Action onStart = WindowsServiceUpdateBootstrap.OnServiceStart;
        var service = origin is not null && key is not null
            ? new ClientWatchdogService(beforeFirstLaunch: (session, token) =>
                StartupClientUpdate.RunWithStartupRetriesAsync(
                    attemptToken => WindowsStartupUpdate.RunAsync(origin, key, session, attemptToken),
                    Task.Delay, token),
                whileRunning: (session, token) => WindowsStartupUpdate.CheckManualAsync(origin, key, session, token),
                onStart: onStart)
            : new ClientWatchdogService(WindowsClientUpdateRuntime.RunAsync,
                WindowsClientUpdateRuntime.RequiresRecovery(), onStart: onStart);
        ServiceBase.Run(service);
        return 0;
    }
}
