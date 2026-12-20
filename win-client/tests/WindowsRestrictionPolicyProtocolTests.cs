using System.Text.Json;
using GameClub.Client.Windows;
using Xunit;

namespace GameClub.Client.Tests;

public sealed class WindowsRestrictionPolicyProtocolTests
{
    private static readonly string ProfileRoot = Path.Combine(Path.GetTempPath(), "HubShell", "chrome-profiles");

    private static string SerializeRequest(PolicyWriteRequest request) =>
        JsonSerializer.Serialize(request, WindowsRestrictionPolicyProtocol.Json);

    private static string SerializeResult(PolicyWriteResult result) =>
        JsonSerializer.Serialize(result, WindowsRestrictionPolicyProtocol.Json);

    private static string SerializeObject(object value) =>
        JsonSerializer.Serialize(value, WindowsRestrictionPolicyProtocol.Json);

    [Fact]
    public void ParsesAndAllowsDwordDeleteAndProfileRequests()
    {
        var dword = new PolicyWriteRequest(WindowsRestrictionPolicyProtocol.Version,
            WindowsRestrictionPolicyProtocol.ActiveDesktopKey, WindowsRestrictionPolicyProtocol.NoChangingWallPaper,
            "dword", 1, null);
        Assert.True(WindowsRestrictionPolicyProtocol.TryParseRequest(SerializeRequest(dword), out var parsedDword));
        Assert.Equal(dword, parsedDword);
        Assert.True(WindowsRestrictionPolicyProtocol.IsAllowedRequest(parsedDword, null));

        var delete = new PolicyWriteRequest(WindowsRestrictionPolicyProtocol.Version,
            WindowsRestrictionPolicyProtocol.ChromePolicyKey, WindowsRestrictionPolicyProtocol.UserDataDir,
            null, null, null);
        Assert.True(WindowsRestrictionPolicyProtocol.TryParseRequest(SerializeRequest(delete), out var parsedDelete));
        Assert.True(WindowsRestrictionPolicyProtocol.IsAllowedKeyName(parsedDelete.Key, parsedDelete.Name));
        Assert.True(WindowsRestrictionPolicyProtocol.IsAllowedRequest(parsedDelete, null));

        var game = Path.Combine(ProfileRoot, "game");
        var profile = new PolicyWriteRequest(WindowsRestrictionPolicyProtocol.Version,
            WindowsRestrictionPolicyProtocol.ChromePolicyKey, WindowsRestrictionPolicyProtocol.UserDataDir,
            "string", null, game);
        Assert.True(WindowsRestrictionPolicyProtocol.TryParseRequest(SerializeRequest(profile), out var parsedProfile));
        Assert.True(WindowsRestrictionPolicyProtocol.IsAllowedRequest(parsedProfile, ProfileRoot));
        Assert.True(WindowsRestrictionPolicyProtocol.IsAllowedProfilePath(
            Path.Combine(ProfileRoot, "maintenance"), ProfileRoot));
        Assert.True(WindowsRestrictionPolicyProtocol.IsAllowedProfilePath(game.ToUpperInvariant(), ProfileRoot));
    }

    [Theory]
    [InlineData(WindowsRestrictionPolicyProtocol.ActiveDesktopKey,
        WindowsRestrictionPolicyProtocol.NoChangingWallPaper, 1)]
    [InlineData(WindowsRestrictionPolicyProtocol.SystemPolicyKey,
        WindowsRestrictionPolicyProtocol.NoDispBackgroundPage, 1)]
    [InlineData(WindowsRestrictionPolicyProtocol.SystemPolicyKey,
        WindowsRestrictionPolicyProtocol.NoDispAppearancePage, 1)]
    [InlineData(WindowsRestrictionPolicyProtocol.ExplorerPolicyKey,
        WindowsRestrictionPolicyProtocol.NoThemesTab, 1)]
    [InlineData(WindowsRestrictionPolicyProtocol.ChromePolicyKey,
        WindowsRestrictionPolicyProtocol.DownloadRestrictions, 3)]
    [InlineData(WindowsRestrictionPolicyProtocol.ChromePolicyKey,
        WindowsRestrictionPolicyProtocol.BrowserSignin, 0)]
    [InlineData(WindowsRestrictionPolicyProtocol.ChromePolicyKey,
        WindowsRestrictionPolicyProtocol.SyncDisabled, 1)]
    public void AllowsEveryListedDwordPolicy(string key, string name, int value)
    {
        Assert.True(WindowsRestrictionPolicyProtocol.IsAllowedKeyName(key, name));
        Assert.True(WindowsRestrictionPolicyProtocol.IsAllowedDword(key, name, value));
        Assert.False(WindowsRestrictionPolicyProtocol.IsAllowedDword(key, name, value + 1));
    }

