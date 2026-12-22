using System;
using System.Collections.Generic;

namespace AnimaNative.Sky;

/// <summary>
/// The look at a point between zones. <see cref="Spec"/> null = today's look, the code path without a block. A mixed
/// <see cref="Spec"/> carries the mixed hour as a fixed one, so whatever draws a block draws a mix.
/// </summary>
/// <param name="Spec">The block to draw: a source's own object while it is alone, else the mixed values.</param>
/// <param name="VisualHour">The hour drawn; null with today's look (the clock's).</param>
/// <param name="Stars">0…1, the stars' visibility (the spec's own flag only says whether any source has them).</param>
/// <param name="Moon">0…1, the moon's visibility.</param>
/// <param name="FogOffsetShare">0…1, the share of the sources whose fog counts from the look point; today's look counts from the camera.</param>
/// <param name="LightBudget">The lamp budget, null = none of the sources sets one.</param>
/// <param name="PoolShare">0…1, the share of the sources that set a budget: how strong the light pools on the ground are.</param>
public sealed record AtmosphereMix(AtmosphereSpec? Spec, double? VisualHour, double Stars, double Moon, double FogOffsetShare,
                                   int? LightBudget, double PoolShare);

/// <summary>
/// Mixes the atmospheres of a point by share (spec "Atmosphären-Zonen" section 4): numbers and linear colours linearly, a
/// feature that is off as strength 0, a derived colour after its derivation, the visible hour on the shorter way round the
/// clock, the tone mapper by the larger share. One source alone is handed on untouched, so nothing drifts there.
///
/// It keeps the hours UNWRAPPED (they may lie outside 0…24) while more than one source is shown: the direction in which two
/// hours meet is chosen when a transition is entered and holds until it is left, or a clock running past the point where
/// the other way becomes the shorter one would swing the light through half a day.
/// </summary>
public sealed class AtmosphereMixer
{
    /// <summary>A clock that moved further than this between two calls was set: the hours start afresh.</summary>
    public const double ClockJumpH = 2;
    /// <summary>What a source without a budget draws (today's six nearest lamps).</summary>
    public const int UnsetBudget = 6;
    private const double MidGrey = 0.18, MinExposure = 0.25, MaxExposure = 4;

    /// <summary>The tone mappers in the order that decides a tie.</summary>
    private static readonly string[] Mappers = { "linear", "filmic", "aces", "agx" };

    private readonly record struct Source(string Id, double Share, AtmosphereSpec Spec, bool Today, int? Budget);

    private readonly List<Source> _sources = new();
    private List<(string Id, double Hour)> _hours = new(), _nextHours = new();
    private double _shownHour, _clock;

    private AtmosphereMix? _last;
    private ShareSet? _lastShares;
    private AtmosphereSpec? _lastWorld;
    private int? _lastBudget;

    /// <summary>Forgets the hours: the next mix chooses its direction afresh.</summary>
    public void Reset()
    {
        _hours.Clear();
        _last = null;
    }

    /// <summary>
    /// The look for a set of shares (<see cref="ZoneBlend"/>), the world's own block (null = today's look) and light budget,
    /// and the clock's hour. The same inputs as in the last call give the same object back.
    /// </summary>
    public AtmosphereMix Mix(ShareSet shares, AtmosphereSpec? world, int? worldBudget, double hour)
    {
        if (_last is { } last && ReferenceEquals(shares, _lastShares) && ReferenceEquals(world, _lastWorld) && worldBudget == _lastBudget && hour == _clock)
            return last;
        _sources.Clear();
        for (int i = 0; i < shares.Count; i++)
        {
            var (id, share, zone) = shares[i];
            if (share <= 0) continue;
            _sources.Add(zone is null ? new Source(id, share, world ?? AtmosphereSpec.Today, world is null, worldBudget)
                                      : new Source(id, share, zone.Today ? AtmosphereSpec.Today : zone.Look, zone.Today, zone.LightBudget));
        }
        AtmosphereMix mix;
        if (_sources.Count > 1) mix = Mixed(hour);
        else
        {
            _hours.Clear();
            mix = _sources.Count == 1 ? Alone(_sources[0], hour) : new AtmosphereMix(null, null, 1, 1, 0, null, 0);
        }
        (_last, _lastShares, _lastWorld, _lastBudget, _clock) = (mix, shares, world, worldBudget, hour);
        return mix;
    }

