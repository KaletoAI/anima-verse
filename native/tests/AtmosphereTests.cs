using System;
using System.Text.Json;
using AnimaNative.Scene;
using AnimaNative.Sky;
using Xunit;

namespace AnimaNative.Tests;

/// <summary>
/// Paket 2 „Atmosphäre pro Welt" (contract § A17b/§ A17c): the worldmap block, the visible hour, the daylight cap, the
/// fog band and the skyline arcs. Every expected number is derived by hand in the comment beside it.
/// </summary>
public class AtmosphereTests
{
    private static JsonElement Map(string json) => JsonDocument.Parse(json).RootElement;

    private const string NeonBlock = """
        {"atmosphere": {"preset": "neon_night", "visual_hour": {"mode": "fixed", "hour": 23.0}, "daylight_max": 0.15,
          "sky": {"zenith_day": "#0d0818", "horizon_day": "#2a1638", "zenith_night": "#07050d", "horizon_night": "#2a1638",
                  "stars": false, "moon": false, "horizon_glow": {"color": "#138f94", "strength": 0.5}},
          "ambient": {"day": {"sky": "#6a5a9c", "ground": "#1d3a44", "intensity": 0.9},
                      "night": {"sky": "#5a4a8c", "ground": "#1d3a44", "intensity": 0.6}},
          "fog": {"color": "#2a1638", "start_m": 15.0, "end_m": 140.0, "density": 0.92, "height": null},
          "bloom": {"enabled": true, "intensity": 0.9, "threshold": 0.9, "softness": 0.6},
          "tonemap": {"mapper": "agx", "exposure": 1.15}}}
        """;

    /// <summary>Today's values as a block (the server's DEFAULTS) — the same numbers as the client's constants.</summary>
    private const string DefaultBlock = """
        {"atmosphere": {"preset": "default", "visual_hour": {"mode": "follow"}, "daylight_max": 1.0,
          "sky": {"zenith_day": null, "horizon_day": "#9fc7e8", "zenith_night": null, "horizon_night": "#1a2340",
                  "stars": true, "moon": true, "horizon_glow": null},
          "ambient": {"day": {"sky": "#dfeeff", "ground": "#8a9a78", "intensity": 1.55},
                      "night": {"sky": "#dfeeff", "ground": "#8a9a78", "intensity": 0.35}},
          "fog": {"color": null, "start_m": 220.0, "end_m": 520.0, "density": 1.0, "height": null},
          "bloom": {"enabled": false, "intensity": 0.8, "threshold": 1.0, "softness": 0.5},
          "tonemap": {"mapper": "linear", "exposure": 1.0}}}
        """;

    [Fact]
    public void AbsentBlockIsTodaysLook()
    {
        Assert.Null(AtmosphereSpec.Of(Map("{}")));
        Assert.Null(AtmosphereSpec.Of(Map("""{"atmosphere": null}""")));
        Assert.Null(AtmosphereSpec.Of(Map("""{"atmosphere": "neon"}""")));
        // No block: the fog band is null, the passes keep their old code.
        Assert.Equal(Sky.FogBand.Default, Sky.FogBand.Of(null, false, 40));
    }

    [Fact]
    public void ParsesTheNeonBlock()
    {
        var a = AtmosphereSpec.Of(Map(NeonBlock))!;
        Assert.Equal("neon_night", a.Preset);
        Assert.Equal("fixed", a.VisualMode);
        Assert.Equal(23.0, a.Hour);
        Assert.Equal(0.15, a.DaylightMax);
        Assert.Equal(LinearRgb.FromSrgbHex(0x2a1638), a.HorizonNight);
        Assert.Equal(LinearRgb.FromSrgbHex(0x0d0818), a.ZenithDay);
        Assert.False(a.Stars);
        Assert.False(a.Moon);
        Assert.Equal(LinearRgb.FromSrgbHex(0x138f94), a.GlowColor);
        Assert.Equal(0.5, a.GlowStrength);
        Assert.Equal(0.6, a.AmbientNight.Intensity);
        Assert.Equal(new AtmosphereFog(LinearRgb.FromSrgbHex(0x2a1638), 15, 140, 0.92, null, 1), a.Fog);
        Assert.True(a.Bloom);
        Assert.Equal("agx", a.Tonemap);
        Assert.Equal(1.15, a.Exposure);
        // An unchanged block on the next poll is the same key: nothing is re-applied.
        Assert.Equal(a.Key, AtmosphereSpec.Of(Map(NeonBlock))!.Key);
    }

