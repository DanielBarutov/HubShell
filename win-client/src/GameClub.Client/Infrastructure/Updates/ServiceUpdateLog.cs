using System.Text.RegularExpressions;

namespace GameClub.Client.Infrastructure.Updates;

public static class ServiceUpdateLog
{
    private static readonly Regex SafeReleasePattern = new(
        @"\A(?:commit-[0-9a-f]{7,40}|v?[0-9]{1,6}\.[0-9]{1,6}\.[0-9]{1,6}(?:-(?:alpha|beta|rc)\.?[0-9]{0,6})?|development)\z",
        RegexOptions.Compiled);

    public static string SafeRelease(string? release) =>
        release is not null && SafeReleasePattern.IsMatch(release) ? release : "unknown";

    public static string SafeSource(string? source) =>
        source is "manual" or "startup" or "recovery" ? source : "unknown";

    public static string FormatStage(Guid attemptId, string? watchdog, string? oldRelease, string? target,
        string? source, string stage, long elapsedMs) =>
        FormattableString.Invariant(
            $"update_stage attempt_id={attemptId:N} watchdog={SafeRelease(watchdog)} old={SafeRelease(oldRelease)} target={SafeRelease(target)} source={SafeSource(source)} stage={stage} result=started reason=none elapsed_ms={elapsedMs}");

    public static string FormatResult(Guid attemptId, string? watchdog, string? oldRelease, string? target,
        string? source, string stage, string result, string reason, string? detail, long elapsedMs,
        int? exitCode = null)
    {
        var safeReason = UpdatePreflight.NormalizeReason(reason) ?? UpdatePreflight.PreflightFailed;
        var safeDetail = UpdatePreflight.NormalizeDetail(detail);
        var detailPart = safeDetail is null ? "" : $" detail={safeDetail}";
        var exitPart = exitCode is null ? "" : FormattableString.Invariant($" exit_code={exitCode.Value}");
        return FormattableString.Invariant(
            $"update_result attempt_id={attemptId:N} watchdog={SafeRelease(watchdog)} old={SafeRelease(oldRelease)} target={SafeRelease(target)} source={SafeSource(source)} stage={stage} result={result} reason={safeReason}{detailPart} elapsed_ms={elapsedMs}{exitPart}");
    }

    public static string StageForJournal(string? stage, bool recovery) => stage switch
    {
        ServiceUpdateJournalStages.Completed => "completed",
        ServiceUpdateJournalStages.RolledBack => "rolled_back",
        ServiceUpdateJournalStages.Failed => "failed",
        ServiceUpdateJournalStages.RollingBack => "rollback",
        ServiceUpdateJournalStages.Verifying => "launch",
        ServiceUpdateJournalStages.Starting => "start_service",
        ServiceUpdateJournalStages.Replacing => "install",
        ServiceUpdateJournalStages.Prepared or ServiceUpdateJournalStages.Backup
            or ServiceUpdateJournalStages.Stopping => "stop_service",
        _ => recovery ? "recovery" : "prepare",
    };
}
