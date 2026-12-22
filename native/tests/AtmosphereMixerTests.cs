using System;
using System.Collections.Generic;
using System.Linq;
using System.Text.Json;
using AnimaNative.Scene;
using AnimaNative.Sky;
using Xunit;
using ShareSet = System.Collections.Generic.IReadOnlyList<(string Id, double Share, AnimaNative.Sky.AtmosphereZone? Zone)>;

namespace AnimaNative.Tests;

/// <summary>
/// The atmosphere of a point between zones (<see cref="AtmosphereMixer"/>, spec section 4). Every expected number is
/// derived by hand in the comment beside it.
/// </summary>
public class AtmosphereMixerTests
{
    private static readonly AtmosphereSpec Base = AtmosphereSpec.Today;
    private static AtmosphereSpec Fixed(double hour) => Base with { VisualMode = "fixed", Hour = hour };

    private static AtmosphereZone Zone(string id, AtmosphereSpec look, int? budget = null, bool today = false)
        => new(id, new[] { (0.0, 0.0), (1.0, 0.0), (1.0, 1.0) }, 80, 0, today, look, null, budget);
    private static (string, double, AtmosphereZone?) World(double share) => ("", share, null);
    private static (string, double, AtmosphereZone?) Of(double share, AtmosphereZone zone) => (zone.Id, share, zone);
    private static ShareSet Set(params (string, double, AtmosphereZone?)[] s) => s;

    private static void Near(LinearRgb want, LinearRgb? got)
    {
        Assert.NotNull(got);
        Assert.Equal(want.R, got.Value.R, 12);
        Assert.Equal(want.G, got.Value.G, 12);
        Assert.Equal(want.B, got.Value.B, 12);
    }

    // ---- one source ----

    [Fact]
    public void OneSourceIsItsOwnBlock()
    {
        var mixer = new AtmosphereMixer();
        var look = Fixed(23) with { Stars = false };
        var zone = mixer.Mix(Set(Of(1, Zone("a", look, 16))), null, null, 12);
        Assert.Same(look, zone.Spec);
        Assert.Equal((23.0, 0.0, 1.0, 1.0, 16, 1.0),
                     (zone.VisualHour, zone.Stars, zone.Moon, zone.FogOffsetShare, zone.LightBudget, zone.PoolShare));
        var world = mixer.Mix(Set(World(1)), look, 8, 12);
        Assert.Same(look, world.Spec);
        // Alone, the stage computes the block itself.
        Assert.Null(zone.Base);
        Assert.Null(world.Base);
        Assert.Equal((8, 1.0), (world.LightBudget, world.PoolShare));
    }

    [Fact]
    public void TodaysLookAloneIsNoBlock()
    {
        var none = new AtmosphereMix(null, null, 1, 1, 0, null, 0, null);
        Assert.Equal(none, new AtmosphereMixer().Mix(Set(World(1)), null, null, 12));
        Assert.Equal(none, new AtmosphereMixer().Mix(Set(Of(1, Zone("t", Base, today: true))), Fixed(23), 16, 12));
    }

    [Fact]
    public void TheSameInputsGiveTheSameObject()
    {
        var mixer = new AtmosphereMixer();
        var set = Set(World(0.5), Of(0.5, Zone("a", Fixed(23))));
        Assert.Same(mixer.Mix(set, null, null, 10), mixer.Mix(set, null, null, 10));
    }

    // ---- plain numbers ----

