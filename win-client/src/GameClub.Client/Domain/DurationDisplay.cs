namespace GameClub.Client.Domain;

public static class DurationDisplay
{
    public static string FromMinutes(long minutes)
    {
        var hours = minutes / 60;
        var remainder = minutes % 60;
        if (hours > 0)
        {
            return remainder == 0 ? $"{hours} ч" : $"{hours} ч {remainder} мин";
        }
        return $"{remainder} мин";
    }
}
