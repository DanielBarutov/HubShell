using System.Security.Cryptography;

namespace GameClub.Client.Infrastructure.Updates;

internal static class ServiceUpdateBootstrap
{
    internal const string WorkerResourceName = "HubShell.UpdateWorker.exe";
    internal const string RecoveryTaskName = "HubShell.UpdateRecovery";

    internal static string BuildRecoveryCommand(string workerPath)
    {
        var path = ServiceUpdateValidation.RequireRootedPath(workerPath, "worker path");
        if (path.Contains('"')) throw new InvalidDataException("Invalid worker path");
        return $"\"{path}\" --recover";
    }

    internal static string[] BuildRecoveryTaskArguments(string workerPath) =>
    [
        "/Create",
        "/TN", RecoveryTaskName,
        "/SC", "ONSTART",
        "/RU", "SYSTEM",
        "/RL", "HIGHEST",
        "/TR", BuildRecoveryCommand(workerPath),
        "/F",
    ];

    internal static bool EnsureEmbeddedWorker(Stream? resource, string destination, Action<string>? secureFile = null)
    {
        if (resource is null) return false;
        var path = ServiceUpdateValidation.RequireRootedPath(destination, "worker path");
        if (Directory.Exists(path)) throw new InvalidDataException("Worker path is a directory");
        if (resource.CanSeek) resource.Position = 0;
        var expectedHash = HashResource(resource, out var expectedLength);
        if (expectedLength == 0) throw new InvalidDataException("Worker resource is empty");
        ServiceUpdateValidation.EnsureNotReparse(path);
        if (File.Exists(path) && new FileInfo(path).Length == expectedLength
            && ServiceUpdateValidation.HashFile(path) == expectedHash)
        {
            secureFile?.Invoke(path);
            return true;
        }
        var directory = Path.GetDirectoryName(path) ?? throw new InvalidDataException("Invalid worker path");
        ServiceUpdateValidation.EnsureDirectory(directory);
        if (!resource.CanSeek) throw new InvalidDataException("Worker resource cannot be staged");
        resource.Position = 0;
        var temporary = path + "." + Guid.NewGuid().ToString("N") + ".new";
        ServiceUpdateValidation.EnsureNotReparse(temporary);
        try
        {
            using (var output = new FileStream(temporary, FileMode.CreateNew, FileAccess.Write,
                       FileShare.None, 81920, FileOptions.WriteThrough))
            {
                resource.CopyTo(output, 81920);
                output.Flush(flushToDisk: true);
            }
            if (new FileInfo(temporary).Length != expectedLength
                || ServiceUpdateValidation.HashFile(temporary) != expectedHash)
                throw new InvalidDataException("Worker staging verification failed");
            ServiceUpdateValidation.EnsureNotReparse(temporary);
            File.Move(temporary, path, overwrite: true);
            ServiceUpdateValidation.EnsureNotReparse(path);
            secureFile?.Invoke(path);
            return true;
        }
        finally
        {
            try
            {
                ServiceUpdateValidation.EnsureNotReparse(temporary);
                if (File.Exists(temporary)) File.Delete(temporary);
            }
            catch (Exception error) when (error is IOException or InvalidDataException or UnauthorizedAccessException)
            {
            }
        }
    }

    private static string HashResource(Stream resource, out long length)
    {
        using var hash = IncrementalHash.CreateHash(HashAlgorithmName.SHA256);
        var buffer = new byte[81920];
        long total = 0;
        int count;
        while ((count = resource.Read(buffer, 0, buffer.Length)) != 0)
        {
            total = checked(total + count);
            hash.AppendData(buffer, 0, count);
        }
        length = total;
        return Convert.ToHexString(hash.GetHashAndReset()).ToLowerInvariant();
    }
}