    [Fact]
    public void NumbersAndColoursAreLinear()
    {
        var a = Fixed(0) with
        {
            DaylightMax = 0.2, HorizonDay = new(0.4, 0, 0), HorizonNight = new(0, 0.8, 0),
            AmbientDay = new(new(1, 0, 0), new(0, 1, 0), 2), AmbientNight = new(new(0, 0, 1), new(0, 0, 0), 1),
            Fog = new(null, 20, 120, 0.6, null, 1), Stars = false, Moon = false,
        };
        var b = Fixed(0) with
        {
            DaylightMax = 1, HorizonDay = new(0, 0.4, 0), HorizonNight = new(0.4, 0, 0),
            AmbientDay = new(new(0, 0, 1), new(0, 0, 0), 4), AmbientNight = new(new(0, 1, 0), new(0, 0, 1), 0),
            Fog = new(null, 220, 520, 1, null, 1),
        };
        // ¼ a + ¾ b throughout.
        var mix = new AtmosphereMixer().Mix(Set(Of(0.25, Zone("a", a)), Of(0.75, Zone("b", b))), null, null, 12);
        var s = mix.Spec!;
        Assert.Equal(0.8, s.DaylightMax, 12);                         // 0.05 + 0.75
        Near(new(0.1, 0.3, 0), s.HorizonDay);
        Near(new(0.3, 0.2, 0), s.HorizonNight);
        Near(new(0.25, 0, 0.75), s.AmbientDay.Sky);
        Near(new(0, 0.25, 0), s.AmbientDay.Ground);
        Near(new(0, 0.75, 0.25), s.AmbientNight.Sky);
        Near(new(0, 0, 0.75), s.AmbientNight.Ground);
        Assert.Equal(3.5, s.AmbientDay.Intensity, 12);                // 0.5 + 3
        Assert.Equal(0.25, s.AmbientNight.Intensity, 12);
        Assert.Equal(170, s.Fog.StartM, 9);                           // 5 + 165
        Assert.Equal(420, s.Fog.EndM, 9);                             // 30 + 390
        Assert.Equal(0.9, s.Fog.Density, 12);                         // 0.15 + 0.75
        Assert.Equal(0.75, mix.Stars, 12);
        Assert.Equal(0.75, mix.Moon, 12);
        // The rest of the client reads the mixed hour like a fixed one.
        Assert.Equal("fixed", s.VisualMode);
        Assert.Equal(mix.VisualHour, s.VisualHourAt(12));
    }

    [Fact]
    public void ADerivedColourComesFromItsOwnSourcesSky()
    {
        // Midnight, day 0: each source's finished sky is its own night horizon.
        var a = Fixed(0) with { HorizonNight = new(0.2, 0.4, 0.6) };
        var b = Fixed(0) with { HorizonNight = new(0.6, 0.4, 0.2), ZenithNight = new(0, 0.1, 0.2), Fog = Base.Fog with { Color = new(0, 0.2, 0.8) } };
        var s = new AtmosphereMixer().Mix(Set(Of(0.5, Zone("a", a)), Of(0.5, Zone("b", b))), null, null, 12).Spec!;
        // a's zenith = (0.2, 0.4, 0.6) × (0.40, 0.45, 0.62) = (0.08, 0.18, 0.372); half of it + half of b's.
        Near(new(0.04, 0.14, 0.286), s.ZenithNight);
        // a's fog = its sky (0.2, 0.4, 0.6); half of it + half of b's.
        Near(new(0.1, 0.3, 0.7), s.Fog.Color);
        // Nobody names a day zenith: it stays derived.
        Assert.Null(s.ZenithDay);
        var both = new AtmosphereMixer().Mix(Set(Of(0.5, Zone("a", a)), Of(0.5, Zone("c", a with { DaylightMax = 0.5 }))), null, null, 12).Spec!;
        Assert.Null(both.ZenithNight);
        Assert.Null(both.Fog.Color);
        // By day × (0.42, 0.60, 0.95). Noon under cap 1: the sky is the day horizon, here (0.5, 0.5, 0.5).
        var c = Fixed(12) with { HorizonDay = new(0.5, 0.5, 0.5) };
        var day = new AtmosphereMixer().Mix(Set(Of(0.5, Zone("a", c)), Of(0.5, Zone("b", c with { ZenithDay = new(0, 0, 0) }))), null, null, 12).Spec!;
        Near(new(0.105, 0.15, 0.2375), day.ZenithDay); // ½ · 0.5 · factor
    }

    // ---- the light: every source's own, then mixed ----

