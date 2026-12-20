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

    [Fact]
    public void HueAndDisplayIdsMatchNvapiLayout()
    {
        var hue = NvidiaColorReset.CreateHueInfo();
        var ids = NvidiaColorReset.CreateGpuDisplayIds();

        Assert.Equal(12, Marshal.SizeOf<NvidiaColorReset.NvHueInfo>());
        Assert.Equal(0x1000Cu, hue.Version);
        Assert.Equal(16, Marshal.SizeOf<NvidiaColorReset.NvGpuDisplayIds>());
        Assert.Equal(0x30010u, ids.Version);
    }

    [Fact]
    public void NeutralGammaCorrectionMatchesNvapiLayout()
    {
        var gamma = NvidiaColorReset.CreateNeutralGammaCorrection();

        Assert.Equal(12296, Marshal.SizeOf<NvidiaColorReset.NvGammaCorrectionEx>());
        Assert.Equal(0x13008u, gamma.Version);
        Assert.Equal(1u, gamma.Unknown);
        Assert.Equal(3072, gamma.GammaRampEx.Length);
        for (var index = 0; index < 1024; index++)
        {
            var expected = index / 1023f;
            Assert.Equal(expected, gamma.GammaRampEx[3 * index]);
            Assert.Equal(expected, gamma.GammaRampEx[3 * index + 1]);
            Assert.Equal(expected, gamma.GammaRampEx[3 * index + 2]);
        }
    }

    [Fact]
    public void RampDeltaUsesMaximumPerEntryDifference()
    {
        var expected = NvidiaColorReset.CreateNeutralRamp();
        var actual = expected.ToArray();

        actual[100] = (ushort)(actual[100] + NvidiaColorReset.GammaRampTolerance);
        Assert.Equal(NvidiaColorReset.GammaRampTolerance, NvidiaColorReset.MaxRampDelta(expected, actual));
        actual[100]++;
        Assert.Equal(NvidiaColorReset.GammaRampTolerance + 1, NvidiaColorReset.MaxRampDelta(expected, actual));
        Assert.Equal(int.MaxValue, NvidiaColorReset.MaxRampDelta(expected, actual[..^1]));
    }
}
