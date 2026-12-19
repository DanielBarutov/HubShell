using GameClub.Client.Windows;
using Xunit;

namespace GameClub.Client.Tests;

public sealed class WindowsDesktopAclSddlTests
{
    private const string ClientSid = "S-1-5-21-1111111111-2222222222-3333333333-1001";
    private static readonly string OriginalSddl =
        "D:AI(A;OICI;0x1301bf;;;BU)" +
        "(A;OICIID;FA;;;SY)" +
        "(A;OICIID;FA;;;BA)" +
        $"(A;OICIID;FA;;;{ClientSid})";

    [Fact]
    public void RestrictedStartsWithExplicitDenyAndPreservesEveryOriginalAce()
    {
        var restricted = WindowsDesktopAclSddl.Restricted(OriginalSddl, ClientSid);

        Assert.Equal(0x00010156, WindowsDesktopAclSddl.DesktopWriteMask);
        Assert.Equal(
            $"{OriginalSddl[..4]}(D;OICI;0x{WindowsDesktopAclSddl.DesktopWriteMask:x};;;{ClientSid})" + OriginalSddl[4..],
            restricted);
        Assert.True(restricted.IndexOf("D;OICI;", StringComparison.Ordinal)
            < restricted.IndexOf(";;;BU)", StringComparison.Ordinal));
    }

    [Fact]
    public void RestrictedIsIdempotentAndDropsPreviousExplicitDenyForSameSid()
    {
        var restricted = WindowsDesktopAclSddl.Restricted(OriginalSddl, ClientSid);
        Assert.Equal(restricted, WindowsDesktopAclSddl.Restricted(restricted, ClientSid));

        var oldDeny = $"(D;OICI;0x{WindowsDesktopAclSddl.DesktopWriteMask:x};;;{ClientSid})";
        var withOldDeny = OriginalSddl.Replace("(A;OICI;0x1301bf;;;BU)",
            $"(A;OICI;0x1301bf;;;BU){oldDeny}");
        Assert.Equal(restricted, WindowsDesktopAclSddl.Restricted(withOldDeny, ClientSid));
    }
}