    [Fact]
    public void HalfDayHalfNight()
    {
        var noon = Fixed(12) with
        {
            HorizonDay = new(0.5, 0.5, 0.5), AmbientDay = new(new(1, 0, 0), new(0, 1, 0), 1.5), AmbientNight = new(new(9, 9, 9), new(9, 9, 9), 4),
        };
        var midnight = Fixed(0) with
        {
            HorizonNight = new(0.1, 0.2, 0.3), AmbientNight = new(new(0, 0, 1), new(0, 0, 0), 0.5), AmbientDay = new(new(9, 9, 9), new(9, 9, 9), 4),
        };
        var mix = new AtmosphereMixer().Mix(Set(Of(0.5, Zone("a", noon)), Of(0.5, Zone("b", midnight))), null, null, 12);
        var l = mix.Base!.Value;
        // Noon: day 1, sun 0.25 + 2 = 2.25, fill 0.15 + 0.4 = 0.55, night 0. Midnight: day 0, sun 0.25, fill 0.15, night 1.
        Assert.Equal(1.25, l.SunI, 12);
        Assert.Equal(0.35, l.FillI, 12);
        Assert.Equal(0.5, l.Night, 12);
        Near(new(0.3, 0.35, 0.4), l.Sky);
        // Light adds up as colour × intensity: 2.25 of the noon sun to 0.25 of the moon is 0.9 to 0.1.
        LinearRgb sun = LinearRgb.FromSrgbHex(0xfff2d8), moon = LinearRgb.FromSrgbHex(0x9fb4e0);
        Near(new(0.9 * sun.R + 0.1 * moon.R, 0.9 * sun.G + 0.1 * moon.G, 0.9 * sun.B + 0.1 * moon.B), l.Sun);
        // Hemisphere 1.5 by day and 0.5 at night: intensity 1, colours 0.75 to 0.25.
        Assert.Equal(1.0, l.HemiI, 12);
        Near(new(0.75, 0, 0.25), l.HemiSky);
        Near(new(0, 0.75, 0), l.HemiGround);
        // Only the sun's direction follows the mixed hour, and that by share × sun: 12 with 2.25, 24 with 0.25 →
        // (27 + 6) / 2.5 = 13.2, an angle of 7.2 / 12 · π.
        Assert.Equal(13.2, mix.VisualHour!.Value, 12);
        Assert.Equal(0.6 * Math.PI, l.SunAngle, 12);
        // The stage draws that base: the background is its sky, the sun's energy 1.25 / π.
        var frame = StageLight.Compose(l, AmbienceState.Neutral);
        Near(new(0.3, 0.35, 0.4), frame.Background.Linear);
        Assert.Equal(1.25 / Math.PI, frame.Sun.Energy, 12);
        Assert.Equal(0.5, frame.Night, 12);
    }

    [Fact]
    public void WithoutHemisphereLightTheColoursStayFinite()
    {
        var dark = Fixed(0) with { AmbientNight = new(new(0.2, 0.4, 0.6), new(0, 0, 0), 0) };
        var l = new AtmosphereMixer().Mix(Set(Of(0.5, Zone("a", dark)), Of(0.5, Zone("b", dark))), null, null, 12).Base!.Value;
        Assert.Equal(0, l.HemiI);
        Near(new(0.2, 0.4, 0.6), l.HemiSky);
    }

    [Theory]
    [InlineData(6.2)]
    [InlineData(12)]
    [InlineData(17.8)]
    [InlineData(20)]
    public void AShareTowardsOneEndsAtTheSourcesOwnFrame(double clock)
    {
        // At 1e-9 from alone every number is within 1e-6 of the source's own frame, so the hand-over is no step.
        var night = AtmosphereSpec.OfBlock(JsonDocument.Parse("{" + Neon + "}").RootElement.GetProperty("atmosphere"));
        var room = new AmbienceState(0.8, 1, 0.9, 0.8);
        StageFrame At(double share)
            => StageLight.Compose(new AtmosphereMixer().Mix(Set(World(1 - share), Of(share, Zone("n", night))), null, null, clock).Base!.Value, room);
        Same(StageLight.Compose(clock, room), At(1e-9));             // today's look, its own code path
        Same(StageLight.Compose(clock, room, night), At(1 - 1e-9));
        static void Same(StageFrame want, StageFrame got)
        {
            static void Close(double a, double b) => Assert.InRange(b - a, -1e-6, 1e-6);
            foreach (var (a, b) in new[] { (want.Sun, got.Sun), (want.Fill, got.Fill), (want.Ambient, got.Ambient), (want.HemiPair, got.HemiPair) })
            {
                Close(a.Energy, b.Energy);
                Close(a.Color.R, b.Color.R);
                Close(a.Color.G, b.Color.G);
                Close(a.Color.B, b.Color.B);
            }
            Close(want.Background.R, got.Background.R);
            Close(want.Background.G, got.Background.G);
            Close(want.Background.B, got.Background.B);
            Close(want.Night, got.Night);
            Close(Math.Cos(want.SunAngle), Math.Cos(got.SunAngle));
            Close(Math.Sin(want.SunAngle), Math.Sin(got.SunAngle));
            // The water's sky is a byte per channel: at most a rounding apart.
            Assert.InRange(got.WaterSky!.Value.R - want.WaterSky!.Value.R, -1.01 / 255, 1.01 / 255);
        }
    }

    // ---- glow, bloom, ground fog: off is strength 0 ----

