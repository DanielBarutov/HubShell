using System.Reflection;
using System.Security.Cryptography;
using System.Text;
using System.Text.Json;
using System.Text.Json.Serialization;
using System.Text.RegularExpressions;

namespace GameClub.Client.Infrastructure.Updates;

public sealed record UpdateIpcRequest(string Command, Guid DeploymentId, Guid RoundId, string? Result = null,
    string? Reason = null, string? Detail = null);
public sealed record UpdateIpcStatus(
    [property: JsonRequired] string? DeviceId,
    [property: JsonRequired] string InstallationId,
    [property: JsonRequired] string ReleaseId,
    [property: JsonRequired] bool ActiveSession,
    [property: JsonRequired] int PendingFacts,
    [property: JsonRequired] bool Ready,
    [property: JsonRequired] bool Blocked,
    bool Closing = false, string? ErrorCode = null,
    [property: JsonRequired] Guid? SessionId = null,
    [property: JsonRequired] long LastSequence = 0,
    [property: JsonRequired] string? LastPayloadHash = null,
    [property: JsonRequired] int ProtocolVersion = 1,
    string? ErrorDetail = null);

public sealed record StartupUpdateDetail(string Result, string? Reason = null, string? Detail = null,
    string? AttemptId = null);

public sealed record PreflightDiagnostics(
    [property: JsonPropertyName("attempt_id")] string AttemptId,
    [property: JsonPropertyName("result")] string Result,
    [property: JsonPropertyName("reason")] string? Reason = null,
    [property: JsonPropertyName("detail")] string? Detail = null);


public static class UpdateIpcProtocol
{
    public static readonly JsonSerializerOptions Json = new(JsonSerializerDefaults.Web);
    public static string PipeName(string directory, int sessionId) => "HubShell.Updates."
        + Convert.ToHexString(SHA256.HashData(Encoding.UTF8.GetBytes(
            Path.GetFullPath(directory).TrimEnd(Path.DirectorySeparatorChar).ToUpperInvariant())))[..16]
        + "." + sessionId;

    public const string StartupResultFile = ".startup-update-result";
    public const string StartupDetailFile = ".startup-update-detail.json";
    public const string PreflightFile = ".update-preflight.json";
    internal const int MaxStartupDetailBytes = 1024;
    internal const int MaxPreflightBytes = 1024;
    private static readonly Regex AttemptIdPattern = new(@"\A[0-9a-f]{32}\z", RegexOptions.Compiled);

    public static string? ReadStartupResult(string directory)
    {
        try
        {
            var path = Path.Combine(directory, StartupResultFile);
            if (!File.Exists(path) || new FileInfo(path).Length > 32
                || (File.GetAttributes(path) & FileAttributes.ReparsePoint) != 0)
                return null;
            var value = File.ReadAllText(path);
            return value is "current" or "updated" or "deferred" or "rolled_back" or "unavailable" or "failed"
                ? value : null;
        }
        catch (Exception error) when (error is IOException or UnauthorizedAccessException)
        {
            return null;
        }
    }

    public static void WriteStartupOutcome(string directory, string result, string? reason = null,
        string? detail = null, Guid? attemptId = null)
    {
        if (!UpdatePreflight.IsValidResult(result))
            throw new InvalidDataException("Invalid startup update result");
        if (reason is not null && !UpdatePreflight.IsKnownReason(reason))
            throw new InvalidDataException("Invalid startup update reason");
        if (detail is not null && UpdatePreflight.NormalizeDetail(detail) is null)
            throw new InvalidDataException("Invalid startup update detail");
        ServiceUpdateValidation.WriteAtomic(Path.Combine(directory, StartupResultFile),
            Encoding.UTF8.GetBytes(result), 32);
        var value = new StartupUpdateDetail(result, reason, detail, attemptId?.ToString("N"));
        var bytes = JsonSerializer.SerializeToUtf8Bytes(value, Json);
        if (bytes.Length > MaxStartupDetailBytes)
            throw new InvalidDataException("Startup update detail is too large");
        ServiceUpdateValidation.WriteAtomic(Path.Combine(directory, StartupDetailFile), bytes, MaxStartupDetailBytes);
    }

    public static StartupUpdateDetail? ReadStartupDetail(string directory)
    {
        try
        {
            var path = Path.Combine(directory, StartupDetailFile);
            if (!File.Exists(path) || new FileInfo(path).Length > MaxStartupDetailBytes
                || (File.GetAttributes(path) & FileAttributes.ReparsePoint) != 0)
                return null;
            var value = JsonSerializer.Deserialize<StartupUpdateDetail>(File.ReadAllBytes(path), Json);
            if (value is null || !UpdatePreflight.IsValidResult(value.Result)) return null;
            if (value.Reason is not null && !UpdatePreflight.IsKnownReason(value.Reason)) return null;
            if (value.Detail is not null && UpdatePreflight.NormalizeDetail(value.Detail) is null) return null;
            if (value.AttemptId is not null && !AttemptIdPattern.IsMatch(value.AttemptId)) return null;
            return value;
        }
        catch (Exception error) when (error is IOException or UnauthorizedAccessException or JsonException)
        {
            return null;
        }
    }

