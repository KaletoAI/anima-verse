global using ShareSet = System.Collections.Generic.IReadOnlyList<(string Id, double Share, AnimaNative.Sky.AtmosphereZone? Zone)>;

using System;
using System.Collections.Generic;

namespace AnimaNative.Sky;

/// <summary>
/// The zone shares SHOWN over time. Walking follows the point as it is; a teleport, a doorway (the reference point
/// becomes the house's centre) and an edited zone list blend from the shown shares to the point's within
/// <see cref="DurationS"/>, linearly, with the target read live.
///
/// The shown set names its sources (<c>ShareSet</c>: id, share above 0, zone; id "" and zone null = the world), so a zone
/// that has left the payload fades out with the look it had. A set is never changed after it was handed out, and as long as
/// nothing changes <see cref="Update"/> returns the SAME object: a caller may compare references.
/// </summary>
public sealed class ZoneBlend
{
    /// <summary>A point that moves further than this between two calls has jumped.</summary>
    public const double JumpM = 30;
    public const double DurationS = 2;

    private readonly List<(string Id, double Share, AtmosphereZone? Zone)> _next = new();
    private AtmosphereZones? _zones;
    private ZoneShares _raw;
    private ShareSet? _from;
    private bool _started, _inside;
    private string? _place;
    private double _x, _z, _elapsed;

    /// <summary>The set last returned; before the first call the world alone.</summary>
    public ShareSet Shown { get; private set; } = new (string, double, AtmosphereZone?)[] { ("", 1, null) };

    /// <summary>A blend runs: the shown shares move although the point may stand still.</summary>
    public bool Blending => _from is not null;

    /// <summary>
    /// The shares to draw at (<paramref name="x"/>, <paramref name="z"/>). <paramref name="place"/> is the open location whose
    /// centre the point is while <paramref name="inside"/>. No zones (null) = the world, so the last zone can fade out too.
    /// </summary>
    public ShareSet Update(AtmosphereZones? zones, double x, double z, bool inside, string? place, double dt)
    {
        bool edited = zones?.Key != _zones?.Key;
        double dx = x - _x, dz = z - _z;
        if (_started && (edited || dx * dx + dz * dz > JumpM * JumpM || inside != _inside || place != _place))
        {
            // The blend starts with this frame, however long the frame took: a teleport often comes with a hitch.
            _from = edited ? Carried(Shown, zones) : Shown;
            _elapsed = 0;
        }
        else if (_from is not null) _elapsed += Math.Max(0, dt);

        bool moved = !_started || dx != 0 || dz != 0 || !ReferenceEquals(zones, _zones);
        (_started, _zones, _x, _z, _inside, _place) = (true, zones, x, z, inside, place);
        if (moved) _raw = zones?.SharesAt(x, z) ?? new ZoneShares(1, Array.Empty<(int, double)>());
        else if (_from is null) return Shown;

        double target = _from is null ? 1 : Math.Min(1, _elapsed / DurationS);
        if (target >= 1) _from = null;
        _next.Clear();
        Add("", _raw.World * target, null);
        for (int i = 0; i < _raw.Zones.Count; i++)
        {
            var (zone, share) = _raw.Zones[i];
            Add(zones!.Zones[zone].Id, share * target, zones.Zones[zone]);
        }
        for (int i = 0; i < (_from?.Count ?? 0); i++) Add(_from![i].Id, _from[i].Share * (1 - target), _from[i].Zone);
        // One source is the whole look; the sum of a blend may miss 1 by a rounding.
        if (_next.Count == 1) _next[0] = (_next[0].Id, 1, _next[0].Zone);
        if (!SameAsShown()) Shown = _next.ToArray();
        return Shown;
    }

    /// <summary>The next <see cref="Update"/> shows its point at once (shots, bench, checks); a running blend ends.</summary>
    public void Snap()
    {
        _from = null;
        _started = false;
    }

    private void Add(string id, double share, AtmosphereZone? zone)
    {
        if (share <= 0) return;
        for (int i = 0; i < _next.Count; i++)
        {
            if (_next[i].Id != id) continue;
            _next[i] = (id, _next[i].Share + share, _next[i].Zone);
            return;
        }
        _next.Add((id, share, zone));
    }

    private bool SameAsShown()
    {
        if (Shown.Count != _next.Count) return false;
        for (int i = 0; i < _next.Count; i++)
        {
            var (id, share, zone) = Shown[i];
            if (id != _next[i].Id || share != _next[i].Share || !ReferenceEquals(zone, _next[i].Zone)) return false;
        }
        return true;
    }

    /// <summary>The shares under a new list: a zone that is still there brings its new values, a vanished one keeps its last.</summary>
    private static ShareSet Carried(ShareSet shown, AtmosphereZones? zones)
    {
        var carried = new (string Id, double Share, AtmosphereZone? Zone)[shown.Count];
        for (int i = 0; i < carried.Length; i++)
        {
            carried[i] = shown[i];
            for (int k = 0; k < (zones?.Zones.Count ?? 0); k++)
                if (zones!.Zones[k].Id == carried[i].Id) carried[i].Zone = zones.Zones[k];
        }
        return carried;
    }
}