    [Fact]
    public void GlowOffCountsAsStrengthZero()
    {
        var on = Fixed(0) with { GlowColor = new(0.2, 0.4, 0.8), GlowStrength = 0.8 };
        var s = new AtmosphereMixer().Mix(Set(World(0.75), Of(0.25, Zone("a", on))), null, null, 0).Spec!;
        Assert.Equal(0.2, s.GlowStrength, 12); // 0.25 · 0.8
        Near(new(0.2, 0.4, 0.8), s.GlowColor); // the colour of the side that has one
        // Two glows: 0.25 · 0.8 = 0.2 and 0.75 · 0.4 = 0.3 → strength 0.5, colour 0.4 · first + 0.6 · second.
        var other = Fixed(0) with { GlowColor = new(1, 0, 0), GlowStrength = 0.4 };
        s = new AtmosphereMixer().Mix(Set(Of(0.25, Zone("a", on)), Of(0.75, Zone("b", other))), null, null, 0).Spec!;
        Assert.Equal(0.5, s.GlowStrength, 12);
        Near(new(0.68, 0.16, 0.32), s.GlowColor);
        // A strength without a colour glows nowhere.
        s = new AtmosphereMixer().Mix(Set(World(0.5), Of(0.5, Zone("a", on with { GlowColor = null }))), null, null, 0).Spec!;
        Assert.Null(s.GlowColor);
        Assert.Equal(0, s.GlowStrength);
    }

    [Fact]
    public void BloomOffCountsAsIntensityZero()
    {
        var on = Fixed(0) with { Bloom = true, BloomIntensity = 0.8, BloomThreshold = 0.9, BloomSoftness = 0.6 };
        var s = new AtmosphereMixer().Mix(Set(World(0.75), Of(0.25, Zone("a", on))), null, null, 0).Spec!;
        Assert.True(s.Bloom);
        Assert.Equal(0.2, s.BloomIntensity, 12);
        Assert.Equal(0.9, s.BloomThreshold, 12);
        Assert.Equal(0.6, s.BloomSoftness, 12);
        // Two of three have it, ¼ and ½: threshold (0.25 · 0.9 + 0.5 · 1.2) / 0.75 = 1.1, softness (0.15 + 0.15) / 0.75 = 0.4,
        // intensity 0.2 + 0.5 · 2 = 1.2.
        var strong = on with { BloomIntensity = 2, BloomThreshold = 1.2, BloomSoftness = 0.3 };
        s = new AtmosphereMixer().Mix(Set(World(0.25), Of(0.25, Zone("a", on)), Of(0.5, Zone("b", strong))), null, null, 0).Spec!;
        Assert.Equal(1.2, s.BloomIntensity, 12);
        Assert.Equal(1.1, s.BloomThreshold, 12);
        Assert.Equal(0.4, s.BloomSoftness, 12);
        s = new AtmosphereMixer().Mix(Set(World(0.5), Of(0.5, Zone("a", Fixed(0)))), null, null, 0).Spec!;
        Assert.False(s.Bloom);
    }

    [Fact]
    public void GroundFogOffIsAnEndlessFalloff()
    {
        var on = Fixed(0) with { Fog = Base.Fog with { HeightM = 4, FalloffM = 12 } };
        var s = new AtmosphereMixer().Mix(Set(World(0.75), Of(0.25, Zone("a", on))), null, null, 0).Spec!;
        // 1/falloff = 0.25 / 12 = 1/48.
        Assert.Equal(4, s.Fog.HeightM!.Value, 12);
        Assert.Equal(48, s.Fog.FalloffM, 9);
        // ¼ at 4 m / 12 m and ¾ at 8 m / 36 m: 1/falloff = 1/48 + 1/48 = 1/24, height 1 + 6 = 7.
        var high = Fixed(0) with { Fog = Base.Fog with { HeightM = 8, FalloffM = 36 } };
        s = new AtmosphereMixer().Mix(Set(Of(0.25, Zone("a", on)), Of(0.75, Zone("b", high))), null, null, 0).Spec!;
        Assert.Equal(7, s.Fog.HeightM!.Value, 12);
        Assert.Equal(24, s.Fog.FalloffM, 9);
        s = new AtmosphereMixer().Mix(Set(World(0.5), Of(0.5, Zone("a", Fixed(0)))), null, null, 0).Spec!;
        Assert.Null(s.Fog.HeightM);
    }

