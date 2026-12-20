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

    // ---- the lamp streak (acceptance M1) ----

    [Fact]
    public void StreakLiesAtTheMirrorPoint()
    {
        // Lamp 4 m up at the origin, camera at (0, 10, 20): k = 10 / (10 + 4) = 0.714286, P.z = 20 − 20·k = 5.714286 — not
        // the foot (z 0). The view at P: d = 14.285714, sin θ = 10 / √(100 + 204.0816) = 0.573462 (θ 34.99°, flat side of
        // 35° → full gain). Width 0.3 + 0.06·4 = 0.54, length 0.54 / 0.573462² = 0.54 / 0.328859 = 1.64204, gain 0.3.
        var s = WeatherMath.Streak(0, 4, 0, 0, 0, 10, 20, 4, 1)!.Value;
        Assert.Equal(0, s.X, 9);
        Assert.Equal(5.714286, s.Z, 5);
        Assert.Equal((0.0, 1.0), (Math.Round(s.DirX, 9), Math.Round(s.DirZ, 9)));
        Assert.Equal(34.99, s.ElevationDeg, 2);
        Assert.Equal(0.54, s.Width, 9);
        Assert.Equal(1.64204, s.Length, 4);
        Assert.Equal(0.3, s.Gain, 9);
        // The mirror point does not depend on where the lamp's foot is seen: the ray camera → P → lamp obeys the mirror
        // law — the angle down to P equals the angle up from P to the lamp: (10 / 14.2857) = (4 / 5.7143) = 0.7.
        Assert.Equal(10 / (20 - s.Z), 4 / s.Z, 9);
    }

    [Fact]
    public void FlatViewIsALongStreakCappedInBrightness()
    {
        // Lamp 6 m up, camera 1.7 m up 30 m away: k = 1.7 / 7.7 = 0.220779, P.z = 30 − 30·k = 23.3766, d = 6.6234,
        // sin θ = 1.7 / √(2.89 + 43.869) = 0.248608 (θ = asin 0.248608 = 14.395°); width 0.3 + 0.36 = 0.66, length 0.66 / 0.248608² =
        // 0.66 / 0.061806 = 10.68 → the 8 m cap. A 45-energy street lamp is capped at 4: gain 0.3 · 1 · wetness 0.5 = 0.15.
        var s = WeatherMath.Streak(0, 6, 0, 0, 0, 1.7, 30, 45, 0.5)!.Value;
        Assert.Equal(23.3766, s.Z, 4);
        Assert.Equal(14.395, s.ElevationDeg, 3);
        Assert.Equal(8, s.Length, 9);
        Assert.Equal(0.15, s.Gain, 9);
        // Camera 4 m up 20 m away: k = 4 / 10, P.z = 20 − 8 = 12, d = 8, sin θ = 4 / √80 = 0.447214 (θ 26.565°):
        // length 0.66 / 0.2 = 3.3 — under the cap.
        var mid = WeatherMath.Streak(0, 6, 0, 0, 0, 4, 20, 4, 1)!.Value;
        Assert.Equal(12, mid.Z, 9);
        Assert.Equal(3.3, mid.Length, 9);
    }

    [Fact]
    public void SteepViewIsARoundDimSpot()
    {
        // Camera 22 m up, 1 m beside a 6 m lamp: k = 22 / 28, P.x = 1 − 0.785714 = 0.214286, d = 0.785714,
        // sin θ = 22 / √(484 + 0.617) = 0.999362 (θ 87.95° ≥ 75° → keep 0.35): gain 0.3 · 0.35 = 0.105; length
        // 0.66 / 0.998725 = 0.66084 — round (length / width < 1.002).
        var s = WeatherMath.Streak(0, 6, 0, 0, 1, 22, 0, 4, 1)!.Value;
        Assert.Equal(0.214286, s.X, 5);
        Assert.True(s.ElevationDeg > 87.9 && s.ElevationDeg < 88);
        Assert.Equal(0.105, s.Gain, 9);
        Assert.True(s.Length / s.Width < 1.002, $"{s.Length} / {s.Width}");
    }

    [Fact]
    public void StreakShrinksAndDimsAsTheViewSteepens()
    {
        // Camera 20 m from the lamp horizontally, rising from 1 m to 60 m: elevation up, length and gain never up.
        double lastLen = double.PositiveInfinity, lastGain = double.PositiveInfinity, lastElev = -1;
        for (double h = 1; h <= 60; h += 0.5)
        {
            var s = WeatherMath.Streak(0, 5, 0, 0, 0, h, 20, 4, 1)!.Value;
            Assert.True(s.ElevationDeg > lastElev);
            Assert.True(s.Length <= lastLen + 1e-12 && s.Gain <= lastGain + 1e-12, $"h {h}: {s}");
            (lastLen, lastGain, lastElev) = (s.Length, s.Gain, s.ElevationDeg);
        }
        // From 60° on the spot is nearly round: camera (0, 40, 20) over a 5 m lamp: k = 40/45, P.z = 2.2222, d = 17.778,
        // sin θ = 40 / 43.773 = 0.91381 (θ 66°), length / width = 1 / 0.83505 = 1.1975 ≤ 1.25.
        var at60 = WeatherMath.Streak(0, 5, 0, 0, 0, 40, 20, 4, 1)!.Value;
        Assert.True(at60.ElevationDeg > 60 && at60.Length <= 1.25 * at60.Width, $"{at60}");
    }

    [Fact]
    public void NoStreakWithoutLampHeightCameraOrWet()
    {
        Assert.Null(WeatherMath.Streak(0, 0.1, 0, 0, 0, 10, 20, 4, 1));
        Assert.Null(WeatherMath.Streak(0, 4, 0, 0, 0, 0.05, 20, 4, 1));
        Assert.Null(WeatherMath.Streak(0, 4, 0, 0, 0, 10, 20, 4, 0));
        Assert.Null(WeatherMath.Streak(0, 4, 0, 0, 0, 10, 20, 0, 1));
    }
}
