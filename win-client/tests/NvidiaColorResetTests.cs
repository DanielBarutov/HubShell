using System.Runtime.InteropServices;
using GameClub.Client.Windows;
using Xunit;

namespace GameClub.Client.Tests;

#pragma warning disable CA1416 // Проверяются только чистые данные без вызовов Windows API.
public sealed class NvidiaColorResetTests
{
    [Fact]
    public void NeutralRampIsLinearForAllThreeChannels()
    {
        var ramp = NvidiaColorReset.CreateNeutralRamp();

        Assert.Equal(768, ramp.Length);
        for (var channel = 0; channel < 3; channel++)
        {
            for (var i = 0; i < 256; i++)
                Assert.Equal((ushort)(i * 257), ramp[channel * 256 + i]);
        }
    }

    [Fact]
    public void NeutralDvcInfoMatchesNvapiLayoutAndDefaults()
    {
        var info = NvidiaColorReset.CreateNeutralDvcInfo();

        Assert.Equal(20, Marshal.SizeOf<NvidiaColorReset.NvDisplayDvcInfoEx>());
        Assert.Equal(0x10014u, info.Version);
        Assert.Equal(50, info.CurrentLevel);
    }
}
