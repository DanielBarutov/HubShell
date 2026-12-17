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
    WindowsRestrictionsSnapshot? WindowsRestrictions = null);

public sealed record WindowsRestrictionsSnapshot(
    Guid Version,
    bool LockWallpaper,
    bool LockTheme,
    bool ReadOnlyDesktop,
    bool RestoreShortcutLayout,
    bool BlockChromeDownloads,
    bool CleanChromeProfile);

public sealed record WorkstationWallpaperSnapshot(string Id, string Sha256, bool IsUnassigned = false)
{
    public static WorkstationWallpaperSnapshot Unassigned { get; } = new("", "", true);
}

public sealed record WorkstationReservationWindow(DateTimeOffset StartsAt, DateTimeOffset EndsAt)
{
    public bool RequiresStop(DateTimeOffset activatedAt, DateTimeOffset now) =>
        activatedAt < StartsAt && now >= StartsAt && now < EndsAt;
}
