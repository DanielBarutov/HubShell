using System.ComponentModel;
using System.Runtime.Versioning;
using System.Security.Cryptography;
using System.Text.Json;
using System.Text.RegularExpressions;
using GameClub.Client.Application;
using GameClub.Client.Domain;
using Microsoft.Win32;
using static GameClub.Client.Windows.WindowsRestrictionsPlatform;

namespace GameClub.Client.Windows;

[SupportedOSPlatform("windows8.0")]
internal sealed class WindowsRestrictionsCoordinator(string directory)
{
    private sealed record State(
        WindowsRestrictionsSnapshot? Target = null,
        Guid? Applied = null,
        Policy[]? Policies = null,
        bool DesktopAclActive = false,
        Dictionary<string, Value>? Layout = null,
        DateTimeOffset? LiftUntil = null,
        bool RestoreReportPending = false,
        string? Profile = null,
        bool RestoreLayoutPending = false,
        string? WallpaperPath = null);

    private readonly string _path = Path.Combine(directory, "windows-restrictions.dat");
    private readonly string _profiles = Path.Combine(directory, "chrome-profiles");
    private State? _state;
    private WindowsRestrictionsSnapshot? _desired;
    private bool _right;
    private bool _liftInThisProcess;
    private Guid? _failed;
    private bool _failedLocally;
    private bool _initialized;
    private bool _desktopExposed;
    private bool _maintenanceWasOpen;
    private bool _desktopClosed;
    private string? _lastError;
    private string? _lastDiagnostic;
    private Guid? _diagnosticVersion;
    private string _stage = "state";
    private string? _setting;
    private string? _desktopPath;
    private string? _reasonOverride;
    private int? _hresultOverride;
    private int? _win32Override;

    private Guid? StoredVersion => _state?.Target?.Version ?? _state?.Applied;

    internal bool LiftActive => _state?.LiftUntil is not null;
    internal bool NeedsRestoreReport => _state?.RestoreReportPending == true && !LiftActive && !_failedLocally;
    internal bool RestoreFailed => _failedLocally && LiftActive && !_liftInThisProcess;
    internal bool CanLift => _right && !LiftActive && !_failedLocally && !NeedsRestoreReport &&
        (_state?.Policies?.Length > 0 || _state?.DesktopAclActive == true || CanSaveLayout);
    internal bool CanSaveLayout => _state?.Target?.RestoreShortcutLayout == true;
    internal bool CanOpenMaintenanceDesktop => _state is not null &&
        (_state?.Target?.CleanChromeProfile == true || _desired?.CleanChromeProfile == true
            ? _state?.Profile == "maintenance"
            : _state?.Profile is null);
    internal string? EntryBlock =>
        !_initialized || _failedLocally || LiftActive || NeedsRestoreReport ||
        _desired is not null && _desired.Version != _state?.Applied ||
        _state?.Profile == "maintenance" ||
        _desktopClosed && (_state?.Profile is not null || _state?.RestoreLayoutPending == true)
            ? "Ожидаем применения ограничений Windows и завершения очистки." : null;
    internal WindowsRestrictionsReportSnapshot Report(Guid? wallpaperFailure) =>
        new(LiftActive || NeedsRestoreReport || _failedLocally ? null : _state?.Applied?.ToString("D"),
            (_failed ?? (wallpaperFailure == _desired?.Version && wallpaperFailure != _state?.Applied
                ? wallpaperFailure : null))?.ToString("D"));

    internal void Observe(WorkstationHeartbeatSnapshot heartbeat)
    {
        if (heartbeat.WindowsRestrictions is not { } target)
            return;
        // The server explicitly distinguishes an unassigned wallpaper from an old response.
        if (target.LockWallpaper && heartbeat.Wallpaper is null)
            return;
        _desired = target with { LockWallpaper = target.LockWallpaper && heartbeat.Wallpaper?.IsUnassigned == false };
        _right = heartbeat.MaintenanceLiftEnabled;
    }

    internal void ObserveAccessMode(AccessMode mode)
    {
        _desktopExposed |= mode == AccessMode.User;
        _maintenanceWasOpen |= mode == AccessMode.Maintenance;
        _desktopClosed = mode is AccessMode.Locked or AccessMode.SessionLocked &&
            (_desktopExposed || _maintenanceWasOpen);
    }

