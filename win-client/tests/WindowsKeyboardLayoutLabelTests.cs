using GameClub.Client.Windows;
using Xunit;

namespace GameClub.Client.Tests;

public sealed class WindowsKeyboardLayoutLabelTests
{
    [Theory]
    [InlineData(0x0419, "RU")]
    [InlineData(0x0409, "EN")]
    [InlineData(0x0000, "")]
    [InlineData(0xDEAD, "")]
    public void FormatsLanguageIdAsTwoLetterCode(int languageId, string expected) =>
        Assert.Equal(expected, WindowsKeyboardLayoutLabel.FromHandle(new IntPtr(languageId)));

    [Fact]
    public void UsesOnlyLowWordOfLayoutHandle() =>
        Assert.Equal("RU", WindowsKeyboardLayoutLabel.FromHandle(new IntPtr(0x0000F0010419)));
}
