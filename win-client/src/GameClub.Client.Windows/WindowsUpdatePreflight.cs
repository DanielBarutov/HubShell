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
    internal static async Task<string?> CheckAsync()
    {
        V2LocalLedgerStorageSnapshot? snapshot;
        try
        {
            using var timeout = new CancellationTokenSource(TimeSpan.FromSeconds(8));
            snapshot = await new ProtectedV2LocalLedgerStore().ReadAsync(timeout.Token);
        }
        catch (Exception error) when (error is IOException or InvalidDataException or UnauthorizedAccessException or CryptographicException
            or FormatException or JsonException or OperationCanceledException)
        {
            return Refuse(UpdatePreflight.LedgerUnreadable, error.GetType().Name);
        }
        return await CheckFactsAsync(snapshot, CancellationToken.None);
    }

    internal static async Task<string?> CheckFactsAsync(V2LocalLedgerStorageSnapshot? snapshot, CancellationToken token)
    {
        if (snapshot is null) return null;
        if (snapshot.Ledger.Status is V2LocalSessionStatus.Active or V2LocalSessionStatus.NeedsReview)
            return Refuse(UpdatePreflight.Deferred, $"ledger_status={snapshot.Ledger.Status}");
        if (snapshot.PendingOutbox.Count != 0 || snapshot.PendingPortalPackagePurchase is not null
            || snapshot.PendingSourceTransfer is not null
            || snapshot.PendingMinuteBonusRequest is not null || snapshot.MinuteBonusCancellationPending
            || snapshot.ServerEventIssues?.Count > 0)
            return Refuse(UpdatePreflight.Deferred, "local_pending_facts_or_operations");

        using var timeout = CancellationTokenSource.CreateLinkedTokenSource(token);
        timeout.CancelAfter(TimeSpan.FromSeconds(8));
        try
        {
            var origin = DeploymentSettings.V2EventsHttpAddress;
            if (origin is null) return Refuse(UpdatePreflight.ServerRejected, "server_address_missing");
            using var enrollment = new V2DeviceEnrollmentTokenProvider(
                DeploymentSettings.GrpcAddress, DeploymentSettings.EnvironmentName);
            var accessToken = await enrollment.GetAccessTokenAsync(timeout.Token);
            if (string.IsNullOrEmpty(accessToken))
                return Refuse(UpdatePreflight.ServerRejected, "device_token_unavailable");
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
                    : UpdatePreflight.ServerRejected, $"http_status={status}");
            var body = await response.Content.ReadFromJsonAsync<JsonElement>(timeout.Token);
            return body.GetProperty("confirmed").GetBoolean()
                ? null : Refuse(UpdatePreflight.CheckpointUnconfirmed, "confirmed=false");
        }
        catch (OperationCanceledException) when (!token.IsCancellationRequested)
        {
            return Refuse(UpdatePreflight.ServerUnavailable, "timeout");
        }
        catch (RpcException error)
        {
            token.ThrowIfCancellationRequested();
            return Refuse(timeout.IsCancellationRequested || error.StatusCode is StatusCode.Unavailable or StatusCode.DeadlineExceeded
                or StatusCode.ResourceExhausted ? UpdatePreflight.ServerUnavailable : UpdatePreflight.ServerRejected,
                $"grpc_status={error.StatusCode}");
        }
        catch (HttpRequestException error)
        {
            return Refuse(error.HttpRequestError is HttpRequestError.NameResolutionError
                or HttpRequestError.ConnectionError or HttpRequestError.ResponseEnded
                ? UpdatePreflight.ServerUnavailable : UpdatePreflight.ServerRejected,
                error.HttpRequestError.ToString());
        }
        catch (Exception error) when (error is ArgumentException or JsonException or InvalidOperationException
            or KeyNotFoundException or DeviceEnrollmentPendingException or DeviceEnrollmentDisabledException
            or DeviceEnrollmentRejectedException)
        {
            return Refuse(UpdatePreflight.ServerRejected, error.GetType().Name);
        }
    }

    private static string Refuse(string reason, string detail)
    {
        ClientLog.Warning("update.preflight", $"deferred reason={reason} detail={detail}");
        return reason;
    }
}