    internal async Task<bool> ReconcileAsync(bool maintenance, bool desktopExposed, bool sessionActive,
        Func<Guid, string?> confirmedWallpaper, CancellationToken token)
    {
        return await RunAsync(async () =>
        {
            _state ??= Load();
            _diagnosticVersion = StoredVersion;
            var state = _state;
            var inLift = _liftInThisProcess && maintenance && !sessionActive &&
                _right && state.LiftUntil > DateTimeOffset.UtcNow;
            var returning = state.LiftUntil is not null && !inLift;
            if (returning)
                _liftInThisProcess = false;

            var idle = !desktopExposed && !sessionActive;
            var target = _desired ?? state.Target;
            var wallpaper = target?.LockWallpaper == true
                ? (target == state.Target ? state.WallpaperPath : null) ?? confirmedWallpaper(target.Version)
                : null;
            if (target?.LockWallpaper == true && wallpaper is null)
            {
                target = state.Target;
                wallpaper = state.WallpaperPath;
            }
            var appliedInThisPass = false;
            string? settings = null;
            if (idle && target is not null && (state.Applied != target.Version || !_initialized && state.Target is not null))
            {
                _diagnosticVersion = target.Version;
                if (state.Target != target || state.Applied is not null)
                    Save(state with { Target = target, Applied = null, WallpaperPath = wallpaper });
                if (returning)
                    RestoreWallpaper(target);
                await ApplyAsync(target, lifted: inLift, maintenance, token);
                appliedInThisPass = true;
                if (!inLift)
                    settings = SettingsList(target);
                _stage = "state";
                _setting = null;
                Save(_state! with { Applied = target.Version });
            }
            else if (returning && state.Target is { } applied)
            {
                RestoreWallpaper(applied);
                await ApplyAsync(applied, lifted: false, maintenance, token);
                appliedInThisPass = true;
                settings = SettingsList(applied);
            }

            if (idle && _state!.Target is { } current)
            {
                var profile = current.CleanChromeProfile ? maintenance ? "maintenance" : "game" : null;
                if (!appliedInThisPass &&
                    (_state.Profile != profile || !_initialized || _desktopExposed && !maintenance))
                    SetProfile(profile);
                if (_state.RestoreLayoutPending && !inLift && !maintenance &&
                    (returning || _desktopExposed || _maintenanceWasOpen || !_initialized || _failedLocally))
                {
                    _stage = "shortcut_layout";
                    _setting = null;
                    if (current.RestoreShortcutLayout && _state.Layout is { } layout)
                        RestoreLayout(layout);
                    Save(_state with { RestoreLayoutPending = false });
                }
                if (current.RestoreShortcutLayout && !_state.RestoreLayoutPending)
                    Save(_state with { RestoreLayoutPending = true });
            }
            if (returning)
                Save(_state! with { LiftUntil = null, RestoreReportPending = true });
            if (idle || desktopExposed)
            {
                _desktopExposed = desktopExposed;
                _maintenanceWasOpen = maintenance;
                _desktopClosed = false;
            }
            _initialized = true;
            if (appliedInThisPass)
                WriteDiagnostic(returning ? "restored" : "applied", "reconcile", "complete", _diagnosticVersion,
                    settings: settings);
        }, "reconcile");
    }

    internal async Task<bool> LiftAsync(DateTimeOffset until, CancellationToken token)
    {
        if (!CanLift || _state?.Target is not { } target || until <= DateTimeOffset.UtcNow)
            return false;
        return await RunAsync(async () =>
        {
            Save(_state with { LiftUntil = until, RestoreReportPending = true });
            await ApplyAsync(target, lifted: true, maintenance: true, token);
            _liftInThisProcess = true;
            WriteDiagnostic("lifted", "lift", "complete", target.Version);
        }, "lift");
    }

    internal bool PrepareMaintenanceDesktop() => Run(() =>
    {
        _state ??= Load();
        var target = _state.Target?.CleanChromeProfile == true ? _state.Target : _desired;
        if (target?.CleanChromeProfile == true)
        {
            _diagnosticVersion = target.Version;
            SetProfile("maintenance");
        }
    }, "prepare_maintenance", clearErrors: false);

    internal bool SaveLayout()
    {
        var version = StoredVersion;
        _stage = "shortcut_layout";
        _setting = null;
        try
        {
            Save(_state! with { Layout = CaptureLayout() });
            return true;
        }
        catch (Exception error) when (IsWindowsError(error))
        {
            ClientLog.Exception("windows-restrictions", error, "save desktop layout");
            WriteDiagnostic("failed", "save_layout", _stage, version, error);
            return false;
        }
    }

