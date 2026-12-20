using System.Text.Json;

namespace GameClub.Client.Infrastructure.Updates;

internal sealed record UpdateProgress(Guid OperationId, string Stage, string? Release = null,
    long Downloaded = 0, long Total = 0, string? Result = null, bool CloseClient = false,
    bool ServiceUpdate = false, string? Reason = null, string? Detail = null)
{
    internal const string FileName = ".update-progress.json";

    internal static UpdateProgress? Read(string directory)
    {
        var path = Path.Combine(directory, FileName);
        if (!File.Exists(path) || new FileInfo(path).Length > 4096
            || (File.GetAttributes(path) & FileAttributes.ReparsePoint) != 0) return null;
        var value = JsonSerializer.Deserialize<UpdateProgress>(File.ReadAllBytes(path));
        if (value is null) return null;
        return value with
        {
            Reason = UpdatePreflight.NormalizeReason(value.Reason),
            Detail = UpdatePreflight.NormalizeDetail(value.Detail),
        };
    }

    internal void Write(string directory)
    {
        var path = Path.Combine(directory, FileName);
        var temporary = path + ".new";
        if (File.Exists(temporary) && (File.GetAttributes(temporary) & FileAttributes.ReparsePoint) != 0)
            throw new InvalidDataException("Update progress cannot be written through a link");
        File.WriteAllBytes(temporary, JsonSerializer.SerializeToUtf8Bytes(this));
        File.Move(temporary, path, overwrite: true);
    }
}
