using System.ComponentModel;
using System.Diagnostics;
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
    private readonly WindowsDesktopAclFailureTracker _failures = new();
    private readonly WindowsRestrictionsEntryGate _entry = new();
    private State? _state;
    private bool _stateLoaded;
    private WindowsRestrictionsSnapshot? _desired;
    private bool _right;
    private bool _liftInThisProcess;
    private Guid? _failed;
    private bool _failedLocally;
    private string? _failedReason;
    private bool _initialized;
    private bool _desktopExposed;
    private bool _maintenanceWasOpen;
    private bool _desktopClosed;
    private bool _profileCleanupPending;
    private long _nextAttemptAt;
    private string? _lastDiagnostic;
    private Guid? _diagnosticVersion;
    private string _stage = "state";
    private string? _setting;
    private string? _desktopPath;
    private string? _reasonOverride;
    private int? _hresultOverride;
    private int? _win32Override;
    private int _passFailures;
    private bool _passRealFailure;

    private Guid? StoredVersion => _state?.Target?.Version ?? _state?.Applied;

    private bool ChromeCleanupPending =>
        _state?.Profile == "maintenance" || _profileCleanupPending && _state?.Profile is not null;

    private bool SoftPending =>
        !_initialized || _failedLocally ||
        _desired is not null && _desired.Version != _state?.Applied ||
        _state?.Target is { } target && target.Version != _state.Applied ||
        _desktopClosed && _state?.RestoreLayoutPending == true;

    internal bool LiftActive => _state?.LiftUntil is not null;
    internal bool NeedsRestoreReport => _state?.RestoreReportPending == true && !LiftActive && !_failedLocally;
    internal bool RestoreFailed => _failedLocally && LiftActive && !_liftInThisProcess;
    internal bool EntryHardBlocked => LiftActive || NeedsRestoreReport || ChromeCleanupPending;
    internal string? FailureReason => _failedLocally ? _failedReason : null;
    internal bool CanLift => _right && !LiftActive && !_failedLocally && !NeedsRestoreReport &&
        (_state?.Policies?.Length > 0 || _state?.DesktopAclActive == true || CanSaveLayout);
    internal bool CanSaveLayout => _state?.Target?.RestoreShortcutLayout == true;
    internal bool CanOpenMaintenanceDesktop => _state is not null &&
        (_state?.Target?.CleanChromeProfile == true || _desired?.CleanChromeProfile == true
            ? _state?.Profile == "maintenance"
            : _state?.Profile is null);
    internal string? EntryBlock =>
        EvaluateEntry() is WindowsRestrictionsEntryDecision.Wait or WindowsRestrictionsEntryDecision.HardBlock
            ? WindowsRestrictionsEntryPolicy.BlockMessage : null;

    private WindowsRestrictionsEntryDecision EvaluateEntry() =>
        _entry.Evaluate(new WindowsRestrictionsEntryStatus(
            SoftPending, LiftActive, NeedsRestoreReport, ChromeCleanupPending));
    internal WindowsRestrictionsReportSnapshot Report(Guid? wallpaperFailure)
    {
        var failed = _failed ?? (wallpaperFailure == _desired?.Version && wallpaperFailure != _state?.Applied
            ? wallpaperFailure : null);
        return new(
            LiftActive || NeedsRestoreReport || _failedLocally ? null : _state?.Applied?.ToString("D"),
            failed?.ToString("D"),
            _failed is not null ? _failedReason : null);
    }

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
        if (_desktopClosed)
            _profileCleanupPending = true;
    }

    internal async Task<bool> ReconcileAsync(bool maintenance, bool desktopExposed, bool sessionActive,
        Func<Guid, string?> confirmedWallpaper, CancellationToken token)
    {
        if (Stopwatch.GetTimestamp() < _nextAttemptAt)
        {
            _ = EvaluateEntry();
            return !_failedLocally;
        }
        return await RunAsync(async () =>
        {
            EnsureState();
            _diagnosticVersion = StoredVersion;
            var state = _state!;
            if (_desktopClosed && state.Profile is not null)
                _profileCleanupPending = true;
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
            var allOk = true;
            var coreOk = true;
            string? settings = null;
            string? successOutcome = null;
            if (idle && target is not null && (state.Applied != target.Version || !_initialized && state.Target is not null))
            {
                _diagnosticVersion = target.Version;
                if (state.Target != target || state.Applied is not null)
                    Save(state with { Target = target, Applied = null, WallpaperPath = wallpaper });
                if (returning && !await TryStageAsync("reconcile", "wallpaper_restore", null,
                        () => { RestoreWallpaper(target); return Task.CompletedTask; }))
                {
                    allOk = false;
                    coreOk = false;
                }
                var outcome = await ApplyAsync(target, inLift, maintenance, "reconcile", token);
                allOk &= outcome.AllSucceeded;
                coreOk &= outcome.CoreSucceeded;
                appliedInThisPass = true;
                if (outcome.AllSucceeded)
                {
                    if (!inLift)
                        settings = SettingsList(target);
                    _stage = "state";
                    _setting = null;
                    Save(_state! with { Applied = target.Version });
                    successOutcome = returning ? "restored" : "applied";
                }
            }
            else if (returning && state.Target is { } applied)
            {
                if (!await TryStageAsync("reconcile", "wallpaper_restore", null,
                        () => { RestoreWallpaper(applied); return Task.CompletedTask; }))
                {
                    allOk = false;
                    coreOk = false;
                }
                var outcome = await ApplyAsync(applied, lifted: false, maintenance, "reconcile", token);
                allOk &= outcome.AllSucceeded;
                coreOk &= outcome.CoreSucceeded;
                appliedInThisPass = true;
                if (outcome.AllSucceeded)
                {
                    settings = SettingsList(applied);
                    successOutcome = "restored";
                }
            }

            if (idle && _state!.Target is { } current)
            {
                var profile = current.CleanChromeProfile ? maintenance ? "maintenance" : "game" : null;
                if (!appliedInThisPass &&
                    (_profileCleanupPending || _state.Profile != profile || _desktopExposed && !maintenance))
                {
                    if (!await TryStageAsync("reconcile", "chrome_process", null,
                            () => { SetProfile(profile); return Task.CompletedTask; }))
                    {
                        allOk = false;
                        coreOk = false;
                    }
                }
                if (_state.RestoreLayoutPending && !inLift && !maintenance &&
                    (returning || _desktopExposed || _maintenanceWasOpen || !_initialized || _failedLocally))
                {
                    if (current.RestoreShortcutLayout && _state.Layout is { } layout)
                    {
                        if (!await TryStageAsync("reconcile", "shortcut_layout", null,
                                () => { RestoreLayout(layout); return Task.CompletedTask; }))
                        {
                            allOk = false;
                        }
                        else
                        {
                            Save(_state with { RestoreLayoutPending = false });
                        }
                    }
                    else
                    {
                        Save(_state with { RestoreLayoutPending = false });
                    }
                }
                if (current.RestoreShortcutLayout && !_state.RestoreLayoutPending)
                    Save(_state with { RestoreLayoutPending = true });
            }
            if (returning && coreOk)
                Save(_state! with { LiftUntil = null, RestoreReportPending = true });
            if (idle || desktopExposed)
            {
                _desktopExposed = desktopExposed;
                _maintenanceWasOpen = maintenance;
                _desktopClosed = false;
            }
            if (allOk)
            {
                _initialized = true;
                if (appliedInThisPass)
                    LogSuccess("reconcile", successOutcome, _diagnosticVersion, settings);
            }
        }, "reconcile");
    }

    internal async Task<bool> LiftAsync(DateTimeOffset until, CancellationToken token)
    {
        EnsureState();
        if (!CanLift || _state?.Target is not { } target || until <= DateTimeOffset.UtcNow)
            return false;
        return await RunAsync(async () =>
        {
            Save(_state with { LiftUntil = until, RestoreReportPending = true });
            var outcome = await ApplyAsync(target, lifted: true, maintenance: true, "lift", token);
            if (!outcome.AllSucceeded)
                return;
            _liftInThisProcess = true;
            LogSuccess("lift", "lifted", target.Version);
        }, "lift");
    }

    internal bool PrepareMaintenanceDesktop() => Run(() =>
    {
        EnsureState();
        var target = _state!.Target?.CleanChromeProfile == true ? _state.Target : _desired;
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
        _desktopPath = null;
        _reasonOverride = null;
        _hresultOverride = null;
        _win32Override = null;
        try
        {
            Save(_state! with { Layout = CaptureLayout() });
            _lastDiagnostic = null;
            return true;
        }
        catch (Exception error) when (IsWindowsError(error))
        {
            var failure = ClassifyFailure(error);
            var line = DiagnosticPrefix("failed", "save_layout", _stage, version, settings: null) +
                $" {WindowsDesktopAclDiagnostics.FormatFailure(failure)}";
            if (_lastDiagnostic == line)
                return false;
            _lastDiagnostic = line;
            ClientLog.Exception("windows-restrictions", error, "save desktop layout");
            ClientLog.Info("windows-restrictions", line);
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

    private readonly record struct ApplyOutcome(bool AllSucceeded, bool CoreSucceeded);

    private async Task<ApplyOutcome> ApplyAsync(WindowsRestrictionsSnapshot target, bool lifted, bool maintenance,
        string operation, CancellationToken token)
    {
        var aclOk = await TryStageAsync(operation, "desktop_acl", null, async () =>
        {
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
        });

        const string wallpaper = @"Software\Microsoft\Windows\CurrentVersion\Policies\ActiveDesktop";
        const string display = @"Software\Microsoft\Windows\CurrentVersion\Policies\System";
        const string explorer = @"Software\Microsoft\Windows\CurrentVersion\Policies\Explorer";
        var wallpaperOk = await TryStageAsync(operation, "wallpaper_policy", "no_changing_wallpaper",
            () => { ReconcilePolicy(wallpaper, "NoChangingWallPaper", !lifted && target.LockWallpaper ? 1 : null); return Task.CompletedTask; });
        wallpaperOk &= await TryStageAsync(operation, "wallpaper_policy", "no_disp_background_page",
            () => { ReconcilePolicy(display, "NoDispBackgroundPage", !lifted && target.LockWallpaper ? 1 : null); return Task.CompletedTask; });
        var themeOk = await TryStageAsync(operation, "theme_policy", "no_themes_tab",
            () => { ReconcilePolicy(explorer, "NoThemesTab", !lifted && target.LockTheme ? 1 : null); return Task.CompletedTask; });
        themeOk &= await TryStageAsync(operation, "theme_policy", "no_disp_appearance_page",
            () => { ReconcilePolicy(display, "NoDispAppearancePage", !lifted && target.LockTheme ? 1 : null); return Task.CompletedTask; });
        var chromePolicyOk = await TryStageAsync(operation, "chrome_download_policy", "chrome_download_restrictions",
            () => { ReconcilePolicy(Chrome, "DownloadRestrictions", !lifted && target.BlockChromeDownloads ? 3 : null); return Task.CompletedTask; });
        var policiesOk = wallpaperOk && themeOk && chromePolicyOk;

        var layoutOk = true;
        if (target.RestoreShortcutLayout && _state!.Layout is null)
        {
            layoutOk = await TryStageAsync(operation, "shortcut_layout", null, () =>
            {
                var layout = CaptureLayout();
                Save(_state! with { Layout = layout, RestoreLayoutPending = true });
                return Task.CompletedTask;
            });
        }
        var chromeOk = true;
        if (target.CleanChromeProfile || _state!.Profile is not null)
        {
            chromeOk = await TryStageAsync(operation, "chrome_process", null, () =>
            {
                SetProfile(target.CleanChromeProfile ? maintenance ? "maintenance" : "game" : null);
                return Task.CompletedTask;
            });
        }
        else if (target.BlockChromeDownloads || _state!.Policies?.Any(policy => policy.Key == Chrome) == true)
        {
            chromeOk = await TryStageAsync(operation, "chrome_process", null, () =>
            {
                CloseProcesses("chrome");
                return Task.CompletedTask;
            });
        }

        var refreshOk = await TryStageAsync(operation, "refresh_policies", null, () =>
        {
            RefreshPolicies();
            return Task.CompletedTask;
        });

        var allOk = aclOk && policiesOk && chromeOk && layoutOk && refreshOk;
        return new ApplyOutcome(allOk, aclOk && policiesOk && chromeOk && refreshOk);
    }

    private void SetProfile(string? profile)
    {
        if (_state!.Profile is null && profile is null &&
            _state.Policies?.Any(policy => policy.Key == Chrome && policy.Name == "UserDataDir") != true)
            return;
        _profileCleanupPending = true;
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
        _profileCleanupPending = false;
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

    private void EnsureState()
    {
        if (_stateLoaded)
            return;
        _state = Load();
        _stateLoaded = true;
        if (_state.Profile is not null)
            _profileCleanupPending = true;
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
        ClearFailureOverrides();
        _passFailures = 0;
        _passRealFailure = false;
        _failures.BeginAttempt();
        try
        {
            await action();
        }
        catch (Exception error) when (IsWindowsError(error))
        {
            RecordFailure(operation, error);
        }
        if (_passFailures > 0)
        {
            if (operation == "reconcile")
                _nextAttemptAt = Stopwatch.GetTimestamp() + DelayTicks(_failures.RetryDelay);
            return !_passRealFailure;
        }
        _nextAttemptAt = 0;
        if (clearErrors)
        {
            if (_failures.Failures > 0)
                LogSuccess(operation, null, _diagnosticVersion);
            _failed = null;
            _failedLocally = false;
            _failedReason = null;
            _lastDiagnostic = null;
        }
        return true;
    }

    private async Task<bool> TryStageAsync(string operation, string stage, string? setting, Func<Task> action)
    {
        _stage = stage;
        _setting = setting;
        ClearFailureOverrides();
        try
        {
            await action();
            return true;
        }
        catch (Exception error) when (IsWindowsError(error))
        {
            // Save/state errors lose the original recovery state; stop mutating stages in this pass.
            if (_stage == "state")
                throw;
            RecordFailure(operation, error);
            return false;
        }
    }

    private void RecordFailure(string operation, Exception error)
    {
        var failure = ClassifyFailure(error);
        var record = _failures.RecordFailure(operation, _stage, failure, _setting);
        var pendingRace = operation == "reconcile" && !_failedLocally
            && WindowsDesktopAclDiagnostics.IsExpectedStartupRace(failure.Reason)
            && _failures.Failures < WindowsDesktopAclFailureTracker.FastAttempts;
        if (!pendingRace)
        {
            // Heartbeat still reports against the requested version; the log describes the local operation.
            _failed = (_desired ?? _state?.Target)?.Version;
            _failedLocally = true;
            _failedReason = failure.Reason;
            _passRealFailure = true;
        }
        _passFailures++;
        if (record is not null)
        {
            if (!pendingRace)
                ClientLog.Exception("windows-restrictions", error, "local policy reconciliation");
            ClientLog.Info("windows-restrictions", DiagnosticFailureLine(operation, record));
        }
        ClearFailureOverrides();
    }

    private void ClearFailureOverrides()
    {
        _desktopPath = null;
        _reasonOverride = null;
        _hresultOverride = null;
        _win32Override = null;
    }

    private static long DelayTicks(TimeSpan delay) =>
        (long)(delay.TotalSeconds * Stopwatch.Frequency);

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

    private void LogSuccess(string operation, string? outcome, Guid? version, string? settings = null)
    {
        var record = _failures.RecordSuccess(outcome ?? "applied");
        if (record.Outcome == "recovered")
        {
            var line = DiagnosticPrefix("recovered", operation, "complete", version, settings);
            if (record.LastFailure is { } failure)
                line += $" {WindowsDesktopAclDiagnostics.FormatFailure(failure)}";
            line += $" {WindowsDesktopAclDiagnostics.FormatAttempts(record.Attempts, record.ElapsedMs)}";
            ClientLog.Info("windows-restrictions", line);
        }
        else if (outcome is not null)
        {
            var line = DiagnosticPrefix(outcome, operation, "complete", version, settings) +
                $" {WindowsDesktopAclDiagnostics.FormatAttempts(record.Attempts, record.ElapsedMs)}";
            ClientLog.Info("windows-restrictions", line);
        }
    }

    private string DiagnosticPrefix(string outcome, string operation, string stage, Guid? version,
        string? settings)
    {
        var line = $"outcome={outcome} operation={operation} stage={stage}";
        if (_setting is not null)
            line += $" setting={_setting}";
        if (settings is not null)
            line += $" settings={settings}";
        line += $" version={version?.ToString("D") ?? "unknown"}";
        return line;
    }

    private string DiagnosticFailureLine(string operation, DesktopAclFailureRecord record)
    {
        var line = DiagnosticPrefix(record.Outcome, operation, _stage, _diagnosticVersion, settings: null) +
            $" {WindowsDesktopAclDiagnostics.FormatFailure(record.Failure)}";
        // shortcut: export ordinary profile Desktop paths only; extend explicitly for other layouts.
        if (_stage is "public_desktop_acl" or "user_desktop_acl" && _desktopPath is { } desktop &&
            Regex.IsMatch(desktop, @"\A[A-Za-z]:\\Users\\[\p{L}\p{N}_. -]{1,64}\\Desktop\z", RegexOptions.IgnoreCase))
            line += $" path=\"{desktop.Replace('\\', '/')}\"";
        line += $" {WindowsDesktopAclDiagnostics.FormatAttempts(record.Attempts, record.ElapsedMs)}";
        return line;
    }

    private DesktopAclFailure ClassifyFailure(Exception error)
    {
        // Never copy exception messages to the transport record.
        if (_reasonOverride is { } reason && WindowsDesktopAclDiagnostics.IsKnownReason(reason))
            return new DesktopAclFailure(reason, _hresultOverride ?? error.HResult, _win32Override);
        return error switch
        {
            UnauthorizedAccessException or System.Security.SecurityException =>
                new DesktopAclFailure("access_denied", error.HResult, null),
            Win32Exception { NativeErrorCode: 5 } =>
                new DesktopAclFailure("access_denied", error.HResult, 5),
            Win32Exception windows =>
                new DesktopAclFailure("windows_error", error.HResult, windows.NativeErrorCode),
            CryptographicException =>
                new DesktopAclFailure("protected_state_error", error.HResult, null),
            JsonException or InvalidDataException =>
                new DesktopAclFailure("invalid_state", error.HResult, null),
            InvalidOperationException when error.Message.StartsWith("Conflicting user policy: ", StringComparison.Ordinal) =>
                new DesktopAclFailure("policy_conflict", error.HResult, null),
            InvalidOperationException when error.Message == "Explorer has not saved the desktop layout" =>
                new DesktopAclFailure("layout_missing", error.HResult, null),
            InvalidOperationException when error.Message == "Desktop permissions were changed outside HubShell" =>
                new DesktopAclFailure("acl_changed", error.HResult, null),
            InvalidOperationException when error.Message == "The desktop still permits changes" =>
                new DesktopAclFailure("desktop_writable", error.HResult, null),
            IOException when error.Message.EndsWith(" is redirected", StringComparison.Ordinal) =>
                new DesktopAclFailure("redirected_path", error.HResult, null),
            IOException => new DesktopAclFailure("io_error", error.HResult, null),
            _ => new DesktopAclFailure("operation_failed", error.HResult, null),
        };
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
