using System;
using System.Collections.Generic;
using System.Text.Json;

namespace AnimaNative.Sky;

/// <summary>
/// One area of the world with an atmosphere of its own (contract § A17d): the outline in world metres, the width of the
/// transition outside it, the layer and the values. <see cref="Today"/> = the values are today's look, whose fog counts
/// from the camera. A <see cref="Weather"/> or <see cref="LightBudget"/> of null = the zone sets none.
/// </summary>
public sealed record AtmosphereZone(string Id, (double X, double Z)[] Polygon, double BlendM, int Priority, bool Today,
                                    AtmosphereSpec Look, WeatherSpec? Weather, int? LightBudget);

/// <summary>
/// The shares of one point: of the world and of every zone with a share above 0 (its index in the zone list), together 1.
/// Immutable, so a reader on another thread may keep it.
/// </summary>
public readonly struct ZoneShares
{
    private readonly (int Zone, double Share)[]? _zones;

    public ZoneShares(double world, (int Zone, double Share)[] zones)
    {
        World = world;
        _zones = zones;
    }

    public double World { get; }
    public IReadOnlyList<(int Zone, double Share)> Zones => _zones ?? Array.Empty<(int, double)>();
}

/// <summary>
/// The worldmap's <c>atmosphere_zones</c> (contract § A17d, server <c>app/core/atmosphere.py</c>). An unusable entry (no
/// object, fewer than three finite points, no atmosphere object) is skipped, the others stay.
/// </summary>
public sealed class AtmosphereZones
{
    private readonly AtmosphereZone[] _zones;
    private readonly (double MinX, double MinZ, double MaxX, double MaxZ)[] _bounds;

    /// <summary>The raw JSON of the list: an unchanged list on the next poll changes nothing.</summary>
    public string Key { get; }
    public IReadOnlyList<AtmosphereZone> Zones => _zones;

    private AtmosphereZones(string key, AtmosphereZone[] zones)
    {
        Key = key;
        _zones = zones;
        _bounds = Array.ConvertAll(zones, z => ZoneMath.Bounds(z.Polygon));
    }

    /// <summary><c>map.atmosphere_zones</c>: null when the key is missing, not a list or without a usable zone.</summary>
    public static AtmosphereZones? Of(JsonElement map)
    {
        if (map.ValueKind != JsonValueKind.Object || !map.TryGetProperty("atmosphere_zones", out var list) || list.ValueKind != JsonValueKind.Array)
            return null;
        var zones = new List<AtmosphereZone>();
        var ids = new HashSet<string>(StringComparer.Ordinal);
        int index = 0;
        foreach (var entry in list.EnumerateArray())
        {
            if (ZoneOf(entry, "#" + index++, ids) is { } zone) zones.Add(zone);
        }
        return zones.Count == 0 ? null : new AtmosphereZones(list.GetRawText(), zones.ToArray());
    }

    /// <summary>One entry; a missing or repeated id becomes <paramref name="place"/>, because everything kept over time
    /// (the blend, the hours, the rain) is kept by id.</summary>
    private static AtmosphereZone? ZoneOf(JsonElement e, string place, HashSet<string> ids)
    {
        if (e.ValueKind != JsonValueKind.Object || !e.TryGetProperty("atmosphere", out var block) || block.ValueKind != JsonValueKind.Object
            || !e.TryGetProperty("polygon", out var outline) || outline.ValueKind != JsonValueKind.Array)
            return null;
        var points = new List<(double X, double Z)>(outline.GetArrayLength());
        foreach (var p in outline.EnumerateArray())
            if (p.ValueKind == JsonValueKind.Array && p.GetArrayLength() >= 2 && Finite(p[0]) is { } x && Finite(p[1]) is { } z)
                points.Add((x, z));
        if (points.Count < 3) return null;
        string id = e.TryGetProperty("id", out var i) && i.ValueKind == JsonValueKind.String ? i.GetString()! : "";
        if (id.Length == 0 || !ids.Add(id)) ids.Add(id = place);
        return new AtmosphereZone(id, points.ToArray(), Math.Clamp(Number(e, "blend_m") ?? 80, 0, 300),
                                  (int)Math.Clamp(Number(e, "priority") ?? 0, -100, 100),
                                  e.TryGetProperty("today", out var today) && today.ValueKind == JsonValueKind.True,
                                  AtmosphereSpec.OfBlock(block), WeatherSpec.OfBlock(block),
                                  block.TryGetProperty("light_budget", out var b) && b.ValueKind == JsonValueKind.Number && b.TryGetInt32(out int n) ? n : null);
    }