    [Fact]
    public void OnlyBlocksCountTheFogFromTheLookPoint()
    {
        double Offset(AtmosphereSpec? world, bool today)
            => new AtmosphereMixer().Mix(Set(World(0.25), Of(0.75, Zone("a", Base, today: today))), world, null, 0).FogOffsetShare;
        Assert.Equal(0.75, Offset(null, false), 12);     // the world is today's look
        Assert.Equal(1.0, Offset(Fixed(0), false), 12);  // two blocks
        Assert.Equal(0.25, Offset(Fixed(0), true), 12);  // the zone is today's look
        Assert.Equal(0.0, Offset(null, true), 12);
    }

    // ---- the hour ----
    // It weighs share × the source's own sun: 0.25 at night, 2.25 at noon, and at 10:00 (sin 60°) S = 0.25 + √3.
    private static readonly double Ten = 0.25 + Math.Sqrt(3);

    private static double Half(AtmosphereMixer m, double clock, double fixedHour = 23)
        => m.Mix(Set(World(0.5), Of(0.5, Zone("a", Fixed(fixedHour)))), null, null, clock).VisualHour!.Value;

    [Fact]
    public void TheHourTakesTheShorterWay()
    {
        // 10:00 → 23:00 is 13 h forward or 11 h back: 23 counts as −1, (10 S − 0.25) / (S + 0.25) = 8.77.
        Assert.Equal((10 * Ten - 0.25) / (Ten + 0.25), Half(new AtmosphereMixer(), 10), 12);
        // 12:00 → 23:00 is 11 h forward: (12 · 2.25 + 23 · 0.25) / 2.5 = 13.1.
        Assert.Equal(13.1, Half(new AtmosphereMixer(), 12), 12);
        // Past midnight: 23 and 25, the same moonlight → 24 = 0.
        var night = new AtmosphereMixer().Mix(Set(Of(0.5, Zone("a", Fixed(23))), Of(0.5, Zone("b", Fixed(1)))), null, null, 12);
        Assert.Equal(0, night.VisualHour!.Value, 12);
    }

    [Fact]
    public void TheDirectionHoldsUntilTheTransitionIsLeft()
    {
        var m = new AtmosphereMixer();
        double last = Half(m, 10);
        for (double clock = 10.5; clock <= 12; clock += 0.5)
        {
            double now = Half(m, clock);
            Assert.InRange(now - last, 0.4, 0.55); // nine tenths of the clock's 0.5 h and more, no swing to the other side at 11:00
            last = now;
        }
        Assert.Equal(10.7, last, 12); // (12 · 2.25 − 1 · 0.25) / 2.5
        // Out and back in: afresh.
        m.Mix(Set(World(1)), null, null, 12);
        Assert.Equal(13.1, Half(m, 12), 12);
    }

    [Fact]
    public void AClockJumpStartsAfresh()
    {
        var m = new AtmosphereMixer();
        Half(m, 10);
        // +3 h: afresh with 23, not −1. The sun of 13:00 is 0.25 + 2 sin 105° = 2.1818517: (13 · 2.1818517 + 5.75) / 2.4318517.
        Assert.Equal(14.028023, Half(m, 13), 5);
        // +2 h is no jump yet: 23 stays where it is. 0.25 + √2 at 15:00: (15 · 1.6642136 + 5.75) / 1.9142136.
        Assert.Equal(16.044815, Half(m, 15), 5);
        // 23:30 → 00:30 is one hour on, not 23 back: 24.5 against 23 → 23.75.
        m = new AtmosphereMixer();
        Half(m, 23.5);
        Assert.Equal(23.75, Half(m, 0.5), 12);
        // Reset forgets like a jump does.
        m = new AtmosphereMixer();
        Half(m, 10);
        Half(m, 12);
        m.Reset();
        Assert.Equal(13.1, Half(m, 12), 12);
    }

    /// <summary>
    /// The shadows of noon stay where the noon sun puts them while it is strong, and turn where the light is dim. Noon and
    /// 23:00, shares n and z: the sun is 2.25 n + 0.25 z, the hour (27 n + 5.75 z) / that.
    /// </summary>
    [Fact]
    public void TheDirectionTurnsWhereTheLightIsDim()
    {
        (double Sun, double Hour) At(double zone)
        {
            var mix = new AtmosphereMixer().Mix(Set(World(1 - zone), Of(zone, Zone("a", Fixed(23)))), null, null, 12);
            return (mix.Base!.Value.SunI, mix.VisualHour!.Value);
        }
        // A quarter in: 1.75 of light at (20.25 + 1.4375) / 1.75 = 12.39 h, 6° of turn; by the shares it would be 14:45.
        Assert.Equal(1.75, At(0.25).Sun, 12);
        Assert.Equal(21.6875 / 1.75, At(0.25).Hour, 12);
        // Half way of the turn (17:30) both weigh the same: 2.25 n = 0.25 z, the zone's share is 0.9 and the light down to 0.45.
        Assert.Equal(0.45, At(0.9).Sun, 12);
        Assert.Equal(17.5, At(0.9).Hour, 12);
        // The moonlight counts, so the turn is finished when the zone is reached: no jump from noon to 23:00 there.
        Assert.InRange(At(0.9999).Hour, 22.98, 23);
    }