    [Fact]
    public void VisibleHour()
    {
        var a = AtmosphereSpec.Of(Map(NeonBlock))!;
        // fixed: 23 whatever the clock says.
        Assert.Equal(23.0, a.VisualHourAt(12));
        Assert.Equal(23.0, a.VisualHourAt(3.5));
        var range = a with { VisualMode = "range", From = 20, To = 4 };
        // span = (4 − 20) mod 24 = 8 h: 0 h → 20; 12 h → 20 + ½·8 = 24 → 0; 18 h → 20 + ¾·8 = 26 → 2.
        Assert.Equal(20.0, range.VisualHourAt(0), 12);
        Assert.Equal(0.0, range.VisualHourAt(12), 12);
        Assert.Equal(2.0, range.VisualHourAt(18), 12);
        var follow = a with { VisualMode = "follow" };
        // follow: the clock, wrapped into [0, 24): −1 → 23.
        Assert.Equal(23.0, follow.VisualHourAt(-1), 12);
    }

    [Fact]
    public void DaylightCap()
    {
        var a = AtmosphereSpec.Of(Map(NeonBlock))!;
        // Noon: sin(π/2) = 1, capped to 0.15; night = 1 − 3·0.15 = 0.55.
        Assert.Equal(0.15, a.DayAt(12), 12);
        Assert.Equal(0.55, a.NightAt(12), 12);
        // 23 h: sin((23 − 6)/12·π) < 0 → day 0, night 1.
        Assert.Equal(1.0, a.NightAt(23), 12);
    }

    [Fact]
    public void NeonLooksTheSameAtNoonAndAtEleven()
    {
        // Acceptance 2: with a fixed visible hour the frame does not depend on the clock.
        var a = AtmosphereSpec.Of(Map(NeonBlock))!;
        Assert.Equal(StageLight.Compose(12, AmbienceState.Neutral, a), StageLight.Compose(23, AmbienceState.Neutral, a));
        var f = StageLight.Compose(12, AmbienceState.Neutral, a);
        Assert.Equal(1.0, f.Night, 12);
        // The background is the block's night horizon (day 0 at 23 h: sky = night.lerp(dusk, 0) = night).
        Assert.Equal(GodotSrgb.Encode(LinearRgb.FromSrgbHex(0x2a1638)), f.Background);
    }

    [Fact]
    public void DefaultValuedBlockMatchesTheOldStage()
    {
        // A block with today's values lands on today's frame (up to the rounding of 1.55 − 0.35 vs 1.2 in the hemisphere
        // intensity); a world WITHOUT a block takes the old code path itself.
        var d = AtmosphereSpec.Of(Map(DefaultBlock))!;
        var amb = new AmbienceState(0.8, 1, 0.9, 0.8);
        foreach (double h in new[] { 0.0, 5.5, 6.7, 9.0, 12.0, 17.2, 18.4, 21.0 })
        {
            var old = StageLight.Compose(h, amb);
            var neu = StageLight.Compose(h, amb, d);
            Assert.Equal(old.Background, neu.Background);
            Assert.Equal(old.Sun, neu.Sun);
            Assert.Equal(old.Fill, neu.Fill);
            Assert.Equal(old.WaterSky, neu.WaterSky);
            Assert.Equal(old.Night, neu.Night, 12);
            Assert.Equal(old.Ambient.Energy, neu.Ambient.Energy, 12);
            Assert.Equal(old.Ambient.Color, neu.Ambient.Color);
            Assert.Equal(old.HemiPair.Color, neu.HemiPair.Color);
        }
    }

