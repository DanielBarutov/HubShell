using System.Text.Json;
using System.Text.Json.Nodes;
using GameClub.Client.Infrastructure.Updates;
using Xunit;

namespace GameClub.Client.Tests;

public sealed class UpdateIpcProtocolTests
{
    [Theory]
    [InlineData("activeSession")]
    [InlineData("sessionId")]
    [InlineData("lastSequence")]
    [InlineData("ready")]
    [InlineData("protocolVersion")]
    public void MissingReadinessFieldsAreNotInterpretedAsAnIdleGui(string missing)
    {
        var valid = new UpdateIpcStatus("pc-1", "installation", "v2.4.0", false, 0, true, true);
        var bytes = JsonSerializer.SerializeToUtf8Bytes(valid, UpdateIpcProtocol.Json);
        Assert.Equal(valid, JsonSerializer.Deserialize<UpdateIpcStatus>(bytes, UpdateIpcProtocol.Json));
        var message = JsonNode.Parse(bytes)!.AsObject();
        message.Remove(missing);
        Assert.Throws<JsonException>(() =>
            JsonSerializer.Deserialize<UpdateIpcStatus>(message.ToJsonString(), UpdateIpcProtocol.Json));
    }

    [Fact]
    public void StatusCarriesErrorReasonDetailAndOldRepliesStayCompatible()
    {
        var status = new UpdateIpcStatus("pc-1", "installation", "v2.4.0", false, 1, false, true,
            Closing: false, ErrorCode: UpdatePreflight.PendingFacts, ErrorDetail: "outbox=1,portal=0,transfer=0,minute=0,server_events=0");
        var bytes = JsonSerializer.SerializeToUtf8Bytes(status, UpdateIpcProtocol.Json);
        Assert.Equal(status, JsonSerializer.Deserialize<UpdateIpcStatus>(bytes, UpdateIpcProtocol.Json));

        var legacy = JsonNode.Parse(bytes)!.AsObject();
        legacy.Remove("errorDetail");
        var old = JsonSerializer.Deserialize<UpdateIpcStatus>(legacy.ToJsonString(), UpdateIpcProtocol.Json)!;
        Assert.Null(old.ErrorDetail);
        Assert.Equal(UpdatePreflight.PendingFacts, old.ErrorCode);
    }

    [Fact]
    public void ManualResultRequestCarriesReasonAndDetail()
    {
        var request = new UpdateIpcRequest("manual-result", Guid.Empty, Guid.Empty, "deferred",
            UpdatePreflight.LedgerActive, "ledger_status=Active");
        var bytes = JsonSerializer.SerializeToUtf8Bytes(request, UpdateIpcProtocol.Json);
        Assert.Equal(request, JsonSerializer.Deserialize<UpdateIpcRequest>(bytes, UpdateIpcProtocol.Json));
        var legacy = JsonSerializer.Deserialize<UpdateIpcRequest>(
            "{\"command\":\"manual-result\",\"deploymentId\":\"00000000-0000-0000-0000-000000000000\",\"roundId\":\"00000000-0000-0000-0000-000000000000\",\"result\":\"deferred\"}",
            UpdateIpcProtocol.Json)!;
        Assert.Null(legacy.Reason);
        Assert.Null(legacy.Detail);
    }
}
