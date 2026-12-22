using System;
using System.Diagnostics;
using System.Globalization;
using System.Linq;
using System.Text;
using System.Text.Json;
using AnimaNative.Sky;
using Xunit;

namespace AnimaNative.Tests;

/// <summary>
/// The worldmap's <c>atmosphere_zones</c> (contract § A17d): parsing, the skipped zones and the search time. Weights and
/// shares are held to the server by <see cref="AtmosphereZoneVectorTests"/>.
/// </summary>
public class AtmosphereZonesTests
{
    private static JsonElement Json(string json) => JsonDocument.Parse(json).RootElement;
    private static AtmosphereZones? Of(string list) => AtmosphereZones.Of(Json("{\"atmosphere_zones\": " + list + "}"));

    private const string Square = "[[0,0],[100,0],[100,100],[0,100]]";
    private const string Rain = """
        {"id": "zone-rain", "polygon": [[0,0],[100,0],[100,100],[0,100]], "blend_m": 120.0, "priority": 10,
         "atmosphere": {"preset": "rain_night", "visual_hour": {"mode": "fixed", "hour": 23.0}, "light_budget": 16,
                        "weather": {"mode": "fixed", "rain": 0.5, "wetness": 0.7, "wind_deg": 90, "wind": 0.25,
                                    "now": {"rain": 0.5, "wetness": 0.7}}}}
        """;
    private const string Plain = """
        {"id": "zone-plain", "polygon": [[900,0],[1100,0],[1000,200]], "blend_m": 80.0, "priority": 0, "today": true,
         "atmosphere": {"preset": "default", "light_budget": null}}
        """;

    [Fact]
    public void NoUsableListIsNoZones()
    {
        Assert.Null(AtmosphereZones.Of(Json("{}")));
        Assert.Null(AtmosphereZones.Of(Json("[]")));
        Assert.Null(Of("null"));
        Assert.Null(Of("{}"));
        Assert.Null(Of("[]"));
        Assert.Null(Of("[{\"id\": \"a\"}]"));
    }

    [Fact]
    public void ReadsBothZones()
    {
        string list = "[" + Rain + "," + Plain + "]";
        var zones = Of(list)!;
        Assert.Equal(list, zones.Key);
        Assert.Equal(new[] { "zone-rain", "zone-plain" }, zones.Zones.Select(z => z.Id));
        var a = zones.Zones[0];
        Assert.Equal(new[] { (0.0, 0.0), (100.0, 0.0), (100.0, 100.0), (0.0, 100.0) }, a.Polygon);
        Assert.Equal((120.0, 10, false, 16), (a.BlendM, a.Priority, a.Today, a.LightBudget));
        Assert.Equal(("rain_night", "fixed", 23.0), (a.Look.Preset, a.Look.VisualMode, a.Look.Hour));
        Assert.Equal((0.5, 0.7), (a.Weather!.NowRain, a.Weather.NowWetness));
        var b = zones.Zones[1];
        Assert.True(b.Today);
        Assert.Null(b.LightBudget);
        Assert.Null(b.Weather);
        // The outline's box grown by blend_m: x 0…100 and z 0…100 by 120; x 900…1100 and z 0…200 by 80.
        Assert.Equal((-120.0, -120.0, 220.0, 220.0), zones.Reach(0));
        Assert.Equal((820.0, -80.0, 1180.0, 280.0), zones.Reach(1));
        // 60 m east of the rain zone t = 60/120 = ½ → weight ½; the other zone is 740 m away.
        var s = zones.SharesAt(160, 50);
        Assert.Equal(0.5, s.World, 12);
        Assert.Equal(0, Assert.Single(s.Zones).Zone);
        Assert.Equal(0.5, s.Zones[0].Share, 12);
        // Far from both: the world alone.
        Assert.Equal(1.0, zones.SharesAt(500, 5000).World);
        Assert.Empty(zones.SharesAt(500, 5000).Zones);
    }

    [Theory]
    [InlineData("7")]
    [InlineData("null")]
    [InlineData("""{"id": "x", "polygon": [[0,0],[1,0],[1,1]]}""")]
    [InlineData("""{"id": "x", "polygon": [[0,0],[1,0],[1,1]], "atmosphere": null}""")]
    [InlineData("""{"id": "x", "polygon": [[0,0],[1,0]], "atmosphere": {}}""")]
    [InlineData("""{"id": "x", "polygon": [[0,0],[1,0],[1,1e999]], "atmosphere": {}}""")]
    [InlineData("""{"id": "x", "polygon": [[0,0],[1,0],["1",1]], "atmosphere": {}}""")]
    [InlineData("""{"id": "x", "polygon": "square", "atmosphere": {}}""")]
    [InlineData("""{"id": "x", "atmosphere": {}}""")]
    public void AnUnusableZoneIsSkippedAndItsNeighbourKept(string bad)
        => Assert.Equal("zone-rain", Assert.Single(Of("[" + bad + "," + Rain + "]")!.Zones).Id);