    [Fact]
    public void AJoiningSourceIsNearTheHourShown()
    {
        var m = new AtmosphereMixer();
        Half(m, 10);
        // 22:00 joins at 8.77 shown: 13.2 h ahead or 10.8 h back → −2. Weights ¼ S, ½ · 0.25, ¼ · 0.25:
        // (10 · ¼ S − 0.125 − 2 · 0.0625) / (¼ S + 0.1875) = 6.89.
        var three = m.Mix(Set(World(0.25), Of(0.5, Zone("a", Fixed(23))), Of(0.25, Zone("b", Fixed(22)))), null, null, 10);
        Assert.Equal((2.5 * Ten - 0.25) / (Ten / 4 + 0.1875), three.VisualHour!.Value, 12);
    }

    [Fact]
    public void ThreeZonesWithoutTheWorld()
    {
        // Night everywhere, so the shares alone decide. The largest leads (22); 2 → 26, 20 stays: ½ · 22 + 0.3 · 26 + 0.2 · 20 = 11 + 7.8 + 4 = 22.8.
        var mix = new AtmosphereMixer().Mix(Set(Of(0.2, Zone("c", Fixed(20))), Of(0.5, Zone("a", Fixed(22) with { Tonemap = "aces" }, 12)),
                                                Of(0.3, Zone("b", Fixed(2), 20))), null, 32, 12);
        Assert.Equal(22.8, mix.VisualHour!.Value, 12);
        Assert.Equal(1.0, mix.FogOffsetShare, 12);
        // The world has no share, so its budget of 32 does not count.
        Assert.Equal(20, mix.LightBudget);
        Assert.Equal(0.8, mix.PoolShare, 12);
        // aces 0.5 against linear 0.2 + 0.3: a tie goes to the first in the order linear, filmic, aces, agx.
        Assert.Equal("linear", mix.Spec!.Tonemap);
    }

    // ---- the tone mapper ----

    [Fact]
    public void TheMapperSwitchesAtHalfWithEqualMidGrey()
    {
        var agx = Fixed(0) with { Tonemap = "agx", Exposure = 1.15 };
        AtmosphereSpec At(double share) => new AtmosphereMixer().Mix(Set(World(1 - share), Of(share, Zone("a", agx))), null, null, 0).Spec!;
        double Shown(AtmosphereSpec s) => ToneCurve.Grey(s.Tonemap, 0.18 * s.Exposure);
        var below = At(0.49);
        var above = At(0.51);
        Assert.Equal(("linear", "agx"), (below.Tonemap, above.Tonemap));
        // linear × 1 shows 0.18 as 0.4613561295, agx × 1.15 as 0.4920690680 (numpy twin); each side shows the mix of the two.
        Assert.InRange(Shown(below) - (0.51 * 0.4613561295 + 0.49 * 0.4920690680), -1e-6, 1e-6);
        Assert.InRange(Shown(above) - (0.49 * 0.4613561295 + 0.51 * 0.4920690680), -1e-6, 1e-6);
        // The switch itself: 0.5 is the tie (linear), a hair above it agx, and mid grey does not move.
        var tie = At(0.5);
        var hair = At(0.5 + 1e-6);
        Assert.Equal(("linear", "agx"), (tie.Tonemap, hair.Tonemap));
        Assert.InRange(Shown(hair) - Shown(tie), -1e-6, 1e-6);
        // The exposures there, from the twin's fallback_exposure("linear", "agx", …, 0.5).
        Assert.InRange(tie.Exposure - 1.0728679555, -1e-6, 1e-6);
        Assert.InRange(hair.Exposure - 1.0722433542, -1e-6, 1e-6);
    }

    // ---- light budget ----

    [Fact]
    public void TheLargestBudgetWinsAndUnsetCountsSix()
    {
        (int?, double) Of2(int? world, int? zone)
        {
            var m = new AtmosphereMixer().Mix(Set(World(0.75), Of(0.25, Zone("a", Fixed(0), zone))), Fixed(0), world, 0);
            return (m.LightBudget, m.PoolShare);
        }
        Assert.Equal((null, 0.0), Of2(null, null));
        Assert.Equal((16, 0.25), Of2(null, 16));
        Assert.Equal((12, 0.75), Of2(12, null));
        Assert.Equal((16, 1.0), Of2(12, 16));
        Assert.Equal((6, 0.25), Of2(null, 4)); // the unset side keeps its six lamps
    }