    internal void ConfirmRestore() => Run(() => Save(_state! with { RestoreReportPending = false }), "confirm_restore");

    private void RestoreWallpaper(WindowsRestrictionsSnapshot target)
    {
        _stage = "wallpaper_restore";
        _setting = null;
        if (target.LockWallpaper && (_state!.WallpaperPath is not { } path ||
            !new WindowsDesktopWallpaper().TryApply(path, static () => { })))
            throw new InvalidOperationException("The assigned wallpaper could not be restored");
    }

    private async Task ApplyAsync(WindowsRestrictionsSnapshot target, bool lifted, bool maintenance,
        CancellationToken token)
    {
        _stage = "desktop_acl";
        _setting = null;
        var acl = await WindowsDesktopAclClient.SyncAsync(target.ReadOnlyDesktop, lifted,
            lifted ? _state!.LiftUntil : null, token);
        _stage = acl.Stage ?? "desktop_acl";
        _setting = null;
        _desktopPath = acl.Path;
        if (!acl.Ok)
        {
            _reasonOverride = acl.Reason ?? "operation_failed";
            _hresultOverride = acl.HResult;
            _win32Override = acl.Win32 == 0 ? null : acl.Win32;
            throw DesktopAclError(acl.Reason);
        }
        _desktopPath = null;
        _stage = "desktop_acl";
        _setting = null;
        if (_state!.DesktopAclActive != acl.Active)
            Save(_state with { DesktopAclActive = acl.Active });

        _stage = "shortcut_layout";
        _setting = null;
        if (target.RestoreShortcutLayout && _state.Layout is null)
            Save(_state with { Layout = CaptureLayout(), RestoreLayoutPending = true });
        if (target.CleanChromeProfile || _state.Profile is not null)
            SetProfile(target.CleanChromeProfile ? maintenance ? "maintenance" : "game" : null);
        else if (target.BlockChromeDownloads || _state.Policies?.Any(policy => policy.Key == Chrome) == true)
        {
            _stage = "chrome_process";
            _setting = null;
            CloseProcesses("chrome");
        }

        const string wallpaper = @"Software\Microsoft\Windows\CurrentVersion\Policies\ActiveDesktop";
        const string display = @"Software\Microsoft\Windows\CurrentVersion\Policies\System";
        const string explorer = @"Software\Microsoft\Windows\CurrentVersion\Policies\Explorer";
        _stage = "wallpaper_policy";
        _setting = "no_changing_wallpaper";
        ReconcilePolicy(wallpaper, "NoChangingWallPaper", !lifted && target.LockWallpaper ? 1 : null);
        _setting = null;
        _setting = "no_disp_background_page";
        ReconcilePolicy(display, "NoDispBackgroundPage", !lifted && target.LockWallpaper ? 1 : null);
        _setting = null;
        _stage = "theme_policy";
        _setting = "no_themes_tab";
        ReconcilePolicy(explorer, "NoThemesTab", !lifted && target.LockTheme ? 1 : null);
        _setting = null;
        _setting = "no_disp_appearance_page";
        ReconcilePolicy(display, "NoDispAppearancePage", !lifted && target.LockTheme ? 1 : null);
        _setting = null;
        _stage = "chrome_download_policy";
        _setting = "chrome_download_restrictions";
        ReconcilePolicy(Chrome, "DownloadRestrictions", !lifted && target.BlockChromeDownloads ? 3 : null);
        _setting = null;

        _stage = "refresh_policies";
        _setting = null;
        RefreshPolicies();
    }

    private void SetProfile(string? profile)
    {
        if (_state!.Profile is null && profile is null &&
            _state.Policies?.Any(policy => policy.Key == Chrome && policy.Name == "UserDataDir") != true)
            return;
        _stage = "chrome_process";
        _setting = null;
        CloseProcesses("chrome");
        _stage = "chrome_cleanup";
        _setting = null;
        if (_state.Profile is { } previous)
            DeleteProfile(previous);
        if (profile is not null && profile != _state.Profile)
            DeleteProfile(profile);
        _stage = "chrome_profile_policy";
        _setting = "chrome_browser_signin";
        ReconcilePolicy(Chrome, "BrowserSignin", profile is null ? null : 0);
        _setting = null;
        _setting = "chrome_sync_disabled";
        ReconcilePolicy(Chrome, "SyncDisabled", profile is null ? null : 1);
        _setting = null;
        _setting = "chrome_user_data_dir";
        ReconcilePolicy(Chrome, "UserDataDir", profile is null ? null : Path.Combine(_profiles, profile));
        _setting = null;
        Save(_state with { Profile = profile });
    }