    [Fact]
    public void RejectsForeignKeysNamesValuesAndProfilePaths()
    {
        Assert.False(WindowsRestrictionPolicyProtocol.IsAllowedKeyName(@"Software\Policies\Microsoft\Other", "Name"));
        Assert.False(WindowsRestrictionPolicyProtocol.IsAllowedKeyName(
            WindowsRestrictionPolicyProtocol.ChromePolicyKey, "Other"));
        Assert.False(WindowsRestrictionPolicyProtocol.IsAllowedDword(
            WindowsRestrictionPolicyProtocol.ChromePolicyKey, WindowsRestrictionPolicyProtocol.UserDataDir, 1));
        Assert.False(WindowsRestrictionPolicyProtocol.IsAllowedProfilePath(
            Path.Combine(ProfileRoot, "other"), ProfileRoot));
        Assert.False(WindowsRestrictionPolicyProtocol.IsAllowedProfilePath(
            Path.Combine(ProfileRoot, "game", "nested"), ProfileRoot));
        Assert.False(WindowsRestrictionPolicyProtocol.IsAllowedProfilePath(
            Path.Combine(Path.GetTempPath(), "other", "game"), ProfileRoot));
        Assert.False(WindowsRestrictionPolicyProtocol.IsAllowedProfilePath("relative/game", ProfileRoot));
        Assert.False(WindowsRestrictionPolicyProtocol.IsAllowedProfilePath(null, ProfileRoot));
        Assert.False(WindowsRestrictionPolicyProtocol.IsAllowedProfilePath(
            Path.Combine(ProfileRoot, "game"), null));
        Assert.False(WindowsRestrictionPolicyProtocol.IsAllowedRequest(
            new PolicyWriteRequest(WindowsRestrictionPolicyProtocol.Version,
                WindowsRestrictionPolicyProtocol.ActiveDesktopKey, WindowsRestrictionPolicyProtocol.NoChangingWallPaper,
                "string", null, Path.Combine(ProfileRoot, "game")), ProfileRoot));
        Assert.False(WindowsRestrictionPolicyProtocol.IsAllowedRequest(
            new PolicyWriteRequest(WindowsRestrictionPolicyProtocol.Version,
                WindowsRestrictionPolicyProtocol.ChromePolicyKey, WindowsRestrictionPolicyProtocol.UserDataDir,
                "string", null, Path.Combine(ProfileRoot, "other")), ProfileRoot));
    }

