namespace GameClub.Client.Domain;

public sealed record WidgetNotificationSnapshot(
    string Id,
    ulong Revision,
    bool AudienceClients,
    bool AudienceGuests,
    uint DurationSeconds,
    string Text,
    byte[] QrPng);

public sealed class WidgetNotificationItem(
    string id,
    string text,
    byte[]? qrPng,
    uint durationSeconds)
{
    public string Id { get; } = id;
    public string Text { get; } = text;
    public byte[]? QrPng { get; } = qrPng;
    public bool HasQr => QrPng is { Length: > 0 };
    public uint DurationSeconds { get; } = durationSeconds;
}
