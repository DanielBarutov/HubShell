using System.ComponentModel;
using System.IO.Pipes;
using System.Runtime.InteropServices;
using System.Runtime.Versioning;
using System.Security.Principal;
using System.Text.Json;
using Microsoft.Win32;
using Microsoft.Win32.SafeHandles;

namespace GameClub.Client.Windows;

// The GUI sends policy intents to the LocalSystem watchdog: HKCU policy keys are not writable by users.
[SupportedOSPlatform("windows8.0")]
internal static class WindowsRestrictionPolicyClient
{
    internal static void Set(string key, string name, WindowsRestrictionsPlatform.Value value)
    {
        var request = value.Kind switch
        {
            RegistryValueKind.DWord => new PolicyWriteRequest(WindowsRestrictionPolicyProtocol.Version,
                key, name, "dword", value.Data.GetInt32(), null),
            RegistryValueKind.String => new PolicyWriteRequest(WindowsRestrictionPolicyProtocol.Version,
                key, name, "string", null, value.Data.GetString()),
            _ => throw new InvalidDataException("Unsupported registry value"),
        };
        Apply(name, request);
    }

    internal static void Delete(string key, string name) =>
        Apply(name, new PolicyWriteRequest(WindowsRestrictionPolicyProtocol.Version, key, name, null, null, null));

    private static void Apply(string name, PolicyWriteRequest request)
    {
        var result = Task.Run(() => SendAsync(request)).GetAwaiter().GetResult();
        if (result.Ok)
            return;
        switch (result.Reason)
        {
            case "access_denied":
                throw new UnauthorizedAccessException($"Access denied to restriction policy: {name}");
            case "policy_conflict":
                throw new InvalidOperationException($"Conflicting machine policy: {name}");
            case "windows_error" when result.Win32 != 0:
                throw new Win32Exception(result.Win32);
            default:
                throw new InvalidOperationException($"Restriction policy operation failed: {name}");
        }
    }

    private static async Task<PolicyWriteResult> SendAsync(PolicyWriteRequest request)
    {
        using var timeout = new CancellationTokenSource(TimeSpan.FromSeconds(10));
        try
        {
            await using var pipe = new NamedPipeClientStream(".", WindowsRestrictionPolicyProtocol.PipeName,
                PipeDirection.InOut, PipeOptions.Asynchronous, TokenImpersonationLevel.Identification);
            await pipe.ConnectAsync(5000, timeout.Token);
            VerifyServer(pipe);
            using var writer = new StreamWriter(pipe, new System.Text.UTF8Encoding(false),
                WindowsRestrictionPolicyProtocol.MaxLineLength, leaveOpen: true);
            await writer.WriteLineAsync(JsonSerializer.Serialize(request,
                WindowsRestrictionPolicyProtocol.Json).AsMemory(), timeout.Token);
            await writer.FlushAsync(timeout.Token);
            var line = await WindowsRestrictionPolicyProtocol.ReadLineAsync(pipe, timeout.Token);
            if (!WindowsRestrictionPolicyProtocol.TryParseResult(line, out var result))
                throw new InvalidDataException("Invalid restriction policy reply");
            return result;
        }
        catch (Exception error)
        {
            throw new IOException("Restriction policy service is unavailable", error);
        }
    }

    private static void VerifyServer(NamedPipeClientStream pipe)
    {
        if (!GetNamedPipeServerProcessId(pipe.SafePipeHandle, out var processId))
            throw new Win32Exception(Marshal.GetLastWin32Error());
        if (processId == 0)
            throw new InvalidOperationException("Restriction policy pipe is not owned by the watchdog service");
        if (!GetNamedPipeServerSessionId(pipe.SafePipeHandle, out var sessionId))
            throw new Win32Exception(Marshal.GetLastWin32Error());
        if (sessionId != 0)
            throw new InvalidOperationException("Restriction policy pipe is not owned by the watchdog service");
        // The image path is not read: an ordinary user cannot inspect a LocalSystem process's module;
        // the service validates the client identity instead.
    }

    [DllImport("kernel32.dll", SetLastError = true)]
    [return: MarshalAs(UnmanagedType.Bool)]
    private static extern bool GetNamedPipeServerProcessId(SafePipeHandle pipe, out uint processId);

    [DllImport("kernel32.dll", SetLastError = true)]
    [return: MarshalAs(UnmanagedType.Bool)]
    private static extern bool GetNamedPipeServerSessionId(SafePipeHandle pipe, out uint sessionId);
}