    private static double? Number(JsonElement o, string name) => o.TryGetProperty(name, out var v) ? Finite(v) : null;
    private static double? Finite(JsonElement v)
        => v.ValueKind == JsonValueKind.Number && v.TryGetDouble(out double d) && double.IsFinite(d) ? d : null;

    /// <summary>The shares at a world point (§ A17d); safe on any thread.</summary>
    public ZoneShares SharesAt(double x, double z)
    {
        Span<double> weights = _zones.Length <= ZoneMath.StackZones ? stackalloc double[_zones.Length] : new double[_zones.Length];
        for (int i = 0; i < _zones.Length; i++) weights[i] = ZoneMath.Weight(x, z, _zones[i].Polygon, _zones[i].BlendM, _bounds[i]);
        return ZoneMath.Shares(_zones, weights);
    }

    /// <summary>The box zone <paramref name="i"/> reaches: its outline's box grown by <c>blend_m</c>.</summary>
    public (double MinX, double MinZ, double MaxX, double MaxZ) Reach(int i)
    {
        var b = _bounds[i];
        double m = _zones[i].BlendM;
        return (b.MinX - m, b.MinZ - m, b.MaxX + m, b.MaxZ + m);
    }
}

/// <summary>
/// Weight, layers and dominant zone (contract § A17d), the twin of <c>app/core/atmosphere_zones.py</c>;
/// <c>shared/test-vectors/atmosphere_zones.json</c> holds both to the same numbers.
/// </summary>
public static class ZoneMath
{
    /// <summary>Shares closer together than this are a tie.</summary>
    public const double ShareTie = 1e-9;
    /// <summary>Up to this many zones the weights live on the stack (the server sends at most 32).</summary>
    internal const int StackZones = 64;

    /// <summary>1 inside and on the edge, outside <c>1 − smoothstep(0, blend_m, distance)</c>; <c>blend_m</c> 0 is a hard edge.</summary>
    public static double Weight(double x, double z, (double X, double Z)[] polygon, double blendM)
        => Weight(x, z, polygon, blendM, Bounds(polygon));

    internal static double Weight(double x, double z, (double X, double Z)[] polygon, double blendM,
                                  (double MinX, double MinZ, double MaxX, double MaxZ) bounds)
    {
        // The outline is never nearer than its box: most zones end here. (An outline without points has an empty box.)
        double bx = Math.Max(0, Math.Max(bounds.MinX - x, x - bounds.MaxX)), bz = Math.Max(0, Math.Max(bounds.MinZ - z, z - bounds.MaxZ));
        if (bx * bx + bz * bz > blendM * blendM) return 0;
        double d = Distance(x, z, polygon);
        if (d <= 0) return 1;
        if (d >= blendM) return 0;
        double t = d / blendM;
        return 1 - t * t * (3 - 2 * t);
    }

    internal static (double MinX, double MinZ, double MaxX, double MaxZ) Bounds((double X, double Z)[] polygon)
    {
        double minX = double.PositiveInfinity, minZ = double.PositiveInfinity, maxX = double.NegativeInfinity, maxZ = double.NegativeInfinity;
        foreach (var (x, z) in polygon)
        {
            if (x < minX) minX = x;
            if (x > maxX) maxX = x;
            if (z < minZ) minZ = z;
            if (z > maxZ) maxZ = z;
        }
        return (minX, minZ, maxX, maxZ);
    }

