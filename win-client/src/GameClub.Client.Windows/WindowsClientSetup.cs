using System.Diagnostics;
using System.Runtime.InteropServices;
using System.Runtime.Versioning;
using System.Security.Principal;
using System.ServiceProcess;
using GameClub.Client.Infrastructure;
using GameClub.Client.Infrastructure.Updates;
using Microsoft.Win32;

namespace GameClub.Client.Windows;

[SupportedOSPlatform("windows")]
internal static class WindowsClientSetup
{
    internal const string ElevatedArgument = "--install-client";
    private const string ServiceName = "HubShell.Watchdog";
    private const string ServiceFile = ServiceName + ".exe";
    private const string SettingsFile = "server.ini";

    private static string InstallDirectory =>
        Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.ProgramFiles), "HubShell");

    internal static bool UseRunningWatchdog(string[] args)
    {
        if (args.Length != 0) return false;
        using var process = Process.GetCurrentProcess();
        if (!ClientProcessRecovery.ShouldUseWatchdog(args,
            Path.TrimEndingDirectorySeparator(AppContext.BaseDirectory).Equals(InstallDirectory, StringComparison.OrdinalIgnoreCase),
            ClientWatchdogService.ConsoleSessionId == process.SessionId))
            return false;

        try
        {
            using var service = new ServiceController(ServiceName);
            return service.Status is ServiceControllerStatus.Running or ServiceControllerStatus.StartPending;
        }
        catch (InvalidOperationException)
        {
            return false;
        }
    }

    internal static bool HandleStartup(string[] args)
    {
        var elevated = args.Contains(ElevatedArgument, StringComparer.Ordinal);
        var source = Path.TrimEndingDirectorySeparator(AppContext.BaseDirectory);
        if (!elevated && (source.Equals(InstallDirectory, StringComparison.OrdinalIgnoreCase)
            || File.Exists(Path.Combine(source, ".gameclub-installation"))
            || !File.Exists(Path.Combine(source, ServiceFile))))
        {
            return false;
        }

        try
        {
            if (elevated)
            {
                Install(source);
            }
            else
            {
                if (!File.Exists(Path.Combine(source, SettingsFile)))
                    throw new InvalidOperationException("Поместите server.ini рядом с HubShell.exe.");
                using var process = Process.Start(new ProcessStartInfo(Environment.ProcessPath!)
                {
                    Arguments = ElevatedArgument,
                    UseShellExecute = true,
                    Verb = "runas",
                });
            }
        }
        catch (System.ComponentModel.Win32Exception error) when (!elevated && error.NativeErrorCode == 1223)
        {
            // The user cancelled UAC.
        }
        catch (Exception error)
        {
            MessageBoxW(IntPtr.Zero, error.Message, "Установка HubShell", 0x10);
            Environment.ExitCode = 1;
        }
        return true;
    }

    private static void Install(string source)
    {
        using var identity = WindowsIdentity.GetCurrent();
        if (!new WindowsPrincipal(identity).IsInRole(WindowsBuiltInRole.Administrator))
            throw new InvalidOperationException("Для установки HubShell требуются права администратора.");

        using var installLock = new Mutex(false, @"Global\HubShell.Setup");
        if (!installLock.WaitOne(0))
            throw new InvalidOperationException("Установка HubShell уже выполняется.");

        var destination = InstallDirectory;
        var command = $"\"{Path.Combine(destination, ServiceFile)}\"";
        using var registered = Registry.LocalMachine.OpenSubKey($@"SYSTEM\CurrentControlSet\Services\{ServiceName}");
        string? legacyDirectory = null;
        if (registered is not null)
        {
            if (!string.Equals(registered.GetValue("ObjectName") as string, "LocalSystem", StringComparison.OrdinalIgnoreCase))
                throw new InvalidOperationException("Служба HubShell должна работать от LocalSystem.");

            var image = registered.GetValue("ImagePath") as string;
            if (!string.Equals(image, command, StringComparison.OrdinalIgnoreCase))
            {
                legacyDirectory = FindLegacyDirectory(image);
                RequireRealDirectory(legacyDirectory);
                if (new ClientUpdateStateStore(legacyDirectory).Read()?.Blocked == true)
                    throw new InvalidOperationException("Сначала завершите начатое обновление старого клиента.");
            }
        }

        if (registered is null || legacyDirectory is not null)
        {
            if (Directory.Exists(destination))
                throw new InvalidOperationException("Папка HubShell уже существует без зарегистрированной службы.");

            // Stage on the destination volume so publication is a single directory rename.
            var stagePath = destination + "." + Guid.NewGuid().ToString("N");
            Directory.CreateDirectory(stagePath);
            try
            {
                RunSystemTool("icacls.exe", stagePath, "/inheritance:r", "/grant:r",
                    "*S-1-5-18:(OI)(CI)F", "*S-1-5-32-544:(OI)(CI)F", "*S-1-5-32-545:(OI)(CI)RX");
                foreach (var name in new[] { "HubShell.exe", ServiceFile })
                {
                    using var input = File.OpenRead(Path.Combine(source, name));
                    using var output = File.Create(Path.Combine(stagePath, name));
                    input.CopyTo(output);
                }
                var configuration = Path.Combine(stagePath, SettingsFile);
                if (legacyDirectory is null)
                    CopyConfiguration(Path.Combine(source, SettingsFile), configuration);
                else
                    File.WriteAllText(configuration, DeploymentSettings.MigrationConfiguration(Path.Combine(legacyDirectory, SettingsFile)));
                _ = DeploymentSettings.LoadConfiguration(configuration);
                RunSystemTool("icacls.exe", stagePath, "/setowner", "*S-1-5-32-544", "/T", "/Q");
                Directory.Move(stagePath, destination);
                try
                {
                    RunSystemTool("sc.exe", registered is null ? "create" : "config",
                        ServiceName, "binPath=", command, "start=", "auto");
                }
                catch
                {
                    Directory.Move(destination, stagePath);
                    throw;
                }
            }
            finally
            {
                if (Directory.Exists(stagePath))
                    Directory.Delete(stagePath, recursive: true);
            }
        }

        if ((File.GetAttributes(destination) & FileAttributes.ReparsePoint) != 0 ||
            new[] { "HubShell.exe", ServiceFile, SettingsFile }.Any(name =>
            {
                var file = Path.Combine(destination, name);
                return !File.Exists(file) || (File.GetAttributes(file) & FileAttributes.ReparsePoint) != 0;
            }))
        {
            throw new InvalidOperationException("В папке HubShell отсутствуют файлы комплекта или обнаружены ссылки.");
        }

        RunSystemTool("sc.exe", "failure", ServiceName, "reset=", "86400",
            "actions=", "restart/5000/restart/15000/restart/60000");

        if (legacyDirectory is not null)
        {
            MessageBoxW(IntPtr.Zero,
                "Новый комплект установлен. Перезагрузите свободный ПК для перехода на новую версию.",
                "Установка HubShell", 0x40);
            return;
        }

        using var service = new ServiceController(ServiceName);
        if (service.Status == ServiceControllerStatus.Stopped)
            service.Start();
        service.WaitForStatus(ServiceControllerStatus.Running, TimeSpan.FromSeconds(20));
    }

    private static string FindLegacyDirectory(string? image)
    {
        var programFiles = Environment.GetFolderPath(Environment.SpecialFolder.ProgramFiles);
        foreach (var path in new[] { @"C:\GameClub", Path.Combine(programFiles, "GameClub", "Client") })
        {
            var service = $"\"{Path.Combine(path, ServiceFile)}\"";
            var embedded = $"\"{Path.Combine(path, "HubShell.exe")}\" --watchdog-service";
            if (string.Equals(image, service, StringComparison.OrdinalIgnoreCase)
                || string.Equals(image, embedded, StringComparison.OrdinalIgnoreCase))
                return path;
        }
        throw new InvalidOperationException("Служба HubShell уже зарегистрирована в неподдерживаемом каталоге.");
    }

    private static void RequireRealDirectory(string directory)
    {
        for (var path = new DirectoryInfo(directory); path is not null; path = path.Parent)
        {
            if (!path.Exists || (path.Attributes & FileAttributes.ReparsePoint) != 0)
                throw new InvalidOperationException("Каталог прежней установки содержит недоступный путь или ссылку.");
        }
        var configuration = Path.Combine(directory, SettingsFile);
        if (!File.Exists(configuration) || (File.GetAttributes(configuration) & FileAttributes.ReparsePoint) != 0)
            throw new InvalidOperationException("Не найден обычный server.ini прежней установки.");
    }

    private static void CopyConfiguration(string source, string destination)
    {
        using var input = File.OpenRead(source);
        using var output = File.Create(destination);
        input.CopyTo(output);
    }

    private static void RunSystemTool(string name, params string[] arguments)
    {
        var start = new ProcessStartInfo(Path.Combine(Environment.SystemDirectory, name))
        {
            CreateNoWindow = true,
            UseShellExecute = false,
        };
        foreach (var argument in arguments)
            start.ArgumentList.Add(argument);
        using var process = Process.Start(start) ?? throw new InvalidOperationException(name);
        process.WaitForExit();
        if (process.ExitCode != 0)
            throw new InvalidOperationException($"Установка HubShell: {name}, код {process.ExitCode}.");
    }

    [DllImport("user32.dll", CharSet = CharSet.Unicode, ExactSpelling = true)]
    private static extern int MessageBoxW(IntPtr owner, string text, string caption, uint type);
}
