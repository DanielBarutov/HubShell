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
    internal static DesktopAclEntry CaptureDesktopAcl(string path, SecurityIdentifier user)
    {
        var directory = new DirectoryInfo(path);
        var original = directory.GetAccessControl(AccessControlSections.Access)
            .GetSecurityDescriptorSddlForm(AccessControlSections.Access);
        return new(path, original, WindowsDesktopAclSddl.Restricted(original, user.Value));
    }

    internal static bool DesktopIsReadOnly(string path, Action<string>? reportWritable = null)
    {
        if (string.IsNullOrWhiteSpace(path))
            throw new DirectoryNotFoundException("Windows desktop path is unavailable");
        var attributes = File.GetAttributes(path);
        if ((attributes & FileAttributes.ReparsePoint) != 0)
            throw new IOException("Windows desktop is redirected");
        if (FindWritableRight(path, isDirectory: true, isDesktopRoot: true, out var right))
        {
            reportWritable?.Invoke($"target=root right={right} win32=0");
            return false;
        }
        var options = new EnumerationOptions
        {
            RecurseSubdirectories = true,
            IgnoreInaccessible = false,
            AttributesToSkip = FileAttributes.ReparsePoint,
        };
        foreach (var item in new DirectoryInfo(path).EnumerateFileSystemInfos("*", options))
        {
            if (!FindWritableRight(item.FullName, item is DirectoryInfo, isDesktopRoot: false, out right))
                continue;
            reportWritable?.Invoke($"target=child right={right} win32=0");
            return false;
        }
        return true;
    }

    private static bool FindWritableRight(string path, bool isDirectory, bool isDesktopRoot, out uint writableRight)
    {
        foreach (var right in new[] { 2u, 4u, 16u, 256u, 65536u, isDirectory ? 64u : 0u })
        {
            // The parent's FILE_DELETE_CHILD grants DELETE on the Desktop directory itself regardless of its DACL.
            if (right == 0 || (isDesktopRoot && right == 65536u))
                continue;
            using var handle = CreateFile(path, right, 7, IntPtr.Zero, 3,
                0x02200000, IntPtr.Zero);
            if (!handle.IsInvalid)
            {
                writableRight = right;
                return true;
            }
            var error = Marshal.GetLastPInvokeError();
            if (error != 5)
                throw new Win32Exception(error);
        }
        writableRight = 0;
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
        if (WindowsDesktopAclSddl.Equivalent(current, target))
            return;
        if (!WindowsDesktopAclSddl.Equivalent(current, apply ? entry.Original : entry.Restricted))
            throw new InvalidOperationException("Desktop permissions were changed outside HubShell");
        acl.SetSecurityDescriptorSddlForm(target, AccessControlSections.Access);
        directory.SetAccessControl(acl);
    }

    // Restore never changes ACLs while impersonated; only the writability probe does.
    internal static void RestoreDesktopAcl(DesktopAclEntry entry, Func<bool>? desktopWritable)
    {
        var directory = new DirectoryInfo(entry.Path);
        var acl = directory.GetAccessControl(AccessControlSections.Access);
        var current = acl.GetSecurityDescriptorSddlForm(AccessControlSections.Access);
        var known = WindowsDesktopAclSddl.Equivalent(current, entry.Original)
            || WindowsDesktopAclSddl.Equivalent(current, entry.Restricted);
        var decision = WindowsDesktopAclSddl.ClassifyRestore(current, entry.Original, entry.Restricted,
            !known && desktopWritable is not null && desktopWritable());
        if (decision == DesktopAclRestoreDecision.RestoreOriginal)
        {
            acl.SetSecurityDescriptorSddlForm(entry.Original, AccessControlSections.Access);
            directory.SetAccessControl(acl);
        }
        else if (decision == DesktopAclRestoreDecision.Reject)
            throw new InvalidOperationException("Desktop permissions were changed outside HubShell");
    }
}
