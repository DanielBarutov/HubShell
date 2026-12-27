using GameClub.Client.Domain;
using Xunit;

namespace GameClub.Client.Tests;

public sealed class ClientPortalTariffDurationTests
{
    [Theory]
    [InlineData(0, "0 мин")]
    [InlineData(45, "45 мин")]
    [InlineData(59, "59 мин")]
    [InlineData(60, "1 ч")]
    [InlineData(61, "1 ч 1 мин")]
    [InlineData(90, "1 ч 30 мин")]
    [InlineData(119, "1 ч 59 мин")]
    [InlineData(120, "2 ч")]
    [InlineData(1440, "24 ч")]
    public void TariffDurationSummaryUsesHoursAndMinutes(int minutes, string expected)
    {
        var tariff = new ClientPortalTariff(
            Id: "tariff-1",
            Name: "Тариф",
            ZoneId: null,
            DurationMinutes: minutes,
            PriceCents: 10000,
            TimeRestricted: false,
            SaleWindowStartMinute: null,
            SaleWindowEndMinute: null,
            UsageWindowStartMinute: null,
            UsageWindowEndMinute: null,
            WindowTimezone: null,
            Audience: "all");

        Assert.Equal(expected, tariff.DurationSummary);
    }
}
