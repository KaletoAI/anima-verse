using System;
using System.Collections.Generic;

namespace AnimaNative.Sky;

/// <summary>
/// The look at a point between zones. <see cref="Spec"/> null = today's look, the code path without a block. While
/// <see cref="Base"/> is set, the stage is <see cref="StageLight.Compose(StageBase, AnimaNative.Scene.AmbienceState)"/> of it and
/// <see cref="Spec"/> gives only what is not light: fog, bloom, tone, glow and zeniths. Its hour, daylight cap, horizons
/// and ambient lights are mixed too but nobody may light a stage with them: the sky at a mixed hour is a sky none of the
/// sources shows.
/// </summary>
/// <param name="Spec">The block to draw: a source's own object while it is alone, else the mixed values.</param>
/// <param name="VisualHour">The hour drawn; null with today's look (the clock's). In a mix only the sun's direction follows it, and it is nearest
/// to the source with the strongest sun.</param>
/// <param name="Stars">0…1, the stars' visibility (the spec's own flag only says whether any source has them).</param>
/// <param name="Moon">0…1, the moon's visibility.</param>
/// <param name="FogOffsetShare">0…1, the share of the sources whose fog counts from the look point; today's look counts from the camera.</param>
/// <param name="LightBudget">The lamp budget, null = none of the sources sets one.</param>
/// <param name="PoolShare">0…1, the share of the sources that set a budget: how strong the light pools on the ground are.</param>
/// <param name="Base">The mixed light; null while one source is alone (its block or today's code computes it).</param>
public sealed record AtmosphereMix(AtmosphereSpec? Spec, double? VisualHour, double Stars, double Moon, double FogOffsetShare,
                                   int? LightBudget, double PoolShare, StageBase? Base);

