using System.ComponentModel;
using System.Diagnostics;
using System.Runtime.InteropServices;
using System.Runtime.Versioning;
using System.Security.AccessControl;
using System.Security.Principal;
using System.Text.Json;
using Microsoft.Win32;
using Microsoft.Win32.SafeHandles;

namespace GameClub.Client.Windows;

[SupportedOSPlatform("windows8.0")]
internal static class WindowsRestrictionsPlatform
{
    internal const string Chrome = @"Software\Policies\Google\Chrome";
    private const string Layout = @"Software\Microsoft\Windows\Shell\Bags\1\Desktop";
    private const FileSystemRights DesktopWrites = FileSystemRights.Write |
        FileSystemRights.Delete | FileSystemRights.DeleteSubdirectoriesAndFiles;

    internal sealed record Value(RegistryValueKind Kind, JsonElement Data);
    internal sealed record Policy(string Key, string Name, Value? Original, Value Desired);
    internal sealed record DesktopAcl(string Path, string Original, string Restricted);

    internal static Value? ReadValue(RegistryKey? key, string name)
    {
        var data = key?.GetValue(name, null, RegistryValueOptions.DoNotExpandEnvironmentNames);
        return data is null ? null : new Value(key!.GetValueKind(name), JsonSerializer.SerializeToElement(data));
    }

    internal static bool Matches(Value? left, Value? right) => left?.Kind == right?.Kind
        && left?.Data.GetRawText() == right?.Data.GetRawText();

    internal static void WriteValue(RegistryKey key, string name, Value? value)
    {
        if (value is null)
        {
            key.DeleteValue(name, throwOnMissingValue: false);
            return;
        }
        object data = value.Kind switch
        {
            RegistryValueKind.String or RegistryValueKind.ExpandString => value.Data.GetString()!,
            RegistryValueKind.DWord => value.Data.GetInt32(),
            RegistryValueKind.QWord => value.Data.GetInt64(),
            RegistryValueKind.Binary or RegistryValueKind.None => value.Data.GetBytesFromBase64(),
            RegistryValueKind.MultiString => value.Data.Deserialize<string[]>()!,
            _ => throw new InvalidDataException("Unsupported registry value"),
        };
        key.SetValue(name, data, value.Kind);
    }

    internal static void SetPolicy(Policy policy, bool apply)
    {
        using var machine = Registry.LocalMachine.OpenSubKey(policy.Key);
        if (apply && ReadValue(machine, policy.Name) is { } machineValue &&
            !Matches(machineValue, policy.Desired))
            throw new InvalidOperationException($"Conflicting machine policy: {policy.Name}");
        using var key = Registry.CurrentUser.CreateSubKey(policy.Key);
        var current = ReadValue(key, policy.Name);
        var target = apply ? policy.Desired : policy.Original;
        if (Matches(current, target))
            return;
        if (!Matches(current, apply ? policy.Original : policy.Desired))
            throw new InvalidOperationException($"Policy was changed outside HubShell: {policy.Name}");
        WriteValue(key, policy.Name, target);
        key.Flush();
    }

    internal static DesktopAcl CaptureDesktopAcl(string path)
    {
        var directory = new DirectoryInfo(path);
        var acl = directory.GetAccessControl(AccessControlSections.Access);
        var original = acl.GetSecurityDescriptorSddlForm(AccessControlSections.Access);
        using var identity = WindowsIdentity.GetCurrent();
        acl.AddAccessRule(new FileSystemAccessRule(
            identity.User!, DesktopWrites,
            InheritanceFlags.ContainerInherit | InheritanceFlags.ObjectInherit,
            PropagationFlags.None, AccessControlType.Deny));
        return new(path, original, acl.GetSecurityDescriptorSddlForm(AccessControlSections.Access));
    }

    internal static bool DesktopIsReadOnly(string path)
    {
        if (string.IsNullOrWhiteSpace(path))
            throw new DirectoryNotFoundException("Windows desktop path is unavailable");
        var attributes = File.GetAttributes(path);
        if ((attributes & FileAttributes.ReparsePoint) != 0)
            throw new IOException("Windows desktop is redirected");
        if (CanWrite(path, isDirectory: true))
            return false;
        var options = new EnumerationOptions
        {
            RecurseSubdirectories = true,
            IgnoreInaccessible = false,
            AttributesToSkip = FileAttributes.ReparsePoint,
        };
        return new DirectoryInfo(path).EnumerateFileSystemInfos("*", options)
            .All(item => !CanWrite(item.FullName, item is DirectoryInfo));
    }