    private static AtmosphereMix Alone(Source s, double hour)
        => new(s.Today ? null : s.Spec, s.Today ? null : s.Spec.VisualHourAt(hour), s.Spec.Stars ? 1 : 0, s.Spec.Moon ? 1 : 0, s.Today ? 0 : 1,
               s.Budget, s.Budget is null ? 0 : 1);

    private AtmosphereMix Mixed(double clock)
    {
        double hour = Wrap(MixHour(clock));
        double cap = 0, stars = 0, moon = 0, offset = 0, pool = 0;
        double dayI = 0, nightI = 0, start = 0, end = 0, density = 0, height = 0, thinning = 0, fogged = 0;
        double glow = 0, bloom = 0, threshold = 0, softness = 0, bloomed = 0;
        LinearRgb horizonDay = default, horizonNight = default, daySky = default, dayGround = default, nightSky = default, nightGround = default, glowSum = default;
        bool anyStars = false, anyMoon = false, ownZenithDay = false, ownZenithNight = false, ownFog = false;
        int budget = 0;
        foreach (var (_, w, s, today, own) in _sources)
        {
            cap += w * s.DaylightMax;
            if (s.Stars) (stars, anyStars) = (stars + w, true);
            if (s.Moon) (moon, anyMoon) = (moon + w, true);
            if (!today) offset += w;
            if (own is not null) pool += w;
            budget = Math.Max(budget, own ?? UnsetBudget);
            horizonDay = Plus(horizonDay, s.HorizonDay, w);
            horizonNight = Plus(horizonNight, s.HorizonNight, w);
            daySky = Plus(daySky, s.AmbientDay.Sky, w);
            dayGround = Plus(dayGround, s.AmbientDay.Ground, w);
            dayI += w * s.AmbientDay.Intensity;
            nightSky = Plus(nightSky, s.AmbientNight.Sky, w);
            nightGround = Plus(nightGround, s.AmbientNight.Ground, w);
            nightI += w * s.AmbientNight.Intensity;
            ownZenithDay |= s.ZenithDay is not null;
            ownZenithNight |= s.ZenithNight is not null;
            ownFog |= s.Fog.Color is not null;
            start += w * s.Fog.StartM;
            end += w * s.Fog.EndM;
            density += w * s.Fog.Density;
            // Off is strength 0: a glow or bloom of intensity 0, a ground fog that thins out over an endless height. Colour,
            // height and threshold come from the sides that have one.
            if (s.Fog.HeightM is { } h)
            {
                fogged += w;
                height += w * h;
                thinning += w / s.Fog.FalloffM;
            }
            if (s.GlowColor is { } g)
            {
                glow += w * s.GlowStrength;
                glowSum = Plus(glowSum, g, w * s.GlowStrength);
            }
            if (s.Bloom)
            {
                bloomed += w;
                bloom += w * s.BloomIntensity;
                threshold += w * s.BloomThreshold;
                softness += w * s.BloomSoftness;
            }
        }

        // A colour a source leaves open is derived from the horizon that is DRAWN, the mixed one, by the sky shader's
        // factors; while all leave it open it stays open.
        LinearRgb? zenithDay = null, zenithNight = null, fog = null;
        if (ownZenithDay || ownZenithNight || ownFog)
        {
            var horizon = SkyLight.GameHourLights(hour, cap, horizonDay, horizonNight).Sky;
            var dayOf = new LinearRgb(horizon.R * 0.42, horizon.G * 0.60, horizon.B * 0.95);
            var nightOf = new LinearRgb(horizon.R * 0.40, horizon.G * 0.45, horizon.B * 0.62);
            LinearRgb zd = default, zn = default, f = default;
            foreach (var (_, w, s, _, _) in _sources)
            {
                zd = Plus(zd, s.ZenithDay ?? dayOf, w);
                zn = Plus(zn, s.ZenithNight ?? nightOf, w);
                f = Plus(f, s.Fog.Color ?? horizon, w);
            }
            if (ownZenithDay) zenithDay = zd;
            if (ownZenithNight) zenithNight = zn;
            if (ownFog) fog = f;
        }

        var (mapper, exposure) = MixTone();
        var today0 = AtmosphereSpec.Today;
        var spec = new AtmosphereSpec(
            "mix", "mix", "fixed", hour, 0, 24, cap, horizonDay, horizonNight, zenithDay, zenithNight, anyStars, anyMoon,
            glow > 0 ? new LinearRgb(glowSum.R / glow, glowSum.G / glow, glowSum.B / glow) : null, glow,
            new AtmosphereHemi(daySky, dayGround, dayI), new AtmosphereHemi(nightSky, nightGround, nightI),
            new AtmosphereFog(fog, start, end, density, fogged > 0 ? height / fogged : null, fogged > 0 ? 1 / thinning : 1),
            bloomed > 0, bloom, bloomed > 0 ? threshold / bloomed : today0.BloomThreshold, bloomed > 0 ? softness / bloomed : today0.BloomSoftness,
            mapper, exposure);
        return new AtmosphereMix(spec, hour, stars, moon, offset, pool > 0 ? budget : null, pool);
    }