/// <summary>
/// Mixes the atmospheres of a point by share (spec "Atmosphären-Zonen" section 4): numbers and linear colours linearly, a
/// feature that is off as strength 0, a derived colour after its derivation, the tone mapper by the larger share. One source
/// alone is handed on untouched, so nothing drifts there.
///
/// The light of every source is finished at that source's OWN visible hour and then mixed: walking from noon into a night
/// zone fades one into the other instead of running through an evening within a few metres. Only the sun's direction turns
/// with a mixed hour, on the shorter way round the clock. In it a source weighs share × the strength of its own sun: the
/// shadows stay where the strong sun puts them and fade, and the turn happens where the light has become dim. The
/// moonlight (0.25) counts too. Without it the direction would hold until the night has share 1 and then jump.
///
/// For that it keeps the hours UNWRAPPED (they may lie outside 0…24) while more than one source is shown: the direction in which two
/// hours meet is chosen when a transition is entered and holds until it is left, or a clock running past the point where
/// the other way becomes the shorter one would swing the sun through half a day.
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
    private readonly List<StageBase> _lights = new();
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
            mix = _sources.Count == 1 ? Alone(_sources[0], hour) : new AtmosphereMix(null, null, 1, 1, 0, null, 0, null);
        }
        (_last, _lastShares, _lastWorld, _lastBudget, _clock) = (mix, shares, world, worldBudget, hour);
        return mix;
    }

    private static AtmosphereMix Alone(Source s, double hour)
        => new(s.Today ? null : s.Spec, s.Today ? null : s.Spec.VisualHourAt(hour), s.Spec.Stars ? 1 : 0, s.Spec.Moon ? 1 : 0, s.Today ? 0 : 1,
               s.Budget, s.Budget is null ? 0 : 1, null);

    private AtmosphereMix Mixed(double clock)
    {
        _lights.Clear();
        foreach (var s in _sources) _lights.Add(StageLight.BaseOf(s.Spec, clock));
        double hour = Wrap(MixHour(clock));
        double cap = 0, stars = 0, moon = 0, offset = 0, pool = 0;
        double dayI = 0, nightI = 0, start = 0, end = 0, density = 0, height = 0, thinning = 0, fogged = 0;
        double glow = 0, bloom = 0, threshold = 0, softness = 0, bloomed = 0;
        LinearRgb horizonDay = default, horizonNight = default, daySky = default, dayGround = default, nightSky = default, nightGround = default, glowSum = default;
        double sunI = 0, hemiI = 0, fillI = 0, night = 0;
        LinearRgb sun = default, sky = default, hemiSky = default, hemiGround = default, plainHemiSky = default, plainHemiGround = default;
        LinearRgb zenithDay = default, zenithNight = default, fog = default;
        bool anyStars = false, anyMoon = false, ownZenithDay = false, ownZenithNight = false, ownFog = false;
        int budget = 0;
        for (int i = 0; i < _sources.Count; i++)
        {
            var (_, w, s, today, own) = _sources[i];
            // The light: what adds up is colour × intensity, so a colour weighs share × intensity.
            var l = _lights[i];
            sunI += w * l.SunI;
            sun = Plus(sun, l.Sun, w * l.SunI);
            hemiI += w * l.HemiI;
            hemiSky = Plus(hemiSky, l.HemiSky, w * l.HemiI);
            hemiGround = Plus(hemiGround, l.HemiGround, w * l.HemiI);
            plainHemiSky = Plus(plainHemiSky, l.HemiSky, w);
            plainHemiGround = Plus(plainHemiGround, l.HemiGround, w);
            fillI += w * l.FillI;
            sky = Plus(sky, l.Sky, w);
            night += w * l.Night;
            // A colour a source leaves open is derived from its own sky, by the sky shader's factors.
            zenithDay = Plus(zenithDay, s.ZenithDay ?? new LinearRgb(l.Sky.R * 0.42, l.Sky.G * 0.60, l.Sky.B * 0.95), w);
            zenithNight = Plus(zenithNight, s.ZenithNight ?? new LinearRgb(l.Sky.R * 0.40, l.Sky.G * 0.45, l.Sky.B * 0.62), w);
            fog = Plus(fog, s.Fog.Color ?? l.Sky, w);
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

        // The hemisphere without any light keeps the plain mean of its colours; the sun never falls below 0.25.
        var light = new StageBase(Over(sun, sunI), sunI, hemiI, fillI, sky, (hour - 6) / 12 * Math.PI, night,
                                  hemiI > 0 ? Over(hemiSky, hemiI) : plainHemiSky, hemiI > 0 ? Over(hemiGround, hemiI) : plainHemiGround);
        var (mapper, exposure) = MixTone();
        var today0 = AtmosphereSpec.Today;
        var spec = new AtmosphereSpec(
            "mix", "mix", "fixed", hour, 0, 24, cap, horizonDay, horizonNight,
            // Open in every source = open in the mix: the shader derives it from the mixed sky.
            ownZenithDay ? zenithDay : null, ownZenithNight ? zenithNight : null, anyStars, anyMoon,
            glow > 0 ? Over(glowSum, glow) : null, glow,
            new AtmosphereHemi(daySky, dayGround, dayI), new AtmosphereHemi(nightSky, nightGround, nightI),
            new AtmosphereFog(ownFog ? fog : null, start, end, density, fogged > 0 ? height / fogged : null, fogged > 0 ? 1 / thinning : 1),
            bloomed > 0, bloom, bloomed > 0 ? threshold / bloomed : today0.BloomThreshold, bloomed > 0 ? softness / bloomed : today0.BloomSoftness,
            mapper, exposure);
        return new AtmosphereMix(spec, hour, stars, moon, offset, pool > 0 ? budget : null, pool, light);
    }

    /// <summary>The mixed hour of the sun's direction, unwrapped; every source's own unwrapped hour is kept for the next call.
    /// Weighed by share × sun; where all have the same sun (night everywhere) that is the share alone.</summary>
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
        double mixed = 0, sun = 0, byShare = 0;
        for (int i = 0; i < _sources.Count; i++)
        {
            var s = _sources[i];
            double w = s.Share * _lights[i].SunI;
            // A known source goes on from its own last hour, a joining one starts next to the hour shown.
            double near = shown;
            foreach (var (id, last) in _hours)
                if (id == s.Id) near = last;
            double hour = s.Spec.VisualHourAt(clock);
            hour += 24 * Math.Floor((near - hour) / 24 + 0.5);
            _nextHours.Add((s.Id, hour));
            mixed += w * hour;
            sun += w;
            byShare += s.Share * hour;
        }
        (_hours, _nextHours) = (_nextHours, _hours);
        return _shownHour = sun > 0 ? mixed / sun : byShare;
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
    private static LinearRgb Over(LinearRgb c, double w) => new(c.R / w, c.G / w, c.B / w);
}