    [Fact]
    public void RequestParsingIsStrict()
    {
        var fields = new
        {
            ProtocolVersion = WindowsRestrictionPolicyProtocol.Version,
            Key = WindowsRestrictionPolicyProtocol.ActiveDesktopKey,
            Name = WindowsRestrictionPolicyProtocol.NoChangingWallPaper,
            Kind = "dword",
            Dword = 1,
            Text = (string?)null,
        };
        Assert.True(WindowsRestrictionPolicyProtocol.TryParseRequest(
            SerializeObject(fields), out _));
        Assert.False(WindowsRestrictionPolicyProtocol.TryParseRequest(
            SerializeObject(new
            {
                fields.ProtocolVersion, fields.Key, fields.Name, fields.Kind, fields.Dword, fields.Text,
                ProtocolVersionExtra = 1,
            }), out _));
        Assert.False(WindowsRestrictionPolicyProtocol.TryParseRequest(
            SerializeObject(new
            {
                ProtocolVersion = WindowsRestrictionPolicyProtocol.Version + 1,
                fields.Key, fields.Name, fields.Kind, fields.Dword, fields.Text,
            }), out _));
        Assert.False(WindowsRestrictionPolicyProtocol.TryParseRequest(
            SerializeObject(new
            {
                fields.ProtocolVersion, fields.Key, fields.Name, Kind = "dword", Dword = 1, Text = "unexpected",
            }), out _));
        Assert.False(WindowsRestrictionPolicyProtocol.TryParseRequest(
            SerializeObject(new
            {
                fields.ProtocolVersion, fields.Key, fields.Name, Kind = (string?)null, Dword = 1,
                Text = (string?)null,
            }), out _));
        Assert.False(WindowsRestrictionPolicyProtocol.TryParseRequest(
            SerializeObject(new
            {
                fields.ProtocolVersion, fields.Key, fields.Name, Kind = "DWord", fields.Dword, fields.Text,
            }), out _));
        Assert.False(WindowsRestrictionPolicyProtocol.TryParseRequest(
            SerializeObject(new
            {
                fields.ProtocolVersion, Key = (string?)null, fields.Name, fields.Kind, fields.Dword, fields.Text,
            }), out _));
        Assert.False(WindowsRestrictionPolicyProtocol.TryParseRequest("not-json", out _));
        Assert.False(WindowsRestrictionPolicyProtocol.TryParseRequest(
            new string('x', WindowsRestrictionPolicyProtocol.MaxLineLength + 1), out _));
    }

    [Fact]
    public void ResultParsingIsStrict()
    {
        var ok = new PolicyWriteResult(WindowsRestrictionPolicyProtocol.Version, true, null, 0, 0);
        Assert.True(WindowsRestrictionPolicyProtocol.TryParseResult(SerializeResult(ok), out var parsedOk));
        Assert.True(parsedOk.Ok);

        foreach (var reason in new[]
                 {
                     "access_denied", "windows_error", "policy_conflict", "operation_failed", "invalid_request",
                 })
        {
            var failure = new PolicyWriteResult(WindowsRestrictionPolicyProtocol.Version, false, reason, 5, 5);
            Assert.True(WindowsRestrictionPolicyProtocol.TryParseResult(SerializeResult(failure), out var parsedFailure));
            Assert.Equal(reason, parsedFailure.Reason);
        }

        Assert.False(WindowsRestrictionPolicyProtocol.TryParseResult(
            SerializeResult(new PolicyWriteResult(WindowsRestrictionPolicyProtocol.Version, false, "other", 0, 0)), out _));
        Assert.False(WindowsRestrictionPolicyProtocol.TryParseResult(
            SerializeResult(new PolicyWriteResult(WindowsRestrictionPolicyProtocol.Version, true, "access_denied", 0, 0)),
            out _));
        Assert.False(WindowsRestrictionPolicyProtocol.TryParseResult(
            SerializeResult(new PolicyWriteResult(WindowsRestrictionPolicyProtocol.Version, true, null, 5, 0)), out _));
        Assert.False(WindowsRestrictionPolicyProtocol.TryParseResult(
            SerializeResult(new PolicyWriteResult(WindowsRestrictionPolicyProtocol.Version + 1, true, null, 0, 0)),
            out _));
        Assert.False(WindowsRestrictionPolicyProtocol.TryParseResult(
            SerializeObject(new
            {
                ProtocolVersion = WindowsRestrictionPolicyProtocol.Version, Ok = true, Reason = (string?)null,
                HResult = 0, Win32 = 0, Extra = 1,
            }), out _));
        Assert.False(WindowsRestrictionPolicyProtocol.TryParseResult(null, out _));
    }
}
