using System.ComponentModel;

namespace GameClub.Client.Infrastructure.Updates;

internal static class WindowsDiagnosticFields
{
    internal static string Format(Exception? error, bool includeType = false)
    {
        if (error is null) return "";

        var fields = FormattableString.Invariant($" hresult=0x{error.HResult:X8}");
        if ((error as Win32Exception ?? error.GetBaseException() as Win32Exception) is { } native)
            fields += FormattableString.Invariant($" win32={native.NativeErrorCode}");
        if (!includeType) return fields;

        var type = error.GetType().Name;
        if (!type.All(c => char.IsAsciiLetterOrDigit(c) || c == '_'))
            type = "unknown";
        return $" type={type}{fields}";
    }
}