    private void DeleteProfile(string profile)
    {
        if (profile is not ("game" or "maintenance"))
            throw new InvalidDataException("Unknown Chrome profile");
        try
        {
            if ((File.GetAttributes(_profiles) & FileAttributes.ReparsePoint) != 0)
                throw new IOException("Chrome profile root is redirected");
            var path = Path.Combine(_profiles, profile);
            if ((File.GetAttributes(path) & FileAttributes.ReparsePoint) != 0)
                throw new IOException("Chrome profile directory is redirected");
            // Directory.Delete does not recurse into nested directory junctions on Windows.
            Directory.Delete(path, recursive: true);
        }
        catch (FileNotFoundException) { }
        catch (DirectoryNotFoundException) { }
    }

    private void ReconcilePolicy(string key, string name, object? desired)
    {
        var policies = _state!.Policies ?? [];
        var policy = policies.SingleOrDefault(item => item.Key == key && item.Name == name);
        if (desired is null)
        {
            if (policy is null)
                return;
            SetPolicy(policy, apply: false);
            Save(_state with { Policies = policies.Where(item => item != policy).ToArray() });
            return;
        }

        var value = new Value(desired is int ? RegistryValueKind.DWord : RegistryValueKind.String,
            JsonSerializer.SerializeToElement(desired));
        if (policy is not null && !Matches(policy.Desired, value))
        {
            SetPolicy(policy, apply: false);
            Save(_state with { Policies = policies.Where(item => item != policy).ToArray() });
            policy = null;
        }
        if (policy is null)
        {
            using var registry = Registry.CurrentUser.OpenSubKey(key);
            var original = ReadValue(registry, name);
            if (original is not null && !Matches(original, value))
                throw new InvalidOperationException($"Conflicting user policy: {name}");
            policy = new Policy(key, name, original, value);
            Save(_state with { Policies = [.. _state.Policies ?? [], policy] });
        }
        SetPolicy(policy, apply: true);
    }

    private State Load()
    {
        try
        {
            var bytes = ProtectedData.Unprotect(File.ReadAllBytes(_path), null, DataProtectionScope.CurrentUser);
            return JsonSerializer.Deserialize<State>(bytes) ?? throw new InvalidDataException("Missing restrictions state");
        }
        catch (FileNotFoundException) { return new State(); }
        catch (DirectoryNotFoundException) { return new State(); }
    }

    private void Save(State state)
    {
        var previousStage = _stage;
        var previousSetting = _setting;
        _stage = "state";
        _setting = null;
        Directory.CreateDirectory(directory);
        var temporary = _path + ".tmp";
        var bytes = ProtectedData.Protect(JsonSerializer.SerializeToUtf8Bytes(state), null, DataProtectionScope.CurrentUser);
        using (var stream = new FileStream(temporary, FileMode.Create, FileAccess.Write, FileShare.None))
        {
            stream.Write(bytes);
            stream.Flush(flushToDisk: true);
        }
        File.Move(temporary, _path, overwrite: true);
        _state = state;
        _stage = previousStage;
        _setting = previousSetting;
    }

    private bool Run(Action action, string operation, bool clearErrors = true) =>
        RunAsync(() =>
        {
            action();
            return Task.CompletedTask;
        }, operation, clearErrors).GetAwaiter().GetResult();

    private async Task<bool> RunAsync(Func<Task> action, string operation, bool clearErrors = true)
    {
        _diagnosticVersion = StoredVersion;
        _stage = "state";
        _setting = null;
        _desktopPath = null;
        _reasonOverride = null;
        _hresultOverride = null;
        _win32Override = null;
        try
        {
            await action();
            if (clearErrors)
            {
                _failed = null;
                _failedLocally = false;
                _lastError = null;
                _lastDiagnostic = null;
            }
            return true;
        }
        catch (Exception error) when (IsWindowsError(error))
        {
            // Heartbeat still reports against the requested version; the log describes the local operation.
            _failed = (_desired ?? _state?.Target)?.Version;
            _failedLocally = true;
            if (_lastError != error.Message)
                ClientLog.Exception("windows-restrictions", error, "local policy reconciliation");
            _lastError = error.Message;
            WriteDiagnostic("failed", operation, _stage, _diagnosticVersion, error);
            return false;
        }
    }

