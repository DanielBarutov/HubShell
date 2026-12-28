using System.Globalization;

namespace GameClub.Client.Windows;

internal enum DesktopAclRestoreDecision
{
    NoChange,
    RestoreOriginal,
    AdoptCurrent,
    Reject,
}

internal enum DesktopAclApplyDecision
{
    NoChange,
    ApplyRestricted,
    AdoptCurrent,
    Reject,
}

internal enum DesktopAclCaptureDecision
{
    Capture,
    SkipPublicReadOnly,
    Reject,
}

// Pure SDDL builder shared by the Windows host and the Linux tests: no Windows API here.
internal static class WindowsDesktopAclSddl
{
    // Write(0x116: WriteData|AppendData|WriteEA|WriteAttributes) | Delete | DeleteChildren.
    internal const int DesktopWriteMask = 0x00010156;

    internal static DesktopAclRestoreDecision ClassifyRestore(
        string current, string original, string restricted, bool desktopWritable)
    {
        if (Equivalent(current, original))
            return DesktopAclRestoreDecision.NoChange;
        if (Equivalent(current, restricted))
            return DesktopAclRestoreDecision.RestoreOriginal;
        return desktopWritable
            ? DesktopAclRestoreDecision.AdoptCurrent
            : DesktopAclRestoreDecision.Reject;
    }

    internal static DesktopAclApplyDecision ClassifyApply(
        string current, string original, string restricted, bool desktopWritable)
    {
        if (Equivalent(current, restricted))
            return DesktopAclApplyDecision.NoChange;
        if (Equivalent(current, original))
            return DesktopAclApplyDecision.ApplyRestricted;
        return desktopWritable
            ? DesktopAclApplyDecision.AdoptCurrent
            : DesktopAclApplyDecision.Reject;
    }

    // A read-only public Desktop is left alone; a read-only personal Desktop (including
    // the case where personal and public paths coincide) is a foreign restriction we cannot lift.
    internal static DesktopAclCaptureDecision ClassifyCapture(
        string path, string personalDesktop, bool desktopWritable)
    {
        if (desktopWritable)
            return DesktopAclCaptureDecision.Capture;
        return string.Equals(path, personalDesktop, StringComparison.OrdinalIgnoreCase)
            ? DesktopAclCaptureDecision.Reject
            : DesktopAclCaptureDecision.SkipPublicReadOnly;
    }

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
            var inLiteral = false;
            var end = index;
            for (; end < sddl.Length; end++)
            {
                var current = sddl[end];
                if (inLiteral)
                {
                    if (current == '\\')
                        end++;
                    else if (current == '"')
                        inLiteral = false;
                    continue;
                }
                if (current == '"')
                    inLiteral = true;
                else if (current == '(')
                    depth++;
                else if (current == ')' && --depth == 0)
                    break;
            }
            if (depth != 0 || inLiteral)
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
        return TryParseRights(fields[2], out var mask) && mask == (uint)DesktopWriteMask;
    }

    internal static bool TryParseRights(string rights, out uint mask)
    {
        mask = 0;
        if (rights.StartsWith("0x", StringComparison.OrdinalIgnoreCase))
            return uint.TryParse(rights.AsSpan(2), NumberStyles.HexNumber, CultureInfo.InvariantCulture, out mask);
        if (rights.Length == 0 || rights.Length % 2 != 0)
            return false;
        for (var index = 0; index < rights.Length; index += 2)
        {
            var token = rights.Substring(index, 2).ToUpperInvariant();
            var value = token switch
            {
                "GA" => 0x10000000u,
                "GR" => 0x80000000u,
                "GW" => 0x40000000u,
                "GX" => 0x20000000u,
                "RC" => 0x00020000u,
                "SD" => 0x00010000u,
                "WD" => 0x00040000u,
                "WO" => 0x00080000u,
                "RP" => 0x00000010u,
                "WP" => 0x00000020u,
                "CC" => 0x00000001u,
                "DC" => 0x00000002u,
                "LC" => 0x00000004u,
                "SW" => 0x00000008u,
                "LO" => 0x00000080u,
                "DT" => 0x00000040u,
                "CR" => 0x00000100u,
                "FA" => 0x001F01FFu,
                "FR" => 0x00120089u,
                "FW" => 0x00120116u,
                "FX" => 0x001200A0u,
                "KA" => 0x000F003Fu,
                "KR" => 0x00020019u,
                "KW" => 0x00020006u,
                "KX" => 0x00020019u,
                _ => (uint?)null,
            };
            if (value is null)
                return false;
            mask |= value.Value;
        }
        return true;
    }

    internal static bool Equivalent(string left, string right)
    {
        try
        {
            if (!TrySplit(left, out var leftPrefix, out var leftAces)
                || !TrySplit(right, out var rightPrefix, out var rightAces)
                || leftAces.Count != rightAces.Count)
                return false;
            if (!string.Equals(
                    string.Concat(leftPrefix.OrderBy(char.ToUpperInvariant)),
                    string.Concat(rightPrefix.OrderBy(char.ToUpperInvariant)),
                    StringComparison.Ordinal))
                return false;
            for (var index = 0; index < leftAces.Count; index++)
                if (!EquivalentAce(leftAces[index], rightAces[index]))
                    return false;
            return true;
        }
        catch (InvalidOperationException)
        {
            return false;
        }
    }

    private static bool TrySplit(string sddl, out string prefix, out List<string> aces)
    {
        prefix = string.Empty;
        aces = new List<string>();
        if (!sddl.StartsWith("D:", StringComparison.Ordinal))
            return false;
        var firstAce = sddl.IndexOf('(', 2);
        prefix = firstAce < 0 ? sddl[2..] : sddl[2..firstAce];
        foreach (var flag in prefix)
            if (!char.IsLetter(flag))
                return false;
        aces = ReadAces(sddl, firstAce);
        return true;
    }

    private static bool EquivalentAce(string left, string right)
    {
        // Conditional and other extended ACEs have extra fields: keep them equal verbatim
        // (case-insensitive) while still normalizing rights on ordinary 6-field ACEs.
        if (string.Equals(left, right, StringComparison.OrdinalIgnoreCase))
            return true;
        var leftFields = left[1..^1].Split(';');
        var rightFields = right[1..^1].Split(';');
        return leftFields.Length == 6
            && rightFields.Length == 6
            && string.Equals(leftFields[0], rightFields[0], StringComparison.OrdinalIgnoreCase)
            && string.Equals(leftFields[1], rightFields[1], StringComparison.OrdinalIgnoreCase)
            && string.Equals(leftFields[3], rightFields[3], StringComparison.OrdinalIgnoreCase)
            && string.Equals(leftFields[4], rightFields[4], StringComparison.OrdinalIgnoreCase)
            && string.Equals(leftFields[5], rightFields[5], StringComparison.OrdinalIgnoreCase)
            && TryParseRights(leftFields[2], out var leftMask)
            && TryParseRights(rightFields[2], out var rightMask)
            && leftMask == rightMask;
    }
}
