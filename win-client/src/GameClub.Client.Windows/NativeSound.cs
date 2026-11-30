using System.Runtime.InteropServices;
using System.Text;
using GameClub.Client.Application;

namespace GameClub.Client.Windows;

internal static class NativeSound
{
    private const uint SoundAsync = 0x0001;
    private const uint SoundNoDefault = 0x0002;
    private const uint SoundMemory = 0x0004;
    private const uint SoundFilename = 0x00020000;

    private static readonly Dictionary<int, byte[]> StandardSounds = new()
    {
        [1] = LoadStandardSound(1),
        [5] = LoadStandardSound(5),
        [30] = LoadStandardSound(30),
    };

    public static void PlayStandard(int thresholdMinutes)
    {
        if (StandardSounds.TryGetValue(thresholdMinutes, out var wave)
            && PlayMemorySound(Marshal.UnsafeAddrOfPinnedArrayElement(wave, 0),
                IntPtr.Zero, SoundAsync | SoundMemory | SoundNoDefault))
        {
            return;
        }

        if (!MessageBeep(0x00000040))
        {
            ClientLog.Warning("time-notification", "Windows could not play the standard sound");
        }
    }

    private static byte[] LoadStandardSound(int thresholdMinutes)
    {
        using var stream = typeof(NativeSound).Assembly.GetManifestResourceStream(
            $"TimeNotification.{thresholdMinutes}min.wav")!;
        // WinMM reads the pinned buffer after PlaySound returns.
        var wave = GC.AllocateUninitializedArray<byte>((int)stream.Length, pinned: true);
        stream.ReadExactly(wave);
        return wave;
    }

    public static void PlayCustom(string path, int thresholdMinutes)
    {
        if (path.EndsWith(".wav", StringComparison.OrdinalIgnoreCase))
        {
            if (!PlaySound(path, IntPtr.Zero, SoundAsync | SoundFilename | SoundNoDefault))
            {
                PlayStandard(thresholdMinutes);
            }
            return;
        }

        _ = Task.Run(() =>
        {
            var alias = $"hubshell_{Guid.NewGuid():N}";
            if (path.Contains('"')
                || mciSendString($"open \"{path}\" type mpegvideo alias {alias}", null, 0, IntPtr.Zero) != 0)
            {
                PlayStandard(thresholdMinutes);
                return;
            }

            try
            {
                if (mciSendString($"play {alias} wait", null, 0, IntPtr.Zero) != 0)
                {
                    PlayStandard(thresholdMinutes);
                }
            }
            finally
            {
                mciSendString($"close {alias}", null, 0, IntPtr.Zero);
            }
        });
    }

    [DllImport("user32.dll")]
    [return: MarshalAs(UnmanagedType.Bool)]
    private static extern bool MessageBeep(uint type);

    [DllImport("winmm.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    [return: MarshalAs(UnmanagedType.Bool)]
    private static extern bool PlaySound(string sound, IntPtr module, uint flags);

    [DllImport("winmm.dll", EntryPoint = "PlaySoundW", ExactSpelling = true)]
    [return: MarshalAs(UnmanagedType.Bool)]
    private static extern bool PlayMemorySound(IntPtr sound, IntPtr module, uint flags);

    [DllImport("winmm.dll", CharSet = CharSet.Unicode)]
    private static extern uint mciSendString(
        string command,
        StringBuilder? returnValue,
        uint returnLength,
        IntPtr callback);
}
