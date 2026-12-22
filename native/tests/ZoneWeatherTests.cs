using System;
using System.Collections.Generic;
using System.Linq;
using System.Text.Json;
using AnimaNative.Sky;
using Xunit;

namespace AnimaNative.Tests;

/// <summary>
/// Rain and wetness by place (contract § A17d, Core/Sky/ZoneWeather.cs and WetMap.cs): the ramps of the sources, the mix at a
/// point and at shown shares, the wind, and the map the ground reads. Numbers derived by hand in the comments; the live
/// half is <c>--check weather</c> W9…W12.
/// </summary>
public class ZoneWeatherTests
{
    private static string Weather(double rain, double wet, double deg = 90, double wind = 0.25)
        => FormattableString.Invariant($"{{\"mode\": \"fixed\", \"rain\": {rain}, \"wetness\": {wet}, \"wind_deg\": {deg}, \"wind\": {wind}, \"now\": {{\"rain\": {rain}, \"wetness\": {wet}}}}}");

    /// <summary>A box zone from (x0, z0) to (x1, z1); weather null = mode off.</summary>
    private static string Zone(string id, double x0, double z0, double x1, double z1, double blend, string? weather, int priority = 0)
        => FormattableString.Invariant($"{{\"id\": \"{id}\", \"polygon\": [[{x0},{z0}],[{x1},{z0}],[{x1},{z1}],[{x0},{z1}]], \"blend_m\": {blend}, \"priority\": {priority}, ")
           + "\"atmosphere\": {\"preset\": \"p\"" + (weather is null ? "" : ", \"weather\": " + weather) + "}}";

    private static AtmosphereZones Zones(params string[] zones)
        => AtmosphereZones.Of(JsonDocument.Parse("{\"atmosphere_zones\": [" + string.Join(",", zones) + "]}").RootElement)!;
    private static WeatherSpec Spec(string weather) => WeatherSpec.OfBlock(JsonDocument.Parse("{\"weather\": " + weather + "}").RootElement)!;
    private static (string, double, AtmosphereZone?)[] World => new (string, double, AtmosphereZone?)[] { ("", 1, null) };

    private static void Near((double Rain, double Wetness) got, double rain, double wet)
    {
        Assert.Equal(rain, got.Rain, 9);
        Assert.Equal(wet, got.Wetness, 9);
    }

    [Fact]
    public void TheWorldAloneIsTheRampOfToday()
    {
        var w = new ZoneWeather();
        Assert.False(w.Any(0));
        w.Take(Spec(Weather(0.8, 0.6)), null, 100);
        // Linear from dry over 10 s, at the shares and at any point.
        Near(w.At(World, 105), 0.4, 0.3);
        Near(w.AtPoint(5000, -3, 105), 0.4, 0.3);
        Assert.True(w.Ramping(105));
        Near(w.At(World, 110), 0.8, 0.6);
        Assert.False(w.Ramping(110));
        Assert.True(w.Any(110));
        w.Take(null, null, 200);
        Near(w.At(World, 205), 0.4, 0.3);
        Assert.True(w.Any(209.9));
        Assert.False(w.Any(210));
        Assert.Empty(w.Apart(210));
    }

    /// <summary>Eighths: 1/16 = half a step counts up, 0.8 · 8 = 6.4 → 6, 0.95 · 8 = 7.6 → 8.</summary>
    [Theory]
    [InlineData(0, 0)]
    [InlineData(0.0624, 0)]
    [InlineData(0.0625, 1)]
    [InlineData(0.3125, 3)]
    [InlineData(0.5, 4)]
    [InlineData(0.8, 6)]
    [InlineData(0.95, 8)]
    [InlineData(1, 8)]
    public void AMeshIsWetInEighths(double wet, int level) => Assert.Equal(level, WeatherMath.MeshLevel(wet));

    [Fact]
    public void KeptSharesFollowTheRampLikeAFreshSearch()
    {
        var w = new ZoneWeather();
        w.Take(null, Zones(Zone("a", 0, 0, 100, 100, 80, Weather(0, 0))), 0);
        w.Take(null, Zones(Zone("a", 0, 0, 100, 100, 80, Weather(0.5, 1))), 10);
        // 40 m outside of 80 m: 1 − smoothstep(0.5) = half the zone. Half way up its ramp 0.25 / 0.5, so 0.125 / 0.25 here.
        var kept = w.SharesAt(-40, 50);
        Near(w.At(kept, 15), 0.125, 0.25);
        Near(w.At(kept, 20), 0.25, 0.5);
        Near(w.At(kept, 17), w.AtPoint(-40, 50, 17).Rain, w.AtPoint(-40, 50, 17).Wetness);
        w.Take(Spec(Weather(0.4, 0.2)), null, 30);
        Assert.Null(w.Zones);
        Near(w.At(w.SharesAt(-40, 50), 40), 0.4, 0.2);
    }

