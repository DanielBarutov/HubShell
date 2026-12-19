using System.ComponentModel;
using System.Runtime.InteropServices;
using System.Runtime.Versioning;
using System.Security.AccessControl;
using System.Security.Principal;
using Microsoft.Win32.SafeHandles;

namespace GameClub.Client.Windows;

[SupportedOSPlatform("windows")]
internal static class WindowsDesktopAclPlatform
{
    private const FileSystemRights DesktopWrites = FileSystemRights.Write |
        FileSystemRights.Delete | FileSystemRights.DeleteSubdirectoriesAndFiles;

    internal static DesktopAclEntry CaptureDesktopAcl(string path, SecurityIdentifier user)
    {
        var directory = new DirectoryInfo(path);
        var acl = directory.GetAccessControl(AccessControlSections.Access);
        var original = acl.GetSecurityDescriptorSddlForm(AccessControlSections.Access);
        acl.AddAccessRule(new FileSystemAccessRule(user, DesktopWrites,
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

    internal static void SetDesktopAcl(DesktopAclEntry entry, bool apply)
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
}