    [Fact]
    public void MissingFieldsTakeTheServersDefaults()
    {
        var zones = Of("[{\"polygon\": " + Square + ", \"atmosphere\": {}}, {\"id\": \"a\", \"polygon\": " + Square + ", \"atmosphere\": {}}, "
                       + "{\"id\": \"a\", \"polygon\": " + Square + ", \"atmosphere\": {}}]")!;
        // blend_m 80, priority 0. The id is the key of everything kept over time, so a missing or repeated one is the
        // place in the list instead ("" would be the world).
        Assert.Equal((80.0, 0, false), (zones.Zones[0].BlendM, zones.Zones[0].Priority, zones.Zones[0].Today));
        Assert.Equal(new[] { "#0", "a", "#2" }, zones.Zones.Select(z => z.Id));
        Assert.Equal(AtmosphereSpec.Today, zones.Zones[0].Look);
    }

    [Fact]
    public void TheBlockReadersAreTheOldOnes()
    {
        var zone = Json(Rain);
        var block = zone.GetProperty("atmosphere");
        // Of(map) reads map.atmosphere, and a zone has its block under the same name.
        Assert.Equal(AtmosphereSpec.Of(zone), AtmosphereSpec.OfBlock(block));
        Assert.Equal(block.GetRawText(), AtmosphereSpec.OfBlock(block).Key);
        Assert.Equal(WeatherSpec.Of(zone), WeatherSpec.OfBlock(block));
        Assert.NotNull(WeatherSpec.OfBlock(block));
        Assert.Null(WeatherSpec.OfBlock(Json("{}")));
    }

    [Fact]
    public void TodayIsTheClientsConstants()
    {
        var t = AtmosphereSpec.Today;
        Assert.Equal(("follow", 1.0, true, true), (t.VisualMode, t.DaylightMax, t.Stars, t.Moon));
        Assert.Equal((AtmosphereSpec.DefaultHorizonDay, AtmosphereSpec.DefaultHorizonNight), (t.HorizonDay, t.HorizonNight));
        Assert.Equal(new AtmosphereFog(null, 220, 520, 1, null, 1), t.Fog);
        Assert.Equal((AtmosphereSpec.DefaultDayHemiI, AtmosphereSpec.DefaultNightHemiI), (t.AmbientDay.Intensity, t.AmbientNight.Intensity));
        Assert.Equal(("linear", 1.0, false), (t.Tonemap, t.Exposure, t.Bloom));
    }

    [Fact]
    public void TheSearchStaysUnderATenthOfAMillisecond()
    {
        // 32 circles of 64 points, radius 200 m, centres 10 m apart, blend 300 m: every zone reaches every tested point.
        var json = new StringBuilder("[");
        for (int i = 0; i < 32; i++)
        {
            var points = Enumerable.Range(0, 64).Select(k => string.Create(CultureInfo.InvariantCulture,
                $"[{i * 10 + 200 * Math.Cos(k * Math.PI / 32):R},{200 * Math.Sin(k * Math.PI / 32):R}]"));
            json.Append(i == 0 ? "" : ",").Append($"{{\"id\":\"z{i}\",\"priority\":{i % 4},\"blend_m\":300,\"polygon\":[{string.Join(",", points)}],\"atmosphere\":{{}}}}");
        }
        var zones = Of(json.Append(']').ToString())!;
        Assert.Equal(32, zones.Zones.Count);
        // x = 155, z = 210…409: at most 410 m from a centre at most 155 m to the side → under 200 + 300 m from all of them.
        double sum = 0;
        for (int i = 0; i < 200; i++) sum += zones.SharesAt(155, 210 + i % 200).World; // warm-up
        // The best of 50 short batches (a batch at the limit is 2 ms): a busy machine interrupts some of them, a slow search all.
        double bestMs = double.PositiveInfinity;
        for (int batch = 0; batch < 50; batch++)
        {
            var watch = Stopwatch.StartNew();
            for (int i = 0; i < 20; i++) sum += zones.SharesAt(155, 210 + (batch * 20 + i) % 200).World;
            bestMs = Math.Min(bestMs, watch.Elapsed.TotalMilliseconds / 20);
        }
        Assert.True(double.IsFinite(sum) && zones.SharesAt(155, 409).Zones.Count == 32);
        Assert.True(bestMs < 0.1, $"best mean {bestMs:0.0000} ms");
    }
}