    [Fact]
    public void EverySourceHasItsOwnRamp()
    {
        var w = new ZoneWeather();
        var a = Zone("a", 0, 0, 100, 100, 0, Weather(0.5, 0.7));
        var b = Zone("b", 200, 0, 300, 100, 0, Weather(0.2, 0.2));
        w.Take(null, Zones(a, b), 50);
        // A zone that is new has its weather at once.
        Near(w.AtPoint(50, 50, 50), 0.5, 0.7);
        Near(w.AtPoint(250, 50, 50), 0.2, 0.2);
        Near(w.AtPoint(150, 50, 50), 0, 0);
        Assert.False(w.Ramping(50));
        // Only a changes: 0.5 → 0.1 and 0.7 → 0.3, half way after 5 s; b and the world stand.
        w.Take(null, Zones(Zone("a", 0, 0, 100, 100, 0, Weather(0.1, 0.3)), b), 60);
        Near(w.AtPoint(50, 50, 65), 0.3, 0.5);
        Near(w.AtPoint(250, 50, 65), 0.2, 0.2);
        Near(w.AtPoint(150, 50, 65), 0, 0);
        Assert.True(w.Ramping(65));
        w.Snap();
        Near(w.AtPoint(50, 50, 65), 0.1, 0.3);
        Assert.False(w.Ramping(65));
    }

    [Fact]
    public void WalkingStartsNoRamp()
    {
        var zones = Zones(Zone("a", 0, 0, 400, 400, 120, Weather(0.5, 0.7)));
        var w = new ZoneWeather();
        w.Take(null, zones, 0);
        var blend = new ZoneBlend();
        // 200 m into the zone at 1 m a frame: the values are the point's own in every frame.
        for (int i = 0; i <= 200; i++)
        {
            double x = -160 + i, t = i * 0.1;
            var got = w.At(blend.Update(zones, x, 200, false, null, 0.1), t);
            Near(got, w.AtPoint(x, 200, t).Rain, w.AtPoint(x, 200, t).Wetness);
            Assert.False(w.Ramping(t));
        }
        Near(w.At(blend.Shown, 20), 0.5, 0.7);
    }

    [Fact]
    public void APointMixesByShare()
    {
        // World 0.4 / 0.2; a (priority 0, blend 80) reaches 1 inside; b (priority 10, blend 80) lies 40 m off the point: weight ½.
        var w = new ZoneWeather();
        w.Take(Spec(Weather(0.4, 0.2)), Zones(Zone("a", 0, 0, 100, 100, 80, Weather(1, 0.8)), Zone("b", 140, 0, 240, 100, 80, null, 10)), 0);
        w.Snap();
        // (100, 50): a on its edge = 1, b ½ over it: a 0.5, b 0.5, world 0. b has no weather, so it is dry.
        Near(w.AtPoint(100, 50, 0), 0.5, 0.4);
        // (−40, 50): 40 of 80 m, weight ½ of a, b out of reach: 0.5·1 + 0.5·0.4 = 0.7 and 0.5·0.8 + 0.5·0.2 = 0.5.
        Near(w.AtPoint(-40, 50, 0), 0.7, 0.5);
        // In b the rainy world has a dry island.
        Near(w.AtPoint(200, 50, 0), 0, 0);
        Assert.True(w.Any(0));
    }

