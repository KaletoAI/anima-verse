using System;
using System.Collections.Generic;

namespace AnimaNative.Sky;

/// <summary>
/// Rain and wetness by place (contract § A17d): the world and every zone are a source with a 10 s ramp of its own
/// (<see cref="WeatherRamp"/>), a place mixes them by share. So a changed <c>weather.now</c> fades and walking never does.
/// A source without weather is dry, also in a rainy world.
///
/// The world's ramp starts dry, as it always did; a zone that is new has its weather at once. A zone that left the payload
/// is kept for the shares still shown (<see cref="At"/>) until <see cref="Forget"/>; <see cref="AtPoint"/> reads the payload's
/// zones only.
/// </summary>
public sealed class ZoneWeather
{
    private sealed class Source
    {
        public readonly WeatherRamp Rain = new(), Wet = new();
        public bool Gone;
        /// <summary>It was drawn apart from the world when the last payload came.</summary>
        public bool WasApart;

        public void Aim(WeatherSpec? spec, double t)
        {
            Rain.Retarget(t, spec?.NowRain ?? 0);
            Wet.Retarget(t, spec?.NowWetness ?? 0);
        }
        public void Snap()
        {
            Rain.Snap(Rain.Target);
            Wet.Snap(Wet.Target);
        }
        public bool Moving(double t) => Rain.MovingAt(t) || Wet.MovingAt(t);
        public (double Rain, double Wetness) Value(double t) => (Rain.At(t), Wet.At(t));
    }

    private readonly Source _world = new();
    private readonly Dictionary<string, Source> _sources = new(StringComparer.Ordinal);
    private WeatherSpec? _worldSpec;
    private AtmosphereZones? _zones;

    /// <summary>The weather of a poll: a changed target starts that source's ramp, all others go on.</summary>
    public void Take(WeatherSpec? world, AtmosphereZones? zones, double t)
    {
        foreach (var s in _sources.Values) (s.WasApart, s.Gone) = (IsApart(s, t), true);
        (_worldSpec, _zones) = (world, zones);
        _world.Aim(world, t);
        for (int i = 0; i < (zones?.Zones.Count ?? 0); i++)
        {
            var zone = zones!.Zones[i];
            if (_sources.TryGetValue(zone.Id, out var s)) s.Aim(zone.Weather, t);
            else
            {
                _sources[zone.Id] = s = new Source();
                s.Aim(zone.Weather, t);
                s.Snap();
            }
            s.Gone = false;
        }
    }

    /// <summary>Every ramp at its target (shots, bench, checks).</summary>
    public void Snap()
    {
        _world.Snap();
        foreach (var s in _sources.Values) s.Snap();
    }

    /// <summary>Drops the removed zones that <paramref name="shown"/> no longer has a share of.</summary>
    public void Forget(ShareSet shown)
    {
        List<string>? gone = null;
        foreach (var (id, s) in _sources)
            if (s.Gone && !Has(shown, id)) (gone ??= new()).Add(id);
        if (gone is null) return;
        foreach (var id in gone) _sources.Remove(id);
    }

    private static bool Has(ShareSet shown, string id)
    {
        for (int i = 0; i < shown.Count; i++)
            if (shown[i].Zone is not null && shown[i].Id == id) return true;
        return false;
    }

    /// <summary>The world's own values, outside every zone.</summary>
    public (double Rain, double Wetness) World(double t) => _world.Value(t);

    /// <summary>One source's values: a zone's, or (null) the world's.</summary>
    internal (double Rain, double Wetness) Of(AtmosphereZone? zone, double t)
        => zone is null ? _world.Value(t)
         : _sources.TryGetValue(zone.Id, out var s) ? s.Value(t)
         : (zone.Weather?.NowRain ?? 0, zone.Weather?.NowWetness ?? 0);