    // ---- a walk ----

    /// <summary>Every number the stage draws from a mix: the light, and a derived colour as the sky shader and the fog derive it.</summary>
    private static Dictionary<string, double> Numbers(AtmosphereMix mix, double clock)
    {
        var s = mix.Spec ?? Base;
        var l = mix.Base ?? StageLight.BaseOf(s, clock);
        var n = new Dictionary<string, double>
        {
            ["stars"] = mix.Stars, ["moon"] = mix.Moon, ["offset"] = mix.FogOffsetShare, ["pool"] = mix.PoolShare,
            ["sun"] = l.SunI, ["hemisphere"] = l.HemiI, ["fill"] = l.FillI, ["night"] = l.Night,
            ["fog start"] = s.Fog.StartM, ["fog end"] = s.Fog.EndM, ["fog density"] = s.Fog.Density,
            ["fog height"] = s.Fog.HeightM ?? double.NaN, ["fog thinning"] = s.Fog.HeightM is null ? 0 : 1 / s.Fog.FalloffM,
            ["glow"] = s.GlowStrength, ["bloom"] = s.Bloom ? s.BloomIntensity : 0,
            ["bloom threshold"] = s.Bloom ? s.BloomThreshold : double.NaN, ["bloom softness"] = s.Bloom ? s.BloomSoftness : double.NaN,
        };
        void Colour(string name, LinearRgb? c)
        {
            n[name + " r"] = c?.R ?? double.NaN;
            n[name + " g"] = c?.G ?? double.NaN;
            n[name + " b"] = c?.B ?? double.NaN;
        }
        var h = l.Sky;
        Colour("glow", s.GlowColor);
        Colour("sun colour", l.Sun);
        Colour("hemisphere sky", l.HemiSky);
        Colour("hemisphere ground", l.HemiGround);
        Colour("sky", h);
        Colour("zenith day", s.ZenithDay ?? new LinearRgb(h.R * 0.42, h.G * 0.60, h.B * 0.95));
        Colour("zenith night", s.ZenithNight ?? new LinearRgb(h.R * 0.40, h.G * 0.45, h.B * 0.62));
        Colour("fog", s.Fog.Color ?? h);
        return n;
    }

    private const string Neon = """
        "atmosphere": {"visual_hour": {"mode": "fixed", "hour": 23}, "daylight_max": 0.15,
          "sky": {"zenith_day": "#0d0818", "horizon_day": "#2a1638", "zenith_night": "#07050d", "horizon_night": "#2a1638",
                  "stars": false, "moon": false, "horizon_glow": {"color": "#138f94", "strength": 0.5}},
          "ambient": {"day": {"sky": "#6a5a9c", "ground": "#1d3a44", "intensity": 0.9}, "night": {"sky": "#5a4a8c", "ground": "#1d3a44", "intensity": 0.6}},
          "fog": {"color": "#2a1638", "start_m": 15, "end_m": 140, "density": 0.92, "height": {"height_m": 4, "falloff_m": 12}},
          "bloom": {"enabled": true, "intensity": 0.9, "threshold": 0.9, "softness": 0.6},
          "tonemap": {"mapper": "agx", "exposure": 1.15}, "light_budget": 16}
        """;

