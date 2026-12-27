using System.Buffers.Binary;
using System.Net;
using System.Security.Cryptography;
using GameClub.Client.Application.Ports;
using GameClub.Client.Contracts.Devices.V2;
using GameClub.Client.Domain;
using GameClub.Client.Infrastructure;
using GameClub.Client.Windows;
using Google.Protobuf;
using Grpc.Core;
using Microsoft.AspNetCore.Builder;
using Microsoft.AspNetCore.Hosting;
using Microsoft.AspNetCore.Http;
using Microsoft.AspNetCore.Server.Kestrel.Core;
using Microsoft.Extensions.Logging;
using SkiaSharp;
using Xunit;

namespace GameClub.Client.Tests;

public sealed class V2WallpaperTransportTests
{
    private const int MaxWallpaperBytes = 5 * 1024 * 1024;
    private const string Device = "test-device";
    private const string Wallpaper = "test-wallpaper";
    private const string Token = "test-device-token";
    private const string Service = "/gameclub.devices.v2.DeviceControlService";

    [Theory]
    [InlineData(MaxWallpaperBytes)]
    [InlineData(MaxWallpaperBytes + 1)]
    public async Task CachesOriginalWallpaperFromV2WireOnlyWithinFileLimit(int bytes)
    {
        // По gRPC файл ровно 5 МиБ сохраняется байт в байт, а лишний байт отклоняется без записи в кеш.
        var original = CreateJpeg(bytes);
        var hash = Convert.ToHexString(SHA256.HashData(original));
        var response = new DeviceWallpaperResponse
        {
            MediaType = "image/jpeg",
            Content = ByteString.CopyFrom(original),
        };
        Assert.True(response.CalculateSize() > MaxWallpaperBytes);

        await using var app = CreateLoopbackServer();
        app.MapPost($"{Service}/DownloadWallpaper", async (HttpContext context) =>
        {
            Assert.Equal($"Bearer {Token}", context.Request.Headers.Authorization.ToString());
            var request = await ReadGrpcRequestAsync(context, DeviceWallpaperRequest.Parser);
            Assert.Equal(Device, request.DeviceId);
            Assert.Equal(Wallpaper, request.WallpaperId);
            await WriteGrpcResponseAsync(context, response);
        });
        await app.StartAsync();
        await using var client = new V2GrpcBackendClient(new Uri(Assert.Single(app.Urls)), new TestTokenProvider());
        var directory = Directory.CreateTempSubdirectory("wallpaper-wire-");
        try
        {
            var cache = new WorkstationWallpaperCache(directory.FullName);
            Task<(string, ReadOnlyMemory<byte>)> Download(CancellationToken token) =>
                client.DownloadWallpaperAsync(Device, Wallpaper, token);

            if (bytes > MaxWallpaperBytes)
            {
                await Assert.ThrowsAsync<InvalidDataException>(() => cache.GetAsync(hash, Download, default));
                Assert.Empty(directory.GetFiles());
                return;
            }

            var path = await cache.GetAsync(hash, Download, default);
            var cached = await File.ReadAllBytesAsync(path);
            Assert.True(original.AsSpan().SequenceEqual(cached));
            Assert.Equal(hash, Convert.ToHexString(SHA256.HashData(cached)));
            Assert.Equal(path, await new WorkstationWallpaperCache(directory.FullName).GetAsync(hash,
                _ => throw new InvalidOperationException("Проверенный файл не нужно скачивать повторно."), default));
        }
        finally
        {
            directory.Delete(recursive: true);
        }
    }

    [Fact]
    public async Task HeartbeatKeepsTheStandardGrpcReceiveLimit()
    {
        // Обычный heartbeat проходит, но лимит загрузки обоев не разрешает увеличенный ответ heartbeat.
        await using var app = CreateLoopbackServer();
        app.MapPost($"{Service}/Heartbeat", async (HttpContext context) =>
        {
            var request = await ReadGrpcRequestAsync(context, DeviceHeartbeatRequest.Parser);
            await WriteGrpcResponseAsync(context, new DeviceHeartbeatResponse
            {
                DeviceId = request.DeviceId,
                Theme = request.ClientVersion == "large-response" ? new string('x', 4 * 1024 * 1024) : "",
            });
        });
        await app.StartAsync();
        await using var client = new V2GrpcBackendClient(new Uri(Assert.Single(app.Urls)), new TestTokenProvider());

        var heartbeat = await client.SendHeartbeatAsync(Device, "test-version", []);
        Assert.Equal(Device, heartbeat.DeviceId);

        var error = await Assert.ThrowsAsync<RpcException>(() => client.SendHeartbeatAsync(Device, "large-response", []));
        Assert.Equal(StatusCode.ResourceExhausted, error.StatusCode);
    }