    [Fact]
    public void ARemovedZoneFadesWithTheSharesShown()
    {
        var zones = Zones(Zone("a", 0, 0, 100, 100, 0, Weather(0.5, 0.7)));
        var w = new ZoneWeather();
        w.Take(null, zones, 0);
        var blend = new ZoneBlend();
        blend.Update(zones, 50, 50, false, null, 0.1);
        w.Take(null, null, 1);
        // The place is dry at once (the payload has no zone), what is shown takes the blend's 2 s: half after 1 s.
        Near(w.AtPoint(50, 50, 1), 0, 0);
        blend.Update(null, 50, 50, false, null, 0.1);
        var half = blend.Update(null, 50, 50, false, null, 1);
        w.Forget(half);
        Near(w.At(half, 2), 0.25, 0.35);
        Assert.True(w.Any(2));
        var gone = blend.Update(null, 50, 50, false, null, 1);
        w.Forget(gone);
        Near(w.At(gone, 3), 0, 0);
        Assert.False(w.Any(3));
        // Back again it is a new source: its weather at once, no ramp.
        w.Take(null, zones, 4);
        Near(w.AtPoint(50, 50, 4), 0.5, 0.7);
        Assert.False(w.Ramping(4));
    }

    [Fact]
    public void TheWindMixesAsAVector()
    {
        // East (90° = +X) and west (270°) at 0.4, half each: they cancel. 0.75 to 0.25: 0.4·(0.75 − 0.25) = 0.2 east.
        var zones = Zones(Zone("e", 0, 0, 1, 1, 0, Weather(1, 1, 90, 0.4)), Zone("w", 0, 0, 1, 1, 0, Weather(1, 1, 270, 0.4)), Zone("off", 0, 0, 1, 1, 0, null)).Zones;
        var w = new ZoneWeather();
        w.Take(null, null, 0);
        (string, double, AtmosphereZone?)[] Set(double e, double west, double off, double world)
            => new (string, double, AtmosphereZone?)[] { ("", world, null), ("e", e, zones[0]), ("w", west, zones[1]), ("off", off, zones[2]) }.Where(s => s.Item2 > 0).ToArray();
        var (x, z) = w.WindAt(Set(0.5, 0.5, 0, 0));
        Assert.Equal(0, x, 9);
        Assert.Equal(0, z, 9);
        (x, z) = w.WindAt(Set(0.75, 0.25, 0, 0));
        Assert.Equal(0.2, x, 9);
        Assert.Equal(0, z, 9);
        // A source without weather brings the reader's own calm: none for the drops, 0.2 toward 0° (−Z) for the lanterns.
        (x, z) = w.WindAt(Set(0.5, 0, 0.25, 0.25));
        Assert.Equal((0.2, 0.0), (Math.Round(x, 9), Math.Round(z, 9) + 0.0));
        (x, z) = w.WindAt(Set(0.5, 0, 0.25, 0.25), 0.2);
        Assert.Equal(0.2, x, 9);
        Assert.Equal(-0.1, z, 9);
    }

    [Fact]
    public void TheMapCoversTheZonesApartFromTheWorld()
    {
        // 100 m, no transition: 1 m texels, 100 × 100.
        var small = Zones(Zone("a", 10, 20, 110, 120, 0, Weather(1, 1)));
        var m = WetMap.Of(small, new[] { 0 })!;
        Assert.Equal((10.0, 20.0, 100.0, 100.0, 1.0, 100, 100), (m.OriginX, m.OriginZ, m.WidthM, m.DepthM, m.TexelM, m.Cols, m.Rows));
        // 3800 m + 2 × 100 m = 4000 m: 4000 / 512 = 7.8125 m, 512 texels; 800 + 200 = 1000 m deep = 128 texels.
        var large = Zones(Zone("a", 0, 0, 3800, 800, 100, Weather(1, 1)));
        m = WetMap.Of(large, new[] { 0 })!;
        Assert.Equal((-100.0, -100.0, 4000.0, 1000.0, 7.8125, 512, 128), (m.OriginX, m.OriginZ, m.WidthM, m.DepthM, m.TexelM, m.Cols, m.Rows));
        // A part of a texel is a whole one: 100.5 m = 101 texels of 1 m.
        m = WetMap.Of(Zones(Zone("a", 0, 0, 100.5, 100, 0, Weather(1, 1))), new[] { 0 })!;
        Assert.Equal((101.0, 101), (m.WidthM, m.Cols));
        Assert.Null(WetMap.Of(small, Array.Empty<int>()));

        // Which zones: the one whose now differs from the world's; the other rains like the world.
        var w = new ZoneWeather();
        w.Take(Spec(Weather(0.5, 0.5)), Zones(Zone("same", 0, 0, 9, 9, 0, Weather(0.5, 0.5)), Zone("dry", 20, 0, 29, 9, 0, null)), 0);
        Assert.Equal(new[] { 1 }, w.Apart(0));
        w.Take(Spec(Weather(0.5, 0.5)), Zones(Zone("same", 0, 0, 9, 9, 0, Weather(0.5, 0.5))), 1);
        Assert.Empty(w.Apart(1));
    }

