namespace GameClub.Client.Domain;

public sealed record WorkstationHeartbeatSnapshot(
    string DeviceId,
    string GroupId,
    string Theme,
    string ManagerPasswordVerifier = "",
    WorkstationLockdownPolicySnapshot? LockdownPolicy = null,
    SessionSnapshot? SessionSnapshot = null,
    string WorkstationName = "",
    DateTimeOffset? ReservationStartsAt = null,
    DateTimeOffset? ReservationEndsAt = null,
    IReadOnlyList<TimeNotificationSnapshot>? TimeNotificationRules = null,
    WorkstationWallpaperSnapshot? Wallpaper = null,
    string AccentColor = "",
    WindowsRestrictionsSnapshot? WindowsRestrictions = null,
    bool MaintenanceLiftEnabled = false,
    IReadOnlyList<CustomGameProcessSnapshot>? CustomGameProcesses = null,
    GameSavesSettingsSnapshot? GameSaves = null,
    IReadOnlyList<WidgetNotificationSnapshot>? WidgetNotifications = null)
{
    public IReadOnlyList<WidgetNotificationSnapshot> WidgetNotifications { get; init; } =
        WidgetNotifications ?? [];
}

public sealed record CustomGameProcessSnapshot(
    string GameKey,
    string ProcessName,
    bool Active = true,
    ulong Revision = 0);

public sealed record WindowsRestrictionsSnapshot(
    Guid Version,
    bool LockWallpaper,
    bool LockTheme,
    bool ReadOnlyDesktop,
    bool RestoreShortcutLayout,
    bool BlockChromeDownloads,
    bool CleanChromeProfile);

public sealed record WindowsRestrictionsReportSnapshot(
    string? AppliedVersion = null,
    string? FailedVersion = null,
    string? FailedReason = null);

public sealed record WorkstationWallpaperSnapshot(string Id, string Sha256, bool IsUnassigned = false)
{
    public static WorkstationWallpaperSnapshot Unassigned { get; } = new("", "", true);
}

public sealed record WorkstationReservationWindow(DateTimeOffset StartsAt, DateTimeOffset EndsAt)
{
    public bool RequiresStop(DateTimeOffset activatedAt, DateTimeOffset now) =>
        activatedAt < StartsAt && now >= StartsAt && now < EndsAt;
}
