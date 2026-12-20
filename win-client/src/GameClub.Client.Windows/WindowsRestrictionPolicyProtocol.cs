using System.Text;
using System.Text.Json;
using System.Text.Json.Serialization;

namespace GameClub.Client.Windows;

// Shared by the GUI, the watchdog and the Linux tests: no Windows API here.
internal static class WindowsRestrictionPolicyProtocol
{
    internal const string PipeName = "HubShell.RestrictionPolicies";
    internal const int Version = 1;
    internal const int MaxLineLength = 2048;

    internal const string ActiveDesktopKey = @"Software\Microsoft\Windows\CurrentVersion\Policies\ActiveDesktop";
    internal const string SystemPolicyKey = @"Software\Microsoft\Windows\CurrentVersion\Policies\System";
    internal const string ExplorerPolicyKey = @"Software\Microsoft\Windows\CurrentVersion\Policies\Explorer";
    internal const string ChromePolicyKey = @"Software\Policies\Google\Chrome";

    internal const string NoChangingWallPaper = "NoChangingWallPaper";
    internal const string NoDispBackgroundPage = "NoDispBackgroundPage";
    internal const string NoDispAppearancePage = "NoDispAppearancePage";
    internal const string NoThemesTab = "NoThemesTab";
    internal const string DownloadRestrictions = "DownloadRestrictions";
    internal const string BrowserSignin = "BrowserSignin";
    internal const string SyncDisabled = "SyncDisabled";
    internal const string UserDataDir = "UserDataDir";

    internal static readonly JsonSerializerOptions Json = new(JsonSerializerDefaults.Web)
    {
        UnmappedMemberHandling = JsonUnmappedMemberHandling.Disallow,
    };

    internal static bool TryParseRequest(string? line, out PolicyWriteRequest request)
    {
        request = null!;
        if (string.IsNullOrEmpty(line) || line.Length > MaxLineLength)
            return false;
        PolicyWriteRequest? parsed;
        try { parsed = JsonSerializer.Deserialize<PolicyWriteRequest>(line, Json); }
        catch (JsonException) { return false; }
        if (parsed is null || parsed.ProtocolVersion != Version
            || string.IsNullOrWhiteSpace(parsed.Key) || string.IsNullOrWhiteSpace(parsed.Name))
            return false;
        var fieldsValid = parsed.Kind switch
        {
            null => parsed.Dword is null && parsed.Text is null,
            "dword" => parsed.Dword is not null && parsed.Text is null,
            "string" => parsed.Text is not null && parsed.Dword is null,
            _ => false,
        };
        if (!fieldsValid)
            return false;
        request = parsed;
        return true;
    }

    internal static bool TryParseResult(string? line, out PolicyWriteResult result)
    {
        result = null!;
        if (string.IsNullOrEmpty(line) || line.Length > MaxLineLength)
            return false;
        PolicyWriteResult? parsed;
        try { parsed = JsonSerializer.Deserialize<PolicyWriteResult>(line, Json); }
        catch (JsonException) { return false; }
        if (parsed is null || parsed.ProtocolVersion != Version)
            return false;
        if (parsed.Ok)
        {
            if (parsed.Reason is not null || parsed.HResult != 0 || parsed.Win32 != 0)
                return false;
        }
        else if (parsed.Reason is not ("access_denied" or "windows_error" or "policy_conflict"
                     or "operation_failed" or "invalid_request"))
        {
            return false;
        }
        result = parsed;
        return true;
    }

    internal static bool IsAllowedKeyName(string? key, string? name) => (key, name) is
        (ActiveDesktopKey, NoChangingWallPaper)
        or (SystemPolicyKey, NoDispBackgroundPage)
        or (SystemPolicyKey, NoDispAppearancePage)
        or (ExplorerPolicyKey, NoThemesTab)
        or (ChromePolicyKey, DownloadRestrictions)
        or (ChromePolicyKey, BrowserSignin)
        or (ChromePolicyKey, SyncDisabled)
        or (ChromePolicyKey, UserDataDir);

    internal static bool IsAllowedDword(string? key, string? name, int value) => (key, name) switch
    {
        (ActiveDesktopKey, NoChangingWallPaper) => value == 1,
        (SystemPolicyKey, NoDispBackgroundPage) => value == 1,
        (SystemPolicyKey, NoDispAppearancePage) => value == 1,
        (ExplorerPolicyKey, NoThemesTab) => value == 1,
        (ChromePolicyKey, DownloadRestrictions) => value == 3,
        (ChromePolicyKey, BrowserSignin) => value == 0,
        (ChromePolicyKey, SyncDisabled) => value == 1,
        _ => false,
    };

    internal static bool IsAllowedProfilePath(string? path, string? profileRoot)
    {
        if (string.IsNullOrWhiteSpace(path) || string.IsNullOrWhiteSpace(profileRoot)
            || !Path.IsPathFullyQualified(path) || !Path.IsPathFullyQualified(profileRoot))
            return false;
        try
        {
            var root = Path.TrimEndingDirectorySeparator(Path.GetFullPath(profileRoot));
            var candidate = Path.TrimEndingDirectorySeparator(Path.GetFullPath(path));
            return string.Equals(candidate, Path.Combine(root, "game"), StringComparison.OrdinalIgnoreCase)
                || string.Equals(candidate, Path.Combine(root, "maintenance"), StringComparison.OrdinalIgnoreCase);
        }
        catch (Exception error) when (error is ArgumentException or NotSupportedException or IOException
                                          or System.Security.SecurityException)
        {
            return false;
        }
    }

    internal static bool IsAllowedRequest(PolicyWriteRequest request, string? profileRoot) => request.Kind switch
    {
        null => IsAllowedKeyName(request.Key, request.Name),
        "dword" => request.Dword is { } dword && IsAllowedDword(request.Key, request.Name, dword),
        "string" => request.Key == ChromePolicyKey && request.Name == UserDataDir && request.Text is not null
            && IsAllowedProfilePath(request.Text, profileRoot),
        _ => false,
    };

    internal static async Task<string?> ReadLineAsync(Stream stream, CancellationToken token)
    {
        var buffer = new byte[MaxLineLength + 1];
        var length = 0;
        while (length < buffer.Length)
        {
            if (await stream.ReadAsync(buffer.AsMemory(length, 1), token) == 0)
                return null;
            if (buffer[length] == (byte)'\n')
                return Encoding.UTF8.GetString(buffer, 0, length).TrimEnd('\r');
            length++;
        }
        return null;
    }
}

internal sealed record PolicyWriteRequest(int ProtocolVersion, string Key, string Name, string? Kind,
    int? Dword, string? Text);

internal sealed record PolicyWriteResult(int ProtocolVersion, bool Ok, string? Reason, int HResult, int Win32);