    [Fact]
    public void AZoneStaysOnTheMapUntilItsRampIsOver()
    {
        var w = new ZoneWeather();
        w.Take(null, Zones(Zone("a", 0, 0, 100, 100, 0, Weather(0.5, 0.5))), 0);
        Assert.Equal(new[] { 0 }, w.Apart(0));
        // It stops raining there: the target is the world's by now, the street dries over 10 s.
        w.Take(null, Zones(Zone("a", 0, 0, 100, 100, 0, null)), 20);
        Assert.Equal(new[] { 0 }, w.Apart(29.9));
        Assert.Empty(w.Apart(30));
        // The other way round, the world comes to rain like the zone.
        w = new ZoneWeather();
        var zones = Zones(Zone("a", 0, 0, 100, 100, 0, Weather(0.5, 0.5)));
        w.Take(null, zones, 0);
        w.Take(Spec(Weather(0.5, 0.5)), zones, 20);
        Assert.Equal(new[] { 0 }, w.Apart(29.9));
        Assert.Empty(w.Apart(30));
    }

    [Fact]
    public void ATexelIsItsPointWithinOneStep()
    {
        var zones = Zones(Zone("a", 0, 0, 100, 100, 60, Weather(0.5, 0.9)), Zone("b", 120, 0, 200, 100, 60, Weather(0.8, 0.2), 5));
        var w = new ZoneWeather();
        w.Take(Spec(Weather(0.1, 0.3)), zones, 0);
        w.Snap();
        var m = WetMap.Of(zones, w.Apart(0))!;
        // Reach x −60…260, z −60…160: 320 × 220 m in 1 m texels.
        Assert.Equal((320, 220), (m.Cols, m.Rows));
        var bytes = m.Fill(w, 0);
        Assert.Equal(320 * 220 * 2, bytes.Length);
        for (int j = 3; j < m.Rows; j += 17)
            for (int i = 0; i < m.Cols; i += 7)
            {
                var want = w.AtPoint(m.OriginX + (i + 0.5) * m.TexelM, m.OriginZ + (j + 0.5) * m.TexelM, 0);
                Assert.InRange(bytes[(j * m.Cols + i) * 2] / 255.0 - want.Wetness, -1 / 255.0, 1 / 255.0);
                Assert.InRange(bytes[(j * m.Cols + i) * 2 + 1] / 255.0 - want.Rain, -1 / 255.0, 1 / 255.0);
            }
        // By hand: texel (29, 110) is the point (−30.5, 50.5), 30.5 of 60 m: t = 0.508333, weight 1 − t²(3 − 2t) = 0.487501;
        // wetness 0.3 + 0.6·0.487501 = 0.592501 → 151, rain 0.1 + 0.4·0.487501 = 0.295 → 75.
        Assert.Equal((151, 75), ((int)bytes[(110 * 320 + 29) * 2], (int)bytes[(110 * 320 + 29) * 2 + 1]));
        // no-rain: the wetness stays, the rain is 0.
        bytes = m.Fill(w, 0, rain: false);
        Assert.Equal((151, 0), ((int)bytes[(110 * 320 + 29) * 2], (int)bytes[(110 * 320 + 29) * 2 + 1]));
    }

    [Fact]
    public void TheMapKnowsHowFarTheWeatherMovedSinceItsLastFill()
    {
        var w = new ZoneWeather();
        w.Take(null, Zones(Zone("a", 0, 0, 10, 10, 0, Weather(0.5, 0.5))), 0);
        var m = WetMap.Of(Zones(Zone("a", 0, 0, 10, 10, 0, Weather(0.5, 0.5))), new[] { 0 })!;
        Assert.Equal(double.PositiveInfinity, m.Moved(w, 0));
        m.Fill(w, 0);
        Assert.Equal(0, m.Moved(w, 0));
        // 0.5 → 1 in 10 s: 0.05 a second for the rain, the wetness stands.
        w.Take(null, Zones(Zone("a", 0, 0, 10, 10, 0, Weather(1, 0.5))), 0);
        Assert.Equal(0.05, m.Moved(w, 1), 9);
    }
}
