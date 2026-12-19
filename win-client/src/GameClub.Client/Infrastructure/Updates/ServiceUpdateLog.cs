using System.Text.RegularExpressions;

namespace GameClub.Client.Infrastructure.Updates;

public static class ServiceUpdateLog
{
    private static readonly Regex SafeReleasePattern = new(
        @"\A(?:commit-[0-9a-f]{7,40}|v?[0-9]{1,6}\.[0-9]{1,6}\.[0-9]{1,6}(?:-(?:alpha|beta|rc)\.?[0-9]{0,6})?|development)\z",
        RegexOptions.Compiled);

    public static string SafeRelease(string? release) =>
        release is not null && SafeReleasePattern.IsMatch(release) ? release : "unknown";
}
