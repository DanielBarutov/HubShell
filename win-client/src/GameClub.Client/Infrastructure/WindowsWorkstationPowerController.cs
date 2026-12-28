using GameClub.Client.Application.Ports;
using GameClub.Client.Domain;

namespace GameClub.Client.Infrastructure;

public sealed class WindowsWorkstationPowerController : IWorkstationPowerController
{
    public CommandExecutionResult ScheduleRestart() =>
        RunShutdown("/r /t 5 /d p:0:0", "Перезапуск Windows запланирован через 5 секунд");

    public CommandExecutionResult RestartNow() =>
        RunShutdown("/r /t 0 /d p:0:0", "Перезапуск Windows запущен");

    private static CommandExecutionResult RunShutdown(string arguments, string successMessage)
    {
        if (!OperatingSystem.IsWindows())
        {
            return new CommandExecutionResult(false, "Перезапуск доступен только в Windows");
        }

        try
        {
            using var process = System.Diagnostics.Process.Start(new System.Diagnostics.ProcessStartInfo
            {
                FileName = "shutdown.exe",
                Arguments = arguments,
                UseShellExecute = false,
                CreateNoWindow = true,
            });
            if (process is null || !process.WaitForExit(2000) || process.ExitCode != 0)
            {
                return new CommandExecutionResult(false, "Windows не подтвердила перезапуск");
            }
            return new CommandExecutionResult(true, successMessage);
        }
        catch (Exception error) when (error is System.ComponentModel.Win32Exception or InvalidOperationException)
        {
            return new CommandExecutionResult(false, "Не удалось запланировать перезапуск Windows");
        }
    }
}
