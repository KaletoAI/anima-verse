using System;
using System.Linq;
using System.Text.Json;
using AnimaNative.Scatter;
using AnimaNative.Sky;
using Xunit;

namespace AnimaNative.Tests;

/// <summary>
/// Paket 4 (rain and wet streets), the Godot-free half (Core/Sky/Weather.cs): the payload block, the 10 s ramp, the dry
/// mask, the puddle field and the mesh wetness. Numbers derived by hand in the comments; the live half is
/// <c>--check weather</c>.
/// </summary>
public class WeatherTests
{
    private static JsonElement Map(string atmosphere)
        => JsonDocument.Parse("{\"atmosphere\": " + atmosphere + "}").RootElement;

    [Fact]
    public void NoBlockOrModeOffIsNoWeather()
    {
        Assert.Null(WeatherSpec.Of(JsonDocument.Parse("{}").RootElement));
        Assert.Null(WeatherSpec.Of(Map("{\"preset\": \"neon_night\"}")));
        Assert.Null(WeatherSpec.Of(Map("{\"weather\": {\"mode\": \"off\", \"rain\": 0.8}}")));
        Assert.Null(WeatherSpec.Of(Map("{\"weather\": {\"mode\": \"drizzle\", \"rain\": 0.8}}")));
    }

    [Fact]
    public void FixedReadsNowAndSeasonWithoutNowIsDry()
    {
        var w = WeatherSpec.Of(Map("{\"weather\": {\"mode\": \"fixed\", \"rain\": 0.7, \"wetness\": 0.9, \"wind_deg\": 90, \"wind\": 0.5, \"now\": {\"rain\": 0.7, \"wetness\": 0.9}}}"))!;
        Assert.Equal(("fixed", 0.7, 0.9, 0.7, 0.9), (w.Mode, w.Rain, w.Wetness, w.NowRain, w.NowWetness));
        // wind 0.5 × 4 m/s toward 90° = +X: (2, 0).
        var (dx, dz) = w.Drift();
        Assert.Equal(2, dx, 9);
        Assert.Equal(0, dz, 9);
        var s = WeatherSpec.Of(Map("{\"weather\": {\"mode\": \"season\", \"rain\": 0.5, \"now\": {\"rain\": 0, \"wetness\": 0}}}"))!;
        Assert.Equal((0.0, 0.0), (s.NowRain, s.NowWetness));
        var bare = WeatherSpec.Of(Map("{\"weather\": {\"mode\": \"season\", \"rain\": 0.5}}"))!;
        Assert.Equal((0.0, 0.0), (bare.NowRain, bare.NowWetness));
        // Wetness missing = the rain (the server's rule): fixed rain 0.4 without wetness → 0.4.
        var nowet = WeatherSpec.Of(Map("{\"weather\": {\"mode\": \"fixed\", \"rain\": 0.4}}"))!;
        Assert.Equal(0.4, nowet.NowWetness, 9);
    }

    [Fact]
    public void RampIsLinearOverTenSeconds()
    {
        var r = new WeatherRamp();
        r.Retarget(100, 0.8);
        // Linear from 0 at t = 100 to 0.8 at t = 110: 0.4 at 105, done at 110 and after.
        Assert.Equal(0, r.At(100), 12);
        Assert.Equal(0.4, r.At(105), 12);
        Assert.Equal(0.8, r.At(110), 12);
        Assert.Equal(0.8, r.At(500), 12);
        // A new target half-way starts from the value shown: 0.4 → 0 over the next 10 s (0.2 at 110).
        r.Retarget(105, 0);
        Assert.Equal(0.4, r.At(105), 12);
        Assert.Equal(0.2, r.At(110), 12);
        Assert.Equal(0, r.At(115), 12);
        r.Snap(0.6);
        Assert.Equal(0.6, r.At(0), 12);
    }

