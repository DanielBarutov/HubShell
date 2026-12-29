namespace GameClub.Client.Domain;

public sealed record PostLoginNotificationSettingsSnapshot(
    bool Enabled,
    string AccountText,
    string GuestText,
    byte[] AccountQrPng,
    ulong Revision)
{
    // Absent on legacy servers; legacy heartbeat is treated as disabled.
    public static PostLoginNotificationSettingsSnapshot Disabled { get; } = new(false, "", "", [], 0);

    public PostLoginNotificationContent? SelectContent(bool isGuest)
    {
        if (!Enabled)
        {
            return null;
        }

        if (isGuest)
        {
            return string.IsNullOrWhiteSpace(GuestText) ? null : new PostLoginNotificationContent(GuestText, null);
        }

        if (string.IsNullOrWhiteSpace(AccountText))
        {
            return null;
        }

        return new PostLoginNotificationContent(
            AccountText,
            AccountQrPng is { Length: > 0 } ? AccountQrPng : null);
    }
}

public sealed record PostLoginNotificationContent(string Text, byte[]? QrPng);