    /// <summary>The values at the shares shown (<see cref="ZoneBlend"/>).</summary>
    public (double Rain, double Wetness) At(ShareSet shares, double t)
    {
        double rain = 0, wet = 0;
        for (int i = 0; i < shares.Count; i++)
        {
            var v = Of(shares[i].Zone, t);
            rain += shares[i].Share * v.Rain;
            wet += shares[i].Share * v.Wetness;
        }
        return (rain, wet);
    }

    /// <summary>The values at a world point under the payload's zones.</summary>
    public (double Rain, double Wetness) AtPoint(double x, double z, double t) => At(SharesAt(x, z), t);

    /// <summary>The payload's zones: <see cref="SharesAt"/> holds until this is another list.</summary>
    public AtmosphereZones? Zones => _zones;

    /// <summary>The shares of a world point under the payload's zones. Something that stands still searches once and asks
    /// <see cref="At(ZoneShares, double)"/> while a ramp runs.</summary>
    public ZoneShares SharesAt(double x, double z) => _zones?.SharesAt(x, z) ?? new ZoneShares(1, Array.Empty<(int, double)>());

    /// <summary>The values at a point's shares (<see cref="SharesAt"/> of the same <see cref="Zones"/>).</summary>
    public (double Rain, double Wetness) At(ZoneShares shares, double t)
    {
        var world = _world.Value(t);
        double rain = shares.World * world.Rain, wet = shares.World * world.Wetness;
        for (int i = 0; i < shares.Zones.Count; i++)
        {
            var (zone, share) = shares.Zones[i];
            var v = Of(_zones!.Zones[zone], t);
            rain += share * v.Rain;
            wet += share * v.Wetness;
        }
        return (rain, wet);
    }

    /// <summary>
    /// The wind at the shares shown: strength 0…1 as a vector toward where it blows, so opposite winds cancel instead of
    /// turning. A source without weather brings <paramref name="calm"/> toward 0° (−Z).
    /// </summary>
    public (double X, double Z) WindAt(ShareSet shares, double calm = 0)
    {
        double x = 0, z = 0;
        for (int i = 0; i < shares.Count; i++)
        {
            var spec = shares[i].Zone is { } zone ? zone.Weather : _worldSpec;
            double r = (spec?.WindDeg ?? 0) * Math.PI / 180, strength = (spec?.Wind ?? calm) * shares[i].Share;
            x += Math.Sin(r) * strength;
            z -= Math.Cos(r) * strength;
        }
        return (x, z);
    }

    /// <summary>It rains or is wet somewhere.</summary>
    public bool Any(double t)
    {
        if (_world.Value(t) is not (0, 0)) return true;
        foreach (var s in _sources.Values)
            if (s.Value(t) is not (0, 0)) return true;
        return false;
    }

    /// <summary>It rains somewhere.</summary>
    public bool AnyRain(double t)
    {
        if (_world.Rain.At(t) > 0) return true;
        foreach (var s in _sources.Values)
            if (s.Rain.At(t) > 0) return true;
        return false;
    }

    public bool Ramping(double t)
    {
        if (_world.Moving(t)) return true;
        foreach (var s in _sources.Values)
            if (s.Moving(t)) return true;
        return false;
    }

    /// <summary>
    /// The payload's zones (their indices) the ground has to draw apart from the world: another <c>now</c>, or a ramp still
    /// on its way to the same one. Empty = the world's two values are enough.
    /// </summary>
    public IReadOnlyList<int> Apart(double t)
    {
        var apart = new List<int>();
        for (int i = 0; i < (_zones?.Zones.Count ?? 0); i++)
            if (_sources.TryGetValue(_zones!.Zones[i].Id, out var s) && IsApart(s, t)) apart.Add(i);
        return apart;
    }

    /// <summary>Whether <see cref="Apart"/> has any (asked every frame).</summary>
    public bool AnyApart(double t)
    {
        foreach (var s in _sources.Values)
            if (!s.Gone && IsApart(s, t)) return true;
        return false;
    }

    private bool IsApart(Source s, double t)
        => s.Rain.Target != _world.Rain.Target || s.Wet.Target != _world.Wet.Target || (s.WasApart && (s.Moving(t) || _world.Moving(t)));
}
