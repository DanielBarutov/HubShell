using System.ComponentModel;
using System.Diagnostics;
using System.IO.Pipes;
using System.Runtime.InteropServices;
using System.Runtime.Versioning;
using System.Security.Principal;
using System.Text.Json;
using Microsoft.Win32.SafeHandles;

namespace GameClub.Client.Windows;

// The GUI only sends intent; the watchdog validates the console user and owns the ACL.
[SupportedOSPlatform("windows")]
internal static class WindowsDesktopAclClient
{
    internal static async Task<DesktopAclResult> SyncAsync(bool readOnlyDesktop, bool lifted,
        DateTimeOffset? liftUntil, CancellationToken token)
    {
        using var timeout = CancellationTokenSource.CreateLinkedTokenSource(token);
        timeout.CancelAfter(TimeSpan.FromSeconds(10));
        try
        {
            await using var pipe = new NamedPipeClientStream(".", WindowsDesktopAclProtocol.PipeName,
                PipeDirection.InOut, PipeOptions.Asynchronous, TokenImpersonationLevel.Identification);
            await pipe.ConnectAsync(5000, timeout.Token);
            VerifyServer(pipe);
            using var writer = new StreamWriter(pipe, new System.Text.UTF8Encoding(false),
                WindowsDesktopAclProtocol.MaxLineLength, leaveOpen: true);
            var request = new DesktopAclRequest(WindowsDesktopAclProtocol.Version, readOnlyDesktop,
                lifted, lifted ? liftUntil : null);
            await writer.WriteLineAsync(JsonSerializer.Serialize(request,
                WindowsDesktopAclProtocol.Json).AsMemory(), timeout.Token);
            await writer.FlushAsync(timeout.Token);
            var line = await WindowsDesktopAclProtocol.ReadLineAsync(pipe, timeout.Token);
            if (!WindowsDesktopAclProtocol.TryParseResult(line, out var result))
                throw new InvalidDataException("Invalid desktop ACL reply");
            return result;
        }
        catch (OperationCanceledException) when (token.IsCancellationRequested)
        {
            throw;
        }
        catch (Exception error)
        {
            throw new IOException("Desktop ACL service is unavailable", error);
        }
    }

    private static void VerifyServer(NamedPipeClientStream pipe)
    {
        if (!GetNamedPipeServerProcessId(pipe.SafePipeHandle, out var processId))
            throw new Win32Exception(Marshal.GetLastWin32Error());
        using var process = Process.GetProcessById(checked((int)processId));
        if (process.SessionId != 0)
            throw new InvalidOperationException("Desktop ACL pipe is not owned by the watchdog service");
        var directory = AppContext.BaseDirectory;
        var image = process.MainModule?.FileName;
        // HubShell.exe --watchdog-service is the legacy host of the same service.
        if (!string.Equals(image, Path.Combine(directory, "HubShell.Watchdog.exe"), StringComparison.OrdinalIgnoreCase)
            && !string.Equals(image, Path.Combine(directory, "HubShell.exe"), StringComparison.OrdinalIgnoreCase))
            throw new InvalidOperationException("Desktop ACL pipe is not owned by the installed watchdog");
    }

    [DllImport("kernel32.dll", SetLastError = true)]
    [return: MarshalAs(UnmanagedType.Bool)]
    private static extern bool GetNamedPipeServerProcessId(SafePipeHandle pipe, out uint processId);
}