    [Fact]
    public async Task HeartbeatReadsCustomAccentAndMissingFieldWithoutRetainingOldColor()
    {
        // Клиент читает акцент из V2, а ответ без поля возвращает настройки темы без старого цвета.
        await using var app = CreateLoopbackServer();
        app.MapPost($"{Service}/Heartbeat", async (HttpContext context) =>
        {
            var request = await ReadGrpcRequestAsync(context, DeviceHeartbeatRequest.Parser);
            var response = new DeviceHeartbeatResponse { DeviceId = request.DeviceId, Theme = "vip" };
            if (request.ClientVersion == "with-accent")
                response.AccentColor = "#F80A11";
            await WriteGrpcResponseAsync(context, response);
        });
        await app.StartAsync();
        await using var client = new V2GrpcBackendClient(new Uri(Assert.Single(app.Urls)), new TestTokenProvider());

        var customized = await client.SendHeartbeatAsync(Device, "with-accent", []);
        Assert.Equal("#F80A11", customized.AccentColor);
        var legacy = await client.SendHeartbeatAsync(Device, "legacy-response", []);
        Assert.Equal("vip", legacy.Theme);
        Assert.Empty(legacy.AccentColor);
    }

    [Fact]
    public async Task HeartbeatReadsCustomGameProcessesAndAcceptsLegacyResponse()
    {
        await using var app = CreateLoopbackServer();
        app.MapPost($"{Service}/Heartbeat", async (HttpContext context) =>
        {
            var request = await ReadGrpcRequestAsync(context, DeviceHeartbeatRequest.Parser);
            var response = new DeviceHeartbeatResponse { DeviceId = request.DeviceId };
            if (request.ClientVersion != "legacy")
            {
                response.CustomGameProcesses.Add(new CustomGameProcess
                {
                    GameKey = "custom_game",
                    ProcessName = "pubg.exe",
                    Active = true,
                    Revision = 7,
                });
                response.CustomGameProcesses.Add(new CustomGameProcess
                {
                    GameKey = "disabled_game",
                    ProcessName = "old.exe",
                    Active = false,
                    Revision = 8,
                });
            }
            await WriteGrpcResponseAsync(context, response);
        });
        await app.StartAsync();
        await using var client = new V2GrpcBackendClient(new Uri(Assert.Single(app.Urls)), new TestTokenProvider());

        var withRules = await client.SendHeartbeatAsync(Device, "current", []);
        Assert.Equal([
            new CustomGameProcessSnapshot("custom_game", "pubg.exe", true, 7),
            new CustomGameProcessSnapshot("disabled_game", "old.exe", false, 8),
        ], withRules.CustomGameProcesses);
        Assert.Empty((await client.SendHeartbeatAsync(Device, "legacy", [])).CustomGameProcesses!);
    }

