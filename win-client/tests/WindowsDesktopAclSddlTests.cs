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

    [Fact]
    public void EquivalentTreatsHexAndCanonicalRightsAsSameAcl()
    {
        var restricted = WindowsDesktopAclSddl.Restricted(OriginalSddl, ClientSid);
        var canonicalDeny = $"(D;OICI;DCLCRPDTCRSD;;;{ClientSid})";
        var canonicalRestricted = OriginalSddl.Replace(
            "(A;OICI;0x1301bf;;;BU)",
            $"{canonicalDeny}(A;OICI;0x1301bf;;;BU)");

        Assert.True(WindowsDesktopAclSddl.Equivalent(restricted, canonicalRestricted));
    }

    [Fact]
    public void EquivalentReturnsFalseForDifferentRightsOrAces()
    {
        var restricted = WindowsDesktopAclSddl.Restricted(OriginalSddl, ClientSid);

        Assert.False(WindowsDesktopAclSddl.Equivalent(OriginalSddl, restricted));
        Assert.False(WindowsDesktopAclSddl.Equivalent(restricted, restricted.Replace("0x10156", "0x1")));
        Assert.False(WindowsDesktopAclSddl.Equivalent(restricted, restricted + "(A;;FA;;;WD)"));
        Assert.False(WindowsDesktopAclSddl.Equivalent(restricted, "not-sddl"));
    }

    [Fact]
    public void RestoreDecisionMatrixCoversKnownResetsAndForeignAcls()
    {
        var restricted = WindowsDesktopAclSddl.Restricted(OriginalSddl, ClientSid);
        var foreign = OriginalSddl.Replace("(A;OICI;0x1301bf;;;BU)", "(A;OICI;FW;;;BU)");

        Assert.Equal(DesktopAclRestoreDecision.NoChange,
            WindowsDesktopAclSddl.ClassifyRestore(OriginalSddl, OriginalSddl, restricted, desktopWritable: true));
        Assert.Equal(DesktopAclRestoreDecision.RestoreOriginal,
            WindowsDesktopAclSddl.ClassifyRestore(restricted, OriginalSddl, restricted, desktopWritable: false));
        Assert.Equal(DesktopAclRestoreDecision.AdoptCurrent,
            WindowsDesktopAclSddl.ClassifyRestore(foreign, OriginalSddl, restricted, desktopWritable: true));
        Assert.Equal(DesktopAclRestoreDecision.Reject,
            WindowsDesktopAclSddl.ClassifyRestore(foreign, OriginalSddl, restricted, desktopWritable: false));
    }

    [Fact]
    public void RestoreIsIdempotentAfterRestoringOrAdopting()
    {
        var restricted = WindowsDesktopAclSddl.Restricted(OriginalSddl, ClientSid);
        var foreign = OriginalSddl.Replace("(A;OICI;0x1301bf;;;BU)", "(A;OICI;FW;;;BU)");

        Assert.Equal(DesktopAclRestoreDecision.RestoreOriginal,
            WindowsDesktopAclSddl.ClassifyRestore(restricted, OriginalSddl, restricted, desktopWritable: false));
        Assert.Equal(DesktopAclRestoreDecision.NoChange,
            WindowsDesktopAclSddl.ClassifyRestore(OriginalSddl, OriginalSddl, restricted, desktopWritable: false));

        var adoptedRestricted = WindowsDesktopAclSddl.Restricted(foreign, ClientSid);
        Assert.Equal(DesktopAclRestoreDecision.AdoptCurrent,
            WindowsDesktopAclSddl.ClassifyRestore(foreign, OriginalSddl, restricted, desktopWritable: true));
        Assert.Equal(DesktopAclRestoreDecision.NoChange,
            WindowsDesktopAclSddl.ClassifyRestore(foreign, foreign, adoptedRestricted, desktopWritable: false));
    }

    [Fact]
    public void RestoreRecognizesCanonicalEquivalentAcls()
    {
        var restricted = WindowsDesktopAclSddl.Restricted(OriginalSddl, ClientSid);
        var canonicalOriginal = OriginalSddl.Replace("0x1301bf", "0x1301BF");
        var canonicalDeny = $"(D;OICI;DCLCRPDTCRSD;;;{ClientSid})";
        var canonicalRestricted = OriginalSddl.Replace(
            "(A;OICI;0x1301bf;;;BU)",
            $"{canonicalDeny}(A;OICI;0x1301BF;;;BU)");

        Assert.Equal(DesktopAclRestoreDecision.NoChange,
            WindowsDesktopAclSddl.ClassifyRestore(canonicalOriginal, OriginalSddl, restricted, desktopWritable: false));
        Assert.Equal(DesktopAclRestoreDecision.RestoreOriginal,
            WindowsDesktopAclSddl.ClassifyRestore(canonicalRestricted, OriginalSddl, restricted, desktopWritable: false));
    }

    [Fact]
    public void RestrictedRemovesCanonicalDenyWithoutDuplicatingIt()
    {
        var restricted = WindowsDesktopAclSddl.Restricted(OriginalSddl, ClientSid);
        var canonicalDeny = $"(D;OICI;DCLCRPDTCRSD;;;{ClientSid})";
        var canonicalRestricted = OriginalSddl.Replace(
            "(A;OICI;0x1301bf;;;BU)",
            $"{canonicalDeny}(A;OICI;0x1301bf;;;BU)");

        Assert.Equal(restricted, WindowsDesktopAclSddl.Restricted(canonicalRestricted, ClientSid));
    }
}