    public static string? ReadStartupReason(string directory, string? result)
    {
        if (result is null) return null;
        var detail = ReadStartupDetail(directory);
        return detail is not null && detail.Result == result ? detail.Reason : null;
    }

    public static void WritePreflight(string directory, PreflightDiagnostics value)
    {
        if (!AttemptIdPattern.IsMatch(value.AttemptId)
            || !UpdatePreflight.IsValidResult(value.Result)
            || value.Reason is not null && !UpdatePreflight.IsKnownReason(value.Reason)
            || value.Detail is not null && UpdatePreflight.NormalizeDetail(value.Detail) is null)
            throw new InvalidDataException("Invalid preflight diagnostics");
        var bytes = JsonSerializer.SerializeToUtf8Bytes(value, Json);
        if (bytes.Length > MaxPreflightBytes)
            throw new InvalidDataException("Preflight diagnostics are too large");
        ServiceUpdateValidation.WriteAtomic(Path.Combine(directory, PreflightFile), bytes, MaxPreflightBytes);
    }

    public static PreflightDiagnostics? ReadPreflight(string directory, Guid attemptId)
    {
        try
        {
            var path = Path.Combine(directory, PreflightFile);
            if (!File.Exists(path) || new FileInfo(path).Length > MaxPreflightBytes
                || (File.GetAttributes(path) & FileAttributes.ReparsePoint) != 0)
                return null;
            var value = JsonSerializer.Deserialize<PreflightDiagnostics>(File.ReadAllBytes(path), Json);
            if (value is null || !AttemptIdPattern.IsMatch(value.AttemptId)
                || !Guid.TryParseExact(value.AttemptId, "N", out var parsed) || parsed != attemptId
                || !UpdatePreflight.IsValidResult(value.Result)
                || value.Reason is not null && !UpdatePreflight.IsKnownReason(value.Reason)
                || value.Detail is not null && UpdatePreflight.NormalizeDetail(value.Detail) is null)
                return null;
            return value;
        }
        catch (Exception error) when (error is IOException or UnauthorizedAccessException or JsonException)
        {
            return null;
        }
    }

    public static string ReleaseId(Assembly assembly)
    {
        var value = assembly.GetCustomAttributes<AssemblyMetadataAttribute>()
            .FirstOrDefault(value => value.Key == "HubShellReleaseId")?.Value;
        return string.IsNullOrWhiteSpace(value) ? "development" : value;
    }
}

public sealed record ClientUpdateJournal(Guid DeploymentId, Guid RoundId, string ReleaseId,
    string ExecutableSha256, string Stage, bool Blocked, string? OldExecutableSha256 = null,
    bool Startup = false);

public sealed class ClientUpdateStateStore
{
    private readonly string _path;
    public ClientUpdateStateStore(string directory) => _path = Path.Combine(directory, ".client-update.json");

    public ClientUpdateJournal? Read()
    {
        if (!File.Exists(_path)) return null;
        if ((File.GetAttributes(_path) & FileAttributes.ReparsePoint) != 0)
            throw new InvalidDataException("Update journal cannot be a link");
        if (new FileInfo(_path).Length > 16384) throw new InvalidDataException("Update journal is too large");
        var data = File.ReadAllBytes(_path);
        var value = JsonSerializer.Deserialize<ClientUpdateJournal>(data, UpdateIpcProtocol.Json)
            ?? throw new InvalidDataException("Invalid update journal");
        if ((value.Stage == "completed" || value.Startup && value.Stage is ("rolled_back" or "deferred")) != !value.Blocked
            || value.DeploymentId == Guid.Empty || value.RoundId == Guid.Empty
            || !Regex.IsMatch(value.ReleaseId ?? "", @"\A[A-Za-z0-9][A-Za-z0-9._-]{0,127}\z")
            || !Regex.IsMatch(value.ExecutableSha256 ?? "", @"\A[a-f0-9]{64}\z")
            || value.Stage is not ("prepared" or "closing" or "backup_pending" or "replace_pending"
                or "verifying" or "installed" or "failed" or "rolled_back" or "completed" or "deferred"))
            throw new InvalidDataException("Incomplete update journal");
        return value;
    }

    public void Write(ClientUpdateJournal value)
    {
        var bytes = JsonSerializer.SerializeToUtf8Bytes(value, UpdateIpcProtocol.Json);
        var temporary = _path + ".new";
        if (File.Exists(temporary) && (File.GetAttributes(temporary) & FileAttributes.ReparsePoint) != 0)
            throw new InvalidDataException("Update journal temporary file cannot be a link");
        using (var file = new FileStream(temporary, FileMode.Create, FileAccess.Write, FileShare.None))
        {
            file.Write(bytes);
            file.Flush(flushToDisk: true);
        }
        File.Move(temporary, _path, overwrite: true);
    }
}
