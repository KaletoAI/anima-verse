using System;
using System.Collections.Generic;
using System.Text.Json;

namespace AnimaNative.Sync;

/// <summary>
/// The worldmap root field <c>client_features</c> (docs/schnittstellen-3d.md § A1.3): the client features an add-on
/// package switched on at the server, as a list of words. A missing field, a field that is no array and every entry
/// that is no non-empty string count as nothing, so an older server offers no feature.
/// </summary>
public static class ClientFeatures
{
    /// <summary>The section view window (key X).</summary>
    public const string SectionView = "section_view";

    /// <summary>Every feature word the map lists (ordinal, de-duplicated; empty without the field).</summary>
    public static IReadOnlySet<string> Of(JsonElement map)
    {
        var set = new HashSet<string>(StringComparer.Ordinal);
        if (map.ValueKind != JsonValueKind.Object
            || !map.TryGetProperty("client_features", out var list)
            || list.ValueKind != JsonValueKind.Array) return set;
        foreach (var entry in list.EnumerateArray())
            if (entry.ValueKind == JsonValueKind.String && entry.GetString() is { Length: > 0 } word) set.Add(word);
        return set;
    }

    /// <summary>Whether the map lists <paramref name="feature"/>.</summary>
    public static bool Has(JsonElement map, string feature) => Of(map).Contains(feature);
}
