using System.Globalization;

namespace GameClub.Client.Windows;

// Pure SDDL builder shared by the Windows host and the Linux tests: no Windows API here.
internal static class WindowsDesktopAclSddl
{
    // Write(0x116: WriteData|AppendData|WriteEA|WriteAttributes) | Delete | DeleteChildren.
    internal const int DesktopWriteMask = 0x00010156;

    // The Deny ACE must precede every explicit Allow in the DACL, otherwise an Allow
    // for a group the user belongs to (e.g. BUILTIN\Users Modify) wins the access check.
    internal static string Restricted(string originalSddl, string userSid)
    {
        if (!originalSddl.StartsWith("D:", StringComparison.Ordinal)
            || string.IsNullOrWhiteSpace(userSid)
            || !userSid.StartsWith("S-1-", StringComparison.OrdinalIgnoreCase))
            throw new InvalidOperationException("Desktop DACL is missing or unsupported");
        var firstAce = originalSddl.IndexOf('(', 2);
        var prefix = firstAce < 0 ? originalSddl : originalSddl[..firstAce];
        for (var index = 2; index < prefix.Length; index++)
            if (!char.IsLetter(prefix[index]))
                throw new InvalidOperationException("Desktop DACL is missing or unsupported");

        var aces = ReadAces(originalSddl, firstAce);
        aces.RemoveAll(ace => IsOldDesktopDeny(ace, userSid));
        aces.Insert(0, $"(D;OICI;0x{DesktopWriteMask.ToString("x", CultureInfo.InvariantCulture)};;;{userSid})");
        return prefix + string.Concat(aces);
    }

    private static List<string> ReadAces(string sddl, int start)
    {
        var aces = new List<string>();
        for (var index = start; index >= 0 && index < sddl.Length;)
        {
            if (sddl[index] != '(')
                throw new InvalidOperationException("Desktop DACL is missing or unsupported");
            var depth = 0;
            var end = index;
            for (; end < sddl.Length; end++)
            {
                if (sddl[end] == '(')
                    depth++;
                else if (sddl[end] == ')' && --depth == 0)
                    break;
            }
            if (depth != 0)
                throw new InvalidOperationException("Desktop DACL is missing or unsupported");
            aces.Add(sddl[index..(end + 1)]);
            index = end + 1;
        }
        return aces;
    }

    private static bool IsOldDesktopDeny(string ace, string userSid)
    {
        if (ace.Length < 2 || ace[0] != '(' || ace[^1] != ')')
            return false;
        var fields = ace[1..^1].Split(';');
        if (fields.Length != 6
            || !string.Equals(fields[0], "D", StringComparison.OrdinalIgnoreCase)
            || fields[1].Contains("ID", StringComparison.OrdinalIgnoreCase)
            || !string.Equals(fields[5], userSid, StringComparison.OrdinalIgnoreCase))
            return false;
        var rights = fields[2];
        return rights.StartsWith("0x", StringComparison.OrdinalIgnoreCase)
            && int.TryParse(rights.AsSpan(2), NumberStyles.HexNumber, CultureInfo.InvariantCulture, out var mask)
            && mask == DesktopWriteMask;
    }
}