    private static bool CanWrite(string path, bool isDirectory)
    {
        foreach (var right in new[] { 2u, 4u, 16u, 256u, 65536u, isDirectory ? 64u : 0u })
        {
            if (right == 0)
                continue;
            using var handle = CreateFile(path, right, 7, IntPtr.Zero, 3,
                0x02200000, IntPtr.Zero);
            if (!handle.IsInvalid)
                return true;
            var error = Marshal.GetLastPInvokeError();
            if (error != 5)
                throw new Win32Exception(error);
        }
        return false;
    }

    [DllImport("kernel32.dll", EntryPoint = "CreateFileW", CharSet = CharSet.Unicode, SetLastError = true)]
    private static extern SafeFileHandle CreateFile(string path, uint access, uint share,
        IntPtr securityAttributes, uint disposition, uint flags, IntPtr template);

    internal static void SetDesktopAcl(DesktopAcl entry, bool apply)
    {
        var directory = new DirectoryInfo(entry.Path);
        var acl = directory.GetAccessControl(AccessControlSections.Access);
        var current = acl.GetSecurityDescriptorSddlForm(AccessControlSections.Access);
        var target = apply ? entry.Restricted : entry.Original;
        if (current == target)
            return;
        if (current != (apply ? entry.Original : entry.Restricted))
            throw new InvalidOperationException("Desktop permissions were changed outside HubShell");
        acl.SetSecurityDescriptorSddlForm(target, AccessControlSections.Access);
        directory.SetAccessControl(acl);
    }

    internal static Dictionary<string, Value> CaptureLayout()
    {
        using var key = Registry.CurrentUser.OpenSubKey(Layout);
        if (key is null || key.ValueCount == 0)
            throw new InvalidOperationException("Explorer has not saved the desktop layout");
        return key.GetValueNames().ToDictionary(name => name, name => ReadValue(key, name)!);
    }

    internal static void RestoreLayout(Dictionary<string, Value> layout)
    {
        using var key = Registry.CurrentUser.CreateSubKey(Layout);
        try
        {
            // A running Explorer can save its old layout over the restored values.
            CloseProcesses("explorer");
            foreach (var name in key.GetValueNames())
                if (!layout.ContainsKey(name))
                    key.DeleteValue(name);
            foreach (var (name, value) in layout)
                WriteValue(key, name, value);
            key.Flush();
        }
        finally
        {
            using var explorer = Process.Start(Path.Combine(
                Environment.GetFolderPath(Environment.SpecialFolder.Windows), "explorer.exe"));
        }
    }

    internal static void CloseProcesses(string name)
    {
        using var current = Process.GetCurrentProcess();
        var processes = Process.GetProcessesByName(name);
        try
        {
            foreach (var process in processes)
            {
                if (process.HasExited || process.SessionId != current.SessionId)
                    continue;
                try { process.Kill(); }
                catch (InvalidOperationException) when (process.HasExited) { }
            }
            foreach (var process in processes)
                if (!process.HasExited && process.SessionId == current.SessionId && !process.WaitForExit(2000))
                    throw new IOException($"Could not close {name}");
        }
        finally
        {
            foreach (var process in processes)
                process.Dispose();
        }
        if (name != "chrome")
            return;
        var remaining = Process.GetProcessesByName(name);
        try
        {
            if (remaining.Any(process => !process.HasExited && process.SessionId == current.SessionId))
                throw new IOException("Chrome restarted during profile cleanup");
        }
        finally
        {
            foreach (var process in remaining)
                process.Dispose();
        }
    }

    internal static void RefreshPolicies()
    {
        if (SendMessageTimeout(new IntPtr(0xffff), 0x001a, IntPtr.Zero,
            "Policy", 2, 200, out _) == IntPtr.Zero)
        {
            var error = Marshal.GetLastPInvokeError();
            if (error is not (0 or 1460))
                throw new Win32Exception(error);
        }
    }

    [DllImport("user32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    private static extern IntPtr SendMessageTimeout(IntPtr window, uint message, IntPtr wParam,
        string setting, uint flags, uint timeout, out IntPtr result);
}