    [Fact]
    public void FogBandFromTheLookPoint()
    {
        var a = AtmosphereSpec.Of(Map(NeonBlock))!;
        var band = Sky.FogBand.Of(a, interior: false, cameraDist: 30);
        Assert.Equal(new Sky.FogBand(15, 140, 0.92, 30, null, 1), band);
        // Mid band from the look point: z = 30 + 77.5 → smoothstep(15, 140, 77.5) = ½ → 0.92·½ = 0.46.
        Assert.Equal(0.46, band.Factor(107.5, 0), 12);
        // In front of the look point nothing: z = 20 < offset → max(0, −10) = 0 → 0.
        Assert.Equal(0.0, band.Factor(20, 0), 12);
        // Inside a room: today's haze, no offset.
        Assert.Equal(Sky.FogBand.Default, Sky.FogBand.Of(a, interior: true, cameraDist: 30));
        // Ground fog 4 m, falloff 12 m: at y = 16 the share × exp(−1); below 4 m × 1.
        var ground = band with { HeightM = 4, FalloffM = 12 };
        Assert.Equal(0.46 * Math.Exp(-1), ground.Factor(107.5, 16), 12);
        Assert.Equal(0.46, ground.Factor(107.5, 0), 12);
    }

    [Fact]
    public void VariantPushLayout()
    {
        var bytes = FogCompute.VariantPush(800, 600, 0.2, 800, (0.1, 0.2, 0.3), new Sky.FogBand(15, 140, 0.92, 30, null, 1));
        Assert.Equal(FogCompute.VariantPushBytes, bytes.Length);
        var f = new float[12];
        Buffer.BlockCopy(bytes, 0, f, 0, 48);
        Assert.Equal(new[] { 800f, 600f, 0.2f, 800f, 0.1f, 0.2f, 0.3f, 0.92f, 15f, 140f, 30f, 0f }, f);
        // The default kernel and pass are untouched: no band uniforms in them.
        Assert.DoesNotContain("fog_start", FogPost.ShaderCode);
        Assert.Contains("fog_start", FogPost.VariantCode);
        Assert.DoesNotContain("band", FogCompute.ShaderCode);
    }

    [Fact]
    public void SkylineArcs()
    {
        var north = new[] { (157.5, 202.5) };
        // N = 180 ± 22.5: 180 is 22.5° from each end → 1; 160 is 2.5° in → 2.5/12; 0° (south) is outside.
        Assert.Equal(1.0, Skyline.ArcFactor(180, north), 12);
        Assert.Equal(2.5 / 12, Skyline.ArcFactor(160, north), 12);
        Assert.Equal(0.0, Skyline.ArcFactor(0, north), 12);
        // A run over 0: [337.5, 382.5] at 10° → x = 337.5 + 32.5 = 370, 12.5° from the end → 1.
        Assert.Equal(1.0, Skyline.ArcFactor(10, new[] { (337.5, 382.5) }), 12);
        Assert.Equal(1.0, Skyline.ArcFactor(93, new[] { (0.0, 360.0) }), 12);
    }

    [Fact]
    public void SkylineBackdropBlock()
    {
        // A mountain block keeps backdrop.ts' key; no style key, no skyline.
        var m = BackdropSpec.Of(Map("""{"backdrop": {"height_m": 120.0, "seed": 1, "arcs": [[0.0, 360.0]]}}"""))!;
        Assert.False(m.IsSkyline);
        Assert.Equal("[120.0,1,[[0.0, 360.0]]]", m.Key);
        var s = BackdropSpec.Of(Map("""
            {"backdrop": {"height_m": 160.0, "seed": 7, "arcs": [[0.0, 360.0]], "style": "skyline",
                          "tower_min_m": 40.0, "density": 0.8, "palette": ["#ff2bd6", "#00e5ff", "junk"]}}
            """))!;
        Assert.True(s.IsSkyline);
        Assert.Equal(40, s.TowerMinM);
        Assert.Equal(0.8, s.Density);
        Assert.Equal(new[] { LinearRgb.FromSrgbHex(0xff2bd6), LinearRgb.FromSrgbHex(0x00e5ff) }, s.Palette);
    }
}