    private static string SettingsList(WindowsRestrictionsSnapshot target)
    {
        var settings = new List<string>();
        if (target.ReadOnlyDesktop)
            settings.Add("desktop_acl");
        if (target.RestoreShortcutLayout)
            settings.Add("shortcut_layout");
        if (target.LockWallpaper)
        {
            settings.Add("no_changing_wallpaper");
            settings.Add("no_disp_background_page");
        }
        if (target.LockTheme)
        {
            settings.Add("no_themes_tab");
            settings.Add("no_disp_appearance_page");
        }
        if (target.BlockChromeDownloads)
            settings.Add("chrome_download_restrictions");
        if (target.CleanChromeProfile)
        {
            settings.Add("chrome_profile_cleanup");
            settings.Add("chrome_browser_signin");
            settings.Add("chrome_sync_disabled");
            settings.Add("chrome_user_data_dir");
        }
        return settings.Count == 0 ? "none" : string.Join(",", settings);
    }

    private void WriteDiagnostic(string outcome, string operation, string stage, Guid? version,
        Exception? error = null, string? settings = null)
    {
        var line = $"outcome={outcome} operation={operation} stage={stage}";
        if (_setting is not null)
            line += $" setting={_setting}";
        if (settings is not null)
            line += $" settings={settings}";
        line += $" version={version?.ToString("D") ?? "unknown"}";
        if (error is not null)
        {
            // Never copy exception messages to the transport record.
            var reason = _reasonOverride ?? error switch
            {
                UnauthorizedAccessException or System.Security.SecurityException => "access_denied",
                Win32Exception { NativeErrorCode: 5 } => "access_denied",
                Win32Exception => "windows_error",
                CryptographicException => "protected_state_error",
                JsonException or InvalidDataException => "invalid_state",
                InvalidOperationException when error.Message.StartsWith("Conflicting user policy: ", StringComparison.Ordinal) => "policy_conflict",
                InvalidOperationException when error.Message == "Explorer has not saved the desktop layout" => "layout_missing",
                InvalidOperationException when error.Message == "Desktop permissions were changed outside HubShell" => "acl_changed",
                InvalidOperationException when error.Message == "The desktop still permits changes" => "desktop_writable",
                IOException when error.Message.EndsWith(" is redirected", StringComparison.Ordinal) => "redirected_path",
                IOException => "io_error",
                _ => "operation_failed",
            };
            line += $" reason={reason} hresult=0x{(_hresultOverride ?? error.HResult):X8}";
            if ((_win32Override ?? (error as Win32Exception)?.NativeErrorCode) is { } win32)
                line += FormattableString.Invariant($" win32={win32}");
            // shortcut: export ordinary profile Desktop paths only; extend explicitly for other layouts.
            if (stage is "public_desktop_acl" or "user_desktop_acl" && _desktopPath is { } desktop &&
                Regex.IsMatch(desktop, @"\A[A-Za-z]:\\Users\\[\p{L}\p{N}_. -]{1,64}\\Desktop\z", RegexOptions.IgnoreCase))
                line += $" path=\"{desktop.Replace('\\', '/')}\"";
            if (_lastDiagnostic == line)
                return;
            _lastDiagnostic = line;
        }
        ClientLog.Info("windows-restrictions", line);
    }

    private static bool IsWindowsError(Exception error) => error is IOException or UnauthorizedAccessException or
        System.Security.SecurityException or Win32Exception or InvalidOperationException or
        CryptographicException or JsonException or InvalidDataException or ArgumentException;

    private static Exception DesktopAclError(string? reason) => reason switch
    {
        "access_denied" => new UnauthorizedAccessException("Desktop ACL access was denied"),
        "windows_error" => new Win32Exception(0),
        "acl_changed" => new InvalidOperationException("Desktop permissions were changed outside HubShell"),
        "desktop_writable" => new InvalidOperationException("The desktop still permits changes"),
        "redirected_path" => new IOException("Windows desktop is redirected"),
        "invalid_state" => new InvalidDataException("Desktop ACL state is invalid"),
        "protected_state_error" => new CryptographicException("Desktop ACL state is not protected"),
        "io_error" => new IOException("Desktop ACL operation failed"),
        _ => new InvalidOperationException("Desktop ACL operation failed"),
    };
}
