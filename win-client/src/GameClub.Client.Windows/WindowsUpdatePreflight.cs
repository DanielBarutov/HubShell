using System.Net.Http.Headers;
using System.Net.Http.Json;
using System.Runtime.Versioning;
using System.Text.Json;
using System.Security.Cryptography;
using GameClub.Client.Application;
using GameClub.Client.Domain;
using GameClub.Client.Infrastructure;
using GameClub.Client.Infrastructure.Updates;
using Grpc.Core;

namespace GameClub.Client.Windows;

[SupportedOSPlatform("windows")]
internal static class WindowsUpdatePreflight
{
    internal static async Task<UpdatePreflightResult> CheckAsync()
    {
        V2LocalLedgerStorageSnapshot? snapshot;
        try
        {
            using var timeout = new CancellationTokenSource(TimeSpan.FromSeconds(8));
            snapshot = await new ProtectedV2LocalLedgerStore().ReadAsync(timeout.Token);
        }
        catch (Exception error) when (error is IOException or InvalidDataException or UnauthorizedAccessException
            or CryptographicException or FormatException or JsonException or OperationCanceledException
            or System.ComponentModel.Win32Exception or System.Security.SecurityException)
        {
            return Refuse(UpdatePreflight.LedgerUnreadable, UpdateDetail.Error(error));
        }
        return await CheckFactsAsync(snapshot, CancellationToken.None);
    }

    internal static async Task<UpdatePreflightResult> CheckFactsAsync(V2LocalLedgerStorageSnapshot? snapshot,
        CancellationToken token)
    {
        if (snapshot is null) return UpdatePreflightResult.Ready;
        if (snapshot.Ledger.Status is V2LocalSessionStatus.Active or V2LocalSessionStatus.NeedsReview)
        {
            var reason = snapshot.Ledger.Status == V2LocalSessionStatus.Active
                ? UpdatePreflight.LedgerActive : UpdatePreflight.LedgerNeedsReview;
            return Refuse(reason, $"ledger_status={snapshot.Ledger.Status}");
        }
        var outbox = snapshot.PendingOutbox.Count;
        var portal = snapshot.PendingPortalPackagePurchase is null ? 0 : 1;
        var transfer = snapshot.PendingSourceTransfer is null ? 0 : 1;
        var minute = snapshot.PendingMinuteBonusRequest is not null || snapshot.MinuteBonusCancellationPending ? 1 : 0;
        var serverEvents = snapshot.ServerEventIssues?.Count ?? 0;
        if (outbox != 0 || portal != 0 || transfer != 0 || minute != 0 || serverEvents != 0)
            return Refuse(UpdatePreflight.PendingFacts,
                UpdateDetail.Pending(outbox, portal, transfer, minute, serverEvents));

        using var timeout = CancellationTokenSource.CreateLinkedTokenSource(token);
        timeout.CancelAfter(TimeSpan.FromSeconds(8));
        try
        {
            var origin = DeploymentSettings.V2EventsHttpAddress;
            if (origin is null) return Refuse(UpdatePreflight.ServerAddressMissing, null);
            using var enrollment = new V2DeviceEnrollmentTokenProvider(
                DeploymentSettings.GrpcAddress, DeploymentSettings.EnvironmentName);
            string? accessToken;
            try
            {
                accessToken = await enrollment.GetAccessTokenAsync(timeout.Token);
            }
            catch (DeviceEnrollmentPendingException)
            {
                return Refuse(UpdatePreflight.DeviceNotEnrolled, "enrollment=Pending");
            }
            catch (DeviceEnrollmentDisabledException)
            {
                return Refuse(UpdatePreflight.DeviceNotEnrolled, "enrollment=Disabled");
            }
            catch (DeviceEnrollmentRejectedException)
            {
                return Refuse(UpdatePreflight.DeviceNotEnrolled, "enrollment=Rejected");
            }
            if (string.IsNullOrEmpty(accessToken))
                return Refuse(UpdatePreflight.DeviceTokenUnavailable, null);
            if (string.IsNullOrWhiteSpace(enrollment.DeviceId))
                return Refuse(UpdatePreflight.DeviceUnbound, null);
            var endpoint = new Uri(origin, "/api/v1/client-updates/gui/facts-confirmed"
                + $"?session_id={snapshot.Ledger.SessionId:D}&last_sequence={snapshot.Ledger.NextSequence - 1}");
            if (snapshot.Ledger.PreviousPayloadHash is { } hash)
                endpoint = new Uri(endpoint.AbsoluteUri + "&last_payload_hash=" + Uri.EscapeDataString(hash));
            using var handler = new HttpClientHandler { AllowAutoRedirect = false };
            using var http = new HttpClient(handler) { MaxResponseContentBufferSize = 4096 };
            using var request = new HttpRequestMessage(HttpMethod.Get, endpoint);
            request.Headers.Authorization = new AuthenticationHeaderValue("Bearer", accessToken);
            using var response = await http.SendAsync(request, timeout.Token);
            var status = (int)response.StatusCode;
            if (!response.IsSuccessStatusCode)
                return Refuse(status is 408 or 429 or >= 500 ? UpdatePreflight.ServerUnavailable
                    : UpdatePreflight.ServerRejected, FormattableString.Invariant($"http_status={status}"));
            var body = await response.Content.ReadFromJsonAsync<JsonElement>(timeout.Token);
            return body.GetProperty("confirmed").GetBoolean()
                ? UpdatePreflightResult.Ready
                : Refuse(UpdatePreflight.CheckpointUnconfirmed, "confirmed=false");
        }
        catch (OperationCanceledException) when (!token.IsCancellationRequested)
        {
            return Refuse(UpdatePreflight.ServerUnavailable, UpdateDetail.Timeout);
        }
        catch (RpcException error)
        {
            token.ThrowIfCancellationRequested();
            return Refuse(timeout.IsCancellationRequested || error.StatusCode is StatusCode.Unavailable
                    or StatusCode.DeadlineExceeded or StatusCode.ResourceExhausted
                    ? UpdatePreflight.ServerUnavailable : UpdatePreflight.ServerRejected,
                $"grpc_status={error.StatusCode}");
        }
        catch (HttpRequestException error)
        {
            return Refuse(error.HttpRequestError is HttpRequestError.NameResolutionError
                    or HttpRequestError.ConnectionError or HttpRequestError.ResponseEnded
                    ? UpdatePreflight.ServerUnavailable : UpdatePreflight.ServerRejected,
                UpdateDetail.FromException(error));
        }
        catch (Exception error) when (error is ArgumentException or JsonException or InvalidOperationException
            or KeyNotFoundException)
        {
            return Refuse(UpdatePreflight.ServerRejected, $"error={error.GetType().Name}");
        }
    }

    private static UpdatePreflightResult Refuse(string reason, string? detail)
    {
        ClientLog.Warning("update.preflight", detail is null
            ? $"deferred reason={reason}" : $"deferred reason={reason} detail={detail}");
        return new(reason, UpdatePreflight.NormalizeDetail(detail));
    }
}