    /// <summary>The mixed hour, unwrapped; every source's own unwrapped hour is kept for the next call.</summary>
    private double MixHour(double clock)
    {
        bool afresh = _hours.Count == 0 || Math.Abs(Math.IEEERemainder(clock - _clock, 24)) > ClockJumpH;
        double shown = _shownHour;
        if (afresh)
        {
            _hours.Clear();
            double largest = 0;
            foreach (var s in _sources)
                if (s.Share > largest) (largest, shown) = (s.Share, s.Spec.VisualHourAt(clock));
        }
        _nextHours.Clear();
        double mixed = 0;
        foreach (var s in _sources)
        {
            // A known source goes on from its own last hour, a joining one starts next to the hour shown.
            double near = shown;
            foreach (var (id, last) in _hours)
                if (id == s.Id) near = last;
            double hour = s.Spec.VisualHourAt(clock);
            hour += 24 * Math.Floor((near - hour) / 24 + 0.5);
            _nextHours.Add((s.Id, hour));
            mixed += s.Share * hour;
        }
        (_hours, _nextHours) = (_nextHours, _hours);
        return _shownHour = mixed;
    }

    private static double Wrap(double hour)
    {
        double h = hour - 24 * Math.Floor(hour / 24);
        return h >= 24 ? 0 : h;
    }

    /// <summary>
    /// Godot cannot mix two tone mappers: the one with the larger share draws, exposed so that mid grey looks like the mix
    /// of what all sources show for it. At the switch both mappers agree on mid grey (the rest of the step is accepted).
    /// </summary>
    private (string Mapper, double Exposure) MixTone()
    {
        Span<double> sums = stackalloc double[Mappers.Length];
        sums.Clear();
        double grey = 0;
        foreach (var s in _sources)
        {
            sums[Math.Max(0, Array.IndexOf(Mappers, s.Spec.Tonemap))] += s.Share;
            grey += s.Share * ToneCurve.Grey(s.Spec.Tonemap, MidGrey * s.Spec.Exposure);
        }
        int winner = 0;
        for (int i = 1; i < sums.Length; i++)
            if (sums[i] > sums[winner] + ZoneMath.ShareTie) winner = i;
        return (Mappers[winner], Math.Clamp(ToneCurve.InverseGrey(Mappers[winner], grey) / MidGrey, MinExposure, MaxExposure));
    }

    private static LinearRgb Plus(LinearRgb sum, LinearRgb c, double w) => new(sum.R + c.R * w, sum.G + c.G * w, sum.B + c.B * w);
}
