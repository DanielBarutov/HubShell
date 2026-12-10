using System.Net.Http.Headers;
using System.Net.Http.Json;
using System.Runtime.Versioning;
using System.Text.Json;
using GameClub.Client.Domain;
using GameClub.Client.Infrastructure;

namespace GameClub.Client.Windows;

[SupportedOSPlatform("windows")]
internal static class WindowsUpdatePreflight
{
    internal static async Task<bool> CanReplaceAsync()
    {
        try
        {
            using var timeout = new CancellationTokenSource(TimeSpan.FromSeconds(8));
            var token = timeout.Token;
            var snapshot = await new ProtectedV2LocalLedgerStore().ReadAsync(token);
            return await FactsAreConfirmedAsync(snapshot, token);
        }
        catch (Exception error) when (error is not OutOfMemoryException)
        {
            return false;
        }
    }

    internal static async Task<bool> FactsAreConfirmedAsync(V2LocalLedgerStorageSnapshot? snapshot, CancellationToken token)
    {
        if (snapshot is null) return true;
        if (snapshot.Ledger.Status is V2LocalSessionStatus.Active or V2LocalSessionStatus.NeedsReview
            || snapshot.PendingOutbox.Count != 0 || snapshot.PendingPortalPackagePurchase is not null
            || snapshot.PendingSourceTransfer is not null
            || snapshot.PendingMinuteBonusRequest is not null || snapshot.MinuteBonusCancellationPending
            || snapshot.ServerEventIssues?.Count > 0)
            return false;

        var origin = DeploymentSettings.V2EventsHttpAddress;
        if (origin is null) return false;
        using var enrollment = new V2DeviceEnrollmentTokenProvider(
            DeploymentSettings.GrpcAddress, DeploymentSettings.EnvironmentName);
        var accessToken = await enrollment.GetAccessTokenAsync(token);
        if (string.IsNullOrEmpty(accessToken)) return false;
        var endpoint = new Uri(origin, "/api/v1/client-updates/gui/facts-confirmed"
            + $"?session_id={snapshot.Ledger.SessionId:D}&last_sequence={snapshot.Ledger.NextSequence - 1}");
        if (snapshot.Ledger.PreviousPayloadHash is { } hash)
            endpoint = new Uri(endpoint.AbsoluteUri + "&last_payload_hash=" + Uri.EscapeDataString(hash));
        using var handler = new HttpClientHandler { AllowAutoRedirect = false };
        using var http = new HttpClient(handler) { MaxResponseContentBufferSize = 4096 };
        using var request = new HttpRequestMessage(HttpMethod.Get, endpoint);
        request.Headers.Authorization = new AuthenticationHeaderValue("Bearer", accessToken);
        using var response = await http.SendAsync(request, token);
        response.EnsureSuccessStatusCode();
        var body = await response.Content.ReadFromJsonAsync<JsonElement>(token);
        return body.GetProperty("confirmed").GetBoolean();
    }
}
