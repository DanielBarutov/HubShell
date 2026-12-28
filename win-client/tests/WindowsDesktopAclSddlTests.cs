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

    [Fact]
    public void ApplyDecisionMatrixCoversKnownResetsAndForeignAcls()
    {
        var restricted = WindowsDesktopAclSddl.Restricted(OriginalSddl, ClientSid);
        var foreign = OriginalSddl.Replace("(A;OICI;0x1301bf;;;BU)", "(A;OICI;FW;;;BU)");

        Assert.Equal(DesktopAclApplyDecision.ApplyRestricted,
            WindowsDesktopAclSddl.ClassifyApply(OriginalSddl, OriginalSddl, restricted, desktopWritable: false));
        // A known Original is applied as-is even when writable: no adoption/save callback for it.
        Assert.Equal(DesktopAclApplyDecision.ApplyRestricted,
            WindowsDesktopAclSddl.ClassifyApply(OriginalSddl, OriginalSddl, restricted, desktopWritable: true));
        Assert.Equal(DesktopAclApplyDecision.NoChange,
            WindowsDesktopAclSddl.ClassifyApply(restricted, OriginalSddl, restricted, desktopWritable: false));
        Assert.Equal(DesktopAclApplyDecision.AdoptCurrent,
            WindowsDesktopAclSddl.ClassifyApply(foreign, OriginalSddl, restricted, desktopWritable: true));
        Assert.Equal(DesktopAclApplyDecision.Reject,
            WindowsDesktopAclSddl.ClassifyApply(foreign, OriginalSddl, restricted, desktopWritable: false));
    }

    [Fact]
    public void ApplyIsIdempotentAfterAdoptingForeignAcl()
    {
        var foreign = OriginalSddl.Replace("(A;OICI;0x1301bf;;;BU)", "(A;OICI;FW;;;BU)");
        var adoptedRestricted = WindowsDesktopAclSddl.Restricted(foreign, ClientSid);

        Assert.Equal(DesktopAclApplyDecision.AdoptCurrent,
            WindowsDesktopAclSddl.ClassifyApply(foreign, OriginalSddl,
                WindowsDesktopAclSddl.Restricted(OriginalSddl, ClientSid), desktopWritable: true));
        Assert.Equal(DesktopAclApplyDecision.NoChange,
            WindowsDesktopAclSddl.ClassifyApply(adoptedRestricted, foreign, adoptedRestricted, desktopWritable: false));
        Assert.Equal(DesktopAclApplyDecision.ApplyRestricted,
            WindowsDesktopAclSddl.ClassifyApply(foreign, foreign, adoptedRestricted, desktopWritable: false));
    }

    [Fact]
    public void CaptureDecisionCoversWritablePublicAndPersonalDesktops()
    {
        const string publicDesktop = @"C:\Users\Public\Desktop";
        const string personalDesktop = @"C:\Users\alice\Desktop";

        Assert.Equal(DesktopAclCaptureDecision.Capture,
            WindowsDesktopAclSddl.ClassifyCapture(personalDesktop, personalDesktop, desktopWritable: true));
        Assert.Equal(DesktopAclCaptureDecision.SkipPublicReadOnly,
            WindowsDesktopAclSddl.ClassifyCapture(publicDesktop, personalDesktop, desktopWritable: false));
        Assert.Equal(DesktopAclCaptureDecision.Reject,
            WindowsDesktopAclSddl.ClassifyCapture(personalDesktop, personalDesktop, desktopWritable: false));
        Assert.Equal(DesktopAclCaptureDecision.Reject,
            WindowsDesktopAclSddl.ClassifyCapture(publicDesktop, publicDesktop, desktopWritable: false));
        Assert.Equal(DesktopAclCaptureDecision.Reject,
            WindowsDesktopAclSddl.ClassifyCapture(@"C:\USERS\ALICE\Desktop", personalDesktop, desktopWritable: false));
    }

    [Fact]
    /// <summary>
    /// Проверяет, что при перезахвате чужого writable ACL сохраняются чужие ACE и запреты,
    /// а собственный прежний запрет для того же SID и маски не дублируется.
    /// </summary>
    public void RestrictedPreservesForeignAcesAndDenyWhenAdoptingWritableAcl()
    {
        const string foreignSid = "S-1-5-21-1111111111-2222222222-3333333333-1002";
        var ownDeny = $"(D;OICI;0x{WindowsDesktopAclSddl.DesktopWriteMask:x};;;{ClientSid})";
        var foreignDeny = $"(D;OICI;0x{WindowsDesktopAclSddl.DesktopWriteMask:x};;;{foreignSid})";
        var foreign = OriginalSddl.Replace("(A;OICI;0x1301bf;;;BU)", $"{foreignDeny}(A;OICI;FW;;;BU)");
        var withOldOwnDeny = foreign.Replace("(A;OICI;FW;;;BU)", $"{ownDeny}(A;OICI;FW;;;BU)");
        var expected = $"{OriginalSddl[..4]}{ownDeny}{foreignDeny}" +
            "(A;OICI;FW;;;BU)" +
            "(A;OICIID;FA;;;SY)" +
            "(A;OICIID;FA;;;BA)" +
            $"(A;OICIID;FA;;;{ClientSid})";

        Assert.Equal(expected, WindowsDesktopAclSddl.Restricted(foreign, ClientSid));
        Assert.Equal(expected, WindowsDesktopAclSddl.Restricted(withOldOwnDeny, ClientSid));
    }

    [Fact]
    public void EquivalentAndRestrictedPreserveUnchangedConditionalAce()
    {
        const string conditional = "(A;;0x1301bf;;;BU;(Title==\"VIP\"))";
        var withCondition = OriginalSddl.Replace("(A;OICI;0x1301bf;;;BU)", conditional);
        var canonicalCase = withCondition.Replace("0x1301bf", "0x1301BF");
        var restricted = WindowsDesktopAclSddl.Restricted(withCondition, ClientSid);

        Assert.True(WindowsDesktopAclSddl.Equivalent(withCondition, canonicalCase));
        Assert.True(WindowsDesktopAclSddl.Equivalent(restricted,
            WindowsDesktopAclSddl.Restricted(canonicalCase, ClientSid)));
        Assert.Contains(conditional, restricted, StringComparison.Ordinal);
        Assert.False(WindowsDesktopAclSddl.Equivalent(withCondition,
            withCondition.Replace("\"VIP\"", "\"VIP2\"")));
        Assert.Equal(DesktopAclApplyDecision.NoChange,
            WindowsDesktopAclSddl.ClassifyApply(restricted, withCondition, restricted, desktopWritable: false));
        Assert.Equal(DesktopAclRestoreDecision.RestoreOriginal,
            WindowsDesktopAclSddl.ClassifyRestore(restricted, withCondition, restricted, desktopWritable: false));
    }

    [Fact]
    public void ConditionalAceWithParenthesisInStringLiteralIsParsedAndPreserved()
    {
        const string conditional = "(A;;0x1301bf;;;BU;(Title==\"VIP)\"))";
        var withLiteral = OriginalSddl.Replace("(A;OICI;0x1301bf;;;BU)", conditional);
        var restricted = WindowsDesktopAclSddl.Restricted(withLiteral, ClientSid);

        Assert.True(WindowsDesktopAclSddl.Equivalent(withLiteral, withLiteral));
        Assert.Equal(
            $"{withLiteral[..4]}(D;OICI;0x{WindowsDesktopAclSddl.DesktopWriteMask:x};;;{ClientSid})" +
            withLiteral[4..],
            restricted);
        Assert.Equal(DesktopAclApplyDecision.NoChange,
            WindowsDesktopAclSddl.ClassifyApply(restricted, withLiteral, restricted, desktopWritable: false));
        Assert.Equal(DesktopAclRestoreDecision.RestoreOriginal,
            WindowsDesktopAclSddl.ClassifyRestore(restricted, withLiteral, restricted, desktopWritable: false));
    }
}
