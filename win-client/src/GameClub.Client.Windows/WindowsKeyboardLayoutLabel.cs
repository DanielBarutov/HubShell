using System.Globalization;

namespace GameClub.Client.Windows;

internal static class WindowsKeyboardLayoutLabel
{
    public static string FromHandle(IntPtr layoutHandle)
    {
        var languageId = layoutHandle.ToInt64() & 0xFFFF;
        if (languageId == 0)
        {
            return string.Empty;
        }

        try
        {
            var code = CultureInfo.GetCultureInfo(checked((int)languageId)).TwoLetterISOLanguageName;
            return code.Length == 2 && code.All(char.IsAsciiLetter)
                ? code.ToUpperInvariant()
                : string.Empty;
        }
        catch (ArgumentException)
        {
            return string.Empty;
        }
    }
}