    /// <summary>The distance to the outline, 0 inside (even-odd rule) and on the edge.</summary>
    private static double Distance(double x, double z, (double X, double Z)[] polygon)
    {
        bool inside = false;
        double best = double.PositiveInfinity;
        var (ax, az) = polygon[^1];
        foreach (var (bx, bz) in polygon)
        {
            double ex = bx - ax, ez = bz - az, px = x - ax, pz = z - az;
            if ((bz > z) != (az > z) && px < ex * pz / ez) inside = !inside;
            double length2 = ex * ex + ez * ez;
            double t = length2 > 0 ? Math.Clamp((px * ex + pz * ez) / length2, 0, 1) : 0;
            double dx = px - t * ex, dz = pz - t * ez, d2 = dx * dx + dz * dz;
            if (d2 < best) best = d2;
            (ax, az) = (bx, bz);
        }
        return inside ? 0 : Math.Sqrt(best);
    }

    /// <summary>The shares of a point among <paramref name="zones"/>.</summary>
    public static ZoneShares Shares(double x, double z, IReadOnlyList<AtmosphereZone> zones)
    {
        Span<double> weights = zones.Count <= StackZones ? stackalloc double[zones.Count] : new double[zones.Count];
        for (int i = 0; i < weights.Length; i++) weights[i] = Weight(x, z, zones[i].Polygon, zones[i].BlendM);
        return Shares(zones, weights);
    }

    /// <summary>
    /// Zones of one priority are a layer: it covers what lies below by its largest weight and divides that cover by
    /// weight. Layers stack by ascending priority over the world. <paramref name="weights"/> is used up.
    /// </summary>
    internal static ZoneShares Shares(IReadOnlyList<AtmosphereZone> zones, Span<double> weights)
    {
        double world = 1;
        int count = 0;
        // A layer nobody reaches covers nothing, so only the priorities of the zones with a weight are layers here.
        for (int below = int.MinValue; ;)
        {
            int layer = int.MaxValue;
            double cover = 0, total = 0;
            for (int i = 0; i < weights.Length; i++)
            {
                int p = zones[i].Priority;
                if (weights[i] <= 0 || p <= below || p > layer) continue;
                if (p < layer) (layer, cover, total) = (p, 0, 0);
                cover = Math.Max(cover, weights[i]);
                total += weights[i];
            }
            if (total <= 0) break;
            world *= 1 - cover;
            // The weights of the layers below hold their shares by now; this layer's turn into shares.
            count = 0;
            for (int i = 0; i < weights.Length; i++)
            {
                int p = zones[i].Priority;
                if (p < layer) weights[i] *= 1 - cover;
                else if (p == layer) weights[i] = cover * weights[i] / total;
                if (p <= layer && weights[i] > 0) count++;
            }
            below = layer;
        }
        if (count == 0) return new ZoneShares(world, Array.Empty<(int, double)>());
        var shares = new (int, double)[count];
        for (int i = 0, n = 0; i < weights.Length; i++)
            if (weights[i] > 0) shares[n++] = (i, weights[i]);
        return new ZoneShares(world, shares);
    }

    /// <summary>
    /// The zone (its index) with the largest share, null = the world. A tie goes to the higher priority, then to a zone
    /// before the world, then to the smaller id.
    /// </summary>
    public static int? Dominant(ZoneShares shares, IReadOnlyList<AtmosphereZone> zones)
    {
        double largest = shares.World;
        for (int i = 0; i < shares.Zones.Count; i++) largest = Math.Max(largest, shares.Zones[i].Share);
        int? best = null;
        for (int i = 0; i < shares.Zones.Count; i++)
        {
            var (zone, share) = shares.Zones[i];
            if (share < largest - ShareTie) continue;
            if (best is not { } b || zones[zone].Priority > zones[b].Priority
                || (zones[zone].Priority == zones[b].Priority && string.CompareOrdinal(zones[zone].Id, zones[b].Id) < 0))
                best = zone;
        }
        return best;
    }
}