    /// <summary>
    /// 130 m from inside a neon zone (fixed 23:00) out into today's world through a transition of 120 m, in 0.5 m steps. A
    /// share moves by at most 1.5 · 0.5 / 120 = 0.625 % per step (the steepest slope of smoothstep is 1.5). The steepest
    /// mix is the sun's colour, weighted by intensity: 2.25 at noon to 0.25 at night is 9 : 1, a slope of at most 3.3 →
    /// 1.4 %. So no number may move by 2 % of its range on the walk, whatever the clock: 6:12 and 17:48 lie beside the
    /// jumps of the sky's own dusk (6:18 and 17:42), which a mixed hour would cross on foot. The sun as light: between d by day
    /// and m = 0.25 the hour's slope is ΔH · d · m / I², times I it stays under ΔH · d · m / I. At noon (ΔH 11 h = 165°, d 2.25)
    /// that peaks at 2.0 per metre, so 1° = 0.0175 per step, and with the strength's own 0.0125 it is 0.022 of 2.25: 1 %.
    /// </summary>
    [Theory]
    [InlineData(6.2)]
    [InlineData(9)]
    [InlineData(12)]
    [InlineData(15)]
    [InlineData(17.8)]
    [InlineData(20)]
    public void AWalkThroughATransitionHasNoStep(double clock)
    {
        var zones = AtmosphereZones.Of(JsonDocument.Parse("{\"atmosphere_zones\": [{\"id\": \"n\", \"polygon\": [[0,0],[400,0],[400,300],[0,300]], \"blend_m\": 120, "
                                                         + Neon + "}]}").RootElement)!;
        var blend = new ZoneBlend();
        var mixer = new AtmosphereMixer();
        var walk = new List<Dictionary<string, double>>();
        var beams = new List<(double X, double Y)>();
        for (double x = 395; x <= 525; x += 0.5)
        {
            var mix = mixer.Mix(blend.Update(zones, x, 150, false, null, 0.1), null, null, clock);
            walk.Add(Numbers(mix, clock));
            var l = mix.Base ?? StageLight.BaseOf(mix.Spec ?? Base, clock);
            beams.Add((l.SunI * Math.Cos(l.SunAngle), l.SunI * Math.Sin(l.SunAngle)));
        }
        foreach (string key in walk[0].Keys)
        {
            var values = walk.Select(n => n[key]).Where(v => !double.IsNaN(v)).ToArray(); // NaN: the glow colour etc. of a side without
            double range = values.Max() - values.Min(), step = values.Zip(values.Skip(1), (p, q) => Math.Abs(q - p)).Max();
            Assert.True(range < 1e-9 || step < 0.02 * range, $"{key}: step {step:R} of range {range:R}");
        }
        // The sun's direction turns fast where it is dim, so it is judged as light: strength × direction.
        double light = beams.Max(b => Math.Sqrt(b.X * b.X + b.Y * b.Y)), swing = beams.Zip(beams.Skip(1), (p, q) => Math.Sqrt((q.X - p.X) * (q.X - p.X) + (q.Y - p.Y) * (q.Y - p.Y))).Max();
        Assert.True(swing < 0.02 * light, $"the sun: step {swing:R} of {light:R}");
        Assert.Contains(walk, n => n["stars"] is > 0.4 and < 0.6);
    }

    /// <summary>Overlapping zones that leave the world no share: the hour and the numbers stay continuous there as well.</summary>
    [Fact]
    public void AWalkOverOverlappingZonesHasNoStep()
    {
        static string Z(string id, int x0, int x1, int prio, double hour, double cap, int budget)
            => $"{{\"id\": \"{id}\", \"priority\": {prio}, \"blend_m\": 120, \"polygon\": [[{x0},0],[{x1},0],[{x1},300],[{x0},300]], \"atmosphere\": {{\"daylight_max\": {cap.ToString(System.Globalization.CultureInfo.InvariantCulture)}, \"visual_hour\": {{\"mode\": \"fixed\", \"hour\": {hour.ToString(System.Globalization.CultureInfo.InvariantCulture)}}}, \"light_budget\": {budget}}}}}";
        // a lies under everything; b and c overlap on the way and share a layer above it.
        var zones = AtmosphereZones.Of(JsonDocument.Parse("{\"atmosphere_zones\": [" + Z("a", -1000, 2000, 0, 22, 1, 8) + "," + Z("b", 300, 500, 5, 9, 0.5, 16)
                                                         + "," + Z("c", 450, 700, 5, 3, 0.2, 24) + "]}").RootElement)!;
        var blend = new ZoneBlend();
        var mixer = new AtmosphereMixer();
        double? hour = null, cap = null;
        for (double x = 100; x <= 900; x += 0.5)
        {
            var shares = blend.Update(zones, x, 150, false, null, 0.1);
            Assert.DoesNotContain(shares, s => s.Id == "");
            var mix = mixer.Mix(shares, null, null, 12);
            double turn = hour is { } h ? Math.Abs(Math.IEEERemainder(mix.VisualHour!.Value - h, 24)) : 0;
            Assert.True(turn < 0.02 * 24, $"x {x}: the hour turns by {turn}");
            Assert.True(cap is not { } c || Math.Abs(mix.Spec!.DaylightMax - c) < 0.02, $"x {x}: daylight cap");
            Assert.Equal(1.0, mix.PoolShare, 9);
            (hour, cap) = (mix.VisualHour, mix.Spec!.DaylightMax);
        }
    }
}