    [Fact]
    public void DryMaskMarksTurnedBoxesWithTheirRoof()
    {
        var m = new DryMask(0, 0);
        // 128 texels × 0.5 m centred on 0 → origin (−32, −32).
        Assert.Equal((-32.0, -32.0), (m.OriginX, m.OriginZ));
        // A 4 × 2 m box at (10, 5) turned 90°: it covers x 9…11, z 3…7.
        m.AddBox(10, 5, 2, 1, Math.PI / 2, top: 6);
        Assert.True(m.DryAt(10.2, 6.7));
        Assert.False(m.DryAt(11.6, 5));
        Assert.True(m.Covered(10, 5, 5.9));
        Assert.False(m.Covered(10, 5, 6.1));
        Assert.False(m.DryAt(40, 0)); // outside the square = open sky
        Assert.Equal(4 * 8, m.DryCount()); // 2 m × 4 m at 0.5 m = 4 × 8 texels
        Assert.True(m.Serves(7.9, -7.9));
        Assert.False(m.Serves(8.1, 0));
    }

    [Fact]
    public void PuddlesFollowTheShare()
    {
        double Cover(double share, double wet)
        {
            int hit = 0, n = 0;
            for (double x = 0; x < 64; x += 0.5)
                for (double z = 0; z < 64; z += 0.5, n++)
                    if (WeatherMath.Puddle(x, z, share, wet) > 0.5) hit++;
            return (double)hit / n;
        }
        Assert.Equal(0, Cover(0, 1));
        Assert.Equal(0, Cover(1, 0));
        double low = Cover(0.2, 1), mid = Cover(0.5, 1), high = Cover(1, 1);
        Assert.True(low < mid && mid < high, $"{low} {mid} {high}");
        Assert.InRange(high, 0.5, 1);
        Assert.InRange(low, 0.005, 0.25);
        // Puddles fill only above wetness 0.3 (smoothstep 0.3…0.7): at 0.3 none, at 0.5 half of the full depth.
        Assert.Equal(0, Cover(1, 0.3));
    }

    [Fact]
    public void MeshWetnessGivesTheOriginalsBackWhenDry()
    {
        Assert.Equal(0.731, WeatherMath.MeshAlbedo(0.731, 0, WeatherMath.HullK));
        Assert.Equal(0.9, WeatherMath.MeshRoughness(0.9, 0, WeatherMath.PropK));
        // Wet 1, hull k 0.6: albedo × (1 − 0.35 · 0.6) = × 0.79; roughness 0.9 → 0.9 + (0.3 − 0.9) · 0.6 = 0.54.
        Assert.Equal(0.79, WeatherMath.MeshAlbedo(1, 1, WeatherMath.HullK), 12);
        Assert.Equal(0.54, WeatherMath.MeshRoughness(0.9, 1, WeatherMath.HullK), 12);
        // An already smooth material stays as smooth (glass 0.06 is not roughened).
        Assert.Equal(0.06, WeatherMath.MeshRoughness(0.06, 1, WeatherMath.HullK), 12);
    }

    [Fact]
    public void LevelsAndSound()
    {
        Assert.Equal(0, WeatherMath.Drops(1, RainLevel.Of("off")));
        Assert.Equal(WeatherMath.MaxDrops / 4, WeatherMath.Drops(0.5, RainLevel.Of("simple")));
        Assert.Equal(WeatherMath.MaxDrops, WeatherMath.Drops(1, RainLevel.Of("full")));
        Assert.Equal("full", RainLevel.Of("anything").Name);
        Assert.False(RainLevel.Of("simple").Splashes);
        Assert.True(RainLevel.Of("full").Ssr);
        Assert.Equal(0, WeatherMath.Volume(0));
        Assert.Equal(WeatherMath.MaxVolume, WeatherMath.Volume(1), 12);
        // 0.55 · 0.5^0.7 = 0.55 · 0.6156 = 0.3386.
        Assert.Equal(0.3386, WeatherMath.Volume(0.5), 4);
    }

    [Fact]
    public void TerrainTypeCarriesPuddles()
    {
        using var doc = JsonDocument.Parse("""
            {
              "default_kind": "asphalt",
              "types": [
                {"kind": "asphalt", "meta": {"puddles": 0.6}},
                {"kind": "grass", "meta": {}},
                {"kind": "odd", "meta": {"puddles": "lots"}},
                {"kind": "big", "meta": {"puddles": 3}}
              ],
              "areas": []
            }
            """);
        var t = TerrainPayload.Parse(doc.RootElement);
        Assert.Equal(0.6, t.TypeOf("asphalt")!.Puddles);
        Assert.Equal(0, t.TypeOf("grass")!.Puddles);
        Assert.Equal(0, t.TypeOf("odd")!.Puddles);
        Assert.Equal(1, t.TypeOf("big")!.Puddles);
    }
}