    [Fact]
    public async Task HeartbeatDistinguishesOffRestrictionsFromALegacyResponse()
    {
        // Явное отключение всех флагов имеет версию; отсутствие поля у старого сервера не имеет.
        var version = Guid.NewGuid();
        var reports = new List<WindowsRestrictionsReport?>();
        await using var app = CreateLoopbackServer();
        app.MapPost($"{Service}/Heartbeat", async (HttpContext context) =>
        {
            var request = await ReadGrpcRequestAsync(context, DeviceHeartbeatRequest.Parser);
            reports.Add(request.WindowsRestrictionsReport);
            var response = new DeviceHeartbeatResponse { DeviceId = request.DeviceId };
            if (request.ClientVersion != "legacy")
                response.WindowsRestrictions = new WindowsRestrictions
                {
                    Version = version.ToString("D"),
                    LockWallpaper = request.ClientVersion == "enabled",
                    CleanChromeProfile = request.ClientVersion == "enabled",
                };
            await WriteGrpcResponseAsync(context, response);
        });
        await app.StartAsync();
        await using var client = new V2GrpcBackendClient(new Uri(Assert.Single(app.Urls)), new TestTokenProvider());

        var enabled = (await client.SendHeartbeatAsync(Device, "enabled", [])).WindowsRestrictions;
        Assert.NotNull(enabled);
        Assert.True(enabled.LockWallpaper);
        Assert.True(enabled.CleanChromeProfile);
        Assert.Null((await client.SendHeartbeatAsync(Device, "legacy", [])).WindowsRestrictions);
        var off = (await client.SendHeartbeatAsync(Device, "off", [],
            windowsRestrictionsReport: new())).WindowsRestrictions;
        Assert.NotNull(off);
        Assert.Equal(version, off.Version);
        Assert.False(off.LockWallpaper);
        Assert.False(off.CleanChromeProfile);
        Assert.Null(reports[1]);
        Assert.Equal(new WindowsRestrictionsReport(), reports[2]);
        Assert.Equal("", reports[2]!.FailedReason);

        var failedVersion = Guid.NewGuid();
        _ = await client.SendHeartbeatAsync(Device, "failed", [],
            windowsRestrictionsReport: new(FailedVersion: failedVersion.ToString("D"),
                FailedReason: "acl_changed"));
        Assert.Equal(failedVersion.ToString("D"), reports[3]!.FailedVersion);
        Assert.Equal("acl_changed", reports[3]!.FailedReason);
    }

    private static WebApplication CreateLoopbackServer()
    {
        var builder = WebApplication.CreateSlimBuilder(new WebApplicationOptions
        {
            Args = [],
            EnvironmentName = "Testing",
            ContentRootPath = Path.GetTempPath(),
        });
        builder.Configuration.Sources.Clear();
        builder.Logging.ClearProviders();
        builder.WebHost.ConfigureKestrel(options =>
            options.Listen(IPAddress.Loopback, 0, listen => listen.Protocols = HttpProtocols.Http2));
        return builder.Build();
    }

    private static async Task<T> ReadGrpcRequestAsync<T>(HttpContext context, MessageParser<T> parser)
        where T : IMessage<T>
    {
        using var buffer = new MemoryStream();
        await context.Request.Body.CopyToAsync(buffer, context.RequestAborted);
        var frame = buffer.ToArray();
        Assert.Equal(0, frame[0]);
        Assert.Equal(frame.Length - 5, BinaryPrimitives.ReadInt32BigEndian(frame.AsSpan(1)));
        return parser.ParseFrom(frame, 5, frame.Length - 5);
    }

    private static async Task WriteGrpcResponseAsync(HttpContext context, IMessage message)
    {
        // Стаб отправляет стандартный несжатый gRPC-кадр и успешный HTTP/2 trailer.
        var body = message.ToByteArray();
        var prefix = new byte[5];
        BinaryPrimitives.WriteInt32BigEndian(prefix.AsSpan(1), body.Length);
        context.Response.ContentType = "application/grpc";
        await context.Response.Body.WriteAsync(prefix, context.RequestAborted);
        await context.Response.Body.WriteAsync(body, context.RequestAborted);
        context.Response.AppendTrailer("grpc-status", "0");
    }

    private static byte[] CreateJpeg(int size)
    {
        using var bitmap = new SKBitmap(1, 1);
        bitmap.Erase(SKColors.Magenta);
        using var encoded = bitmap.Encode(SKEncodedImageFormat.Jpeg, 90);
        var jpeg = encoded.ToArray();
        var result = new byte[size];
        jpeg.AsSpan(0, 2).CopyTo(result);
        var offset = 2;
        // Сегменты комментариев доводят валидный JPEG до нужного размера без изменения изображения.
        while (size - jpeg.Length + 2 - offset > 0)
        {
            var segment = Math.Min(60_000, size - jpeg.Length + 2 - offset);
            result[offset] = 0xff;
            result[offset + 1] = 0xfe;
            BinaryPrimitives.WriteUInt16BigEndian(result.AsSpan(offset + 2), (ushort)(segment - 2));
            offset += segment;
        }
        jpeg.AsSpan(2).CopyTo(result.AsSpan(offset));
        return result;
    }

    private sealed class TestTokenProvider : ITokenProvider
    {
        public ValueTask<string?> GetAccessTokenAsync(CancellationToken cancellationToken = default) =>
            ValueTask.FromResult<string?>(Token);
    }
}
