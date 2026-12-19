using System.Text;
using System.Text.Json;
using System.Text.Json.Serialization;

namespace GameClub.Client.Windows;

// Shared by the GUI, the watchdog and the Linux tests: no Windows API here.
internal static class WindowsDesktopAclProtocol
{
    internal const string PipeName = "HubShell.DesktopAcl";
    internal const int Version = 1;
    internal const int MaxLineLength = 4096;
    internal static readonly TimeSpan MaxLift = TimeSpan.FromMinutes(30);
    internal static readonly TimeSpan LiftTolerance = TimeSpan.FromSeconds(5);

    internal static readonly JsonSerializerOptions Json = new(JsonSerializerDefaults.Web)
    {
        UnmappedMemberHandling = JsonUnmappedMemberHandling.Disallow,
    };

    internal static bool TryParseRequest(string? line, out DesktopAclRequest request)
    {
        request = null!;
        if (string.IsNullOrEmpty(line) || line.Length > MaxLineLength)
            return false;
        DesktopAclRequest? parsed;
        try { parsed = JsonSerializer.Deserialize<DesktopAclRequest>(line, Json); }
        catch (JsonException) { return false; }
        if (parsed is null || parsed.ProtocolVersion != Version)
            return false;
        if (parsed.Lifted && (!parsed.ReadOnlyDesktop || parsed.LiftUntil is null))
            return false;
        request = parsed;
        return true;
    }

    internal static bool TryParseResult(string? line, out DesktopAclResult result)
    {
        result = null!;
        if (string.IsNullOrEmpty(line) || line.Length > MaxLineLength)
            return false;
        DesktopAclResult? parsed;
        try { parsed = JsonSerializer.Deserialize<DesktopAclResult>(line, Json); }
        catch (JsonException) { return false; }
        if (parsed is null || parsed.ProtocolVersion != Version || !IsKnownStage(parsed.Stage)
            || !parsed.Ok && !IsKnownReason(parsed.Reason))
            return false;
        result = parsed;
        return true;
    }

    // An expired or missing deadline means "restore the restriction now".
    internal static DateTimeOffset? EffectiveLiftUntil(DesktopAclRequest request, DateTimeOffset now)
    {
        if (!request.Lifted || request.LiftUntil is not { } until || until <= now)
            return null;
        var limit = now + MaxLift + LiftTolerance;
        return until > limit ? limit : until;
    }

    internal static bool ShouldRestoreRestriction(WindowsDesktopAclState state, DateTimeOffset now,
        bool clientRunning, bool serviceStarting) =>
        state.Desktops.Length > 0 &&
        (serviceStarting || state.LiftUntil is { } until && (until <= now || !clientRunning));

    internal static bool IsKnownStage(string? stage) =>
        stage is null or "desktop_acl" or "public_desktop_acl" or "user_desktop_acl";

    internal static bool IsKnownReason(string? reason) => reason is
        "access_denied" or "windows_error" or "protected_state_error" or "invalid_state" or "acl_changed"
        or "desktop_writable" or "redirected_path" or "io_error" or "operation_failed";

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

internal sealed record DesktopAclRequest(int ProtocolVersion, bool ReadOnlyDesktop, bool Lifted,
    DateTimeOffset? LiftUntil);

internal sealed record DesktopAclResult(int ProtocolVersion, bool Ok, bool Active, string? Stage,
    string? Reason, int HResult, int Win32, string? Path);

internal sealed record DesktopAclEntry(string Path, string Original, string Restricted);

internal sealed record WindowsDesktopAclState(DesktopAclEntry[] Desktops, DateTimeOffset? LiftUntil);
