namespace GameClub.Client.Domain;

/// <summary>
/// Известные игры плюс активные процессы из heartbeat; обновляется без перезапуска клиента.
/// Поколение ключа разрывает непрерывность интервала при отключении или смене правила.
/// </summary>
public sealed class GameProcessCatalog
{
    private readonly object _gate = new();
    private IReadOnlyDictionary<string, string> _customProcessToKey =
        new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase);
    private IReadOnlySet<string> _customKeys = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
    private IReadOnlyDictionary<string, long> _generations =
        new Dictionary<string, long>(StringComparer.OrdinalIgnoreCase);
    private IReadOnlyDictionary<string, ulong> _activeRevisions =
        new Dictionary<string, ulong>(StringComparer.OrdinalIgnoreCase);

    public void UpdateCustom(IEnumerable<CustomGameProcessSnapshot> rules)
    {
        var processToKey = new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase);
        var revisions = new Dictionary<string, ulong>(StringComparer.OrdinalIgnoreCase);
        foreach (var rule in rules)
        {
            if (!rule.Active
                || KnownGames.NormalizeProcessName(rule.ProcessName) is not { } name
                || string.IsNullOrWhiteSpace(rule.GameKey))
            {
                continue;
            }
            var key = rule.GameKey.Trim();
            processToKey[name] = key;
            revisions[key] = Math.Max(revisions.GetValueOrDefault(key), rule.Revision);
        }
        var activeKeys = processToKey.Values.ToHashSet(StringComparer.OrdinalIgnoreCase);
        lock (_gate)
        {
            var generations = new Dictionary<string, long>(_generations, StringComparer.OrdinalIgnoreCase);
            var activeRevisions = new Dictionary<string, ulong>(StringComparer.OrdinalIgnoreCase);
            var affectedKeys = new HashSet<string>(_customKeys, StringComparer.OrdinalIgnoreCase);
            affectedKeys.UnionWith(activeKeys);
            foreach (var key in affectedKeys)
            {
                if (!activeKeys.Contains(key))
                {
                    continue;
                }
                var mappingChanged = !ProcessesForKey(_customProcessToKey, key)
                    .SetEquals(ProcessesForKey(processToKey, key));
                var wasActive = _customKeys.Contains(key);
                var previousToken = generations.GetValueOrDefault(key);
                var previousRevision = _activeRevisions.GetValueOrDefault(key);
                var revision = revisions[key];
                long token;
                if (revision > 0)
                {
                    var revisionToken = RevisionToken(revision);
                    token = mappingChanged || !wasActive || revision != previousRevision
                        ? revisionToken == previousToken ? previousToken + 1 : revisionToken
                        : previousToken;
                }
                else
                {
                    token = mappingChanged || !wasActive ? previousToken + 1 : previousToken;
                }
                generations[key] = token;
                activeRevisions[key] = revision;
            }
            _customProcessToKey = processToKey;
            _customKeys = activeKeys;
            _generations = generations;
            _activeRevisions = activeRevisions;
        }
    }

    public string? GameKeyForProcess(string? processName) =>
        TryResolveProcess(processName, out var key, out _) ? key : null;

    public bool TryResolveProcess(string? processName, out string gameKey, out long activationToken)
    {
        gameKey = "";
        activationToken = 0;
        if (KnownGames.NormalizeProcessName(processName) is not { } name)
        {
            return false;
        }
        if (KnownGames.GameKeyForProcess(name) is { } known)
        {
            gameKey = known;
            return true;
        }
        lock (_gate)
        {
            if (!_customProcessToKey.TryGetValue(name, out var key))
            {
                return false;
            }
            gameKey = key;
            activationToken = _generations.GetValueOrDefault(key);
            return true;
        }
    }

    public bool IsKnown(string? gameKey)
    {
        if (KnownGames.IsKnown(gameKey))
        {
            return true;
        }
        if (gameKey is null)
        {
            return false;
        }
        lock (_gate)
        {
            return _customKeys.Contains(gameKey);
        }
    }

    // 0 зарезервировано за встроенными играми; version revision не должен давать токен 0.
    private static long RevisionToken(ulong revision) =>
        unchecked((long)revision) == 0 ? 1 : unchecked((long)revision);

    private static HashSet<string> ProcessesForKey(
        IReadOnlyDictionary<string, string> processToKey, string key) =>
        processToKey
            .Where(item => StringComparer.OrdinalIgnoreCase.Equals(item.Value, key))
            .Select(item => item.Key)
            .ToHashSet(StringComparer.OrdinalIgnoreCase);
}
