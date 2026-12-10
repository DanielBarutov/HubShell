namespace GameClub.Client.Windows;

internal static class ClientProcessRecovery
{
    internal const string ManagedLaunchArgument = "--watchdog-launch";

    internal static bool ShouldUseWatchdog(string[] args, bool installed, bool consoleSession) =>
        args.Length == 0 && installed && consoleSession;

    public static string ClientExecutable(string installationDirectory) =>
        Path.Combine(installationDirectory, "HubShell.exe");

    public static bool RestoreIfMissing(uint? sessionId, Func<uint, bool> isRunning, Action<uint> launch)
    {
        if (sessionId is not uint session || session == 0 || isRunning(session))
        {
            return false;
        }
        launch(session);
        return true;
    }
}
