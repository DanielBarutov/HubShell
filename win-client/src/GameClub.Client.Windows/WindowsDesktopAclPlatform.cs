using System.ComponentModel;
using System.Runtime.InteropServices;
using System.Runtime.Versioning;
using System.Security;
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
            RecurseSubdirectories = false,
            IgnoreInaccessible = false,
            AttributesToSkip = FileAttributes.ReparsePoint,
        };
        var complete = true;
        if (ScanChildren(path, options, ref complete, reportWritable))
            return false;
        if (!complete)
            // Incomplete enumeration cannot prove read-only; refuse instead of reporting success.
            throw new InvalidOperationException("Desktop permissions were changed outside HubShell");
        return true;
    }

    private static bool ScanChildren(string path, EnumerationOptions options, ref bool complete,
        Action<string>? reportWritable)
    {
        DirectoryInfo[] directories;
        FileInfo[] files;
        try
        {
            var directory = new DirectoryInfo(path);
            directories = directory.GetDirectories("*", options);
            files = directory.GetFiles("*", options);
        }
        catch (Exception error) when (IsAccessDenied(error))
        {
            complete = false;
            return false;
        }
        foreach (var file in files)
            if (FindWritableRight(file.FullName, isDirectory: false, isDesktopRoot: false, out var right))
            {
                reportWritable?.Invoke($"target=child right={right} win32=0");
                return true;
            }
        foreach (var child in directories)
        {
            if (FindWritableRight(child.FullName, isDirectory: true, isDesktopRoot: false, out var right))
            {
                reportWritable?.Invoke($"target=child right={right} win32=0");
                return true;
            }
            if (ScanChildren(child.FullName, options, ref complete, reportWritable))
                return true;
        }
        return false;
    }

    // Only the console user's enumeration probe treats access denial as inconclusive;
    // the service's own ACL reads/writes keep their access_denied classification.
    private static bool IsAccessDenied(Exception error) =>
        error is UnauthorizedAccessException or SecurityException
        || error is Win32Exception { NativeErrorCode: 5 }
        || error is IOException && (uint)error.HResult == 0x80070005u;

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

    internal static void SetDesktopAcl(DesktopAclEntry entry, bool apply,
        Func<bool>? desktopWritable = null, Func<string?>? consoleSid = null,
        Action<DesktopAclEntry>? onAdopt = null, Action? onAdoptRollback = null)
    {
        var directory = new DirectoryInfo(entry.Path);
        var current = ReadAcl(directory);
        string target;
        var adopted = false;
        try
        {
            if (apply)
            {
                var known = WindowsDesktopAclSddl.Equivalent(current, entry.Original)
                    || WindowsDesktopAclSddl.Equivalent(current, entry.Restricted);
                var decision = WindowsDesktopAclSddl.ClassifyApply(current, entry.Original, entry.Restricted,
                    !known && desktopWritable is not null && desktopWritable());
                if (decision == DesktopAclApplyDecision.Reject)
                    throw new InvalidOperationException("Desktop permissions were changed outside HubShell");
                if (decision == DesktopAclApplyDecision.NoChange)
                    return;
                if (decision == DesktopAclApplyDecision.AdoptCurrent)
                {
                    var sid = consoleSid?.Invoke();
                    if (string.IsNullOrWhiteSpace(sid))
                        throw new InvalidOperationException("Desktop permissions were changed outside HubShell");
                    var candidate = entry with
                    {
                        Original = current,
                        Restricted = WindowsDesktopAclSddl.Restricted(current, sid),
                    };
                    if (WindowsDesktopAclSddl.Equivalent(current, candidate.Restricted))
                        // Nothing would change on disk: do not replace the saved pair.
                        throw new InvalidOperationException("Desktop permissions were changed outside HubShell");
                    // Save the adopted ACL before applying the new Deny so restore can undo it.
                    if (!WindowsDesktopAclSddl.Equivalent(ReadAcl(directory), current))
                        throw new InvalidOperationException("Desktop permissions were changed outside HubShell");
                    onAdopt?.Invoke(candidate);
                    adopted = true;
                    target = candidate.Restricted;
                }
                else
                    target = entry.Restricted;
                if (WindowsDesktopAclSddl.Equivalent(current, target))
                    return;
            }
            else
            {
                target = entry.Original;
                if (WindowsDesktopAclSddl.Equivalent(current, target))
                    return;
                if (!WindowsDesktopAclSddl.Equivalent(current, entry.Restricted))
                    throw new InvalidOperationException("Desktop permissions were changed outside HubShell");
            }
            // Re-read immediately before writing: never overwrite an ACL changed since classification.
            var fresh = directory.GetAccessControl(AccessControlSections.Access);
            if (!WindowsDesktopAclSddl.Equivalent(fresh.GetSecurityDescriptorSddlForm(AccessControlSections.Access),
                    current))
                throw new InvalidOperationException("Desktop permissions were changed outside HubShell");
            fresh.SetSecurityDescriptorSddlForm(target, AccessControlSections.Access);
            directory.SetAccessControl(fresh);
        }
        catch
        {
            if (adopted)
                onAdoptRollback?.Invoke();
            throw;
        }
    }

    private static string ReadAcl(DirectoryInfo directory) =>
        directory.GetAccessControl(AccessControlSections.Access)
            .GetSecurityDescriptorSddlForm(AccessControlSections.Access);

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
